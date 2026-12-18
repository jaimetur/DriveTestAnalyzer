"""Priority-aware scheduler shared by application-owned background work.

The work of a Workspace is of two kinds:

- **Data changes** (the default for Workspace work): processing a CDR, the combined tables, the Auto-calculated Fields,
  the fields other sources add, the Map Areas... They change the CDRs, so they run one at a time per Workspace in the
  order of their phase (``parallel`` ones, such as processing one CDR in its own process, beside each other).
- **Calculations** (``read_only``): scorings, Points Lost Maps, GAP by Core Node, Route Comparison, Scoring Impact...
  They only read the CDRs (a change of a CDR replaces its copy whole, so a reader sees it before or after the change),
  so they never wait for a data change nor for each other, only for a free slot.

Slots: ``max_workers`` (Maximum simultaneous tasks) for the background work, and ``interactive_reserve`` more for the
work a user asked for and waits for on screen (``interactive``), which then starts at once while the background work
fills its slots. A data change that can start always gets a background slot (the calculations leave it the last one).
The calculations go in the order of their priority, but one waiting for ``AGING_SECONDS`` goes before those queued after
it: nothing waits for ever behind work that keeps coming. Until ticket #241 every job of a Workspace ran alone, so a
scoring or a Route Comparison waited hours behind a rewrite of the CDRs.
"""

from __future__ import annotations

import time
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Condition, Thread, local
from typing import Any, Callable

from src.modules.core import job_times, workspace_context

# A calculation waiting this long goes before those queued after it, whatever their priority.
AGING_SECONDS = 5 * 60
# Slots kept for the work the users wait for on screen, above the slots of the background work.
DEFAULT_INTERACTIVE_RESERVE = 2
# A worker waiting for work looks at the queue again after this long even if nothing woke it.
_WAKE_SECONDS = 30.0
_RESERVE, _BACKGROUND = 'reserve', 'background'


@dataclass
class _ScheduledTask:
    future: Future[Any]
    callback: Callable[..., Any]
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    workspace_key: str | None = None
    priority: tuple[int, ...] = (0, 0)
    sequence: int = field(default=0)
    # Parallel data changes (such as processing one dataset) run beside the other parallel data changes of their
    # Workspace, up to the worker cap; its other data changes run alone.
    parallel: bool = False
    # A calculation: it only reads the data of its Workspace (see the module docstring).
    read_only: bool = False
    # Asked by a user who waits for it on screen: it may take the slots kept for them.
    interactive: bool = False
    # A job that must end first (such as the calculation whose result this job keeps).
    after: Future[Any] | None = None
    queued_at: float = field(default_factory=time.monotonic)
    slot: str = ''
    # The workspace of the request that queued it, which it works on (see workspace_context).
    workspace: Any = field(default_factory=workspace_context.in_context)
    # Who launched it, for the response times (see job_times).
    launched: Any = None

    @property
    def changes_data(self) -> bool:
        """Whether it changes the data of its Workspace (one at a time with the other data changes of it)."""
        return self.workspace_key is not None and not self.read_only

    def writer_rank(self) -> tuple[int, ...]:
        return (*self.priority, self.sequence)


