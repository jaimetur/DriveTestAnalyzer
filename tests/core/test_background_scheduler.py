"""Ticket #241: the calculations of a workspace never wait for the work changing its CDRs, the work a user waits for
has slots of its own, and nothing waits for ever."""
from __future__ import annotations

from concurrent.futures import Future
from threading import Event

import pytest

from src.modules.core import background_scheduler
from src.modules.core.background_scheduler import BackgroundTaskScheduler


@pytest.fixture
def scheduler():
    created: list[BackgroundTaskScheduler] = []

    def make(max_workers: int = 1, interactive_reserve: int = 2) -> BackgroundTaskScheduler:
        created.append(BackgroundTaskScheduler(max_workers=max_workers, thread_name_prefix='test-lanes',
                                               interactive_reserve=interactive_reserve))
        return created[-1]
    yield make
    for item in created:
        item.shutdown(wait=False, cancel_futures=True)


def _blocking():
    started, release = Event(), Event()

    def job() -> str:
        started.set()
        assert release.wait(timeout=5)
        return 'done'
    return job, started, release


def test_a_calculation_runs_while_a_data_change_of_its_workspace_runs(scheduler):
    tasks = scheduler(max_workers=2)
    rewrite, rewriting, release = _blocking()
    tasks.submit_ordered(rewrite, workspace_key='w', priority=(3, 0, 0))
    assert rewriting.wait(timeout=5)
    # A scoring of the same workspace does not wait for the rewrite of its CDRs (it waited hours before).
    calculation = tasks.submit_ordered(lambda: 'scores', workspace_key='w', priority=(4, 0, 0), read_only=True)
    assert calculation.result(timeout=5) == 'scores'
    release.set()


def test_the_data_changes_of_a_workspace_still_run_one_at_a_time(scheduler):
    tasks = scheduler(max_workers=3)
    rewrite, rewriting, release = _blocking()
    first = tasks.submit_ordered(rewrite, workspace_key='w', priority=(3, 0, 0))
    assert rewriting.wait(timeout=5)
    second = tasks.submit_ordered(lambda: 'second', workspace_key='w', priority=(3, 0, 0))
    other_workspace = tasks.submit_ordered(lambda: 'other', workspace_key='x', priority=(3, 0, 0))
    assert other_workspace.result(timeout=5) == 'other'
    assert not second.done()
    release.set()
    assert first.result(timeout=5) == 'done' and second.result(timeout=5) == 'second'


def test_the_work_a_user_waits_for_starts_while_the_background_slots_are_full(scheduler):
    tasks = scheduler(max_workers=1, interactive_reserve=1)
    long_map, drawing, release = _blocking()
    tasks.submit_ordered(long_map, workspace_key='w', priority=(5, 0, 0), read_only=True)
    assert drawing.wait(timeout=5)
    waiting = tasks.submit_ordered(lambda: 'background', workspace_key='w', priority=(4, 0, 0), read_only=True)
    route = tasks.submit_ordered(lambda: 'route', workspace_key='w', priority=(4, 0, 0), read_only=True, interactive=True)
    assert route.result(timeout=5) == 'route'
    # The background calculation waits for the background slot.
    assert not waiting.done()
    release.set()
    assert waiting.result(timeout=5) == 'background'


def test_a_calculation_opened_by_a_user_takes_the_slots_kept_for_the_users(scheduler):
    tasks = scheduler(max_workers=1, interactive_reserve=1)
    long_map, drawing, release = _blocking()
    tasks.submit_ordered(long_map, workspace_key='w', priority=(5, 0, 0), read_only=True)
    assert drawing.wait(timeout=5)
    with tasks.defer_dispatch():
        queued = tasks.submit_ordered(lambda filter_id: filter_id, 7, workspace_key='w', priority=(4, 0, 0), read_only=True)
        assert tasks.promote(lambda _callback, args: args == (7,), (4, -1, -1), interactive=True) == 1
    assert queued.result(timeout=5) == 7
    release.set()


