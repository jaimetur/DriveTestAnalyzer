"""Background jobs kept in PostgreSQL, so a restart loses none of them (ticket #244, phase 2 of the high-concurrency
architecture).

The calculations whose queue lived only in the memory of the server (a Route Comparison, a Methodology Impact, the GAP
by core node of a Saved Scoring) are recorded here when they are queued, by kind and key (the key of the calculation:
asked again while it is on its way, it is the same job). Each process of the application that queues jobs is an
*instance*, which says it is alive every ``HEARTBEAT_SECONDS``; the jobs of an instance that stopped (it leaves at once
when it stops cleanly, or stops saying it is alive when it ends abruptly) are taken by a live one, which queues them
again with what each kind registered in ``RESUMERS``. A job taken over ``MAX_RESUMES`` times is given up.

The other work already survives restarts in its own tables (the Saved Scorings, the Reporting runs, the CDRs being
written), and without PostgreSQL (``DATABASE_URL``) nothing is recorded: every function here then does nothing. A
database that stops answering never stops the application either: it is left alone for ``RETRY_SECONDS``.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import time
import uuid
from threading import Event, Lock, Thread
from typing import Any, Callable

from src.modules.core import app_database
from src.modules.core.task_processes import json_value

LOGGER = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 15
# An instance silent this long has stopped: its jobs are taken by a live one.
INSTANCE_TIMEOUT_SECONDS = 60
# A job taken over after this many restarts is given up (failed).
MAX_RESUMES = 3
# How often the progress of a job is written, at most.
PROGRESS_SECONDS = 5.0
# Ended jobs are kept this long, for troubleshooting.
KEEP_ENDED_DAYS = 7
# A database that did not answer is left alone this long.
RETRY_SECONDS = 30.0
# How long a write here waits for a connection of the pool.
CONNECTION_TIMEOUT_SECONDS = 2.0

ACTIVE_STATUSES = ('queued', 'running')

SCHEMA = """
CREATE TABLE IF NOT EXISTS background_job_instances (
    instance TEXT PRIMARY KEY,
    host TEXT NOT NULL DEFAULT '',
    pid INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    heartbeat_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS background_jobs (
    id BIGSERIAL PRIMARY KEY,
    kind TEXT NOT NULL,
    job_key TEXT NOT NULL,
    workspace TEXT NOT NULL DEFAULT '',
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
    owner TEXT NOT NULL DEFAULT '',
    requested_by TEXT NOT NULL DEFAULT '',
    resumes INTEGER NOT NULL DEFAULT 0,
    progress INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS background_jobs_active_key ON background_jobs (kind, job_key)
    WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS background_jobs_owner ON background_jobs (owner) WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS background_jobs_finished ON background_jobs (finished_at) WHERE status IN ('done', 'failed');
"""

# What queues again the job of each kind taken from a stopped instance: called with the job (its kind, key, workspace,
# payload, requested_by and resumes), outside any transaction. It queues it with track() under the same kind and key.
RESUMERS: dict[str, Callable[[dict[str, Any]], None]] = {}

INSTANCE = f'{socket.gethostname()}/{os.getpid()}/{uuid.uuid4().hex[:12]}'

_schema_ready = False
_schema_guard = Lock()
_unavailable_until = 0.0
_progress_written: dict[tuple[str, str], float] = {}
_progress_guard = Lock()
_stop = Event()
_thread: Thread | None = None


class JobInterrupted(BaseException):
    """A job cut by the server stopping: neither done nor failed (a live instance takes it again). A BaseException, so
    the code that records the failures of a job lets it through."""


def enabled() -> bool:
    """Whether jobs are recorded: the application has a PostgreSQL database that answered lately."""
    return app_database.configured() and time.monotonic() >= _unavailable_until


def _execute(statement: str, parameters: Any = None, *, fetch: str = '') -> Any:
    """Run a statement in its own transaction (None when the database does not answer: it is then left alone for
    RETRY_SECONDS, and the caller goes on without it)."""
    global _unavailable_until
    if not enabled():
        return None
    try:
        _ensure_schema()
        with app_database.pool().connection(timeout=CONNECTION_TIMEOUT_SECONDS) as connection:
            cursor = connection.execute(statement, parameters)
            if fetch == 'one':
                return cursor.fetchone()
            if fetch == 'all':
                return cursor.fetchall()
            return cursor.rowcount
    except Exception as exc:  # noqa: BLE001 - the application goes on without it
        _unavailable_until = time.monotonic() + RETRY_SECONDS
        LOGGER.warning('Background jobs: PostgreSQL did not answer (%s); retried in %s s.', type(exc).__name__, RETRY_SECONDS)
        return None


def _ensure_schema() -> None:
    global _schema_ready
    if _schema_ready:
        return
    with _schema_guard:
        if _schema_ready:
            return
        with app_database.pool().connection(timeout=CONNECTION_TIMEOUT_SECONDS) as connection:
            # (One process at a time: CREATE ... IF NOT EXISTS of two at once may still clash.)
            connection.execute("SELECT pg_advisory_xact_lock(hashtext('drivetest-analyzer background_jobs schema'))")
            connection.execute(SCHEMA)
        _schema_ready = True


def _columns(row: Any, cursor_columns: tuple[str, ...]) -> dict[str, Any]:
    return dict(zip(cursor_columns, row))


_JOB_COLUMNS = ('id', 'kind', 'job_key', 'workspace', 'payload', 'status', 'owner', 'requested_by', 'resumes')


def track(kind: str, key: str, payload: dict[str, Any], *, workspace: str = '', requested_by: str = '') -> bool:
    """Record a job queued by this instance (the same kind and key on its way is the same job, taken by this instance if
    its own stopped). Whether it is recorded."""
    row = _execute(
        """INSERT INTO background_jobs (kind, job_key, workspace, payload, owner, requested_by)
           VALUES (%(kind)s, %(key)s, %(workspace)s, %(payload)s::jsonb, %(owner)s, %(requested_by)s)
           ON CONFLICT (kind, job_key) WHERE status IN ('queued', 'running') DO UPDATE
               SET owner = %(owner)s, payload = EXCLUDED.payload, updated_at = now(),
                   status = CASE WHEN background_jobs.owner = %(owner)s THEN background_jobs.status ELSE 'queued' END
           RETURNING id""",
        {'kind': kind, 'key': key, 'workspace': workspace, 'payload': json.dumps(payload, default=json_value),
         'owner': INSTANCE, 'requested_by': requested_by}, fetch='one')
    return row is not None


def started(kind: str, key: str) -> None:
    """The job is running now."""
    _execute("""UPDATE background_jobs SET status = 'running', started_at = now(), updated_at = now()
                WHERE kind = %s AND job_key = %s AND status IN ('queued', 'running')""", (kind, key))


def progressed(kind: str, key: str, progress: int, message: str = '') -> None:
    """How the job goes (written every PROGRESS_SECONDS at most)."""
    if not enabled():
        return
    now = time.monotonic()
    with _progress_guard:
        if now - _progress_written.get((kind, key), 0.0) < PROGRESS_SECONDS:
            return
        _progress_written[(kind, key)] = now
    _execute("""UPDATE background_jobs SET status = 'running', progress = %s, message = %s, updated_at = now()
                WHERE kind = %s AND job_key = %s AND status IN ('queued', 'running')""",
             (int(progress), str(message)[:500], kind, key))


def ended(kind: str, key: str, error: str = '') -> None:
    """The job is done, or failed with ``error``."""
    with _progress_guard:
        _progress_written.pop((kind, key), None)
    _execute("""UPDATE background_jobs SET status = %s, error = %s, progress = CASE WHEN %s = 'done' THEN 100 ELSE progress END,
                       finished_at = now(), updated_at = now()
                WHERE kind = %s AND job_key = %s AND status IN ('queued', 'running')""",
             ('failed' if error else 'done', str(error)[:2000], 'failed' if error else 'done', kind, key))


def active_jobs(kind: str | None = None) -> list[dict[str, Any]]:
    """The jobs queued or running, of every instance."""
    rows = _execute(f"SELECT {', '.join(_JOB_COLUMNS)} FROM background_jobs WHERE status IN ('queued', 'running')"
                    + (' AND kind = %s' if kind else '') + ' ORDER BY id', (kind,) if kind else None, fetch='all')
    return [_columns(row, _JOB_COLUMNS) for row in rows or []]


def heartbeat() -> None:
    """This instance is alive."""
    _execute("""INSERT INTO background_job_instances (instance, host, pid) VALUES (%s, %s, %s)
                ON CONFLICT (instance) DO UPDATE SET heartbeat_at = now()""",
             (INSTANCE, socket.gethostname(), os.getpid()))


def leave() -> None:
    """This instance stops: its jobs are taken at once by the next one to start (or a live one)."""
    _execute('DELETE FROM background_job_instances WHERE instance = %s', (INSTANCE,))


def adopt() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Take the queued and running jobs of the instances that stopped: those taken MAX_RESUMES times already are given
    up; the others are this instance's now, queued (to be queued again with their RESUMERS). Returns both."""
    given_up = _execute(
        f"""UPDATE background_jobs SET status = 'failed', finished_at = now(), updated_at = now(),
                  error = 'Interrupted by ' || (resumes + 1) || ' application restarts, so it is not resumed again.'
           WHERE status IN ('queued', 'running') AND owner <> %(owner)s AND resumes >= %(max)s
             AND owner NOT IN (SELECT instance FROM background_job_instances
                               WHERE heartbeat_at > now() - make_interval(secs => %(timeout)s))
           RETURNING {', '.join(_JOB_COLUMNS)}""",
        {'owner': INSTANCE, 'max': MAX_RESUMES, 'timeout': INSTANCE_TIMEOUT_SECONDS}, fetch='all') or []
    rows = _execute(
        f"""UPDATE background_jobs SET owner = %(owner)s, status = 'queued', resumes = resumes + 1, updated_at = now(),
                   message = 'Resumed after an application restart'
            WHERE status IN ('queued', 'running') AND owner <> %(owner)s
              AND owner NOT IN (SELECT instance FROM background_job_instances
                                WHERE heartbeat_at > now() - make_interval(secs => %(timeout)s))
            RETURNING {', '.join(_JOB_COLUMNS)}""",
        {'owner': INSTANCE, 'timeout': INSTANCE_TIMEOUT_SECONDS}, fetch='all') or []
    return [_columns(row, _JOB_COLUMNS) for row in rows], [_columns(row, _JOB_COLUMNS) for row in given_up]


Reported = Callable[[list[dict[str, Any]], list[dict[str, Any]]], None]


def resume(taken: tuple[list[dict[str, Any]], list[dict[str, Any]]], on_resumed: Reported | None = None) -> list[dict[str, Any]]:
    """Queue again the jobs taken from stopped instances (adopt) with the RESUMERS of their kinds; those of a kind nobody
    resumes (or that fail to) end failed. ``on_resumed(resumed, not_resumed)`` is told, with those given up among the
    latter. Returns those queued again."""
    jobs, not_resumed = taken
    not_resumed = [{**job, 'error': f'Interrupted by {job["resumes"] + 1} application restarts.'} for job in not_resumed]
    resumed: list[dict[str, Any]] = []
    for job in jobs:
        resumer = RESUMERS.get(job['kind'])
        try:
            if resumer is None:
                raise LookupError(f'No way to resume the jobs of kind {job["kind"]}.')
            resumer(job)
            resumed.append(job)
        except Exception as exc:  # noqa: BLE001 - the others are resumed
            error = f'Not resumed after an application restart: {type(exc).__name__}: {exc}'
            ended(job['kind'], job['job_key'], error)
            not_resumed.append({**job, 'error': error})
    if (resumed or not_resumed) and on_resumed is not None:
        on_resumed(resumed, not_resumed)
    return resumed


def purge() -> None:
    """Forget the jobs that ended KEEP_ENDED_DAYS ago, and the instances silent for as long."""
    _execute("DELETE FROM background_jobs WHERE status IN ('done', 'failed') AND finished_at < now() - make_interval(days => %s)",
             (KEEP_ENDED_DAYS,))
    _execute('DELETE FROM background_job_instances WHERE heartbeat_at < now() - make_interval(days => %s)', (KEEP_ENDED_DAYS,))


def start(on_resumed: Reported | None = None, ready: Callable[[], bool] = lambda: True) -> bool:
    """Say this instance is alive from now on, and take the jobs of the instances that stopped, every HEARTBEAT_SECONDS
    once the application is ``ready`` (in a thread of its own). Whether it started (not without PostgreSQL)."""
    global _thread
    if not app_database.configured() or (_thread is not None and _thread.is_alive()):
        return False
    _stop.clear()

    def loop() -> None:
        purged_at = 0.0
        while True:
            try:
                heartbeat()
                if ready():
                    resume(adopt(), on_resumed)
                if time.monotonic() - purged_at > 3600:
                    purge()
                    purged_at = time.monotonic()
            except Exception:  # noqa: BLE001 - tried again at the next beat
                LOGGER.exception('Background jobs: the beat of this instance failed.')
            if _stop.wait(HEARTBEAT_SECONDS):
                return
    _thread = Thread(target=loop, name='background-jobs', daemon=True)
    _thread.start()
    return True


def stop() -> None:
    """Stop saying this instance is alive and leave (its jobs are taken by the next instance to start)."""
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=5)
        _thread = None
    if app_database.configured():
        leave()
