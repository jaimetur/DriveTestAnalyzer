"""Enrich with Smart Orchestrator: a dataset of Smart Orchestrator Logs for the Data CDRs chosen."""
from __future__ import annotations

import json

import duckdb
import pandas as pd

import src.DriveTestAnalyzer as core
from src.modules.core.app_event_details import describe_app_event
from src.modules.smart_orchestrator import logs, pipeline, settings

FORM = {'name': 'VF3 UK', 'host': '10.1.1.45', 'port': '1433', 'database': 'VFUK_DB_5', 'username': 'tool_reader',
        'password': 'secret', 'encrypt': 'mandatory', 'trust_server_certificate': 'true', 'login_timeout': '15',
        'query_timeout': '600'}


def login(client, username='super', password='super123'):
    client.cookies.clear()
    assert client.post('/login', data={'username': username, 'password': password}, follow_redirects=False).status_code == 303


def logged(action):
    return [json.loads(row['details']) for row in core.repository.list_logs() if row['action'] == action]


def data_cdr(tmp_path, name='cdr-data.csv'):
    source = tmp_path / name
    source.write_text('JOIN_ID\n', encoding='utf-8')
    dataset_id, _ = core.repository.add_dataset(name, str(source), 'super')
    core.repository.replace_dataset_rows(dataset_id, pd.DataFrame({
        'JOIN_ID': ['J1', 'J2'], 'Operator': ['EE', 'EE'], 'File_Name': ['f1.mf', 'f2.mf'],
        'Test_Name': ['FDTT http DL MT', 'FDTT UDP UL ST'],
        'Test_End_Time': ['12.5.2026 10:21:45.400', '12.5.2026 11:00:10.100'],
    }))
    core.repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind='data', nr_mode='NSA',
                                           campaign='2026-Q2')
    return dataset_id


def fake_extraction(_settings, files, *, progress, should_stop):
    progress('LTE_DL', 0.0)
    rows = []
    for second in range(3):
        for sample in range(5):
            rows.append({'Time': f'2026-05-12 10:21:4{second}.{sample * 2}00', 'Date': '2026-05-12',
                         'Device_Name': 'BM2 EE UK Data', 'Service': 'Capacity DL', 'Carrier_Index_Id': sample % 2,
                         'File_Name': 'f1.mf', 'Latitude': 51.5, 'Longitude': -0.1, 'Operator': 'EE',
                         'Raw_Session_Id': 4294967300, 'Raw_Test_Id': 4294967299, 'PCI_LTE': 44,
                         'NetPDSCHThroughput': 1000.0 * (sample + 1)})
    sessions = pd.DataFrame([{'Operator': 'EE', 'File_Name': 'f1.mf', 'Raw_Session_Id': 4294967300,
                              'Raw_Test_Id': 4294967299, 'Model': 'SM-S928B', 'End_Time': '2026-05-12 10:21:45.050',
                              'Device_Name': 'BM2 EE UK Data'}])
    assert files == ['f1.mf', 'f2.mf']
    return pipeline.Extraction(sources={'LTE_DL': pd.DataFrame(rows)}, sessions=sessions, rows={'LTE_DL': len(rows)})


def run_inline(monkeypatch):
    monkeypatch.setattr(core, '_submit_workspace_job', lambda _repository, callback, *args, **_kwargs: callback(*args))


