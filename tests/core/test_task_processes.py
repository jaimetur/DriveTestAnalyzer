"""Ticket #244: the heavy background jobs run in persistent worker processes, so the web never shares its interpreter
with them."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from src.modules.core.task_processes import TaskFailed, TaskProcessPool, TaskStopped, TaskWorkerCrashed, TaskWorkerError

ROOT = Path(__file__).resolve().parents[2]
FAKE_WORKER = [sys.executable, '-m', 'tests.support.fake_task_worker']


@pytest.fixture
def pool():
    created: list[TaskProcessPool] = []

    def make(**options) -> TaskProcessPool:
        created.append(TaskProcessPool(lambda: list(FAKE_WORKER), ROOT, keep_warm=0, **options))
        created[-1].start()
        return created[-1]
    yield make
    for item in created:
        item.shutdown()


def test_a_job_runs_in_a_worker_process_and_sends_back_what_it_leaves_to_queue(pool):
    workers = pool()
    result = workers.run('echo', {'value': 7})
    assert result.value['value'] == 7 and result.value['pid'] not in (None, 0)
    assert result.followups == [{'kind': 'note', 'value': 7}]
    # The worker stays for the next job (warm), and is replaced after its share of jobs.
    assert workers.run('echo', {'value': 8}).value['pid'] == result.value['pid']


def test_a_worker_is_replaced_after_its_share_of_jobs(pool):
    workers = pool(max_tasks=2)
    first = workers.run('echo', {}).value['pid']
    assert workers.run('echo', {}).value['pid'] == first
    assert workers.run('echo', {}).value['pid'] != first


def test_a_job_that_fails_raises_its_error_with_what_it_left_to_queue(pool):
    workers = pool()
    with pytest.raises(TaskFailed) as failed:
        workers.run('fail', {})
    assert str(failed.value) == 'boom' and failed.value.error_type == 'ValueError'
    assert failed.value.followups == [{'kind': 'before'}]
    # (Its worker goes on with the next job.)
    assert workers.run('echo', {'value': 1}).value['value'] == 1


def test_a_worker_that_ends_during_a_job_is_told_and_replaced(pool):
    workers = pool()
    with pytest.raises(TaskWorkerCrashed):
        workers.run('crash', {})
    assert workers.run('echo', {'value': 2}).value['value'] == 2


def test_a_job_asked_to_stop_ends_its_worker_at_once(pool):
    workers = pool()
    asked = time.monotonic() + 0.3
    started = time.monotonic()
    with pytest.raises(TaskStopped):
        workers.run('sleep', {'seconds': 30}, should_stop=lambda: time.monotonic() > asked)
    assert time.monotonic() - started < 5
    assert workers.stats() == {'idle': [], 'busy': []}


def test_no_job_runs_once_the_workers_are_shut_down(pool):
    workers = pool()
    workers.run('echo', {})
    workers.shutdown()
    with pytest.raises(TaskWorkerError):
        workers.run('echo', {})
