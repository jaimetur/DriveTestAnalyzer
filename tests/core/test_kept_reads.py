from __future__ import annotations

import sqlite3

from src.modules.core import kept_reads
from src.modules.core.kept_reads import kept
from src.modules.core.repository import Repository, schema_in_place, uncounted_workspace_writes, workspace_data_stamp
from src.modules.network import map_area_columns, map_areas
from src.modules.network.network_inventory import ensure_inventory_schema


def workspace(tmp_path) -> Repository:
    repository = Repository(tmp_path / 'workspace.db')
    repository.initialize()
    return repository


def test_a_read_is_kept_until_something_is_written_to_the_workspace(tmp_path) -> None:
    repository = workspace(tmp_path)
    repository.set_workspace_state('kept-test', 'first')
    reads: list[str] = []

    def read() -> dict[str, str]:
        reads.append('read')
        return {'value': repository.get_workspace_state('kept-test')}

    assert kept(repository, 'test', ['a'], read) == {'value': 'first'}
    given = kept(repository, 'test', ['a'], read)
    assert given == {'value': 'first'} and len(reads) == 1
    # Whoever changes what they were given changes nobody else's.
    given['value'] = 'changed by the caller'
    assert kept(repository, 'test', ['a'], read) == {'value': 'first'} and len(reads) == 1
    # Another key is another read.
    assert kept(repository, 'test', ['b'], read) == {'value': 'first'} and len(reads) == 2

    repository.set_workspace_state('kept-test', 'second')
    assert kept(repository, 'test', ['a'], read) == {'value': 'second'} and len(reads) == 3


def test_reading_the_workspace_changes_nothing_of_what_is_kept(tmp_path) -> None:
    repository = workspace(tmp_path)
    repository.set_workspace_state('kept-test', 'first')
    stamp = workspace_data_stamp(repository.db_path)
    # SQLite creates and removes the write-ahead log of the database as connections open and close: it tells nothing.
    for _ in range(3):
        assert repository.get_workspace_state('kept-test') == 'first'
        with sqlite3.connect(f'file:{repository.db_path}?mode=ro', uri=True) as connection:
            connection.execute('SELECT COUNT(*) FROM workspace_state').fetchone()
    assert workspace_data_stamp(repository.db_path) == stamp


def test_uncounted_writes_keep_what_was_read_and_best_effort_writes_do_not(tmp_path) -> None:
    repository = workspace(tmp_path)
    repository.set_workspace_state('settings', 'first')
    reads: list[int] = []

    def read() -> str:
        reads.append(1)
        return repository.get_workspace_state('settings')

    assert kept(repository, 'test', None, read) == 'first'
    # The last selection of a filters panel: saved on every change of it, read by nothing that is kept.
    with uncounted_workspace_writes():
        repository.set_workspace_state('selection', 'changed')
    assert repository.get_workspace_state('selection') == 'changed'
    assert kept(repository, 'test', None, read) == 'first' and len(reads) == 1
    # A best-effort update goes through a connection of its own, and is counted as every other write.
    assert repository.try_set_workspace_state('settings', 'second')
    assert kept(repository, 'test', None, read) == 'second' and len(reads) == 2


def test_the_schema_of_a_workspace_finds_the_saved_scorings_that_finished_by_their_date(tmp_path) -> None:
    repository = workspace(tmp_path)
    with repository.connection() as connection:
        plan = ' '.join(str(row[3]) for row in connection.execute(
            'EXPLAIN QUERY PLAN SELECT id FROM saved_scorings WHERE finished_at >= ?', ('2026-01-01',)))
    # The date is stored after the result of each Saved Scoring: without its index every result was read to look at it.
    assert 'idx_saved_scorings_finished' in plan


def test_nothing_is_kept_for_longer_than_its_time(tmp_path, monkeypatch) -> None:
    repository = workspace(tmp_path)
    reads: list[int] = []
    read = lambda: reads.append(1) or len(reads)
    assert kept(repository, 'test', None, read) == 1
    assert kept(repository, 'test', None, read) == 1
    monkeypatch.setattr(kept_reads, 'KEPT_SECONDS', 0.0)
    assert kept(repository, 'test', None, read) == 2


