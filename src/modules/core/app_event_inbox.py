"""App Events written through PostgreSQL (ticket #244, phase 2 of the high-concurrency architecture).

Every action of the application records an App Event in its workspace (``audit_logs``). Written straight into SQLite,
each one waited for the workspace to be free: a request behind a long write (a CDR copied, a materialization) waited
with it, and the events written with ``try_add_log`` were lost after a quarter of a second. With PostgreSQL
(``DATABASE_URL``), an event goes first into ``app_event_inbox`` (at once, whatever runs in the workspace), and every
``FLUSH_SECONDS`` the events of each workspace are moved into its ``audit_logs`` together, in one short write. Before
the App Events of a workspace are read (App Logs, their export, a transfer, a copy of the workspace), those still in
the inbox are moved too.

``audit_logs`` stays the record of the App Events: App Logs, its export, the backups, restores, transfers and
Database Management read it as before. Without PostgreSQL (or while it does not answer), the events are written into
``audit_logs`` directly, as before.

Each event is moved once. A batch is marked as being moved (``moving_since``) before it is written into the workspace,
and removed from the inbox afterwards; a batch still marked ``MOVING_SECONDS`` later belongs to a process that stopped
in between, so before it is written again, the events the workspace already has (the same user, action, details and
time, to the microsecond) are left out.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Callable, Iterable

from src.modules.core import workspace_store
from src.modules.core import app_database

LOGGER = logging.getLogger(__name__)

# How often the events in the inbox are moved into their workspaces.
FLUSH_SECONDS = 2.0
# Events moved in one write.
BATCH_SIZE = 5000
# How long the moving in the background waits for a busy workspace (it tries again later), and how long a read waits.
BACKGROUND_WAIT_SECONDS = 5.0
READ_WAIT_SECONDS = 0.2
# The events of a workspace whose database is gone are kept this long (it may be being restored or moved).
KEEP_ORPHANS_DAYS = 7
# A batch marked as being moved this long ago belongs to a process that stopped while moving it.
MOVING_SECONDS = 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_event_inbox (
    id BIGSERIAL PRIMARY KEY,
    workspace TEXT NOT NULL,
    username TEXT NOT NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT '',
    added_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS app_event_inbox_workspace ON app_event_inbox (workspace, id);
ALTER TABLE app_event_inbox ADD COLUMN IF NOT EXISTS moving_since TIMESTAMPTZ;
"""
_SCHEMA = ('app_event_inbox', SCHEMA)

# The databases of the workspaces (set by the application): only their events go through the inbox. Those of any other
# database (a copy being imported, compared or restored, which is moved or deleted afterwards) are written into it
# directly, so they go wherever it goes. Without it (a module used on its own), every database goes through the inbox.
WORKSPACE_DATABASES: Callable[[], Iterable[str | Path]] | None = None
# How long the list of the workspace databases is kept before it is read again.
WORKSPACES_SECONDS = 30.0

_stop = Event()
_thread: Thread | None = None
_workspaces: tuple[float, frozenset[str]] = (0.0, frozenset())
_workspaces_guard = Lock()


def _workspace(db_path: str | Path) -> str:
    return str(Path(db_path).resolve())


def _is_workspace(workspace: str) -> bool:
    global _workspaces
    if WORKSPACE_DATABASES is None:
        return True
    with _workspaces_guard:
        read_at, known = _workspaces
        if time.monotonic() - read_at > WORKSPACES_SECONDS or workspace not in known:
            try:
                known = frozenset(_workspace(path) for path in WORKSPACE_DATABASES())
            except Exception:  # noqa: BLE001 - written into the database directly, as before
                return False
            _workspaces = (time.monotonic(), known)
    return workspace in known


def add(db_path: str | Path, username: str, action: str, details: str, created_at: str, origin: str) -> bool:
    """Put an App Event of the workspace of ``db_path`` in the inbox; whether it is there (False without PostgreSQL,
    while it does not answer, or for a database that is not a workspace's: the caller writes it into the database)."""
    if not app_database.available():
        return False
    # A workspace in PostgreSQL takes its events at once: writing one never waits for a writer of the workspace there
    # (see workspace_store, which counts it as a write without its lock).
    from src.modules.core import workspace_store
    if workspace_store.in_postgresql(db_path):
        return False
    workspace = _workspace(db_path)
    if not _is_workspace(workspace):
        return False
    row = app_database.execute(
        'INSERT INTO app_event_inbox (workspace, username, action, details, created_at, origin) '
        'VALUES (%s, %s, %s, %s, %s, %s) RETURNING id',
        (workspace, str(username), str(action), str(details or ''), str(created_at), str(origin or '')),
        fetch='one', schema=_SCHEMA, what='App Events')
    return row is not None


def _audit_columns(connection: sqlite3.Connection) -> set[str]:
    return {str(row[1]) for row in connection.execute('PRAGMA table_info(audit_logs)').fetchall()}


