"""A job worker of the server (phase 7 of the high-concurrency architecture, ticket #244): takes the heavy background
jobs of the durable queue (see task_queue) and runs them one at a time, as the worker processes of the web process do
(see task_worker), writing their progress, the work they leave for the server to queue and their result in their row.

    python -m src.job_worker [--interactive] [--max-jobs 200]

``--interactive`` takes only the jobs a user waits for on screen (a worker kept for them). A job asked to stop ends
the worker at once (its container, or whoever started it, starts it again); after ``--max-jobs`` jobs it ends too,
giving back the memory its jobs left behind.
"""
from __future__ import annotations

import argparse
import os
import select
import time
import traceback
from threading import Event, Thread
from types import SimpleNamespace
from typing import Any

if __name__ == '__main__':
    # The worker never serves requests: the application is imported without building its web routes.
    from fastapi import routing
    routing.APIRouter.add_api_route = lambda self, *args, **kwargs: None

import src.task_worker as task_worker
from src.modules.core import app_database, task_queue

# How often the progress of a job is written at most (the page asks for it every few seconds).
PROGRESS_SECONDS = 0.5
# Exit code of a worker that ended because its job was asked to stop (started again by whoever runs it).
STOPPED_EXIT_CODE = 75


class JobStopped(Exception):
    """The job running now was asked to stop."""


def _listener() -> Any:
    """A connection of its own that hears new jobs (pg_notify), or None."""
    try:
        import psycopg
        connection = psycopg.connect(app_database._conninfo(), autocommit=True)  # noqa: SLF001
        connection.execute(f'LISTEN {task_queue.CHANNEL}')
        return connection
    except Exception:  # noqa: BLE001 - it asks every few seconds instead
        return None


def _wait_for_jobs(listener: Any, seconds: float) -> None:
    if listener is None:
        time.sleep(seconds)
        return
    try:
        if select.select([listener.fileno()], [], [], seconds)[0]:
            for _notice in listener.notifies(timeout=0):
                pass
    except Exception:  # noqa: BLE001
        time.sleep(seconds)


def run_job(job: dict[str, Any]) -> None:
    """Run one job of the queue with the tasks of task_worker, its outcome written in its row."""
    job_id, followups = job['id'], []
    last = [0.0]

    def send(message: dict[str, Any]) -> None:
        if message.get('event') != 'progress':
            return
        now = time.monotonic()
        if now - last[0] < PROGRESS_SECONDS:
            return
        last[0] = now
        if task_queue.progressed(job_id, list(message.get('args') or [])):
            raise JobStopped()
    task_worker._send = send
    task_worker._current_followups = followups
    try:
        task = task_worker.TASKS.get(job['task'])
        if task is None:
            raise ValueError(f"Unknown background job {job['task']!r}.")
        result = task(dict(job['payload'] or {}))
        task_queue.finished(job_id, result=result, followups=followups)
    except JobStopped:
        task_queue.finished(job_id, followups=followups, stopped=True)
    except BaseException as exc:  # noqa: BLE001 - recorded in its row, the server raises it
        task_queue.finished(job_id, followups=followups, error=str(exc) or type(exc).__name__, error_type=type(exc).__name__,
                            trace=''.join(traceback.format_exception(exc)))
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
    finally:
        task_worker._current_followups = None


WORKER_NICE = 10
WORKER_NICE_INTERACTIVE = 5


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--interactive', action='store_true', help='only the jobs a user waits for on screen')
    parser.add_argument('--max-jobs', type=int, default=200)
    args = parser.parse_args(argv)
    # Below the web processes for the CPU: while users and jobs ask for the same cores, the requests are served first and
    # the jobs take what is left (nothing is lost while the machine is quiet). The worker of the jobs a user waits for
    # less so (phase 7 of the high-concurrency architecture, ticket #244). DTA_WORKER_NICE changes it (0: as the web).
    try:
        os.nice(int(os.environ.get('DTA_WORKER_NICE', '') or (WORKER_NICE_INTERACTIVE if args.interactive else WORKER_NICE)))
    except (OSError, ValueError):
        pass
    app = task_worker.app_module
    task_worker.use_parent_databases(SimpleNamespace(global_db=app.application_config_dir / 'application.db',
                                                     workspace_registry_db=app.workspace_registry.registry_path))
    task_worker._prepare_worker()
    worker = task_queue.new_worker_name()
    current: dict[str, Any] = {'job': None}
    stop = Event()

    def beat() -> None:
        # Says it is alive; a job asked to stop that reports no progress ends the worker at once.
        while not stop.wait(task_queue.HEARTBEAT_SECONDS):
            try:
                job_id = current['job']
                task_queue.heartbeat(worker, interactive=args.interactive, job_id=job_id)
                if job_id is not None and task_queue.stop_requested(job_id):
                    task_queue.finished(job_id, stopped=True)
                    os._exit(STOPPED_EXIT_CODE)
            except Exception:  # noqa: BLE001 - the next beat
                pass
    task_queue.heartbeat(worker, interactive=args.interactive, job_id=None)
    Thread(target=beat, name='job-worker-heartbeat', daemon=True).start()
    listener = _listener()
    done = 0
    try:
        while done < args.max_jobs:
            try:
                job = task_queue.claim(worker, interactive_only=args.interactive)
            except Exception:  # noqa: BLE001 - PostgreSQL away: tried again
                job = None
            if job is None:
                _wait_for_jobs(listener, 2.0)
                continue
            current['job'] = job['id']
            try:
                run_job(job)
            finally:
                current['job'] = None
            done += 1
    finally:
        stop.set()
        try:
            task_queue.leave(worker)
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
