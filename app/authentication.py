"""
Login system: decorators, double token and the RSA layer.

Each endpoint is written like this:

    @api(['GET'])           # methods, JSON errors, decrypts request.data / encrypts the response
    @anonymous_allowed      # anyone: anonymous session or account   (no decorator = no check)
    def view(request): ...

    @login_required         # needs an account (anonymous sessions are refused)
    @admin_required         # needs an administrator account

Tokens travel OUTSIDE the encrypted body, in the header  Authorization: Bearer <token>,
so the server knows the session, and therefore which client key encrypts the response.

Settings (.env):
    RSA_LAYER=1        bodies encrypted (default). 0 = plain JSON.
    ANONYMOUS_LOGIN=1  anonymous sessions allowed (default). 0 = every endpoint needs an account.
"""
import hashlib
import secrets
from datetime import timedelta
from functools import wraps
from typing import Callable, Iterable, Optional, Tuple

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from app import crypto
from app.models import AppUser, AuthSession
from app.responses import ApiError, Forbidden, NotAuthenticated, parse_json_body

PRIMARY = 'primary'
SECONDARY = 'secondary'


# --- Passwords --------------------------------------------------------------------------------------

def hash_password(password: str) -> str:
    return make_password(password)


def verify_password(user: Optional[AppUser], password: str) -> bool:
    if user is None:
        # Hash anyway, so a wrong username takes as long to answer as a wrong password.
        make_password(password)
        return False
    return check_password(password, user.password_hash)


# --- Tokens -----------------------------------------------------------------------------------------

def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _new_token() -> Tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, _hash_token(token)


def create_session(user: Optional[AppUser], client_public_key: str) -> Tuple[AuthSession, str, str]:
    """New session for an account (or anonymous when user is None). Returns (session, primary, secondary)."""
    now = timezone.now()
    primary, primary_hash = _new_token()
    secondary, secondary_hash = _new_token()
    session = AuthSession.objects.create(
        user=user,
        client_public_key=client_public_key,
        primary_token_hash=primary_hash,
        primary_expires_at=now + timedelta(days=settings.PRIMARY_TOKEN_LIFETIME_DAYS),
        secondary_token_hash=secondary_hash,
        secondary_expires_at=now + timedelta(hours=settings.SECONDARY_TOKEN_LIFETIME_HOURS),
    )
    return session, primary, secondary


def refresh_secondary_token(session: AuthSession) -> str:
    """Replaces the secondary token of the session (the old one stops working)."""
    secondary, secondary_hash = _new_token()
    session.secondary_token_hash = secondary_hash
    # The secondary token never outlives the primary one
    session.secondary_expires_at = min(
        timezone.now() + timedelta(hours=settings.SECONDARY_TOKEN_LIFETIME_HOURS), session.primary_expires_at
    )
    session.save(update_fields=['secondary_token_hash', 'secondary_expires_at'])
    return secondary


def _read_bearer_token(request: HttpRequest) -> Optional[str]:
    header = request.headers.get('Authorization', '')
    if not header:
        return None
    scheme, _, token = header.partition(' ')
    if scheme.lower() != 'bearer' or not token.strip():
        return ''  # header present but malformed
    return token.strip()


def _authenticate(request: HttpRequest, token_kind: str) -> None:
    """Sets request.auth_session and request.app_user (account, or None for anonymous / no session)."""
    request.auth_session = None
    request.app_user = None
    token = _read_bearer_token(request)
    request.auth_header_present = token is not None
    if not token:
        return
    now = timezone.now()
    token_hash = _hash_token(token)
    if token_kind == PRIMARY:
        lookup = {'primary_token_hash': token_hash, 'primary_expires_at__gt': now}
    else:
        lookup = {'secondary_token_hash': token_hash, 'secondary_expires_at__gt': now}
    session = AuthSession.objects.select_related('user__account_type').filter(**lookup).first()
    if session is None:
        raise NotAuthenticated('invalid_token', 'The token is invalid or has expired.')
    request.auth_session = session
    request.app_user = session.user


# --- Request / response encryption ------------------------------------------------------------------

