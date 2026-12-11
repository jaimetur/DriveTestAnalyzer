"""Phase 7 of the high-concurrency architecture (ticket #244): the durable queue of the heavy background jobs. Job
workers take them with SKIP LOCKED (never the same one twice, the jobs a user waits for first, one writer per
workspace), write their progress, follow-ups and result in the row, and stop when asked; the jobs of a worker that
stopped go back to the queue. They run against DTA_TEST_DATABASE_URL (a schema of their own), skipped without it."""
from __future__ import annotations

import os
import threading
import time
import uuid

import pytest

from src.modules.core import app_database, task_queue
from src.modules.core.task_processes import TaskFailed, TaskResult, TaskStopped

DATABASE_URL = os.environ.get('DTA_TEST_DATABASE_URL', '')
needs_postgresql = pytest.mark.skipif(not DATABASE_URL, reason='No PostgreSQL server given to the tests (DTA_TEST_DATABASE_URL).')


@pytest.fixture
def database(monkeypatch):
    import psycopg
    schema = f'dta_test_{uuid.uuid4().hex[:10]}'
    with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
        connection.execute(f'CREATE SCHEMA {schema}')
    separator = '&' if '?' in DATABASE_URL else '?'
    monkeypatch.setenv(app_database.DATABASE_URL_ENV, f'{DATABASE_URL}{separator}options=-csearch_path%3D{schema}')
    monkeypatch.setenv('DTA_TASK_QUEUE', '1')
    app_database.close()
    monkeypatch.setattr(task_queue, 'POLL_SECONDS', 0.05)
    yield schema
    app_database.close()
    with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
        connection.execute(f'DROP SCHEMA {schema} CASCADE')


def test_without_postgresql_or_the_setting_there_is_no_queue(monkeypatch):
    monkeypatch.delenv(app_database.DATABASE_URL_ENV, raising=False)
    monkeypatch.setenv('DTA_TASK_QUEUE', '1')
    assert not task_queue.enabled()


@needs_postgresql
def test_workers_never_take_the_same_job_and_take_the_awaited_ones_first(database):
    background = task_queue.enqueue('saved_scoring.calculate', {'n': 1}, workspace='uk')
    awaited = task_queue.enqueue('saved_scoring.calculate', {'n': 2}, workspace='uk', interactive=True)
    first = task_queue.claim('worker-a')
    second = task_queue.claim('worker-b')
    assert [first['id'], second['id']] == [awaited, background]
    assert task_queue.claim('worker-c') is None
    # A worker kept for the awaited jobs takes no other.
    task_queue.enqueue('saved_scoring.calculate', {'n': 3}, workspace='uk')
    assert task_queue.claim('worker-d', interactive_only=True) is None


@needs_postgresql
def test_one_job_at_a_time_changes_the_data_of_a_workspace(database):
    one = task_queue.enqueue('auto_fields.materialize', {}, workspace='uk')
    two = task_queue.enqueue('auto_fields.materialize', {}, workspace='uk')
    other = task_queue.enqueue('auto_fields.materialize', {}, workspace='ge')
    assert task_queue.claim('a')['id'] == one
    assert task_queue.claim('b')['id'] == other
    assert task_queue.claim('c') is None
    task_queue.finished(one, result=1)
    assert task_queue.claim('c')['id'] == two


@needs_postgresql
def test_the_web_process_gets_the_progress_follow_ups_and_result_of_the_worker(database, monkeypatch):
    from src import job_worker
    task_queue.heartbeat('worker-a', interactive=False, job_id=None)

    def work(payload):
        job_worker.task_worker._send({'event': 'progress', 'args': [50, 'Half way']})
        job_worker.task_worker._current_followups.append({'kind': 'recalculate', 'filter_id': 7})
        if payload.get('fail'):
            raise ValueError('It went wrong')
        return {'value': payload['value'] * 2}
    monkeypatch.setitem(job_worker.task_worker.TASKS, 'test.double', work)
    monkeypatch.setattr(job_worker, 'PROGRESS_SECONDS', 0)

    def serve(count):
        for _ in range(count):
            job = None
            while job is None:
                job = task_queue.claim('worker-a')
                time.sleep(0.02)
            job_worker.run_job(job)
    threading.Thread(target=serve, args=(2,), daemon=True).start()
    progress = []
    pool = task_queue.QueuedTaskPool()
    result = pool.run('test.double', {'value': 21}, on_progress=lambda *args: progress.append(args))
    assert isinstance(result, TaskResult) and result.value == {'value': 42}
    assert result.followups == [{'kind': 'recalculate', 'filter_id': 7}]
    assert progress == [(50, 'Half way')]
    with pytest.raises(TaskFailed) as failure:
        pool.run('test.double', {'fail': True})
    assert 'It went wrong' in str(failure.value) and failure.value.followups == [{'kind': 'recalculate', 'filter_id': 7}]


@needs_postgresql
def test_a_job_asked_to_stop_stops_in_its_worker(database, monkeypatch):
    from src import job_worker
    task_queue.heartbeat('worker-a', interactive=False, job_id=None)
    started = threading.Event()

    def endless(_payload):
        started.set()
        while True:
            job_worker.task_worker._send({'event': 'progress', 'args': [1]})
            time.sleep(0.02)
    monkeypatch.setitem(job_worker.task_worker.TASKS, 'test.endless', endless)
    monkeypatch.setattr(job_worker, 'PROGRESS_SECONDS', 0)

    def serve():
        job = None
        while job is None:
            job = task_queue.claim('worker-a')
            time.sleep(0.02)
        job_worker.run_job(job)
    threading.Thread(target=serve, daemon=True).start()
    with pytest.raises(TaskStopped):
        task_queue.QueuedTaskPool().run('test.endless', {}, should_stop=started.is_set)


@needs_postgresql
def test_the_jobs_of_a_worker_that_stopped_go_back_to_the_queue(database):
    job = task_queue.enqueue('saved_scoring.calculate', {}, workspace='uk')
    task_queue.heartbeat('gone', interactive=False, job_id=None)
    assert task_queue.claim('gone')['id'] == job
    with app_database.connection() as connection:
        connection.execute("UPDATE task_workers SET heartbeat_at = now() - interval '1 hour'")
    assert task_queue.requeue_abandoned() == [job]
    assert task_queue.claim('alive')['id'] == job
    # Taken over MAX_ATTEMPTS times, it fails.
    with app_database.connection() as connection:
        connection.execute('UPDATE task_queue SET attempts = %s', (task_queue.MAX_ATTEMPTS,))
    task_queue.requeue_abandoned()
    with app_database.connection() as connection:
        assert connection.execute('SELECT status FROM task_queue WHERE id = %s', (job,)).fetchone()[0] == 'failed'


@needs_postgresql
def test_without_a_live_worker_the_web_process_runs_the_job_itself(database):
    class Local:
        def run(self, task, payload, should_stop=None, on_progress=None):
            return TaskResult(('here', task), [])
    assert task_queue.QueuedTaskPool(local=Local()).run('saved_scoring.calculate', {}).value == ('here', 'saved_scoring.calculate')


@needs_postgresql
def test_with_only_the_worker_kept_for_awaited_jobs_the_others_run_in_the_web_process(database, monkeypatch):
    task_queue.heartbeat('kept-for-users', interactive=True, job_id=None)

    class Local:
        def run(self, task, payload, should_stop=None, on_progress=None):
            return TaskResult('here', [])
    assert task_queue.QueuedTaskPool(local=Local()).run('saved_scoring.calculate', {}).value == 'here'
    assert task_queue.workers_alive(interactive=False) == 0 and task_queue.workers_alive() == 1
