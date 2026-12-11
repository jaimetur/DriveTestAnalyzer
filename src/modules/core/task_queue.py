"""The durable queue of the heavy background jobs (phase 7 of the high-concurrency architecture, ticket #244).

With ``DTA_TASK_QUEUE=1`` (and PostgreSQL), the heavy jobs the web process used to run in worker processes of its own
(see task_processes) are written to the ``task_queue`` table instead, and the job workers (``python -m
src.job_worker``, in containers of their own) take them: each takes the oldest job it may run with ``FOR UPDATE SKIP
LOCKED``, so two never take the same, the jobs a user waits for on screen first (a worker started with
``--interactive`` takes only those), never two jobs that change the data of the same workspace at once. A worker
writes the progress of its job, the work it leaves for the server to queue (``followups``) and its result in the row;
the web process waits for them as it waited for its own workers, and asks a job to stop through the row.

A job a worker was running when it stopped (its heartbeat older than ``WORKER_TIMEOUT_SECONDS``) is queued again
(``MAX_ATTEMPTS`` times at most). Without workers alive the web process runs the job itself, as before, so the queue
never leaves a job waiting forever.
"""
from __future__ import annotations

import json
import os
import socket
import time
import uuid
from typing import Any, Callable

from src.modules.core import app_database
from src.modules.core.task_processes import TaskFailed, TaskResult, TaskStopped, TaskWorkerError, json_value

