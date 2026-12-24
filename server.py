"""Local-only dashboard for verified file snapshots and recovery."""
import argparse
import hmac
import json
import logging
import os
import re
import secrets
import signal
import sqlite3
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import archive_tools
from core import TimeMachine

ROOT = Path(__file__).parent / 'web'
LOG = logging.getLogger('time-machine')
MAX_BODY_BYTES = 262144
CSP_POLICY = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self'; "
    "connect-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)
PERMISSIONS_POLICY = (
    'accelerometer=(), camera=(), geolocation=(), gyroscope=(), '
    'magnetometer=(), microphone=(), payment=(), usb=()'
)
ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/favicon.svg': ('favicon.svg', 'image/svg+xml; charset=utf-8'),
}


class RateLimiter:
    """Bounded per-client sliding-window rate limiter."""

    def __init__(self, max_requests, window_seconds, max_clients=1024):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_clients = max_clients
        self._lock = threading.Lock()
        self._hits = {}

    def allow(self, client_key):
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits.get(client_key)
            if bucket is None:
                if len(self._hits) >= self.max_clients:
                    oldest = next(iter(self._hits))
                    del self._hits[oldest]
                bucket = deque()
                self._hits[client_key] = bucket
            else:
                del self._hits[client_key]
                self._hits[client_key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(bucket[0] + self.window_seconds - now) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0


class LocalHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server with bounded socket backlog and clean thread teardown."""

    daemon_threads = False
    allow_reuse_address = True
    request_queue_size = 32


def handler_for(
    machine,
    token,
    *,
    read_limit=(300, 60),
    write_limit=(60, 60),
    max_concurrent=16,
    max_writes=4,
):
    """Build an HTTP request handler bound to a TimeMachine workspace and CSRF token."""
    request_sem = threading.BoundedSemaphore(max_concurrent)
    write_sem = threading.BoundedSemaphore(max_writes)
    read_limiter = RateLimiter(*read_limit)
    write_limiter = RateLimiter(*write_limit)

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def reply(self, status, payload, kind='application/json; charset=utf-8', extra_headers=None):
            body = (
                payload
                if isinstance(payload, bytes)
                else json.dumps(payload, allow_nan=False).encode('utf-8')
            )
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', CSP_POLICY)
            self.send_header('Permissions-Policy', PERMISSIONS_POLICY)
            self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
            self.send_header('X-Permitted-Cross-Domain-Policies', 'none')
            self.send_header('X-Robots-Tag', 'noindex, nofollow')
            if extra_headers:
                for header_name, header_val in extra_headers.items():
                    self.send_header(header_name, header_val)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def allowed_host(self):
            host = self.headers.get('Host', '')
            port = self.server.server_port
            return host in {f'127.0.0.1:{port}', f'localhost:{port}'}

        def allowed_fetch_origin(self, *, require_same_origin):
            host = self.headers.get('Host', '')
            origin = self.headers.get('Origin')
            if origin is not None and origin != 'http://' + host:
                return False
            sec_fetch_site = self.headers.get('Sec-Fetch-Site')
            allowed_sites = ('same-origin',) if require_same_origin else ('same-origin', 'none')
            return not (sec_fetch_site is not None and sec_fetch_site not in allowed_sites)

        def client_key(self):
            return self.client_address[0] if self.client_address else 'unknown'

        def do_GET(self):
            if not self.allowed_host():
                self.reply(403, {'error': 'Use localhost with the configured port'})
                return
            if not request_sem.acquire(blocking=False):
                self.reply(
                    503,
                    {'error': 'Server busy; retry shortly'},
                    extra_headers={'Retry-After': '1'},
                )
                return
            try:
                parsed = urlsplit(self.path)
                if parsed.path == '/health':
                    try:
                        machine.health_check()
                    except (OSError, sqlite3.Error):
                        self.reply(503, {'error': 'Local storage unavailable'})
                        return
                    self.reply(200, {'status': 'ready'})
                    return

                allowed, retry_after = read_limiter.allow(self.client_key())
                if not allowed:
                    self.reply(
                        429,
                        {'error': 'Rate limit exceeded; retry shortly'},
                        extra_headers={'Retry-After': str(retry_after)},
                    )
                    return

                if parsed.path.startswith('/api/') and not self.allowed_fetch_origin(
                    require_same_origin=False
                ):
                    self.reply(403, {'error': 'Cross-origin API request rejected'})
                    return

                if parsed.path in ASSETS:
                    filename, kind = ASSETS[parsed.path]
                    self.reply(200, (ROOT / filename).read_bytes(), kind)
                elif parsed.path == '/api/state':
                    self.reply(
                        200,
                        {
                            'token': token,
                            'rollback': machine.rollback.info() if machine.rollback else None,
                            'snapshots': machine.snapshots(),
                            'recoveries': machine.recoveries(),
                            'recovery_count': machine.recovery_count(),
                            'demo_available': (
                                machine.demo_allowed
                                and not any(machine.source.iterdir())
                                and not machine.snapshots()
                            ),
                            'recovery_location': 'DATA_DIRECTORY/recovery/',
                        },
                    )
                elif match := re.fullmatch(r'/api/snapshots/([a-f0-9]{32})/files', parsed.path):
                    self.reply(200, machine.files(match.group(1)))
                elif parsed.path == '/api/compare':
                    if len(parsed.query) > 1024:
                        self.reply(400, {'error': 'Query string too long'})
                        return
                    args = parse_qs(parsed.query)
                    self.reply(
                        200,
                        machine.compare(args.get('before', [''])[0], args.get('after', [''])[0]),
                    )
                else:
                    self.reply(404, {'error': 'Not found'})
            except KeyError:
                self.reply(404, {'error': 'Snapshot not found'})
            except (OSError, ValueError, sqlite3.Error) as error:
                LOG.warning('Read failed: %s', type(error).__name__)
                self.reply(503, {'error': 'Local storage unavailable'})
            finally:
                request_sem.release()

        def do_POST(self):
            supplied = self.headers.get('X-Time-Machine-Token', '')
            if (
                not self.allowed_host()
                or not self.allowed_fetch_origin(require_same_origin=True)
                or not hmac.compare_digest(supplied, token)
            ):
                self.reply(403, {'error': 'Session check failed; reload this local dashboard'})
                return
            if not request_sem.acquire(blocking=False):
                self.reply(
                    503,
                    {'error': 'Server busy; retry shortly'},
                    extra_headers={'Retry-After': '1'},
                )
                return
            try:
                if not write_sem.acquire(blocking=False):
                    self.reply(
                        503,
                        {'error': 'Another snapshot operation is in progress'},
                        extra_headers={'Retry-After': '1'},
                    )
                    return
                try:
                    allowed, retry_after = write_limiter.allow(self.client_key())
                    if not allowed:
                        self.reply(
                            429,
                            {'error': 'Rate limit exceeded; retry shortly'},
                            extra_headers={'Retry-After': str(retry_after)},
                        )
                        return

                    if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                        self.reply(415, {'error': 'Use application/json'})
                        return
                    if 'Transfer-Encoding' in self.headers:
                        self.reply(400, {'error': 'Chunked transfer encoding is not supported'})
                        return
                    self.connection.settimeout(5)
                    try:
                        size = int(self.headers.get('Content-Length', '0'))
                        if not 0 < size <= MAX_BODY_BYTES:
                            self.reply(413, {'error': 'Request too large or empty'})
                            return
                        raw = self.rfile.read(size)
                        if len(raw) != size:
                            raise ValueError('Truncated request body')
                        body = archive_tools.loads_strict(raw)
                        if not isinstance(body, dict):
                            raise TypeError('Object required')
                    except (ValueError, TypeError, UnicodeDecodeError, OSError):
                        self.reply(400, {'error': 'Invalid JSON request'})
                        return

                    path = urlsplit(self.path).path
                    try:
                        if path == '/api/snapshots':
                            kind = body.get('kind', 'single')
                            if kind not in ('single', 'pre', 'post'):
                                raise ValueError('Use single, pre or post')
                            self.reply(
                                201,
                                machine.create(
                                    body.get('label', 'Manual snapshot'), kind, body.get('pre')
                                ),
                            )
                        elif match := re.fullmatch(
                            r'/api/snapshots/([a-f0-9]{32})/(preview|rollback)', path
                        ):
                            if machine.rollback is None:
                                self.reply(403, {'error': 'Rollback disabled at startup'})
                                return
                            point, action = match.groups()
                            result = (
                                machine.rollback.preview(point)
                                if action == 'preview'
                                else machine.rollback.apply(point, body)
                            )
                            self.reply(200, result)
                        elif path == '/api/demo':
                            self.reply(201, machine.seed_demo())
                        elif match := re.fullmatch(
                            r'/api/snapshots/([a-f0-9]{32})/(verify|restore)', path
                        ):
                            snapshot_id, action = match.groups()
                            self.reply(
                                200,
                                machine.verify(snapshot_id)
                                if action == 'verify'
                                else machine.restore(snapshot_id, body.get('files')),
                            )
                        else:
                            self.reply(404, {'error': 'Not found'})
                    except KeyError:
                        self.reply(404, {'error': 'Snapshot not found'})
                    except (ValueError, TypeError) as error:
                        self.reply(400, {'error': str(error)})
                    except Exception:
                        LOG.exception('Snapshot operation failed')
                        self.reply(
                            503,
                            {'error': 'Operation failed; check terminal logs and disk space'},
                        )
                finally:
                    write_sem.release()
            finally:
                request_sem.release()

        def log_message(self, fmt, *args):
            return

    return Handler


def timeline(machine, stop):
    """Background hourly snapshot loop for rollback mode."""
    while not stop.wait(3600):
        try:
            machine.create('Hourly snapshot', kind='timeline')
        except Exception:
            LOG.exception('Hourly snapshot failed')


def serve(server, stop):
    """Serve HTTP until SIGTERM, SIGINT, or KeyboardInterrupt with graceful shutdown."""
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_w, False)
    done = threading.Event()
    old_sigterm = None
    old_sigint = None

    def _request_shutdown(_signum, _frame):
        try:
            os.write(wake_w, b'x')
        except OSError:
            pass

    def _watch_shutdown():
        try:
            os.read(wake_r, 1)
        except OSError:
            pass
        stop.set()
        if not done.is_set():
            server.shutdown()

    watcher = threading.Thread(target=_watch_shutdown, daemon=True)
    watcher.start()
    if threading.current_thread() is threading.main_thread():
        old_sigterm = signal.signal(signal.SIGTERM, _request_shutdown)
        old_sigint = signal.signal(signal.SIGINT, _request_shutdown)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        done.set()
        stop.set()
        try:
            os.write(wake_w, b'x')
        except OSError:
            pass
        watcher.join(timeout=2)
        if threading.current_thread() is threading.main_thread():
            if old_sigterm is not None:
                signal.signal(signal.SIGTERM, old_sigterm)
            if old_sigint is not None:
                signal.signal(signal.SIGINT, old_sigint)
        os.close(wake_r)
        os.close(wake_w)
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', default='data')
    parser.add_argument('--source', help='Existing directory to back up; configured once at startup')
    parser.add_argument(
        '--rollback',
        choices=('archive', 'btrfs'),
        help='Enable whole-folder rollback for new snapshots',
    )
    parser.add_argument(
        '--hourly',
        action='store_true',
        help='Capture every hour while running. No automatic deletion.',
    )
    parser.add_argument('--port', type=int, default=8780)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument(
        '--demo',
        action='store_true',
        help='Create two fictional snapshots in an empty default workspace',
    )
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    if not 0 <= args.port <= 65535:
        parser.error('--port must be between 0 and 65535')
    if args.hourly and not args.rollback:
        parser.error('--hourly requires --rollback')
    if args.rollback and (args.host != '127.0.0.1' or os.geteuid() == 0):
        parser.error('Rollback requires an unprivileged user and 127.0.0.1')
    if args.rollback and args.source and Path(args.source).absolute() != Path(args.source).resolve():
        parser.error('Use the real source path without symlinks')
    machine = TimeMachine(args.data, args.source, args.rollback)
    if args.demo:
        machine.seed_demo()
    server = LocalHTTPServer((args.host, args.port), handler_for(machine, secrets.token_hex(32)))
    stop = threading.Event()
    timeline_thread = None
    if args.hourly:
        timeline_thread = threading.Thread(target=timeline, args=(machine, stop), daemon=False)
        timeline_thread.start()
    print(f'Linux Time Machine: http://127.0.0.1:{server.server_port}', flush=True)
    print(f'Recovery folders: {machine.recovery}', flush=True)
    try:
        serve(server, stop)
    finally:
        if timeline_thread is not None:
            timeline_thread.join(timeout=5)


if __name__ == '__main__':
    main()
