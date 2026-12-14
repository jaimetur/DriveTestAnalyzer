from __future__ import annotations

import sqlite3
import time
from dataclasses import replace
from pathlib import Path

import pytest


def _database_with_query_rows(database_path: Path) -> None:
    with sqlite3.connect(database_path) as connection:
        connection.execute('CREATE TABLE dataset_rows_1 (Value, Category TEXT)')
        connection.executemany(
            'INSERT INTO dataset_rows_1 VALUES (?, ?)',
            [(1, 'Alpha'), (2, 'Alpha'), ('2', 'Alpha'), (3, 'Beta'), (None, 'Beta')],
        )


def test_query_builder_reads_committed_wal_rows(tmp_path: Path) -> None:
    from src.modules.builders.query_builder import execute_query, iter_query_csv, query_column_values

    database_path = tmp_path / 'query-builder-wal.sqlite'
    writer = sqlite3.connect(database_path)
    try:
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute('CREATE TABLE dataset_rows_7 (Value TEXT)')
        writer.execute("INSERT INTO dataset_rows_7 VALUES ('visible')")
        writer.commit()
        datasets = [{'id': 7, 'name': 'source.csv', 'kind': 'data'}]
        query_sql = 'SELECT Value FROM selected_data'

        assert execute_query(database_path, datasets, query_sql, include_total=True) == (
            ['Value'], [('visible',)], False, ['selected_data'], 1,
        )
        assert ''.join(iter_query_csv(database_path, datasets, query_sql)) == 'Value\r\nvisible\r\n'
        assert query_column_values(database_path, datasets, query_sql, 0) == (['visible'], False)
    finally:
        writer.close()


def test_query_builder_source_names_with_quotes_are_sql_literals(tmp_path: Path) -> None:
    from src.modules.builders.query_builder import execute_query

    database_path = tmp_path / 'query-builder-quotes.sqlite'
    _database_with_query_rows(database_path)
    name = 'O\'Neil "Q1".csv'
    datasets = [{'id': 1, 'name': name, 'kind': 'data'}]

    columns, rows, _truncated, _views, _total = execute_query(
        database_path, datasets, 'SELECT DISTINCT source_dataset_name FROM selected_data', include_total=True,
    )

    assert columns == ['source_dataset_name']
    assert rows == [(name,)]


def test_query_builder_save_validation_checks_columns_without_running_query(tmp_path: Path) -> None:
    from src.modules.builders.query_builder import validate_query

    database_path = tmp_path / 'query-builder-validation.sqlite'
    _database_with_query_rows(database_path)
    datasets = [{'id': 1, 'name': 'data.csv', 'kind': 'data'}]
    large_aggregate = 'SELECT COUNT(*) AS total FROM ' + ', '.join(
        f'selected_data AS source_{index}' for index in range(12)
    )
    assert validate_query(database_path, datasets, large_aggregate) == ['total']
    with pytest.raises(sqlite3.OperationalError, match='no such column'):
        validate_query(database_path, datasets, 'SELECT Missing_Field FROM selected_data')


def test_query_builder_column_filters_apply_before_pagination_and_csv(tmp_path: Path) -> None:
    from src.modules.builders.query_builder import execute_query, iter_query_csv

    database_path = tmp_path / 'query-builder-filters.sqlite'
    _database_with_query_rows(database_path)
    datasets = [{'id': 1, 'name': 'data.csv', 'kind': 'data'}]
    query_sql = '''
        SELECT Value AS result_value, Category AS category, Category AS category
        FROM selected_data
        ORDER BY source_row_id
    '''
    filters = [
        {'index': 0, 'values': [2, None]},
        {'index': 1, 'values': ['Alpha', 'Beta']},
    ]

    first_page = execute_query(
        database_path, datasets, query_sql, row_limit=1, offset=0,
        include_total=True, column_filters=filters,
    )
    second_page = execute_query(
        database_path, datasets, query_sql, row_limit=1, offset=1,
        include_total=True, column_filters=filters,
    )

    assert first_page == (['result_value', 'category', 'category:1'], [(2, 'Alpha', 'Alpha')], True, ['selected_data'], 2)
    assert second_page == (['result_value', 'category', 'category:1'], [(None, 'Beta', 'Beta')], False, ['selected_data'], 2)
    assert ''.join(iter_query_csv(database_path, datasets, query_sql, column_filters=filters)) == (
        'result_value,category,category:1\r\n2,Alpha,Alpha\r\n,Beta,Beta\r\n'
    )


