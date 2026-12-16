"""The leader among the processes of the server (phase 7 of the high-concurrency architecture, ticket #244).

With several processes serving the same data (replicas of the web server, worker processes), the work that must run
once for the whole server runs only in one of them, the *leader*: the schedules (backups, Reporting, emails, RadioLogs,
alarms), idle work, the background jobs taken over from a process that stopped, and what a start recovers.

The leader is the process holding a PostgreSQL advisory lock on a connection of its own: it is released the moment
that process ends or its connection drops, and another process takes it within ``RETRY_SECONDS``. Without PostgreSQL
there is one process, which is the leader. ``DTA_LEADER=0`` keeps a process from ever leading (a replica that only
serves pages).

**The stand-in** (``DTA_LEADER=standby``, with the address of the control process in ``DTA_CONTROL_URL``) serves pages as the
others, and leads only while the control process is down: once it has not answered for ``TAKE_OVER_AFTER`` seconds (a
deployment takes less). One that hangs may still hold the lock: the stand-in ends its connection, so there are never two
leaders for longer than a check. It gives the lead back by itself: at once to a control process that starts (which claims
it, see start), and to one that answers again.
"""
from __future__ import annotations

import logging
import os
import time
import urllib.request
from contextlib import contextmanager
from threading import Event, Lock, Thread
from typing import Any, Callable, Iterator

from src.modules.core import app_database

LOGGER = logging.getLogger(__name__)
LOCK_NAME = 'dta:leader'
RETRY_SECONDS = 10.0
CLAIM_NAME = 'dta:leader:claim'
STANDBY = 'standby'
# How the connection of the stand-in is called in PostgreSQL, so a control process that starts knows whom to ask.
STANDBY_CONNECTION = 'dta-stand-in-leader'
STANDBY_CHECK_SECONDS = 3.0
TAKE_OVER_AFTER = 120.0
GIVE_BACK_AFTER = 2
CLAIM_SECONDS = 30.0

_guard = Lock()
_connection: Any = None
_leader = False
_since = 0.0
_stop = Event()
_thread: Thread | None = None
_listeners: list[Callable[[bool], None]] = []
# The stand-in: since when the control process does not answer, and how many times in a row it has answered again.
_silent_since: float | None = None
_answers = 0


def may_lead() -> bool:
    return os.environ.get('DTA_LEADER', '1') != '0'


def is_standby() -> bool:
    """Whether this process leads only while the control one is down."""
    return os.environ.get('DTA_LEADER', '1').strip().lower() == STANDBY


def is_control() -> bool:
    """Whether this process is the control one: neither a replica that only serves pages nor the stand-in."""
    return may_lead() and not is_standby()


def is_leader() -> bool:
    """Whether this process does the work of the whole server now."""
    if not may_lead():
        return False
    if not app_database.configured():
        return not is_standby()
    with _guard:
        return _leader


