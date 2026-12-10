"""Ticket #244 (phase 2): the background jobs kept in PostgreSQL, so a restart loses none of them.

They run against the PostgreSQL server given with DTA_TEST_DATABASE_URL (each test in a schema of its own), and are
skipped without one; without PostgreSQL every function of job_queue does nothing (the first test).
"""
from __future__ import annotations

import os
import uuid

import pytest

from src.modules.core import app_database, job_queue

DATABASE_URL = os.environ.get('DTA_TEST_DATABASE_URL', '')
needs_postgresql = pytest.mark.skipif(not DATABASE_URL, reason='No PostgreSQL server given to the tests (DTA_TEST_DATABASE_URL).')


def _reset(monkeypatch):
    app_database.close()
    monkeypatch.setattr(job_queue, '_schema_ready', False)
    monkeypatch.setattr(job_queue, '_unavailable_until', 0.0)
    monkeypatch.setattr(job_queue, '_progress_written', {})


@pytest.fixture
def database(monkeypatch):
    """A schema of its own on the test server, dropped afterwards."""
    import psycopg
    schema = f'dta_test_{uuid.uuid4().hex[:10]}'
    with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
        connection.execute(f'CREATE SCHEMA {schema}')
    separator = '&' if '?' in DATABASE_URL else '?'
    monkeypatch.setenv(app_database.DATABASE_URL_ENV, f'{DATABASE_URL}{separator}options=-csearch_path%3D{schema}')
    _reset(monkeypatch)
    monkeypatch.setattr(job_queue, 'INSTANCE', 'test-host/1/first')
    yield schema
    app_database.close()
    with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
        connection.execute(f'DROP SCHEMA {schema} CASCADE')


def _rows(statement: str) -> list[tuple]:
    with app_database.connection() as connection:
        return connection.execute(statement).fetchall()


def test_without_postgresql_nothing_is_recorded(monkeypatch):
    monkeypatch.delenv(app_database.DATABASE_URL_ENV, raising=False)
    _reset(monkeypatch)
    assert not job_queue.enabled()
    assert job_queue.track('kind', 'key', {'a': 1}) is False
    job_queue.started('kind', 'key')
    job_queue.ended('kind', 'key')
    assert job_queue.active_jobs() == [] and job_queue.adopt() == ([], [])
    assert job_queue.start() is False


def test_a_database_that_does_not_answer_is_left_alone_without_stopping_the_caller(monkeypatch):
    monkeypatch.setenv(app_database.DATABASE_URL_ENV, 'postgresql://user:secret@127.0.0.1:1/missing?connect_timeout=1')
    _reset(monkeypatch)
    monkeypatch.setattr(job_queue, 'CONNECTION_TIMEOUT_SECONDS', 0.5)
    try:
        assert job_queue.track('kind', 'key', {}) is False
        assert not job_queue.enabled()
        # (Left alone meanwhile: nothing waits for it.)
        assert job_queue.track('kind', 'key', {}) is False
    finally:
        app_database.close()


@needs_postgresql
def test_a_job_is_recorded_once_and_follows_its_steps(database):
    payload = {'db_path': '/data/workspace.db', 'prepared': {'key': 'abc', 'datasets': [1, 2]}, 'username': 'EUSER01'}
    assert job_queue.track('scoring.route_comparison', 'w:abc', payload, workspace='/data/workspace.db', requested_by='EUSER01')
    # Asked again while it is on its way: the same job.
    assert job_queue.track('scoring.route_comparison', 'w:abc', payload)
    jobs = job_queue.active_jobs()
    assert len(jobs) == 1 and jobs[0]['status'] == 'queued' and jobs[0]['payload'] == payload
    assert jobs[0]['owner'] == job_queue.INSTANCE and jobs[0]['requested_by'] == 'EUSER01'
    job_queue.started('scoring.route_comparison', 'w:abc')
    job_queue.progressed('scoring.route_comparison', 'w:abc', 40, 'Reading the CDRs')
    # (Written every PROGRESS_SECONDS at most.)
    job_queue.progressed('scoring.route_comparison', 'w:abc', 60, 'Comparing')
    assert _rows("SELECT status, progress, message FROM background_jobs") == [('running', 40, 'Reading the CDRs')]
    job_queue.ended('scoring.route_comparison', 'w:abc')
    assert job_queue.active_jobs() == []
    assert _rows("SELECT status, progress FROM background_jobs") == [('done', 100)]
    # Once ended, asked again: a new job.
    assert job_queue.track('scoring.route_comparison', 'w:abc', payload)
    job_queue.ended('scoring.route_comparison', 'w:abc', 'ValueError: no positions')
    assert _rows("SELECT status, error FROM background_jobs ORDER BY id") == [('done', ''), ('failed', 'ValueError: no positions')]


