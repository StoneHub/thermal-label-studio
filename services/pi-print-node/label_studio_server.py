#!/usr/bin/env python3
"""Serve Thermal Label Studio and accept one bounded Phomemo label intent."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote

from geeetech_adapter import AdapterError, GeeetechAdapter
import label_mcp


HOST = os.environ.get("FLEET_PRINT_HOST", "127.0.0.1")
PORT = int(os.environ.get("FLEET_PRINT_PORT", "8142"))
STATIC_DIR = Path(os.environ.get("FLEET_LABEL_STUDIO_DIR", "/opt/fleet-print-node/studio"))
STATE_DIR = Path(os.environ.get("FLEET_PRINT_STATE_DIR", "/var/lib/fleet-print-node"))
THREE_D = GeeetechAdapter(STATE_DIR)
QUEUE = os.environ.get("FLEET_LABEL_QUEUE", "OFFNOVA_N-6140")
USB_SYSFS_ROOT = Path("/sys/bus/usb/devices")
USB_VENDOR_ID = "2e3c"
USB_PRODUCT_ID = "5750"

PROFILE_ID = "phomemo-pm241bt-4x6"
WIDTH = 800
HEIGHT = 1200
ROW_BYTES = WIDTH // 8
PBM_HEADER = f"P4\n{WIDTH} {HEIGHT}\n".encode("ascii")
PBM_LENGTH = len(PBM_HEADER) + ROW_BYTES * HEIGHT
MAX_REQUEST_BYTES = 256 * 1024
MAX_ARTWORK_BYTES = 25 * 1024 * 1024
ARTWORK_MIME_TYPES = frozenset({
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
    "image/svg+xml",
    "application/pdf",
})
TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,127}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
BIT_COUNTS = tuple(bin(value).count("1") for value in range(256))


class RequestError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def require_dict(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RequestError(400, f"{label} must be an object.")
    return value


def validate_print_intent(value: Any) -> tuple[str, bytes, dict[str, Any]]:
    intent = require_dict(value, "PrintIntent")
    task_id = intent.get("taskId")
    if not isinstance(task_id, str) or TASK_ID.fullmatch(task_id) is None:
        raise RequestError(400, "taskId has an invalid format.")
    if intent.get("maxAttempts") != 1:
        raise RequestError(400, "maxAttempts must be 1.")
    if intent.get("printerProfileId") != PROFILE_ID:
        raise RequestError(400, f"printerProfileId must be {PROFILE_ID}.")

    artifact = require_dict(intent.get("artifact"), "artifact")
    if artifact.get("width") != WIDTH or artifact.get("height") != HEIGHT:
        raise RequestError(400, f"The label must be exactly {WIDTH} x {HEIGHT} pixels.")
    if artifact.get("mimeType") != "image/x-portable-bitmap":
        raise RequestError(400, "artifact.mimeType must be image/x-portable-bitmap.")
    claimed_sha = artifact.get("sha256")
    if not isinstance(claimed_sha, str) or SHA256.fullmatch(claimed_sha) is None:
        raise RequestError(400, "artifact.sha256 must be a lowercase SHA-256 digest.")
    claimed_black = artifact.get("blackPixelCount")
    if not isinstance(claimed_black, int) or isinstance(claimed_black, bool) or claimed_black <= 0:
        raise RequestError(400, "artifact.blackPixelCount must be positive.")
    encoded = artifact.get("dataBase64")
    if not isinstance(encoded, str):
        raise RequestError(400, "artifact.dataBase64 must be a string.")
    try:
        pbm = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise RequestError(400, "artifact.dataBase64 is not valid base64.") from error
    if len(pbm) != PBM_LENGTH or not pbm.startswith(PBM_HEADER):
        raise RequestError(400, "The PBM payload does not match the fixed printer profile.")
    actual_sha = hashlib.sha256(pbm).hexdigest()
    if actual_sha != claimed_sha:
        raise RequestError(400, "The PBM SHA-256 does not match artifact.sha256.")
    raster = pbm[len(PBM_HEADER):]
    actual_black = sum(BIT_COUNTS[byte] for byte in raster)
    if actual_black == 0 or actual_black != claimed_black:
        raise RequestError(400, "The PBM black-pixel count does not match artifact.blackPixelCount.")

    metadata = {
        "documentId": artifact.get("documentId"),
        "revision": artifact.get("revision"),
        "sha256": actual_sha,
        "blackPixelCount": actual_black,
    }
    return task_id, raster, metadata


def command_result(arguments: list[str], timeout: int = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(arguments, check=False, capture_output=True, text=True, timeout=timeout)


def fixed_usb_device_present(root: Path = USB_SYSFS_ROOT) -> bool:
    try:
        devices = root.iterdir()
    except OSError:
        return False
    for device in devices:
        try:
            vendor = (device / "idVendor").read_text(encoding="ascii").strip().lower()
            product = (device / "idProduct").read_text(encoding="ascii").strip().lower()
        except OSError:
            continue
        if vendor == USB_VENDOR_ID and product == USB_PRODUCT_ID:
            return True
    return False


def label_queue_status() -> dict[str, Any]:
    lpstat = shutil.which("lpstat")
    if lpstat is None:
        return {"ready": False, "configured": False, "usbPresent": False, "detail": "CUPS lpstat is not installed."}

    printer = command_result([lpstat, "-p", QUEUE])
    device = command_result([lpstat, "-v", QUEUE])
    configured = printer.returncode == 0 and device.returncode == 0
    device_uri = device.stdout.partition(":")[2].strip() if configured else ""
    usb_present = configured and device_uri.startswith("usb:") and fixed_usb_device_present()
    enabled = configured and "disabled" not in printer.stdout.lower()
    ready = enabled and usb_present
    if ready:
        detail = f"CUPS queue {QUEUE} and its USB device are ready."
    elif not configured:
        detail = f"CUPS queue {QUEUE} is not configured."
    elif not usb_present:
        detail = f"CUPS queue {QUEUE} exists, but its USB device is not present."
    else:
        detail = f"CUPS queue {QUEUE} is disabled."
    return {"ready": ready, "configured": configured, "usbPresent": usb_present, "detail": detail}


def build_tspl(raster: bytes) -> bytes:
    if len(raster) != ROW_BYTES * HEIGHT:
        raise ValueError("Raster length does not match the fixed printer profile")
    # PrintIntent uses the conventional PBM meaning: a set bit is black. The
    # PM-241-BT's raw BITMAP path was physically observed to print that polarity
    # in reverse, so adapt it only at the device boundary.
    device_raster = bytes(byte ^ 0xFF for byte in raster)
    return b"".join([
        b"SIZE 100 mm,150 mm\r\n",
        b"GAP 3 mm,0 mm\r\n",
        b"DIRECTION 1\r\n",
        b"REFERENCE 0,0\r\n",
        b"CLS\r\n",
        f"BITMAP 0,0,{ROW_BYTES},{HEIGHT},0,".encode("ascii"),
        device_raster,
        b"\r\nPRINT 1,1\r\n",
    ])


def write_receipt(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        json.dump(value, handle, sort_keys=True)
        handle.write("\n")
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def store_artwork_source(
    source: bytes,
    name: str,
    mime_type: str,
    state_dir: Path = STATE_DIR,
    *,
    uploaded_at: str | None = None,
) -> tuple[dict[str, Any], bool]:
    normalized_type = mime_type.partition(";")[0].strip().lower()
    if normalized_type not in ARTWORK_MIME_TYPES:
        raise RequestError(415, "The upload must be a supported image or PDF.")
    if not source:
        raise RequestError(400, "The uploaded file is empty.")
    if len(source) > MAX_ARTWORK_BYTES:
        raise RequestError(413, "The uploaded file is too large.")

    safe_name = Path(name).name.strip()
    if not safe_name or len(safe_name) > 255 or any(ord(character) < 32 for character in safe_name):
        raise RequestError(400, "The uploaded filename is invalid.")

    artwork_id = hashlib.sha256(source).hexdigest()
    directory = state_dir / "artwork"
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    source_path = directory / f"{artwork_id}.source"
    metadata_path = directory / f"{artwork_id}.json"
    if source_path.exists() or metadata_path.exists():
        if not source_path.is_file() or not metadata_path.is_file():
            raise RequestError(500, "The existing artwork record is incomplete.")
        try:
            existing = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RequestError(500, "The existing artwork metadata is unreadable.") from error
        return require_dict(existing, "Artwork metadata"), False

    item = {
        "id": artwork_id,
        "name": safe_name,
        "mimeType": normalized_type,
        "size": len(source),
        "uploadedAt": uploaded_at or datetime.now(timezone.utc).isoformat(),
        "sourceUrl": f"/api/artwork/{artwork_id}",
    }
    with tempfile.NamedTemporaryFile("wb", dir=directory, delete=False) as handle:
        handle.write(source)
        temporary_source = Path(handle.name)
    os.chmod(temporary_source, 0o600)
    temporary_source.replace(source_path)
    try:
        write_receipt(metadata_path, item)
    except Exception:
        source_path.unlink(missing_ok=True)
        raise
    return item, True


def list_artwork_sources(state_dir: Path = STATE_DIR) -> list[dict[str, Any]]:
    directory = state_dir / "artwork"
    if not directory.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in directory.glob("*.json"):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(value, dict) and SHA256.fullmatch(str(value.get("id", ""))):
            items.append(value)
    return sorted(items, key=lambda item: (str(item.get("uploadedAt", "")), str(item.get("id", ""))), reverse=True)


def load_artwork_source(artwork_id: str, state_dir: Path = STATE_DIR) -> tuple[dict[str, Any], Path]:
    if SHA256.fullmatch(artwork_id) is None:
        raise RequestError(404, "Artwork not found.")
    directory = state_dir / "artwork"
    source_path = directory / f"{artwork_id}.source"
    metadata_path = directory / f"{artwork_id}.json"
    if not source_path.is_file() or not metadata_path.is_file():
        raise RequestError(404, "Artwork not found.")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RequestError(500, "Artwork metadata is unreadable.") from error
    return require_dict(metadata, "Artwork metadata"), source_path


def submit_once(task_id: str, raster: bytes, metadata: dict[str, Any]) -> str:
    receipts = STATE_DIR / "receipts"
    spool = STATE_DIR / "spool"
    receipts.mkdir(parents=True, exist_ok=True)
    spool.mkdir(parents=True, exist_ok=True)
    receipt_path = receipts / f"{task_id}.json"
    try:
        descriptor = os.open(receipt_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as error:
        raise RequestError(409, "This taskId was already consumed. The label was not submitted again.") from error

    with os.fdopen(descriptor, "w", encoding="utf-8") as receipt:
        json.dump({"taskId": task_id, "state": "submitting", **metadata}, receipt, sort_keys=True)
        receipt.write("\n")

    tspl_path = spool / f"{task_id}.tspl"
    tspl_path.write_bytes(build_tspl(raster))
    os.chmod(tspl_path, 0o600)
    lp = shutil.which("lp")
    if lp is None:
        write_receipt(receipt_path, {"taskId": task_id, "state": "unknown", "detail": "CUPS lp is not installed.", **metadata})
        raise RequestError(503, "CUPS lp is not installed. The taskId was consumed without retry.")

    result = command_result([lp, "-d", QUEUE, "-o", "raw", str(tspl_path)], timeout=20)
    if result.returncode != 0:
        write_receipt(receipt_path, {"taskId": task_id, "state": "unknown", "detail": "CUPS submission failed.", **metadata})
        raise RequestError(502, "CUPS did not confirm the submission. The taskId was consumed without retry.")
    cups_request = result.stdout.strip()
    write_receipt(receipt_path, {"taskId": task_id, "state": "accepted", "cupsRequest": cups_request, **metadata})
    return cups_request


def mcp_endpoint(state_dir: Path = STATE_DIR) -> label_mcp.McpEndpoint:
    node = label_mcp.PrintNode(
        state_dir=state_dir,
        store_artwork=lambda source, name, mime_type: store_artwork_source(source, name, mime_type, state_dir),
        load_artwork=lambda artwork_id: load_artwork_source(artwork_id, state_dir),
        list_artwork=lambda: list_artwork_sources(state_dir),
        label_status=label_queue_status,
        submit_label=submit_once,
    )
    return label_mcp.McpEndpoint(label_mcp.LabelTools(node),
                                 lambda error: error.detail if isinstance(error, RequestError) else None)


MCP = mcp_endpoint()


def same_origin(origin: str | None, host: str | None) -> bool:
    """MCP over HTTP must refuse browser requests from other sites (DNS rebinding)."""
    if not origin:
        return True
    return bool(host) and origin in (f"https://{host}", f"http://{host}")


class LabelStudioHandler(SimpleHTTPRequestHandler):
    server_version = "FleetPrintNode/0.1"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def send_json(self, status: int, value: dict[str, Any]) -> None:
        body = json.dumps(value, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/mcp":
            # Stateless server: no server-initiated stream to offer.
            self.send_response(405)
            self.send_header("allow", "POST")
            self.send_header("content-length", "0")
            self.end_headers()
            return
        if self.path == "/api/status":
            status = label_queue_status()
            self.send_json(200, {"service": "fleet-print-node", "printerProfileId": PROFILE_ID, "label": status, "threeD": THREE_D.status()})
            return
        if self.path == "/api/artwork":
            self.send_json(200, {"items": list_artwork_sources()})
            return
        artwork_match = re.fullmatch(r"/api/artwork/([0-9a-f]{64})", self.path)
        if artwork_match is not None:
            try:
                item, source_path = load_artwork_source(artwork_match.group(1))
                length = source_path.stat().st_size
                self.send_response(200)
                self.send_header("content-type", str(item["mimeType"]))
                self.send_header("content-length", str(length))
                self.send_header("content-disposition", f'inline; filename="{str(item["name"]).replace(chr(34), "")}"')
                self.send_header("x-content-type-options", "nosniff")
                self.send_header("cache-control", "private, max-age=31536000, immutable")
                self.end_headers()
                with source_path.open("rb") as source:
                    shutil.copyfileobj(source, self.wfile)
            except RequestError as error:
                self.send_json(error.status, {"detail": error.detail})
            return
        super().do_GET()

    def handle_mcp(self) -> None:
        if not same_origin(self.headers.get("origin"), self.headers.get("host")):
            self.send_json(403, {"detail": "Cross-origin MCP requests are not allowed."})
            return
        if self.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            self.send_json(415, {"detail": "content-type must be application/json."})
            return
        length_text = self.headers.get("content-length")
        if length_text is None or not length_text.isdigit():
            self.send_json(411, {"detail": "content-length is required."})
            return
        length = int(length_text)
        if not 0 < length <= label_mcp.MAX_MCP_REQUEST_BYTES:
            self.send_json(413, {"detail": "The MCP request is too large. Upload large images to /api/artwork."})
            return
        response = MCP.handle(self.rfile.read(length))
        if response is None:
            self.send_response(202)
            self.send_header("content-length", "0")
            self.end_headers()
            return
        self.send_json(200, response)

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/mcp":
            self.handle_mcp()
            return
        if self.path == "/api/start-3d-existing":
            try:
                if self.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
                    raise AdapterError(415, "content-type must be application/json.")
                length = self.headers.get("content-length", "")
                if not length.isdigit():
                    raise AdapterError(411, "content-length is required.")
                if not 0 < int(length) <= 2048:
                    raise AdapterError(413, "The fixed 3D intent exceeds the request-size limit.")
                try:
                    value = json.loads(self.rfile.read(int(length)).decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as error:
                    raise AdapterError(400, "The request must be a UTF-8 JSON object.") from error
                result = THREE_D.start(value)
                self.send_json(202 if result["status"] == "started" else 502, result)
            except AdapterError as error:
                self.send_json(error.http_status, {
                    "accepted": False, "status": "blocked", "detail": error.detail,
                    "maxAttempts": 1, "attempts": 0, "physicalCompletion": "unknown",
                })
            except OSError:
                # A ledger write failure must not turn into another submission.
                self.send_json(503, {"accepted": False, "status": "blocked",
                                     "detail": "Private 3D state unavailable; do not retry without manual review."})
            return
        if self.path == "/api/artwork":
            try:
                content_type = self.headers.get("content-type", "").partition(";")[0].strip().lower()
                length_text = self.headers.get("content-length")
                if length_text is None or not length_text.isdigit():
                    raise RequestError(411, "content-length is required.")
                length = int(length_text)
                if length <= 0 or length > MAX_ARTWORK_BYTES:
                    raise RequestError(413, "The uploaded file is too large.")
                encoded_name = self.headers.get("x-artwork-name", "")
                item, created = store_artwork_source(
                    self.rfile.read(length),
                    unquote(encoded_name),
                    content_type,
                )
                self.send_json(201 if created else 200, {"item": item, "created": created})
            except RequestError as error:
                self.send_json(error.status, {"detail": error.detail})
            return
        if self.path != "/api/print-label-image":
            self.send_json(404, {"accepted": False, "state": "rejected", "detail": "Unknown operation."})
            return
        try:
            content_type = self.headers.get("content-type", "").partition(";")[0].strip().lower()
            if content_type != "application/json":
                raise RequestError(415, "content-type must be application/json.")
            length_text = self.headers.get("content-length")
            if length_text is None or not length_text.isdigit():
                raise RequestError(411, "content-length is required.")
            length = int(length_text)
            if length <= 0 or length > MAX_REQUEST_BYTES:
                raise RequestError(413, "The PrintIntent is outside the fixed request-size limit.")
            try:
                value = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise RequestError(400, "The request body is not valid UTF-8 JSON.") from error
            task_id, raster, metadata = validate_print_intent(value)
            queue = label_queue_status()
            if not queue["ready"]:
                raise RequestError(503, str(queue["detail"]))
            cups_request = submit_once(task_id, raster, metadata)
            self.send_json(202, {
                "taskId": task_id,
                "accepted": True,
                "state": "accepted",
                "detail": "CUPS accepted one label submission.",
                "cupsRequest": cups_request,
            })
        except RequestError as error:
            self.send_json(error.status, {"accepted": False, "state": "rejected", "detail": error.detail})


def main() -> None:
    if not (STATIC_DIR / "index.html").is_file():
        raise SystemExit(f"Thermal Label Studio build is missing: {STATIC_DIR / 'index.html'}")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), LabelStudioHandler)
    server.daemon_threads = True
    print(f"Fleet print node listening on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