def status() -> dict[str, Any]:
    return {'standby': is_standby(), 'leader': is_leader(), 'since': _since if is_leader() else None, 'may_lead': may_lead(),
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


# -- the stand-in -------------------------------------------------------------------------------------------------------

def _control_answers() -> bool:
    """Whether the control process answers (its event loop: one that hangs does not, though its container runs)."""
    address = os.environ.get('DTA_CONTROL_URL', '').rstrip('/')
    if not address:
        return True
    try:
        with urllib.request.urlopen(f'{address}/healthz', timeout=5) as answer:  # noqa: S310 - the address of the deployment
            return answer.status == 200
    except OSError:
        return False


# Who holds the lock of the leader: its backend and the name of its connection (an advisory lock of one 64-bit key).
_HOLDER_SQL = """SELECT a.pid, a.application_name FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid
WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1
  AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())
  AND l.classid::bigint = ((hashtext(%(name)s)::bigint >> 32) & 4294967295)
  AND l.objid::bigint = (hashtext(%(name)s)::bigint & 4294967295)"""


def _claimed() -> bool:
    """Whether a control process that starts is asking for the lead."""
    if _connection.execute('SELECT pg_try_advisory_lock(hashtext(%s))', (CLAIM_NAME,)).fetchone()[0]:
        _connection.execute('SELECT pg_advisory_unlock(hashtext(%s))', (CLAIM_NAME,))
        return False
    return True


def _give_back(reason: str) -> None:
    """Stop leading, and only then let the lock go."""
    LOGGER.warning('The stand-in gives the lead back to the control process: %s.', reason)
    _set(False)
    _drop_connection()


def _drop_connection() -> None:
    global _connection
    connection, _connection = _connection, None
    if connection is not None:
        try:
            connection.close()
        except Exception:  # noqa: BLE001 - the lock goes with the connection either way
            pass


def _stand_in_once() -> None:
    """One check of the stand-in: take the lead when the control process has been silent long enough, give it back when it
    is there again."""
    global _connection, _silent_since, _answers
    answers = _control_answers()
    if answers:
        _silent_since, _answers = None, _answers + 1
    else:
        _silent_since, _answers = (time.monotonic() if _silent_since is None else _silent_since), 0
    if _leader:
        if answers and _answers >= GIVE_BACK_AFTER:
            _give_back('it answers again')
            return
        try:
            claimed = _claimed()
        except Exception:  # noqa: BLE001 - the connection dropped, and the lock with it
            _give_back('the connection that held it dropped')
            return
        if claimed:
            _give_back('it is starting')
        return
    if answers or time.monotonic() - _silent_since < TAKE_OVER_AFTER:
        _drop_connection()
        return
    import psycopg
    if _connection is None:
        _connection = psycopg.connect(app_database._conninfo(), autocommit=True, application_name=STANDBY_CONNECTION,  # noqa: SLF001
                                      connect_timeout=app_database.CHECK_TIMEOUT_SECONDS)
    if _claimed():
        return  # (It is starting right now.)
    if not _connection.execute('SELECT pg_try_advisory_lock(hashtext(%s))', (LOCK_NAME,)).fetchone()[0]:
        # It does not answer but still holds the lock: it hangs. Without its connection it stops leading at its next check.
        for pid, name in _connection.execute(_HOLDER_SQL, {'name': LOCK_NAME}).fetchall():
            LOGGER.warning('The control process does not answer and still leads: its connection %s (%s) ends.', pid, name)
            _connection.execute('SELECT pg_terminate_backend(%s)', (pid,))
        return  # (The lock, at the next check.)
    LOGGER.warning('The control process has not answered for %.0f s: this one stands in for it.', time.monotonic() - _silent_since)
    _set(True)


def _claim() -> None:
    """The control process starts and the stand-in leads: ask for the lead and wait for it, so what a start recovers is
    recovered by this process as always."""
    holders = _connection.execute(_HOLDER_SQL, {'name': LOCK_NAME}).fetchall()
    if not any(name == STANDBY_CONNECTION for _pid, name in holders):
        return
    LOGGER.info('The stand-in leads: this control process asks for the lead.')
    _connection.execute('SELECT pg_advisory_lock(hashtext(%s))', (CLAIM_NAME,))
    try:
        until = time.monotonic() + CLAIM_SECONDS
        while not _leader and time.monotonic() < until and not _stop.wait(0.5):
            _try_once()
        if not _leader:
            # (The stand-in does not listen: it hangs. Its connection ends, as it would end that of this process.)
            for pid, name in _connection.execute(_HOLDER_SQL, {'name': LOCK_NAME}).fetchall():
                if name == STANDBY_CONNECTION:
                    _connection.execute('SELECT pg_terminate_backend(%s)', (pid,))
            _try_once()
    finally:
        _connection.execute('SELECT pg_advisory_unlock(hashtext(%s))', (CLAIM_NAME,))


def _loop() -> None:
    once, seconds = (_stand_in_once, STANDBY_CHECK_SECONDS) if is_standby() else (_try_once, RETRY_SECONDS)
    while not _stop.is_set():
        try:
            once()
        except Exception as exc:  # noqa: BLE001 - PostgreSQL away: no leader here until it answers again
            LOGGER.warning('Leadership not checked: %s', exc)
            _set(False)
            if is_standby():
                _drop_connection()  # (It may be a dead one: a new one at the next check.)
        _stop.wait(seconds)


def start() -> bool:
    """Contend for the leadership in the background (with PostgreSQL); whether this process is the leader already."""
    global _thread
    if not may_lead() or not app_database.configured():
        return is_leader()
    if _thread is None or not _thread.is_alive():
        _stop.clear()
        try:
            if not is_standby():
                _try_once()
                if not _leader:
                    _claim()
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
