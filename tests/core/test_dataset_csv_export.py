"""Every row and column of a dataset as CSV, from its preview."""
from __future__ import annotations

import io
import json

import pandas as pd

import src.DriveTestAnalyzer as core
from tests.smart_orchestrator.test_cdr_fields import copied_data_cdr
from tests.smart_orchestrator.test_enrichment import data_cdr, logged, login, run_inline
from tests.smart_orchestrator.test_exports import export_zip, upload


def test_a_cdr_in_its_copy_is_exported_whole_in_batches(client, tmp_path, monkeypatch):
    login(client)
    cdr_id = copied_data_cdr(tmp_path)
    monkeypatch.setattr(core, 'CSV_EXPORT_BATCH_ROWS', 3)
    response = client.get(f'/workspace/preview/{cdr_id}/export.csv')
    assert response.status_code == 200 and response.headers['content-type'].startswith('text/csv')
    assert "filename*=utf-8''data.csv" in response.headers['content-disposition']
    frame = pd.read_csv(io.StringIO(response.text))
    assert frame['JOIN_ID'].tolist() == ['J1', 'J1', 'J2', 'J3'] and 'Campaign' in frame.columns
    event = logged('dataset_exported_csv')[0]
    assert (event['dataset_id'], event['rows']) == (cdr_id, 4)


def test_a_dataset_in_sqlite_is_exported_whole(client, tmp_path):
    login(client)
    cdr_id = data_cdr(tmp_path)
    frame = pd.read_csv(io.StringIO(client.get(f'/workspace/preview/{cdr_id}/export.csv').text))
    assert frame['JOIN_ID'].tolist() == ['J1', 'J2'] and 'Test_End_Time' in frame.columns


def test_smart_orchestrator_exports_export_their_seconds_or_the_file_chosen(client, tmp_path, monkeypatch):
    login(client)
    export = upload(client, export_zip(tmp_path / 'Merged.zip'))
    cdr_id = data_cdr(tmp_path)
    run_inline(monkeypatch)
    client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)], 'profile_id': f'exports:{export["id"]}'})
    preview = client.get(f'/workspace/preview/{export["id"]}').text
    assert f'href="/workspace/preview/{export["id"]}/export.csv?source_sheet=Seconds"' in preview and 'Export CSV' in preview
    seconds = pd.read_csv(io.StringIO(client.get(f'/workspace/preview/{export["id"]}/export.csv').text))
    assert len(seconds) == 3 and 'SO_LTE_NetPDSCHThroughputKbps_01' in seconds.columns
    sessions = client.get(f'/workspace/preview/{export["id"]}/export.csv?source_sheet=Sessions')
    assert 'Merged%20-%20Sessions.csv' in sessions.headers['content-disposition']
    assert len(pd.read_csv(io.StringIO(sessions.text))) == 2
    assert json.loads(core.repository.list_logs()[0]['details'])['source_file'] == 'Sessions'