def _read_body(request: HttpRequest) -> dict:
    """request.data: the JSON body, decrypted when the RSA layer is on."""
    body = parse_json_body(request)
    if not request.encrypted or not body:
        return body
    try:
        data = crypto.decrypt_json(body, crypto.server_private_key())
    except crypto.DecryptionError as error:
        raise ApiError(400, 'decryption_failed', str(error))
    if not isinstance(data, dict):
        raise ApiError(400, 'invalid_json', 'The decrypted content must be a JSON object.')
    return data


def _client_key(request: HttpRequest, key_in_body: bool):
    """RSA key used to encrypt the response: from the body (login) or from the session."""
    if key_in_body:
        pem = request.data.get('client_public_key')
        if not isinstance(pem, str) or not pem.strip():
            raise ApiError(400, 'validation_error', 'Invalid data.',
                           fields={'client_public_key': 'This field is required (RSA public key, PEM).'})
        try:
            return crypto.load_client_public_key(pem)
        except ValueError as error:
            raise ApiError(400, 'validation_error', 'Invalid data.', fields={'client_public_key': str(error)})
    if request.auth_session is None:
        raise NotAuthenticated('session_required',
                               'Encrypted responses need a session: POST /auth/anonymous or /auth/login first.')
    try:
        return crypto.load_client_public_key(request.auth_session.client_public_key)
    except ValueError:
        # Session created while RSA_LAYER was off: it has no client key
        raise NotAuthenticated('session_required', 'This session has no RSA key: log in again.')


def _encrypt_response(response: HttpResponse, public_key) -> HttpResponse:
    if response.status_code == 204 or not response.content:
        return response
    encrypted = JsonResponse(crypto.encrypt(response.content, public_key), status=response.status_code)
    encrypted['X-OpenCity-Encrypted'] = '1'
    for header in ('Allow', 'WWW-Authenticate'):
        if header in response:
            encrypted[header] = response[header]
    return encrypted


# --- Decorators -------------------------------------------------------------------------------------

def api(methods: Iterable[str], *, encrypted: bool = True, token: str = SECONDARY,
        key_in_body: bool = False) -> Callable:
    """
    Base decorator of every endpoint.
      methods      HTTP methods accepted (405 otherwise)
      encrypted    False only for the bootstrap endpoints (server-info, public-key)
      token        which token the Authorization header carries: SECONDARY (normal) or PRIMARY (refresh)
      key_in_body  the client sends its RSA public key in the body (register, login, anonymous)

    Errors raised before the client key is known (bad method, bad token, undecryptable body)
    are answered in plain JSON; everything after that is encrypted.
    """
    allowed = [method.upper() for method in methods]

    def decorator(view: Callable) -> Callable:
        @csrf_exempt  # the API authenticates with tokens, not cookies
        @wraps(view)
        def wrapper(request: HttpRequest, *args, **kwargs) -> HttpResponse:
            request.encrypted = settings.RSA_LAYER and encrypted
            try:
                if request.method not in allowed:
                    raise ApiError(405, 'method_not_allowed', f'Method {request.method} not allowed.',
                                   headers={'Allow': ', '.join(allowed)})
                _authenticate(request, token)
                request.data = _read_body(request)
                client_key = _client_key(request, key_in_body) if request.encrypted else None
            except ApiError as error:
                return error.to_response()

            try:
                response = view(request, *args, **kwargs)
            except ApiError as error:
                response = error.to_response()
            return _encrypt_response(response, client_key) if client_key is not None else response
        return wrapper
    return decorator


def anonymous_allowed(view: Callable) -> Callable:
    """Open to everyone when ANONYMOUS_LOGIN=1; otherwise needs an account."""
    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        if not settings.ANONYMOUS_LOGIN and request.app_user is None:
            raise NotAuthenticated('account_required', 'This server does not allow anonymous access.')
        return view(request, *args, **kwargs)
    return wrapper


def login_required(view: Callable) -> Callable:
    """Needs an account: anonymous sessions are refused."""
    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        if request.app_user is None:
            raise NotAuthenticated('account_required', 'You must be logged in to an account.')
        return view(request, *args, **kwargs)
    return wrapper


def admin_required(view: Callable) -> Callable:
    """Needs an administrator account."""
    @login_required
    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        if not request.app_user.is_admin:
            raise Forbidden('Only administrators can do this.')
        return view(request, *args, **kwargs)
    return wrapper