def test_enrich_with_smart_orchestrator_keeps_each_second_of_the_cdr_tests_with_its_join_id(client, tmp_path, monkeypatch):
    login(client)
    client.post('/workspace-config/smart-orchestrator', data=FORM)
    cdr_id = data_cdr(tmp_path)
    run_inline(monkeypatch)
    monkeypatch.setattr(pipeline, 'extract', fake_extraction)
    page = client.get('/workspace').text
    assert 'id="smart-orchestrator-logs"' in page and 'Enrich with Smart Orchestrator' in page and 'cdr-data.csv' in page
    # The Data CDRs are offered by campaign, each campaign with a box that chooses all its CDRs.
    assert '<strong>2026-Q2</strong><small>1 CDR</small>' in page and f'name="cdr_ids" value="{cdr_id}"' in page
    started = client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)]}, follow_redirects=False)
    assert started.status_code == 303 and 'workspace_notice=' in started.headers['location']
    dataset = next(row for row in core.repository.list_datasets() if row['dataset_kind'] == logs.KIND)
    assert dataset['status'] == 'ready', dataset['last_error']
    assert dataset['file_name'] == 'Smart Orchestrator Logs · 2026-Q2 · VFUK_DB_5' and dataset['row_count'] == 3
    with duckdb.connect() as duck:
        rows = duck.execute(f"SELECT * FROM read_parquet('{dataset['stored_path']}') ORDER BY SO_Time").df()
    assert rows['JOIN_ID'].tolist() == ['J1', 'J1', 'J1'] and set(rows['SO_Direction']) == {'DL'}
    assert rows['SO_Model'].iloc[0] == 'SM-S928B' and 'Operator' not in rows.columns
    # Carrier 0 of each second: samples 1, 3 and 5 of 5 (1000, 3000 and 5000 kbps).
    assert rows['SO_LTE_NetPDSCHThroughputKbps_01'].tolist() == [3000.0] * 3
    summary = core.serialize_dataset_row(core.repository.get_dataset(int(dataset['id'])))
    assert summary['input_kind_label'] == 'Smart Orchestrator Logs' and not summary['can_reprocess']
    assert summary['so']['cdr_tests'] == 2 and summary['so']['cdr_tests_enriched'] == 1 and summary['so']['connection'] == 'VF3 UK'
    # Its rows are shown from its Parquet source, and the App Events say what was made.
    preview = client.get(f"/workspace/preview/{dataset['id']}")
    assert preview.status_code == 200 and 'SO_LTE_NetPDSCHThroughputKbps_01' in preview.text
    event = next(row for row in core.repository.list_logs() if row['action'] == 'smart_orchestrator_logs_processed')
    assert 'made from VF3 UK · VFUK_DB_5: 3 seconds of 1 of 2 CDR tests' in describe_app_event(event['action'], json.loads(event['details']))
    assert logged('smart_orchestrator_logs_requested')[0]['cdrs'] == ['cdr-data.csv']


def test_an_enrichment_that_fails_or_is_stopped_says_why_and_a_restart_does_not_resume_it(client, tmp_path, monkeypatch):
    login(client)
    client.post('/workspace-config/smart-orchestrator', data=FORM)
    cdr_id = data_cdr(tmp_path)
    run_inline(monkeypatch)

    def unreachable(*_args, **_kwargs):
        raise TimeoutError('No answer from 10.1.1.45:1433')

    monkeypatch.setattr(pipeline, 'extract', unreachable)
    client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)], 'dataset_name': 'First try'})
    failed = next(row for row in core.repository.list_datasets() if row['file_name'] == 'First try')
    assert failed['status'] == 'failed' and 'No answer from 10.1.1.45:1433' in failed['last_error']
    assert logged('smart_orchestrator_logs_failed')[0]['error'] == 'No answer from 10.1.1.45:1433'

    def stop_at_once(_settings, _files, *, progress, should_stop):
        core.request_stop(int(next(row['id'] for row in core.repository.list_datasets() if row['file_name'] == 'Second try')))
        progress('LTE_DL', 0.1)

    # None of the log files of the CDRs in the database: it fails saying what the database holds.
    monkeypatch.setattr(pipeline, 'extract', lambda _settings, files, **_kwargs: pipeline.Extraction(rows={'LTE_DL': 0, 'sessions': 0}))
    monkeypatch.setattr(logs, 'coverage', lambda _settings: {'text': 'capacity tests from 2026-05-11 to 2026-06-20 in 120 log files',
                                                             'files': 120, 'databases': ['VFUK_DB_6']})
    client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)], 'dataset_name': 'Other campaign'})
    empty = next(row for row in core.repository.list_datasets() if row['file_name'] == 'Other campaign')
    assert empty['status'] == 'failed' and 'None of the 2 log files of the CDRs (such as f1.mf) is in VFUK_DB_5' in empty['last_error']
    assert 'from 2026-05-11 to 2026-06-20' in empty['last_error'] and 'VFUK_DB_6' in empty['last_error']

    monkeypatch.setattr(pipeline, 'extract', stop_at_once)
    client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)], 'dataset_name': 'Second try'})
    stopped = next(row for row in core.repository.list_datasets() if row['file_name'] == 'Second try')
    assert stopped['status'] == 'stopped' and logged('smart_orchestrator_logs_stopped')
    # One left processing by a restart fails with what to do, instead of being processed as a CDR.
    core.repository.update_dataset_profile(int(stopped['id']), status='processing')
    core.resume_interrupted_dataset_processing(core.active_workspace)
    assert core.repository.get_dataset(int(stopped['id']))['last_error'] == logs.INTERRUPTED


