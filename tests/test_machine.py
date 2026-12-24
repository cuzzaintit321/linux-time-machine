import io
import json
import signal
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core import TimeMachine
from server import LocalHTTPServer, handler_for, serve


class MachineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.machine = TimeMachine(self.root / 'data')

    def tearDown(self):
        self.tmp.cleanup()

    def create(self):
        (self.machine.source / 'hello.txt').write_bytes(b'original\n')
        return self.machine.create('First version')['id']

    def test_create_verify_and_history_persistence(self):
        snapshot = self.create()
        self.assertTrue(self.machine.verify(snapshot)['verified'])
        reopened = TimeMachine(self.root / 'data')
        self.assertEqual(reopened.snapshots()[0]['id'], snapshot)
        self.assertEqual(reopened.files(snapshot)['items'][0]['size'], 9)

    def test_sqlite_wal_and_foreign_keys_enabled(self):
        with self.machine.db() as conn:
            journal = conn.execute('PRAGMA journal_mode').fetchone()[0]
            fk = conn.execute('PRAGMA foreign_keys').fetchone()[0]
            busy = conn.execute('PRAGMA busy_timeout').fetchone()[0]
        self.assertEqual(journal.lower(), 'wal')
        self.assertEqual(fk, 1)
        self.assertGreaterEqual(busy, 5000)

    def test_compare_added_changed_missing(self):
        first = self.create()
        (self.machine.source / 'hello.txt').write_text('changed')
        (self.machine.source / 'removed.txt').write_text('gone')
        second = self.machine.create()['id']
        (self.machine.source / 'removed.txt').unlink()
        (self.machine.source / 'added.txt').write_text('new')
        third = self.machine.create()['id']
        self.assertEqual(self.machine.compare(first, second)['counts']['changed'], 1)
        result = self.machine.compare(second, third)
        self.assertEqual(result['counts']['added'], 1)
        self.assertEqual(result['counts']['missing'], 1)

    def test_selected_restore_preserves_source_and_checks_bytes(self):
        snapshot = self.create()
        (self.machine.source / 'hello.txt').write_bytes(b'new source content')
        result = self.machine.restore(snapshot, ['hello.txt'])
        recovered = self.machine.recovery / result['folder'] / 'hello.txt'
        self.assertEqual(recovered.read_bytes(), b'original\n')
        self.assertEqual((self.machine.source / 'hello.txt').read_bytes(), b'new source content')
        self.assertTrue(result['verified'])
        self.assertEqual(self.machine.recovery_count(), 1)

    def test_restore_uses_a_new_folder_each_time(self):
        snapshot = self.create()
        first = self.machine.restore(snapshot, ['hello.txt'])
        second = self.machine.restore(snapshot, ['hello.txt'])
        self.assertNotEqual(first['folder'], second['folder'])

    def test_bad_selection_does_not_write_recovery(self):
        snapshot = self.create()
        for names in [[], ['../outside'], ['missing'], ['hello.txt', 'hello.txt']]:
            with self.assertRaises(ValueError):
                self.machine.restore(snapshot, names)
        self.assertFalse(any(self.machine.recovery.iterdir()))

    def test_corrupted_archive_cannot_be_restored(self):
        snapshot = self.create()
        item = self.machine.detail(snapshot)
        (self.machine.backups / item['archive']).write_bytes(b'not a tar archive')
        with self.assertRaises(ValueError):
            self.machine.restore(snapshot, ['hello.txt'])
        self.assertEqual(self.machine.snapshots()[0]['verification_status'], 'failed')
        self.assertEqual(self.machine.recovery_count(), 0)

    def test_tampered_archive_path_in_db_rejected(self):
        snapshot = self.create()
        with self.machine.db() as conn:
            conn.execute("UPDATE snapshots SET archive='../outside.tar.gz' WHERE id=?", (snapshot,))
        with self.assertRaises(ValueError):
            self.machine.verify(snapshot)

    def test_unlisted_archive_member_fails_verification(self):
        snapshot = self.create()
        item = self.machine.detail(snapshot)
        archive_path = self.machine.backups / item['archive']
        replacement = self.root / 'replacement.tar.gz'
        with tarfile.open(archive_path) as source, tarfile.open(replacement, 'w:gz') as target:
            for member in source.getmembers():
                target.addfile(member, source.extractfile(member) if member.isfile() else None)
            extra = tarfile.TarInfo('data/unlisted')
            extra.size = 1
            target.addfile(extra, io.BytesIO(b'x'))
        replacement.replace(archive_path)
        with self.assertRaises(ValueError):
            self.machine.verify(snapshot)

    def test_label_validation_rejects_control_characters_and_invalid_lengths(self):
        for bad in ('', '   ', 'x' * 81, 'bad\nlabel', 'bad\x00label'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.machine.create(bad)
        with self.assertRaises(TypeError):
            self.machine.create(123)

    def test_demo_only_modifies_empty_default_workspace(self):
        self.machine.seed_demo()
        self.assertEqual(len(self.machine.snapshots()), 2)
        with self.assertRaises(ValueError):
            self.machine.seed_demo()
        custom = self.root / 'custom'
        custom.mkdir()
        machine = TimeMachine(self.root / 'other-data', custom)
        with self.assertRaises(ValueError):
            machine.seed_demo()
        self.assertFalse(any(custom.iterdir()))

    def test_data_cannot_be_inside_source_and_source_cannot_be_inside_data(self):
        source = self.root / 'parent'
        source.mkdir()
        with self.assertRaises(ValueError):
            TimeMachine(source / 'data', source)
        data = self.root / 'data2'
        (data / 'sub').mkdir(parents=True)
        with self.assertRaises(ValueError):
            TimeMachine(data, data / 'sub')


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.machine = TimeMachine(Path(self.tmp.name) / 'data')
        self.token = 'test-token-value'
        self.server = LocalHTTPServer(('127.0.0.1', 0), handler_for(self.machine, self.token))
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2)
        self.tmp.cleanup()

    def request_raw(self, path, raw_body=None, headers=None, method=None):
        options = {'Content-Type': 'application/json', 'X-Time-Machine-Token': self.token}
        options.update(headers or {})
        request = Request(self.base + path, data=raw_body, headers=options, method=method)
        try:
            response = urlopen(request, timeout=5)  # nosec B310: loopback http URL in test
        except HTTPError as error:
            response = error
        with response:
            result = response.read()
            ctype = response.headers.get('Content-Type', '')
            parsed = json.loads(result) if 'application/json' in ctype else result
            return response.code, dict(response.headers), parsed

    def request(self, path, body=None, headers=None):
        raw = json.dumps(body).encode() if body is not None else None
        code, _, payload = self.request_raw(path, raw, headers)
        return code, payload

    def test_session_and_demo_snapshot_flow(self):
        code, state = self.request('/api/state')
        self.assertEqual(code, 200)
        self.assertEqual(state['token'], self.token)
        self.assertEqual(self.request('/api/demo', {})[0], 201)
        state = self.request('/api/state')[1]
        self.assertEqual(len(state['snapshots']), 2)
        self.assertEqual(state['recovery_count'], 0)

    def test_health_and_security_headers(self):
        code, headers, body = self.request_raw('/health')
        self.assertEqual(code, 200)
        self.assertEqual(body, {'status': 'ready'})
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('Cross-Origin-Resource-Policy'), 'same-origin')
        self.assertEqual(headers.get('X-Robots-Tag'), 'noindex, nofollow')
        self.assertIn("default-src 'none'", headers.get('Content-Security-Policy', ''))
        self.assertNotIn('unsafe-inline', headers.get('Content-Security-Policy', ''))
        self.assertTrue(headers.get('Permissions-Policy'))

        code, headers, svg = self.request_raw('/favicon.svg')
        self.assertEqual(code, 200)
        self.assertIn(b'<svg', svg)

        code, _, html = self.request_raw('/')
        self.assertEqual(code, 200)
        self.assertIn(b'noindex', html)
        self.assertIn(b'skip-link', html)

    def test_write_requires_token_origin_sec_fetch_site_and_host(self):
        self.assertEqual(self.request('/api/demo', {}, {'X-Time-Machine-Token': 'wrong'})[0], 403)
        self.assertEqual(self.request('/api/demo', {}, {'Origin': 'https://other.invalid'})[0], 403)
        self.assertEqual(self.request('/api/demo', {}, {'Origin': ''})[0], 403)
        self.assertEqual(self.request('/api/demo', {}, {'Sec-Fetch-Site': 'cross-site'})[0], 403)
        self.assertEqual(self.request('/api/demo', {}, {'Sec-Fetch-Site': 'same-site'})[0], 403)
        self.assertEqual(self.request('/api/state', headers={'Host': 'other.invalid'})[0], 403)
        self.assertEqual(
            self.request('/api/state', headers={'Sec-Fetch-Site': 'cross-site'})[0], 403
        )
        self.assertEqual(len(self.machine.snapshots()), 0)

        code, _ = self.request(
            '/api/demo',
            {},
            {'Origin': self.base, 'Sec-Fetch-Site': 'same-origin'},
        )
        self.assertEqual(code, 201)

    def test_strict_json_and_framing_checks(self):
        self.assertEqual(self.request_raw('/api/snapshots', b'{"label": NaN}')[0], 400)
        self.assertEqual(self.request_raw('/api/snapshots', b'{"label": Infinity}')[0], 400)
        self.assertEqual(self.request_raw('/api/snapshots', b'["not", "dict"]')[0], 400)
        self.assertEqual(
            self.request_raw('/api/snapshots', b'{"label": "ok"}', {'Content-Type': 'text/plain'})[0],
            415,
        )
        self.assertEqual(self.request_raw('/api/snapshots', b'', method='POST')[0], 413)
        self.assertEqual(
            self.request_raw(
                '/api/snapshots',
                b'{"label": "ok"}',
                {'Transfer-Encoding': 'chunked'},
            )[0],
            400,
        )

    def test_rate_limiting_and_concurrency_bounds(self):
        limited_server = LocalHTTPServer(
            ('127.0.0.1', 0),
            handler_for(self.machine, self.token, read_limit=(2, 60), write_limit=(1, 60)),
        )
        thread = threading.Thread(target=limited_server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{limited_server.server_port}'
            for idx in range(3):
                req = Request(base + '/api/state')
                try:
                    resp = urlopen(req, timeout=5)  # nosec B310
                except HTTPError as err:
                    resp = err
                with resp:
                    if idx < 2:
                        self.assertEqual(resp.code, 200)
                    else:
                        self.assertEqual(resp.code, 429)
                        self.assertTrue(resp.headers.get('Retry-After'))

            # /health remains available even when /api/state is rate limited
            with urlopen(Request(base + '/health'), timeout=5) as resp:  # nosec B310
                self.assertEqual(resp.code, 200)
        finally:
            limited_server.shutdown()
            limited_server.server_close()
            thread.join(timeout=2)

    def test_bounded_concurrency_returns_503_when_saturated(self):
        entered = threading.Event()
        release = threading.Event()
        orig = self.machine.seed_demo

        def blocking_demo():
            entered.set()
            release.wait(timeout=3)
            return orig()

        bounded = LocalHTTPServer(
            ('127.0.0.1', 0),
            handler_for(self.machine, self.token, max_writes=1),
        )
        thread = threading.Thread(target=bounded.serve_forever, daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{bounded.server_port}'
            headers = {'Content-Type': 'application/json', 'X-Time-Machine-Token': self.token}
            first_code = []

            def run_first():
                req = Request(base + '/api/demo', data=b'{}', headers=headers)
                with urlopen(req, timeout=5) as resp:  # nosec B310
                    first_code.append(resp.code)

            with patch.object(self.machine, 'seed_demo', side_effect=blocking_demo):
                t1 = threading.Thread(target=run_first)
                t1.start()
                self.assertTrue(entered.wait(timeout=2))
                req2 = Request(base + '/api/demo', data=b'{}', headers=headers)
                try:
                    resp2 = urlopen(req2, timeout=5)  # nosec B310
                except HTTPError as err:
                    resp2 = err
                with resp2:
                    self.assertEqual(resp2.code, 503)
                    self.assertEqual(resp2.headers.get('Retry-After'), '1')
                release.set()
                t1.join(timeout=3)
                self.assertEqual(first_code, [201])
        finally:
            bounded.shutdown()
            bounded.server_close()
            thread.join(timeout=2)

    def test_arbitrary_files_and_unknown_snapshot_not_served(self):
        self.assertEqual(self.request('/data/history.sqlite3')[0], 404)
        self.assertEqual(self.request('/server.py')[0], 404)
        self.assertEqual(self.request('/api/snapshots/' + 'a' * 32 + '/files')[0], 404)

    def test_rollback_api(self):
        self.assertEqual(self.request('/api/snapshots/' + 'a' * 32 + '/rollback', {})[0], 403)
        from rollback import Rollback

        self.machine.rollback = Rollback(self.machine, 'archive')
        self.request('/api/demo', {})
        point = self.request('/api/state')[1]['snapshots'][-1]['id']
        prefix = '/api/snapshots/' + point
        code, preview = self.request(prefix + '/preview', {})
        self.assertEqual(code, 200)
        self.assertEqual(self.request(prefix + '/rollback', preview)[0], 400)
        preview['confirm'] = 'ROLL BACK'
        self.assertEqual(
            self.request(prefix + '/rollback', preview, {'X-Time-Machine-Token': 'bad'})[0], 403
        )
        code, result = self.request(prefix + '/rollback', preview)
        self.assertEqual(code, 200)
        self.assertTrue((self.machine.source / 'retired.txt').exists())
        self.assertFalse((self.machine.source / 'release-notes.txt').exists())
        mode = self.request('/api/state')[1]['rollback']
        self.assertEqual(mode['points'][result['safety']]['kind'], 'safety')

    def test_disposable_http_lifecycle_smoke(self):
        from smoke_test import run

        run(self.base)
        folders = list(self.machine.recovery.glob('restore-*'))
        self.assertEqual(len(folders), 1)
        self.assertEqual((folders[0] / 'config/app.conf').read_text(), 'mode=demo\nport=8080\n')
        self.assertEqual(
            (self.machine.source / 'config/app.conf').read_text(), 'mode=demo\nport=8088\n'
        )


class SignalShutdownTests(unittest.TestCase):
    def test_serve_stops_cleanly_on_sigterm(self):
        with tempfile.TemporaryDirectory() as tmp:
            machine = TimeMachine(Path(tmp) / 'data')
            server = LocalHTTPServer(('127.0.0.1', 0), handler_for(machine, 'tok'))
            stop = threading.Event()
            with (
                patch('signal.signal') as mock_sig,
                patch('server.threading.main_thread', side_effect=threading.current_thread),
            ):
                handlers = {}

                def record(sig, fn):
                    handlers[sig] = fn
                    return signal.SIG_DFL

                mock_sig.side_effect = record
                worker = threading.Thread(target=serve, args=(server, stop), daemon=True)
                worker.start()
                while signal.SIGTERM not in handlers:
                    threading.Event().wait(0.01)
                handlers[signal.SIGTERM](signal.SIGTERM, None)
                worker.join(timeout=3)
                self.assertFalse(worker.is_alive())
                self.assertTrue(stop.is_set())


if __name__ == '__main__':
    unittest.main()
