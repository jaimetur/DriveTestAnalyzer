"""Ticket #244 (phase 2): the results of the Saved Scorings in files of their own, named by their content.

The workspace database keeps only the reference of each result; the files travel with the snapshots of the workspace
(backups, exports, duplicates) as the columnar copies of its CDRs do, and the results kept whole by earlier versions are
still read and moved into their files in the background.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing

import pytest

from src.modules.cdr import cdr_store
from src.modules.core.repository import Repository
from src.modules.scoring import result_files
from src.modules.scoring import saved_scorings

RESULT = {'scoring': [{'Operator': 'EE', 'Score': 4.5}], 'gap': [], 'charts': [], 'warnings': ['ñ']}


@pytest.fixture
def workspace(tmp_path):
    repository = Repository(tmp_path / 'UK' / 'UK.db', tmp_path / 'application.db')
    repository.db_path.parent.mkdir(parents=True, exist_ok=True)
    repository.initialize()
    return repository


def _saved_scoring(repository: Repository, result_json: str | None = None, status: str = 'completed') -> int:
    with closing(sqlite3.connect(repository.db_path)) as connection, connection:
        return int(connection.execute(
            'INSERT INTO saved_scorings (selection_key, name, nr_mode, status, result_json, updated_at) VALUES (?, ?, ?, ?, ?, ?)',
            (f'key-{time.time_ns()}', 'UK - Latest', 'NSA', status, result_json, '2026-12-10T10:00:00+01:00')).lastrowid)


def _raw(repository: Repository, filter_id: int) -> str:
    with closing(sqlite3.connect(repository.db_path)) as connection:
        return connection.execute('SELECT result_json FROM saved_scorings WHERE id = ?', (filter_id,)).fetchone()[0]


def test_a_result_is_kept_in_one_file_named_by_its_content(workspace):
    text = json.dumps(RESULT, ensure_ascii=False, separators=(',', ':'))
    reference = result_files.store(workspace.db_path, RESULT)
    assert reference.startswith(result_files.MARKER) and len(reference) == len(result_files.MARKER) + 64
    path = result_files.file_of(workspace.db_path, reference)
    assert path.parent.parent == cdr_store.store_root(workspace.db_path) / 'scoring-results' and path.is_file()
    # The same result is the same file; text and object give the same reference.
    assert result_files.store(workspace.db_path, text) == reference
    assert result_files.load(workspace.db_path, reference) == RESULT
    # What earlier versions kept whole, and nothing, read as before.
    assert result_files.load(workspace.db_path, text) == RESULT and result_files.load(workspace.db_path, None) is None
    assert result_files.store(workspace.db_path, '') == '' and result_files.store(workspace.db_path, reference) == reference


def test_the_saved_scoring_keeps_only_the_reference_of_its_result(workspace):
    filter_id = _saved_scoring(workspace, status='processing')
    saved_scorings._update_saved_scoring(workspace, filter_id, status='completed',
                                         result_json=json.dumps(RESULT, ensure_ascii=False, separators=(',', ':')))
    assert result_files.is_reference(_raw(workspace, filter_id))
    saved = saved_scorings.get_saved_scoring(workspace, filter_id, include_result=True)
    assert saved['status'] == 'completed' and saved['result'] == RESULT
    # Its file gone (deleted by hand): failed, to be calculated again.
    result_files.file_of(workspace.db_path, _raw(workspace, filter_id)).unlink()
    saved = saved_scorings.get_saved_scoring(workspace, filter_id, include_result=True)
    assert saved['status'] == 'failed' and saved['error'] == saved_scorings.MISSING_RESULT_MESSAGE


def test_the_results_kept_whole_are_moved_into_their_files(workspace):
    whole = json.dumps(RESULT, ensure_ascii=False, separators=(',', ':'))
    first, second, empty = _saved_scoring(workspace, whole), _saved_scoring(workspace, whole.replace('4.5', '5')), _saved_scoring(workspace)
    # Read as before until it is moved.
    assert saved_scorings.get_saved_scoring(workspace, first, include_result=True)['result'] == RESULT
    assert result_files.move_results(workspace.db_path, limit=1) == 1
    assert result_files.is_reference(_raw(workspace, first)) and _raw(workspace, second) == whole.replace('4.5', '5')
    assert result_files.move_results(workspace.db_path) == 1 and result_files.move_results(workspace.db_path) == 0
    assert _raw(workspace, empty) is None
    assert saved_scorings.get_saved_scoring(workspace, first, include_result=True)['result'] == RESULT
    assert saved_scorings.get_saved_scoring(workspace, second, include_result=True)['result']['scoring'][0]['Score'] == 5


def test_the_files_nobody_refers_to_are_removed_after_an_hour(workspace):
    filter_id = _saved_scoring(workspace, status='processing')
    saved_scorings._update_saved_scoring(workspace, filter_id, result_json=json.dumps({'old': True}))
    old_file = result_files.file_of(workspace.db_path, _raw(workspace, filter_id))
    saved_scorings._update_saved_scoring(workspace, filter_id, result_json=json.dumps(RESULT))
    kept_file = result_files.file_of(workspace.db_path, _raw(workspace, filter_id))
    # (Written now: a result being written is not referred to yet.)
    assert result_files.collect(workspace.db_path) == 0 and old_file.is_file()
    long_ago = time.time() - 2 * result_files.KEEP_UNREFERENCED_SECONDS
    for path in (old_file, kept_file):
        os.utime(path, (long_ago, long_ago))
    assert result_files.collect(workspace.db_path) == 1
    assert not old_file.exists() and kept_file.is_file()


def test_a_snapshot_of_the_workspace_takes_the_result_files_it_refers_to(workspace, tmp_path):
    filter_id = _saved_scoring(workspace, status='processing')
    saved_scorings._update_saved_scoring(workspace, filter_id, result_json=json.dumps(RESULT))
    reference = _raw(workspace, filter_id)
    # (A file of a result no Saved Scoring of the snapshot refers to stays behind.)
    result_files.store(workspace.db_path, {'other': 1})
    snapshot = tmp_path / 'snapshot.db'
    with closing(sqlite3.connect(workspace.db_path)) as source, closing(sqlite3.connect(snapshot)) as target:
        source.backup(target)
    files = cdr_store.snapshot_copies(snapshot, workspace.db_path)
    assert [name for _path, name in files] == [result_files.relative_path(reference[len(result_files.MARKER):])]
    # Put in place by a restore with the copies, the result reads as before.
    restored = Repository(tmp_path / 'GE' / 'GE.db', tmp_path / 'application.db')
    restored.db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(snapshot)) as source, closing(sqlite3.connect(restored.db_path)) as target:
        source.backup(target)
    staging = tmp_path / 'staging'
    for path, name in files:
        (staging / name).parent.mkdir(parents=True, exist_ok=True)
        (staging / name).write_bytes(path.read_bytes())
    cdr_store.replace_copies(restored.db_path, staging)
    assert saved_scorings.get_saved_scoring(restored, filter_id, include_result=True)['result'] == RESULT
