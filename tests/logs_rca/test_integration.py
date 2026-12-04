"""Logs RCA in DT-Analyzer: Admin → Logs RCA (admins only), Workspace Config → Logs RCA, and the import of a run."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import src.DriveTestAnalyzer as core
from src.modules.logs_rca_integration import importer, settings

SUMMARY = ['Log_Day', 'Run_Folder', 'Campaign', 'JoinID', 'UE', 'RCA_Category', 'RCA_Subcategory', 'Final_RCA_Category',
           'Final_RCA_Subcategory', 'RCA_Evidence']
LAYER3 = ['Log_Day', 'Run_Folder', 'Campaign', 'Operator', 'Session_Type', 'JoinID', 'UE', 'SourceTable', 'EventFullDate',
          'Latitude', 'Longitude']


def login(client, username='super', password='super123'):
    client.cookies.clear()
    assert client.post('/login', data={'username': username, 'password': password}, follow_redirects=False).status_code == 303


def admin_form(**values):
    form = {'mode': 'local', 'poll_minutes': '15', 'remote_host': '', 'remote_port': '1433', 'remote_database': 'DT_RCA',
            'remote_username': 'dt-analyzer', 'remote_encrypt': 'mandatory', 'remote_login_timeout': '15',
            'download_enabled': 'true', 'download_protocol': 'ftp_then_sftp', 'download_host': 'logs.example.net',
            'download_username': 'rca', 'download_ftp_port': '21', 'download_sftp_port': '22', 'download_remote_base': '/CDR',
            'download_delete_logs': 'true', 'schedule_mode': 'manual', 'schedule_nightly_at': '02:00',
            'schedule_settle_minutes': '10', 'schedule_reprocess_on_change': 'true', 'folders_root': ''}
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


def test_logs_rca_is_set_in_admin_by_admins_only_and_keeps_its_passwords(client):
    login(client)
    page = client.get('/admin').text
    assert 'id="logs-rca" data-logs-rca' in page and 'action="/admin/logs-rca"' in page and 'href="/admin#section-logs-rca"' in page
    # Preconfigured download server and user; no password.
    assert 'value="136.243.104.203"' in page and 'value="yuriy.kamlov@ep1658"' in page
    saved = client.post('/admin/logs-rca', data=admin_form(download_password='secret-pass-1'), follow_redirects=False)
    assert saved.status_code == 303 and saved.headers['location'].endswith('#logs-rca')
    stored = settings.stored(core.repository)
    assert stored['mode'] == 'local' and stored['download']['host'] == 'logs.example.net'
    assert 'secret-pass-1' not in json.dumps(stored)
    assert settings.password(core.repository, core.application_config_dir, 'download') == 'secret-pass-1'
    page = client.get('/admin').text
    assert 'secret-pass-1' not in page and 'Saved · leave empty to keep it' in page
    # An empty password keeps the saved one.
    client.post('/admin/logs-rca', data=admin_form(download_host='other.example.net'))
    assert settings.password(core.repository, core.application_config_dir, 'download') == 'secret-pass-1'
    assert client.post('/admin/logs-rca', data=admin_form(mode='remote'), follow_redirects=False).headers['location'].count('services_error')
    # The RCA rules of this server.
    rules = client.post('/admin/logs-rca/rules', data={'rule__LTE__RSRP_Low_dBm': '-108', 'rule__LTE__Aggregation_Window_s': '5'},
                        follow_redirects=False)
    assert rules.status_code == 303
    config = json.loads((core.application_config_dir / 'logs-rca' / 'logs_rca_config.json').read_text(encoding='utf-8'))
    assert config['LTE']['RSRP_Low_dBm']['value'] == -108
    # Not for other roles.
    core.repository.create_user('editor', 'editor123', 'user-editor')
    user_id = next(int(row['id']) for row in core.repository.list_users() if row['username'] == 'editor')
    core.repository.set_user_workspace_access(user_id, [core.active_workspace.id])
    login(client, 'editor', 'editor123')
    assert client.get('/admin').status_code == 403
    assert client.post('/admin/logs-rca', data=admin_form(), follow_redirects=False).status_code == 403
    assert client.post('/admin/logs-rca/run', data={'action': 'run'}, follow_redirects=False).status_code == 403
    assert 'id="logs-rca"' in client.get('/workspace-config').text


def test_a_run_of_this_server_is_imported_into_the_workspaces_that_ask_for_it(client, tmp_path):
    login(client)
    root = tmp_path / 'logs-rca'
    client.post('/admin/logs-rca', data=admin_form(folders_root=str(root)))
    output = root / 'OUTPUT'
    make_run(output, '20261119-021400', '2026-11-18', 'UK_Q4_NSA_2026', ['0xAA01', '0xAA02'])
    make_run(output, '20261119-031400', '2026-11-18', 'DE_Q4_2026', ['0xBB01'])
    # Not enabled: nothing imported.
    assert core.import_logs_rca_runs() == {}
    saved = client.post('/workspace-config/logs-rca/save', data={'enabled': 'true', 'campaigns': 'UK_Q4_NSA_2026', 'rca': 'true',
                                                                 'layer3': 'true'}, follow_redirects=False)
    assert saved.status_code == 303
    workspace = core.active_workspace
    # Saving asks the Logs RCA loop to import too: whichever imports first, each run is imported once.
    assert core.import_logs_rca_runs({workspace.id}) in ({workspace.id: 2}, {})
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
    assert core.import_logs_rca_runs({workspace.id}) == {}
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
