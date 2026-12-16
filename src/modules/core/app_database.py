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
from threading import Lock, Thread, get_ident
from typing import Any, Iterator

DATABASE_URL_ENV = 'DATABASE_URL'
# Connections of each process (the web and each worker process have a pool of their own).
POOL_MIN_SIZE = 1
# (With the workspaces in PostgreSQL every request and background job holds one while it works: DTA_DATABASE_POOL_MAX.)
POOL_MAX_SIZE = max(4, int(os.environ.get('DTA_DATABASE_POOL_MAX') or 40))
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


def _reset_connection(connection: Any) -> None:
    """A connection given back to the pool: without the settings of whoever used it, and its TEMP tables when it made
    some (DISCARD ALL each time cost a few milliseconds a use, and pages use connections hundreds of times)."""
    connection.autocommit = True
    try:
        connection.isolation_level = None
        made_temp = getattr(connection, '_dta_temporary', True)
        connection.execute('RESET ALL; DISCARD TEMP' if made_temp else 'RESET ALL')
        connection._dta_temporary = False
        connection._dta_session_schema = None
    finally:
        connection.autocommit = False


# A connection given back by a thread waits a moment for the next use of that thread with the same key (the schema it
# set), so that a burst of uses (a page opens hundreds) takes one connection: no new settings, no reset between them.
LINGER_SECONDS = 0.25
_lingering: dict[tuple[int, str], tuple[Any, float]] = {}
_lingering_guard = Lock()
_janitor: Thread | None = None


def _idle(connection: Any) -> bool:
    from psycopg.pq import TransactionStatus
    return not connection.closed and connection.info.transaction_status == TransactionStatus.IDLE


def _put_back(connection: Any) -> None:
    try:
        pool().putconn(connection)
    except Exception:  # noqa: BLE001 - a connection the pool no longer wants is closed by it
        LOGGER.debug('A lingering connection could not go back to the pool.', exc_info=True)


def _sweep() -> None:
    """Give back the connections that waited longer than LINGER_SECONDS."""
    while True:
        time.sleep(LINGER_SECONDS / 2)
        now = time.monotonic()
        with _lingering_guard:
            expired = [key for key, (_connection, since) in _lingering.items() if now - since >= LINGER_SECONDS]
            connections = [_lingering.pop(key)[0] for key in expired]
        for connection in connections:
            _put_back(connection)


def forget_lingering(key: str) -> None:
    """Give back at once the connections kept for ``key`` (their schema was dropped or replaced)."""
    with _lingering_guard:
        connections = [_lingering.pop(ident)[0] for ident in [ident for ident in _lingering if ident[1] == key]]
    for connection in connections:
        _put_back(connection)


@contextmanager
def session(key: str, timeout: float = POOL_TIMEOUT_SECONDS) -> Iterator[Any]:
    """A connection of the pool for a block, kept a moment afterwards for the next block of this thread with the same
    ``key`` (see LINGER_SECONDS): idle, with the session that block left (the schema it set, never a TEMP table)."""
    global _janitor
    ident = (get_ident(), key)
    with _lingering_guard:
        held = _lingering.pop(ident, None)
    connection = held[0] if held is not None else None
    if connection is not None and not _idle(connection):
        _put_back(connection)
        connection = None
    if connection is None:
        connection = pool().getconn(timeout=timeout)
    finished = False
    try:
        yield connection
        finished = True
    finally:
        if finished and _idle(connection) and not getattr(connection, '_dta_temporary', False) \
                and len(_lingering) < POOL_MAX_SIZE // 2:
            with _lingering_guard:
                previous = _lingering.pop(ident, None)
                _lingering[ident] = (connection, time.monotonic())
                if _janitor is None or not _janitor.is_alive():
                    _janitor = Thread(target=_sweep, daemon=True, name='postgresql-lingering-connections')
                    _janitor.start()
            if previous is not None:
                _put_back(previous[0])
        else:
            if not _idle(connection):
                try:
                    connection.rollback()
                except Exception:  # noqa: BLE001 - the pool discards a broken connection
                    pass
            _put_back(connection)


def free_connections() -> int:
    """The connections of the pool of this process that can be taken without waiting for another one to be given back."""
    if not configured() or _pool is None:
        return 0
    stats = _pool.get_stats()
    if stats.get('requests_waiting'):
        return 0
    return int(stats.get('pool_available', 0)) + max(0, POOL_MAX_SIZE - int(stats.get('pool_size', 0)))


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
                                   # (No server-side prepared statements: their plans would name tables a schema made
                                   # again since, and the statements of the portable connections carry their values.)
                                   kwargs={'application_name': f'drivetest-analyzer-{os.getpid()}', 'prepare_threshold': None},
                                   # (TEMP tables of one request never reach the next one that takes the connection.)
                                   reset=_reset_connection)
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
