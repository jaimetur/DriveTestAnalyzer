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
