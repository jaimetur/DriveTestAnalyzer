"""The PostgreSQL database of the application, where its state moves step by step from the SQLite files (ticket #244,
phase 2 of the high-concurrency architecture).

It is optional: the deployment gives it with ``DATABASE_URL`` (``postgresql://user:password@host:port/database``); without
it (one person on a Mac, a NAS) the application keeps everything in SQLite, as before. Readers and writers of PostgreSQL
never wait for each other, and any process of the server (the web and its worker processes) uses it at once.

Connections come from a pool of this process (``connection()``), opened on first use; ``status()`` says whether it
answers, for the pages and checks of the server. The address is never written to a log: it holds the password.

The modules that keep data here use ``execute()`` (or ``available()`` and ``failed()``): a database that stops answering
never stops the application, it is left alone for ``RETRY_SECONDS`` while they go on without it.
"""
from __future__ import annotations

import logging
import os
import time
from contextlib import contextmanager
from threading import Lock
from typing import Any, Iterator

DATABASE_URL_ENV = 'DATABASE_URL'
# Connections of each process (the web and each worker process have a pool of their own).
POOL_MIN_SIZE = 1
POOL_MAX_SIZE = 20
# How long a request waits for a free connection, and for the database to answer a check.
POOL_TIMEOUT_SECONDS = 10.0
CHECK_TIMEOUT_SECONDS = 3

# A database that did not answer is left alone this long.
RETRY_SECONDS = 30.0
# How long a statement of execute() waits for a connection of the pool.
CONNECTION_TIMEOUT_SECONDS = 2.0

LOGGER = logging.getLogger(__name__)

_pool: Any = None
_pool_guard = Lock()
_unavailable_until = 0.0
_schemas_ready: set[str] = set()
_schema_guard = Lock()


def configured() -> bool:
    """Whether the deployment gives the application a PostgreSQL database."""
    return bool(os.environ.get(DATABASE_URL_ENV, '').strip())


def _conninfo() -> str:
    return os.environ.get(DATABASE_URL_ENV, '').strip()


def pool() -> Any:
    """The pool of connections of this process (opened on first use)."""
    global _pool
    if not configured():
        raise RuntimeError('The application has no PostgreSQL database (DATABASE_URL is not set).')
    with _pool_guard:
        if _pool is None:
            from psycopg_pool import ConnectionPool
            _pool = ConnectionPool(_conninfo(), min_size=POOL_MIN_SIZE, max_size=POOL_MAX_SIZE, timeout=POOL_TIMEOUT_SECONDS,
                                   name='drivetest-analyzer', open=True,
                                   kwargs={'application_name': f'drivetest-analyzer-{os.getpid()}'})
        return _pool


@contextmanager
def connection() -> Iterator[Any]:
    """A connection of the pool for a block: committed when the block ends, rolled back when it raises."""
    with pool().connection() as conn:
        yield conn


def available() -> bool:
    """Whether the application has a PostgreSQL database that answered lately."""
    return configured() and time.monotonic() >= _unavailable_until


def failed(exc: BaseException, what: str) -> None:
    """The database did not answer ``what``: it is left alone for RETRY_SECONDS."""
    global _unavailable_until
    _unavailable_until = time.monotonic() + RETRY_SECONDS
    LOGGER.warning('%s: PostgreSQL did not answer (%s); retried in %s s.', what, type(exc).__name__, RETRY_SECONDS)


def ensure_schema(name: str, statements: str) -> None:
    """Create the tables of a module once per process (``statements``: CREATE ... IF NOT EXISTS, one process at a
    time)."""
    if name in _schemas_ready:
        return
    with _schema_guard:
        if name in _schemas_ready:
            return
        with pool().connection(timeout=CONNECTION_TIMEOUT_SECONDS) as conn:
            # (Two processes running CREATE ... IF NOT EXISTS at once may still clash.)
            conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (f'drivetest-analyzer schema {name}',))
            conn.execute(statements)
        _schemas_ready.add(name)


def execute(statement: str, parameters: Any = None, *, fetch: str = '', schema: tuple[str, str] | None = None,
            what: str = 'PostgreSQL') -> Any:
    """Run a statement in its own transaction once the tables of ``schema`` (its name and statements) exist: the row
    (``fetch='one'``), the rows (``'all'``) or the number of rows. None when the database is not there or does not
    answer (see failed): the caller goes on without it."""
    if not available():
        return None
    try:
        if schema is not None:
            ensure_schema(*schema)
        with pool().connection(timeout=CONNECTION_TIMEOUT_SECONDS) as conn:
            cursor = conn.execute(statement, parameters)
            if fetch == 'one':
                return cursor.fetchone()
            if fetch == 'all':
                return cursor.fetchall()
            return cursor.rowcount
    except Exception as exc:  # noqa: BLE001 - the application goes on without it
        failed(exc, what)
        return None


def status() -> dict[str, Any]:
    """Whether the database is configured and answers, its version and how long it took (no address: it holds a
    password)."""
    if not configured():
        return {'configured': False, 'available': False}
    started = time.monotonic()
    try:
        import psycopg
        with psycopg.connect(_conninfo(), connect_timeout=CHECK_TIMEOUT_SECONDS) as conn:
            version = str(conn.execute('SHOW server_version').fetchone()[0])
        return {'configured': True, 'available': True, 'version': version,
                'milliseconds': round((time.monotonic() - started) * 1000)}
    except Exception as exc:  # noqa: BLE001 - told, never raised: the application goes on with SQLite
        return {'configured': True, 'available': False, 'error': type(exc).__name__,
                'milliseconds': round((time.monotonic() - started) * 1000)}


def close() -> None:
    """Close the pool of this process (when the application stops)."""
    global _pool, _unavailable_until
    with _pool_guard:
        _schemas_ready.clear()
        _unavailable_until = 0.0
        if _pool is not None:
            try:
                _pool.close()
            finally:
                _pool = None