def test_query_builder_filter_values_ignores_own_filter_and_supports_search(client, monkeypatch, tmp_path: Path) -> None:
    import src.DriveTestAnalyzer as app_module

    client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
    monkeypatch.setattr(app_module.repository, 'list_datasets', lambda: [
        {'id': 1, 'file_name': 'filters.csv', 'dataset_kind': 'data', 'status': 'ready'},
    ])
    monkeypatch.setattr(app_module, 'MAX_PREVIEW_ROWS', 1)
    database_path = tmp_path / 'query-builder-filter-values.sqlite'
    monkeypatch.setattr(app_module.workspace_context, '_SERVER', [replace(app_module.active_workspace, database_path=database_path)])
    _database_with_query_rows(database_path)

    response = client.post('/api/query-builder/filter-values', json={
        'dataset_ids': [1],
        'query_sql': 'SELECT Value, Category FROM selected_data ORDER BY source_row_id',
        'column_index': 1,
        'column_filters': [
            {'index': 0, 'values': [2]},
            {'index': 1, 'values': ['not selected']},
        ],
        'search': 'ALP',
    })

    assert response.status_code == 200, response.text
    assert response.json() == {'values': ['Alpha'], 'truncated': False}

    query_sql = 'SELECT Value, Category FROM selected_data ORDER BY source_row_id'
    run_payload = {
        'dataset_ids': [1],
        'query_sql': query_sql,
        'column_filters': [
            {'index': 0, 'values': [2, None]},
            {'index': 1, 'values': ['Alpha', 'Beta']},
        ],
    }
    first_page = client.post('/api/query-builder/run', json={
        **run_payload, 'execution_id': 'filter-page-1', 'offset': 0,
    })
    second_page = client.post('/api/query-builder/run', json={
        **run_payload, 'execution_id': 'filter-page-2', 'offset': 1,
    })
    assert first_page.status_code == second_page.status_code == 200
    assert first_page.json()['rows'] == [[2, 'Alpha']]
    assert first_page.json()['total_rows'] == 2
    assert first_page.json()['next_offset'] == 1
    assert second_page.json()['rows'] == [[None, 'Beta']]
    assert second_page.json()['next_offset'] is None

    duplicate_header_query = 'SELECT Value AS x, Category AS x FROM selected_data ORDER BY source_row_id'
    duplicate_header_run = client.post('/api/query-builder/run', json={
        'dataset_ids': [1],
        'query_sql': duplicate_header_query,
        'column_filters': [{'index': 1, 'values': ['Alpha']}],
        'execution_id': 'duplicate-header-run',
        'offset': 0,
    })
    assert duplicate_header_run.status_code == 200, duplicate_header_run.text
    assert duplicate_header_run.json()['columns'] == ['x', 'x:1']
    assert duplicate_header_run.json()['rows'] == [[1, 'Alpha']]
    assert duplicate_header_run.json()['total_rows'] == 3

    duplicate_header_values = client.post('/api/query-builder/filter-values', json={
        'dataset_ids': [1],
        'query_sql': duplicate_header_query,
        'column_index': 1,
        'column_filters': [
            {'index': 0, 'values': [2]},
            {'index': 1, 'values': ['not selected']},
        ],
    })
    assert duplicate_header_values.status_code == 200, duplicate_header_values.text
    assert duplicate_header_values.json() == {'values': ['Alpha'], 'truncated': False}

    export_response = client.post('/api/query-builder/export', json=run_payload)
    assert export_response.status_code == 200
    assert export_response.text == 'Value,Category\r\n2,Alpha\r\n,Beta\r\n'

    monkeypatch.setattr(app_module, 'application_data_dir', tmp_path)

    def prepare(expected):
        started = client.post('/api/query-builder/export', json={**run_payload, 'background': True, 'expected_rows': expected})
        assert started.status_code == 202
        url = '/api/query-builder/export/' + started.json()['token']
        for _ in range(100):
            state = client.get(url).json()
            if state['status'] != 'running':
                return url, state
            time.sleep(.02)
        pytest.fail('Export did not finish')

    url, state = prepare(2)
    assert state['status'] == 'ready' and state['rows'] == 2
    assert client.get(url + '/download').content == export_response.content
    url, state = prepare(3)
    assert state['status'] == 'failed' and 'instead of 3' in state['detail']
    assert client.get(url + '/download').status_code == 409

    empty_filter = client.post('/api/query-builder/filter-values', json={
        'dataset_ids': [1],
        'query_sql': 'SELECT Value, Category FROM selected_data ORDER BY source_row_id',
        'column_index': 0,
        'column_filters': [{'index': 1, 'values': []}],
    })
    assert empty_filter.status_code == 200
    assert empty_filter.json() == {'values': [], 'truncated': False}


