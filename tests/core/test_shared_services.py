"""Ticket #244 (phase 2): the PostgreSQL database and the Redis server the deployment may give the application.

Without them the application keeps SQLite and its own caches. The checks against real servers run when the tests are
given some (DTA_TEST_DATABASE_URL, DTA_TEST_REDIS_URL, see docker/EXECUTION-INSTRUCTIONS.txt), and are skipped otherwise.
"""
from __future__ import annotations

import os

import pytest

from src.modules.core import app_database, shared_cache

DATABASE_URL = os.environ.get('DTA_TEST_DATABASE_URL', '')
REDIS_URL = os.environ.get('DTA_TEST_REDIS_URL', '')


@pytest.fixture
def no_services(monkeypatch):
    monkeypatch.delenv(app_database.DATABASE_URL_ENV, raising=False)
    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)
    app_database.close()
    shared_cache.close()


def test_without_them_the_application_keeps_its_databases_and_caches(no_services):
    assert not app_database.configured() and not shared_cache.configured()
    assert app_database.status() == {'configured': False, 'available': False}
    assert shared_cache.status() == {'configured': False, 'available': False}
    with pytest.raises(RuntimeError):
        app_database.pool()
    with pytest.raises(RuntimeError):
        shared_cache.client()


def test_a_database_that_does_not_answer_is_told_without_its_address(monkeypatch):
    monkeypatch.setenv(app_database.DATABASE_URL_ENV, 'postgresql://user:secret-password@127.0.0.1:1/missing')
    status = app_database.status()
    assert status['configured'] and not status['available'] and 'secret-password' not in str(status)


@pytest.mark.skipif(not DATABASE_URL, reason='No PostgreSQL server given to the tests (DTA_TEST_DATABASE_URL).')
def test_the_database_answers_from_a_pool_of_this_process(monkeypatch):
    monkeypatch.setenv(app_database.DATABASE_URL_ENV, DATABASE_URL)
    app_database.close()
    try:
        status = app_database.status()
        assert status['available'] and status['version'].split('.')[0].isdigit()
        with app_database.connection() as connection:
            assert connection.execute('SELECT 1 + 1').fetchone()[0] == 2
        assert app_database.pool() is app_database.pool()
    finally:
        app_database.close()


@pytest.mark.skipif(not REDIS_URL, reason='No Redis server given to the tests (DTA_TEST_REDIS_URL).')
def test_redis_answers(monkeypatch):
    monkeypatch.setenv(shared_cache.REDIS_URL_ENV, REDIS_URL)
    shared_cache.close()
    try:
        assert shared_cache.status()['available']
        shared_cache.client().set('dta-test-key', b'value', ex=5)
        assert shared_cache.client().get('dta-test-key') == b'value'
    finally:
        shared_cache.close()


def test_without_redis_no_notice_is_sent(no_services):
    assert shared_cache.publish('workspace-changed', workspace='w1') is False
    assert shared_cache.subscribe(lambda notice: None) is False


@pytest.mark.skipif(not REDIS_URL, reason='No Redis server given to the tests (DTA_TEST_REDIS_URL).')
def test_notices_reach_the_other_processes_only(monkeypatch):
    import queue
    import subprocess
    import sys
    from pathlib import Path

    monkeypatch.setenv(shared_cache.REDIS_URL_ENV, REDIS_URL)
    shared_cache.close()
    heard: queue.Queue = queue.Queue()
    # (Kinds of this run only: other test processes publish on the same channel meanwhile.)
    mine = f'test-{os.getpid()}-{os.urandom(4).hex()}'
    handler = lambda notice: heard.put(notice) if str(notice.get('kind', '')).startswith(mine) else None  # noqa: E731
    try:
        assert shared_cache.subscribe(handler) and shared_cache.listening(5)
        subprocess.run([sys.executable, '-c', f"from src.modules.core import shared_cache as c; assert c.publish('{mine}-notice', workspace='w1')"],
                       env={**os.environ, shared_cache.REDIS_URL_ENV: REDIS_URL}, cwd=Path(__file__).parents[2], check=True, timeout=60)
        notice = heard.get(timeout=5)
        assert notice['kind'] == f'{mine}-notice' and notice['workspace'] == 'w1' and notice['origin'] != shared_cache.origin()
        assert shared_cache.publish(f'{mine}-own-notice')
        with pytest.raises(queue.Empty):
            heard.get(timeout=0.5)
        # Values kept for every process, and forgotten.
        assert shared_cache.set_json('test-value', {'a': 1}, 5) and shared_cache.get_json('test-value') == {'a': 1}
        assert shared_cache.delete('test-value') and shared_cache.get_json('test-value') is None
    finally:
        shared_cache.unsubscribe(handler)
        shared_cache.close()
