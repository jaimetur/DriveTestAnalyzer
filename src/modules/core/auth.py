from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass, field


@dataclass(slots=True)
class SessionUser:
    username: str
    role: str
    session_marker: str = field(default_factory=lambda: secrets.token_urlsafe(12))


# Passwords are kept as scrypt hashes: ``scrypt$<log2 N>$<r>$<p>$<salt>$<hash>``. The work of each guess (2**15 by default,
# about 32 MB and a tenth of a second) is what makes a copy of the users table slow to try passwords against; the tests
# lower it (DTA_PASSWORD_HASH_LOG_N, set in tests/conftest.py). The hashes of earlier versions (``<salt>$<sha256>``, one
# round) are still accepted, and replaced by a scrypt one the next time their user signs in (see password_needs_rehash).
SCRYPT_LOG_N = max(4, min(20, int(os.environ.get('DTA_PASSWORD_HASH_LOG_N') or 15)))
SCRYPT_R = 8
SCRYPT_P = 1


def _scrypt(password: str, salt: bytes, log_n: int, r: int, p: int) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** log_n, r=r, p=p, maxmem=256 * 1024 * 1024, dklen=32).hex()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${SCRYPT_LOG_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${_scrypt(password, salt, SCRYPT_LOG_N, SCRYPT_R, SCRYPT_P)}"


def verify_password(password: str, stored_hash: str) -> bool:
    # A malformed stored hash can never match; reject it instead of raising.
    stored = str(stored_hash or "")
    if stored.startswith('scrypt$'):
        try:
            _name, log_n, r, p, salt, expected = stored.split('$')
            if not 4 <= int(log_n) <= 20 or not 1 <= int(r) <= 32 or not 1 <= int(p) <= 16:
                return False
            current = _scrypt(password, bytes.fromhex(salt), int(log_n), int(r), int(p))
        except (ValueError, MemoryError):
            return False
        return hmac.compare_digest(current, expected)
    salt, separator, expected = stored.partition("$")
    if not separator:
        return False
    current = hashlib.sha256(f"{salt}:{password}".encode()).hexdigest()
    return hmac.compare_digest(current, expected)


def password_needs_rehash(stored_hash: str) -> bool:
    """Whether a stored hash is one of an earlier version, or of a lower cost than this deployment asks for."""
    stored = str(stored_hash or "")
    if not stored.startswith('scrypt$'):
        return True
    try:
        return int(stored.split('$')[1]) < SCRYPT_LOG_N
    except (IndexError, ValueError):
        return True
