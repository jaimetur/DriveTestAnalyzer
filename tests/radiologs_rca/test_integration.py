"""RadioLogs RCA in DT-Analyzer: Admin → RadioLogs RCA (admins only), Workspace Config → RadioLogs RCA, and the import of a run."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import src.DriveTestAnalyzer as core
from src.modules.radiologs_rca_integration import importer, settings

SUMMARY = ['Log_Day', 'Run_Folder', 'Campaign', 'JoinID', 'UE', 'RCA_Category', 'RCA_Subcategory', 'Final_RCA_Category',
           'Final_RCA_Subcategory', 'RCA_Evidence']
LAYER3 = ['Log_Day', 'Run_Folder', 'Campaign', 'Operator', 'Session_Type', 'JoinID', 'UE', 'SourceTable', 'EventFullDate',
          'Latitude', 'Longitude']


def login(client, username='super', password='super123'):
    client.cookies.clear()
    assert client.post('/login', data={'username': username, 'password': password}, follow_redirects=False).status_code == 303


def workspace_form(**values):
    form = {'mode': 'local', 'campaigns': 'UK_Q4_NSA_2026', 'rca': 'true', 'layer3': 'true', 'remote_host': '',
            'remote_port': '1433', 'remote_database': 'DT_RCA', 'remote_username': 'dt-analyzer', 'remote_encrypt': 'mandatory',
            'remote_login_timeout': '15', 'download_enabled': 'true', 'download_protocol': 'ftp_then_sftp',
            'download_host': 'logs.example.net', 'download_username': 'rca', 'download_ftp_port': '21',
            'download_sftp_port': '22', 'download_remote_base': '/CDR', 'download_delete_logs': 'true',
            'download_only_failed': 'true', 'schedule_max_days_back': '60', 'schedule_mode': 'manual',
            'schedule_nightly_at': '02:00', 'schedule_settle_minutes': '10', 'schedule_reprocess_on_change': 'true'}
    form.update(values)
    return form


def write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def make_run(output: Path, run_id: str, day: str, campaign: str, join_ids: list[str]) -> None:
    merged = output / 'runs' / run_id / 'merged'
    write_csv(merged / 'RCA_Summary.csv', SUMMARY, [
        [day, day, campaign, join_id, ue, 'Poor Coverage LTE', 'Low RSRP', 'Poor Coverage LTE', 'Low RSRP', f'RSRP -118 ({ue})']
        for join_id in join_ids for ue in ('A', 'B')])
    write_csv(merged / 'Consolidated_Dataset.csv', LAYER3, [
        [day, day, campaign, 'VF', 'Voice', join_id, 'A', 'LTE_RRC', f'{day} 10:00:0{index}.000', '51.5', '-0.1']
        for index, join_id in enumerate(join_ids)])
    (output / 'runs' / run_id / 'run.json').write_text(json.dumps({
        'run_id': run_id, 'status': 'complete', 'days': [day], 'campaigns': [campaign],
        'files': {'RCA_Summary.csv': 2 * len(join_ids), 'Consolidated_Dataset.csv': len(join_ids)}}), encoding='utf-8')


def test_radiologs_rca_is_set_per_workspace_by_admins_only_and_keeps_its_passwords(client):
    login(client)
    page = client.get('/workspace-config').text
    assert 'id="radiologs-rca"' in page and 'action="/workspace-config/radiologs-rca/save"' in page
    # A new workspace: off, nothing preconfigured, 60 days back.
    assert settings.workspace_settings(core.repository)['mode'] == 'off'
    assert settings.workspace_settings(core.repository)['schedule']['max_days_back'] == 60
    saved = client.post('/workspace-config/radiologs-rca/save', data=workspace_form(download_password='secret-pass-1'),
                        follow_redirects=False)
    assert saved.status_code == 303 and saved.headers['location'].endswith('#radiologs-rca')
    stored = settings.workspace_stored(core.repository)
    assert stored['mode'] == 'local' and stored['download']['host'] == 'logs.example.net'
    assert 'secret-pass-1' not in json.dumps(stored)
    assert settings.workspace_password(core.repository, core.application_config_dir, 'download') == 'secret-pass-1'
    page = client.get('/workspace-config').text
    assert 'secret-pass-1' not in page and 'Saved · leave empty to keep it' in page
    # An empty password keeps the saved one.
    client.post('/workspace-config/radiologs-rca/save', data=workspace_form(download_host='other.example.net'))
    assert settings.workspace_password(core.repository, core.application_config_dir, 'download') == 'secret-pass-1'
    assert 'radiologs_rca_error' in client.post('/workspace-config/radiologs-rca/save', data=workspace_form(mode='remote'),
                                           follow_redirects=False).headers['location']
    # The RCA rules of the workspace.
    rules = client.post('/workspace-config/radiologs-rca/rules',
                        data={'rule__LTE__RSRP_Low_dBm': '-108', 'rule__LTE__Aggregation_Window_s': '5'}, follow_redirects=False)
    assert rules.status_code == 303
    from src.modules.radiologs_rca_integration import local_runner
    assert local_runner.rules_config(core.repository, core.application_config_dir)['LTE']['RSRP_Low_dBm']['value'] == -108
    # The check interval is the workspace's too; Admin has no RadioLogs RCA panel.
    client.post('/workspace-config/radiologs-rca/save', data=workspace_form(poll_minutes='20'))
    assert settings.workspace_settings(core.repository)['poll_minutes'] == 20
    page = client.get('/admin').text
    assert 'id="radiologs-rca"' not in page and '/admin/radiologs-rca' not in page and 'section-radiologs-rca' not in page
    # Not for other roles: no card and no menu entry.
    core.repository.create_user('editor', 'editor123', 'user-editor')
    user_id = next(int(row['id']) for row in core.repository.list_users() if row['username'] == 'editor')
    core.repository.set_user_workspace_access(user_id, [core.active_workspace.id])
    login(client, 'editor', 'editor123')
    assert client.get('/admin').status_code == 403
    assert client.post('/workspace-config/radiologs-rca/save', data=workspace_form(), follow_redirects=False).status_code == 403
    assert client.post('/workspace-config/radiologs-rca/run', follow_redirects=False).status_code == 403
    page = client.get('/workspace-config').text
    assert 'id="radiologs-rca"' not in page and "'RadioLogs RCA'" not in page


def test_the_settings_of_the_server_move_to_the_workspace_that_imported_its_runs(client, tmp_path):
    login(client)
    root = tmp_path / 'radiologs-rca'
    (root / 'work').mkdir(parents=True)
    (root / 'work' / 'radiologs_rca_state.sqlite').write_text('', encoding='utf-8')
    core.repository.set_application_state(settings.STATE_KEY, json.dumps({
        'mode': 'local', 'poll_minutes': 15, 'folders': {'root': str(root)},
        'download': {'host': 'logs.example.net', 'username': 'rca', 'password': 'token'},
        'schedule': {'mode': 'watch', 'max_days_back': 30}}))
    core.repository.set_workspace_state(settings.WORKSPACE_STATE_KEY, json.dumps(
        {'enabled': True, 'campaigns': ['UK_Q4_NSA_2026'], 'rca': True, 'layer3': True}))
    core.RADIOLOGS_RCA_MIGRATION['done'] = False
    core.radiologs_rca_migrate()
    moved = settings.workspace_stored(core.repository)
    assert moved['mode'] == 'local' and moved['download']['host'] == 'logs.example.net'
    assert moved['schedule']['max_days_back'] == 60 and moved['campaigns'] == ['UK_Q4_NSA_2026']
    assert settings.stored(core.repository)['version'] == settings.STATE_VERSION
    assert (root / core.active_workspace.id / 'work' / 'radiologs_rca_state.sqlite').is_file() and not (root / 'work').exists()
    # Each workspace keeps its own passwords: the download password of the package is saved in it, not read at each run.
    assert settings.adopt_package_password(core.repository, core.application_config_dir, {'host': 'logs.example.net', 'password': 'pkg-secret'}) is False  # had one
    stored = json.loads(core.repository.get_workspace_state(settings.WORKSPACE_STATE_KEY))
    stored['download']['password'] = ''
    core.repository.set_workspace_state(settings.WORKSPACE_STATE_KEY, json.dumps(stored))
    assert settings.adopt_package_password(core.repository, core.application_config_dir, {'host': 'other.example.net', 'password': 'pkg-secret'}) is False
    assert settings.adopt_package_password(core.repository, core.application_config_dir, {'host': 'logs.example.net', 'password': 'pkg-secret'}) is True
    assert settings.workspace_password(core.repository, core.application_config_dir, 'download') == 'pkg-secret'
    assert 'pkg-secret' not in core.repository.get_workspace_state(settings.WORKSPACE_STATE_KEY)
    assert core.radiologs_rca_download_password(core.repository, settings.workspace_settings(core.repository)) == 'pkg-secret'
    # Once only.
    core.RADIOLOGS_RCA_MIGRATION['done'] = False
    core.radiologs_rca_migrate()
    assert settings.workspace_stored(core.repository)['mode'] == 'local'


def test_a_run_of_this_server_is_imported_into_its_workspace(client, tmp_path):
    login(client)
    root = tmp_path / 'radiologs-rca'
    # The folder of RadioLogs RCA of the server (no page: the data folder by default).
    core.repository.set_application_state(settings.STATE_KEY, json.dumps({'version': settings.STATE_VERSION, 'folders': {'root': str(root)}}))
    workspace = core.active_workspace
    output = root / workspace.id / 'OUTPUT'
    make_run(output, '20261119-021400', '2026-11-18', 'UK_Q4_NSA_2026', ['0xAA01', '0xAA02'])
    make_run(output, '20261119-031400', '2026-11-18', 'DE_Q4_2026', ['0xBB01'])
    # Off: nothing imported.
    assert core.import_radiologs_rca_runs() == {}
    saved = client.post('/workspace-config/radiologs-rca/save', data=workspace_form(), follow_redirects=False)
    assert saved.status_code == 303
    # Saving asks the RadioLogs RCA loop to import too: whichever imports first, each run is imported once.
    assert core.import_radiologs_rca_runs({workspace.id}) in ({workspace.id: 2}, {})
    with core.repository.connection() as connection:
        join_ids = {row[0] for row in connection.execute('SELECT original_join_id FROM nq_rca_results')}
    assert join_ids == {'0xAA01', '0xAA02'}
    delivery = Path(workspace.input_dir) / importer.LAYER3_DELIVERY
    with delivery.open(encoding='utf-8') as handle:
        assert {row['JoinID'] for row in csv.DictReader(handle)} == {'0xAA01', '0xAA02'}
    datasets = [row for row in core.repository.list_datasets() if row['file_name'] == importer.LAYER3_DELIVERY]
    assert datasets and datasets[0]['dataset_kind'] == 'l3_dt_logs'
    runs = settings.imported_runs(core.repository)
    assert [run['run_id'] for run in runs] == ['20261119-031400', '20261119-021400']
    assert runs[0]['status'] == 'nothing for this workspace' and runs[1]['rca_rows'] == 2
    # Imported once.
    assert core.import_radiologs_rca_runs({workspace.id}) == {}
    page = client.get('/workspace-config').text
    assert '20261119-021400' in page and 'value="UK_Q4_NSA_2026"' in page


def test_a_day_imported_again_replaces_its_layer3_rows(tmp_path):
    delivery = tmp_path / 'delivery.csv'
    first = tmp_path / 'first.csv'
    write_csv(first, LAYER3, [['2026-11-18', 'r', 'UK', 'VF', 'Voice', '0x1', 'A', 'T', '2026-11-18 10:00', '1', '2'],
                              ['2026-11-19', 'r', 'UK', 'VF', 'Voice', '0x2', 'A', 'T', '2026-11-19 10:00', '1', '2']])
    assert importer.merge_layer3_delivery(delivery, first) == 2
    again = tmp_path / 'again.csv'
    write_csv(again, LAYER3, [['2026-11-18', 'r2', 'UK', 'VF', 'Voice', '0x3', 'A', 'T', '2026-11-18 11:00', '1', '2'],
                              ['2026-11-18', 'r2', 'DE', 'VF', 'Voice', '0x4', 'A', 'T', '2026-11-18 11:00', '1', '2']])
    assert importer.merge_layer3_delivery(delivery, again) == 3
    with delivery.open(encoding='utf-8') as handle:
        rows = {(row['Campaign'], row['Log_Day'], row['JoinID']) for row in csv.DictReader(handle)}
    assert rows == {('UK', '2026-11-19', '0x2'), ('UK', '2026-11-18', '0x3'), ('DE', '2026-11-18', '0x4')}


def add_voice_cdr(tmp_path, name, stage, rows):
    from src.modules.core.repository import local_now_iso
    import pandas as pd

    frame = pd.DataFrame(rows)
    source = tmp_path / name
    source.write_text('test source', encoding='utf-8')
    dataset_id, _created = core.repository.add_dataset(name, str(source), 'super')
    core.repository.replace_dataset_rows(dataset_id, frame)
    core.repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind='voice', nr_mode='NSA',
                                           cdr_stage=stage, row_count=len(frame), column_count=len(frame.columns),
                                           processed_at=local_now_iso())
    return dataset_id


def voice_row(join_id, status, campaign='UK_Q4_NSA_2026', category='RF'):
    return {'Call_Status': status, 'JOIN_ID': join_id, 'Session_Type': 'Voice', 'Operator': 'Vodafone UK',
            'Campaign': campaign, 'File_Name_A': '2026-11-18-10-00-00-0000-0001-A.mf', 'File_Name_B': '2026-11-18-10-00-00-0000-0001-B.mf',
            'Call_Start_Time': '2026-11-18 10:00:05', 'Call_End_Time': '2026-11-18 10:01:05', 'IMSI_A': '234150000000001',
            'IMSI_B': '234150000000002', 'Failure_Phase': 'Setup', 'Failure_Category': category, 'Failure_Subcategory': 'x',
            'City': 'Leeds'}


def test_the_pipeline_of_this_server_takes_the_failed_calls_of_the_cdrs_of_the_tool(client, tmp_path):
    from src.modules.radiologs_rca_integration import cdr_export

    login(client)
    add_voice_cdr(tmp_path, 'UK Daily Voice CDR 20261118.xlsx', 'daily',
                  [voice_row('0x1', 'Failed', category='daily'), voice_row('0x2', 'Completed'), voice_row('0x3', 'Dropped')])
    add_voice_cdr(tmp_path, 'UK Final Voice CDR 20261118.xlsx', 'final',
                  [voice_row('0x1', 'Failed', category='final'), voice_row('0x4', 'Failed', campaign='OTHER')])
    folder = tmp_path / 'CDR'
    counts = cdr_export.export(folder, [(core.repository, ['UK_Q4_NSA_2026'])])
    with (folder / cdr_export.VOICE_FILE).open(encoding='utf-8') as handle:
        rows = {row['JOIN_ID']: row for row in csv.DictReader(handle)}
    # Only failed or dropped calls of the chosen campaign, a JOIN_ID once, from its Final CDR; original column names.
    assert counts['voice'] == len(rows) and '0x2' not in rows and '0x4' not in rows
    assert rows['0x1']['Failure_Category'] == 'final' and 'File_Name_A' in rows['0x1'] and 'City' not in rows['0x1']
    assert not (folder / cdr_export.DATA_FILE).exists()
    # Written again only when its rows change.
    before = (folder / cdr_export.VOICE_FILE).stat().st_mtime_ns
    cdr_export.export(folder, [(core.repository, ['UK_Q4_NSA_2026'])])
    assert (folder / cdr_export.VOICE_FILE).stat().st_mtime_ns == before


def test_the_cdrs_are_read_again_only_when_they_changed(client, tmp_path, monkeypatch):
    from src.modules.radiologs_rca_integration import cdr_export

    login(client)
    add_voice_cdr(tmp_path, 'UK Final Voice CDR 20261118.xlsx', 'final', [voice_row('0x1', 'Failed')])
    reads = []
    read = cdr_export.failed_calls
    monkeypatch.setattr(cdr_export, 'failed_calls', lambda *args: reads.append(1) or read(*args))
    export = lambda campaigns=('UK_Q4_NSA_2026',): cdr_export.export_when_changed(
        tmp_path / 'CDR', tmp_path / 'work', core.repository, campaigns)
    assert export() == {'voice': 1, 'data': 0} and export() == {'voice': 1, 'data': 0} and len(reads) == 1
    # Other campaigns, a file that is gone, another CDR: read again.
    export(())
    (tmp_path / 'CDR' / cdr_export.VOICE_FILE).unlink()
    export(())
    assert len(reads) == 3 and (tmp_path / 'CDR' / cdr_export.VOICE_FILE).is_file()
    add_voice_cdr(tmp_path, 'UK Final Voice CDR 20261119.xlsx', 'final', [voice_row('0x2', 'Dropped')])
    assert export(())['voice'] == 2 and len(reads) == 4


def test_the_checks_are_counted_from_midnight_and_a_missed_one_is_made_up_for(client, monkeypatch):
    from datetime import datetime

    at = lambda text: datetime.fromisoformat(f'2026-12-16T{text}')
    every_six_hours = settings._merge(settings.WORKSPACE_DEFAULTS, {'mode': 'local'})
    assert every_six_hours['poll_minutes'] == 360
    assert [settings.check_before(every_six_hours, at(text)).hour for text in ('00:00', '05:59', '06:00', '13:10', '23:59')] \
        == [0, 0, 6, 12, 18]
    assert settings.check_due(every_six_hours, '', at('03:00'))
    assert not settings.check_due(every_six_hours, '2026-12-16T00:00:20', at('05:59'))
    assert settings.check_due(every_six_hours, '2026-12-16T00:00:20', at('06:00'))
    # The server was stopped at 06:00.
    assert settings.check_due(every_six_hours, '2026-12-16T00:00:20', at('07:30'))
    # Once a day: at its time too, between two checks.
    nightly = settings._merge(every_six_hours, {'schedule': {'mode': 'nightly', 'nightly_at': '02:00'}})
    assert settings.check_due(nightly, '2026-12-16T00:00:20', at('02:00'))
    assert not settings.check_due(nightly, '2026-12-16T02:00:10', at('05:00'))

    login(client)
    client.post('/workspace-config/radiologs-rca/save', data=workspace_form(poll_minutes='360'))
    cycles = []
    monkeypatch.setattr(core, 'radiologs_rca_cycle', lambda due_ids: cycles.append(due_ids))
    # A check cut by a deployment is made again; one that ended, at the next time.
    monkeypatch.setitem(core.RADIOLOGS_RCA_STATE, 'drain_until', core.time_module.time() + 600)
    core.radiologs_rca_due_checks(at('06:00'))
    monkeypatch.setitem(core.RADIOLOGS_RCA_STATE, 'drain_until', 0)
    assert core.radiologs_rca_due_checks(at('06:10')) and not core.radiologs_rca_due_checks(at('11:59'))
    assert core.radiologs_rca_due_checks(at('12:00')) and len(cycles) == 3


def test_each_day_is_an_automatic_job_also_after_run_now(client, monkeypatch):
    login(client)
    client.post('/workspace-config/radiologs-rca/save', data=workspace_form())
    days, counted = [True, True, False], []
    monkeypatch.setattr(core, 'radiologs_rca_export_cdrs', lambda *args: None)
    monkeypatch.setattr(core, 'import_radiologs_rca_runs', lambda *args: None)
    monkeypatch.setattr(core, 'radiologs_rca_run_day', lambda *args: days.pop(0))
    monkeypatch.setattr(core.job_times.request_metrics, 'record', lambda *args, **values: counted.append((args[1], values['username'], values['automatic'])))
    core.radiologs_rca_cycle({core.current_workspace().id: 'run'})
    assert not days and counted == [('workspace/RadioLogs RCA', '', True)] * 2


def test_the_failed_days_are_tried_again_once_a_day():
    import sys
    from datetime import date, timedelta
    sys.path.insert(0, str(Path(core.__file__).resolve().parent / 'modules' / 'radiologs_rca' / 'radiologs_rca_runner'))
    import radiologs_rca_run

    day = (date.today() - timedelta(days=1)).isoformat()
    settings_ = {'schedule': {'max_days_back': 60, 'reprocess_on_change': True}}
    cdrs = {day: {'sig': 'a'}}
    known = {day: {'status': 'failed', 'cdr_sig': 'a', 'config_sig': 'c', 'updated_at': '2026-12-09T10:00:00'}}
    pending = lambda retry: radiologs_rca_run._pending_days(settings_, cdrs, {}, known, 'c', None, False, retry, {})
    assert pending(False) == []
    assert pending(True) == [day]
    # Failed before the first turn of the day: tried again; failed again after it: waits for the next day.
    assert pending('2026-12-09T11:00:00') == [day]
    assert pending('2026-12-09T09:00:00') == []


def test_the_imsi_kept_as_a_decimal_finds_its_log():
    import importlib.util
    import pandas as pd
    from datetime import datetime
    from src.modules.radiologs_rca_integration import cdr_export, local_runner

    frame = cdr_export._whole_imsis(pd.DataFrame({'IMSI': [234150000000002.0, None], 'IMSI_A': ['234150000000001.0', '234150000000010']}))
    assert list(frame['IMSI']) == ['234150000000002', ''] and list(frame['IMSI_A']) == ['234150000000001', '234150000000010']
    # The pipeline too: pandas reads the column as decimals when a session has no IMSI.
    folder = local_runner.package_logic()
    spec = importlib.util.spec_from_file_location('rca_pipeline_under_test', folder / 'radiologs_rca_cdr_pipeline.py')
    pipeline = importlib.util.module_from_spec(spec)
    import sys
    sys.path.insert(0, str(folder))
    try:
        spec.loader.exec_module(pipeline)
    finally:
        sys.path.remove(str(folder))
    start, end = datetime(2026, 11, 25, 10), datetime(2026, 11, 25, 11)
    index = {'234150000000002': [{'mf_basename': 'x-S.mf', 'sqc_path': 'a.sqc', 'sqz_name': 'a.sqz', 'data_start': start, 'data_end': end}]}
    sessions = pd.DataFrame({'JOIN_ID': ['0x1', '0x2'], 'IMSI': [234150000000002.0, None], 'Call_Status': ['Failed', 'Failed'],
                             'Call_Start_Time': [pd.Timestamp(start)] * 2, 'Call_End_Time': [pd.Timestamp(end)] * 2})
    matched, missing = pipeline.correlate_data_with_logs(sessions, index)
    assert list(matched['JOIN_ID']) == ['0x1'] and list(missing['JOIN_ID']) == ['0x2']


def test_the_imported_data_of_chosen_days_is_deleted_and_imported_again(client, tmp_path):
    login(client)
    root = tmp_path / 'radiologs-rca'
    core.repository.set_application_state(settings.STATE_KEY, json.dumps({'version': settings.STATE_VERSION, 'folders': {'root': str(root)}}))
    workspace = core.active_workspace
    output = root / workspace.id / 'OUTPUT'
    make_run(output, '20261119-021400', '2026-11-18', 'UK_Q4_NSA_2026', ['0xAA01', '0xAA02'])
    make_run(output, '20261120-021400', '2026-11-19', 'UK_Q4_NSA_2026', ['0xCC01'])
    client.post('/workspace-config/radiologs-rca/save', data=workspace_form(), follow_redirects=False)
    core.import_radiologs_rca_runs({workspace.id})
    delivery = Path(workspace.input_dir) / importer.LAYER3_DELIVERY

    def state():
        with core.repository.connection() as connection:
            results = {row[0] for row in connection.execute('SELECT original_join_id FROM nq_rca_results')}
        if delivery.is_file():
            with delivery.open(encoding='utf-8') as handle:
                layer3 = {row['JoinID'] for row in csv.DictReader(handle)}
        else:
            # (Its processing removes the delivery once it has run, with PostgreSQL in its queue: the store of every day
            # imported holds the same rows.)
            import duckdb
            store = importer.layer3_store(Path(workspace.input_dir)).as_posix().replace("'", "''")
            layer3 = {row[0] for row in duckdb.connect().execute(f"SELECT JoinID FROM read_parquet('{store}')").fetchall()}
        return results, layer3

    assert state() == ({'0xAA01', '0xAA02', '0xCC01'}, {'0xAA01', '0xAA02', '0xCC01'})
    # Nothing chosen: nothing done.
    assert 'radiologs_rca_error' in client.post('/workspace-config/radiologs-rca/days', data={'action': 'delete'}, follow_redirects=False).headers['location']
    deleted = client.post('/workspace-config/radiologs-rca/days', data={'action': 'delete', 'days': ['2026-11-18']}, follow_redirects=False)
    assert 'radiologs_rca_notice' in deleted.headers['location']
    assert state() == ({'0xCC01'}, {'0xCC01'})
    runs = {run['run_id']: run for run in settings.imported_runs(core.repository)}
    assert runs['20261119-021400']['status'] == 'deleted'
    # Not imported again by itself.
    assert core.import_radiologs_rca_runs({workspace.id}) == {}
    assert state() == ({'0xCC01'}, {'0xCC01'})
    again = client.post('/workspace-config/radiologs-rca/days', data={'action': 'again', 'days': ['2026-11-18']}, follow_redirects=False)
    assert 'radiologs_rca_notice' in again.headers['location']
    assert state() == ({'0xAA01', '0xAA02', '0xCC01'}, {'0xAA01', '0xAA02', '0xCC01'})
    assert {run['run_id']: run['status'] for run in settings.imported_runs(core.repository)}['20261119-021400'] == 'imported'
    # The block of the days, fetched again by the page to show the days processed and imported by themselves.
    block = client.get('/workspace-config/radiologs-rca/overview')
    assert block.status_code == 200 and 'data-rlrca-days-form' in block.text and '2026-11-18' in block.text
    assert 'data-rlrca-overview-host' in client.get('/workspace-config').text


def test_every_day_imported_stays_in_the_layer3_logs_although_their_processing_removes_the_delivery(tmp_path):
    def rows_of(day, join_id, campaign='UK'):
        path = tmp_path / f'{day}-{join_id}.csv'
        write_csv(path, LAYER3, [[day, 'r', campaign, 'VF', 'Voice', join_id, 'A', 'T', f'{day} 10:00', '1', '2']])
        return path

    delivery = tmp_path / importer.LAYER3_DELIVERY
    importer.merge_layer3_store(tmp_path, rows_of('2026-11-18', '0x1'))
    delivery.unlink()  # its processing splits it into one file per campaign and removes it
    importer.merge_layer3_store(tmp_path, rows_of('2026-11-19', '0x2'))
    delivery.unlink()
    assert importer.merge_layer3_store(tmp_path, rows_of('2026-11-18', '0x3')) == 2  # a day imported again replaces it
    with delivery.open(encoding='utf-8') as handle:
        assert {(row['Log_Day'], row['JoinID']) for row in csv.DictReader(handle)} == {('2026-11-19', '0x2'), ('2026-11-18', '0x3')}


def test_the_store_starts_from_the_layer3_logs_kept_so_far(tmp_path):
    import duckdb

    kept = tmp_path / 'RadioLogs RCA - Layer3 Logs - UK_Q4_NSA_2026.parquet'
    source = tmp_path / 'kept.csv'
    write_csv(source, LAYER3, [['2026-11-13', 'r', 'UK_Q4_NSA_2026', 'VF', 'Voice', '0x9', 'A', 'T', 'x', '1', '2']])
    duckdb.sql(f"COPY (SELECT * FROM read_csv('{source}', header=true, all_varchar=true)) TO '{kept}' (FORMAT parquet)")
    assert importer.seed_layer3_store(tmp_path)
    assert duckdb.sql(f"SELECT COUNT(*) FROM read_parquet('{importer.layer3_store(tmp_path)}')").fetchall()[0][0] == 1
