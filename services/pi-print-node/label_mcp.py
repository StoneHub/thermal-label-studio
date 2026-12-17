"""Agent tools for Thermal Label Studio, served by the Pi print node as MCP.

Agents reach these tools at ``https://<pi-host>/mcp`` (MCP Streamable HTTP,
stateless JSON responses). The tools cover the same artwork steps a person does
in the web editor: pick an uploaded image or PDF, crop it (optionally to a
detected shipping label, turned upright, or a QR code), scale it onto the fixed
4x6 label, preview the exact one-bit label, and print that exact preview once.

Image work needs Pillow (``python3-pil``), code detection needs pyzbar
(``python3-pyzbar``) and PDF pages need pdftoppm (``poppler-utils``). They load
lazily, so the label receiver keeps working when they are missing; the
affected tools report the missing package instead.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable


WIDTH = 800
HEIGHT = 1200
ROW_BYTES = WIDTH // 8
PBM_HEADER = f"P4\n{WIDTH} {HEIGHT}\n".encode("ascii")
DOTS_PER_INCH = 203.2  # The PM-241-BT prints 8 dots per millimetre.
DEFAULT_THRESHOLD = 168  # Matches the web editor's monochrome conversion.
SCAN_THRESHOLD = 128  # Bars and QR modules keep their true width at the midpoint gray.
MAX_SOURCE_PIXELS = 16_000_000
MAX_MCP_REQUEST_BYTES = 12 * 1024 * 1024
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
PREPARED_KEEP = 40
QUIET_ZONE_MODULES = 4
RASTER_MIME_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
UPLOAD_MIME_TYPES = RASTER_MIME_TYPES | {"application/pdf"}
PDF_DPI = 216  # Just above the printer's 203 dpi, like the web editor's 3x PDF pages.
PDF_SEARCH_PAGES = 6  # Pages searched for a label or QR code when no page is given.
PDF_TIMEOUT_SECONDS = 60  # Most one page may take: page size check plus render.
PDF_SEARCH_SECONDS = 90  # Most a search across a PDF's pages may take, all pages together.
INK_LEVEL = 160  # Gray below this counts as ink when looking for a label's outline.
SHA256 = re.compile(r"^[0-9a-f]{64}$")
TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,127}$")
BIT_COUNTS = tuple(bin(value).count("1") for value in range(256))
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "thermal-label-studio", "title": "Thermal Label Studio (Pi print node)", "version": "1.0.0"}

PUBLIC_BASE_URL = os.environ.get("FLEET_PRINT_PUBLIC_URL", "https://<pi-host>").rstrip("/")
INSTRUCTIONS = f"""Thermal Label Studio Pi print node: 4x6 inch (800 x 1200 dot) thermal labels.

Typical flows: print the shipping label from a return PDF, or blow up a return QR code from a screenshot.
1. Get the file onto the Pi. If you have a shell, upload it directly:
   curl -sS --data-binary @return.pdf -H 'content-type: application/pdf' -H 'x-artwork-name: return.pdf' {PUBLIC_BASE_URL}/api/artwork
   The JSON reply's item.id is the artworkId. Otherwise call artwork_upload with base64, or pick an existing upload from artwork_list.
