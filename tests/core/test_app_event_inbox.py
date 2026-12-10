"""Ticket #244 (phase 2): App Events written through PostgreSQL.

With PostgreSQL an App Event goes into its inbox at once, whatever holds the workspace, and is moved into the
workspace's audit_logs in batches and before any read. They run against the PostgreSQL server given with
DTA_TEST_DATABASE_URL (each test in a schema of its own), and are skipped without one; without PostgreSQL the events
go into audit_logs directly (the first test).
"""
from __future__ import annotations

import os
import sqlite3
import time
import uuid
from contextlib import closing

import pytest

from src.modules.core import app_database, app_event_inbox
from src.modules.core.repository import Repository

DATABASE_URL = os.environ.get('DTA_TEST_DATABASE_URL', '')
needs_postgresql = pytest.mark.skipif(not DATABASE_URL, reason='No PostgreSQL server given to the tests (DTA_TEST_DATABASE_URL).')


@pytest.fixture
def workspace(tmp_path):
    repository = Repository(tmp_path / 'workspace.db', tmp_path / 'application.db')
    repository.initialize()
    return repository


@pytest.fixture
def database(monkeypatch):
    """A schema of its own on the test server, dropped afterwards."""
    import psycopg
    schema = f'dta_test_{uuid.uuid4().hex[:10]}'
    with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
        connection.execute(f'CREATE SCHEMA {schema}')
    separator = '&' if '?' in DATABASE_URL else '?'
    monkeypatch.setenv(app_database.DATABASE_URL_ENV, f'{DATABASE_URL}{separator}options=-csearch_path%3D{schema}')
    app_database.close()
    # (Every database of the tests is a workspace's, unless a test says which are.)
    monkeypatch.setattr(app_event_inbox, 'WORKSPACE_DATABASES', None)
    monkeypatch.setattr(app_event_inbox, '_workspaces', (0.0, frozenset()))
    yield schema
    app_database.close()
    with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
        connection.execute(f'DROP SCHEMA {schema} CASCADE')


def _audit(repository: Repository) -> list[tuple]:
    with closing(sqlite3.connect(repository.db_path)) as connection:
        return connection.execute('SELECT username, action, details FROM audit_logs ORDER BY id').fetchall()


def _inbox() -> list[tuple]:
    with app_database.connection() as connection:
        return connection.execute('SELECT username, action FROM app_event_inbox ORDER BY id').fetchall()


def test_without_postgresql_the_events_go_into_the_workspace(workspace, monkeypatch):
    monkeypatch.delenv(app_database.DATABASE_URL_ENV, raising=False)
    app_database.close()
    workspace.add_log('EUSER01', 'save_filter', '{"name": "A"}')
    assert workspace.try_add_log('system', 'background_job_failed', '{}')
    assert _audit(workspace)[-2:] == [('EUSER01', 'save_filter', '{"name": "A"}'), ('system', 'background_job_failed', '{}')]
    assert workspace.flush_app_events() == 0 and app_event_inbox.flush_all() == 0


@needs_postgresql
def test_an_event_waits_for_no_workspace_and_is_never_lost(database, workspace):
    before = len(_audit(workspace))
    # A long write holds the workspace: the events go into the inbox at once all the same.
    with closing(sqlite3.connect(workspace.db_path)) as writer:
        writer.execute('BEGIN IMMEDIATE')
        writer.execute("INSERT INTO audit_logs (username, action, details, created_at) VALUES ('EUSER02', 'held', '', '2026-12-10')")
        started = time.monotonic()
        workspace.add_log('EUSER01', 'save_filter', '{"name": "A"}')
        assert workspace.try_add_log('system', 'background_job_failed', '{"job": "x"}', timeout_seconds=0.01)
        assert time.monotonic() - started < 1
        assert _inbox() == [('EUSER01', 'save_filter'), ('system', 'background_job_failed')]
        # (Busy: they stay in the inbox.)
        assert app_event_inbox.flush(workspace.db_path, wait_seconds=0.05) == 0
        writer.rollback()
    assert len(_audit(workspace)) == before
    # Free again: moved together, in their order, with their time and origin.
    assert app_event_inbox.flush_all() == 2
    assert _audit(workspace)[before:] == [('EUSER01', 'save_filter', '{"name": "A"}'), ('system', 'background_job_failed', '{"job": "x"}')]
    assert _inbox() == []