def test_enrich_needs_ready_data_cdrs_a_usable_connection_and_an_admin(client, tmp_path, monkeypatch):
    login(client)
    cdr_id = data_cdr(tmp_path)
    run_inline(monkeypatch)
    refused = client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)]}, follow_redirects=False)
    assert 'Add+a+connection' in refused.headers['location']
    client.post('/workspace-config/smart-orchestrator', data=FORM)
    refused = client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': ['999']}, follow_redirects=False)
    assert 'Choose+one+or+more+ready+Data+CDRs' in refused.headers['location']
    assert not [row for row in core.repository.list_datasets() if row['dataset_kind'] == logs.KIND]
    core.repository.create_user('editor', 'editor123', 'user-editor')
    user_id = next(int(row['id']) for row in core.repository.list_users() if row['username'] == 'editor')
    core.repository.set_user_workspace_access(user_id, [core.active_workspace.id])
    login(client, 'editor', 'editor123')
    assert client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)]},
                       follow_redirects=False).status_code == 403
    assert settings.profiles(core.repository, core.application_config_dir)


def test_the_enrichment_is_read_by_a_worker_process_that_takes_the_connection_from_the_workspace(client, tmp_path, monkeypatch):
    """Read in a worker process (a job worker of the durable queue), never in the web process: the job names the
    workspace, the dataset and the connection chosen, never the host nor the password, which the worker reads itself."""
    import src.task_worker as task_worker

    login(client)
    client.post('/workspace-config/smart-orchestrator', data=FORM)
    cdr_id = data_cdr(tmp_path)
    run_inline(monkeypatch)
    monkeypatch.setattr(pipeline, 'extract', fake_extraction)
    jobs = []

    def in_worker(_repository, task, payload, **options):
        jobs.append((task, json.dumps(payload), options))
        return task_worker.TASKS[task](json.loads(json.dumps(payload)))

    monkeypatch.setattr(core, 'task_workers_enabled', lambda: True)
    monkeypatch.setattr(core, '_run_in_task_worker', in_worker)
    client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)]})
    dataset = next(row for row in core.repository.list_datasets() if row['dataset_kind'] == logs.KIND)
    assert dataset['status'] == 'ready', dataset['last_error']
    [(task, payload, options)] = jobs
    assert task == 'smart_orchestrator.enrich' and options['should_stop'] and not options['log_failure']
    assert json.loads(payload)['cdr_ids'] == [cdr_id] and 'secret' not in payload and '10.1.1.45' not in payload
    event = logged('smart_orchestrator_logs_processed')[0]
    assert event['connection'] == 'VF3 UK' and event['database'] == 'VFUK_DB_5' and event['cdr_tests'] == 2

    # Failed in its worker: the message for the user, and where for App Events.
    def failed(*_args, **_kwargs):
        raise core.TaskFailed('No answer from 10.1.1.45:1433', 'TimeoutError', 'Traceback … pipeline.py line 80')

    monkeypatch.setattr(core, '_run_in_task_worker', failed)
    client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)], 'dataset_name': 'Worker failed'})
    failed_row = next(row for row in core.repository.list_datasets() if row['file_name'] == 'Worker failed')
    assert failed_row['status'] == 'failed' and 'No answer from 10.1.1.45:1433' in failed_row['last_error']
    assert logged('smart_orchestrator_logs_failed')[0]['error_type'] == 'TimeoutError'

    # Asked to stop, its worker is ended.
    def stopped(*_args, **_kwargs):
        raise core.TaskStopped('stopped')

    monkeypatch.setattr(core, '_run_in_task_worker', stopped)
    client.post('/workspace/smart-orchestrator/enrich', data={'cdr_ids': [str(cdr_id)], 'dataset_name': 'Worker stopped'})
    assert next(row for row in core.repository.list_datasets() if row['file_name'] == 'Worker stopped')['status'] == 'stopped'