def test_a_schema_in_place_is_made_sure_of_without_writing(tmp_path) -> None:
    repository = workspace(tmp_path)
    script = 'CREATE TABLE IF NOT EXISTS kept_test (id INTEGER PRIMARY KEY); CREATE INDEX IF NOT EXISTS idx_kept_test ON kept_test (id);'
    with repository.connection() as connection:
        assert not schema_in_place(connection, script)
        connection.executescript(script)
        assert schema_in_place(connection, script)
        ensure_inventory_schema(connection)
    map_areas.ensure_table(repository)
    map_area_columns.ensure_table(repository)
    stamp = workspace_data_stamp(repository.db_path)
    # Once its tables exist, making sure of a schema reads only: the workspace is as it was (the server makes sure of
    # those of the Map Areas every half minute while idle).
    with repository.connection() as connection:
        ensure_inventory_schema(connection)
        assert connection.execute('SELECT COUNT(*) FROM inventory_cells').fetchone()[0] == 0
    map_areas.ensure_table(repository)
    map_area_columns.ensure_table(repository)
    assert workspace_data_stamp(repository.db_path) == stamp


def test_an_app_event_changes_nothing_a_kept_read_reads(tmp_path) -> None:
    # Every page of NQ records an App Event: the values of its filters (13 s on the UK workspace) were read again at each
    # visit while App Events counted as changes of the workspace (ticket #244).
    repository = workspace(tmp_path)
    repository.set_workspace_state('kept-test', 'first')
    reads: list[int] = []

    def read() -> str:
        reads.append(1)
        return repository.get_workspace_state('kept-test')

    assert kept(repository, 'test', None, read) == 'first'
    repository.add_log('EUSER01', 'nq_page_opened', '{"workspace": "UK"}')
    assert repository.try_add_log('EUSER01', 'nq_calls_listed', '{}')
    assert kept(repository, 'test', None, read) == 'first' and len(reads) == 1
    assert [row['action'] for row in repository.list_logs()][:2] == ['nq_calls_listed', 'nq_page_opened']
    repository.set_workspace_state('kept-test', 'second')
    assert kept(repository, 'test', None, read) == 'second' and len(reads) == 2


def test_the_reads_kept_to_refresh_are_read_again_once_the_workspace_changed(tmp_path) -> None:
    kept_reads.forget()
    repository = workspace(tmp_path)
    repository.set_workspace_state('kept-test', 'first')
    reads: list[str] = []

    def read() -> str:
        reads.append('refreshed')
        return repository.get_workspace_state('kept-test')

    def other() -> str:
        reads.append('other')
        return 'not refreshed'

    assert kept(repository, 'test', 'a', read, refresh=True) == 'first'
    assert kept(repository, 'other', 'a', other) == 'not refreshed'
    # Nothing changed: nothing to read again.
    assert kept_reads.refresh_outdated() == 0 and reads == ['refreshed', 'other']
    repository.set_workspace_state('kept-test', 'second')
    given_way: list[int] = []
    assert kept_reads.refresh_outdated(lambda: given_way.append(1)) == 1 and given_way == [1]
    assert reads == ['refreshed', 'other', 'refreshed']
    # The next visit finds it ready.
    assert kept(repository, 'test', 'a', read, refresh=True) == 'second' and reads.count('refreshed') == 2
    kept_reads.forget()


def test_the_same_read_asked_for_at_once_is_read_once(tmp_path) -> None:
    """Ticket #244: under load a dozen requests worked out the same answer at once; those that ask meanwhile wait for
    the one being read."""
    import threading
    import time
    repository = workspace(tmp_path)
    kept_reads.forget()
    reads, started = [], threading.Event()

    def read():
        reads.append(1)
        started.set()
        time.sleep(0.3)
        return {'calls': 7}

    results = []
    first = threading.Thread(target=lambda: results.append(kept(repository, 'stats', {'filters': {}}, read)))
    first.start()
    started.wait(5)
    others = [threading.Thread(target=lambda: results.append(kept(repository, 'stats', {'filters': {}}, read)))
              for _ in range(5)]
    for thread in others:
        thread.start()
    for thread in [first, *others]:
        thread.join(5)
    assert reads == [1] and results == [{'calls': 7}] * 6
    # Each one its own copy.
    results[0]['calls'] = 0
    assert results[1] == {'calls': 7}
