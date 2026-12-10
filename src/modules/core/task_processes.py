"""Heavy background work run in worker processes of its own, so the web never shares its interpreter with it.

The background scheduler (background_scheduler) still decides when each job starts; a job that is heavy Python work
(a scoring calculation, the result of a Saved Scoring kept as served, a GAP by Core Node...) is then run by one of these
persistent worker processes (``python -m src.task_worker``) while the scheduler thread only waits on a pipe, holding no
interpreter lock. A worker imports the application without its web routes (about a second and 250 MB), writes its
progress and results to the workspace database itself, and sends back the work to queue afterwards (``followups``: a
Points Lost Map, a GAP by Core Node...), which the server queues with its own machinery (ticket #244).

The worker and the server speak JSON lines on two pipes of their own (the worker's standard output and error stay its
log). Workers start when a job needs one, one stays warm, the others end after ``IDLE_SECONDS`` without work, and each
one is replaced after ``MAX_TASKS`` jobs (memory a job left behind is given back)."""
from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any, Callable

# A worker without work for this long ends (one stays warm); one that ran this many jobs is replaced.
IDLE_SECONDS = 15 * 60
MAX_TASKS = 200
# How long a new worker may take to import the application before it is given up.
START_SECONDS = 180.0
# How often a job waiting for its worker looks at whether it was asked to stop.
POLL_SECONDS = 0.5


class TaskWorkerError(RuntimeError):
    """A job could not be run by a worker process."""


class TaskWorkerCrashed(TaskWorkerError):
    """The worker process running a job ended before the job did (killed, out of memory...)."""


class TaskStopped(TaskWorkerError):
    """The job was asked to stop: its worker process was ended."""


class TaskFailed(TaskWorkerError):
    """The job raised an error in its worker process."""

    def __init__(self, message: str, error_type: str = '', trace: str = '', followups: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.error_type = error_type
        self.trace = trace
        self.followups = list(followups or [])


@dataclass
class TaskResult:
    value: Any
    followups: list[dict[str, Any]] = field(default_factory=list)


class _Worker:
    """One worker process and the pipes the server speaks to it with."""

    def __init__(self, command: list[str], environment: dict[str, str], cwd: Path) -> None:
        task_read, task_write = os.pipe()
        event_read, event_write = os.pipe()
        try:
            self.process = subprocess.Popen(
                [*command, '--task-fd', str(task_read), '--event-fd', str(event_write)],
                cwd=str(cwd), env=environment, pass_fds=(task_read, event_write), start_new_session=True,
            )
        finally:
            os.close(task_read)
            os.close(event_write)
        self._tasks = os.fdopen(task_write, 'w', encoding='utf-8', buffering=1)
        self._events = event_read
        self._buffer = b''
        self.tasks_run = 0
        self.last_used = time.monotonic()

    @property
    def pid(self) -> int:
        return self.process.pid

    def alive(self) -> bool:
        return self.process.poll() is None

    def send(self, message: dict[str, Any]) -> None:
        self._tasks.write(json.dumps(message, ensure_ascii=False, default=json_value) + '\n')
        self._tasks.flush()

    def read_event(self, timeout: float) -> dict[str, Any] | None:
        """The next event the worker sent, or None when none came within ``timeout`` (or the worker ended)."""
        deadline = time.monotonic() + timeout
        while b'\n' not in self._buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            ready, _, _ = select.select([self._events], [], [], remaining)
            if not ready:
                return None
            chunk = os.read(self._events, 1 << 16)
            if not chunk:
                return None
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b'\n', 1)
        return json.loads(line.decode('utf-8'))

    def close(self, kill: bool = False) -> None:
        for stream in (self._tasks,):
            try:
                stream.close()
            except OSError:
                pass
        try:
            os.close(self._events)
        except OSError:
            pass
        if self.alive():
            if kill:
                self.process.kill()
            else:
                self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