@needs_postgresql
def test_the_events_are_read_with_those_still_in_the_inbox(database, workspace):
    signature = workspace.logs_signature()
    workspace.add_log('EUSER01', 'export_powerpoint', '{"dataset_id": 3}')
    assert _inbox() == [('EUSER01', 'export_powerpoint')]
    # Every read of the App Events moves them first.
    assert workspace.logs_signature() != signature and _inbox() == []
    workspace.add_log('EUSER01', 'save_filter', '{}')
    assert [row['action'] for row in workspace.list_logs(limit=2)] == ['save_filter', 'export_powerpoint']
    events = [{'username': 'EUSER03', 'action': 'login', 'details': '{}', 'created_at': '2026-12-01T10:00:00+01:00'}]
    workspace.add_log('EUSER01', 'import_package', '{}')
    assert workspace.count_new_logs(events) == 1 and workspace.merge_logs(events) == 1 and workspace.merge_logs(events) == 0
    assert _inbox() == []


@needs_postgresql
def test_a_database_that_stops_answering_leaves_the_events_in_the_workspace(database, workspace, monkeypatch):
    monkeypatch.setenv(app_database.DATABASE_URL_ENV, 'postgresql://user:secret@127.0.0.1:1/missing?connect_timeout=1')
    app_database.close()
    monkeypatch.setattr(app_database, 'CONNECTION_TIMEOUT_SECONDS', 0.5)
    workspace.add_log('EUSER01', 'save_filter', '{}')
    assert not app_database.available()
    workspace.add_log('EUSER01', 'delete_filter', '{}')
    assert [row[1] for row in _audit(workspace)[-2:]] == ['save_filter', 'delete_filter']


@needs_postgresql
def test_the_events_of_a_workspace_that_is_gone_wait_and_are_forgotten_later(database, workspace):
    workspace.add_log('EUSER01', 'save_filter', '{}')
    moved_away = workspace.db_path.with_name('moved.db')
    workspace.db_path.rename(moved_away)
    assert app_event_inbox.flush_all() == 0 and len(_inbox()) == 1
    with app_database.connection() as connection:
        connection.execute("UPDATE app_event_inbox SET added_at = now() - interval '8 days'")
    assert app_event_inbox.flush_all() == 0 and _inbox() == []


@needs_postgresql
def test_only_the_events_of_the_workspaces_go_through_the_inbox(database, workspace, tmp_path, monkeypatch):
    # (A copy being imported or compared is moved or deleted afterwards: its events go into it directly.)
    copy = Repository(tmp_path / 'package.db', tmp_path / 'application.db')
    copy.initialize()
    monkeypatch.setattr(app_event_inbox, 'WORKSPACE_DATABASES', lambda: [workspace.db_path])
    monkeypatch.setattr(app_event_inbox, '_workspaces', (0.0, frozenset()))
    workspace.add_log('EUSER01', 'save_filter', '{}')
    copy.add_log('system', 'import_package', '{}')
    assert _inbox() == [('EUSER01', 'save_filter')]
    assert _audit(copy)[-1] == ('system', 'import_package', '{}')


@needs_postgresql
def test_a_batch_left_by_a_process_that_stopped_while_moving_it_is_not_written_twice(database, workspace):
    workspace.add_log('EUSER01', 'save_filter', '{"name": "A"}')
    workspace.add_log('EUSER01', 'delete_filter', '{"name": "A"}')
    before = len(_audit(workspace))
    # A process writes the batch into the workspace and stops before removing it from the inbox.
    rows, suspect = app_event_inbox._take_batch(str(workspace.db_path.resolve()))
    assert len(rows) == 2 and not suspect
    app_event_inbox._write_batch(str(workspace.db_path.resolve()), rows[:1], False, 1.0)
    # (Still being moved: nobody else takes it meanwhile.)
    assert app_event_inbox.flush_all() == 0
    with app_database.connection() as connection:
        connection.execute("UPDATE app_event_inbox SET moving_since = now() - interval '2 minutes'")
    # Taken later: the event the workspace has is left out, the other is written once.
    assert app_event_inbox.flush_all() == 2
    assert _audit(workspace)[before:] == [('EUSER01', 'save_filter', '{"name": "A"}'), ('EUSER01', 'delete_filter', '{"name": "A"}')]
    assert _inbox() == []
