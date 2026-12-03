"""Encryption of the secrets the tool keeps for itself (passwords of external databases).

A secret is stored encrypted (Fernet: AES-128-CBC + HMAC-SHA256) with the key of this server: the
``DRIVETEST_ANALYZER_SECRETS_KEY`` environment variable or, without it, the ``secrets.key`` file of the configuration
folder, created on first use and readable only by the user of the server. The key never travels with the configuration
exports, transfers or backups (see ``archive_configuration``): a secret restored on another server cannot be read there
and has to be entered again.
"""
from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

KEY_ENVIRONMENT_VARIABLE = 'DRIVETEST_ANALYZER_SECRETS_KEY'
KEY_FILE = 'secrets.key'


class SecretUnreadable(ValueError):
    """A stored secret that the key of this server cannot decrypt (saved on another server, or the key changed)."""


def key_path(config_dir: Path) -> Path:
    return Path(config_dir) / KEY_FILE


def _key(config_dir: Path) -> bytes:
    configured = str(os.environ.get(KEY_ENVIRONMENT_VARIABLE) or '').strip()
    if configured:
        return configured.encode('ascii')
    path = key_path(config_dir)
    if path.is_file():
        return path.read_bytes().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    temporary = path.with_suffix('.tmp')
    # (Created readable only by the user of the server before the key is written.)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'wb') as handle:
        handle.write(key)
    os.chmod(temporary, 0o600)
    try:
        # A key written meanwhile by another process wins: both read the same one afterwards.
        os.link(temporary, path)
    except FileExistsError:
        pass
    except OSError:
        # (A file system without hard links.)
        if not path.exists():
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path.read_bytes().strip()


def encrypt(config_dir: Path, secret: str) -> str:
    """The secret encrypted with the key of this server, as text ('' for an empty secret)."""
    if not secret:
        return ''
    return Fernet(_key(config_dir)).encrypt(secret.encode('utf-8')).decode('ascii')


def decrypt(config_dir: Path, token: str) -> str:
    """The secret of an encrypted token; raises SecretUnreadable when this server cannot read it."""
    if not token:
        return ''
    try:
        return Fernet(_key(config_dir)).decrypt(token.encode('ascii')).decode('utf-8')
    except (InvalidToken, ValueError) as exc:
        raise SecretUnreadable('The saved password cannot be read on this server: enter it again.') from exc


def readable(config_dir: Path, token: str) -> bool:
    try:
        decrypt(config_dir, token)
    except SecretUnreadable:
        return False
    return True
