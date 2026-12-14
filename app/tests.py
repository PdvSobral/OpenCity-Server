"""
API v1 tests.  Run with:  python manage.py test app

Every functional test runs twice: with plain JSON (RSA_LAYER=0) and through the RSA layer
(RSA_LAYER=1, the Encrypted* classes at the end). The test client encrypts/decrypts like the app would.
(The base data — account types, statuses, categories — comes from migration 0005.)
"""
import base64
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, NamedTuple, Optional

from cryptography.hazmat.primitives import serialization
from django.test import TestCase, override_settings

from app import crypto
from app.authentication import hash_password
from app.models import (AccountType, AppUser, AuthSession, Report, ReportCategory, ReportPhoto,
                        ReportStatusHistory, ReportVote)

API = '/api/v1'
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
PASSWORD = 'password123'

# One key pair for the server and one for the "app", shared by all tests (key generation is slow)
_KEY_DIR = Path(tempfile.mkdtemp())
_SERVER_KEY = crypto.generate_private_key(2048)
(_KEY_DIR / 'server_private.pem').write_bytes(_SERVER_KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
_CLIENT_KEY = crypto.generate_private_key(2048)
CLIENT_PUBLIC_PEM = _CLIENT_KEY.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


class Resp(NamedTuple):
    status: int
    body: Any
    raw: Any  # Django test response (headers)


class ApiTestCase(TestCase):
    databases = {'default', 'app_db'}
    rsa = False  # the Encrypted* subclasses set it to True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.mkdtemp()
        cls._settings = override_settings(
            RSA_LAYER=cls.rsa,
            RSA_PRIVATE_KEY_PATH=_KEY_DIR / 'server_private.pem',
            ANONYMOUS_LOGIN=True,
            MEDIA_ROOT=cls._media,
        )
        cls._settings.enable()

    @classmethod
    def tearDownClass(cls):
        cls._settings.disable()
        shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.category = ReportCategory.objects.order_by('id').first()
        self._anonymous_token: Optional[str] = None

    # --- the "app": sends requests like the real client would ---
    def call(self, method: str, url: str, data: Any = None, token: Optional[str] = None,
             anonymous_session: bool = True, encrypt: Optional[bool] = None) -> Resp:
        """
        token=None: with RSA the app always needs a session, so an anonymous one is used
        (anonymous_session=False sends no token at all).
        """
        encrypt = self.rsa if encrypt is None else encrypt
        if token is None and self.rsa and anonymous_session:
            token = self.anonymous_token()
        headers = {'HTTP_AUTHORIZATION': f'Bearer {token}'} if token else {}
        if data is None:
            body = ''
        elif encrypt:
            body = json.dumps(crypto.encrypt_json(data, _SERVER_KEY.public_key()))
        else:
            body = json.dumps(data)
        if method == 'GET':
            response = self.client.get(API + url, **headers)
        else:
            response = self.client.generic(method, API + url, body, content_type='application/json', **headers)

        parsed = json.loads(response.content) if response.content else None
        if response.get('X-OpenCity-Encrypted') == '1':
            parsed = crypto.decrypt_json(parsed, _CLIENT_KEY)
        return Resp(response.status_code, parsed, response)

    def get(self, url, token=None, **kwargs):
        return self.call('GET', url, None, token, **kwargs)

    def post(self, url, data=None, token=None, **kwargs):
        return self.call('POST', url, {} if data is None else data, token, **kwargs)

    def auth(self, endpoint: str, data: Optional[dict] = None) -> Resp:
        """register / login / anonymous: the app adds its RSA public key."""
        return self.post(f'/auth/{endpoint}', {**(data or {}), 'client_public_key': CLIENT_PUBLIC_PEM},
                         anonymous_session=False)

    def anonymous_token(self) -> str:
        if self._anonymous_token is None:
            response = self.auth('anonymous')
            self.assertEqual(response.status, 201, response.body)
            self._anonymous_token = response.body['secondary_token']
        return self._anonymous_token

    # --- data helpers ---
    def make_user(self, username='alice_1', password=PASSWORD, admin=False):
        account_type = AccountType.objects.get(name=AccountType.ADMIN if admin else AccountType.USER)
        return AppUser.objects.create(username=username, display_name=username.title(),
                                      password_hash=hash_password(password), account_type=account_type)

    def login(self, username='alice_1', password=PASSWORD) -> str:
        response = self.auth('login', {'username': username, 'password': password})
        self.assertEqual(response.status, 200, response.body)
        return response.body['secondary_token']

    def report_payload(self, **overrides):
        payload = {
            'title': 'Candeeiro avariado',
            'description': 'O candeeiro não acende há três noites.',
            'category_id': self.category.id,
            'latitude': 38.7223,
            'longitude': -9.1393,
            'address': 'Avenida da Liberdade, Lisboa',
            'severity': 'MEDIUM',
        }
        payload.update(overrides)
        return payload

    def create_report(self, token):
        response = self.post('/reports', self.report_payload(), token)
        self.assertEqual(response.status, 201, response.body)
        return response.body


# === Functional tests (plain JSON; repeated with RSA at the end of the file) ===========================

class PublicEndpointsTests(ApiTestCase):
    def test_server_info(self):
        response = self.get('/server-info', anonymous_session=False)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body['api_version'], 'v1')
        self.assertEqual(response.body['rsa_enabled'], self.rsa)
        self.assertTrue(response.body['anonymous_allowed'])

    def test_trailing_slash_is_optional(self):
        self.assertEqual(self.get('/server-info/', anonymous_session=False).status, 200)

    def test_categories(self):
        response = self.get('/categories')
        self.assertEqual(response.status, 200)
        self.assertGreater(len(response.body), 0)

    def test_unknown_report_is_404(self):
        response = self.get('/reports/00000000-0000-0000-0000-000000000000')
        self.assertEqual(response.status, 404)
        self.assertEqual(response.body['error']['code'], 'not_found')

    def test_wrong_method_is_405(self):
        response = self.post('/categories')
        self.assertEqual(response.status, 405)
        self.assertEqual(response.raw['Allow'], 'GET')


