"""
RSA layer: encryption of request and response bodies (active when RSA_LAYER=1).

RSA alone can only encrypt ~190 bytes, so each message uses hybrid encryption:
  1. a random AES-256 key encrypts the JSON content (AES-GCM, which also detects tampering);
  2. that AES key is encrypted with the recipient's RSA public key (RSA-OAEP with SHA-256).

Envelope (the body that travels, in both directions):
    {"key": base64(RSA-OAEP(aes_key)), "nonce": base64(12 bytes), "data": base64(AES-GCM(json))}

  * client -> server: encrypted with the SERVER public key (GET /api/v1/public-key);
  * server -> client: encrypted with the CLIENT public key, sent at login/register/anonymous
    and stored in the client's session (found through the token in the Authorization header).
"""
import base64
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

MIN_CLIENT_KEY_BITS = 2048

_OAEP = padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)


class DecryptionError(Exception):
    pass


# --- Server key -------------------------------------------------------------------------------------

def generate_private_key(bits: int = 3072) -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=bits)


@lru_cache(maxsize=4)
def _load_private_key(path: str) -> rsa.RSAPrivateKey:
    try:
        pem = Path(path).read_bytes()
    except FileNotFoundError:
        raise ImproperlyConfigured(
            f'RSA_LAYER is on but there is no server key at {path}. '
            f'Create it with: python manage.py generate_rsa_keys'
        )
    return serialization.load_pem_private_key(pem, password=None)


def server_private_key() -> rsa.RSAPrivateKey:
    return _load_private_key(str(settings.RSA_PRIVATE_KEY_PATH))


def server_public_key_pem() -> str:
    return server_private_key().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode('ascii')


# --- Client key -------------------------------------------------------------------------------------

def load_client_public_key(pem: str) -> rsa.RSAPublicKey:
    """PEM (SubjectPublicKeyInfo) sent by the app. Raises ValueError when it is not a usable RSA key."""
    try:
        key = serialization.load_pem_public_key(pem.strip().encode('ascii'))
    except (ValueError, TypeError, UnicodeEncodeError):
        raise ValueError('Not a valid PEM public key.')
    if not isinstance(key, rsa.RSAPublicKey):
        raise ValueError('The key must be an RSA key.')
    if key.key_size < MIN_CLIENT_KEY_BITS:
        raise ValueError(f'The RSA key must have at least {MIN_CLIENT_KEY_BITS} bits.')
    return key


# --- Envelopes --------------------------------------------------------------------------------------

def encrypt(content: bytes, public_key: rsa.RSAPublicKey) -> Dict[str, str]:
    aes_key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    return {
        'key': base64.b64encode(public_key.encrypt(aes_key, _OAEP)).decode('ascii'),
        'nonce': base64.b64encode(nonce).decode('ascii'),
        'data': base64.b64encode(AESGCM(aes_key).encrypt(nonce, content, None)).decode('ascii'),
    }


def decrypt(envelope: Any, private_key: rsa.RSAPrivateKey) -> bytes:
    if not isinstance(envelope, dict) or not all(isinstance(envelope.get(k), str) for k in ('key', 'nonce', 'data')):
        raise DecryptionError('The body must be an envelope: {"key": ..., "nonce": ..., "data": ...}.')
    try:
        aes_key = private_key.decrypt(base64.b64decode(envelope['key'], validate=True), _OAEP)
        nonce = base64.b64decode(envelope['nonce'], validate=True)
        return AESGCM(aes_key).decrypt(nonce, base64.b64decode(envelope['data'], validate=True), None)
    except (ValueError, InvalidTag):
        # Wrong key, bad base64 or content changed in transit
        raise DecryptionError('The body could not be decrypted.')


def encrypt_json(data: Any, public_key: rsa.RSAPublicKey) -> Dict[str, str]:
    return encrypt(json.dumps(data).encode('utf-8'), public_key)


def decrypt_json(envelope: Any, private_key: rsa.RSAPrivateKey) -> Any:
    content = decrypt(envelope, private_key)
    try:
        return json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise DecryptionError('The decrypted content is not valid JSON.')