2. label_prepare with crop "label" (the shipping label: the block around its bar codes, turned upright), crop "qr", or an explicit pixel crop. For a PDF it searches the first pages unless you pass page. It returns the exact label as an image and re-scans the finished label to prove its codes still read.
3. Show the preview to the user. Call label_print only when the user asked for a printed label. It prints the exact prepared label once; a repeated taskId is refused, so never retry with a new taskId after an uncertain result.
"""


class ToolError(Exception):
    """A tool-level failure reported to the agent as isError content."""


@dataclass(frozen=True)
class PrintNode:
    """The print-node operations the MCP tools call into."""

    state_dir: Path
    store_artwork: Callable[[bytes, str, str], tuple[dict[str, Any], bool]]
    load_artwork: Callable[[str], tuple[dict[str, Any], Path]]
    list_artwork: Callable[[], list[dict[str, Any]]]
    label_status: Callable[[], dict[str, Any]]
    submit_label: Callable[[str, bytes, dict[str, Any]], str]


# ---------------------------------------------------------------------------
# Image work
# ---------------------------------------------------------------------------

_image_lock = threading.Lock()


def _pillow():
    try:
        from PIL import Image, ImageOps
    except ImportError as error:  # pragma: no cover - depends on the Pi's packages
        raise ToolError("Image tools need Pillow on the Pi (apt package python3-pil).") from error
    Image.MAX_IMAGE_PIXELS = MAX_SOURCE_PIXELS
    return Image, ImageOps


def _zbar():
    try:
        from pyzbar import pyzbar
    except ImportError as error:  # pragma: no cover - depends on the Pi's packages
        raise ToolError("QR detection needs pyzbar on the Pi (apt package python3-pyzbar).") from error
    return pyzbar


# EXIF orientation -> the transpose that shows the image upright (as ImageOps.exif_transpose).
_EXIF_TRANSPOSE = {2: "FLIP_LEFT_RIGHT", 3: "ROTATE_180", 4: "FLIP_TOP_BOTTOM", 5: "TRANSPOSE",
                   6: "ROTATE_270", 7: "TRANSVERSE", 8: "ROTATE_90"}


def pdf_page_count(path: Path, deadline: float | None = None) -> int:
    """Number of pages in a PDF, from pdfinfo."""
    output = _poppler("pdfinfo", [str(path)], deadline).decode("utf-8", errors="replace")
    match = re.search(r"^Pages:\s+(\d+)", output, re.MULTILINE)
    if not match:
        raise ToolError("The PDF's page count could not be read.")
    return int(match.group(1))


def _seconds_left(deadline: float | None) -> float:
    """Time a poppler call may take: PDF_TIMEOUT_SECONDS, or less when a deadline is nearer."""
    if deadline is None:
        return PDF_TIMEOUT_SECONDS
    left = deadline - time.monotonic()
    if left <= 0:
        raise ToolError("Reading the PDF took too long. Pass page to look at a single page.")
    return min(PDF_TIMEOUT_SECONDS, left)


def _poppler(tool: str, arguments: list[str], deadline: float | None = None) -> bytes:
    executable = shutil.which(tool)
    if executable is None:
        raise ToolError("PDF pages need poppler-utils on the Pi (apt package poppler-utils).")
    timeout = _seconds_left(deadline)
    try:
        done = subprocess.run([executable, *arguments], capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as error:
        raise ToolError("The PDF took too long to read.") from error
    if done.returncode != 0:
        raise ToolError("The PDF could not be read.")
    return done.stdout


def pdf_page_pixels(path: Path, page: int, deadline: float | None = None) -> tuple[int, int]:
    """Width and height in pixels of one PDF page at PDF_DPI, before rotation, from pdfinfo's MediaBox.

    pdftoppm renders the MediaBox, so this is the size it would draw, known
    without drawing anything.
    """
    output = _poppler("pdfinfo", ["-box", "-f", str(page), "-l", str(page), str(path)], deadline).decode("utf-8", errors="replace")
    match = re.search(rf"^Page\s+{page}\s+MediaBox:\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)", output, re.MULTILINE)
    try:
        left, bottom, right, top = (float(value) for value in match.groups())  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        raise ToolError("The PDF page's size could not be read.") from None
    if not all(math.isfinite(value) for value in (left, bottom, right, top)):
        raise ToolError("The PDF page's size could not be read.")
    width, height = (max(1, round(abs(extent) / 72 * PDF_DPI)) for extent in (right - left, top - bottom))
    return width, height


def render_pdf_page(path: Path, page: int, deadline: float | None = None):
    """Render one PDF page to 8-bit gray at PDF_DPI with pdftoppm.

    The page's size is checked before rendering, and pdftoppm is held to that
    size, so an oversized page is refused without ever being drawn.
    """
    Image, _ = _pillow()
    if deadline is None:
        deadline = time.monotonic() + PDF_TIMEOUT_SECONDS
    width, height = pdf_page_pixels(path, page, deadline)
    if width * height > MAX_SOURCE_PIXELS:
        raise ToolError(f"The PDF page is larger than {MAX_SOURCE_PIXELS // 1_000_000} megapixels at {PDF_DPI} dpi.")
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "page"
        # -scale-to-x/-y are the unrotated page's axes, the same ones pdfinfo reports.
        _poppler("pdftoppm", ["-gray", "-r", str(PDF_DPI), "-scale-to-x", str(width), "-scale-to-y", str(height),
                              "-f", str(page), "-l", str(page), "-singlefile", str(path), str(target)], deadline)
        rendered = target.with_suffix(".pgm")
        try:
            with Image.open(rendered) as opened:
                if opened.width * opened.height > MAX_SOURCE_PIXELS:
                    raise ToolError(f"The PDF page is larger than {MAX_SOURCE_PIXELS // 1_000_000} megapixels at {PDF_DPI} dpi.")
                return opened.convert("L")
        except ToolError:
            raise
        except Exception as error:
            raise ToolError("The PDF page could not be rendered.") from error


def load_gray(path: Path, mime_type: str, page: int = 1, deadline: float | None = None):
    """Decode an upload (raster image, or one PDF page) to 8-bit gray on white paper.

    The Pi Zero has little memory, so this never holds more than the decoded
    source plus one-byte-per-pixel planes: JPEGs decode straight to gray, and
    transparency is flattened from the source's own alpha channel.
    """
    if mime_type == "application/pdf":
        return render_pdf_page(path, page, deadline)
    if mime_type not in RASTER_MIME_TYPES:
        raise ToolError("Only PNG, JPEG, WebP, GIF and PDF uploads can be prepared by agents. Use the web editor for SVG.")
    Image, _ = _pillow()
    try:
        with Image.open(path) as opened:
            if opened.width * opened.height > MAX_SOURCE_PIXELS:
                raise ToolError(f"The image is larger than {MAX_SOURCE_PIXELS // 1_000_000} megapixels.")
            if getattr(opened, "is_animated", False):
                opened.seek(0)
            orientation = opened.getexif().get(0x0112)
            if opened.format == "JPEG":
                opened.draft("L", opened.size)
            source = opened
            if source.mode == "P":
                source = source.convert("RGBA" if "transparency" in source.info else "RGB")
            if source.mode in ("RGBA", "LA", "PA"):
                gray = Image.new("L", source.size, 255)
                gray.paste(source.convert("L"), mask=source.getchannel("A"))
            else:
                gray = source.convert("L")
            del source
    except ToolError:
        raise
    except Exception as error:  # Pillow raises several unrelated types for bad files.
        raise ToolError("The upload could not be decoded as an image.") from error
    method = _EXIF_TRANSPOSE.get(orientation)
    return gray.transpose(getattr(Image.Transpose, method)) if method else gray


def _black_run(gray, x: int, y: int, limit: int, threshold: int) -> int:
    run = 0
    while run < limit and gray.getpixel((x + run, y)) < threshold:
        run += 1
    return run


def module_size(gray, left: int, top: int, side: float, threshold: int = 128) -> float:
    """Estimate QR module size from the top row of the top-left finder pattern.

    That row is a solid black run seven modules long. Falls back to a version 3
    symbol (29 modules) when the run cannot be measured, for example on a
    rotated code.
    """
    width, height = gray.size
    limit = max(1, min(int(side), width - left))
    runs = []
    for dy in range(max(1, int(side / 60))):
        y = top + dy
        if not 0 <= y < height:
            break
        for dx in (0, 1, 2):
            x = left + dx
            if x < width and gray.getpixel((x, y)) < threshold:
                runs.append(_black_run(gray, x, y, limit, threshold) + dx)
                break
    if runs:
        runs.sort()
        size = runs[len(runs) // 2] / 7
        if side / 177 <= size <= side / 21:
            return size
    return side / 29


def find_qr_codes(gray) -> list[dict[str, Any]]:
    """Find QR codes and the crop (with quiet zone) that keeps each one."""
    pyzbar = _zbar()
    Image, _ = _pillow()
    # A quick pass at 1600 px finds most codes; full resolution is the fallback for tiny ones.
    scales = [1.0]
    if max(gray.size) > 1600:
        scales.insert(0, 1600 / max(gray.size))
    for scale in scales:
        candidate = gray if scale == 1.0 else gray.resize(
            (max(1, round(gray.width * scale)), max(1, round(gray.height * scale))), Image.Resampling.BILINEAR)
        found = pyzbar.decode(candidate, symbols=[pyzbar.ZBarSymbol.QRCODE])
        if found:
            break
    else:
        return []
    codes = []
    for symbol in found:
        points = [(point.x / scale, point.y / scale) for point in symbol.polygon] or [
            (symbol.rect.left / scale, symbol.rect.top / scale),
            ((symbol.rect.left + symbol.rect.width) / scale, (symbol.rect.top + symbol.rect.height) / scale),
        ]
        left = min(x for x, _ in points)
        top = min(y for _, y in points)
        right = max(x for x, _ in points)
        bottom = max(y for _, y in points)
        side = max(right - left, bottom - top)
        module = module_size(gray, math.floor(left), math.floor(top), side)
        margin = module * QUIET_ZONE_MODULES
        crop_left = max(0, math.floor(left - margin))
        crop_top = max(0, math.floor(top - margin))
        crop_right = min(gray.width, math.ceil(right + margin))
        crop_bottom = min(gray.height, math.ceil(bottom + margin))
        codes.append({
            "data": symbol.data.decode("utf-8", errors="replace"),
            "box": {"x": math.floor(left), "y": math.floor(top),
                    "width": math.ceil(right) - math.floor(left), "height": math.ceil(bottom) - math.floor(top)},
            "crop": {"x": crop_left, "y": crop_top, "width": crop_right - crop_left, "height": crop_bottom - crop_top},
            "modulePixels": round(module, 2),
        })
    codes.sort(key=lambda code: code["box"]["width"] * code["box"]["height"], reverse=True)
    return codes


# zbar orientation -> clockwise quarter turn that stands the code upright.
_ORIENTATION_TURNS = {"UP": 0, "RIGHT": 270, "DOWN": 180, "LEFT": 90}
_INK_RUN = re.compile(rb"\xff+")


def _symbol_box(symbol, scale: float) -> tuple[float, float, float, float]:
    points = [(point.x, point.y) for point in symbol.polygon] or [
        (symbol.rect.left, symbol.rect.top), (symbol.rect.left + symbol.rect.width, symbol.rect.top + symbol.rect.height)]
    return (min(x for x, _ in points) / scale, min(y for _, y in points) / scale,
            (max(x for x, _ in points) + 1) / scale, (max(y for _, y in points) + 1) / scale)


def scan_codes(gray) -> list[dict[str, Any]]:
    """Every code zbar reads, with its box in source pixels and the turn that reads it upright."""
    pyzbar = _zbar()
    Image, _ = _pillow()
    scales = [1.0]
    if max(gray.size) > 1600:
        scales.insert(0, 1600 / max(gray.size))
    found: list[dict[str, Any]] = []
    for scale in scales:
        candidate = gray if scale == 1.0 else gray.resize(
            (max(1, round(gray.width * scale)), max(1, round(gray.height * scale))), Image.Resampling.BILINEAR)
        found = [{
            "type": symbol.type,
            "data": symbol.data.decode("utf-8", errors="replace"),
            "linear": symbol.type not in ("QRCODE", "SQCODE"),
            "turn": _ORIENTATION_TURNS.get(str(getattr(symbol, "orientation", None))),
            "box": _symbol_box(symbol, scale),
        } for symbol in pyzbar.decode(candidate)]
        if any(code["linear"] for code in found):
            break
    return found


def _even(values: list[int]) -> bool:
    """True when the values vary by less than half their mean."""
    if len(values) < 2:
        return False
    mean = sum(values) / len(values)
    return math.sqrt(max(0.0, sum(value * value for value in values) / len(values) - mean * mean)) <= mean * 0.5


def dashed_lines(ink: bytes, width: int, height: int) -> list[int]:
    """Rows of a 0/255 ink mask that form a thin dashed cut line across most of the page.

    Text rows also break into many short runs, so a dashed line must be thin,
    have clear space above and below, and have even dashes and even gaps.
    """
    counts = [0] * height
    dashed = [False] * height
    for line in range(height):
        row = ink[line * width:(line + 1) * width]
        counts[line] = dark = row.count(255)
        if dark < 12:
            continue
        runs = [(match.start(), match.end()) for match in _INK_RUN.finditer(row)]
        if len(runs) < 12:
            continue
        lengths = [end - start for start, end in runs]
        gaps = [runs[index + 1][0] - runs[index][1] for index in range(len(runs) - 1)]
        span = runs[-1][1] - runs[0][0]
        dashed[line] = (span >= width * 0.5 and span * 0.15 <= dark <= span * 0.85
                        and max(lengths) <= max(4, width * 0.03) and _even(lengths) and _even(gaps))
    thin = max(2, round(height * 0.003))
    clear = max(2, round(height * 0.004))
    lines: list[int] = []
    start = 0
    while start < height:
        if not dashed[start]:
            start += 1
            continue
        end = start
        while end + 1 < height and dashed[end + 1]:
            end += 1
        peak = max(counts[start:end + 1])
        quiet = lambda line: line < 0 or line >= height or counts[line] < peak * 0.2  # noqa: E731
        if end - start + 1 <= thin and quiet(start - clear) and quiet(end + clear):
            lines.extend(range(start, end + 1))
        start = end + 1
    return lines


def _spans(lines: list[int], size: int) -> list[tuple[int, int]]:
    spans, start = [], 0
    for line in [*lines, size]:
        if line > start:
            spans.append((start, line))
        start = line + 1
    return spans or [(0, size)]


def _center_inside(box, region) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return region[0] <= x < region[2] and region[1] <= y < region[3]


def locate_shipping_label(gray, codes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Find the shipping label around the bar codes and the turn that stands it upright.

    Mirrors the web editor's Find label: dashed rows split the page into bands,
    the label's band holds the most bar code area, and dashed columns inside
    that band close the cut box. A label fenced by cut lines is all the ink
    inside them; otherwise it is the block of ink connected to the bar codes
    (gaps under about a tenth of an inch on a letter page join). The bar codes read the same way as the label's
    text, so a vote weighted by size gives the turn; without one, a landscape
    block is most likely a quarter turn.
    """
    Image, _ = _pillow()
    from PIL import ImageChops, ImageDraw, ImageFilter
    linear = [code for code in codes if code["linear"]]
    if not linear:
        return None
    width, height = gray.size
    ink = gray.point(lambda value: 255 if value < INK_LEVEL else 0)
    ink_bytes = ink.tobytes()
    rows = dashed_lines(ink_bytes, width, height)

    def best_region(regions):
        scored = [(sum((code["box"][2] - code["box"][0]) * (code["box"][3] - code["box"][1])
                       for code in linear if _center_inside(code["box"], region)), index, region)
                  for index, region in enumerate(regions)]
        return max(scored, key=lambda item: (item[0], -item[1]))[2]

    band = best_region([(0, top, width, bottom) for top, bottom in _spans(rows, height)])
    # Cut boxes have short sides, so dashed columns are measured within the band.
    band_ink = ink.crop(band)
    columns = dashed_lines(band_ink.transpose(Image.Transpose.TRANSPOSE).tobytes(), band_ink.height, width)
    region = best_region([(left, band[1], right, band[3]) for left, right in _spans(columns, width)])
    anchors = [code for code in linear if _center_inside(code["box"], region)]
    # Cut lines are left out of the label, with a couple of pixels either side for their soft edges.
    sub = ink.crop(region)
    draw = ImageDraw.Draw(sub)
    for row in rows:
        if region[1] - 2 <= row < region[3] + 2:
            draw.rectangle([(0, row - region[1] - 2), (sub.width, row - region[1] + 2)], fill=0)
    for column in columns:
        if region[0] - 2 <= column < region[2] + 2:
            draw.rectangle([(column - region[0] - 2, 0), (column - region[0] + 2, sub.height)], fill=0)
    box = None
    if region[1] > 0 and region[3] < height:
        # Fenced by cut lines above and below: the label is everything inside them, because its
        # address block can stand apart from the bar codes in white space.
        cut_rows = [ink_bytes[y * width + region[0]:y * width + region[2]] for y in (region[1] - 1, region[3])]
        edges = [index for row in cut_rows for index in (row.find(255), row.rfind(255)) if index >= 0]
        cut_left, cut_right = (min(edges), max(edges) + 1) if edges else (0, sub.width)
        inside = sub.crop((cut_left, 0, cut_right, sub.height)).getbbox()
        if inside:
            box = (region[0] + cut_left + inside[0], region[1] + inside[1],
                   region[0] + cut_left + inside[2], region[1] + inside[3])
    if box is None:
        cell = max(2, round(max(width, height) / 400))
        inked = sub.reduce(cell).point(lambda value: 255 if value > 0 else 0)
        reach = max(1, math.ceil(max(width, height) * 0.008 / cell))
        grown = inked.filter(ImageFilter.MaxFilter(2 * reach + 1))
        for code in anchors:
            left, top, right, bottom = code["box"]
            for cy in range(max(0, int((top - region[1]) // cell)), min(grown.height, int((bottom - region[1]) // cell) + 1)):
                for cx in range(max(0, int((left - region[0]) // cell)), min(grown.width, int((right - region[0]) // cell) + 1)):
                    if grown.getpixel((cx, cy)) == 255:
                        ImageDraw.floodfill(grown, (cx, cy), 128)
        component = grown.point(lambda value: 255 if value == 128 else 0)
        block = ImageChops.darker(component, inked).getbbox()
        if block:
            box = (region[0] + block[0] * cell, region[1] + block[1] * cell,
                   min(region[2], region[0] + block[2] * cell), min(region[3], region[1] + block[3] * cell))
        else:
            box = (min(code["box"][0] for code in anchors), min(code["box"][1] for code in anchors),
                   max(code["box"][2] for code in anchors), max(code["box"][3] for code in anchors))
    margin = max(2, round(max(width, height) * 0.006))
    left = max(region[0], math.floor(box[0] - margin))
    top = max(region[1], math.floor(box[1] - margin))
    right = min(region[2], math.ceil(box[2] + margin))
    bottom = min(region[3], math.ceil(box[3] + margin))
    votes: dict[int, float] = {}
    for code in anchors:
        if code["turn"] is not None:
            weight = max(code["box"][2] - code["box"][0], code["box"][3] - code["box"][1])
            votes[code["turn"]] = votes.get(code["turn"], 0.0) + weight
    if votes:
        turn, from_codes = max(votes, key=votes.get), True
    else:
        turn, from_codes = (90 if right - left > bottom - top else 0), False
    return {
        "crop": {"x": left, "y": top, "width": right - left, "height": bottom - top},
        "rotation": turn,
        "rotationFromBarcodes": from_codes,
        "barcodes": [{"type": code["type"], "data": code["data"]} for code in anchors],
    }


def _rotation_for(crop_width: int, crop_height: int, rotation: Any) -> int:
    if rotation in (None, "auto"):
        upright = min(WIDTH / crop_width, HEIGHT / crop_height)
        turned = min(WIDTH / crop_height, HEIGHT / crop_width)
        return 90 if turned > upright * 1.02 else 0
    if rotation in (0, 90, 180, 270):
        return int(rotation)
    raise ToolError("rotation must be 0, 90, 180, 270 or \"auto\".")


def render_label(gray, crop: dict[str, int], rotation: Any = "auto", scale_percent: float = 100,
                 threshold: int = DEFAULT_THRESHOLD) -> tuple[bytes, dict[str, Any]]:
    """Crop, rotate and scale onto the 800 x 1200 label; return a PBM raster (set bit = black)."""
    Image, _ = _pillow()
    if not 10 <= scale_percent <= 100:
        raise ToolError("scalePercent must be between 10 and 100.")
    if not isinstance(threshold, int) or not 1 <= threshold <= 254:
        raise ToolError("threshold must be an integer between 1 and 254.")
    x, y, width, height = crop["x"], crop["y"], crop["width"], crop["height"]
    if width <= 0 or height <= 0 or x < 0 or y < 0 or x + width > gray.width or y + height > gray.height:
        raise ToolError(f"crop must stay inside the {gray.width} x {gray.height} image.")
    turn = _rotation_for(width, height, rotation)
    kept = gray.crop((x, y, x + width, y + height))
    if turn:
        # Labels turn clockwise, like the web editor. PIL's transposes turn counterclockwise.
        kept = kept.transpose({90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                               270: Image.Transpose.ROTATE_90}[turn])
    scale = min(WIDTH / kept.width, HEIGHT / kept.height) * scale_percent / 100
    size = (max(1, round(kept.width * scale)), max(1, round(kept.height * scale)))
    resample = Image.Resampling.BILINEAR if scale >= 1 else Image.Resampling.LANCZOS
    placed = kept.resize(size, resample)
    label = Image.new("L", (WIDTH, HEIGHT), 255)
    label.paste(placed, ((WIDTH - size[0]) // 2, (HEIGHT - size[1]) // 2))
    raster = label.point(lambda value: 255 if value < threshold else 0, "1").tobytes()
    info = {
        "crop": {"x": x, "y": y, "width": width, "height": height},
        "rotation": turn,
        "scalePercent": scale_percent,
        "threshold": threshold,
        "dotsPerSourcePixel": round(scale, 3),
        "printedInches": {"width": round(size[0] / DOTS_PER_INCH, 2), "height": round(size[1] / DOTS_PER_INCH, 2)},
    }
    return raster, info


def raster_image(raster: bytes):
    """The label as an 8-bit image: black ink on white paper."""
    Image, _ = _pillow()
    return Image.frombytes("1", (WIDTH, HEIGHT), bytes(byte ^ 0xFF for byte in raster)).convert("L")


def preview_png(raster: bytes) -> bytes:
    buffer = io.BytesIO()
    raster_image(raster).convert("1").save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def black_pixels(raster: bytes) -> int:
    return sum(BIT_COUNTS[byte] for byte in raster)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def _crop_schema() -> dict[str, Any]:
    return {
        "oneOf": [
            {"type": "string", "enum": ["label", "qr", "full"],
             "description": ("\"label\" crops to the detected shipping label (the block around its bar codes) and turns "
                             "it upright; \"qr\" crops to the detected QR code plus its quiet zone; \"full\" keeps the "
                             "whole image or page.")},
            {"type": "object", "description": "Pixel rectangle in the original image.",
             "properties": {name: {"type": "integer", "minimum": 0 if name in ("x", "y") else 1}
                            for name in ("x", "y", "width", "height")},
             "required": ["x", "y", "width", "height"], "additionalProperties": False},
        ],
    }


_PAGE_SCHEMA = {"type": "integer", "minimum": 1, "description": (
    "PDF page, from 1. When omitted, PDF searches check the first pages for a match; other uses take page 1.")}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "printer_status",
        "title": "Label printer status",
        "description": "Report whether the Phomemo PM-241-BT 4x6 label printer on the Pi is configured, connected and ready.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "artwork_list",
        "title": "List uploaded artwork",
        "description": "List recent uploads (the web editor's Recent uploads), newest first. Each id is an artworkId for the other tools.",
        "inputSchema": {"type": "object", "properties": {
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "artwork_upload",
        "title": "Upload artwork",
        "description": ("Store an image (PNG, JPEG, WebP or GIF) or a PDF, up to 8 MB, on the Pi and return its artworkId. "
                        "Equal bytes deduplicate. If you have a shell, prefer the curl upload in the server instructions; "
                        "it avoids putting base64 in the conversation."),
        "inputSchema": {"type": "object", "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 255, "description": "File name, for example return-qr.png."},
            "mimeType": {"type": "string", "enum": sorted(UPLOAD_MIME_TYPES)},
            "dataBase64": {"type": "string", "description": "The file's bytes, base64 encoded."},
        }, "required": ["name", "mimeType", "dataBase64"], "additionalProperties": False},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "artwork_find_qr",
        "title": "Find QR codes",
        "description": ("Find QR codes in an uploaded image or PDF page. Returns each code's decoded text, its pixel box, "
                        "and the crop that keeps the four-module quiet zone scanners need, largest code first."),
        "inputSchema": {"type": "object", "properties": {
            "artworkId": {"type": "string", "pattern": "^[0-9a-f]{64}$"}, "page": _PAGE_SCHEMA},
            "required": ["artworkId"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "artwork_find_label",
        "title": "Find a shipping label",
        "description": ("Find the shipping label in an uploaded image or PDF (for example a return page with the label "
                        "between dashed cut lines). Returns the page, the pixel crop around the label, the clockwise "
                        "rotation that stands it upright (read from its bar codes) and the bar codes it holds."),
        "inputSchema": {"type": "object", "properties": {
            "artworkId": {"type": "string", "pattern": "^[0-9a-f]{64}$"}, "page": _PAGE_SCHEMA},
            "required": ["artworkId"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "label_prepare",
        "title": "Crop, scale and preview a label",
        "description": ("Crop an uploaded image or PDF page, scale it onto the 4x6 label and return the exact one-bit label "
                        "as an image with a preparedId. crop \"label\" keeps the shipping label and turns it upright; "
                        "scalePercent 100 is the largest size that fits, so crop \"qr\" with scalePercent 100 blows a QR "
                        "code up as large as it can print. For label and QR crops the finished label is scanned again and "
                        "codeCheck reports whether its codes still read. Nothing prints."),
        "inputSchema": {"type": "object", "properties": {
            "artworkId": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "crop": _crop_schema(),
            "page": _PAGE_SCHEMA,
            "qrIndex": {"type": "integer", "minimum": 0, "default": 0, "description": "Which detected code to keep when crop is \"qr\" (0 is the largest)."},
            "scalePercent": {"type": "number", "minimum": 10, "maximum": 100, "default": 100},
            "rotation": {"oneOf": [{"type": "integer", "enum": [0, 90, 180, 270]}, {"type": "string", "enum": ["auto"]}],
                         "default": "auto", "description": ("Clockwise quarter turns. \"auto\" uses the label's own turn for crop "
                                                                "\"label\", and otherwise turns wide crops sideways when that prints larger.")},
            "threshold": {"type": "integer", "minimum": 1, "maximum": 254, "default": DEFAULT_THRESHOLD,
                          "description": "Gray level below which a dot prints black (default 168, or 128 for crop \"label\" or \"qr\"). Raise it for faint artwork."},
        }, "required": ["artworkId"], "additionalProperties": False},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "label_print",
        "title": "Print a prepared label",
        "description": ("Print one physical label from a label_prepare preparedId, exactly as previewed. Only call this when "
                        "the user asked for a printed label. Each taskId prints at most once: a repeated taskId is refused, "
                        "and after an uncertain result do not retry with a new taskId; ask the user to check the printer."),
        "inputSchema": {"type": "object", "properties": {
            "preparedId": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "taskId": {"type": "string", "pattern": TASK_ID.pattern,
                       "description": "Caller-unique id, 8-128 characters of letters, digits, dot, dash or underscore."},
        }, "required": ["preparedId", "taskId"], "additionalProperties": False},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    },
]


def _require(arguments: dict[str, Any], name: str, kind: type, pattern: re.Pattern[str] | None = None) -> Any:
    value = arguments.get(name)
    if not isinstance(value, kind) or isinstance(value, bool):
        raise ToolError(f"{name} is required.")
    if pattern is not None and pattern.fullmatch(value) is None:
        raise ToolError(f"{name} has an invalid format.")
    return value


def _summary(item: dict[str, Any]) -> dict[str, Any]:
    return {key: item.get(key) for key in ("id", "name", "mimeType", "size", "uploadedAt")}


class LabelTools:
    def __init__(self, node: PrintNode) -> None:
        self.node = node

    @property
    def prepared_dir(self) -> Path:
        return self.node.state_dir / "prepared"

    @staticmethod
    def known(name: str) -> bool:
        return name in {tool["name"] for tool in TOOLS}

    def call(self, name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return getattr(self, f"tool_{name}")(arguments)

    def tool_printer_status(self, arguments: dict[str, Any]):
        return {"printerProfileId": "phomemo-pm241bt-4x6", "label": self.node.label_status()}, []

    def tool_artwork_list(self, arguments: dict[str, Any]):
        limit = arguments.get("limit", 10)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 50:
            raise ToolError("limit must be between 1 and 50.")
        return {"items": [_summary(item) for item in self.node.list_artwork()[:limit]]}, []

    def tool_artwork_upload(self, arguments: dict[str, Any]):
        name = _require(arguments, "name", str)
        mime_type = _require(arguments, "mimeType", str)
        if mime_type not in UPLOAD_MIME_TYPES:
            raise ToolError("mimeType must be image/png, image/jpeg, image/webp, image/gif or application/pdf.")
        try:
            data = base64.b64decode(_require(arguments, "dataBase64", str), validate=True)
        except (binascii.Error, ValueError) as error:
            raise ToolError("dataBase64 is not valid base64.") from error
        if len(data) > MAX_UPLOAD_BYTES:
            raise ToolError("The file is larger than 8 MB. Upload it with curl to /api/artwork instead.")
        item, created = self.node.store_artwork(data, name, mime_type)
        return {"artworkId": item["id"], "created": created, "item": _summary(item)}, []

    def _source(self, artwork_id: str) -> tuple[dict[str, Any], Path]:
        try:
            return self.node.load_artwork(artwork_id)
        except Exception as error:
            raise ToolError("No upload has that artworkId. Use artwork_list or artwork_upload.") from error

    @staticmethod
    def _page_argument(arguments: dict[str, Any]) -> int | None:
        page = arguments.get("page")
        if page is not None and (not isinstance(page, int) or isinstance(page, bool) or page < 1):
            raise ToolError("page must be a whole number from 1.")
        return page

    def _pages(self, item: dict[str, Any], path: Path, page: int | None, search: bool, deadline: float | None = None) -> list[int]:
        """Pages to look at: the one asked for, or for a PDF search the first few."""
        if item.get("mimeType") != "application/pdf":
            if page not in (None, 1):
                raise ToolError("page applies only to PDF uploads.")
            return [1]
        count = pdf_page_count(path, deadline)
        if page is not None:
            if page > count:
                raise ToolError(f"The PDF has {count} page(s).")
            return [page]
        return list(range(1, min(count, PDF_SEARCH_PAGES) + 1)) if search else [1]

    def _search(self, artwork_id: str, page: int | None, finder: Callable[[Any], Any]):
        """Load each candidate page and return (item, page, gray, found) for the first page where finder finds something."""
        item, path = self._source(artwork_id)
        mime_type = str(item.get("mimeType", ""))
        # One limit for the whole search, so a PDF of slow pages cannot hold the Pi for minutes.
        deadline = time.monotonic() + PDF_SEARCH_SECONDS
        pages = self._pages(item, path, page, search=True, deadline=deadline)
        gray = None
        for number in pages:
            if number != pages[0]:
                _seconds_left(deadline)
            gray = load_gray(path, mime_type, number, deadline)
            found = finder(gray)
            if found:
                return item, number, gray, found
        return item, pages[-1], gray, None

    def _locked(self):
        if not _image_lock.acquire(timeout=90):
            raise ToolError("The Pi is busy preparing another image. Try again in a minute.")
        return _image_lock

    def tool_artwork_find_qr(self, arguments: dict[str, Any]):
        artwork_id = _require(arguments, "artworkId", str, SHA256)
        page = self._page_argument(arguments)
        lock = self._locked()
        try:
            _, number, gray, codes = self._search(artwork_id, page, find_qr_codes)
            size = {"width": gray.width, "height": gray.height}
        finally:
            lock.release()
        return {"artworkId": artwork_id, "page": number, "imageSize": size, "codes": codes or []}, []

    def tool_artwork_find_label(self, arguments: dict[str, Any]):
        artwork_id = _require(arguments, "artworkId", str, SHA256)
        page = self._page_argument(arguments)
        lock = self._locked()
        try:
            _, number, gray, label = self._search(artwork_id, page, lambda gray: locate_shipping_label(gray, scan_codes(gray)))
            size = {"width": gray.width, "height": gray.height}
        finally:
            lock.release()
        return {"artworkId": artwork_id, "page": number, "imageSize": size, "label": label}, []

    def tool_label_prepare(self, arguments: dict[str, Any]):
        artwork_id = _require(arguments, "artworkId", str, SHA256)
        crop_request = arguments.get("crop", "full")
        page = self._page_argument(arguments)
        scale_percent = arguments.get("scalePercent", 100)
        if not isinstance(scale_percent, (int, float)) or isinstance(scale_percent, bool):
            raise ToolError("scalePercent must be a number.")
        # Bars and QR modules keep their true size at the midpoint; other artwork uses the editor's darker default.
        threshold = arguments.get("threshold", SCAN_THRESHOLD if crop_request in ("label", "qr") else DEFAULT_THRESHOLD)
        rotation = arguments.get("rotation", "auto")
        qr_index = arguments.get("qrIndex", 0)
        if not isinstance(qr_index, int) or isinstance(qr_index, bool) or qr_index < 0:
            raise ToolError("qrIndex must be a non-negative integer.")
        lock = self._locked()
        try:
            qr = label = None
            if crop_request == "qr":
                item, number, gray, codes = self._search(artwork_id, page, find_qr_codes)
                if not codes:
                    raise ToolError("No QR code was found. Pass an explicit pixel crop instead.")
                if qr_index >= len(codes):
                    raise ToolError(f"Only {len(codes)} QR code(s) were found.")
                qr = codes[qr_index]
                crop = qr["crop"]
            elif crop_request == "label":
                item, number, gray, label = self._search(artwork_id, page, lambda gray: locate_shipping_label(gray, scan_codes(gray)))
                if not label:
                    raise ToolError("No shipping label (no bar codes) was found. Try crop \"qr\" or an explicit pixel crop.")
                crop = label["crop"]
                if rotation in (None, "auto"):
                    rotation = label["rotation"]
            else:
                item, path = self._source(artwork_id)
                number = self._pages(item, path, page, search=False)[0]
                gray = load_gray(path, str(item.get("mimeType", "")), number)
                if crop_request == "full":
                    crop = {"x": 0, "y": 0, "width": gray.width, "height": gray.height}
                elif isinstance(crop_request, dict) and set(crop_request) == {"x", "y", "width", "height"} and all(
                        isinstance(crop_request[key], int) and not isinstance(crop_request[key], bool) for key in crop_request):
                    crop = dict(crop_request)
                else:
                    raise ToolError("crop must be \"label\", \"qr\", \"full\" or {x, y, width, height} in image pixels.")
            raster, info = render_label(gray, crop, rotation, float(scale_percent), threshold)
            del gray
            black = black_pixels(raster)
            if black == 0:
                raise ToolError("The prepared label is blank. Lower the threshold or choose a different crop.")
            code_check = None
            if qr is not None or label is not None:
                readback = scan_codes(raster_image(raster))
                expected = [qr["data"]] if qr is not None else [code["data"] for code in label["barcodes"]]
                read = {code["data"] for code in readback}
                count = sum(data in read for data in expected)
                code_check = {"expected": len(expected), "read": count, "readable": count == len(expected),
                              "upright": all(code["turn"] in (0, None) for code in readback if code["data"] in expected)}
                if qr is not None:
                    code_check["printedModuleDots"] = round(qr["modulePixels"] * info["dotsPerSourcePixel"], 1)
            png = preview_png(raster)
        finally:
            lock.release()
        pbm = PBM_HEADER + raster
        prepared_id = hashlib.sha256(pbm).hexdigest()
        metadata = {
            "preparedId": prepared_id,
            "artworkId": artwork_id,
            "artworkName": item.get("name"),
            **({"page": number} if item.get("mimeType") == "application/pdf" else {}),
            "printerProfileId": "phomemo-pm241bt-4x6",
            "blackPixelCount": black,
            "createdAt": datetime.now(timezone.utc).isoformat(),
            **info,
            **({"qr": {"data": qr["data"], "box": qr["box"]}} if qr else {}),
            **({"label": {"barcodes": len(label["barcodes"]), "rotationFromBarcodes": label["rotationFromBarcodes"]}} if label else {}),
            **({"codeCheck": code_check} if code_check else {}),
        }
        self._store_prepared(prepared_id, pbm, metadata)
        result = {**metadata, "note": "Show this preview to the user. label_print prints exactly this label."}
        image = {"type": "image", "mimeType": "image/png", "data": base64.b64encode(png).decode("ascii")}
        return result, [image]

    def _store_prepared(self, prepared_id: str, pbm: bytes, metadata: dict[str, Any]) -> None:
        directory = self.prepared_dir
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        for suffix, data in ((".pbm", pbm), (".json", json.dumps(metadata, sort_keys=True).encode("utf-8") + b"\n")):
            with tempfile.NamedTemporaryFile("wb", dir=directory, delete=False) as handle:
                handle.write(data)
                temporary = Path(handle.name)
            os.chmod(temporary, 0o600)
            temporary.replace(directory / f"{prepared_id}{suffix}")
        # Prepared labels are derived previews; keep only the newest few.
        dated = []
        for path in directory.glob("*.pbm"):
            try:
                dated.append((path.stat().st_mtime, path))
            except FileNotFoundError:  # Pruned by a concurrent prepare.
                continue
        stale = [path for _, path in sorted(dated, reverse=True)[PREPARED_KEEP:]]
        for path in stale:
            path.unlink(missing_ok=True)
            path.with_suffix(".json").unlink(missing_ok=True)

    def tool_label_print(self, arguments: dict[str, Any]):
        prepared_id = _require(arguments, "preparedId", str, SHA256)
        task_id = _require(arguments, "taskId", str, TASK_ID)
        pbm_path = self.prepared_dir / f"{prepared_id}.pbm"
        try:
            pbm = pbm_path.read_bytes()
            metadata = json.loads(pbm_path.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ToolError("No prepared label has that preparedId. Call label_prepare again.") from error
        if not pbm.startswith(PBM_HEADER) or len(pbm) != len(PBM_HEADER) + ROW_BYTES * HEIGHT \
                or hashlib.sha256(pbm).hexdigest() != prepared_id:
            raise ToolError("The prepared label failed its integrity check. Call label_prepare again.")
        raster = pbm[len(PBM_HEADER):]
        black = black_pixels(raster)
        if black == 0:
            raise ToolError("The prepared label is blank.")
        status = self.node.label_status()
        if not status.get("ready"):
            raise ToolError(f"The label printer is not ready: {status.get('detail')}")
        try:
            cups_request = self.node.submit_label(task_id, raster, {
                "documentId": f"mcp:{metadata.get('artworkId')}", "revision": None,
                "sha256": prepared_id, "blackPixelCount": black,
            })
        except Exception as error:
            detail = getattr(error, "detail", None)
            if isinstance(detail, str):
                raise ToolError(detail) from error
            # A timeout or I/O error can land after CUPS took the job. Never invite a second print.
            raise ToolError("The print outcome is unknown and this taskId is consumed. Do not retry with a new "
                            "taskId; ask the user to check the printer first.") from error
        return {
            "taskId": task_id, "printer": "phomemo-pm241bt", "status": "started", "maxAttempts": 1, "attempts": 1,
            "evidence": {"cupsRequest": cups_request, "preparedId": prepared_id},
            "physicalCompletion": "unknown",
        }, []


# ---------------------------------------------------------------------------
# MCP Streamable HTTP (stateless, JSON responses)
# ---------------------------------------------------------------------------

def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


class McpEndpoint:
    def __init__(self, tools: LabelTools, describe_error: Callable[[Exception], str | None] | None = None) -> None:
        self.tools = tools
        self.describe_error = describe_error or (lambda error: None)

    def handle(self, body: bytes) -> dict[str, Any] | list[dict[str, Any]] | None:
        try:
            message = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return _error(None, -32700, "Parse error")
        if isinstance(message, list):
            responses = [response for response in (self._one(item) for item in message) if response is not None]
            return responses or None
        return self._one(message)

    def _one(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Invalid Request")
        if "method" not in message:
            return None  # A client response; this server sends no requests.
        request_id = message.get("id")
        method = message["method"]
        params = message.get("params") or {}
        if "id" not in message:
            return None  # Notification, such as notifications/initialized.
        if not isinstance(params, dict):
            return _error(request_id, -32602, "params must be an object")
        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
            return {"jsonrpc": "2.0", "id": request_id, "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            }}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(arguments, dict):
                return _error(request_id, -32602, "tools/call needs a name and an arguments object")
            if not self.tools.known(name):
                return _error(request_id, -32602, f"Unknown tool: {name}")
            try:
                structured, extra = self.tools.call(name, arguments)
            except ToolError as error:
                return self._tool_error(request_id, str(error))
            except Exception as error:  # Report, never crash the receiver.
                return self._tool_error(request_id, self.describe_error(error) or f"{name} failed on the Pi.")
            content = [{"type": "text", "text": json.dumps(structured, indent=2)}, *extra]
            return {"jsonrpc": "2.0", "id": request_id, "result": {"content": content, "structuredContent": structured}}
        return _error(request_id, -32601, f"Method not found: {method}")

    @staticmethod
    def _tool_error(request_id: Any, detail: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id,
                "result": {"content": [{"type": "text", "text": detail}], "isError": True}}
