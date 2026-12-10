"""Redis, the memory every process of the server shares (ticket #244, phase 2 of the high-concurrency architecture).

It is optional: the deployment gives it with ``REDIS_URL`` (``redis://host:port/db``); without it each process keeps its
own caches, as before. It only ever holds what can be worked out again from the databases and files (cached results,
progress, notices to the pages, limits per user): Redis can be restarted at any time and loses nothing but time.
"""
from __future__ import annotations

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


def close() -> None:
    global _client
    with _client_guard:
        if _client is not None:
            try:
                _client.close()
            finally:
                _client = None