SCHEMA_NAME = 'task_queue'
SCHEMA = """
CREATE TABLE IF NOT EXISTS task_queue (
    id BIGSERIAL PRIMARY KEY,
    task TEXT NOT NULL,
    payload JSONB NOT NULL,
    workspace TEXT NOT NULL DEFAULT '',
    interactive BOOLEAN NOT NULL DEFAULT FALSE,
    writes BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL DEFAULT 'queued',
    worker TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    progress JSONB,
    progress_seq INTEGER NOT NULL DEFAULT 0,
    followups JSONB NOT NULL DEFAULT '[]',
    result JSONB,
    error TEXT NOT NULL DEFAULT '',
    error_type TEXT NOT NULL DEFAULT '',
    trace TEXT NOT NULL DEFAULT '',
    stop_requested BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS task_queue_waiting ON task_queue (interactive DESC, id) WHERE status = 'queued';
CREATE UNIQUE INDEX IF NOT EXISTS task_queue_one_writer ON task_queue (workspace) WHERE status = 'running' AND writes;
CREATE TABLE IF NOT EXISTS task_workers (
    worker TEXT PRIMARY KEY,
    interactive BOOLEAN NOT NULL DEFAULT FALSE,
    job_id BIGINT,
    heartbeat_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
CHANNEL = 'dta_task_queue'
HEARTBEAT_SECONDS = 5
WORKER_TIMEOUT_SECONDS = 30
MAX_ATTEMPTS = 3
POLL_SECONDS = 0.3
# A job no worker took in this long is run by the web process itself (the workers are gone or busy for too long).
CLAIM_WAIT_SECONDS = 20.0
KEEP_ENDED_DAYS = 3
# The jobs that change the data of their workspace (the copies of its CDRs): one at a time per workspace.
WRITING_PREFIXES = ('auto_fields.', 'fill.', 'scoring_history.')


def enabled() -> bool:
    return os.environ.get('DTA_TASK_QUEUE') == '1' and app_database.configured()


def _ready() -> None:
    app_database.ensure_schema(SCHEMA_NAME, SCHEMA)


def _execute(statement: str, parameters: Any = None, *, fetch: str = '') -> Any:
    """A statement in its own transaction, its error raised (app_database.execute would take any error for PostgreSQL
    not answering, and leave it alone for a while)."""
    _ready()
    with app_database.pool().connection(timeout=app_database.CONNECTION_TIMEOUT_SECONDS) as conn:
        cursor = conn.execute(statement, parameters)
        if fetch == 'one':
            return cursor.fetchone()
        if fetch == 'all':
            return cursor.fetchall()
        return cursor.rowcount


def writes(task: str) -> bool:
    return task.startswith(WRITING_PREFIXES) or task.endswith('.fill')


# -- the side of the web process -----------------------------------------------------------------------------------

def enqueue(task: str, payload: dict[str, Any], *, workspace: str = '', interactive: bool = False) -> int:
    row = _execute('INSERT INTO task_queue (task, payload, workspace, interactive, writes) VALUES (%s, %s, %s, %s, %s) '
                   'RETURNING id', (task, json.dumps(payload, default=json_value), workspace, interactive, writes(task)),
                   fetch='one')
    _execute(f"SELECT pg_notify('{CHANNEL}', %s)", (str(row[0]),))
    return int(row[0])


def workers_alive(*, interactive: bool | None = None) -> int:
    row = _execute('SELECT COUNT(*) FROM task_workers WHERE heartbeat_at > now() - make_interval(secs => %s)'
                   + ('' if interactive is None else ' AND interactive = %s'),
                   (WORKER_TIMEOUT_SECONDS, *(() if interactive is None else (interactive,))), fetch='one')
    return int(row[0] or 0) if row else 0


def _row(job_id: int) -> dict[str, Any] | None:
    row = _execute('SELECT status, progress, progress_seq, followups, result, error, error_type, trace '
                   'FROM task_queue WHERE id = %s', (job_id,), fetch='one')
    if not row:
        return None
    keys = ('status', 'progress', 'progress_seq', 'followups', 'result', 'error', 'error_type', 'trace')
    return dict(zip(keys, row))


def request_stop(job_id: int) -> None:
    _execute("UPDATE task_queue SET stop_requested = TRUE WHERE id = %s", (job_id,))


def cancel_if_waiting(job_id: int) -> bool:
    """Take back a job no worker took yet (the web process runs it itself)."""
    row = _execute("UPDATE task_queue SET status = 'cancelled', ended_at = now() WHERE id = %s AND status = 'queued' "
                   'RETURNING id', (job_id,), fetch='one')
    return row is not None


class QueuedTaskPool:
    """As TaskProcessPool for the web process: ``run`` queues the job and waits for a job worker to run it."""

    def __init__(self, local: Any = None) -> None:
        # (The worker processes of the web process itself, when no job worker is alive.)
        self.local = local

    def start(self) -> None:
        _ready()
        if self.local is not None:
            self.local.start()

    def shutdown(self) -> None:
        if self.local is not None:
            self.local.shutdown()

    def stats(self) -> dict[str, Any]:
        return {'queue': True, 'workers': workers_alive(), **({'local': self.local.stats()} if self.local is not None else {})}

    def run(self, task: str, payload: dict[str, Any], should_stop: Callable[[], bool] | None = None,
            on_progress: Callable[..., None] | None = None, *, interactive: bool = False) -> TaskResult:
        # (Any worker takes a job a user waits for; the others only those not kept for them.)
        if self.local is not None and not workers_alive(interactive=None if interactive else False):
            return self.local.run(task, payload, should_stop=should_stop, on_progress=on_progress)
        job_id = enqueue(task, payload, workspace=str(payload.get('db_path') or ''), interactive=interactive)
        queued_at, seen, stop_asked = time.monotonic(), 0, False
        while True:
            row = _row(job_id)
            if row is None:
                raise TaskWorkerError(f'The queued job {job_id} of {task} is gone.')
            status = row['status']
            if status == 'queued' and time.monotonic() - queued_at > CLAIM_WAIT_SECONDS and self.local is not None \
                    and cancel_if_waiting(job_id):
                return self.local.run(task, payload, should_stop=should_stop, on_progress=on_progress)
            if int(row['progress_seq'] or 0) > seen:
                seen = int(row['progress_seq'])
                if on_progress is not None and isinstance(row['progress'], list):
                    on_progress(*row['progress'])
            if should_stop is not None and not stop_asked and should_stop():
                request_stop(job_id)
                stop_asked = True
            followups = list(row['followups'] or [])
            if status == 'done':
                return TaskResult(row['result'], followups)
            if status == 'failed':
                raise TaskFailed(row['error'] or 'Error', row['error_type'] or '', row['trace'] or '', followups)
            if status in {'stopped', 'cancelled'}:
                raise TaskStopped(f'{task} was stopped.')
            time.sleep(POLL_SECONDS)


# -- the side of the job workers ------------------------------------------------------------------------------------

def new_worker_name() -> str:
    return f'{socket.gethostname()}/{os.getpid()}/{uuid.uuid4().hex[:8]}'


def heartbeat(worker: str, *, interactive: bool, job_id: int | None) -> None:
    _execute('INSERT INTO task_workers (worker, interactive, job_id, heartbeat_at) VALUES (%s, %s, %s, now()) '
             'ON CONFLICT (worker) DO UPDATE SET interactive = excluded.interactive, job_id = excluded.job_id, '
             'heartbeat_at = now()', (worker, interactive, job_id))
    if job_id is not None:
        _execute("UPDATE task_queue SET started_at = COALESCE(started_at, now()) WHERE id = %s", (job_id,))


def leave(worker: str) -> None:
    _execute('DELETE FROM task_workers WHERE worker = %s', (worker,))


def claim(worker: str, *, interactive_only: bool = False) -> dict[str, Any] | None:
    """The oldest job this worker may run (those a user waits for first), taken by it; None when there is none."""
    try:
        row = _execute(
            "UPDATE task_queue SET status = 'running', worker = %s, attempts = attempts + 1, started_at = now() "
            "WHERE id = (SELECT q.id FROM task_queue q WHERE q.status = 'queued'"
            + (' AND q.interactive' if interactive_only else '') +
            " AND (NOT q.writes OR NOT EXISTS (SELECT 1 FROM task_queue r WHERE r.workspace = q.workspace"
            " AND r.status = 'running' AND r.writes))"
            ' ORDER BY q.interactive DESC, q.id FOR UPDATE SKIP LOCKED LIMIT 1) '
            'RETURNING id, task, payload', (worker,), fetch='one')
    except Exception as exc:  # another worker took the writer slot of that workspace meanwhile: next time
        import psycopg
        if isinstance(exc, psycopg.errors.UniqueViolation):
            return None
        raise
    if not row:
        return None
    return {'id': int(row[0]), 'task': str(row[1]), 'payload': row[2] if isinstance(row[2], dict) else json.loads(row[2])}


def progressed(job_id: int, args: list[Any]) -> bool:
    """The progress of a job; whether it was asked to stop."""
    row = _execute('UPDATE task_queue SET progress = %s, progress_seq = progress_seq + 1 WHERE id = %s '
                   'RETURNING stop_requested', (json.dumps(list(args), default=json_value), job_id), fetch='one')
    return bool(row and row[0])


def stop_requested(job_id: int) -> bool:
    row = _execute('SELECT stop_requested FROM task_queue WHERE id = %s', (job_id,), fetch='one')
    return bool(row and row[0])


def finished(job_id: int, *, result: Any = None, followups: list[dict[str, Any]] | None = None, error: str = '',
             error_type: str = '', trace: str = '', stopped: bool = False) -> None:
    status = 'stopped' if stopped else ('failed' if error else 'done')
    _execute('UPDATE task_queue SET status = %s, result = %s, followups = %s, error = %s, error_type = %s, trace = %s, '
             'ended_at = now() WHERE id = %s',
             (status, json.dumps(result, default=json_value), json.dumps(followups or [], default=json_value), error,
              error_type, trace[-4000:], job_id))


def requeue_abandoned() -> list[int]:
    """(The leader.) The jobs of workers that stopped go back to the queue, or fail after MAX_ATTEMPTS; old ended jobs
    are removed."""
    rows = _execute(
        "UPDATE task_queue q SET status = CASE WHEN q.attempts >= %s THEN 'failed' ELSE 'queued' END, "
        "error = CASE WHEN q.attempts >= %s THEN 'Its job worker stopped too many times.' ELSE q.error END, worker = '' "
        "WHERE q.status = 'running' AND NOT EXISTS (SELECT 1 FROM task_workers w WHERE w.worker = q.worker "
        "AND w.heartbeat_at > now() - make_interval(secs => %s)) RETURNING q.id",
        (MAX_ATTEMPTS, MAX_ATTEMPTS, WORKER_TIMEOUT_SECONDS), fetch='all') or []
    _execute("DELETE FROM task_queue WHERE status NOT IN ('queued', 'running') AND ended_at < now() - make_interval(days => %s)",
             (KEEP_ENDED_DAYS,))
    _execute('DELETE FROM task_workers WHERE heartbeat_at < now() - make_interval(secs => %s)', (WORKER_TIMEOUT_SECONDS * 10,))
    return [int(row[0]) for row in rows]
