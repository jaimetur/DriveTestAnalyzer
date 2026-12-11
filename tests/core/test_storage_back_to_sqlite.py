"""Ticket #244: a deployment that set DTA_WORKSPACES_IN_POSTGRESQL=0 / DTA_CONTROL_IN_POSTGRESQL=0 gets its workspaces
and its control state back into their SQLite files at the next start, checked table by table. Only when the tests run
with their state in PostgreSQL (DTA_TEST_WORKSPACES_POSTGRESQL=1)."""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

import src.DriveTestAnalyzer as app_module
from src.modules.core import control_store, workspace_store

pytestmark = pytest.mark.skipif(os.environ.get('DTA_TEST_WORKSPACES_POSTGRESQL') != '1',
                                reason='The state of the tests does not live in PostgreSQL.')


def _rows(database: Path, table: str) -> int:
    with closing(sqlite3.connect(f'file:{database}?mode=ro', uri=True)) as connection:
        return int(connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0])


def test_a_workspace_comes_back_to_its_file_checked_table_by_table(client, monkeypatch):
    database = Path(app_module.active_workspace.database_path)
    assert workspace_store.in_postgresql(database)
    with app_module.repository.connection() as connection:
        events = int(connection.execute('SELECT COUNT(*) FROM audit_logs').fetchone()[0])
    # Without the setting, or with 1, nothing comes back.
    monkeypatch.setenv(workspace_store.ENABLE_ENV, '1')
    assert workspace_store.move_back_to_sqlite(database) is None
    monkeypatch.delenv(workspace_store.ENABLE_ENV)
    assert workspace_store.move_back_to_sqlite(database) is None and workspace_store.in_postgresql(database)

    monkeypatch.setenv(workspace_store.ENABLE_ENV, '0')
    back = workspace_store.move_back_to_sqlite(database)
    assert back and back['checked'] and back['tables'] > 10
    assert not workspace_store.in_postgresql(database) and not workspace_store.marker_path(database).exists()
    assert _rows(database, 'audit_logs') == events
    # The application reads the file from then on.
    with app_module.repository.connection() as connection:
        assert isinstance(connection, sqlite3.Connection)
        assert int(connection.execute('SELECT COUNT(*) FROM audit_logs').fetchone()[0]) >= events
    assert workspace_store.move_back_to_sqlite(database) is None


def test_the_control_state_comes_back_to_application_db_and_can_move_again(client, monkeypatch):
    database = Path(app_module.repository.global_db_path)
    if not control_store.marker_path(database).exists():
        pytest.skip('The control state of the tests is not in PostgreSQL.')
    users = sorted(row['username'] for row in app_module.repository.list_users())
    monkeypatch.setenv(control_store.ENABLE_ENV, '0')
    try:
        back = control_store.move_back_to_sqlite(database)
        assert back and back['checked']
        assert not control_store.marker_path(database).exists() and not app_module.repository.control_state_in_postgresql()
        assert sorted(row['username'] for row in app_module.repository.list_users()) == users
        assert _rows(database, 'users') == len(users)
        assert control_store.move_back_to_sqlite(database) is None
    finally:
        # (As DTA_CONTROL_IN_POSTGRESQL=1 does at a start: moved again, replacing what PostgreSQL held.)
        monkeypatch.setenv(control_store.ENABLE_ENV, '1')
        moved = control_store.move_from_sqlite(database)
    assert moved and control_store.marker_path(database).exists()
    assert sorted(row['username'] for row in app_module.repository.list_users()) == users
