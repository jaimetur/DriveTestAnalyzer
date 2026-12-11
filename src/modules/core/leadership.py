"""The leader among the processes of the server (phase 7 of the high-concurrency architecture, ticket #244).

With several processes serving the same data (replicas of the web server, worker processes), the work that must run
once for the whole server runs only in one of them, the *leader*: the schedules (backups, Reporting, emails, RadioLogs,
alarms), idle work, the background jobs taken over from a process that stopped, and what a start recovers.

The leader is the process holding a PostgreSQL advisory lock on a connection of its own: it is released the moment
that process ends or its connection drops, and another process takes it within ``RETRY_SECONDS``. Without PostgreSQL
there is one process, which is the leader. ``DTA_LEADER=0`` keeps a process from ever leading (a replica that only
serves pages).
"""
from __future__ import annotations

import logging
import os
import time
from contextlib import contextmanager
from threading import Event, Lock, Thread
from typing import Any, Callable, Iterator

from src.modules.core import app_database

LOGGER = logging.getLogger(__name__)
LOCK_NAME = 'dta:leader'
RETRY_SECONDS = 10.0

_guard = Lock()
_connection: Any = None
_leader = False
_since = 0.0
_stop = Event()
_thread: Thread | None = None
_listeners: list[Callable[[bool], None]] = []


def may_lead() -> bool:
    return os.environ.get('DTA_LEADER', '1') != '0'


def is_leader() -> bool:
    """Whether this process does the work of the whole server now."""
    if not may_lead():
        return False
    if not app_database.configured():
        return True
    with _guard:
        return _leader


def status() -> dict[str, Any]:
    return {'leader': is_leader(), 'since': _since if is_leader() else None, 'may_lead': may_lead(),
            'shared': app_database.configured()}


def on_change(listener: Callable[[bool], None]) -> None:
    """Call ``listener`` with the new state each time this process becomes or stops being the leader."""
    _listeners.append(listener)


def _set(leader: bool) -> None:
    global _leader, _since
    with _guard:
        changed = leader != _leader
        _leader = leader
        if leader and changed:
            _since = time.time()
    if changed:
        LOGGER.info('This process %s the leader of the server.', 'is now' if leader else 'is no longer')
        for listener in list(_listeners):
            try:
                listener(leader)
            except Exception:  # noqa: BLE001 - a listener never stops the leadership
                LOGGER.exception('A leadership listener failed.')


def _try_once() -> None:
    """Hold the lock on the connection of the leader, taking it when free; drop the leadership when the connection is
    gone."""
    global _connection
    import psycopg
    if _connection is not None:
        try:
            _connection.execute('SELECT 1')
            if _leader:
                return
        except Exception:  # noqa: BLE001 - the connection dropped: the lock went with it
            try:
                _connection.close()
            except Exception:  # noqa: BLE001
                pass
            _connection = None
            _set(False)
    if _connection is None:
        _connection = psycopg.connect(app_database._conninfo(), autocommit=True,  # noqa: SLF001
                                      connect_timeout=app_database.CHECK_TIMEOUT_SECONDS)
    taken = _connection.execute('SELECT pg_try_advisory_lock(hashtext(%s))', (LOCK_NAME,)).fetchone()[0]
    _set(bool(taken))


def _loop() -> None:
    while not _stop.is_set():
        try:
            _try_once()
        except Exception as exc:  # noqa: BLE001 - PostgreSQL away: no leader here until it answers again
            LOGGER.warning('Leadership not checked: %s', exc)
            _set(False)
        _stop.wait(RETRY_SECONDS)


def start() -> bool:
    """Contend for the leadership in the background (with PostgreSQL); whether this process is the leader already."""
    global _thread
    if not may_lead() or not app_database.configured():
        return is_leader()
    if _thread is None or not _thread.is_alive():
        _stop.clear()
        try:
            _try_once()
        except Exception as exc:  # noqa: BLE001 - tried again by the thread
            LOGGER.warning('Leadership not taken at start: %s', exc)
        _thread = Thread(target=_loop, name='dta-leadership', daemon=True)
        _thread.start()
    return is_leader()


@contextmanager
def exclusive(name: str, timeout_seconds: float = 1800.0) -> Iterator[None]:
    """Work only one process of the server does at a time (several replicas starting at once upgrade a workspace
    database one after another): a PostgreSQL advisory lock on a connection of its own; nothing without PostgreSQL."""
    if not app_database.configured():
        yield
        return
    import psycopg
    connection = psycopg.connect(app_database._conninfo(), autocommit=True,  # noqa: SLF001
                                 connect_timeout=app_database.CHECK_TIMEOUT_SECONDS)
    try:
        connection.execute(f"SET lock_timeout = '{int(timeout_seconds * 1000)}ms'")
        connection.execute('SELECT pg_advisory_lock(hashtext(%s))', (f'dta:exclusive:{name}',))
        yield
    finally:
        # (Closing the connection releases the lock.)
        connection.close()


def stop() -> None:
    """Leave the leadership (the application stops): another process takes it at once."""
    global _connection
    _stop.set()
    if _connection is not None:
        try:
            _connection.close()
        except Exception:  # noqa: BLE001
            pass
        _connection = None
    _set(False)