def test_vendor_result_filters_filter_their_own_column_and_preserve_exported_columns(tmp_path: Path) -> None:
    from src.modules.builders.query_builder import execute_query, iter_query_csv, query_column_values

    database_path = tmp_path / 'query-builder-vendors.sqlite'
    with sqlite3.connect(database_path) as connection:
        connection.execute('CREATE TABLE dataset_rows_1 (Operator_Vendor TEXT, Vendor TEXT)')
        connection.executemany('INSERT INTO dataset_rows_1 VALUES (?, ?)', [
            ('EE_Ericsson', 'Ericsson'), ('Vodafone_Huawei', 'Huawei'), ('O2 - All', 'O2 - All'),
        ])
    datasets = [{'id': 1, 'name': 'data.csv', 'kind': 'data'}]
    query = 'SELECT Operator_Vendor, Vendor FROM selected_data ORDER BY source_row_id'
    values, truncated = query_column_values(database_path, datasets, query, 1)
    assert values == ['Ericsson', 'Huawei', 'O2 - All']
    assert truncated is False
    filters = [{'index': 1, 'values': ['Ericsson']}]
    columns, rows, *_ = execute_query(database_path, datasets, query, column_filters=filters)
    assert columns == ['Operator_Vendor', 'Vendor']
    assert rows == [('EE_Ericsson', 'Ericsson')]
    assert ''.join(iter_query_csv(database_path, datasets, query, column_filters=filters)) == (
        'Operator_Vendor,Vendor\r\nEE_Ericsson,Ericsson\r\n'
    )
    composite = [{'index': 0, 'values': ['Vodafone_Huawei']}]
    assert execute_query(database_path, datasets, query, column_filters=composite)[1] == [('Vodafone_Huawei', 'Huawei')]
    # A former Vendor_Only column name filters the result's Vendor column.
    legacy = 'SELECT Vendor AS Vendor_Only, Vendor FROM selected_data ORDER BY source_row_id'
    assert execute_query(database_path, datasets, legacy, column_filters=[{'index': 0, 'values': ['Huawei']}])[1] == [('Huawei', 'Huawei')]


def test_renamed_columns_are_renamed_in_saved_sql_but_not_in_strings_or_comments() -> None:
    from src.modules.builders.query_builder import rename_identifiers

    renames = {'Area kind': 'Area type', 'Zone': 'Zone 2', 'old_col': 'new_col'}
    query = ("SELECT \"Area kind\", [area KIND], `Zone`, t.old_col, old_col2, 3G, 'old_col' -- old_col\n"
             "FROM t /* Zone */ WHERE Zone = 'Zone' AND \"x\"\"y\" = 1")
    assert rename_identifiers(query, renames) == (
        "SELECT \"Area type\", \"Area type\", \"Zone 2\", t.new_col, old_col2, 3G, 'old_col' -- old_col\n"
        "FROM t /* Zone */ WHERE \"Zone 2\" = 'Zone' AND \"x\"\"y\" = 1")
    assert rename_identifiers(query, {}) == query