def test_the_last_background_slot_waits_for_the_data_change_that_can_start(scheduler):
    tasks = scheduler(max_workers=2, interactive_reserve=0)
    long_map, drawing, release = _blocking()
    tasks.submit_ordered(long_map, workspace_key='w', priority=(5, 0, 0), read_only=True)
    assert drawing.wait(timeout=5)
    order: list[str] = []
    gate = Event()
    with tasks.defer_dispatch():
        # Many calculations queued before a data change of another phase (the Map Areas): it is not left behind them.
        calculations = [tasks.submit_ordered(lambda index=index: order.append(f'calculation-{index}') or gate.wait(5),
                                             workspace_key='w', priority=(4, 0, 0), read_only=True) for index in range(3)]
        fill = tasks.submit_ordered(lambda: order.append('map-areas'), workspace_key='w', priority=(6, 0, 0))
    assert fill.result(timeout=5) is None
    assert order[0] == 'map-areas'
    gate.set()
    release.set()
    for future in calculations:
        future.result(timeout=5)


def test_a_calculation_waiting_long_goes_before_the_newer_ones(scheduler, monkeypatch):
    tasks = scheduler(max_workers=1, interactive_reserve=0)
    blocker, blocking, release = _blocking()
    tasks.submit_ordered(blocker, workspace_key='w', priority=(4, 0, 0), read_only=True)
    assert blocking.wait(timeout=5)
    order: list[str] = []
    old = tasks.submit_ordered(lambda: order.append('old map'), workspace_key='w', priority=(5, 0, 0), read_only=True)
    newer = [tasks.submit_ordered(lambda index=index: order.append(f'new calculation {index}'), workspace_key='w',
                                  priority=(4, 0, 0), read_only=True) for index in range(2)]
    # The map has waited AGING_SECONDS: it goes first although the calculations have a better priority.
    monkeypatch.setattr(background_scheduler, 'AGING_SECONDS', 0)
    for task in tasks._pending:
        if task.future is not old:
            task.queued_at += 3600
    release.set()
    for future in (old, *newer):
        future.result(timeout=5)
    assert order[0] == 'old map'


def test_a_job_waits_for_the_job_that_must_end_first(scheduler):
    tasks = scheduler(max_workers=3)
    calculation, calculating, release = _blocking()
    first = tasks.submit_ordered(calculation, workspace_key='w', priority=(4, 0, 0), read_only=True)
    assert calculating.wait(timeout=5)
    kept = tasks.submit_ordered(lambda: first.result(), workspace_key='w', priority=(5, 0, 0), read_only=True, after=first)
    assert not kept.done()
    release.set()
    assert kept.result(timeout=5) == 'done'
    # A job that must wait for another ended elsewhere (or cancelled) starts once it ends.
    outside: Future = Future()
    later = tasks.submit_ordered(lambda: 'later', workspace_key='w', priority=(5, 0, 0), read_only=True, after=outside)
    assert not later.done()
    outside.set_result(None)
    assert later.result(timeout=5) == 'later'


def test_a_map_gives_way_only_to_work_that_would_start_in_its_place(scheduler):
    tasks = scheduler(max_workers=1, interactive_reserve=0)
    seen: list[bool] = []
    drawing, release = Event(), Event()

    def map_job() -> None:
        drawing.set()
        assert release.wait(timeout=5)
        seen.append(tasks.has_waiting_before('w', tasks.current_priority()))

    done = tasks.submit_ordered(map_job, workspace_key='w', priority=(5, 0, 0), read_only=True)
    assert drawing.wait(timeout=5)
    # A calculation waiting for a job that has not ended does not make it give way...
    never: Future = Future()
    blocked = tasks.submit_ordered(lambda: None, workspace_key='w', priority=(4, 0, 0), read_only=True, after=never)
    release.set()
    done.result(timeout=5)
    assert seen == [False]
    # ...one waiting for its slot does.
    seen.clear()
    drawing.clear()
    release.clear()
    done = tasks.submit_ordered(map_job, workspace_key='w', priority=(5, 0, 0), read_only=True)
    assert drawing.wait(timeout=5)
    calculation = tasks.submit_ordered(lambda: None, workspace_key='w', priority=(4, 0, 0), read_only=True)
    release.set()
    done.result(timeout=5)
    calculation.result(timeout=5)
    assert seen == [True]
    never.set_result(None)
    blocked.result(timeout=5)
