"""Redis, the memory every process of the server shares (ticket #244, phase 2 of the high-concurrency architecture).

It is optional: the deployment gives it with ``REDIS_URL`` (``redis://host:port/db``); without it each process keeps its
own caches, as before. It only ever holds what can be worked out again from the databases and files (cached results,
progress, notices to the pages, limits per user): Redis can be restarted at any time and loses nothing but time.
"""
from __future__ import annotations

import json
import os
import time
from threading import Lock
from typing import Any

REDIS_URL_ENV = 'REDIS_URL'
# How long a command waits for Redis before the caller goes on without it.
TIMEOUT_SECONDS = 1.0

_client: Any = None
_client_guard = Lock()


def configured() -> bool:
    """Whether the deployment gives the application a Redis server."""
    return bool(os.environ.get(REDIS_URL_ENV, '').strip())


def client() -> Any:
    """The Redis client of this process (connections pooled by the client itself)."""
    global _client
    if not configured():
        raise RuntimeError('The application has no Redis server (REDIS_URL is not set).')
    with _client_guard:
        if _client is None:
            import redis
            _client = redis.Redis.from_url(os.environ[REDIS_URL_ENV].strip(), socket_timeout=TIMEOUT_SECONDS,
                                           socket_connect_timeout=TIMEOUT_SECONDS, health_check_interval=30)
        return _client


def status() -> dict[str, Any]:
    """Whether Redis is configured and answers, its version and how long it took."""
    if not configured():
        return {'configured': False, 'available': False}
    started = time.monotonic()
    try:
        info = client().info('server')
        return {'configured': True, 'available': True, 'version': str(info.get('redis_version') or ''),
                'milliseconds': round((time.monotonic() - started) * 1000)}
    except Exception as exc:  # noqa: BLE001 - told, never raised: the application goes on without it
        return {'configured': True, 'available': False, 'error': type(exc).__name__,
                'milliseconds': round((time.monotonic() - started) * 1000)}


# Keys of this application in a Redis that others may share.
KEY_PREFIX = 'dta:'
# After a failure Redis is not asked again for this long: a request never waits for a Redis that does not answer.
RETRY_AFTER_SECONDS = 15.0
_unavailable_until = 0.0


def available() -> bool:
    """Whether Redis is configured and has not just failed (see RETRY_AFTER_SECONDS)."""
    return configured() and time.monotonic() >= _unavailable_until


def _failed() -> None:
    global _unavailable_until
    _unavailable_until = time.monotonic() + RETRY_AFTER_SECONDS


def get_json(key: str) -> Any:
    """The value kept under ``key`` (None when there is none, or Redis is not there)."""
    if not available():
        return None
    try:
        raw = client().get(KEY_PREFIX + key)
    except Exception:  # noqa: BLE001 - a cache: without it the caller works the value out
        _failed()
        return None
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def set_json(key: str, value: Any, ttl_seconds: float) -> bool:
    """Keep ``value`` under ``key`` for ``ttl_seconds`` (whether it was kept)."""
    if not available():
        return False
    try:
        client().set(KEY_PREFIX + key, json.dumps(value, default=str, separators=(',', ':')), px=max(1, int(ttl_seconds * 1000)))
        return True
    except Exception:  # noqa: BLE001 - a cache: without it the caller works the value out
        _failed()
        return False


def close() -> None:
    global _client
    with _client_guard:
        if _client is not None:
            try:
                _client.close()
            finally:
                _client = None
