"""Exercise an empty disposable tracker workspace over HTTP."""
import argparse
import http.client
import json
from urllib.parse import urlsplit


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(base):
    parsed = urlsplit(base.rstrip('/'))
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost'):
        raise ValueError('Smoke test only supports local HTTP loopback URLs')
    host = parsed.hostname
    port = parsed.port or 80
    prefix = parsed.path or ''

    def request(path, body=None, token=None):
        headers = {'Content-Type': 'application/json'}
        if token is not None:
            headers['X-Time-Machine-Token'] = token
        payload = json.dumps(body).encode('utf-8') if body is not None else None
        method = 'POST' if body is not None else 'GET'
        conn = http.client.HTTPConnection(host, port, timeout=30)
        try:
            conn.request(method, prefix + path, body=payload, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            if response.status >= 400:
                msg = raw.decode('utf-8', 'replace')
                raise RuntimeError(f'HTTP {response.status} for {path}: {msg}')
            return json.loads(raw)
        finally:
            conn.close()

    health = request('/health')
    _require(health.get('status') == 'ready', 'Health probe did not report ready')
    state = request('/api/state')
    _require(
        state['demo_available'],
        'Smoke test requires an empty default workspace; existing data was not modified',
    )
    token = state['token']
    request('/api/demo', {}, token)
    state = request('/api/state')
    latest = state['snapshots'][0]['id']
    older = state['snapshots'][1]['id']
    comparison = request('/api/compare?before=' + older + '&after=' + latest)
    _require(
        comparison['counts']['changed'] == 1
        and comparison['counts']['added'] == 1
        and comparison['counts']['missing'] == 1,
        'Unexpected snapshot comparison counts',
    )
    _require(
        request('/api/snapshots/' + latest + '/verify', {}, token)['verified'],
        'Latest snapshot verification failed',
    )
    result = request('/api/snapshots/' + older + '/restore', {'files': ['config/app.conf']}, token)
    _require(
        result['verified'] and result['file_count'] == 1,
        'Selected restore failed verification',
    )
    _require(request('/api/state')['recovery_count'] == 1, 'Recovery count mismatch')
    print(
        'PASS: health, demo snapshots, comparison, verification, '
        'selected restore, and recovery history'
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8780')
    run(parser.parse_args().base_url)
