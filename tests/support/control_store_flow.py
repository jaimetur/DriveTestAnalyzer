"""The control state moved to PostgreSQL, end to end in a process of its own (tests/core/test_control_store.py):
a fresh application starts with DATABASE_URL, moves application.db, signs in, keeps a new account in PostgreSQL,
exports the Application Config (application.db written from PostgreSQL), imports it back and starts again without
moving twice. Prints one JSON line with what it saw."""
from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

# One phase per process, as an installation starts again (``phase`` and the storage folder they share).
phase, storage = sys.argv[1], Path(sys.argv[2]).resolve()
os.environ['APP_CONFIG_DIR'] = str(storage / 'config')
os.environ['APP_DATA_DIR'] = str(storage / 'data')
os.environ['DTA_TASK_WORKERS_IN_PROCESS'] = '1'
os.environ['DTA_POINTS_LOSS_IN_PROCESS'] = '1'
os.environ['DTA_DATASET_WORKER_IN_PROCESS'] = '1'
os.environ['DRIVETEST_ANALYZER_DESIGN_WARMUP'] = '0'
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

import src.DriveTestAnalyzer as core  # noqa: E402
from src.modules.core import control_store  # noqa: E402

seen: dict = {}


def wait_ready() -> None:
    started = time.monotonic()
    while not core.STARTUP_READY.is_set() and time.monotonic() - started < 120:
        time.sleep(0.2)


if phase == 'sqlite':
    # An installation that kept its control state in application.db until now: an account made there.
    os.environ.pop('DATABASE_URL', None)
    with TestClient(core.app) as client:
        wait_ready()
        core.repository.create_user('EUSER66', 'a-long-test-password-66', 'user')
        seen['startup_without_postgresql'] = not control_store.marker_path(core.repository.global_db_path).is_file()
elif phase == 'failed_move':
    # The move fails half way (PostgreSQL answering an error): nothing is left in PostgreSQL and the installation goes
    # on with application.db, saying so in App Events.
    def broken_copy(*args, **kwargs):
        raise RuntimeError('copy failed on purpose')
    control_store._copy_tables = broken_copy
    with TestClient(core.app) as client:
        wait_ready()
        seen['failed_move_kept_sqlite'] = (not control_store.marker_path(core.repository.global_db_path).is_file()
                                           and not control_store.active() and core.repository.get_user('euser66') is not None)
        seen['failed_move_login'] = client.post('/login', data={'username': 'admin', 'password': 'admin123'},
                                                follow_redirects=False).status_code
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not any(row['action'] == 'control_state_move_failed' for row in core.repository.list_logs(limit=50)):
            time.sleep(0.2)
        seen['failed_move_recorded'] = any(row['action'] == 'control_state_move_failed' for row in core.repository.list_logs(limit=50))
elif phase == 'postgresql':
    # The same installation started with PostgreSQL: the state moves there.
    with TestClient(core.app) as client:
        wait_ready()
        application_db = core.repository.global_db_path
        seen['existing_account_moved'] = core.repository.get_user('euser66') is not None
        seen['marker'] = control_store.marker_path(application_db).is_file()
        seen['active'] = control_store.active()
        seen['in_postgresql'] = core.repository.control_state_in_postgresql()
        with control_store.connection() as conn:
            seen['users_in_postgresql'] = conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
            seen['moved'] = json.loads(conn.execute("SELECT value FROM _control_store WHERE key = 'move_report'").fetchone()[0])['rows'] > 0
        response = client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
        seen['login'] = response.status_code
        core.repository.create_user('EUSER77', 'a-long-test-password-77', 'user')
        seen['created_case_insensitive'] = core.repository.get_user('euser77') is not None
        with closing(sqlite3.connect(application_db)) as stale:
            seen['sqlite_left_as_it_was'] = stale.execute("SELECT COUNT(*) FROM users WHERE username = 'EUSER77'").fetchone()[0] == 0
        # The Application Config package takes application.db written from PostgreSQL.
        exported = storage / 'export.zip'
        with zipfile.ZipFile(exported, 'w') as archive:
            core._archive_database(archive, application_db, 'config/application.db', storage)
        with zipfile.ZipFile(exported) as archive, tempfile.TemporaryDirectory() as folder:
            archive.extract('config/application.db', folder)
            with closing(sqlite3.connect(Path(folder) / 'config' / 'application.db')) as snapshot:
                seen['snapshot_has_new_user'] = snapshot.execute("SELECT COUNT(*) FROM users WHERE username = 'EUSER77'").fetchone()[0] == 1
                snapshot_path = storage / 'snapshot.db'
                with closing(sqlite3.connect(snapshot_path)) as copy:
                    snapshot.backup(copy)
        # A change after the export, undone by importing the package back.
        with core.repository.global_connection() as conn:
            user_id = conn.execute("SELECT id FROM users WHERE username = 'EUSER77'").fetchone()[0]
        core.repository.delete_user(user_id)
        seen['deleted'] = core.repository.get_user('EUSER77') is None
        core.repository.replace_global_database_snapshot(snapshot_path)
        seen['imported_back'] = core.repository.get_user('EUSER77') is not None
else:
    # Started again: no second move, the state kept.
    with TestClient(core.app) as client:
        wait_ready()
        with control_store.connection() as conn:
            seen['moves_recorded'] = conn.execute("SELECT COUNT(*) FROM _control_store WHERE key = 'moved_at'").fetchone()[0]
        seen['kept_after_restart'] = core.repository.get_user('EUSER77') is not None
print(json.dumps(seen))