@needs_postgresql
def test_the_jobs_of_a_stopped_instance_are_taken_by_a_live_one_and_queued_again(database, monkeypatch):
    job_queue.heartbeat()
    job_queue.track('scoring.methodology_impact', 'w:one', {'db_path': 'w', 'prepared': {'key': 'one'}}, requested_by='EUSER01')
    job_queue.started('scoring.methodology_impact', 'w:one')
    job_queue.track('saved_scoring.core_nodes', 'w:7', {'db_path': 'w', 'filter_id': 7})
    # Alive: nobody takes its jobs.
    monkeypatch.setattr(job_queue, 'INSTANCE', 'test-host/2/second')
    job_queue.heartbeat()
    assert job_queue.adopt() == ([], [])
    # Stopped cleanly (it leaves): the next instance takes them at once.
    monkeypatch.setattr(job_queue, 'INSTANCE', 'test-host/1/first')
    job_queue.leave()
    monkeypatch.setattr(job_queue, 'INSTANCE', 'test-host/2/second')
    resumed_jobs: list[dict] = []
    reported: list[tuple] = []
    monkeypatch.setattr(job_queue, 'RESUMERS', {
        'scoring.methodology_impact': resumed_jobs.append,
        'saved_scoring.core_nodes': lambda job: (_ for _ in ()).throw(FileNotFoundError('Its workspace no longer exists.')),
    })
    resumed = job_queue.resume(job_queue.adopt(), lambda done, not_done: reported.append((done, not_done)))
    assert [job['job_key'] for job in resumed] == ['w:one'] == [job['job_key'] for job in resumed_jobs]
    assert resumed[0]['owner'] == 'test-host/2/second' and resumed[0]['resumes'] == 1 and resumed[0]['status'] == 'queued'
    assert [job['job_key'] for job in reported[0][1]] == ['w:7'] and 'no longer exists' in reported[0][1][0]['error']
    assert _rows("SELECT job_key, status FROM background_jobs ORDER BY id") == [('w:one', 'queued'), ('w:7', 'failed')]
    # Queued again by its resumer under the same kind and key: the same job, now of this instance.
    job_queue.track('scoring.methodology_impact', 'w:one', {'db_path': 'w', 'prepared': {'key': 'one'}})
    assert [(job['owner'], job['resumes']) for job in job_queue.active_jobs()] == [('test-host/2/second', 1)]


@needs_postgresql
def test_an_instance_silent_too_long_has_stopped(database, monkeypatch):
    job_queue.heartbeat()
    job_queue.track('scoring.route_comparison', 'w:abc', {})
    with app_database.connection() as connection:
        connection.execute("UPDATE background_job_instances SET heartbeat_at = now() - interval '2 minutes'")
    monkeypatch.setattr(job_queue, 'INSTANCE', 'test-host/2/second')
    adopted, given_up = job_queue.adopt()
    assert [job['job_key'] for job in adopted] == ['w:abc'] and given_up == []


@needs_postgresql
def test_a_job_interrupted_by_too_many_restarts_is_given_up(database, monkeypatch):
    job_queue.track('scoring.route_comparison', 'w:abc', {})
    with app_database.connection() as connection:
        connection.execute('UPDATE background_jobs SET resumes = %s', (job_queue.MAX_RESUMES,))
    monkeypatch.setattr(job_queue, 'INSTANCE', 'test-host/2/second')
    reported: list[tuple] = []
    assert job_queue.resume(job_queue.adopt(), lambda done, not_done: reported.append((done, not_done))) == []
    assert reported[0][0] == [] and 'restarts' in reported[0][1][0]['error']
    assert _rows("SELECT status FROM background_jobs") == [('failed',)]


@needs_postgresql
def test_a_route_comparison_is_recorded_and_ends_with_its_calculation(database, tmp_path, monkeypatch):
    from src.modules.scoring import scoring_route_comparison as routes

    class Workspace:
        db_path = tmp_path / 'workspace.db'

        def try_add_log(self, *_args):
            return None
    monkeypatch.setattr(routes, 'CALCULATE', lambda _repository, prepared, report: report(50, 'Halfway') or {
        'operators': [], 'key': prepared['key']})
    monkeypatch.setattr(routes.scoring_cache, 'write', lambda *_args: None)
    monkeypatch.setattr(routes, 'details', lambda _prepared: {})
    queued: list[tuple] = []
    assert routes.queue_route(Workspace(), {'key': 'k1'}, lambda *args: queued.append(args), 'EUSER01')
    jobs = job_queue.active_jobs()
    assert [(job['kind'], job['job_key'], job['payload']['username']) for job in jobs] == [
        (routes.JOB_KIND, f'{Workspace.db_path.resolve()}:k1', 'EUSER01')]
    callback, *args = queued[0]
    callback(*args)
    assert job_queue.active_jobs() == [] and _rows('SELECT status FROM background_jobs') == [('done',)]
