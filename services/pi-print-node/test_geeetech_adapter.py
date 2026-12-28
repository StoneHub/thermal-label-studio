"""Offline safety tests. All OctoPrint and USB responses are synthetic."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import geeetech_adapter as g
import label_studio_server as server

BODY = b';TARGET_MACHINE.NAME:Geeetech M1\n;synthetic, not printable G-code\n'
ENTRY = {'path': 'approved.gcode', 'sha256': hashlib.sha256(BODY).hexdigest(),
         'octoprintSha1': hashlib.sha1(BODY).hexdigest(), 'size': len(BODY), 'material': 'PLA'}
CONFIG = {'schemaVersion': 1, 'enabled': True, 'printerProfileId': '_default',
          'model': 'Geetech M1 Mini', 'volume': {'width': 100.0, 'depth': 110.0, 'height': 100.0},
          'files': {'canary-v1': ENTRY}}
INTENT = {'taskId': 'offline-test-0001', 'maxAttempts': 1, 'printer': 'geeetech-m1',
          'fileId': 'canary-v1', 'sha256': ENTRY['sha256']}


class SyntheticOctoPrint:
    def __init__(self):
        self.current = {'state': 'Operational', 'port': '/dev/ttyUSB0', 'baudrate': 250000,
                        'printerProfile': '_default'}
        self.printer_data = {'state': {'text': 'Operational', 'flags': {
            'operational': True, 'ready': True, 'printing': False, 'paused': False,
            'pausing': False, 'cancelling': False, 'error': False, 'closedOrError': False}},
            'temperature': {'bed': {'actual': 20.0, 'target': 0.0, 'offset': 0.0},
                            'tool0': {'actual': 21.0, 'target': 0.0, 'offset': 0.0}}}
        self.profile_data = {'id': '_default', 'current': True, 'model': CONFIG['model'],
                             'volume': {**CONFIG['volume'], 'origin': 'lowerleft', 'formFactor': 'rectangular', 'custom_box': False}, 'heatedBed': True,
                             'extruder': {'count': 1, 'nozzleDiameter': 0.4}}
        self.info = {'path': ENTRY['path'], 'origin': 'local', 'type': 'machinecode',
                     'size': ENTRY['size'], 'hash': ENTRY['octoprintSha1']}
        self.bytes = BODY
        self.posts = []
        self.start_error = None
        self.confirm = True
        self.before_post = None
        self.job_path = ENTRY['path']

    def connection(self): return {'current': copy.deepcopy(self.current)}
    def printer(self): return copy.deepcopy(self.printer_data)
    def profile(self, _): return copy.deepcopy(self.profile_data)
    def file_info(self, _): return copy.deepcopy(self.info)
    def file_bytes(self, name, size): return self.bytes
    def job(self):
        return {'state': 'Printing' if self.posts and self.confirm else 'Operational',
                'job': {'file': {'origin': 'local', 'path': self.job_path}}}
    def start_existing(self, path):
        if self.before_post: self.before_post()
        self.posts.append(path)
        if self.start_error: raise self.start_error
        if self.confirm:
            self.printer_data['state']['flags']['printing'] = True
            self.printer_data['state']['text'] = 'Printing'


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.adapter = g.GeeetechAdapter(self.root)
        self.client = SyntheticOctoPrint()
        for target, value in [('load_manifest', copy.deepcopy(CONFIG)),
                              ('credential_client', self.client), ('paired_usb_port', True)]:
            p = patch.object(g, target, return_value=value); p.start(); self.addCleanup(p.stop)
        p = patch.object(g.time, 'sleep'); p.start(); self.addCleanup(p.stop)

    def receipt(self): return json.loads((self.root/'3d-receipts'/f'{INTENT["taskId"]}.json').read_text())
    def start(self, **changes): return self.adapter.start({**INTENT, **changes})
    def reject(self, status=409, **changes):
        with self.assertRaises(g.AdapterError) as caught: self.start(**changes)
        self.assertEqual(caught.exception.http_status, status)
        self.assertEqual(self.client.posts, [])

    def test_one_start_only_after_durable_receipt_then_printing_readback(self):
        def check_receipt():
            self.assertEqual(self.receipt()['state'], 'submitting')
            self.assertEqual(self.receipt()['attempts'], 0)
        self.client.before_post = check_receipt
        result = self.start()
        self.assertEqual(self.client.posts, ['approved.gcode'])
        self.assertEqual((result['status'], result['attempts']), ('started', 1))
        self.assertEqual(result['physicalCompletion'], 'unknown')
        self.assertEqual(self.receipt()['state'], 'started')
        self.assertEqual((self.root/'3d-receipts'/f'{INTENT["taskId"]}.json').stat().st_mode & 0o777, 0o600)

    def test_duplicate_task_survives_new_adapter_instance(self):
        self.start()
        self.adapter = g.GeeetechAdapter(self.root)
        with self.assertRaises(g.AdapterError): self.start()
        self.assertEqual(len(self.client.posts), 1)

    def test_rejects_retry_counts_and_bool(self):
        for value in (0, 2, True, 1.0, '1'):
            with self.subTest(value=value): self.reject(400, maxAttempts=value)

    def test_rejects_unknown_files_hashes_and_arbitrary_fields(self):
        self.reject(400, fileId='../private.gcode')
        self.reject(400, sha256='0'*64)
        self.reject(400, url='http://other-host/')
        self.reject(400, command='M104 S200')
        self.reject(400, printer='other-printer')
        self.reject(400, taskId='../escape')

    def test_missing_operational_flags_are_not_idle(self):
        del self.client.printer_data['state']['flags']['printing']
        self.reject()

    def test_busy_or_paused_or_error_never_starts(self):
        for flag in ('printing', 'paused', 'pausing', 'cancelling', 'finishing', 'resuming', 'error', 'closedOrError'):
            self.client.printer_data['state']['flags'][flag] = True
            with self.subTest(flag=flag): self.reject()
            self.client.printer_data['state']['flags'][flag] = False

    def test_connection_profile_port_and_usb_are_pinned(self):
        for key, value in [('state', 'Closed'), ('printerProfile', 'other'), ('baudrate', 115200)]:
            old = self.client.current[key]; self.client.current[key] = value
            with self.subTest(key=key): self.reject()
            self.client.current[key] = old
        with patch.object(g, 'paired_usb_port', return_value=False): self.reject()

    def test_machine_envelope_and_extruder_must_match(self):
        for key, value in [('model', 'other'), ('current', False), ('heatedBed', False),
                           ('volume', {'width': 200, 'depth': 110, 'height': 100}),
                           ('extruder', {'count': 2, 'nozzleDiameter': 0.4})]:
            original = self.client.profile_data[key]; self.client.profile_data[key] = value
            with self.subTest(key=key): self.reject()
            self.client.profile_data[key] = original

    def test_shifted_or_custom_build_origin_is_rejected(self):
        for key, value in [('origin', 'center'), ('formFactor', 'circular'), ('custom_box', True)]:
            old=self.client.profile_data['volume'][key]
            self.client.profile_data['volume'][key]=value
            with self.subTest(key=key): self.reject()
            self.client.profile_data['volume'][key]=old

    def test_hot_or_active_or_invalid_heaters_are_blocked(self):
        for field, value in [('target', 60), ('target', None), ('target', False),
                             ('actual', 51), ('actual', float('nan')), ('actual', None), ('offset', 20), ('offset', None)]:
            original = self.client.printer_data['temperature']['bed'][field]
            self.client.printer_data['temperature']['bed'][field] = value
            with self.subTest(field=field, value=value): self.reject()
            self.client.printer_data['temperature']['bed'][field] = original

    def preheat(self):
        self.client.printer_data['temperature'] = {
            'bed': {'actual': 49.35, 'target': 50, 'offset': 0},
            'tool0': {'actual': 190.06, 'target': 190, 'offset': 0}}
        config = g.load_manifest.return_value
        config['files']['cold-only'] = copy.deepcopy(ENTRY)
        config['files']['canary-v1']['preheatTargets'] = {'bed': 50, 'tool0': 190}
        g.validate_manifest(config)

    def test_preheat_requires_both_file_and_intent(self):
        self.preheat()
        status = self.adapter.status()
        self.assertTrue(status['ready'])
        self.assertTrue(status['evidence']['requiresPreheatedIntent'])
        self.assertEqual([f['fileId'] for f in status['approvedFiles']], ['canary-v1'])
        self.reject()
        self.reject(400, preheated=1)
        self.reject(preheated=True, fileId='cold-only')
        self.assertEqual(self.start(preheated=True)['status'], 'started')
        self.assertEqual(self.receipt()['evidence']['heaterTargets'], {'bed': 50, 'tool0': 190})
        self.assertEqual(self.client.posts, ['approved.gcode'])

    def test_preheat_fails_closed(self):
        self.preheat()
        for key, val in [('target', 191), ('actual', 196), ('actual', 169), ('offset', 1),
                         ('actual', float('nan')), ('target', True), ('offset', None)]:
            with self.subTest(key=key, val=val), patch.dict(
                    self.client.printer_data['temperature']['tool0'], {key: val}):
                self.assertFalse(self.adapter.status()['ready'])
                self.reject(preheated=True)
        with patch.dict(self.client.printer_data['state']['flags'], printing=True):
            self.reject(preheated=True)
        with patch.dict(g.load_manifest.return_value['files']['canary-v1']['preheatTargets'], bed=61):
            with self.assertRaises(g.AdapterError):
                g.validate_manifest(g.load_manifest.return_value)

    def test_preheat_rechecked_after_download(self):
        self.preheat()
        def drift(*args):
            self.client.printer_data['temperature']['bed']['target'] = 60
            return BODY
        self.client.file_bytes = drift
        self.reject(preheated=True)

    def test_changed_origin_size_type_path_or_sha1_blocks(self):
        for key, value in [('origin', 'sdcard'), ('size', 1), ('type', 'model'),
                           ('path', 'other.gcode'), ('hash', '0'*40)]:
            original = self.client.info[key]; self.client.info[key] = value
            with self.subTest(key=key): self.reject()
            self.client.info[key] = original

    def test_changed_file_bytes_block_even_if_metadata_matches(self):
        self.client.bytes = b'x'*len(BODY)
        self.reject()
        self.assertFalse((self.root/'3d-receipts').exists())

    def test_file_changed_after_download_is_rechecked(self):
        calls = 0
        def info(_):
            nonlocal calls
            calls += 1
            return {**self.client.info, 'hash': ENTRY['octoprintSha1'] if calls == 1 else '0'*40}
        self.client.file_info = info
        self.reject()

    def test_machine_becoming_busy_after_download_blocks(self):
        def content(*_):
            self.client.printer_data['state']['flags']['printing'] = True
            return BODY
        self.client.file_bytes = content
        self.reject()

    def test_read_failures_never_mutate_or_create_receipt(self):
        self.client.file_bytes = Mock(side_effect=g.AdapterError(503, 'Unavailable'))
        self.reject(503)
        self.assertFalse((self.root/'3d-receipts').exists())

    def test_cannot_start_without_a_durable_reservation(self):
        with patch.object(g, 'durable_json', side_effect=OSError('disk full')):
            with self.assertRaises(OSError): self.start()
        self.assertEqual(self.client.posts, [])

    def test_timeout_after_post_latches_unknown_and_blocks_new_task(self):
        self.client.start_error = TimeoutError('secret-like details must never be emitted')
        result = self.start()
        self.assertEqual((result['state'], result['attempts']), ('unknown', 0))
        self.assertNotIn('secret-like', json.dumps(result))
        self.assertEqual(self.receipt()['state'], 'unknown')
        with self.assertRaises(g.AdapterError): self.start(taskId='offline-test-0002')
        self.assertEqual(len(self.client.posts), 1)

    def test_accepted_without_printing_is_unknown_and_not_retried(self):
        self.client.confirm = False
        result = self.start()
        self.assertEqual((result['status'], result['state'], result['attempts']), ('failed', 'unknown', 1))
        with self.assertRaises(g.AdapterError): self.start(taskId='offline-test-0002')
        self.assertEqual(len(self.client.posts), 1)

    def test_printing_wrong_file_never_claims_started(self):
        self.client.job_path = 'other.gcode'
        self.assertEqual(self.start()['state'], 'unknown')

    def test_crash_left_empty_receipt_blocks_all_new_tasks(self):
        (self.root/'3d-receipts').mkdir()
        (self.root/'3d-receipts/earlier-task.json').write_text('')
        self.reject()

    def test_receipt_update_failure_after_post_remains_consumed(self):
        real = g.durable_json
        def reserve_only(path, value, **kwargs):
            if not kwargs.get('exclusive'): raise OSError('disk full')
            return real(path, value, **kwargs)
        with patch.object(g, 'durable_json', side_effect=reserve_only):
            result = self.start()
            self.assertEqual((result['status'], result['attempts']), ('failed', 1))
        self.assertEqual(self.receipt()['state'], 'submitting')
        with self.assertRaises(g.AdapterError): self.start(taskId='offline-test-0002')
        self.assertEqual(len(self.client.posts), 1)

    def test_receipt_failure_after_printing_readback_does_not_return_started(self):
        real = g.durable_json
        def until_started(path, value, **kwargs):
            if value['state'] in ('started',): raise OSError('disk full')
            return real(path, value, **kwargs)
        with patch.object(g, 'durable_json', side_effect=until_started):
            result = self.start()
        self.assertEqual((result['status'], result['state']), ('failed', 'unknown'))
        self.assertEqual(len(self.client.posts), 1)
        with self.assertRaises(g.AdapterError): self.start(taskId='offline-test-0002')

    def test_distinct_concurrent_requests_cannot_both_start(self):
        entered, release = threading.Event(), threading.Event()
        results = []
        def hold_download(*_):
            entered.set(); release.wait(5); return BODY
        self.client.file_bytes = hold_download
        thread = threading.Thread(target=lambda: results.append(self.start()))
        thread.start()
        try:
            self.assertTrue(entered.wait(3))
            self.reject(taskId='offline-test-0002')
        finally:
            release.set(); thread.join(5)
        self.assertEqual(len(self.client.posts), 1)
        self.assertEqual(results[0]['status'], 'started')

    def test_disabled_adapter_never_creates_backend_client(self):
        with patch.object(g, 'load_manifest', side_effect=g.AdapterError(503, 'Disabled')), patch.object(g, 'credential_client') as client:
            self.reject(503)
            client.assert_not_called()

    def test_status_failure_is_fixed_schema_and_never_mutates(self):
        with patch.object(g, 'credential_client', side_effect=g.AdapterError(503, 'Missing credential')):
            status = self.adapter.status()
        self.assertFalse(status['ready'])
        self.assertEqual(self.client.posts, [])


class ConfigurationTests(unittest.TestCase):
    def test_shipped_manifest_is_disabled(self):
        with self.assertRaisesRegex(g.AdapterError, 'disabled'):
            g.validate_manifest(json.loads(Path(__file__).with_name('approved-3d-files.json').read_text()))

    def test_rejects_path_injection_in_root_manifest(self):
        for path in ('../file.gcode', '/private/file.gcode', 'http://host/file.gcode', 'a/b.gcode', '%2e.gcode'):
            config = copy.deepcopy(CONFIG); config['files']['canary-v1']['path'] = path
            with self.subTest(path=path), self.assertRaises(g.AdapterError): g.validate_manifest(config)

    def test_no_credential_means_no_network_client(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(g, 'OctoPrint') as client:
            with self.assertRaises(g.AdapterError): g.credential_client()
            client.assert_not_called()

    def test_private_credential_only_and_never_home_config(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'CREDENTIALS_DIRECTORY': tmp}):
            path = Path(tmp)/'octoprint-api-key'; path.write_text('synthetic-key-123456789')
            path.chmod(0o644)
            with self.assertRaises(g.AdapterError): g.credential_client()
            path.chmod(0o400)
            self.assertIsInstance(g.credential_client(), g.OctoPrint)
            path.chmod(0o600); path.write_text('disabled'); path.chmod(0o400)
            with self.assertRaises(g.AdapterError): g.credential_client()
            path.unlink(); path.symlink_to('/does/not/exist')
            with self.assertRaises(g.AdapterError): g.credential_client()

    def test_untrusted_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'manifest.json'; path.write_text(json.dumps(CONFIG)); path.chmod(0o666)
            with self.assertRaises(g.AdapterError): g.load_manifest(path)


class UsbPairingTests(unittest.TestCase):
    def test_requires_matching_character_device_and_matching_usb_bridge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serial = root/'serial'; serial.symlink_to('/dev/null')
            usb = root/'usb'; device = usb/'1-1.3'; device.mkdir(parents=True)
            (device/'idVendor').write_text('1a86\n'); (device/'idProduct').write_text('7523\n')
            child=device/'driver'/'null'; child.parent.mkdir(); child.touch()
            with patch.object(g, 'SERIAL_ID', serial), patch.object(g, 'USB_ROOT', usb):
                self.assertTrue(g.paired_usb_port('/dev/null'))
                self.assertFalse(g.paired_usb_port('/dev/zero'))
                (device/'idProduct').write_text('other')
                self.assertFalse(g.paired_usb_port('/dev/null'))

    def test_missing_serial_pairing_fails_closed(self):
        with patch.object(g, 'SERIAL_ID', Path('/this-does-not-exist')):
            self.assertFalse(g.paired_usb_port('/dev/ttyUSB0'))


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.client = g.OctoPrint('synthetic-key-123456789')
        self.response = Mock(); self.response.status = 200; self.response.read.return_value = b'{}'
        self.response.__enter__ = Mock(return_value=self.response)
        self.response.__exit__ = Mock(return_value=False)
        self.opener = Mock(); self.opener.open.return_value = self.response
        self.client._opener = self.opener

    def test_urls_are_pinned_and_only_select_print_is_mutating(self):
        self.client.connection()
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, 'http://127.0.0.1:5000/api/connection')
        self.assertEqual(request.get_method(), 'GET')
        self.response.status = 204
        self.client.start_existing('approved.gcode')
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, 'http://127.0.0.1:5000/api/files/local/approved.gcode')
        self.assertEqual(json.loads(request.data), {'command': 'select', 'print': True})
        self.assertEqual(self.opener.open.call_count, 2)

    def test_transport_never_retries_or_leaks_key_on_errors(self):
        self.opener.open.side_effect = URLError('synthetic-key-123456789')
        with self.assertRaises(g.AdapterError) as caught: self.client.start_existing('approved.gcode')
        self.assertNotIn('synthetic-key', str(caught.exception))
        self.assertEqual(self.opener.open.call_count, 1)

    def test_redirects_are_not_followed_with_credentials(self):
        self.assertIsNone(g.NoRedirects().redirect_request(None, None, 302, '', {}, 'http://evil/'))
        self.opener.open.side_effect = HTTPError('http://local/', 302, 'redirect', {}, None)
        with self.assertRaises(g.AdapterError): self.client.connection()
        self.assertEqual(self.opener.open.call_count, 1)

    def test_oversized_and_malformed_reads_fail_closed(self):
        self.response.read.return_value = b'x'*11
        with self.assertRaises(g.AdapterError): self.client.file_bytes('approved.gcode', 10)
        self.response.read.return_value = b'[]'
        with self.assertRaises(g.AdapterError): self.client.connection()


class HttpSurfaceTests(unittest.TestCase):
    def request(self, value, *, content_type='application/json', length=None):
        body = json.dumps(value).encode()
        handler = object.__new__(server.LabelStudioHandler)
        handler.path = '/api/start-3d-existing'
        handler.headers = {'content-type': content_type, 'content-length': str(len(body)) if length is None else length}
        handler.rfile = io.BytesIO(body)
        handler.send_json = Mock()
        handler.do_POST()
        return handler.send_json.call_args.args

    def test_http_dispatch_returns_started_only_from_adapter_readback(self):
        result={'status':'started','state':'started','physicalCompletion':'unknown'}
        with patch.object(server.THREE_D, 'start', return_value=result) as start:
            status, actual = self.request(INTENT)
            self.assertEqual((status, actual), (202, result))
            start.assert_called_once_with(INTENT)

    def test_http_rejects_wrong_mime_and_oversized_or_missing_length(self):
        with patch.object(server.THREE_D, 'start') as start:
            for kwargs, expected in [({'content_type':'text/plain'},415), ({'length':'99999'},413), ({'length':''},411)]:
                status, _ = self.request(INTENT, **kwargs)
                self.assertEqual(status, expected)
            start.assert_not_called()

    def test_status_preserves_label_readiness_when_three_d_is_disabled(self):
        handler = object.__new__(server.LabelStudioHandler)
        handler.path = '/api/status'; handler.send_json = Mock()
        with patch.object(server, 'label_queue_status', return_value={'ready': True}), patch.object(server.THREE_D, 'status', return_value={'ready': False, 'detail': 'Disabled'}):
            handler.do_GET()
        status, value = handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertTrue(value['label']['ready'])
        self.assertFalse(value['threeD']['ready'])

    def test_http_uncertain_start_is_reported_without_resubmission(self):
        with patch.object(server.THREE_D, 'start', return_value={'status':'failed','state':'unknown'}) as start:
            self.assertEqual(self.request(INTENT)[0], 502)
            start.assert_called_once()


if __name__ == '__main__': unittest.main()
