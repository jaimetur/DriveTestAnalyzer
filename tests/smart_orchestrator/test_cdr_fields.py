"""The Smart Orchestrator fields of the Data CDR tests: the summary per test of the seconds of Smart Orchestrator Logs."""
from __future__ import annotations

import json

import pandas as pd

import src.DriveTestAnalyzer as core
from src.modules.cdr import cdr_store
from src.modules.core.repository import local_now_iso
from src.modules.smart_orchestrator import cdr_fields, logs


def copied_data_cdr(tmp_path):
    source = tmp_path / 'data.csv'
    source.write_text('test source', encoding='utf-8')
    rows = pd.DataFrame({'JOIN_ID': ['J1', 'J1', 'J2', 'J3'], 'Operator': ['EE'] * 4, 'File_Name': ['f1.mf'] * 4,
                         'Campaign': ['UK_Q2_2026'] * 4})
    dataset_id, _created = core.repository.add_dataset('data.csv', str(source), 'super')
    core.repository.replace_dataset_rows(dataset_id, rows)
    core.repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind='data', nr_mode='NSA',
                                           row_count=len(rows), column_count=len(rows.columns), processed_at=local_now_iso())
    core.repository.set_workspace_state(cdr_store.ONLY_COPIES_STATE_KEY, '1')
    repository = core.Repository(core.active_workspace.database_path, global_db_path=core.repository.global_db_path)
    cdr_store.start_store_sync(repository, lambda run: run(), lambda: cdr_store.included_cdrs(repository))
    assert dataset_id in cdr_store.shadow_ids(core.repository.db_path)
    return dataset_id


def so_dataset(tmp_path, name, rows):
    path = tmp_path / f'{name}.parquet'
    logs.write_source(pd.DataFrame(rows), path)
    dataset_id, _ = core.repository.add_dataset(name, str(path), 'super')
    core.repository.update_dataset_profile(dataset_id, dataset_kind=logs.KIND, status='ready', progress=100,
                                           row_count=len(rows), processed_at=local_now_iso(),
                                           summary_json=json.dumps({'so': {'seconds_kept': len(rows)}}))
    return dataset_id


def second(join_id, index, rsrp, cell='234-30-1'):
    return {'JOIN_ID': join_id, 'SO_Direction': 'DL', 'SO_Time': pd.Timestamp('2026-05-12 10:00:00') + pd.Timedelta(seconds=index),
            'SO_Device': 'BM2 EE UK Data', 'SO_LTE_RSRP_01': rsrp, 'SO_LTE_CGI_01': cell}


def test_each_cdr_test_takes_the_summary_of_its_seconds_and_the_data_source_offers_them(client, tmp_path):
    cdr_id = copied_data_cdr(tmp_path)
    so_dataset(tmp_path, 'older', [second('J1', 0, -100.0), second('J2', 0, -70.0)])
    so_dataset(tmp_path, 'newer', [second('J1', 0, -90.0), second('J1', 1, -80.0, 'B'), second('J1', 2, -70.0, 'B')])
    assert cdr_fields.stale_datasets(core.repository) == [cdr_id]
    assert cdr_fields.fill_dataset(core.repository, cdr_id) == 2
    rows = cdr_store.read_cdr(core.repository.db_path, 'data', cdr_id,
                              ['JOIN_ID', 'SO_Seconds', 'SO_LTE_RSRP_01', 'SO_LTE_CGI_01', 'SO_Time', 'SO_Direction'])
    by_test = rows.drop_duplicates('JOIN_ID').set_index('JOIN_ID')
    # J1 from the newest dataset (its 3 seconds): the mean of the measures, the most frequent cell, its first second.
    assert by_test.loc['J1', 'SO_Seconds'] == 3 and by_test.loc['J1', 'SO_LTE_RSRP_01'] == -80.0
    assert by_test.loc['J1', 'SO_LTE_CGI_01'] == 'B' and by_test.loc['J1', 'SO_Direction'] == 'DL'
    assert str(by_test.loc['J1', 'SO_Time']).startswith('2026-05-12 10:00:00')
    # J2 is only in the older one; J3 in none.
    assert by_test.loc['J2', 'SO_LTE_RSRP_01'] == -70.0 and pd.isna(by_test.loc['J3', 'SO_Seconds'])
    assert cdr_fields.stale_datasets(core.repository) == []
    assert cdr_fields.matched_summary(core.repository)['matched'] == 2
    # Deleting the datasets leaves the CDR without SO_ fields.
    for row in core.repository.list_datasets():
        if logs.is_kind(row['dataset_kind']):
            core.repository.update_dataset_profile(int(row['id']), status='failed')
    assert cdr_fields.stale_datasets(core.repository) == [cdr_id]
    assert cdr_fields.fill_dataset(core.repository, cdr_id) == 0
    assert not [name for name in core.repository.list_dataset_row_columns(cdr_id) if name.startswith('SO_')]
