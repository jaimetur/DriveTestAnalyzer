"""The tokens of the Integration API v1: JSON Web Tokens signed with RS256 by the portal, checked by the portal and by
the workspace nodes with its public keys (``/oauth/jwks``).

The signing key lives in the control database (table ``integration_signing_keys``), its private part encrypted with
the key of the server (secret_store), so every process of the portal signs with the same one; a new key is made the
first time one is needed.
"""
from __future__ import annotations

import base64
import json
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from src.modules.core import secret_store

AUDIENCE = 'dta'
LIFETIME_SECONDS = 3600
KEYS_SQL = """
CREATE TABLE IF NOT EXISTS integration_signing_keys (
    kid TEXT PRIMARY KEY,
    private_key TEXT NOT NULL,
    public_pem TEXT NOT NULL,
    created_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
)
"""


class InvalidToken(ValueError):
    """A token that is not one of this portal, has expired, or is not for this audience."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def _int_b64(value: int) -> str:
    return _b64(value.to_bytes((value.bit_length() + 7) // 8, 'big'))


# The keys are read again once in this long: reading and decrypting them for every token made the sign-ins of many users
# at once wait for each other (a portal with 50 nodes, ticket #244).
KEYS_KEPT_SECONDS = 60.0
_kept: dict[tuple[str, str], tuple[float, Any]] = {}


def _kept_keys(repository: Any, name: str, read: Callable[[], Any]) -> Any:
    key = (str(getattr(repository, 'global_db_path', '')), name)
    found = _kept.get(key)
    if found is None or time.monotonic() - found[0] >= KEYS_KEPT_SECONDS:
        found = _kept[key] = (time.monotonic(), read())
    return found[1]


def forget_keys() -> None:
    """The keys are read again at their next use (the control database was replaced, or its keys changed)."""
    _kept.clear()


def signing_key(repository: Any, config_dir: Path) -> tuple[str, Any]:
    """The key id and private key the portal signs with (made the first time)."""
    return _kept_keys(repository, 'signing', lambda: _read_signing_key(repository, config_dir))


def _read_signing_key(repository: Any, config_dir: Path) -> tuple[str, Any]:
    _kept.pop((str(getattr(repository, 'global_db_path', '')), 'public'), None)
    with repository.global_connection() as conn:
        conn.execute(KEYS_SQL)
        row = conn.execute('SELECT kid, private_key FROM integration_signing_keys WHERE active = 1 ORDER BY created_at DESC LIMIT 1').fetchone()
        if row is not None:
            try:
                pem = secret_store.decrypt(config_dir, str(row['private_key'])).encode('utf-8')
                return str(row['kid']), serialization.load_pem_private_key(pem, password=None)
            except secret_store.SecretUnreadable:
                # Saved with the key of another server (a restore elsewhere): retired, and a new one made. The tokens it
                # signed stop being valid, as they would within the hour.
                conn.execute('UPDATE integration_signing_keys SET active = 0 WHERE kid = ?', (row['kid'],))
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        kid = uuid.uuid4().hex[:16]
        private_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()).decode('ascii')
        public_pem = key.public_key().public_bytes(serialization.Encoding.PEM,
                                                   serialization.PublicFormat.SubjectPublicKeyInfo).decode('ascii')
        conn.execute('INSERT INTO integration_signing_keys (kid, private_key, public_pem, created_at) VALUES (?, ?, ?, ?)',
                     (kid, secret_store.encrypt(config_dir, private_pem), public_pem, time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())))
        return kid, key


def public_keys(repository: Any) -> dict[str, Any]:
    return _kept_keys(repository, 'public', lambda: _read_public_keys(repository))


def _read_public_keys(repository: Any) -> dict[str, Any]:
    with repository.global_connection() as conn:
        conn.execute(KEYS_SQL)
        rows = conn.execute('SELECT kid, public_pem FROM integration_signing_keys WHERE active = 1').fetchall()
    return {str(row['kid']): serialization.load_pem_public_key(str(row['public_pem']).encode('ascii')) for row in rows}


def jwks(repository: Any) -> dict[str, Any]:
    """The public keys as a JSON Web Key Set."""
    keys = []
    for kid, key in public_keys(repository).items():
        numbers = key.public_numbers()
        keys.append({'kty': 'RSA', 'kid': kid, 'use': 'sig', 'alg': 'RS256', 'n': _int_b64(numbers.n), 'e': _int_b64(numbers.e)})
    return {'keys': keys}


def issue(repository: Any, config_dir: Path, issuer: str, claims: dict[str, Any], lifetime: int = LIFETIME_SECONDS) -> str:
    kid, key = signing_key(repository, config_dir)
    now = int(time.time())
    payload = {'iss': issuer, 'aud': AUDIENCE, 'iat': now, 'nbf': now, 'exp': now + lifetime, 'jti': uuid.uuid4().hex, **claims}
    header = {'alg': 'RS256', 'typ': 'JWT', 'kid': kid}
    signing_input = f"{_b64(json.dumps(header, separators=(',', ':')).encode())}.{_b64(json.dumps(payload, separators=(',', ':')).encode())}"
    signature = key.sign(signing_input.encode('ascii'), padding.PKCS1v15(), hashes.SHA256())
    return f'{signing_input}.{_b64(signature)}'


def verify(repository: Any, token: str, *, audience: str = AUDIENCE) -> dict[str, Any]:
    """The claims of a token signed by this portal, still valid and for ``audience``; InvalidToken otherwise."""
    try:
        return verify_with(public_keys(repository), token, audience=audience)
    except InvalidToken as exc:
        if 'unknown key' not in str(exc):
            raise
        # (Another process of the portal may have made a new one since they were read.)
        _kept.pop((str(getattr(repository, 'global_db_path', '')), 'public'), None)
        return verify_with(public_keys(repository), token, audience=audience)


def verify_with(keys: dict[str, Any], token: str, *, audience: str = AUDIENCE) -> dict[str, Any]:
    """``verify`` with the public keys given, by their id: how a workspace node checks a token of the portal."""
    try:
        header_b64, payload_b64, signature_b64 = token.split('.')
        header = json.loads(_unb64(header_b64))
        payload = json.loads(_unb64(payload_b64))
    except (ValueError, json.JSONDecodeError) as exc:
        raise InvalidToken('The token is malformed.') from exc
    if header.get('alg') != 'RS256':
        raise InvalidToken('The token is not signed with RS256.')
    key = keys.get(str(header.get('kid')))
    if key is None:
        raise InvalidToken('The token is signed with an unknown key.')
    try:
        key.verify(_unb64(signature_b64), f'{header_b64}.{payload_b64}'.encode('ascii'), padding.PKCS1v15(), hashes.SHA256())
    except Exception as exc:  # noqa: BLE001 - any failure of the signature
        raise InvalidToken('The signature of the token does not match.') from exc
    now = int(time.time())
    if int(payload.get('exp') or 0) < now or int(payload.get('nbf') or 0) > now + 60:
        raise InvalidToken('The token has expired.')
    audiences = payload.get('aud')
    if audience not in (audiences if isinstance(audiences, list) else [audiences]):
        raise InvalidToken('The token is not for this API.')
    return payload