class BackgroundTaskScheduler:
    """Run generic work FIFO and Workspace work by phase and dataset ID (see the module docstring)."""

    def __init__(self, max_workers: int = 1, thread_name_prefix: str = 'background-task',
                 interactive_reserve: int = DEFAULT_INTERACTIVE_RESERVE) -> None:
        self._condition = Condition()
        self._pending: list[_ScheduledTask] = []
        # The data changes running per Workspace, and the Workspaces running one that is not parallel.
        self._writers: dict[str, int] = {}
        self._exclusive_workspaces: set[str] = set()
        self._sequence = 0
        self._active = 0
        self._active_background = 0
        self._active_reserve = 0
        self._dispatch_holds = 0
        self._max_workers = max(1, int(max_workers))
        self._interactive_reserve = max(0, int(interactive_reserve))
        self._thread_name_prefix = thread_name_prefix
        self._workers: list[Thread] = []
        self._closed = False
        # The job each worker runs, which the job reads (see current_priority and has_waiting_before).
        self._running = local()
        self._ensure_workers()

    def configure(self, max_workers: int, interactive_reserve: int | None = None) -> None:
        """Apply a new cap without interrupting queued or active work."""
        with self._condition:
            self._max_workers = max(1, int(max_workers))
            if interactive_reserve is not None:
                self._interactive_reserve = max(0, int(interactive_reserve))
            self._ensure_workers()
            self._condition.notify_all()

    @property
    def closed(self) -> bool:
        with self._condition:
            return self._closed

    @property
    def is_idle(self) -> bool:
        """Whether the scheduler has neither running nor queued work."""
        with self._condition:
            return self._active == 0 and not self._pending

    def submit(self, callback: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        return self.submit_ordered(callback, *args, **kwargs)

    def submit_ordered(
        self, callback: Callable[..., Any], /, *args: Any,
        workspace_key: str | None = None, priority: tuple[int, ...] = (0, 0), parallel: bool = False,
        read_only: bool = False, interactive: bool = False, after: Future[Any] | None = None,
        **kwargs: Any,
    ) -> Future[Any]:
        """Order workspace jobs by phase and ID while preserving FIFO ties (see the module docstring for
        ``read_only``, ``interactive`` and ``after``)."""
        future: Future[Any] = Future()
        with self._condition:
            if self._closed:
                raise RuntimeError('The background task scheduler has been shut down.')
            self._sequence += 1
            self._pending.append(_ScheduledTask(
                future, callback, args, kwargs, workspace_key, tuple(priority), self._sequence, parallel,
                bool(read_only), bool(interactive), after, launched=job_times.launching(callback),
            ))
            self._condition.notify_all()
        if after is not None:
            # (It may end in another scheduler, or be cancelled: the queue is looked at again then.)
            after.add_done_callback(lambda _future: self._wake())
        return future

    def promote(self, matches: Callable[[Callable[..., Any], tuple[Any, ...]], bool], priority: tuple[int, ...],
                interactive: bool | None = None) -> int:
        """Give the queued jobs whose callback and arguments match a new priority (and, with ``interactive``, the slots
        of the users or not); returns how many."""
        with self._condition:
            promoted = 0
            for task in self._pending:
                if matches(task.callback, task.args):
                    task.priority = tuple(priority)
                    if interactive is not None:
                        task.interactive = bool(interactive)
                    promoted += 1
            if promoted:
                self._condition.notify_all()
            return promoted

    def jobs_ahead(self, matches: Callable[[Callable[..., Any], tuple[Any, ...]], bool]) -> int | None:
        """How many jobs run before the first queued job whose callback and arguments match (those running and those
        queued with a better place), or None when no such job waits."""
        with self._condition:
            task = next((task for task in self._pending if matches(task.callback, task.args)), None)
            if task is None:
                return None
            now = time.monotonic()
            place = self._order(task, now)
            return self._active + sum(1 for other in self._pending if other is not task and self._order(other, now) < place)

    def waiting(self) -> dict[str, float | int]:
        """How many jobs wait and the longest wait, in seconds, of those a user waits for on screen (interactive) and of
        the others (for the alarms of the server, see alarms)."""
        with self._condition:
            now = time.monotonic()
            interactive = [now - task.queued_at for task in self._pending if task.interactive]
            background = [now - task.queued_at for task in self._pending if not task.interactive]
        return {'queued': len(interactive) + len(background), 'interactive_seconds': round(max(interactive, default=0.0), 1),
                'background_seconds': round(max(background, default=0.0), 1)}

    def current_interactive(self) -> bool:
        """Whether the job running in the calling worker is one a user waits for on screen."""
        task = getattr(self._running, 'task', None)
        return bool(task is not None and task.interactive)

    def current_priority(self) -> tuple[int, ...] | None:
        """The priority of the job running in the calling worker (None outside a job)."""
        task = getattr(self._running, 'task', None)
        return tuple(task.priority) if task is not None else None

    def has_waiting_before(self, workspace_key: str, priority: tuple[int, ...]) -> bool:
        """Whether work of a Workspace waits with a better priority than ``priority`` and would start if the job of the
        calling worker gave way (a long job, such as a Points Lost Map, then gives way to it). Work that waits for
        something else (a data change running, a job that must end first) is not counted: giving way would not help."""
        with self._condition:
            current = getattr(self._running, 'task', None)
            return any(task.workspace_key == workspace_key and tuple(task.priority) < tuple(priority)
                       and self._can_start(task, ignoring=current) for task in self._pending)

    @contextmanager
    def defer_dispatch(self):
        """Queue a related batch atomically before a worker can start it."""
        with self._condition:
            self._dispatch_holds += 1
        try:
            yield
        finally:
            with self._condition:
                self._dispatch_holds -= 1
                self._condition.notify_all()

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        with self._condition:
            self._closed = True
            if cancel_futures:
                while self._pending:
                    self._pending.pop().future.cancel()
            self._condition.notify_all()
            workers = list(self._workers)
        if wait:
            for worker in workers:
                worker.join()

    def _wake(self) -> None:
        with self._condition:
            self._condition.notify_all()

    @staticmethod
    def _order(task: _ScheduledTask, now: float) -> tuple[int, ...]:
        """The place of a job among those that can start: the users' work first, then a calculation that waited
        AGING_SECONDS, then the others by priority (phase), each in the order they were queued."""
        lane = 0 if task.interactive else 1
        if not task.changes_data and now - task.queued_at >= AGING_SECONDS:
            return (lane, 0, task.sequence)
        return (lane, 1, *task.priority, task.sequence)

    def _can_start(self, task: _ScheduledTask, ignoring: _ScheduledTask | None = None) -> bool:
        """Whether nothing but a free slot keeps a job waiting (``ignoring`` the job of the calling worker)."""
        if task.after is not None and not task.after.done():
            return False
        if not task.changes_data:
            return True
        key = task.workspace_key
        own = ignoring is not None and ignoring.changes_data and ignoring.workspace_key == key
        writers = self._writers.get(key, 0) - (1 if own else 0)
        exclusive = key in self._exclusive_workspaces and not (own and not ignoring.parallel)
        if task.parallel:
            # Never beside a data change that is not parallel, nor ahead of one of its Workspace that waits with a
            # better priority (such as rebuilding a combined table before the next datasets).
            return not exclusive and not any(
                other.changes_data and other.workspace_key == key and not other.parallel
                and other.writer_rank() < task.writer_rank()
                for other in self._pending
            )
        return writers <= 0

    def _next_task(self, now: float) -> tuple[_ScheduledTask, str] | None:
        """The job to start now and the slot it takes, or None."""
        if self._dispatch_holds:
            return None
        startable = sorted((task for task in self._pending if self._can_start(task)),
                           key=lambda task: self._order(task, now))
        background_free = self._max_workers - self._active_background
        data_change_waiting = any(task.changes_data for task in startable)
        for task in startable:
            if task.interactive:
                if self._active_reserve < self._interactive_reserve:
                    return task, _RESERVE
                if background_free > 0:
                    return task, _BACKGROUND
                continue
            if background_free <= 0:
                break
            # The last background slot waits for the data change that can start (the calculations never wait for
            # one, but it waits for a slot).
            if not task.changes_data and data_change_waiting and background_free == 1 and self._max_workers > 1:
                continue
            return task, _BACKGROUND
        return None

    def _ensure_workers(self) -> None:
        while len(self._workers) < self._max_workers + self._interactive_reserve:
            worker = Thread(
                target=self._run, name=f'{self._thread_name_prefix}-{len(self._workers) + 1}', daemon=True,
            )
            self._workers.append(worker)
            worker.start()

    def _run(self) -> None:
        # (Background work runs below the requests of the users: a page answers while it uses every core.)
        from src.modules.core.idle_work import lower_thread_priority
        lower_thread_priority()
        while True:
            with self._condition:
                while True:
                    picked = self._next_task(time.monotonic())
                    if picked is not None:
                        break
                    if self._closed and not self._pending:
                        return
                    self._condition.wait(_WAKE_SECONDS)
                task, slot = picked
                self._pending.remove(task)
                if not task.future.set_running_or_notify_cancel():
                    continue
                task.slot = slot
                self._active += 1
                if slot == _RESERVE:
                    self._active_reserve += 1
                else:
                    self._active_background += 1
                if task.changes_data:
                    self._writers[task.workspace_key] = self._writers.get(task.workspace_key, 0) + 1
                    if not task.parallel:
                        self._exclusive_workspaces.add(task.workspace_key)
            self._running.task = task
            try:
                with workspace_context.using(task.workspace):
                    task.future.set_result(job_times.run(
                        task.callback, *task.args, _launched=task.launched,
                        _kind=job_times.CALCULATION if task.read_only else job_times.HEAVY, **task.kwargs))
            except BaseException as exc:
                task.future.set_exception(exc)
            finally:
                self._running.task = None
                with self._condition:
                    self._active -= 1
                    if task.slot == _RESERVE:
                        self._active_reserve -= 1
                    else:
                        self._active_background -= 1
                    if task.changes_data:
                        remaining = self._writers.get(task.workspace_key, 1) - 1
                        if remaining > 0:
                            self._writers[task.workspace_key] = remaining
                        else:
                            self._writers.pop(task.workspace_key, None)
                        if not task.parallel:
                            self._exclusive_workspaces.discard(task.workspace_key)
                    self._condition.notify_all()
