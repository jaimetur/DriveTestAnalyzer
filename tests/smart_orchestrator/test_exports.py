"""Smart Orchestrator Exports: the CSV files of the queries of Smart Orchestrator, uploaded in a ZIP, as the source of an
Enrich with Smart Orchestrator instead of its database."""
from __future__ import annotations

import io
import json
import zipfile

import duckdb
import pandas as pd
import pytest

import src.DriveTestAnalyzer as core
from src.modules.core.app_event_details import describe_app_event
from src.modules.smart_orchestrator import exports, logs
from tests.conftest import wait_for_background_dataset_work
from tests.smart_orchestrator.test_enrichment import data_cdr, logged, login, run_inline


def lte_dl(file_name='f1.mf'):
    rows = []
    for second in range(3):
        for sample in range(5):
            rows.append({'Time': f'2026-05-12 10:21:4{second}.{sample * 2}00', 'Date': '2026-05-12',
                         'Device_Name': 'BM2 EE UK Data', 'Service': 'Capacity DL', 'Carrier_Index_Id': sample % 2,
                         'File_Name': file_name, 'Latitude': 51.5, 'Longitude': -0.1, 'Operator': 'EE',
                         'Raw_Session_Id': 4294967300, 'Raw_Test_Id': 4294967299, 'PCI_LTE': 44,
                         'NetPDSCHThroughput': 1000.0 * (sample + 1)})
    return pd.DataFrame(rows)


def sessions():
    # (The names the manual process gives the columns of the sessions.)
    return pd.DataFrame([
        {'Time': '2026-05-12 10:21:40.000', 'Date': '2026-05-12', 'Device_Name': 'BM2 EE UK Data', 'Service': 'Capacity DL',
         'File_Name': 'f1.mf', 'Model': 'SM-S928B', 'Operator': 'EE', 'RawSessionId': 4294967300, 'TestId': 4294967299,
         'StartTime': '2026-05-12 10:21:40.000', 'EndTime': '2026-05-12 10:21:45.050'},
        {'Time': '2026-06-02 09:00:00.000', 'Date': '2026-06-02', 'Device_Name': 'BM2 EE UK Data', 'Service': 'Capacity UL',
         'File_Name': 'other.mf', 'Model': 'SM-S928B', 'Operator': 'EE', 'RawSessionId': 1, 'TestId': 2,
         'StartTime': '2026-06-02 09:00:00.000', 'EndTime': '2026-06-02 09:00:10.000'},
    ])


def export_zip(path, files=None):
    files = files if files is not None else {'Merged/LTE_DL.csv': lte_dl(), 'Merged/Sessions.csv': sessions(),
                                             'Merged/LTE_DL_extra.txt': pd.DataFrame({'x': [1]})}
    with zipfile.ZipFile(path, 'w') as archive:
        for name, frame in files.items():
            archive.writestr(name, frame.to_csv(index=False))
    return path


def upload(client, path):
    with open(path, 'rb') as handle:
        response = client.post('/datasets-analysis/upload', data={'dataset_kinds': exports.KIND},
                               files={'dataset_files': (path.name, io.BytesIO(handle.read()), 'application/zip')},
                               follow_redirects=False)
    assert response.status_code in (200, 303), response.text[:300]
    wait_for_background_dataset_work()
    return next(row for row in core.repository.list_datasets() if row['file_name'] == path.name)


def test_uploaded_exports_are_kept_as_parquet_with_their_log_files_and_days_and_read_only_for_the_cdrs(client, tmp_path, monkeypatch):
    login(client)
    dataset = upload(client, export_zip(tmp_path / 'Merged.zip'))
    assert dataset['status'] == 'ready', dataset['last_error']
    summary = exports.dataset_summary(dict(dataset))
    assert (summary['log_files'], summary['first'], summary['last'], summary['operators'], summary['sources']) == (
        2, '2026-05-12', '2026-06-02', ['EE'], ['LTE_DL'])
    folder = exports.folder_of(dataset['stored_path'])
    assert sorted(path.name for path in folder.iterdir()) == ['LTE_DL.parquet', 'Sessions.parquet']
    assert logged('smart_orchestrator_exports_processed')[0]['log_files'] == 2
    # An Enrich reads only the rows of the log files of its CDRs, the sessions with the names of the queries.
    extraction = exports.extractor(folder)(None, ['f1.mf'])
    assert len(extraction.sources['LTE_DL']) == 15 and extraction.rows['LTE_DL'] == 15
    assert extraction.sessions[['Raw_Session_Id', 'Raw_Test_Id', 'End_Time']].iloc[0].tolist() == ['4294967300', '4294967299', '2026-05-12 10:21:45.050']
    assert exports.extractor(folder)(None, ['nowhere.mf']).rows == {name: 0 for name in [*exports.pipeline.SOURCE_NAMES, 'sessions']}
    # The Workspace offers them as the source of Enrich with Smart Orchestrator, in its card.
    page = client.get('/workspace').text
    assert f'value="exports:{dataset["id"]}"' in page and '2 log files · 2026-05-12 – 2026-06-02' in page
    # Preview shows one file of the exports at a time, Sessions first.
    preview = client.get(f'/workspace/preview/{dataset["id"]}').text
    assert '<option value="Sessions" selected>' in preview and '<option value="LTE_DL">' in preview and 'f1.mf' in preview
    preview = client.get(f'/workspace/preview/{dataset["id"]}?source_sheet=LTE_DL').text
    assert '<option value="LTE_DL" selected>' in preview and 'NetPDSCHThroughput' in preview and 'BM2 EE UK Data' in preview