class AuthTests(ApiTestCase):
    def test_register_returns_both_tokens(self):
        response = self.auth('register', {'username': 'bob_99', 'password': PASSWORD, 'display_name': 'Bob B'})
        self.assertEqual(response.status, 201, response.body)
        body = response.body
        self.assertTrue(body['primary_token'])
        self.assertTrue(body['secondary_token'])
        self.assertNotEqual(body['primary_token'], body['secondary_token'])
        self.assertFalse(body['anonymous'])
        self.assertEqual(body['user']['username'], 'bob_99')
        # The password is stored hashed
        self.assertNotEqual(AppUser.objects.get(username='bob_99').password_hash, PASSWORD)

    def test_register_validation(self):
        response = self.auth('register', {'username': 'Ab', 'password': 'short'})
        self.assertEqual(response.status, 400)
        fields = response.body['error']['fields']
        self.assertIn('username', fields)
        self.assertIn('password', fields)

    def test_register_rejects_uppercase_username(self):
        response = self.auth('register', {'username': 'Alice_1', 'password': PASSWORD})
        self.assertEqual(response.status, 400)

    def test_register_duplicate_username(self):
        self.make_user('alice_1')
        response = self.auth('register', {'username': 'alice_1', 'password': PASSWORD})
        self.assertEqual(response.status, 400)

    def test_login_wrong_password(self):
        self.make_user()
        response = self.auth('login', {'username': 'alice_1', 'password': 'wrong-password'})
        self.assertEqual(response.status, 401)
        self.assertEqual(response.body['error']['code'], 'invalid_credentials')

    def test_me_and_logout(self):
        self.make_user()
        token = self.login()
        response = self.get('/me', token)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body['username'], 'alice_1')

        self.assertEqual(self.post('/auth/logout', token=token).status, 204)
        response = self.get('/me', token)
        self.assertEqual(response.status, 401)
        self.assertEqual(response.body['error']['code'], 'invalid_token')

    def test_me_refuses_anonymous(self):
        response = self.get('/me')
        self.assertEqual(response.status, 401)
        self.assertEqual(response.raw['WWW-Authenticate'], 'Bearer')


class DoubleTokenTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.make_user()
        response = self.auth('login', {'username': 'alice_1', 'password': PASSWORD})
        self.primary = response.body['primary_token']
        self.secondary = response.body['secondary_token']

    def test_refresh_gives_new_secondary_and_revokes_old(self):
        response = self.post('/auth/refresh', token=self.primary)
        self.assertEqual(response.status, 200, response.body)
        new_secondary = response.body['secondary_token']
        self.assertNotIn('primary_token', response.body)
        self.assertNotEqual(new_secondary, self.secondary)
        self.assertEqual(self.get('/me', new_secondary).status, 200)
        self.assertEqual(self.get('/me', self.secondary).status, 401)

    def test_tokens_are_not_interchangeable(self):
        # The primary token does not work on normal calls, the secondary does not refresh
        self.assertEqual(self.get('/me', self.primary).status, 401)
        self.assertEqual(self.post('/auth/refresh', token=self.secondary).status, 401)

    def test_logout_revokes_both_tokens(self):
        self.assertEqual(self.post('/auth/logout', token=self.secondary).status, 204)
        self.assertEqual(self.post('/auth/refresh', token=self.primary).status, 401)
        self.assertEqual(AuthSession.objects.count(), 0)


class AnonymousTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.make_user()
        self.user_token = self.login()
        self.report = self.create_report(self.user_token)
        self.post(f"/reports/{self.report['id']}/comments", {'content': 'Também reparei.'}, self.user_token)

    def test_anonymous_session(self):
        response = self.auth('anonymous')
        self.assertEqual(response.status, 201)
        self.assertTrue(response.body['anonymous'])
        self.assertIsNone(response.body['user'])

    def test_anonymous_can_read(self):
        token = self.anonymous_token()
        self.assertEqual(self.get('/reports', token).status, 200)
        self.assertEqual(self.get(f"/reports/{self.report['id']}", token).status, 200)
        self.assertEqual(self.get(f"/reports/{self.report['id']}/history", token).status, 200)

    def test_anonymous_does_not_see_comment_authors(self):
        comment = self.get(f"/reports/{self.report['id']}/comments", self.anonymous_token()).body['results'][0]
        self.assertIsNone(comment['author_id'])
        self.assertIsNone(comment['author_display_name'])
        comment = self.get(f"/reports/{self.report['id']}/comments", self.user_token).body['results'][0]
        self.assertEqual(comment['author_display_name'], 'Alice_1')

    def test_anonymous_cannot_write(self):
        token = self.anonymous_token()
        report_id = self.report['id']
        for response in (
            self.post('/reports', self.report_payload(), token),
            self.post(f'/reports/{report_id}/comments', {'content': 'x'}, token),
            self.call('PUT', f'/reports/{report_id}/vote', token=token),
            self.post(f'/reports/{report_id}/photos', {'photo': base64.b64encode(PNG).decode()}, token),
        ):
            self.assertEqual(response.status, 401, response.body)
            self.assertEqual(response.body['error']['code'], 'account_required')

    def test_anonymous_disabled(self):
        with override_settings(ANONYMOUS_LOGIN=False):
            self.assertEqual(self.auth('anonymous').status, 403)
            self.assertEqual(self.get('/reports', self.user_token).status, 200)
        token = self.anonymous_token()
        with override_settings(ANONYMOUS_LOGIN=False):
            self.assertEqual(self.get('/reports', token).status, 401)


class ReportTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.make_user()
        self.token = self.login()

    def test_create_report_matches_draft(self):
        body = self.create_report(self.token)
        for field in ('id', 'author_id', 'title', 'description', 'category_id', 'latitude', 'longitude',
                      'address', 'severity', 'status', 'created_at', 'updated_at'):
            self.assertIn(field, body)
        self.assertEqual(body['status'], 'REPORTED')
        self.assertEqual(body['author_id'], str(AppUser.objects.get(username='alice_1').id))
        self.assertTrue(body['created_at'].endswith('Z'))
        # The creation is the first history entry
        self.assertEqual(ReportStatusHistory.objects.filter(report_id=body['id']).count(), 1)

    def test_create_report_validation(self):
        response = self.post('/reports', self.report_payload(
            title='', latitude=200, longitude='x', category_id=99999, severity='HUGE'), self.token)
        self.assertEqual(response.status, 400)
        self.assertEqual(set(response.body['error']['fields']),
                         {'title', 'latitude', 'longitude', 'category_id', 'severity'})

    def test_list_filter_and_pagination(self):
        self.create_report(self.token)
        self.post('/reports', self.report_payload(severity='HIGH'), self.token)
        response = self.get('/reports?severity=HIGH&page_size=1')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body['count'], 1)
        self.assertEqual(response.body['results'][0]['severity'], 'HIGH')
        self.assertEqual(self.get('/reports?page=abc').status, 400)

    def test_detail_and_history(self):
        report = self.create_report(self.token)
        self.assertEqual(self.get(f"/reports/{report['id']}").body['photos'], [])
        history = self.get(f"/reports/{report['id']}/history").body
        self.assertEqual([h['status'] for h in history], ['REPORTED'])


class CommentTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.make_user()
        self.token = self.login()
        self.url = f"/reports/{self.create_report(self.token)['id']}/comments"

    def test_comment_and_reply(self):
        response = self.post(self.url, {'content': 'Também reparei.'}, self.token)
        self.assertEqual(response.status, 201, response.body)
        parent_id = response.body['id']
        reply = self.post(self.url, {'content': 'Obrigado!', 'reply_to_id': parent_id}, self.token)
        self.assertEqual(reply.status, 201)
        self.assertEqual(reply.body['reply_to_id'], parent_id)
        self.assertEqual(self.get(self.url).body['count'], 2)

    def test_comment_validation(self):
        self.assertEqual(self.post(self.url, {'content': '   '}, self.token).status, 400)
        self.assertEqual(self.post(self.url, {'content': 'x', 'reply_to_id': 'nope'}, self.token).status, 400)


class VoteTests(ApiTestCase):
    def test_vote_is_idempotent(self):
        self.make_user()
        token = self.login()
        url = f"/reports/{self.create_report(token)['id']}/vote"

        self.assertEqual(self.call('PUT', url, token=token).body['vote_count'], 1)
        body = self.call('PUT', url, token=token).body
        self.assertEqual(body['vote_count'], 1)
        self.assertTrue(body['has_voted'])

        body = self.call('DELETE', url, token=token).body
        self.assertEqual(body['vote_count'], 0)
        self.assertFalse(body['has_voted'])
        self.assertEqual(self.call('DELETE', url, token=token).status, 200)
        self.assertEqual(ReportVote.objects.count(), 0)


class PhotoTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.make_user('alice_1')
        self.make_user('mallory')
        self.token = self.login('alice_1')
        self.url = f"/reports/{self.create_report(self.token)['id']}/photos"

    def upload(self, token, content=PNG):
        return self.post(self.url, {'photo': base64.b64encode(content).decode()}, token)

    def test_author_uploads_photo(self):
        response = self.upload(self.token)
        self.assertEqual(response.status, 201, response.body)
        self.assertEqual(response.body['content_type'], 'image/png')
        self.assertEqual(ReportPhoto.objects.count(), 1)
        self.assertEqual(self.upload(self.token).status, 409)  # same file twice

    def test_only_author_can_upload(self):
        self.assertEqual(self.upload(self.login('mallory')).status, 403)

    def test_rejects_non_image_and_bad_base64(self):
        self.assertEqual(self.upload(self.token, content=b'MZ not an image').status, 400)
        self.assertEqual(self.post(self.url, {'photo': '***'}, self.token).status, 400)
        self.assertEqual(self.post(self.url, {}, self.token).status, 400)


class StatusTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.make_user('alice_1')
        self.make_user('admin_1', admin=True)
        self.user_token = self.login('alice_1')
        self.admin_token = self.login('admin_1')
        self.report = self.create_report(self.user_token)
        self.url = f"/reports/{self.report['id']}/status"

    def test_admin_changes_status(self):
        response = self.call('PATCH', self.url, {'status': 'CONFIRMED'}, self.admin_token)
        self.assertEqual(response.status, 200, response.body)
        self.assertEqual(response.body['status'], 'CONFIRMED')
        history = self.get(f"/reports/{self.report['id']}/history").body
        self.assertEqual([h['status'] for h in history], ['REPORTED', 'CONFIRMED'])

    def test_non_admin_forbidden(self):
        self.assertEqual(self.call('PATCH', self.url, {'status': 'CONFIRMED'}, self.user_token).status, 403)
        self.assertEqual(self.call('PATCH', self.url, {'status': 'CONFIRMED'}).status, 401)

    def test_invalid_or_same_status(self):
        self.assertEqual(self.call('PATCH', self.url, {'status': 'DONE'}, self.admin_token).status, 400)
        self.assertEqual(self.call('PATCH', self.url, {'status': 'REPORTED'}, self.admin_token).status, 400)
        self.assertEqual(Report.objects.get(pk=self.report['id']).status.name, 'REPORTED')


# === Plain-JSON-only behaviour ========================================================================

class PlainModeTests(ApiTestCase):
    def test_reads_need_no_token_at_all(self):
        self.assertEqual(self.get('/reports', anonymous_session=False).status, 200)

    def test_public_key_not_available(self):
        self.assertEqual(self.get('/public-key', anonymous_session=False).status, 404)


# === RSA layer =========================================================================================

class RsaLayerTests(ApiTestCase):
    rsa = True

    def test_public_key_matches_server_key(self):
        response = self.get('/public-key', anonymous_session=False)
        self.assertEqual(response.status, 200)
        self.assertNotIn('X-OpenCity-Encrypted', response.raw)  # bootstrap: plain JSON
        key = crypto.load_client_public_key(response.body['public_key'])
        self.assertEqual(key.public_numbers(), _SERVER_KEY.public_key().public_numbers())

    def test_responses_are_encrypted(self):
        response = self.client.get(API + '/categories', HTTP_AUTHORIZATION=f'Bearer {self.anonymous_token()}')
        self.assertEqual(response['X-OpenCity-Encrypted'], '1')
        self.assertEqual(set(json.loads(response.content)), {'key', 'nonce', 'data'})

    def test_encrypted_response_needs_session(self):
        response = self.get('/reports', anonymous_session=False)
        self.assertEqual(response.status, 401)
        self.assertEqual(response.body['error']['code'], 'session_required')

    def test_plain_body_is_refused(self):
        self.make_user()
        response = self.post('/auth/login', {'username': 'alice_1', 'password': PASSWORD,
                                             'client_public_key': CLIENT_PUBLIC_PEM},
                             anonymous_session=False, encrypt=False)
        self.assertEqual(response.status, 400)
        self.assertEqual(response.body['error']['code'], 'decryption_failed')

    def test_tampered_body_is_refused(self):
        envelope = crypto.encrypt_json({'client_public_key': CLIENT_PUBLIC_PEM}, _SERVER_KEY.public_key())
        data = bytearray(base64.b64decode(envelope['data']))
        data[0] ^= 1
        envelope['data'] = base64.b64encode(bytes(data)).decode()
        response = self.client.post(API + '/auth/anonymous', json.dumps(envelope), content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_login_needs_client_key(self):
        response = self.post('/auth/anonymous', {}, anonymous_session=False)
        self.assertEqual(response.status, 400)
        self.assertIn('client_public_key', response.body['error']['fields'])
        response = self.post('/auth/anonymous', {'client_public_key': 'not a key'}, anonymous_session=False)
        self.assertEqual(response.status, 400)


class EncryptedPublicEndpointsTests(PublicEndpointsTests):
    rsa = True


class EncryptedAuthTests(AuthTests):
    rsa = True


class EncryptedDoubleTokenTests(DoubleTokenTests):
    rsa = True


class EncryptedAnonymousTests(AnonymousTests):
    rsa = True


class EncryptedReportTests(ReportTests):
    rsa = True


class EncryptedCommentTests(CommentTests):
    rsa = True


class EncryptedVoteTests(VoteTests):
    rsa = True


class EncryptedPhotoTests(PhotoTests):
    rsa = True


class EncryptedStatusTests(StatusTests):
    rsa = True
