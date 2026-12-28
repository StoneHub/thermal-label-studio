"""Fail-closed, one-attempt start of reviewed files on the paired Geeetech M1.

No request controls URLs, paths, credentials, temperatures, motion or commands.
The service remains disabled until its root-owned manifest and systemd credential
are deliberately provisioned. OctoPrint administrators are trusted concurrent
writers: do not replace an approved file during a start (OctoPrint has no atomic
hash-conditioned start API).
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MANIFEST = Path('/etc/fleet-print-node/approved-3d-files.json')
SERIAL_ID = Path('/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0')
USB_ROOT = Path('/sys/bus/usb/devices')
TASK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{7,127}')
FILE_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,63}')
FILE_NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}\.gcode')
HEX256 = re.compile(r'[0-9a-f]{64}')
HEX160 = re.compile(r'[0-9a-f]{40}')
MAX_GCODE_BYTES = 16 * 1024 * 1024


class AdapterError(Exception):
    def __init__(self, http_status: int, detail: str):
        super().__init__(detail)
        self.http_status = http_status
        self.detail = detail


def object_value(value: Any) -> dict:
    if not isinstance(value, dict):
        raise AdapterError(503, 'Malformed OctoPrint or adapter configuration data.')
    return value


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class OctoPrint:
    """Only the fixed loopback API, no proxy, redirects, or transport retries."""
    def __init__(self, key: str):
        self._key = key
        self._opener = build_opener(ProxyHandler({}), NoRedirects())

    def _request(self, path: str, *, data: dict | None = None, limit: int = 1024 * 1024):
        request = Request('http://127.0.0.1:5000' + path,
                          headers={'X-Api-Key': self._key, 'Content-Type': 'application/json'},
                          data=json.dumps(data).encode() if data is not None else None)
        try:
            with self._opener.open(request, timeout=5) as response:
                if data is not None:
                    if response.status != 204:
                        raise AdapterError(502, 'OctoPrint did not confirm the one start request.')
                    return None
                if response.status != 200:
                    raise AdapterError(503, 'OctoPrint read failed.')
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise AdapterError(503, 'OctoPrint response exceeded the fixed limit.')
                return body
        except (HTTPError, URLError, HTTPException, OSError, ValueError) as error:
            # Neither backend error bodies nor exception text may expose the key.
            raise AdapterError(503, 'OctoPrint request failed; no automatic retry.') from error

    def _json(self, path: str) -> dict:
        try:
            return object_value(json.loads(self._request(path)))
        except (ValueError, TypeError) as error:
            raise AdapterError(503, 'OctoPrint returned invalid JSON.') from error

    def connection(self): return self._json('/api/connection')
    def printer(self): return self._json('/api/printer')
    def job(self): return self._json('/api/job')
    def profile(self, profile_id: str):
        return self._json('/api/printerprofiles/' + quote(profile_id, safe=''))
    def file_info(self, name: str):
        return self._json('/api/files/local/' + quote(name, safe=''))
    def file_bytes(self, name: str, size: int):
        # Never trust a refs.download URL returned by OctoPrint.
        return self._request('/downloads/files/local/' + quote(name, safe=''), limit=size)
    def start_existing(self, name: str):
        self._request('/api/files/local/' + quote(name, safe=''), data={'command': 'select', 'print': True})


def load_manifest(path: Path = MANIFEST) -> dict:
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise AdapterError(503, '3D manifest must be a root-owned, non-writable regular file.')
        if info.st_size > 65536:
            raise AdapterError(503, '3D manifest is too large.')
        return validate_manifest(json.loads(path.read_text(encoding='utf-8')))
    except (OSError, ValueError) as error:
        raise AdapterError(503, 'The private 3D manifest is unavailable or invalid.') from error


def validate_manifest(raw: Any) -> dict:
    value = object_value(raw)
    if type(value.get('schemaVersion')) is not int or value['schemaVersion'] != 1 or value.get('enabled') is not True:
        raise AdapterError(503, '3D adapter is disabled pending deployment approval.')
    if value.get('printerProfileId') != '_default' or value.get('model') != 'Geetech M1 Mini':
        raise AdapterError(503, 'The manifest does not identify the paired M1 profile.')
    if value.get('volume') != {'width': 100.0, 'depth': 110.0, 'height': 100.0}:
        raise AdapterError(503, 'The manifest does not match the verified M1 envelope.')
    files = object_value(value.get('files'))
    if not 1 <= len(files) <= 10:
        raise AdapterError(503, 'The approved 3D file list is missing or oversized.')
    for file_id, raw_entry in files.items():
        entry = object_value(raw_entry)
        if (not isinstance(file_id, str) or not FILE_ID.fullmatch(file_id)
                or not isinstance(entry.get('path'), str) or not FILE_NAME.fullmatch(entry['path'])
                or not isinstance(entry.get('sha256'), str) or not HEX256.fullmatch(entry['sha256'])
                or not isinstance(entry.get('octoprintSha1'), str) or not HEX160.fullmatch(entry['octoprintSha1'])
                or type(entry.get('size')) is not int or not 0 < entry['size'] <= MAX_GCODE_BYTES
                or entry.get('material') != 'PLA'):
            raise AdapterError(503, 'Invalid approved 3D file record.')
        if 'preheatTargets' in entry:
            targets = object_value(entry['preheatTargets'])
            if (set(targets) != {'bed', 'tool0'}
                    or type(targets['bed']) is not int or not 0 < targets['bed'] <= 50
                    or type(targets['tool0']) is not int or not 170 <= targets['tool0'] <= 215):
                raise AdapterError(503, 'Invalid reviewed M1 PLA preheat targets.')
    return value


def credential_client() -> OctoPrint:
    directory = os.environ.get('CREDENTIALS_DIRECTORY')
    if not directory:
        raise AdapterError(503, '3D OctoPrint systemd credential has not been provisioned.')
    try:
        path = Path(directory) / 'octoprint-api-key'
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > 256:
            raise AdapterError(503, '3D OctoPrint credential permissions or format are invalid.')
        key = path.read_text(encoding='ascii').strip()
        if re.fullmatch(r'[A-Za-z0-9._-]{16,256}', key) is None:
            raise AdapterError(503, '3D OctoPrint credential format is invalid.')
        return OctoPrint(key)
    except (OSError, ValueError) as error:
        raise AdapterError(503, '3D OctoPrint credential is unavailable.') from error


def paired_usb_port(port: Any) -> bool:
    try:
        if not isinstance(port, str) or not SERIAL_ID.exists():
            return False
        serial = SERIAL_ID.resolve(strict=True)
        if Path(port).resolve(strict=True) != serial or not stat.S_ISCHR(serial.stat().st_mode):
            return False
        for device in USB_ROOT.iterdir():
            try:
                if ((device / 'idVendor').read_text().strip() == '1a86'
                        and (device / 'idProduct').read_text().strip() == '7523'
                        and any(device.glob('**/' + serial.name))):
                    return True
            except OSError:
                continue
    except OSError:
        pass
    return False


def durable_json(path: Path, value: dict, *, exclusive: bool = False) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if exclusive:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        temporary = None
    else:
        descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(value, handle, sort_keys=True)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        if temporary is not None:
            os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)


class GeeetechAdapter:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir

    @contextmanager
    def _lock(self):
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.state_dir / '3d.lock').open('a') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise AdapterError(409, 'Another 3D operation is in progress.') from error
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _interlock(self):
        for path in (self.state_dir / '3d-receipts').glob('*.json'):
            try:
                receipt = object_value(json.loads(path.read_text()))
            except (OSError, ValueError, AdapterError) as error:
                raise AdapterError(409, 'A 3D receipt is unreadable; manual review is required.') from error
            if receipt.get('state') not in ('started',):
                raise AdapterError(409, 'An earlier 3D start is unresolved; manual review is required. Do not retry.')

    def _readiness(self, client: OctoPrint, config: dict, *, preheated: bool | None = False) -> dict:
        current = object_value(client.connection().get('current'))
        printer = client.printer()
        state = object_value(printer.get('state'))
        flags = object_value(state.get('flags'))
        job = client.job()
        if (current.get('state') != 'Operational' or current.get('baudrate') != 250000
                or current.get('printerProfile') != config['printerProfileId']
                or not paired_usb_port(current.get('port'))):
            raise AdapterError(409, 'The paired M1 USB connection/profile is not Operational.')
        if (state.get('text') != 'Operational' or job.get('state') != 'Operational'
                or flags.get('operational') is not True or flags.get('ready') is not True
                or any(flags.get(name) is not False for name in (
                    'printing', 'paused', 'pausing', 'cancelling', 'error', 'closedOrError'))
                or any(flags.get(name, False) is not False for name in ('finishing', 'resuming'))):
            raise AdapterError(409, 'The M1 is not confirmed idle and ready.')
        temperatures = object_value(printer.get('temperature'))
        targets, readings = {}, {}
        for name in ('bed', 'tool0'):
            item = object_value(temperatures.get(name))
            actual, target = item.get('actual'), item.get('target')
            if (any(type(n) not in (int, float) or not 0 <= n <= 230
                    for n in (actual, target, item.get('offset')))
                    or item['offset'] != 0):
                raise AdapterError(409, 'M1 readings must be valid with zero offsets.')
            targets[name], readings[name] = target, actual
        # Only status may discover the mode. Start requires explicit opt-in.
        if preheated is None:
            preheated = any(targets.values())
        if preheated:
            if not any(f.get('preheatTargets') == targets for f in config['files'].values()):
                raise AdapterError(409, 'M1 preheat does not match an approved file.')
            if any(abs(readings[k] - target) > 5 for k, target in targets.items()):
                raise AdapterError(409, 'Wait for both M1 heaters to reach the reviewed preheat.')
        elif any(targets.values()) or max(readings.values()) > 50:
            raise AdapterError(409, 'Cold start requires heaters off and at most 50 C.')
        profile = client.profile(config['printerProfileId'])
        volume = object_value(profile.get('volume'))
        # OctoPrint returns the profile object directly for the specific-profile API.
        if (profile.get('id') != config['printerProfileId'] or profile.get('model') != config['model']
                or profile.get('current') is not True
                or any(volume.get(k) != v for k, v in config['volume'].items())
                or volume.get('origin') != 'lowerleft' or volume.get('formFactor') != 'rectangular'
                or volume.get('custom_box') is not False
                or object_value(profile.get('extruder')).get('count') != 1
                or object_value(profile.get('extruder')).get('nozzleDiameter') != 0.4
                or profile.get('heatedBed') is not True):
            raise AdapterError(409, 'The current printer profile differs from the verified M1 configuration.')
        return {'connection': 'Operational', 'port': current['port'], 'profileId': config['printerProfileId'],
                'model': config['model'], 'idle': True, 'heaterTargets': targets,
                'requiresPreheatedIntent': preheated, 'heaterReadings': readings}

    def status(self) -> dict:
        configured = False
        try:
            config = load_manifest()
            client = credential_client()
            configured = True
            self._interlock()
            evidence = self._readiness(client, config, preheated=None)
            return {'printer': 'geeetech-m1', 'configured': True, 'ready': True,
                    'detail': 'The paired M1 is idle and ready for an approved existing file.',
                    'evidence': evidence,
                    'approvedFiles': [{'fileId': k, 'sha256': v['sha256'], 'material': v['material']}
                                      for k, v in config['files'].items()
                                      if not evidence.get('requiresPreheatedIntent')
                                      or v.get('preheatTargets') == evidence['heaterTargets']]}
        except AdapterError as error:
            return {'printer': 'geeetech-m1', 'configured': configured, 'ready': False, 'detail': error.detail}

    def _file_info(self, client: OctoPrint, entry: dict) -> None:
        info = client.file_info(entry['path'])
        if (info.get('origin') != 'local' or info.get('path') != entry['path']
                or info.get('type') != 'machinecode' or info.get('size') != entry['size']
                or info.get('hash') != entry['octoprintSha1']):
            raise AdapterError(409, 'Existing G-code metadata differs from the approved file.')

    def start(self, intent: Any) -> dict:
        fields = {'taskId', 'maxAttempts', 'printer', 'fileId', 'sha256'}
        if (not isinstance(intent, dict) or set(intent) not in (fields, fields | {'preheated'})
                or type(intent.get('preheated', False)) is not bool):
            raise AdapterError(400, 'Only taskId, maxAttempts, printer, fileId, sha256 and optional boolean preheated are accepted.')
        task_id = intent['taskId']
        if not isinstance(task_id, str) or TASK_ID.fullmatch(task_id) is None:
            raise AdapterError(400, 'taskId has an invalid format.')
        if type(intent['maxAttempts']) is not int or intent['maxAttempts'] != 1:
            raise AdapterError(400, 'maxAttempts must be the integer 1.')
        if intent['printer'] != 'geeetech-m1' or not isinstance(intent['fileId'], str):
            raise AdapterError(400, 'The fixed printer and an approved fileId are required.')
        with self._lock():
            receipt_path = self.state_dir / '3d-receipts' / f'{task_id}.json'
            if receipt_path.exists():
                raise AdapterError(409, 'This taskId was consumed. No second start is allowed.')
            self._interlock()
            config = load_manifest()
            entry = config['files'].get(intent['fileId'])
            if entry is None or intent['sha256'] != entry['sha256']:
                raise AdapterError(400, 'fileId and sha256 must identify the same approved existing file.')
            client = credential_client()
            preheated = intent.get('preheated', False)
            if preheated and 'preheatTargets' not in entry:
                raise AdapterError(409, 'This file is not approved for a preheated start.')
            selected = {**config, 'files': {intent['fileId']: entry}}
            evidence = self._readiness(client, selected, preheated=preheated)
            self._file_info(client, entry)
            content = client.file_bytes(entry['path'], entry['size'])
            if len(content) != entry['size'] or hashlib.sha256(content).hexdigest() != entry['sha256']:
                raise AdapterError(409, 'Existing G-code bytes differ from the reviewed SHA-256.')
            del content
            # Recheck after download, immediately before reserving the one start.
            self._file_info(client, entry)
            evidence = self._readiness(client, selected, preheated=preheated)
            result = {'schemaVersion': 1, 'taskId': task_id, 'printer': 'geeetech-m1',
                      'status': 'failed', 'state': 'submitting', 'maxAttempts': 1, 'attempts': 0,
                      'createdAt': datetime.now(timezone.utc).isoformat(),
                      'physicalCompletion': 'unknown', 'evidence': {**evidence, 'fileId': intent['fileId'],
                          'path': entry['path'], 'sha256': entry['sha256'], 'startAccepted': False}}
            try:
                durable_json(receipt_path, result, exclusive=True)
            except FileExistsError as error:
                raise AdapterError(409, 'This taskId was consumed. No second start is allowed.') from error
            # From this point onward every failure is uncertain and the durable
            # interlock blocks all later starts, even with a different task ID.
            try:
                client.start_existing(entry['path'])  # The sole mutating HTTP call.
                result['attempts'] = 1
                result['evidence']['startAccepted'] = True
                result['state'] = 'unknown'
                durable_json(receipt_path, result)
                for attempt in range(3):
                    job, printer = client.job(), client.printer()
                    file = object_value(object_value(job.get('job')).get('file'))
                    flags = object_value(object_value(printer.get('state')).get('flags'))
                    if (job.get('state') == 'Printing' and flags.get('printing') is True
                            and object_value(printer.get('state')).get('text') == 'Printing'
                            and flags.get('error') is False and flags.get('closedOrError') is False
                            and file.get('origin') == 'local' and file.get('path') == entry['path']):
                        result.update(status='started', state='started')
                        result['evidence']['observedState'] = 'Printing'
                        result['evidence']['observedAt'] = datetime.now(timezone.utc).isoformat()
                        durable_json(receipt_path, result)
                        return result
                    if attempt < 2:
                        time.sleep(0.5)  # Readback only; never retry the POST.
            except Exception:
                # Do not leak transport details, response bodies, or credentials.
                pass
            result.update(status='failed', state='unknown', detail='Start outcome uncertain. Task consumed; do not retry. Manual review required.')
            try:
                durable_json(receipt_path, result)
            except OSError:
                # The fsynced initial reservation still interlocks this task.
                pass
            return result