class TaskProcessPool:
    """The worker processes of the server (see the module docstring)."""

    def __init__(self, command: Callable[[], list[str]], cwd: Path, environment: Callable[[], dict[str, str]] | None = None,
                 idle_seconds: float = IDLE_SECONDS, max_tasks: int = MAX_TASKS, keep_warm: int = 1) -> None:
        self._command = command
        self._cwd = cwd
        self._environment = environment or (lambda: dict(os.environ))
        self._idle_seconds = idle_seconds
        self._max_tasks = max_tasks
        self._keep_warm = keep_warm
        self._idle: list[_Worker] = []
        self._busy: set[_Worker] = set()
        self._guard = Lock()
        self._closed = Event()
        self._reaper: Thread | None = None

    # -- lifecycle -------------------------------------------------------------------------------------------------

    def start(self) -> None:
        """Start the warm worker(s) and the thread that ends the idle ones."""
        self._closed.clear()
        if self._reaper is None or not self._reaper.is_alive():
            self._reaper = Thread(target=self._reap, name='task-workers-reaper', daemon=True)
            self._reaper.start()
        Thread(target=self._warm_up, name='task-workers-warm-up', daemon=True).start()

    def shutdown(self) -> None:
        self._closed.set()
        with self._guard:
            workers = [*self._idle, *self._busy]
            self._idle.clear()
            self._busy.clear()
        for worker in workers:
            worker.close(kill=True)

    def stats(self) -> dict[str, Any]:
        with self._guard:
            return {'idle': [worker.pid for worker in self._idle], 'busy': [worker.pid for worker in self._busy]}

    # -- running a job ---------------------------------------------------------------------------------------------

    def run(self, task: str, payload: dict[str, Any], should_stop: Callable[[], bool] | None = None,
            on_progress: Callable[..., None] | None = None) -> TaskResult:
        """Run ``task`` with ``payload`` in a worker process and wait for it (the calling thread holds no interpreter
        lock meanwhile), calling ``on_progress`` with what the job reports of its steps (``progress, message`` for most). Raises TaskFailed with
        the error of the job, TaskStopped when ``should_stop`` asked it to stop, TaskWorkerCrashed when its process ended
        first."""
        if self._closed.is_set():
            raise TaskWorkerError('The worker processes are shut down.')
        worker = self._acquire()
        followups: list[dict[str, Any]] = []
        keep = False
        try:
            worker.send({'task': task, 'payload': payload})
            while True:
                event = worker.read_event(POLL_SECONDS)
                if event is None:
                    if not worker.alive():
                        raise TaskWorkerCrashed(
                            f'The worker process of {task} ended unexpectedly (exit code {worker.process.returncode}).')
                    if self._closed.is_set():
                        raise TaskStopped(f'{task} was stopped: the server is shutting down.')
                    if should_stop is not None and should_stop():
                        raise TaskStopped(f'{task} was stopped.')
                    continue
                kind = event.get('event')
                if kind == 'progress':
                    if on_progress is not None:
                        on_progress(*(event.get('args') or ()))
                    if should_stop is not None and should_stop():
                        raise TaskStopped(f'{task} was stopped.')
                elif kind == 'followup':
                    followups.append({key: value for key, value in event.items() if key != 'event'})
                elif kind == 'done':
                    keep = True
                    return TaskResult(event.get('result'), followups)
                elif kind == 'error':
                    keep = True
                    raise TaskFailed(str(event.get('error') or 'Error'), str(event.get('type') or ''),
                                     str(event.get('traceback') or ''), followups)
        finally:
            self._release(worker, keep)

    # -- internals -------------------------------------------------------------------------------------------------

    def _spawn(self) -> _Worker:
        worker = _Worker(self._command(), self._environment(), self._cwd)
        event = worker.read_event(START_SECONDS)
        if not event or event.get('event') != 'ready':
            worker.close(kill=True)
            raise TaskWorkerCrashed('A worker process did not start.')
        return worker

    def _acquire(self) -> _Worker:
        with self._guard:
            while self._idle:
                worker = self._idle.pop()
                if worker.alive():
                    self._busy.add(worker)
                    return worker
                worker.close(kill=True)
        worker = self._spawn()
        with self._guard:
            self._busy.add(worker)
        return worker

    def _release(self, worker: _Worker, keep: bool) -> None:
        worker.tasks_run += 1
        worker.last_used = time.monotonic()
        with self._guard:
            self._busy.discard(worker)
            reuse = keep and worker.alive() and worker.tasks_run < self._max_tasks and not self._closed.is_set()
            if reuse:
                self._idle.append(worker)
        if not reuse:
            worker.close(kill=True)

    def _warm_up(self) -> None:
        with self._guard:
            missing = self._keep_warm - len(self._idle) - len(self._busy)
        for _index in range(max(0, missing)):
            if self._closed.is_set():
                return
            try:
                worker = self._spawn()
            except (OSError, TaskWorkerError):
                return
            with self._guard:
                self._idle.append(worker)

    def _reap(self) -> None:
        while not self._closed.wait(30):
            now = time.monotonic()
            with self._guard:
                ordered = sorted(self._idle, key=lambda worker: worker.last_used, reverse=True)
                ended = [worker for index, worker in enumerate(ordered)
                         if not worker.alive() or (index >= self._keep_warm and now - worker.last_used > self._idle_seconds)]
                self._idle = [worker for worker in self._idle if worker not in ended]
            for worker in ended:
                worker.close()


# The fields written into the CDRs one CDR per job (each module's fill_dataset), as jobs of the worker processes.
FILL_TASKS = {
    'tma.fill_dataset': 'src.modules.cdr.tma_logs',
    'smart_orchestrator.fill_dataset': 'src.modules.smart_orchestrator.cdr_fields',
    'ca_appendix.fill_dataset': 'src.modules.cdr.ca_appendix',
    'map_areas.fill_dataset': 'src.modules.network.map_area_columns',
}


def json_value(value: Any) -> Any:
    """What the JSON of a job or of its result writes for a value JSON has no type of its own for: the number of a numpy
    number, the list of an array or a set, the ISO text of a date, the text of anything else."""
    item = getattr(value, 'item', None)
    if callable(item) and getattr(value, 'shape', None) == ():
        return item()
    if hasattr(value, 'tolist'):
        return value.tolist()
    if isinstance(value, (set, frozenset, tuple)):
        return list(value)
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return str(value)


def worker_command(global_db: Path, registry_db: Path | None) -> list[str]:
    """The command of a worker process of this server."""
    command = [sys.executable, '-m', 'src.task_worker', '--parent-pid', str(os.getpid()), '--global-db', str(global_db)]
    if registry_db is not None:
        command.extend(('--workspace-registry-db', str(registry_db)))
    return command
