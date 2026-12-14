"""
Smoke test against a running server. Works with RSA_LAYER on or off (it asks /server-info).

    python scripts/test_api.py                                    # http://127.0.0.1:8000
    python scripts/test_api.py https://127.0.0.1:8000 --insecure  # self-signed certificate (scripts/run-https.sh)

Behaves like the app: creates its own RSA key pair, encrypts every request with the server key
and decrypts every answer with its own key. The full test suite is in app/tests.py.
"""
import json
import os
import ssl
import sys
import uuid
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cryptography.hazmat.primitives import serialization  # noqa: E402

from app.crypto import decrypt_json, encrypt_json, generate_private_key, load_client_public_key  # noqa: E402

BASE = (sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith('--') else 'http://127.0.0.1:8000').rstrip('/') + '/api/v1'
CONTEXT = ssl._create_unverified_context() if '--insecure' in sys.argv else None

CLIENT_KEY = generate_private_key(2048)
CLIENT_PUBLIC_PEM = CLIENT_KEY.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
SERVER_KEY = None  # set in main() when the RSA layer is on


def call(method, path, body=None, token=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    if body is not None and SERVER_KEY is not None:
        body = encrypt_json(body, SERVER_KEY)
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        response = urllib.request.urlopen(request, context=CONTEXT)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        raw = response.read()
        parsed = json.loads(raw) if raw else None
        if response.headers.get('X-OpenCity-Encrypted') == '1':
            parsed = decrypt_json(parsed, CLIENT_KEY)
        return response.status, parsed


def check(title, status, expected):
    mark = 'OK  ' if status == expected else 'FAIL'
    print(f'[{mark}] {title}: {status} (expected {expected})')
    return status == expected


def main():
    global SERVER_KEY
    results = []
    status, info = call('GET', '/server-info')
    results.append(check('GET /server-info', status, 200))
    print(f"       rsa_enabled={info['rsa_enabled']} anonymous_allowed={info['anonymous_allowed']}")
    if info['rsa_enabled']:
        status, key = call('GET', '/public-key')
        results.append(check('GET /public-key', status, 200))
        SERVER_KEY = load_client_public_key(key['public_key'])

    if info['anonymous_allowed']:
        status, anon = call('POST', '/auth/anonymous', {'client_public_key': CLIENT_PUBLIC_PEM})
        results.append(check('POST /auth/anonymous', status, 201))
        results.append(check('GET /reports as anonymous', call('GET', '/reports', token=anon['secondary_token'])[0], 200))

    username = f'smoke_{uuid.uuid4().hex[:8]}'
    status, auth = call('POST', '/auth/register',
                        {'username': username, 'password': 'password123', 'client_public_key': CLIENT_PUBLIC_PEM})
    results.append(check('POST /auth/register', status, 201))
    token = auth['secondary_token']

    status, categories = call('GET', '/categories', token=token)
    results.append(check('GET /categories', status, 200))
    results.append(check('GET /me', call('GET', '/me', token=token)[0], 200))

    status, report = call('POST', '/reports', {
        'title': 'Candeeiro avariado',
        'description': 'O candeeiro não acende há três noites.',
        'category_id': categories[0]['id'],
        'latitude': 38.7223,
        'longitude': -9.1393,
        'address': 'Avenida da Liberdade, Lisboa',
        'severity': 'MEDIUM',
    }, token)
    results.append(check('POST /reports', status, 201))
    report_id = report['id']

    results.append(check('GET /reports/{id}', call('GET', f'/reports/{report_id}', token=token)[0], 200))
    results.append(check('POST /reports/{id}/comments',
                         call('POST', f'/reports/{report_id}/comments', {'content': 'Teste'}, token)[0], 201))
    results.append(check('GET /reports/{id}/comments', call('GET', f'/reports/{report_id}/comments', token=token)[0], 200))
    results.append(check('PUT /reports/{id}/vote', call('PUT', f'/reports/{report_id}/vote', token=token)[0], 200))
    results.append(check('DELETE /reports/{id}/vote', call('DELETE', f'/reports/{report_id}/vote', token=token)[0], 200))
    results.append(check('GET /reports/{id}/history', call('GET', f'/reports/{report_id}/history', token=token)[0], 200))
    results.append(check('PATCH /reports/{id}/status as user',
                         call('PATCH', f'/reports/{report_id}/status', {'status': 'CONFIRMED'}, token)[0], 403))

    status, refreshed = call('POST', '/auth/refresh', token=auth['primary_token'])
    results.append(check('POST /auth/refresh (primary token)', status, 200))
    results.append(check('old secondary token refused', call('GET', '/me', token=token)[0], 401))
    results.append(check('POST /auth/logout', call('POST', '/auth/logout', token=refreshed['secondary_token'])[0], 204))

    print(f'\n{sum(results)}/{len(results)} passed')
    return 0 if all(results) else 1


if __name__ == '__main__':
    sys.exit(main())
