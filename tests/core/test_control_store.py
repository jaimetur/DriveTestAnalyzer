"""Ticket #244 (phase 2.5): the control state (users, access, Ticket Center, settings) moved to PostgreSQL.

End to end in a process of its own (tests/support/control_store_flow.py) against the PostgreSQL server given with
DTA_TEST_DATABASE_URL, in a schema of its own; skipped without one. Without PostgreSQL everything stays in
application.db, as the rest of the suite shows.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

DATABASE_URL = os.environ.get('DTA_TEST_DATABASE_URL', '')


@pytest.mark.skipif(not DATABASE_URL, reason='No PostgreSQL server given to the tests (DTA_TEST_DATABASE_URL).')
def test_the_control_state_moves_to_postgresql_once_and_the_packages_keep_their_format():
    import psycopg
    schema = f'dta_test_control_{uuid.uuid4().hex[:10]}'
    environment = {**os.environ, 'DATABASE_URL': DATABASE_URL, 'DTA_CONTROL_SCHEMA': schema, 'DTA_CONTROL_IN_POSTGRESQL': '1'}
    storage = tempfile.mkdtemp(prefix='control-store-flow-')
    seen: dict = {}
    try:
        # (Each phase in a process of its own: the installation starts again between them.)
        for phase in ('sqlite', 'failed_move', 'postgresql', 'restart'):
            finished = subprocess.run([sys.executable, str(Path(__file__).parents[1] / 'support' / 'control_store_flow.py'),
                                       phase, storage], capture_output=True, text=True, timeout=300, env=environment,
                                      cwd=str(Path(__file__).parents[2]))
            assert finished.returncode == 0, finished.stderr[-3000:]
            seen.update(json.loads(finished.stdout.strip().splitlines()[-1]))
    finally:
        shutil.rmtree(storage, ignore_errors=True)
        with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
            connection.execute(f'DROP SCHEMA IF EXISTS {schema} CASCADE')
    assert seen['startup_without_postgresql'] and seen['existing_account_moved']
    assert seen['failed_move_kept_sqlite'] and seen['failed_move_login'] == 303 and seen['failed_move_recorded']
    assert seen['marker'] and seen['active'] and seen['in_postgresql'] and seen['moved']
    assert seen['users_in_postgresql'] >= 1 and seen['login'] == 303
    assert seen['created_case_insensitive'] and seen['sqlite_left_as_it_was']
    assert seen['snapshot_has_new_user'] and seen['deleted'] and seen['imported_back']
    assert seen['moves_recorded'] == 1 and seen['kept_after_restart']


@pytest.mark.skipif(not DATABASE_URL, reason='No PostgreSQL server given to the tests (DTA_TEST_DATABASE_URL).')
def test_the_move_can_be_undone_into_application_db(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing

    import psycopg

    from src.modules.core import app_database, control_store
    schema = f'dta_test_control_{uuid.uuid4().hex[:10]}'
    monkeypatch.setenv('DATABASE_URL', DATABASE_URL)
    monkeypatch.setenv('DTA_CONTROL_SCHEMA', schema)
    monkeypatch.setenv(control_store.ENABLE_ENV, '1')
    app_database.close()
    database = tmp_path / 'application.db'
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute('CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE, photo BLOB)')
        connection.execute("INSERT INTO users (username, photo) VALUES ('EUSER01', x'00ff')")
    try:
        assert control_store.move_from_sqlite(database)['rows'] == 1
        assert control_store.move_from_sqlite(database) is None
        with control_store.connection() as conn:
            conn.execute("INSERT INTO users (username) VALUES ('EUSER02')")
        control_store.back_to_sqlite(database)
        assert not control_store.marker_path(database).exists() and not control_store.active()
        with closing(sqlite3.connect(database)) as connection:
            assert connection.execute('SELECT username, photo FROM users ORDER BY id').fetchall() == [('EUSER01', b'\x00\xff'), ('EUSER02', None)]
    finally:
        app_database.close()
        control_store.forget()
        with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
            connection.execute(f'DROP SCHEMA IF EXISTS {schema} CASCADE')