def test_assisted_csv_projects_union_columns_and_preserves_filters(tmp_path, monkeypatch):
    from src.modules.builders import query_builder as qb

    database = tmp_path / 'sources.db'
    datasets = [dict(id=i, name=f'file-{i}', kind='data') for i in range(1, 5)]
    with sqlite3.connect(database) as conn:
        for i in range(1, 5):
            conn.execute(f'CREATE TABLE dataset_rows_{i} (Operator TEXT, Region TEXT, Unused{i} TEXT)')
    monkeypatch.setattr(qb.cdr_store, 'shadow_ids', lambda path: {1, 2, 3, 4})
    reads = []

    def supply(conn, dataset_id, columns, name, **kwargs):
        reads.append(set(columns))
        conn.execute(f'CREATE TEMP TABLE "{name}" (Operator TEXT, Region TEXT)')
        conn.executemany(f'INSERT INTO "{name}" VALUES (?, ?)', [('Vodafone', 'UK'), ('EE', 'UK')])

    monkeypatch.setattr(qb.cdr_store, 'provide_rows', supply)
    query = """SELECT source_dataset_name, cdr_type, Operator, Region
               FROM (SELECT source_dataset_name, Operator, Region, 'DATA' AS cdr_type FROM selected_data)
               WHERE Operator = 'vodafone' COLLATE NOCASE"""
    result = ''.join(qb.iter_query_csv(database, datasets, query, column_filters=[{'index': 3, 'values': ['UK']}]))
    assert result.splitlines()[1:] == [f'file-{i},DATA,Vodafone,UK' for i in range(1, 5)]
    assert reads == [{'operator', 'region'}] * 4


def test_cancelled_csv_is_never_published(tmp_path):
    from src.modules.builders import query_exports

    database = tmp_path / 'cancel.db'
    _database_with_query_rows(database)
    (tmp_path / 'cancel').touch()
    events = []
    assert query_exports._slots.acquire(blocking=False)
    query_exports._write(tmp_path, database, [dict(id=1, name='file', kind='data')],
                         'SELECT * FROM selected_data', [], 5, lambda state, details: events.append(state))
    assert events == ['cancelled']
    assert not (tmp_path / 'results.csv').exists()


def test_source_groups_only_standard_final_opens(client, monkeypatch):
    import src.DriveTestAnalyzer as core

    client.post('/login', data={'username': 'admin', 'password': 'admin123'})
    rows = [dict(id=i, file_name=f'file-{i}.csv', status='ready', dataset_kind='voice',
                 campaign='2026-Q4-Flex' if i > 3 else '2026-Q4', nr_mode='SA',
                 cdr_stage=('final', 'weekly', 'daily')[(i - 1) % 3]) for i in range(1, 7)]
    monkeypatch.setattr(core.repository, 'list_datasets', lambda: rows)
    monkeypatch.setattr(core.repository, 'cdr_catalogues_by_dataset', lambda ids: {})
    monkeypatch.setattr(core.repository, 'list_dataset_row_columns', lambda dataset_id: ['Operator'])
    monkeypatch.setattr(core, 'combined_inclusion', lambda repo: {})
    page = client.get('/query-builder').text
    for family in ('standard', 'flex'):
        for stage in ('final', 'weekly', 'daily'):
            suffix = ' open' if (family, stage) == ('standard', 'final') else ''
            assert f'<details data-family="{family}" data-stage="{stage}"{suffix}>' in page
    assert client.post('/api/query-builder/source-selection', json={'action': 'filter', 'selected': [1]}).status_code == 204