def test_enrich_with_smart_orchestrator_from_uploaded_exports_keeps_the_seconds_in_the_exports(client, tmp_path, monkeypatch):
    login(client)
    export = upload(client, export_zip(tmp_path / 'Merged.zip'))
    cdr_id = data_cdr(tmp_path)
    run_inline(monkeypatch)
    started = client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)], 'profile_id': f'exports:{export["id"]}'},
                          follow_redirects=False)
    assert 'workspace_notice=' in started.headers['location']
    # One dataset: the exports, with the seconds of the CDR tests (no other row in Workspace).
    assert not [row for row in core.repository.list_datasets() if row['dataset_kind'] == logs.KIND]
    dataset = core.repository.get_dataset(export['id'])
    assert dataset['status'] == 'ready' and dataset['dataset_kind'] == exports.KIND, dataset['last_error']
    assert dataset['row_count'] == 3 and json.loads(dataset['summary_json'])['so']['cdr_ids'] == [cdr_id]
    with duckdb.connect() as duck:
        rows = duck.execute(f"SELECT * FROM read_parquet('{exports.seconds_path(dataset['stored_path'])}') ORDER BY SO_Time").df()
    assert rows['JOIN_ID'].tolist() == ['J1', 'J1', 'J1'] and rows['SO_Model'].iloc[0] == 'SM-S928B'
    assert logs.ready_sources(core.repository) == [(export['id'], exports.seconds_path(dataset['stored_path']))]
    # Its preview shows the seconds first, with every SO_ field.
    preview = client.get(f'/workspace/preview/{export["id"]}').text
    assert '<option value="Seconds" selected>' in preview and 'SO_LTE_NetPDSCHThroughputKbps_01' in preview
    requested = logged('smart_orchestrator_logs_requested')[0]
    assert requested['exports'] == 'Merged.zip' and 'connection' not in requested
    event = next(row for row in core.repository.list_logs() if row['action'] == 'smart_orchestrator_logs_processed')
    assert 'made from Smart Orchestrator Exports Merged.zip' in describe_app_event(event['action'], json.loads(event['details']))


def test_exports_of_another_campaign_say_what_they_have_and_a_zip_without_exports_is_refused(client, tmp_path, monkeypatch):
    login(client)
    other = {'LTE_DL.csv': lte_dl('elsewhere.mf'), 'Sessions.csv': sessions()}
    export = upload(client, export_zip(tmp_path / 'Other.zip', other))
    wrong = upload(client, export_zip(tmp_path / 'Wrong.zip', {'notes.csv': pd.DataFrame({'a': [1]})}))
    cdr_id = data_cdr(tmp_path)
    run_inline(monkeypatch)
    client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)], 'profile_id': f'exports:{export["id"]}'})
    failed = core.repository.get_dataset(export['id'])
    assert failed['status'] == 'failed'
    assert 'None of the 2 log files of the CDRs (such as f1.mf) is in the exports Other.zip (they have 2 log files of 2026-05-12 – 2026-06-02)' in failed['last_error']
    wrong = core.repository.get_dataset(wrong['id'])
    assert wrong['status'] == 'failed' and 'not Smart Orchestrator Exports' in (wrong['last_error'] or '')


def test_the_parquet_files_of_deleted_exports_are_removed(client, tmp_path, monkeypatch):
    login(client)
    export = upload(client, export_zip(tmp_path / 'Merged.zip'))
    folder = exports.folder_of(export['stored_path'])
    assert folder.is_dir()
    client.post(f'/datasets-analysis/delete/{export["id"]}', follow_redirects=False)
    exports.forget_datasets(core.repository, core.active_workspace.input_dir)
    assert not folder.exists()


_ = pytest


def test_uploaded_exports_enrich_on_their_own_the_data_cdrs_whose_log_files_they_have(client, tmp_path):
    login(client)
    cdr_id = data_cdr(tmp_path)
    other = data_cdr(tmp_path, 'cdr-other.csv')
    core.repository.replace_dataset_rows(other, pd.DataFrame({
        'JOIN_ID': ['K1'], 'Operator': ['EE'], 'File_Name': ['elsewhere.mf'], 'Test_Name': ['FDTT http DL MT'],
        'Test_End_Time': ['1.1.2026 10:00:00.000']}))
    export = upload(client, export_zip(tmp_path / 'Upload.zip'))
    wait_for_background_dataset_work()
    # Found in the CDRs themselves (not in the name of the ZIP): only the CDR with its log files, enriched on its own.
    summary = exports.dataset_summary(dict(core.repository.get_dataset(export['id'])))
    assert [(item['id'], item['log_files'], item['cdr_log_files']) for item in summary['cdrs']] == [(cdr_id, 1, 2)]
    import time
    for _ in range(300):
        made = core.repository.get_dataset(export['id'])
        if made['status'] not in ('queued', 'processing'):
            break
        time.sleep(0.1)
    # The seconds are kept in the exports themselves: one row in Workspace.
    assert summary['enrichment_id'] == export['id'] and made['status'] == 'ready', made['last_error']
    assert not [row for row in core.repository.list_datasets() if row['dataset_kind'] == logs.KIND]
    assert json.loads(made['summary_json'])['so']['cdr_ids'] == [cdr_id]
    assert json.loads(made['summary_json'])['so_exports']['cdrs'][0]['id'] == cdr_id
    requested = logged('smart_orchestrator_logs_requested')[0]
    assert requested['automatic'] is True and requested['cdr_ids'] == [cdr_id]
    event = next(row for row in core.repository.list_logs() if row['action'] == 'smart_orchestrator_exports_matched')
    assert 'cdr-data.csv (1 log files)' in describe_app_event(event['action'], json.loads(event['details']))
    page = client.get('/workspace').text
    assert 'Enriches cdr-data.csv (1 of 2 log files)' in page and '3 seconds · 1 of' in page