def _take_batch(workspace: str) -> tuple[list[tuple], bool]:
    """Mark as being moved the oldest events of a workspace that nobody is moving; with whether some of them belong to a
    process that stopped while moving them (the workspace may have them already)."""
    with app_database.pool().connection(timeout=app_database.CONNECTION_TIMEOUT_SECONDS) as inbox:
        rows = inbox.execute(
            'SELECT id, username, action, details, created_at, origin, moving_since IS NOT NULL FROM app_event_inbox '
            'WHERE workspace = %s AND (moving_since IS NULL OR moving_since < now() - make_interval(secs => %s)) '
            'ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED', (workspace, MOVING_SECONDS, BATCH_SIZE)).fetchall()
        if rows:
            inbox.execute('UPDATE app_event_inbox SET moving_since = now() WHERE id = ANY(%s)', ([row[0] for row in rows],))
    return [tuple(row[:6]) for row in rows], any(row[6] for row in rows)


def _write_batch(workspace: str, rows: list[tuple], suspect: bool, wait_seconds: float) -> None:
    """Write a batch into the workspace's audit_logs in one transaction (without the events it already has, for a batch
    a stopped process may have written). The App Events change nothing the reads kept of the workspace read."""
    from src.modules.core.repository import uncounted_workspace_writes
    with uncounted_workspace_writes(), closing(workspace_store.connect(workspace, timeout=wait_seconds)) as target, target:
        target.execute(f'PRAGMA busy_timeout = {max(1, int(wait_seconds * 1000))}')
        if suspect:
            times = sorted({str(row[4]) for row in rows})
            present: set[tuple] = set()
            for start in range(0, len(times), 500):
                chunk = times[start:start + 500]
                present.update(tuple(item) for item in target.execute(
                    f'SELECT username, action, details, created_at FROM audit_logs WHERE created_at IN ({", ".join("?" for _ in chunk)})',
                    chunk).fetchall())
            rows = [row for row in rows if tuple(row[1:5]) not in present]
        if 'origin' in _audit_columns(target):
            target.executemany('INSERT INTO audit_logs (username, action, details, created_at, origin) VALUES (?, ?, ?, ?, ?)',
                               [tuple(row[1:]) for row in rows])
        else:
            # (A workspace not opened since App Events had an origin: it gets one when it is.)
            target.executemany('INSERT INTO audit_logs (username, action, details, created_at) VALUES (?, ?, ?, ?)',
                               [tuple(row[1:5]) for row in rows])


def flush(db_path: str | Path, wait_seconds: float = BACKGROUND_WAIT_SECONDS) -> int:
    """Move the App Events of a workspace from the inbox into its ``audit_logs``, oldest first; how many. Waits at most
    ``wait_seconds`` for a busy workspace: what it could not move stays for later."""
    if not app_database.available():
        return 0
    workspace = _workspace(db_path)
    moved = 0
    try:
        app_database.ensure_schema(*_SCHEMA)
        while True:
            if not workspace_store.exists(workspace):
                app_database.execute(
                    'DELETE FROM app_event_inbox WHERE workspace = %s AND added_at < now() - make_interval(days => %s)',
                    (workspace, KEEP_ORPHANS_DAYS), what='App Events')
                return moved
            rows, suspect = _take_batch(workspace)
            if not rows:
                return moved
            ids = [row[0] for row in rows]
            try:
                _write_batch(workspace, rows, suspect, wait_seconds)
            except sqlite3.Error as exc:
                # (A busy workspace: given back, to be moved at the next pass.)
                app_database.execute('UPDATE app_event_inbox SET moving_since = NULL WHERE id = ANY(%s)', (ids,), what='App Events')
                LOGGER.debug('App Events of %s left in the inbox: %s', workspace, exc)
                return moved
            app_database.execute('DELETE FROM app_event_inbox WHERE id = ANY(%s)', (ids,), what='App Events')
            moved += len(rows)
            if len(rows) < BATCH_SIZE:
                return moved
    except Exception as exc:  # noqa: BLE001 - they stay in the inbox
        app_database.failed(exc, 'App Events')
        return moved


def waiting_workspaces() -> list[str]:
    """The workspaces with App Events in the inbox."""
    rows = app_database.execute('SELECT DISTINCT workspace FROM app_event_inbox', fetch='all', schema=_SCHEMA, what='App Events')
    return [str(row[0]) for row in rows or []]


def flush_all(wait_seconds: float = BACKGROUND_WAIT_SECONDS) -> int:
    """Move the App Events of every workspace with some in the inbox."""
    return sum(flush(workspace, wait_seconds) for workspace in waiting_workspaces())


def start() -> bool:
    """Move the App Events in the inbox into their workspaces every FLUSH_SECONDS (in a thread of its own); whether it
    started (not without PostgreSQL)."""
    global _thread
    if not app_database.configured() or (_thread is not None and _thread.is_alive()):
        return False
    _stop.clear()

    def loop() -> None:
        while not _stop.wait(FLUSH_SECONDS):
            try:
                flush_all()
            except Exception:  # noqa: BLE001 - tried again at the next pass
                LOGGER.exception('App Events: moving the inbox failed.')
    _thread = Thread(target=loop, name='app-event-inbox', daemon=True)
    _thread.start()
    return True


def stop(wait_seconds: float = 10.0) -> None:
    """Stop moving them in the background, after moving what is in the inbox (what a busy workspace keeps waits there
    for the next start)."""
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=FLUSH_SECONDS + BACKGROUND_WAIT_SECONDS)
        _thread = None
    if app_database.configured():
        deadline = time.monotonic() + wait_seconds
        for workspace in waiting_workspaces():
            if time.monotonic() >= deadline:
                break
            flush(workspace, min(BACKGROUND_WAIT_SECONDS, max(0.1, deadline - time.monotonic())))
