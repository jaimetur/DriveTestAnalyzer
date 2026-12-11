"""Phase 7 of the high-concurrency architecture (ticket #244): what is kept of a workspace is told apart by the tables
written since, so a read that never reads some tables (``ignores``) stays kept across the writes that only wrote them."""
from __future__ import annotations

from src.modules.core import kept_reads, repository as repository_module
from src.modules.core.kept_reads import PAGES_IGNORE, kept
from src.modules.core.repository import Repository, note_workspace_write, workspace_write_state
from src.modules.core.workspace_store import written_tables
from tests.scoring.test_saved_scorings import add_dataset, scoring_engine  # noqa: F401 - fixture
from src.modules.scoring import saved_scorings
from tests.support.scoring_fixtures import scoring_configuration


def workspace(tmp_path) -> Repository:
    repository = Repository(tmp_path / 'workspace.db')
    repository.initialize()
    return repository


def test_the_tables_a_statement_writes_are_read_from_its_sql() -> None:
    cases = {
        'INSERT INTO workspace_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value': {'workspace_state'},
        'UPDATE saved_scorings SET status = ? WHERE id = ?': {'saved_scorings'},
        'DELETE FROM "nq_calls" WHERE 1': {'nq_calls'},
        'INSERT OR REPLACE INTO main.datasets (id) VALUES (1)': {'datasets'},
        'WITH c AS (SELECT 1) UPDATE t SET a = 1': {'t'},
        'ALTER TABLE dataset_rows_3 ADD COLUMN x': {'dataset_rows_3'},
        'SELECT 1; INSERT INTO t VALUES (1)': {'t'},
        # A write not understood may write any table; statements that write no rows write none.
        'CREATE VIEW v AS SELECT 1': {'*'},
        'CREATE INDEX IF NOT EXISTS i ON t(a)': set(),
        # Reads, transactions and temporary tables are no writes of the workspace.
        "WITH a AS (SELECT replace(x, 'a', 'b') FROM t) SELECT * FROM a": None,
        'SELECT * FROM t': None,
        'BEGIN IMMEDIATE': None,
        'CREATE TEMP TABLE x AS SELECT 1': None,
        'CREATE TABLE IF NOT EXISTS temp.y (a)': None,
    }
    for sql, tables in cases.items():
        assert written_tables(sql) == tables, sql


def test_a_read_that_ignores_some_tables_stays_kept_across_their_writes(tmp_path) -> None:
    repository = workspace(tmp_path)
    repository.set_workspace_state('kept-test', 'first')
    reads: list[str] = []

    def read() -> dict[str, str]:
        reads.append('read')
        return {'value': repository.get_workspace_state('kept-test')}

    def whole() -> dict[str, str]:
        reads.append('whole')
        return {'value': repository.get_workspace_state('kept-test')}

    assert kept(repository, 'by-table', [], read, ignores=PAGES_IGNORE) == {'value': 'first'}
    assert kept(repository, 'whole', [], whole) == {'value': 'first'}
    assert reads == ['read', 'whole']
    # A write of the Saved Scorings: the read that ignores them stays kept; the read of the whole workspace does not.
    with repository.connection() as connection:
        connection.execute("UPDATE saved_scorings SET name = 'renamed' WHERE id = -1")
    assert kept(repository, 'by-table', [], read, ignores=PAGES_IGNORE) == {'value': 'first'}
    assert kept(repository, 'whole', [], whole) == {'value': 'first'}
    assert reads == ['read', 'whole', 'whole']
    # A write of a table it reads (or of any other table) is read again.
    repository.set_workspace_state('kept-test', 'second')
    assert kept(repository, 'by-table', [], read, ignores=PAGES_IGNORE) == {'value': 'second'}
    assert reads[-1] == 'read'
    # A write of another process told without its tables, as before: every read is read again.
    note_workspace_write(repository.db_path)
    assert kept(repository, 'by-table', [], read, ignores=PAGES_IGNORE) == {'value': 'second'}
    assert reads.count('read') == 3
    # Told with its tables: only the reads of those tables.
    note_workspace_write(repository.db_path, ['saved_scorings', 'design_ppt_jobs', 'audit_logs'])
    assert kept(repository, 'by-table', [], read, ignores=PAGES_IGNORE) == {'value': 'second'}
    assert reads.count('read') == 3


def test_while_the_process_writes_a_read_is_kept_only_until_the_write_ends(tmp_path) -> None:
    repository = workspace(tmp_path)
    reads: list[int] = []

    def read() -> int:
        reads.append(1)
        return len(reads)

    with repository.connection() as connection:
        connection.execute("UPDATE saved_scorings SET name = 'x' WHERE id = -1")
        assert workspace_write_state(repository.db_path)[1] == 1
        assert kept(repository, 'during', [], read, ignores=PAGES_IGNORE) == 1
        assert kept(repository, 'during', [], read, ignores=PAGES_IGNORE) == 1
    assert workspace_write_state(repository.db_path)[1] == 0
    assert kept(repository, 'during', [], read, ignores=PAGES_IGNORE) == 2


def test_the_notices_of_the_other_processes_carry_the_tables_they_wrote(tmp_path) -> None:
    repository = workspace(tmp_path)
    key = str(repository.db_path.resolve())
    before = dict(workspace_write_state(repository.db_path)[2])
    repository_module._heard_workspace_writes({'databases': [key], 'tables': {key: ['saved_scorings']}})
    after = workspace_write_state(repository.db_path)[2]
    assert after.get('saved_scorings', 0) == before.get('saved_scorings', 0) + 1 and after.get('*', 0) == before.get('*', 0)
    # A notice of an earlier version, without tables: a write of any table.
    repository_module._heard_workspace_writes({'databases': [key]})
    assert workspace_write_state(repository.db_path)[2].get('*', 0) == before.get('*', 0) + 1


def test_a_saved_scoring_calculated_writes_only_tables_the_pages_ignore(tmp_path, scoring_engine) -> None:  # noqa: F811
    """The case that made Non-Qualified Calls read every call again (5.8 s) after each Saved Scoring calculated."""
    repository = Repository(tmp_path / 'scoring.db')
    repository.initialize()
    repository.replace_scoring_configuration(scoring_configuration())
    dataset_id = add_dataset(repository)
    # (The first calculation of a workspace keeps what it learns of each CDR once, as the workspace in use has.)
    first, _ = saved_scorings.save_saved_scoring(repository, [dataset_id], ['Region'], 'NSA', username='tester')
    assert saved_scorings.calculate_saved_scoring(repository, first['id'])['status'] == 'completed'
    job, _ = saved_scorings.save_saved_scoring(repository, [dataset_id], ['Region', 'City'], 'NSA', username='tester')
    before = dict(workspace_write_state(repository.db_path)[2])
    assert saved_scorings.calculate_saved_scoring(repository, job['id'])['status'] == 'completed'
    after = workspace_write_state(repository.db_path)[2]
    written = {table for table, count in after.items() if count != before.get(table, 0)}
    assert written and all(kept_reads.table_group(table) in PAGES_IGNORE for table in written), written
