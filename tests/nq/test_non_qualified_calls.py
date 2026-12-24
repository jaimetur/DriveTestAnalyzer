import io
import json
import threading
import time
from types import SimpleNamespace
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

import src.DriveTestAnalyzer as core
from src.modules.nq import non_qualified_calls as nq
from src.modules.nq import non_qualified_calls_export as nq_export
from src.modules.core.repository import local_now_iso
from src.modules.core import workspace_store


@pytest.fixture(autouse=True)
def indexing_runs_at_once(monkeypatch):
    """The background indexing runs at once, so each test reads the calls it has just indexed."""
    monkeypatch.setattr(core, 'submit_background_task', lambda callback, *args: callback(*args))


def index_cdrs():
    """Index the new or changed CDRs of the active workspace, as the server does once it is idle."""
    nq.sync_nq_calls(core.repository)


def login(client, username='super', password='super123'):
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303


def enable_module():
    """The default Modules Profile, the one of the users without a profile, includes Non-Qualified Calls."""
    default = next(profile for profile in core.repository.list_modules_profiles() if profile['is_default'])
    core.repository.save_modules_profile(default['id'], default['name'], default['description'], [*default['modules'], 'non-qualified-calls'])
    core.invalidate_module_access_cache()


def workspace_user(username, role):
    core.repository.create_user(username, f'{username}123', role)
    user_id = next(int(row['id']) for row in core.repository.list_users() if row['username'] == username)
    core.repository.set_user_workspace_access(user_id, [core.active_workspace.id])


def add_cdr(tmp_path: Path, name: str, kind: str, rows: pd.DataFrame) -> int:
    repository = core.repository
    source = tmp_path / name
    source.write_text('test source', encoding='utf-8')
    dataset_id, _created = repository.add_dataset(name, str(source), 'super')
    repository.replace_dataset_rows(dataset_id, rows)
    repository.update_dataset_profile(
        dataset_id, status='ready', progress=100, dataset_kind=kind, nr_mode='NSA',
        row_count=len(rows), column_count=len(rows.columns), processed_at=local_now_iso(),
    )
    return dataset_id


def voice_rows() -> pd.DataFrame:
    return pd.DataFrame({
        'Operator': ['EE', 'EE', 'Vodafone UK'],
        'Campaign': ['UK_Q1_2026'] * 3,
        'City': ['Leeds', 'York', 'Leeds'],
        'Session_ID_A': [1001, 1002, 1003],
        'Call_Status': ['Completed', 'Failed', 'Dropped'],
        'status': ['Completed', 'Failed', 'Dropped'],
        'event_start_time': ['2026-02-24 10:00:00', '2026-02-24 11:00:00', None],
        'Call_Start_Time': ['2026-02-24 10:00:00', '2026-02-24 11:00:00', '2026-02-24 12:00:00'],
        'Failure_Classification': ['', 'RF Problems', 'VoLTE Problems'],
        'Failure_Category': ['', 'Coverage problem', 'IMS'],
        'Call_Start_Latitude_A': [53.8, 53.9, 53.7],
        'Call_Start_Longitude_A': [-1.5, -1.0, -1.6],
    })


def data_rows() -> pd.DataFrame:
    return pd.DataFrame({
        'Operator': ['EE', 'Vodafone UK', 'Vodafone UK'],
        'Campaign': ['UK_Q1_2026'] * 3,
        'City': ['Leeds', 'Leeds', 'York'],
        'Test_ID': [5001, 5002, 5003],
        'Test_Name': ['HTTP DL', 'HTTP UL', 'Ping'],
        'Test_Result': ['Completed', 'Cutoff', 'Failed'],
        'status': ['Completed', 'Cutoff', 'Failed'],
        'event_start_time': ['2026-02-25 09:00:00', '2026-02-25 09:05:00', '2026-02-25 09:10:00'],
        'Failure_Classification': ['', 'RF Problems', ''],
        'Failure_Comment': ['', 'Interference on PCI 80', ''],
    })


def query(client, **payload):
    index_cdrs()
    response = client.post('/api/non-qualified-calls/calls', json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_module_is_active_by_default_and_marks_tabs_in_development(client):
    # The default profile of a new deployment has every module.
    workspace_user('analyst', 'user-editor')
    login(client, 'analyst', 'analyst123')
    assert client.get('/api/non-qualified-calls/state').status_code == 200
    assert 'href="/non-qualified-calls"' in client.get('/workspace').text
    analyst_id = next(int(row['id']) for row in core.repository.list_users() if row['username'] == 'analyst')
    benchmarking = next(profile['id'] for profile in core.repository.list_modules_profiles() if profile['name'] == 'Benchmarking')
    core.repository.set_users_modules_profile([analyst_id], benchmarking)
    core.invalidate_module_access_cache()
    assert client.get('/api/non-qualified-calls/state').status_code == 403
    assert 'href="/non-qualified-calls"' not in client.get('/workspace').text
    login(client)
    # Once turned on, the module tabs show their stage: ALPHA, BETA or NEW; stable modules have no label.
    core.repository.set_application_state(core.MODULE_STAGE_LABELS_STATE_KEY, '1')
    page = client.get('/workspace').text
    assert '<span class="module-tab-label-mobile">Network</span><svg class="module-tab-new module-tab-new-network-insights"' in page
    assert '<span class="module-tab-label-mobile">Scoring</span><svg class="module-tab-new module-tab-new-scoring"' in page
    assert 'module-tab-new-workspace' not in page and 'module-tab-new-datasets-analysis' not in page
    assert '>STABLE</text>' not in page and '>ALPHA</text>' in page and '>BETA</text>' in page and '>NEW</text>' in page
    enable_module()
    page = client.get('/non-qualified-calls')
    assert page.status_code == 200
    assert 'module-tab-non-qualified-calls active' in page.text
    assert '<span class="module-tab-label-mobile">NQ Calls</span><svg class="module-tab-new module-tab-new-non-qualified-calls"' in page.text
    assert 'id="nq-table"' in page.text and 'non_qualified_calls.js' in page.text


def test_the_lists_of_users_offer_only_those_that_open_the_module(client):
    enable_module()
    for username in ('analyst', 'scorer', 'granted'):
        workspace_user(username, 'user-editor')
    ids = {str(row['username']): int(row['id']) for row in core.repository.list_users()}
    profile_id = core.repository.save_modules_profile(None, 'Scoring only', '', ['scoring'])
    core.repository.set_users_modules_profile([ids['scorer'], ids['granted']], profile_id)
    core.repository.set_user_extra_modules(ids['granted'], ['non-qualified-calls'])
    core.invalidate_module_access_cache()
    login(client)

    state = client.get('/api/non-qualified-calls/state').json()
    assert {'super', 'analyst', 'granted'} <= set(state['users']) and 'scorer' not in state['users']
    assert {'analyst', 'scorer', 'granted'} <= set(state['accounts'])
    analysts = client.get('/api/non-qualified-calls/analysts').json()
    assert 'granted' in analysts['users'] and 'scorer' not in analysts['users']


def test_analysts_and_reviewers_choose_who_each_list_offers(client):
    enable_module()
    for username in ('analyst', 'reviewer', 'both'):
        workspace_user(username, 'user-editor')
    login(client)
    assert client.get('/api/non-qualified-calls/state').json()['people_roles'] == {}

    roles = {'analyst': {'analyst': True, 'reviewer': False}, 'reviewer': {'analyst': False, 'reviewer': True},
             'both': {'analyst': True, 'reviewer': True}}
    saved = client.put('/api/non-qualified-calls/people-roles', json={'roles': roles})
    assert saved.status_code == 200
    # A user that is both is the default: it is not kept.
    assert saved.json()['people_roles'] == {'analyst': roles['analyst'], 'reviewer': roles['reviewer']}
    assert client.get('/api/non-qualified-calls/state').json()['people_roles'] == saved.json()['people_roles']
    event = next(row for row in core.repository.list_logs(limit=20) if row['action'] == 'nq_people_roles_saved')
    assert 'analyst: Analyst and Reviewer → Analyst' in event['details']

    # The roles travel with the configuration of the workspace, and a package replaces them.
    document = json.loads(nq.export_configuration_document(core.repository))
    assert document['people_roles'] == saved.json()['people_roles']
    assert nq.configuration_changes({**document, 'people_roles': {}}, document) == [
        'Analysts & Reviewers · analyst: Analyst and Reviewer → Analyst',
        'Analysts & Reviewers · reviewer: Analyst and Reviewer → Reviewer']
    nq._merge_configuration(core.repository, {**document, 'people_roles': {'both': {'analyst': False, 'reviewer': True}}})
    assert nq.nq_people_roles.load_roles(core.repository) == {'both': {'analyst': False, 'reviewer': True}}
    # A package without them leaves them as they are.
    nq._merge_configuration(core.repository, {key: value for key, value in document.items() if key != 'people_roles'})
    assert nq.nq_people_roles.load_roles(core.repository) == {'both': {'analyst': False, 'reviewer': True}}

    nq.nq_people_roles.store_roles(core.repository, roles)
    login(client, 'analyst', 'analyst123')
    assert client.put('/api/non-qualified-calls/people-roles', json={'roles': {}}).status_code == 403
    assert client.get('/api/non-qualified-calls/state').json()['user']['is_analyst'] is True
    # Only the analysts take calls of the queues.
    login(client, 'reviewer', 'reviewer123')
    assert client.get('/api/non-qualified-calls/state').json()['user']['is_analyst'] is False
    taken = client.post('/api/non-qualified-calls/queues/take', json={'call_keys': ['any']})
    assert taken.status_code == 403 and 'Analysts & Reviewers' in taken.json()['detail']


def test_nq_calls_are_indexed_tracked_and_commented(client, tmp_path):
    enable_module()
    workspace_user('editor', 'user-editor')
    workspace_user('viewer', 'user-viewer')
    voice_id = add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)

    state = client.get('/api/non-qualified-calls/state').json()
    assert state['sync']['calls'] == 4 and state['sync']['datasets'] == 2
    assert [item['name'] for item in state['options']['statuses']][:3] == ['Not Attended', 'Assigned', 'Under Analysis']
    assert state['filter_options']['result'] == ['Cutoff', 'Dropped', 'Failed']
    assert {'super', 'editor', 'viewer'} <= set(state['users'])

    result = query(client)
    assert result['total'] == 4 and result['summary'] == {
        'total': 4, 'closed': 0, 'analysed': 0, 'attended': 0, 'commented': 0, 'with_team': 0, 'assigned': 0, 'open': 4,
    }
    by_service = next(item for item in result['breakdowns'] if item['field'] == 'service')['items']
    assert {item['value']: item['count'] for item in by_service} == {'voice': 2, 'data': 2}
    dropped = next(call for call in result['calls'] if call['result'] == 'Dropped')
    # Empty values fall back to the next CDR column with a value.
    assert dropped['start_time'] == '2026-02-24 12:00:00' and dropped['status'] == 'Not Attended'
    assert dropped['latitude'] == 53.7 and dropped['failure_classification'] == 'VoLTE Problems'
    # Pages of 10 rows by default, or of the size chosen in Rows (any other size takes the default).
    assert result['page_size'] == 10 and nq.PAGE_SIZES == (10, 25, 50, 100)
    assert query(client, page_size=1, page=2)['page_size'] == 10 and query(client, page_size=25)['page_size'] == 25
    page = client.get('/non-qualified-calls').text
    assert '<option value="10" selected>10</option>' in page and '<option value="200"' not in page
    assert query(client, filters={'service': ['voice']})['total'] == 2
    assert query(client, filters={'search': 'pci 80'})['total'] == 1

    key = dropped['call_key']
    url = f'/api/non-qualified-calls/calls/{key}'
    changed = client.patch(url, json={'changes': {'status': 'Under Analysis', 'team': 'Operations'}, 'version': 0})
    assert changed.status_code == 200, changed.text
    detail = changed.json()
    assert detail['call']['status'] == 'Under Analysis' and detail['call']['version'] == 1
    assert detail['call']['status_mode'] == 'manual'
    assert {(entry['field'], entry['new_value']) for entry in detail['history']} == {
        ('status', 'Under Analysis'), ('team', 'Operations')}
    assert ['Call_Status', 'Dropped'] in detail['fields'] and detail['call']['dataset_name'].endswith('Voice_2026_Q1.xlsx')
    # A stale version means another user changed the call first.
    assert client.patch(url, json={'changes': {'status': 'Closed'}, 'version': 0}).status_code == 409
    assert client.patch(url, json={'changes': {'status': 'Unknown'}}).status_code == 400
    assert client.patch(url, json={'changes': {'analyst': 'nobody'}}).status_code == 400

    comment = client.post(f'{url}/comments', json={'body': 'Waiting for E2E traces from the vendor.'}).json()['comment']
    assert client.post(f'{url}/comments', json={'body': '   '}).status_code == 400
    listed = query(client, filters={'search': 'e2e traces'})
    assert listed['total'] == 1 and listed['calls'][0]['comment_count'] == 1
    assert listed['calls'][0]['last_comment']['created_by'] == 'super'
    assert query(client, filters={'without_comments': True})['total'] == 3
    assert query(client, filters={'team': [nq.UNASSIGNED]})['total'] == 3

    login(client, 'editor', 'editor123')
    assert client.patch(f"/api/non-qualified-calls/comments/{comment['id']}", json={'body': 'Changed'}).status_code == 403
    own = client.post(f'{url}/comments', json={'body': 'Traces requested.'}).json()['comment']
    edited = client.patch(f"/api/non-qualified-calls/comments/{own['id']}", json={'body': 'Traces requested twice.'})
    assert edited.status_code == 200 and edited.json()['comment']['edited_by'] == 'editor'
    bulk = client.post('/api/non-qualified-calls/calls/bulk', json={
        'call_keys': [call['call_key'] for call in result['calls']], 'changes': {'analyst': 'editor'}})
    assert bulk.json() == {'changed': 4}
    assert query(client, filters={'mine': True})['total'] == 4

    login(client, 'viewer', 'viewer123')
    assert query(client)['total'] == 4
    assert client.patch(url, json={'changes': {'status': 'Closed'}}).status_code == 403
    assert client.post(f'{url}/comments', json={'body': 'Hi'}).status_code == 403

    login(client)  # A super-admin moderates any comment; deleted comments keep their history.
    deleted = client.delete(f"/api/non-qualified-calls/comments/{own['id']}").json()['comment']
    assert deleted['body'] == '' and deleted['deleted_by'] == 'super'
    detail = client.get(url).json()
    assert [entry['field'] for entry in detail['history']][-3:] == ['comment_edit', 'analyst', 'comment_delete']
    assert detail['history'][-1]['old_value'] == 'Traces requested twice.'

    # Processing the same CDR again keeps the follow-up of its calls.
    core.repository.replace_dataset_rows(voice_id, voice_rows())
    core.repository.update_dataset_profile(voice_id, processed_at=local_now_iso(), updated_at=local_now_iso())
    assert client.get('/api/non-qualified-calls/index-status').json()['sync']['pending'] == 1
    # (The other Voice call, only assigned by the bulk change, is Assigned: assigning does not attend it.)
    again = query(client, filters={'service': ['voice'], 'status': ['Under Analysis', 'Assigned']})
    assert again['sync']['pending'] == 0 and again['total'] == 2 and key in [call['call_key'] for call in again['calls']]
    assert next(call for call in again['calls'] if call['call_key'] == key)['status_mode'] == 'manual'
    assert query(client, filters={'open_only': True})['total'] == 4
    client.patch(url, json={'changes': {'status': 'Closed'}})
    assert query(client, filters={'open_only': True})['total'] == 3
    assert query(client)['summary']['closed'] == 1


def test_statuses_and_teams_can_be_renamed_but_not_removed_while_in_use(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    login(client)
    key = query(client)['calls'][0]['call_key']
    client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'team': 'Operations'}})
    options = client.get('/api/non-qualified-calls/state').json()['options']
    teams = [{'name': 'Backhaul' if team['name'] == 'Operations' else team['name'], 'color': team['color'],
              'previous': team['name']} for team in options['teams']]
    saved = client.put('/api/non-qualified-calls/options', json={'statuses': options['statuses'], 'teams': teams})
    assert saved.status_code == 200, saved.text
    assert client.get(f'/api/non-qualified-calls/calls/{key}').json()['call']['team'] == 'Backhaul'
    removed = client.put('/api/non-qualified-calls/options', json={
        'statuses': options['statuses'], 'teams': [team for team in teams if team['name'] != 'Backhaul']})
    assert removed.status_code == 400 and 'in use' in removed.json()['detail']
    assert client.put('/api/non-qualified-calls/options', json={'statuses': [], 'teams': teams}).status_code == 400
    repeated = [{'name': 'Open'}, {'name': 'open'}]
    assert client.put('/api/non-qualified-calls/options', json={'statuses': repeated, 'teams': teams}).status_code == 400
    # A team merged into another one gives it its calls and its members and leaves the list.
    other = next(team['name'] for team in teams if team['name'] != 'Backhaul')
    merged = [{**team, 'previous': team['name'], 'members': ['super'] if team['name'] == other else [],
               'merged': ['Backhaul'] if team['name'] == other else []} for team in teams if team['name'] != 'Backhaul']
    saved = client.put('/api/non-qualified-calls/options', json={'statuses': options['statuses'], 'teams': merged})
    assert saved.status_code == 200, saved.text
    assert client.get(f'/api/non-qualified-calls/calls/{key}').json()['call']['team'] == other
    teams_now = client.get('/api/non-qualified-calls/state').json()['options']['teams']
    assert 'Backhaul' not in [team['name'] for team in teams_now]
    assert next(team for team in teams_now if team['name'] == other)['members'] == ['super']


def test_excel_export_lists_calls_comments_and_history(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)
    key = query(client, filters={'result': ['Cutoff']})['calls'][0]['call_key']
    client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'status': 'Under Planning'}})
    client.post(f'/api/non-qualified-calls/calls/{key}/comments', json={'body': 'Check the interference.'})
    response = client.post('/api/non-qualified-calls/export', json={'filters': {'result': ['Cutoff']}})
    assert response.status_code == 200
    assert response.headers['content-disposition'].endswith('.xlsx"')
    workbook = load_workbook(io.BytesIO(response.content))
    assert workbook.sheetnames == ['NQ Calls', 'Comments', 'History']
    calls = list(workbook['NQ Calls'].values)
    # Row 1 names the sections, row 2 the columns.
    header = calls[1]
    assert len(calls) == 3
    row = dict(zip(header, calls[2]))
    assert (row['Result'], row['NQ Call Status'], row['Status Set']) == ('Cutoff', 'Under Planning', 'By hand')
    assert row['Comments'].endswith('super: Check the interference.')
    # Comments and History start with the JOIN_ID of the call, as the NQ Calls sheet does.
    comments, history = list(workbook['Comments'].values), list(workbook['History'].values)
    assert comments[0][0] == history[0][0] == 'JOIN_ID' and comments[1][0] == history[1][0] == row['JOIN_ID']
    assert comments[1][5] == 'Check the interference.'
    assert history[1][5:8] == ('Status', 'Not Attended', 'Under Planning')


def test_tracking_travels_with_workspace_packages_and_imports_once(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    login(client)
    key = query(client)['calls'][0]['call_key']
    client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'status': 'Closed'}})
    client.post(f'/api/non-qualified-calls/calls/{key}/comments', json={'body': 'Fixed by the RAN team.'})
    payload = core._nq_call_tracking_payload(core.active_workspace)
    document = json.loads(payload)
    assert document['format'] == 'nq-call-tracking' and len(document['comments']) == 1
    assert 'nq_call_tracking' in core.full_workspace_archive_components()
    assert core.archive_workspace_components_for_target('nq-call-tracking') == ['nq_call_tracking']

    with core.repository.connection() as connection:
        for table in (nq.NQ_CALL_TRACKING_TABLE, nq.NQ_CALL_COMMENTS_TABLE, nq.NQ_CALL_HISTORY_TABLE):
            connection.execute(f'DELETE FROM {table}')
    assert core._restore_workspace_nq_call_tracking(core.active_workspace, payload) == 1
    detail = client.get(f'/api/non-qualified-calls/calls/{key}').json()
    assert detail['call']['status'] == 'Closed' and detail['comments'][0]['body'] == 'Fixed by the RAN team.'
    assert len(detail['history']) == 1
    # Importing the same follow-up again changes nothing.
    assert core._restore_workspace_nq_call_tracking(core.active_workspace, payload) == 0
    assert len(client.get(f'/api/non-qualified-calls/calls/{key}').json()['comments']) == 1

    # Admin → Import/Export: the NQ Call Tracking package imports into a workspace.
    exported = client.get('/admin/import-export/export?export_target=nq-call-tracking')
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        assert json.loads(archive.read(manifest['archive_path']))['format'] == 'nq-call-tracking'
    assert manifest['kind'] == 'nq-call-tracking' and core.archive_workspace_components(manifest) == ['nq_call_tracking']
    with core.repository.connection() as connection:
        connection.execute(f'DELETE FROM {nq.NQ_CALL_COMMENTS_TABLE}')
    inspection = client.post('/admin/import-export/inspect',
                             files={'package': ('nq.zip', io.BytesIO(exported.content), 'application/zip')})
    assert inspection.status_code == 200, inspection.text
    job = client.post('/admin/import-export/import/jobs', data={
        'upload_id': inspection.headers['X-Import-Upload-Id'], 'confirmed_import': 'true', 'workspace_ids': 'default'})
    assert job.status_code == 200, job.text
    for _attempt in range(200):
        status = client.get(job.json()['status_url']).json()
        if status['status'] in {'ready', 'failed'}:
            break
        time.sleep(0.01)
    assert status['status'] == 'ready', status
    assert len(client.get(f'/api/non-qualified-calls/calls/{key}').json()['comments']) == 1


def test_the_preview_of_a_tracking_import_tells_what_its_import_changes(client, tmp_path):
    import copy

    from src.modules.core.import_changes import compare, element_items

    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    login(client)
    first, second = [call['call_key'] for call in query(client)['calls'][:2]]
    for key in (first, second):
        client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'status': 'Closed'}})
    for body in ('Fixed by the RAN team.', 'Checked again.'):
        client.post(f'/api/non-qualified-calls/calls/{first}/comments', json={'body': body})
    here = json.loads(core._nq_call_tracking_payload(core.active_workspace))

    # Another server has an older follow-up of the first call, lacks one of its comments and saved the other again with a
    # uid of its own (an analysis imported on both); it has a newer follow-up of the second call and a comment of its own.
    other = copy.deepcopy(here)
    tracked = {row['call_key']: row for row in other['tracking']}
    tracked[first].update({'root_domain': 'Operational', 'updated_at': '2020-01-01T00:00:00+00:00'})
    tracked[second].update({'team': 'RAN Team', 'updated_at': '2999-01-01T00:00:00+00:00'})
    fixed = next(comment for comment in other['comments'] if comment['body'] == 'Fixed by the RAN team.')
    other['comments'] = [{**fixed, 'uid': 'saved-elsewhere'}, {**fixed, 'uid': 'only-elsewhere', 'call_key': second, 'body': 'Retest planned.'}]
    exported = client.get('/admin/import-export/export?export_target=nq-call-tracking')
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        manifest = json.loads(archive.read('manifest.json'))
    package = io.BytesIO()
    with zipfile.ZipFile(package, 'w') as archive:
        archive.writestr('manifest.json', json.dumps(manifest))
        archive.writestr(manifest['archive_path'], json.dumps(other))
    with zipfile.ZipFile(package) as archive:
        message, lines, changed = core._preview_package(archive, manifest, ['default'], tmp_path / 'staging', 'super')
    # Neither the older follow-up, the comment saved again nor the one the package lacks is a change.
    assert message == 'Imports the follow-up of 2 Non-Qualified Calls into 1 workspace: 1 updated and 1 unchanged.', message
    [section] = [line.section for line in lines]
    [item] = section['items']
    assert item['changes'] == ['Team: (empty) → RAN Team', 'Comments: 1 new'] and changed
    assert item['details'][1] == {'label': 'Comments · new', 'before': '', 'after': 'super: Retest planned.'}

    # The import changes what the preview told, and nothing else.
    items, before = element_items('nq-call-tracking', other), element_items('nq-call-tracking', here)
    predicted = compare(items, before, element_items('nq-call-tracking', nq.predicted_tracking_document(here, other)), detailed=True)
    assert core._restore_workspace_nq_call_tracking(core.active_workspace, json.dumps(other)) == 1
    after = json.loads(core._nq_call_tracking_payload(core.active_workspace))
    imported = compare(items, before, element_items('nq-call-tracking', after), detailed=True)
    assert (predicted.new, predicted.updated, predicted.unchanged, predicted.details) == (
        imported.new, imported.updated, imported.unchanged, imported.details)
    assert [comment['body'] for comment in client.get(f'/api/non-qualified-calls/calls/{first}').json()['comments']].count(
        'Fixed by the RAN team.') == 1
    assert client.get(f'/api/non-qualified-calls/calls/{first}').json()['call']['root_domain'] != 'Operational'


def test_repeated_comments_of_a_call_are_kept_once(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    login(client)
    first, second = [call['call_key'] for call in query(client)['calls'][:2]]
    # The same analysis imported on two servers and brought together by a transfer: the same comment with two uids.
    rows = [('a1', first, 'Imported analysis', 'super', '2026-08-05T12:00:00+02:00', ''),
            ('a2', first, 'Imported analysis', 'super', '2026-08-05T12:10:00+02:00', ''),
            ('a3', first, 'Imported analysis', 'ana', '2026-08-05T12:00:00+02:00', ''),
            ('b1', second, 'Retest planned.', 'super', '2026-08-01T09:00:00+02:00', '2026-08-02T09:00:00+02:00'),
            ('b2', second, 'Retest planned.', 'super', '2026-08-01T09:05:00+02:00', ''),
            ('b3', second, 'Retest planned.', 'super', '2026-08-01T09:06:00+02:00', '')]
    with core.repository.connection() as connection:
        connection.executemany(f'INSERT INTO {nq.NQ_CALL_COMMENTS_TABLE} (uid, call_key, body, created_by, created_at, deleted_at) '
                               'VALUES (?, ?, ?, ?, ?, ?)', rows)
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V38_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '2026-10-28.1')
    nq.ensure_nq_tables(core.repository)
    with core.repository.connection() as connection:
        kept = [row[0] for row in connection.execute(f'SELECT uid FROM {nq.NQ_CALL_COMMENTS_TABLE} ORDER BY id')]
    # The first copy is kept (the first one not deleted), and the same text by another author is another comment.
    assert kept == ['a1', 'a3', 'b2']
    event = next(row for row in core.repository.list_logs(limit=50) if row['action'] == 'nq_repeated_comments_removed')
    assert json.loads(event['details'])['removed'] == {'a2': 'a1', 'b1': 'b2', 'b3': 'b2'}
    # Once: the comments saved again afterwards are not looked for again.
    with core.repository.connection() as connection:
        connection.execute(f'INSERT INTO {nq.NQ_CALL_COMMENTS_TABLE} (uid, call_key, body, created_by, created_at) '
                           "VALUES ('a4', ?, 'Imported analysis', 'super', '2026-08-06T12:00:00+02:00')", (first,))
    nq.ensure_nq_tables(core.repository)
    with core.repository.connection() as connection:
        assert connection.execute(f"SELECT COUNT(*) FROM {nq.NQ_CALL_COMMENTS_TABLE} WHERE uid = 'a4'").fetchone()[0] == 1


def test_configuration_travels_without_the_follow_up(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    login(client)
    key = query(client)['calls'][0]['call_key']
    client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'status': 'Closed'}})
    client.post(f'/api/non-qualified-calls/calls/{key}/comments', json={'body': 'Fixed by the RAN team.'})
    options = client.get('/api/non-qualified-calls/state').json()['options']
    statuses = [{**item, 'previous': item['name']} for item in options['statuses']]
    teams = [{**item, 'previous': item['name'], 'members': []} for item in options['teams']]
    saved = client.put('/api/non-qualified-calls/options', json={
        'statuses': [*statuses, {'name': 'Waiting Vendor', 'color': '#123456', 'closed': False, 'previous': ''}], 'teams': teams})
    assert saved.status_code == 200, saved.text
    document = json.loads(core._nq_calls_configuration_payload(core.active_workspace))
    assert document['format'] == 'nq-calls-configuration'
    assert {'options', 'fields', 'sections', 'status_rules', 'root_causes', 'table_columns'} <= set(document)
    assert not {'tracking', 'comments', 'history', 'field_values', 'rca_results'} & set(document)
    assert 'Waiting Vendor' in [item['name'] for item in document['options']['statuses']]
    assert core.archive_workspace_components_for_target('nq-calls-configuration') == ['nq_calls_configuration']
    # A tracking document is not a configuration document.
    with pytest.raises(ValueError):
        core._restore_workspace_nq_calls_configuration(core.active_workspace, core._nq_call_tracking_payload(core.active_workspace))

    # Admin → Import/Export: the package brings back the configuration and leaves the follow-up as it is.
    exported = client.get('/admin/import-export/export?export_target=nq-calls-configuration')
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        assert json.loads(archive.read(manifest['archive_path']))['format'] == 'nq-calls-configuration'
    assert manifest['kind'] == 'nq-calls-configuration'
    assert core.archive_workspace_components(manifest) == ['nq_calls_configuration']
    assert client.put('/api/non-qualified-calls/options', json={'statuses': statuses, 'teams': teams}).status_code == 200
    with core.repository.connection() as connection:
        connection.execute(f'DELETE FROM {nq.NQ_CALL_COMMENTS_TABLE}')
    inspection = client.post('/admin/import-export/inspect',
                             files={'package': ('nq.zip', io.BytesIO(exported.content), 'application/zip')})
    assert inspection.status_code == 200, inspection.text
    job = client.post('/admin/import-export/import/jobs', data={
        'upload_id': inspection.headers['X-Import-Upload-Id'], 'confirmed_import': 'true', 'workspace_ids': 'default'})
    assert job.status_code == 200, job.text
    for _attempt in range(200):
        status = client.get(job.json()['status_url']).json()
        if status['status'] in {'ready', 'failed'}:
            break
        time.sleep(0.01)
    assert status['status'] == 'ready', status
    state = client.get('/api/non-qualified-calls/state').json()
    assert 'Waiting Vendor' in [item['name'] for item in state['options']['statuses']]
    # Statuses & Teams can put the defaults back.
    assert [item['name'] for item in state['default_options']['statuses']][:3] == ['Not Attended', 'Assigned', 'Under Analysis']
    detail = client.get(f'/api/non-qualified-calls/calls/{key}').json()
    assert detail['call']['status'] == 'Closed' and detail['comments'] == []


def test_nq_tables_appear_in_database_management(client, tmp_path):
    enable_module()
    login(client)
    client.get('/api/non-qualified-calls/state')
    page = client.get('/super-admin').text
    for title in ('NQ Calls', 'NQ Call Tracking', 'NQ Call Comments', 'NQ Call History', 'NQ Call Options', 'NQ Call Sources'):
        assert f'>{title}<' in page or f'"{title}"' in page, title


def test_teams_members_progress_filters_of_each_user_and_reporting_artifact(client, tmp_path):
    enable_module()
    workspace_user('editor', 'user-editor')
    workspace_user('viewer', 'user-viewer')
    voice_id = add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)

    # Teams are edited in Statuses & Teams with their members; a user can be in several teams.
    page_state = client.get('/api/non-qualified-calls/state').json()
    assert {'editor', 'viewer'} <= set(page_state['users'])
    statuses = [{**status, 'previous': status['name']} for status in page_state['options']['statuses']]
    payload = [{**team, 'previous': team['name'], 'members': ['editor'] if team['name'] == 'Operations' else []}
               for team in page_state['options']['teams']]
    payload.append({'name': 'Field Ops', 'color': '#336699', 'previous': '', 'members': ['editor', 'viewer']})
    saved = client.put('/api/non-qualified-calls/options', json={'statuses': statuses, 'teams': payload})
    assert saved.status_code == 200, saved.text
    members = {team['name']: team['members'] for team in saved.json()['options']['teams']}
    assert members['Operations'] == ['editor'] and members['Field Ops'] == ['editor', 'viewer']
    ghosts = client.put('/api/non-qualified-calls/options', json={'statuses': statuses, 'teams': [{'name': 'Ghosts', 'members': ['nobody']}]})
    assert ghosts.status_code == 400
    assert client.get('/api/non-qualified-calls/teams').status_code in {404, 405}
    page = client.get('/non-qualified-calls').text
    assert 'id="nq-members-dialog"' in page and 'Teams Users Assignments' not in client.get('/workspace-config').text

    # A call of a team with members only accepts its members as analyst.
    call = next(item for item in query(client)['calls'] if item['result'] == 'Dropped')
    url = f"/api/non-qualified-calls/calls/{call['call_key']}"
    assert client.patch(url, json={'changes': {'team': 'Operations', 'analyst': 'viewer'}}).status_code == 400
    assigned = client.patch(url, json={'changes': {'team': 'Field Ops', 'analyst': 'viewer'}}).json()['call']
    assert assigned['analyst'] == 'viewer'
    # Moving it to a team the analyst does not belong to clears the analyst.
    moved = client.patch(url, json={'changes': {'team': 'Operations'}}).json()['call']
    assert moved['team'] == 'Operations' and moved['analyst'] == ''
    assert client.post(f'{url}/comments', json={'body': 'Checked the drive test.'}).status_code == 200

    # Summary breakdowns, in the order of the page and of the one-slide Executive Summary.
    result = query(client)
    assert [item['field'] for item in result['breakdowns']] == [
        'service', 'result', 'status', 'team', 'root_domain', 'root_category', 'root_cause', 'failure_classification', 'campaign',
        'operator', 'vendor', 'region', 'cluster', 'city', 'field:prioritization', 'field:scoring_impact', 'field:repeated_issue',
        'field:session_type', 'field:analysis_status', 'field:implementation_status', 'field:planned_status']
    by_campaign = next(item for item in result['breakdowns'] if item['field'] == 'campaign')
    assert by_campaign['label'] == 'By Campaign' and by_campaign['items'] == [{'value': 'UK_Q1_2026', 'count': 4}]

    # Progress View: distributions, attended calls and periods.
    progress = client.post('/api/non-qualified-calls/progress', json={'filters': {}, 'granularity': 'week'})
    assert progress.status_code == 200, progress.text
    progress = progress.json()
    # Every statistic counts the calls in a queue; the tracked ones (in no queue) are counted apart.
    summary, tracked = progress['summary'], progress['tracked']
    assert summary['total'] == 4 and summary['attended'] + tracked['attended'] == 1
    assert tracked['total'] == summary['total'] - summary['queued'] == progress['distributions_tracked']
    assert {item['field'] for item in progress['distributions']} >= {'status', 'team', 'analyst'}
    assert progress['periods'] and sum(period['detected'] for period in progress['periods']) == summary['queued']
    assert summary['not_attended'] + summary['queued_attended'] == summary['queued'] <= summary['total']
    assert 0 <= summary['not_attended_assigned'] <= summary['not_attended']
    assert summary['not_attended_out_of_queue'] == tracked['not_attended'] == tracked['total'] - tracked['attended']
    assert all(sum(item['count'] for item in distribution['items']) == summary['queued'] for distribution in progress['distributions'])
    assert all(period['open_backlog'] == period['queued_backlog'] + period['tracked_backlog'] for period in progress['periods'])
    assert progress['periods'][-1]['tracked_backlog'] == tracked['open']
    assert client.post('/api/non-qualified-calls/progress', json={'filters': {'state': ['tracked']}}).json()['tracked']['total'] == tracked['total']
    waiting = client.post('/api/non-qualified-calls/progress', json={'filters': {'state': ['queued_not_attended']}}).json()
    assert waiting['summary']['total'] == summary['not_attended'] == summary['in_queues'] + summary['not_attended_assigned']
    for state, key in (('in_queues', 'in_queues'), ('queued_assigned', 'not_attended_assigned')):
        assert client.post('/api/non-qualified-calls/progress', json={'filters': {'state': [state]}}).json()['summary']['total'] == summary[key]

    # The Filters panel of each user is kept for every session of the user (ticket #177), never for the other users.
    filters = {'service': ['voice'], 'city': ['Leeds'], 'open_only': True, 'search': 'drop', 'unknown': ['x']}
    assert client.put('/api/non-qualified-calls/filters', json={'filters': filters}).status_code == 200
    assert client.get('/api/non-qualified-calls/state').json()['saved_filters'] == {
        'city': ['Leeds'], 'open_only': True, 'search': 'drop', 'service': ['voice']}
    login(client, 'viewer', 'viewer123')
    assert client.get('/api/non-qualified-calls/state').json()['saved_filters'] == {}

    # Reporting Jobs: the Executive Summary and Progress Status artifact with its filters.
    from src.modules.reporting.report_tasks import ARTIFACT_PROVIDERS

    login(client)
    provider = ARTIFACT_PROVIDERS['non_qualified_calls']
    user = core.SessionUser(username='super', role='super-admin')
    artifacts = provider['generate'](
        {'formats': ['powerpoint', 'word', 'excel'], 'options': {'filters': {'datasets': [str(voice_id)]}, 'granularity': 'month'}},
        tmp_path, '20261006_120000', user)
    assert [item['file_name'] for item in artifacts] == [
        '20261006_120000 - Non-Qualified Calls - Executive Summary and Progress Status.pptx',
        '20261006_120000 - Non-Qualified Calls - Executive Summary and Progress Status.docx',
        '20261006_120000 - Non-Qualified Calls - Executive Summary and Progress Status.xlsx',
    ]
    assert all((tmp_path / item['file_name']).stat().st_size > 0 for item in artifacts)
    assert '2 Non-Qualified Calls' in artifacts[0]['details'][-1]


def test_page_exports_the_executive_summary_to_powerpoint_and_word(client, tmp_path):
    from docx import Document
    from pptx import Presentation

    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)
    page = client.get('/non-qualified-calls').text
    assert 'data-nq-document-export="powerpoint"' in page and 'data-nq-document-export="word"' in page
    body = {'filters': {'result': ['Cutoff']}, 'granularity': 'month'}
    deck = client.post('/api/non-qualified-calls/export/powerpoint', json=body)
    assert deck.status_code == 200 and deck.headers['content-disposition'].endswith('.pptx"')
    assert len(Presentation(io.BytesIO(deck.content)).slides) > 1
    titles = [slide.shapes.title.text_frame.text for slide in Presentation(io.BytesIO(deck.content)).slides
              if slide.shapes.title is not None]
    # The indicators and every breakdown of the Executive Summary share one slide.
    assert sum(title.startswith('Executive Summary') for title in titles) == 1
    document = client.post('/api/non-qualified-calls/export/word', json=body)
    assert document.status_code == 200 and document.headers['content-disposition'].endswith('.docx"')
    assert Document(io.BytesIO(document.content)).paragraphs
    assert client.post('/api/non-qualified-calls/export/pdf', json=body).status_code == 404


def test_root_causes_are_suggested_labelled_required_and_analysed(client, tmp_path):
    enable_module()
    voice = voice_rows()
    voice['Test_Name'] = ['CALL', 'WhatsApp CALL', 'CALL']
    voice['Cell_ID_A'] = ['[134445192]', '[2769016]->[134445192]', '[24219]']
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice)
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)

    state = client.get('/api/non-qualified-calls/state').json()
    domains = {item['name']: item for item in state['root_causes']['domains']}
    assert list(domains)[:2] == ['RF', 'RAN'] and state['root_causes']['require_to_close'] is False
    calls = {(call['service'], call['result']): call for call in query(client)['calls']}
    # The CDR failure classification suggests the domain, and its category or comment the cause.
    # A cause found gives its Root Category (ticket #139).
    assert calls['voice', 'Failed']['suggested_root_cause'] == {'domain': 'RF', 'category': 'Coverage', 'cause': 'DL coverage',
                                                                'technology': '', 'source': 'netcheck'}
    # "Interference on PCI 80" does not say whether it is DL or UL: the generic DL interference is suggested.
    assert calls['data', 'Cutoff']['suggested_root_cause'] == {'domain': 'RF', 'category': 'Interference', 'cause': 'DL interference',
                                                               'technology': '', 'source': 'netcheck'}
    # "VoLTE Problems / IMS" alone does not localize a fault.
    assert calls['voice', 'Dropped']['suggested_root_cause'] == {'domain': 'E2E', 'category': 'End-to-End', 'cause': 'Potential E2E Issue',
                                                                 'technology': '', 'source': 'netcheck'}
    assert calls['data', 'Failed']['suggested_root_cause'] is None

    key = calls['voice', 'Dropped']['call_key']
    response = client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'root_cause': 'Not a cause'}})
    assert response.status_code == 400 and 'Root Causes of the root cause catalog' in response.text
    detail = client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'root_category': 'Voice Core (IMS)', 'root_cause': 'No QCI1 established'}}).json()
    assert (detail['call']['root_domain'], detail['call']['root_category'], detail['call']['root_cause']) == ('CORE', 'Voice Core (IMS)', 'No QCI1 established')
    # The domain follows the category; the first change attends the call, which opens it.
    assert {entry['field'] for entry in detail['history']} == {'root_category', 'root_cause', 'status_auto'}
    assert query(client, filters={'root_domain': ['CORE']})['total'] == 1
    assert query(client, filters={'root_category': ['Voice Core (IMS)']})['total'] == 1
    assert query(client, filters={'root_domain': [nq.UNASSIGNED]})['total'] == 3

    # Bulk: the recommendations label the calls without a root cause and keep the labelled ones (the DT Analyzer RCA
    # recommends the interference the CDR reports); calls without a recommendation (Not identified by the DT Analyzer RCA)
    # are left as they are.
    keys = [call['call_key'] for call in calls.values()]
    changed = client.post('/api/non-qualified-calls/calls/bulk', json={'call_keys': keys, 'changes': {'apply_recommendation': True}})
    assert changed.json()['changed'] == 2
    labelled = labelled_calls(client)
    assert labelled['voice', 'Dropped'] == ('CORE', 'Voice Core (IMS)', 'No QCI1 established')
    assert labelled['voice', 'Failed'] == ('RF', 'Coverage', 'DL coverage')
    assert labelled['data', 'Cutoff'] == ('RF', 'Interference', 'DL interference') and labelled['data', 'Failed'] == ('', '', '')

    # Renaming follows on every call; a cause in use cannot be removed.
    taxonomy = client.get('/api/non-qualified-calls/root-causes').json()
    for plural in ('domains', 'categories', 'causes'):
        for item in taxonomy[plural]:
            item['previous'] = item['name']
    next(item for item in taxonomy['domains'] if item['name'] == 'RF')['name'] = 'Radio'
    saved = client.put('/api/non-qualified-calls/root-causes', json={**taxonomy, 'require_to_close': True})
    assert saved.status_code == 200, saved.text
    assert labelled_calls(client)['voice', 'Failed'] == ('Radio', 'Coverage', 'DL coverage')
    current = saved.json()
    current['causes'] = [cause for cause in current['causes'] if cause['name'] != 'DL coverage']
    refused = client.put('/api/non-qualified-calls/root-causes', json={**current, 'require_to_close': True})
    assert refused.status_code == 400 and 'in use' in refused.text

    # With the root category required, a call cannot be closed without one.
    client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'root_category': '', 'root_cause': ''}})
    blocked = client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'status': 'Closed'}})
    assert blocked.status_code == 400 and 'root category before closing' in blocked.text
    client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'root_category': 'Network Operations'}})
    assert client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'status': 'Closed'}}).status_code == 200

    stats = client.post('/api/non-qualified-calls/root-causes/stats', json={'filters': {}, 'include_suggestions': False}).json()
    assert stats['summary'] == {'total': 4, 'labelled': 3, 'suggested': 0, 'unclassified': 1}
    assert {item['value']: item['count'] for item in stats['domains']} == {'Radio': 2, 'Operational': 1, 'Not classified': 1}
    assert {row['name']: row['total'] for row in stats['call_types']} == {'Voice': 1, 'WhatsApp': 1, 'Data': 2}
    assert {row['name'] for row in stats['nr_modes']} == {'NSA'}
    # The last cell of the chain gives the eNB (ECI / 256); small identities are 2G/3G cells.
    nodes = {row['node']: row['calls'] for row in stats['nodes']}
    assert nodes == {'eNB 525176': 1, 'Cell 24219': 1}

    tracking = json.loads(nq.export_tracking_document(core.repository))
    assert tracking['root_causes']['require_to_close'] is True
    assert {(item['root_domain'], item['root_cause']) for item in tracking['tracking']} >= {('Radio', 'DL coverage'), ('Operational', '')}
    page = client.get('/non-qualified-calls').text
    assert 'id="nq-root-dialog"' in page and 'data-nq-filter="root_domain"' in page and 'id="nq-root-nodes"' in page


def labelled_calls(client):
    return {(call['service'], call['result']): (call['root_domain'], call['root_category'], call['root_cause'])
            for call in query(client)['calls']}


def test_root_cause_taxonomy_imports_with_the_tracking_and_shows_in_exports(client, tmp_path, monkeypatch):
    from pptx import Presentation

    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)
    key = query(client)['calls'][0]['call_key']
    taxonomy = client.get('/api/non-qualified-calls/root-causes').json()
    taxonomy['domains'].append({'name': 'Transport', 'color': '#245a96', 'keywords': 'backhaul'})
    taxonomy['causes'].append({'name': 'Microwave fading', 'domain': 'Transport', 'keywords': 'fading'})
    assert client.put('/api/non-qualified-calls/root-causes', json=taxonomy).status_code == 200
    client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'root_cause': 'Microwave fading'}})
    document = nq.export_tracking_document(core.repository)
    with core.repository.connection() as connection:
        connection.execute(f'DELETE FROM {nq.NQ_CALL_TRACKING_TABLE}')
        connection.execute(f"DELETE FROM {nq.NQ_ROOT_CATALOG_TABLE} WHERE name IN ('Transport', 'Microwave fading')")
    nq.import_tracking_document(core.repository, document)
    restored = client.get('/api/non-qualified-calls/root-causes').json()
    assert any(item['name'] == 'Transport' for item in restored['domains'])
    fading = next(item for item in restored['causes'] if item['name'] == 'Microwave fading')
    assert (fading['domain'], fading['keywords']) == ('Transport', ['fading'])
    detail = client.get(f'/api/non-qualified-calls/calls/{key}').json()['call']
    assert (detail['root_domain'], detail['root_cause']) == ('Transport', 'Microwave fading')

    exported = client.post('/api/non-qualified-calls/export', json={'filters': {}})
    sheet = load_workbook(io.BytesIO(exported.content))['NQ Calls']
    headers = [cell.value for cell in sheet[2]]
    assert {'Selected Root Category', 'Selected Root Cause', 'Root Domain', 'Recommended Root Category',
            'Recommended Root Cause'} <= set(headers)
    # The slides of the module, before they are composed as a Bundle Report Template composes its section.
    from src.modules.reporting import bundle_report_templates
    monkeypatch.setattr(bundle_report_templates, 'module_document', lambda _key, content, _kind, _title='': content)
    deck = client.post('/api/non-qualified-calls/export/powerpoint', json={'filters': {}, 'granularity': 'month'})
    headers = [slide.shapes.title.text_frame.paragraphs for slide in Presentation(io.BytesIO(deck.content)).slides
               if slide.shapes.title is not None]
    titles = [paragraphs[0].text for paragraphs in headers]
    # The Root Cause Sources, then the Root Cause Analysis of every source with its tables, between the NQ rates and the Lifecycle:
    # the source in bold in the title, and what each slide shows in its subtitle.
    assert list(dict.fromkeys(title for title in titles if title.startswith('Root Cause Analysis'))) == [
        'Root Cause Analysis · DT Analyzer RCA', 'Root Cause Analysis · NetCheck RCA', 'Root Cause Analysis · RadioLogs RCA',
        'Root Cause Analysis · Analysts Classification']
    subtitles = {(paragraphs[0].text, paragraphs[1].text) for paragraphs in headers if len(paragraphs) > 1}
    assert {('Root Cause Analysis · NetCheck RCA', 'Root Domains by Call Type and NSA vs SA'),
            ('Root Cause Analysis · RadioLogs RCA', 'Root Domains by Technology'),
            ('Root Cause Analysis · Analysts Classification', 'eNB / gNB with Most Non-Qualified Calls'),
            ('Root Cause Sources', 'Root Domains and Categories in the Root Cause Catalog'),
            ('Root Cause Sources', 'Categories and Causes of Each RCA'),
            ('Progress View · Monthly', 'Follow-up Overview'), ('Progress View · Monthly', 'User Activity')} <= subtitles
    source = next(paragraphs[0].runs[-1] for paragraphs in headers if paragraphs[0].text == 'Root Cause Analysis · RadioLogs RCA')
    assert source.text == 'RadioLogs RCA' and source.font.bold
    assert [title for title in titles if title.startswith('NQ Rate')] == ['NQ Rate by Campaign and Operator']

    def first(prefix):
        return next(index for index, title in enumerate(titles) if title.startswith(prefix))

    assert (first('NQ Rate') < first('Root Cause Sources') < first('Root Cause Analysis')
            < first('Lifecycle & Phases') < first('Progress View'))
    # The Lifecycle & Phases of the page: its pipeline with the rules, its phases, its times and moves and its stalled calls.
    assert {('Lifecycle & Phases', 'NQ Call Status Pipeline'), ('Lifecycle & Phases', 'Phases'),
            ('Lifecycle & Phases', 'Time in Each Status and Most Frequent Moves')} <= subtitles
    page = client.get('/super-admin').text
    assert '>NQ Root Catalog<' in page or '"NQ Root Catalog"' in page


def test_admins_delete_single_history_entries_or_the_history_of_calls(client, tmp_path):
    enable_module()
    workspace_user('editor', 'user-editor')
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)
    keys = [call['call_key'] for call in query(client)['calls']]
    for key in keys:
        client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'status': 'Under Analysis', 'team': 'Operations'}})
    client.post(f'/api/non-qualified-calls/calls/{keys[0]}/comments', json={'body': 'Checked.'})
    detail = client.get(f'/api/non-qualified-calls/calls/{keys[0]}').json()
    assert len(detail['history']) == 2 and all(entry['id'] for entry in detail['history'])

    # Editors cannot delete the history.
    login(client, 'editor', 'editor123')
    assert client.delete(f"/api/non-qualified-calls/history/{detail['history'][0]['id']}").status_code == 403
    assert client.post('/api/non-qualified-calls/history/clear', json={'call_keys': keys}).status_code == 403

    login(client)
    assert client.delete(f"/api/non-qualified-calls/history/{detail['history'][0]['id']}").json() == {'deleted': 1}
    assert client.delete(f"/api/non-qualified-calls/history/{detail['history'][0]['id']}").status_code == 404
    after = client.get(f'/api/non-qualified-calls/calls/{keys[0]}').json()
    assert [entry['field'] for entry in after['history']] == ['team']
    # The follow-up and the comments stay.
    assert after['call']['status'] == 'Under Analysis' and len(after['comments']) == 1

    cleared = client.post('/api/non-qualified-calls/history/clear', json={'call_keys': keys[:2]})
    assert cleared.json() == {'deleted': 1 + 2}
    assert client.get(f'/api/non-qualified-calls/calls/{keys[1]}').json()['history'] == []
    assert len(client.get(f'/api/non-qualified-calls/calls/{keys[2]}').json()['history']) == 2
    assert client.post('/api/non-qualified-calls/history/clear', json={'call_keys': []}).status_code == 400
    page = client.get('/non-qualified-calls').text
    assert 'id="nq-bulk-history"' in page and 'id="nq-history-clear"' in page


def unresolved_data_rows():
    """The data rows whose Cutoff call the CDR classifies as RF without any cause: its comment names no interference
    (the catalog takes a bare interference for the DL one)."""
    data = data_rows()
    data['Failure_Comment'] = ['', 'Issue on PCI 80', '']
    return data


def test_root_cause_suggestions_fall_back_to_comments_and_match_whole_words(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', unresolved_data_rows())
    login(client)
    calls = {call['result']: call for call in query(client)['calls']}
    # The CDR gives RF but no DL or UL: a comment of the engineers resolves the cause.
    cutoff = calls['Cutoff']['call_key']
    client.post(f'/api/non-qualified-calls/calls/{cutoff}/comments', json={'body': 'Strong UL interference seen on the eNB counters.'})
    assert query(client, filters={'result': ['Cutoff']})['calls'][0]['suggested_root_cause'] == {
        'domain': 'RF', 'category': 'Interference', 'cause': 'UL interference', 'source': 'comments'}
    # Without any CDR classification, a comment can choose the domain; keywords are whole words.
    failed = calls['Failed']['call_key']
    client.post(f'/api/non-qualified-calls/calls/{failed}/comments', json={'body': 'Poor performance, grant issue.'})
    assert client.get(f'/api/non-qualified-calls/calls/{failed}').json()['call']['suggested_root_cause'] is None
    client.post(f'/api/non-qualified-calls/calls/{failed}/comments', json={'body': 'Looks like an AAA rejection.'})
    assert client.get(f'/api/non-qualified-calls/calls/{failed}').json()['call']['suggested_root_cause'] == {
        'domain': 'CORE', 'category': 'Registration & Authentication', 'cause': '', 'source': 'comments'}
    stats = client.post('/api/non-qualified-calls/root-causes/stats', json={'filters': {}}).json()
    assert {(item['domain'], item['cause']) for item in stats['causes']} >= {('RF', 'UL interference')}
    defaults = client.get('/api/non-qualified-calls/state').json()['root_cause_defaults']
    assert next(item for item in defaults['causes'] if item['name'] == 'UL interference')['domain'] == 'RF'


def test_everybody_sees_the_suggestion_rule_and_admins_edit_it(client, tmp_path):
    enable_module()
    workspace_user('editor', 'user-editor')
    workspace_user('manager', 'admin')
    workspace_user('viewer', 'user-viewer')
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', unresolved_data_rows())
    login(client)
    state = client.get('/api/non-qualified-calls/state').json()
    assert state['root_causes']['rule'] == nq.DEFAULT_ROOT_CAUSE_RULE and state['user']['can_configure_rule'] is True
    assert state['root_cause_rule_fields']['failure_classification'] == 'Failure Classification'

    def suggestion(service, result):
        return next(call for call in query(client)['calls'] if call['service'] == service and call['result'] == result)['suggested_root_cause']

    assert suggestion('voice', 'Failed') == {'domain': 'RF', 'category': 'Coverage', 'cause': 'DL coverage', 'technology': '',
                                             'source': 'netcheck'}
    # Everybody sees the rule (the dialog is on the page); editors and viewers cannot change it.
    for username, password in (('editor', 'editor123'), ('viewer', 'viewer123')):
        login(client, username, password)
        assert client.get('/api/non-qualified-calls/state').json()['user']['can_configure_rule'] is False
        assert client.get('/api/non-qualified-calls/root-causes').json()['rule'] == nq.DEFAULT_ROOT_CAUSE_RULE
        assert 'id="nq-rule-dialog"' in client.get('/non-qualified-calls').text
        assert client.put('/api/non-qualified-calls/root-causes/rule', json={'rule': nq.DEFAULT_ROOT_CAUSE_RULE}).status_code == 403
    login(client, 'manager', 'manager123')
    assert client.get('/api/non-qualified-calls/state').json()['user']['can_configure_rule'] is True
    assert client.put('/api/non-qualified-calls/root-causes/rule', json={'rule': nq.DEFAULT_ROOT_CAUSE_RULE}).status_code == 200

    login(client)
    # Without the category fields, the CDR only gives the domain.
    rule = {**nq.DEFAULT_ROOT_CAUSE_RULE, 'cause_fields': ['failure_comment']}
    saved = client.put('/api/non-qualified-calls/root-causes/rule', json={'rule': rule})
    assert saved.status_code == 200 and saved.json()['rule']['cause_fields'] == ['failure_comment']
    assert suggestion('voice', 'Failed') == {'domain': 'RF', 'category': '', 'cause': '', 'source': 'netcheck'}
    assert client.get('/api/non-qualified-calls/root-causes').json()['rule']['cause_fields'] == ['failure_comment']
    # The comments resolve the cause the fields left open (a call they give only the domain), unless the rule turns them off.
    assert suggestion('data', 'Cutoff') == {'domain': 'RF', 'category': '', 'cause': '', 'source': 'netcheck'}
    key = next(call['call_key'] for call in query(client)['calls'] if call['service'] == 'data' and call['result'] == 'Cutoff')
    client.post(f'/api/non-qualified-calls/calls/{key}/comments', json={'body': 'Strong UL interference on the eNB counters'})
    assert suggestion('data', 'Cutoff') == {'domain': 'RF', 'category': 'Interference', 'cause': 'UL interference', 'source': 'comments'}
    client.put('/api/non-qualified-calls/root-causes/rule', json={'rule': {**rule, 'comments': False}})
    assert suggestion('data', 'Cutoff') == {'domain': 'RF', 'category': '', 'cause': '', 'source': 'netcheck'}
    # Partial matching finds keywords inside words: "rf" in "performance".
    data_failed = next(call['call_key'] for call in query(client)['calls'] if call['service'] == 'data' and call['result'] == 'Failed')
    client.post(f'/api/non-qualified-calls/calls/{data_failed}/comments', json={'body': 'Poor performance.'})
    assert suggestion('data', 'Failed') is None
    client.put('/api/non-qualified-calls/root-causes/rule', json={'rule': {**rule, 'match': 'text'}})
    assert suggestion('data', 'Failed') == {'domain': 'RF', 'category': '', 'cause': '', 'source': 'comments'}
    client.put('/api/non-qualified-calls/root-causes/rule', json={'rule': {**rule, 'comments': False}})
    bad = client.put('/api/non-qualified-calls/root-causes/rule', json={'rule': {**rule, 'cause_fields': ['Call_Status']}})
    assert bad.status_code == 400 and 'Unknown root cause rule fields' in bad.text
    # The rule travels with the tracking and applies where no rule was chosen; no rule restores the default.
    document = nq.export_tracking_document(core.repository)
    assert json.loads(document)['root_causes']['rule']['comments'] is False
    assert client.put('/api/non-qualified-calls/root-causes/rule', json={'rule': None}).json()['rule'] == nq.DEFAULT_ROOT_CAUSE_RULE
    nq.import_tracking_document(core.repository, document)
    assert client.get('/api/non-qualified-calls/root-causes').json()['rule']['comments'] is False
    page = client.get('/non-qualified-calls').text
    assert 'id="nq-rule-dialog"' in page and 'id="nq-rule-open"' in page


def test_every_header_name_sorts_and_filters_the_calls(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)
    keys = [call['call_key'] for call in query(client)['calls']]
    client.patch(f'/api/non-qualified-calls/calls/{keys[0]}', json={'changes': {'root_category': 'Coverage', 'root_cause': 'DL coverage'}})
    for sort in ('cause', 'vendor', 'technology', 'campaign', 'service', 'result', 'analyst'):
        result = query(client, sort=sort, direction='asc')
        assert result['sort'] == sort and result['total'] == 4, sort
    assert query(client, sort='cause', direction='desc')['calls'][0]['root_cause'] == 'DL coverage'
    page = client.get('/non-qualified-calls').text
    for field in ('service', 'vendor', 'campaign', 'technology', 'result', 'failure_classification', 'team', 'analyst',
                  'root_category', 'root_cause'):
        assert f'data-filter="{field}"' in page and f'data-nq-filter="{field}"' in page, field
    # The root domain is filtered in the Filters panel, with the Status Set (automatic or by hand).
    assert 'data-nq-filter="root_domain"' in page and 'data-nq-filter="status_mode"' in page


def test_the_calls_are_listed_by_points_lost_then_priority_then_newest_by_default(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)
    newest = query(client, sort='start_time', direction='desc')['calls']
    keys = [call['call_key'] for call in newest]
    # Without Scoring Points Lost nor a Priority, the most recent first; the order by Priority puts P1 before P2 and both
    # before the others.
    result = query(client)
    assert result['sort'] == nq.DEFAULT_SORT and [call['call_key'] for call in result['calls']] == keys
    for key, priority in ((keys[3], 'P2'), (keys[2], 'P1')):
        response = client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'fields': {'priority': priority}}})
        assert response.status_code == 200, response.text
    assert [call['call_key'] for call in query(client, sort=nq.DEFAULT_SORT)['calls']] == [keys[2], keys[3], keys[0], keys[1]]
    # The most Scoring Points Lost first, then the Priority, then the most recent.
    order = nq._default_order_sql(core.repository)
    assert order.index('impact_points DESC') < order.index('CASE') < order.index('start_time DESC')


def test_progress_and_root_cause_values_filter_the_calls(client, tmp_path):
    enable_module()
    voice = voice_rows()
    voice['Test_Name'] = ['CALL', 'WhatsApp CALL', 'CALL']
    voice['Cell_ID_A'] = ['[134445192]', '[2769016]->[134445192]', '[24219]']
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice)
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)

    def total(**filters):
        return query(client, filters=filters)['total']

    assert total() == 4
    assert total(call_type=['WhatsApp']) == 1 and total(call_type=['Data']) == 2 and total(call_type=['Voice']) == 1 and total(call_type=['Classic']) == 1
    assert total(nr_mode=['NSA']) == 4 and total(nr_mode=['SA']) == 0
    assert total(period=['month:2026-02']) == 4 and total(period=['week:2026-W09']) == 4 and total(period=['month:2026-03']) == 0
    assert total(age=['Over 90 days']) == 4 and total(age=['Under 7 days']) == 0
    # The root domain counting the suggestions, as the Root Cause Analysis does; the labelled pair.
    assert total(effective_domain=['RF']) == 2 and total(effective_domain=['E2E']) == 1
    assert total(effective_domain=[nq.UNASSIGNED]) == 1
    assert total(effective_cause=['RF||DL coverage']) == 1 and total(root_pair=['RF||DL coverage']) == 0
    key = next(call['call_key'] for call in query(client)['calls'] if call['result'] == 'Failed' and call['service'] == 'voice')
    client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'root_domain': 'RF', 'root_cause': 'DL coverage'}})
    assert total(root_pair=['RF||DL coverage']) == 1
    # The eNB of the last cell (ECI / 256) of each operator.
    # Nodes carry the mapped Operator: Vodafone UK is VF in the Operator Maps.
    assert total(node=['EE||eNB 525176']) == 1 and total(node=['VF||Cell 24219']) == 1
    # They combine with the other filters, travel with the progress and analysis, and are remembered.
    assert total(call_type=['Data'], effective_domain=['RF']) == 1
    progress = client.post('/api/non-qualified-calls/progress', json={'filters': {'call_type': ['Data']}}).json()
    assert progress['summary']['total'] == 2
    stats = client.post('/api/non-qualified-calls/root-causes/stats', json={'filters': {'node': ['EE||eNB 525176']}}).json()
    assert stats['summary']['total'] == 1
    assert client.put('/api/non-qualified-calls/filters', json={'filters': {'period': ['month:2026-02']}}).json()['filters'] == {
        'period': ['month:2026-02']}


def test_campaigns_read_year_quarter_and_mode_everywhere():
    from src.modules.cdr.column_names import campaign_sort_key, compact_campaign_value
    from src.modules.nq.non_qualified_calls_visuals import _items, campaign_label

    raw = ['UK_Q2_SA_2026', 'UK_Q2_2026', 'UK_Q2_NSA_2026', 'UK_Q1_2026', '2026-Q2_SA', 'Special campaign']
    assert [campaign_label(value) for value in raw] == [
        '26-Q2-SA', '26-Q2', '26-Q2-NSA', '26-Q1', '26-Q2-SA', 'Special campaign']
    # In a quarter: the plain campaign, then NSA, then SA.
    assert [compact_campaign_value(value) for value in sorted(raw[:4], key=campaign_sort_key)] == [
        '26-Q1', '26-Q2', '26-Q2-NSA', '26-Q2-SA']
    items = _items({'field': 'campaign', 'items': [{'value': 'UK_Q1_2026', 'count': 3}]}, {})
    assert items == [('26-Q1', 3, '#b0234f')]

def test_indicator_cards_filter_by_follow_up_state(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)
    calls = query(client)['calls']
    first, second = calls[0]['call_key'], calls[1]['call_key']
    client.patch(f'/api/non-qualified-calls/calls/{first}', json={'changes': {'status': 'Closed', 'team': 'Operations'}})
    client.post(f'/api/non-qualified-calls/calls/{second}/comments', json={'body': 'Checked.'})
    client.patch(f'/api/non-qualified-calls/calls/{second}', json={'changes': {'root_category': 'Coverage'}})

    def total(**filters):
        return query(client, filters=filters)['total']

    summary = query(client)['summary']
    assert summary['attended'] == 2 and summary['closed'] == 1
    assert total(state=['closed']) == 1 and total(state=['attended']) == 2 and total(state=['not_attended']) == 2
    assert total(state=['with_team']) == 1 and total(state=['commented']) == 1 and total(state=['labelled']) == 1
    # Suggested: calls without a root cause that have a suggestion (as the Root Cause Analysis counts them).
    stats = client.post('/api/non-qualified-calls/root-causes/stats', json={'filters': {}}).json()
    assert total(rca_state=['suggested']) == stats['summary']['suggested']
    assert total(effective_domain=[nq.UNASSIGNED]) == stats['summary']['unclassified']


def test_operators_and_vendors_are_shown_and_filtered_with_their_mapped_labels(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    login(client)
    options = client.get('/api/non-qualified-calls/state').json()['filter_options']['operator']
    # The CDRs say Vodafone UK, an alias of VF in the Operator Maps.
    assert 'VF' in options and 'Vodafone UK' not in options
    calls = query(client, filters={'operator': ['VF']})['calls']
    assert calls and {call['operator'] for call in calls} == {'VF'}
    # A source spelling saved in the shared filters before selects its mapped label.
    assert query(client, filters={'operator': ['Vodafone UK']})['total'] == len(calls)


def add_stage_cdr(tmp_path: Path, name: str, kind: str, rows: pd.DataFrame, stage: str) -> int:
    dataset_id = add_cdr(tmp_path, name, kind, rows)
    core.repository.update_dataset_profile(dataset_id, cdr_stage=stage)
    return dataset_id


def joined_voice(rows: list[tuple[str, int, str, str]], campaign: str = 'UK_Q3_SA_2026') -> pd.DataFrame:
    """Voice calls as (JOIN_ID, Session_ID_A, result, start time)."""
    return pd.DataFrame({
        'JOIN_ID': [row[0] for row in rows], 'Session_ID_A': [row[1] for row in rows],
        'Operator': ['Vodafone UK'] * len(rows), 'Campaign': [campaign] * len(rows),
        'Session_Type': ['WhatsApp CALL'] * len(rows), 'Call_Status': [row[2] for row in rows],
        'status': [row[2] for row in rows], 'Call_Start_Time': [row[3] for row in rows],
        'Failure_Classification': ['RF Problems' if row[2] != 'Completed' else '' for row in rows],
    })


def test_join_id_identifies_calls_even_when_their_session_repeats(client, tmp_path):
    enable_module()
    # Two WhatsApp attempts share their A-side session but each has its own JOIN_ID.
    add_cdr(tmp_path, 'UK_Voice_Q3.xlsx', 'voice', joined_voice([
        ('0xAAA', 1043677052930, 'Failed', '2026-09-03 13:24:13'), ('0xBBB', 1043677052930, 'Failed', '2026-09-03 13:24:45'),
        ('0xCCC', 1043677052931, 'Completed', '2026-09-03 14:00:00'),
    ]))
    login(client)
    result = query(client)
    assert result['total'] == 2
    assert {call['join_id'] for call in result['calls']} == {'0xAAA', '0xBBB'}
    assert nq.call_key_for('voice', {'operator': 'EE', 'campaign': 'Other'}, '1', join_id='0xAAA') == \
        nq.call_key_for('voice', {'operator': 'Vodafone UK', 'campaign': 'UK_Q3_SA_2026'}, '2', join_id='0xaaa')


def test_daily_follow_up_moves_to_the_final_cdr_and_versions_are_told(client, tmp_path):
    enable_module()
    daily = add_stage_cdr(tmp_path, 'UK_Voice_20260921.xlsx', 'voice', joined_voice([
        ('0x1', 1, 'Failed', '2026-09-21 10:00:00'), ('0x2', 2, 'Dropped', '2026-09-21 11:00:00'),
        ('0x3', 3, 'Failed', '2026-09-21 12:00:00'), ('0x4', 4, 'Completed', '2026-09-21 13:00:00'),
    ]), 'daily')
    login(client)
    calls = {call['join_id']: call for call in query(client)['calls']}
    assert set(calls) == {'0x1', '0x2', '0x3'}
    key = calls['0x1']['call_key']
    client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'status': 'Under Analysis'}})
    client.post(f'/api/non-qualified-calls/calls/{key}/comments', json={'body': 'Analysed on the Daily CDR.'})

    # The Final CDR: 0x1 changed its failure, 0x2 is Completed, 0x3 dropped out and 0x5 is new.
    final_rows = joined_voice([
        ('0x1', 1, 'Dropped', '2026-09-21 10:00:00'), ('0x2', 2, 'Completed', '2026-09-21 11:00:00'),
        ('0x4', 4, 'Completed', '2026-09-21 13:00:00'), ('0x5', 5, 'Failed', '2026-09-22 09:00:00'),
    ])
    final = add_stage_cdr(tmp_path, 'UK_Voice_Q3_Final.xlsx', 'voice', final_rows, 'final')
    calls = {call['join_id']: call for call in query(client)['calls']}
    # The analysis follows the call to the Final CDR, which is its shown version.
    assert calls['0x1']['call_key'] == key and calls['0x1']['status'] == 'Under Analysis'
    assert calls['0x1']['dataset_id'] == final and calls['0x1']['result'] == 'Dropped'
    assert calls['0x1']['version_state'] == 'changed' and calls['0x1']['comment_count'] == 1
    # 0x3 is not in the Final CDR: NetCheck removed it, so it is listed only on request (ticket #211).
    assert '0x3' not in calls
    assert [call['join_id'] for call in query(client, filters={'version': ['removed']})['calls']] == ['0x3']
    assert '0x2' not in calls and calls['0x5']['version_state'] == ''
    # Completed in the Final CDR: listed on request, or while only the Daily CDR is chosen.
    assert [call['join_id'] for call in query(client, filters={'version': ['qualified']})['calls']] == ['0x2']
    only_daily = {call['join_id']: call for call in query(client, filters={'datasets': [str(daily)]})['calls']}
    assert set(only_daily) == {'0x1', '0x2', '0x3'}
    assert only_daily['0x1']['version_state'] == 'newer' and only_daily['0x1']['status'] == 'Under Analysis'
    assert only_daily['0x2']['version_state'] == 'qualified'
    assert only_daily['0x3']['version_state'] == 'removed'
    detail = client.get(f'/api/non-qualified-calls/calls/{key}').json()
    assert [(version['stage'], version['latest']) for version in detail['versions']] == [('Final', True), ('Daily', False)]
    # Deleting the Daily CDR keeps the analysis of the calls the Final CDR still has.
    client.post(f'/datasets-analysis/delete/{daily}', follow_redirects=False)
    calls = {call['join_id']: call for call in query(client)['calls']}
    assert set(calls) == {'0x1', '0x5'} and calls['0x1']['status'] == 'Under Analysis'


def test_calls_a_newer_weekly_cdr_no_longer_has_are_removed_and_keep_their_analysis(client, tmp_path):
    """Ticket #211: NetCheck removes a call after its review; a newer Weekly CDR that covers its day no longer has it."""
    enable_module()
    daily = add_stage_cdr(tmp_path, 'UK_Voice_Daily_0921-0922.xlsx', 'voice', joined_voice([
        ('0x1', 1, 'Failed', '2026-09-21 10:00:00'), ('0xR', 2, 'Failed', '2026-09-21 11:00:00'),
        ('0x9', 9, 'Completed', '2026-09-22 09:00:00'),
    ]), 'daily')
    login(client)
    removed_key = {call['join_id']: call for call in query(client)['calls']}['0xR']['call_key']
    client.post(f'/api/non-qualified-calls/calls/{removed_key}/comments', json={'body': 'Being analysed.'})
    weekly = add_stage_cdr(tmp_path, 'UK_Voice_Weekly_0921-0923.xlsx', 'voice', joined_voice([
        ('0x1', 1, 'Failed', '2026-09-21 10:00:00'), ('0x9', 9, 'Completed', '2026-09-22 09:00:00'),
        ('0x7', 7, 'Failed', '2026-09-23 09:00:00'),
    ]), 'weekly')
    # A later Daily CDR of one day only covers that day: the calls of the days before are not removed by it.
    add_stage_cdr(tmp_path, 'UK_Voice_Daily_0924.xlsx', 'voice', joined_voice([('0x8', 8, 'Failed', '2026-09-24 09:00:00')]), 'daily')
    result = query(client)
    assert {call['join_id'] for call in result['calls']} == {'0x1', '0x7', '0x8'}
    # Told apart beside the count, with the calls someone followed up.
    assert result['removed'] == {'calls': 1, 'followed_up': 1}
    removed = query(client, filters={'version': ['removed']})
    assert [call['join_id'] for call in removed['calls']] == ['0xR'] and removed['removed'] == {'calls': 0, 'followed_up': 0}
    call = removed['calls'][0]
    assert call['version_state'] == 'removed' and call['dataset_id'] == daily and call['comment_count'] == 1
    assert call['removed_dataset_name'] == 'UK_Voice_Weekly_0921-0923.xlsx'
    # Filters saved with Not in the Final CDR choose them too.
    assert [call['join_id'] for call in query(client, filters={'version': ['not_in_final']})['calls']] == ['0xR']
    # Listed while the CDR that removed it is not chosen.
    assert '0xR' in {call['join_id'] for call in query(client, filters={'datasets': [str(daily)]})['calls']}
    assert '0xR' not in {call['join_id'] for call in query(client, filters={'datasets': [str(daily), str(weekly)]})['calls']}
    # Neither a call nor an NQ call of the NQ rates: 0x1, 0x9, 0x7 and 0x8 are.
    rates = client.post('/api/non-qualified-calls/rates', json={'filters': {}}).json()
    voice = next(matrix for matrix in rates['matrices'] if matrix['service'] == 'voice')
    assert (voice['total']['total'], voice['total']['nq']) == (4, 3)
    scoped = client.post('/api/non-qualified-calls/rates', json={'filters': {'datasets': [str(daily), str(weekly)]}}).json()
    voice = next(matrix for matrix in scoped['matrices'] if matrix['service'] == 'voice')
    assert (voice['total']['total'], voice['total']['nq']) == (3, 2)
    # A status rule on Removed in a newer CDR closes the removed calls followed up.
    rules = client.get('/api/non-qualified-calls/state').json()['status_rules']
    saved = client.put('/api/non-qualified-calls/status-rules', json={'rules': [
        {'status': 'Closed', 'conditions': [{'field': '@removed', 'op': 'in', 'values': ['Yes']}]}, *rules]})
    assert saved.status_code == 200, saved.text
    assert query(client, filters={'version': ['removed']})['calls'][0]['status'] == 'Closed'
    # A CDR that has the call again brings it back, with its analysis; the rule gives it its status again.
    add_stage_cdr(tmp_path, 'UK_Voice_Weekly_0921-0925.xlsx', 'voice', joined_voice([
        ('0x1', 1, 'Failed', '2026-09-21 10:00:00'), ('0xR', 2, 'Failed', '2026-09-21 11:00:00'),
        ('0x6', 6, 'Failed', '2026-09-25 09:00:00'),
    ]), 'weekly')
    calls = {call['join_id']: call for call in query(client)['calls']}
    assert calls['0xR']['call_key'] == removed_key and calls['0xR']['comment_count'] == 1
    assert calls['0xR']['version_state'] != 'removed' and calls['0xR']['status'] != 'Closed'


def test_removed_calls_are_worked_out_once_for_workspaces_indexed_before(client, tmp_path):
    enable_module()
    add_stage_cdr(tmp_path, 'UK_Voice_Daily.xlsx', 'voice', joined_voice([
        ('0x1', 1, 'Failed', '2026-09-21 10:00:00'), ('0xR', 2, 'Failed', '2026-09-21 11:00:00')]), 'daily')
    weekly = add_stage_cdr(tmp_path, 'UK_Voice_Weekly.xlsx', 'voice', joined_voice([
        ('0x1', 1, 'Failed', '2026-09-21 10:00:00')]), 'weekly')
    login(client)
    assert {call['join_id'] for call in query(client)['calls']} == {'0x1'}
    # A workspace of before: no column for the removed calls.
    with core.repository.connection() as connection:
        connection.execute(f'ALTER TABLE {nq.NQ_CALL_VERSIONS_TABLE} DROP COLUMN removed_in')
        connection.execute(f'DROP TABLE {nq.NQ_CALL_LATEST_TABLE}')
        connection.execute('DELETE FROM workspace_state WHERE key = ?', (nq.REMOVED_STATE_KEY,))
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '2026-11-19.2')
    nq.ensure_nq_tables(core.repository)
    with core.repository.connection() as connection:
        assert connection.execute(f'SELECT COUNT(*) FROM {nq.NQ_CALL_VERSIONS_TABLE} WHERE removed_in = ?', (weekly,)).fetchone()[0] == 1
        # A workspace that has the column but never worked them out (an upgrade stopped half-way) works them out too.
        connection.execute(f'UPDATE {nq.NQ_CALL_VERSIONS_TABLE} SET removed_in = 0')
        connection.execute('DELETE FROM workspace_state WHERE key = ?', (nq.REMOVED_STATE_KEY,))
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '2026-11-30.1')
    nq.ensure_nq_tables(core.repository)
    with core.repository.connection() as connection:
        assert connection.execute(f'SELECT COUNT(*) FROM {nq.NQ_CALL_VERSIONS_TABLE} WHERE removed_in = ?', (weekly,)).fetchone()[0] == 1
    result = client.post('/api/non-qualified-calls/calls', json={}).json()
    assert {call['join_id'] for call in result['calls']} == {'0x1'} and result['removed']['calls'] == 1


def test_speech_calls_are_listed_once_and_their_samples_keep_their_own_follow_up(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'UK_Speech_Q3.xlsx', 'speech', pd.DataFrame({
        'JOIN_ID': ['0xS1', '0xS1', '0xS1', '0xS2'], 'Session_ID_A': [10, 10, 10, 11], 'Test_ID': [1, 2, 3, 4],
        'Operator': ['EE'] * 4, 'Campaign': ['UK_Q3_2026'] * 4, 'Test_Status': ['Failed', 'Completed', 'Failed', 'Completed'],
        'status': ['Failed', 'Completed', 'Failed', 'Completed'],
        'Test_Start_Time': ['2026-09-03 10:00:01', '2026-09-03 10:00:10', '2026-09-03 10:00:20', '2026-09-03 11:00:00'],
    }))
    login(client)
    result = query(client)
    assert result['total'] == 1 and result['calls'][0]['nq_samples'] == 2
    call_key = result['calls'][0]['call_key']
    detail = client.get(f'/api/non-qualified-calls/calls/{call_key}').json()
    assert len(detail['samples']) == 2
    sample_key = detail['samples'][1]['call_key']
    changed = client.patch(f'/api/non-qualified-calls/calls/{sample_key}', json={'changes': {'status': 'Closed'}})
    assert changed.status_code == 200 and changed.json()['call']['parent_key'] == call_key
    client.post(f'/api/non-qualified-calls/calls/{sample_key}/comments', json={'body': 'Sample with garbled audio.'})
    assert query(client)['calls'][0]['status'] == 'Not Attended'
    detail = client.get(f'/api/non-qualified-calls/calls/{call_key}').json()
    assert [sample['status'] for sample in detail['samples']] == ['Not Attended', 'Closed']
    workbook = load_workbook(io.BytesIO(client.post('/api/non-qualified-calls/export', json={'filters': {}}).content))
    assert 'Speech Samples' in workbook.sheetnames and len(list(workbook['Speech Samples'].values)) == 3
    samples = list(workbook['Speech Samples'].values)
    assert samples[0][0] == 'JOIN_ID' and samples[1][0] == query(client)['calls'][0]['join_id']
    # The comments of a sample follow its call.
    assert [row[0] for row in list(workbook['Comments'].values)[1:]] == [samples[1][0]]


def test_filters_leave_their_values_out_in_every_panel(client, tmp_path):
    """Ticket #193: a filter in Exclude takes every call but those of its values (also those without a value), in the
    table, the NQ Rate population, the saved filters and the description of the exports."""
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)
    index_cdrs()
    listed = lambda filters: client.post('/api/non-qualified-calls/calls', json={'filters': filters, 'page_size': 100}).json()['calls']
    every = listed({})
    kept = listed({'operator': ['EE']})
    left = listed({'operator': ['EE'], 'excluded': ['operator']})
    assert kept and all(call['operator'] == 'EE' for call in kept)
    assert len(kept) + len(left) == len(every) and all(call['operator'] != 'EE' for call in left)
    # A field of the analysts: the calls without the value (also those without any) stay.
    key = every[0]['call_key']
    detail = client.get(f'/api/non-qualified-calls/calls/{key}').json()['call']
    assert client.patch(f'/api/non-qualified-calls/calls/{key}', json={'changes': {'fields': {'analysis_status': 'Finished'}},
                                                                     'version': detail['version']}).status_code == 200
    finished = {'fields': {'analysis_status': ['Finished']}}
    assert [call['call_key'] for call in listed(finished)] == [key]
    assert key not in {call['call_key'] for call in listed({**finished, 'excluded': ['field:analysis_status']})}
    assert len(listed({**finished, 'excluded': ['field:analysis_status']})) == len(every) - 1
    # The NQ Rate population follows: Data left out keeps Voice only, EE left out leaves its cells.
    only_voice = client.post('/api/non-qualified-calls/rates', json={'filters': {'service': ['data'], 'excluded': ['service']}}).json()
    assert [matrix['service'] for matrix in only_voice['matrices']] == ['voice']
    without_ee = client.post('/api/non-qualified-calls/rates', json={'filters': {'operator': ['EE'], 'excluded': ['operator']}}).json()
    assert all('EE' not in cells for matrix in without_ee['matrices'] for cells in matrix['cells'].values())
    # Saved with the selection (only for the filters with values), and read "not …" in the exports.
    saved = nq.normalize_saved_filters({'operator': ['EE'], 'excluded': ['operator', 'campaign', 'bogus']})
    assert saved == {'operator': ['EE'], 'excluded': ['operator']}
    assert 'Operator: not EE' in nq_export.selection_lines(saved, {}, 'week')


def test_nq_rate_of_each_campaign_and_operator(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Data_2026_Q1.xlsx', 'data', data_rows())
    login(client)
    index_cdrs()
    rates = client.post('/api/non-qualified-calls/rates', json={'filters': {}}).json()
    voice = next(matrix for matrix in rates['matrices'] if matrix['service'] == 'voice')
    cells = voice['cells']['UK_Q1_2026']
    assert cells['EE'] == {'total': 2, 'nq': 1, 'rate': 50.0}
    assert voice['total'] == {'total': 3, 'nq': 2, 'rate': 66.67}
    assert [matrix['service'] for matrix in rates['matrices']] == ['voice', 'data', 'all']
    only_data = client.post('/api/non-qualified-calls/rates', json={'filters': {'service': ['data']}}).json()
    assert [matrix['service'] for matrix in only_data['matrices']] == ['data']
    # Each operator comes with its Operator Maps colour.
    assert voice['operator_colors']['EE'] == '#76B7B2'
    # The counts are reused until the indexed CDRs change: a changed CDR is counted again.
    assert nq._rate_counts_cache
    with core.repository.connection() as connection:
        connection.execute(f"UPDATE {nq.NQ_CALL_POPULATION_TABLE} SET is_nq = 0")
    assert client.post('/api/non-qualified-calls/rates', json={'filters': {}}).json()['matrices'][0]['total']['nq'] == 2
    with core.repository.connection() as connection:
        connection.execute(f"UPDATE {nq.NQ_CALL_SOURCES_TABLE} SET synced_at = 'later'")
    assert client.post('/api/non-qualified-calls/rates', json={'filters': {}}).json()['matrices'][0]['total']['nq'] == 0
    document = client.post('/api/non-qualified-calls/export/powerpoint', json={'filters': {}})
    assert document.status_code == 200


def test_nq_rates_take_one_slide_or_two_when_the_operators_or_campaigns_are_many():
    from src.modules.nq.non_qualified_calls_visuals import rate_panels

    def cell(nq, total):
        return {'nq': nq, 'total': total, 'rate': round(nq * 100 / total, 2)}

    def rates(operators, campaigns):
        return {'matrices': [{
            'service': service, 'label': label, 'campaigns': campaigns, 'operators': operators, 'operator_colors': {},
            'cells': {campaign: {operator: cell(3, 100) for operator in operators} for campaign in campaigns},
            'campaign_totals': {campaign: cell(3 * len(operators), 100 * len(operators)) for campaign in campaigns},
            'operator_totals': {operator: cell(3 * len(campaigns), 100 * len(campaigns)) for operator in operators},
            'total': cell(9, 300),
        } for service, label in (('voice', 'Voice'), ('speech', 'Speech'), ('data', 'Data'), ('all', 'All services'))]}

    def titles(panels):
        return [title for title, _image in panels]

    # Every service under each operator, in one table on one slide.
    assert titles(rate_panels(rates(['EE', 'VF', 'O2', '3'], ['Q1', 'Q2', 'Q3']))) == ['NQ Rate by Campaign and Operator']
    # Never more than two slides: the operators, or the campaigns, split between them.
    pages = ['NQ Rate by Campaign and Operator · 1/2', 'NQ Rate by Campaign and Operator · 2/2']
    assert titles(rate_panels(rates([f'Operator {index}' for index in range(8)], [f'Q{index}' for index in range(9)]))) == pages
    assert titles(rate_panels(rates(['EE', 'VF'], [f'Campaign {index}' for index in range(30)]))) == pages
    assert titles(rate_panels(rates([f'Operator {index}' for index in range(20)], [f'Q{index}' for index in range(40)]))) == pages


def test_root_cause_tables_keep_to_one_slide_with_the_first_rows_that_fit():
    from PIL import Image

    from src.modules.nq.non_qualified_calls_visuals import DPI, PANEL_HEIGHT, domain_donuts_panel, table_panels, technology_panel

    rows = [[f'gNB {index}', 'VF', '—', '—', 'Ericsson', '3', 'RF'] for index in range(25)]
    columns = ['eNB / gNB', 'Operator', 'Site', 'Host', 'Vendor', 'Calls', 'Main Domain']
    assert [title for title, _image in table_panels('Root Cause Analysis · eNB / gNB', columns, rows)] == [
        'Root Cause Analysis · eNB / gNB · 1/2', 'Root Cause Analysis · eNB / gNB · 2/2']
    assert [title for title, _image in table_panels('Root Cause Analysis · eNB / gNB', columns, rows, single=True)] == [
        'Root Cause Analysis · eNB / gNB']
    # A donut per call type and NR mode under one legend, and every technology (a bar each, thinner when they are many).
    columns = ['RF', 'IMS/E2E', 'Not classified']

    def group(name):
        return {'name': name, 'counts': {'RF': 1, 'IMS/E2E': 2}, 'total': 3}

    stats = {'domains': [{'value': 'RF', 'color': '#c8102e'}, {'value': 'IMS/E2E', 'color': '#b85c1e'}], 'columns': columns,
             'call_types': [group('Voice'), group('WhatsApp'), group('Data')], 'nr_modes': [group('NSA'), group('SA')],
             'technologies': [group(f'Tech {index}') for index in range(40)]}
    assert Image.open(domain_donuts_panel(stats)).height == round(PANEL_HEIGHT * DPI)
    assert Image.open(technology_panel(stats)).height == round(PANEL_HEIGHT * DPI)
    assert domain_donuts_panel({**stats, 'call_types': [], 'nr_modes': []}) is None


def test_analysis_fields_are_configured_filled_filtered_required_and_exported(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    login(client)
    saved = client.put('/api/non-qualified-calls/fields', json={'fields': [
        {'label': 'Final Category', 'type': 'list', 'in_table': True, 'in_summary': True, 'required_to_close': True,
         'options': [{'name': 'Poor Coverage LTE', 'color': '#c8102e'}, {'name': 'E2E'}]},
        {'label': 'Findings', 'type': 'long_text'}, {'label': 'Notice to VF3', 'type': 'yes_no'},
        {'label': 'Planned Date', 'type': 'date'},
    ]})
    assert saved.status_code == 200, saved.text
    keys = {field['label']: field['key'] for field in saved.json()['fields']}
    key = query(client)['calls'][0]['call_key']
    url = f'/api/non-qualified-calls/calls/{key}'
    assert client.patch(url, json={'changes': {'fields': {keys['Final Category']: 'Unknown'}}}).status_code == 400
    assert client.patch(url, json={'changes': {'fields': {keys['Planned Date']: '21/09/2026'}}}).status_code == 400
    # A required field must be filled before closing.
    refused = client.patch(url, json={'changes': {'status': 'Closed'}})
    assert refused.status_code == 400 and 'Final Category' in refused.json()['detail']
    filled = client.patch(url, json={'changes': {'fields': {keys['Final Category']: 'poor coverage lte', keys['Findings']: 'Weak signal\nin the tunnel',
                                                          keys['Notice to VF3']: 'yes', keys['Planned Date']: '2026-10-15'}}})
    assert filled.status_code == 200, filled.text
    call = filled.json()['call']
    assert call['fields'][keys['Final Category']] == 'Poor Coverage LTE' and call['fields'][keys['Notice to VF3']] == 'Yes'
    assert call['version'] == 1
    history = filled.json()['history']
    assert ('field:' + keys['Final Category'], 'Poor Coverage LTE') in {(entry['field'], entry['new_value']) for entry in history}
    assert client.patch(url, json={'changes': {'status': 'Closed'}}).status_code == 200
    assert query(client, filters={'fields': {keys['Final Category']: ['Poor Coverage LTE']}})['total'] == 1
    assert query(client, filters={'fields': {keys['Final Category']: [nq.UNASSIGNED]}})['total'] == 1
    assert query(client, filters={'search': 'in the tunnel'})['total'] == 1
    breakdown = next(item for item in query(client)['breakdowns'] if item['field'] == f"field:{keys['Final Category']}")
    # The call without a value is not counted.
    assert {item['value']: item['count'] for item in breakdown['items']} == {'Poor Coverage LTE': 1}
    sorted_calls = query(client, sort=f"field:{keys['Final Category']}", direction='desc')['calls']
    assert sorted_calls[0]['call_key'] == key
    # Renaming a value follows on every call; a value in use cannot be removed.
    fields = client.get('/api/non-qualified-calls/state').json()['fields']
    fields[0]['options'][0] = {'name': 'Poor Coverage 4G', 'previous': 'Poor Coverage LTE'}
    assert client.put('/api/non-qualified-calls/fields', json={'fields': fields}).status_code == 200
    assert client.get(url).json()['call']['fields'][keys['Final Category']] == 'Poor Coverage 4G'
    fields[0]['options'] = [{'name': 'E2E'}]
    assert client.put('/api/non-qualified-calls/fields', json={'fields': fields}).status_code == 400
    workbook = load_workbook(io.BytesIO(client.post('/api/non-qualified-calls/export', json={'filters': {}}).content))
    header = list(workbook['NQ Calls'].values)[1]
    assert 'Final Category' in header and header.index('Final Category') > header.index('Cell ID')
    # The analysis travels with the NQ Call Tracking package.
    document = json.loads(core._nq_call_tracking_payload(core.active_workspace))
    assert {field['label'] for field in document['fields']} >= {'Final Category', 'Findings'}
    with core.repository.connection() as connection:
        connection.execute(f'DELETE FROM {nq.NQ_FIELD_VALUES_TABLE}')
        connection.execute(f'DELETE FROM {nq.NQ_FIELDS_TABLE}')
    core._restore_workspace_nq_call_tracking(core.active_workspace, json.dumps(document).encode('utf-8'))
    assert client.get(url).json()['call']['fields'][keys['Final Category']] == 'Poor Coverage 4G'


def test_cdr_columns_and_optional_columns_of_the_calls_table(client, tmp_path):
    enable_module()
    rows = voice_rows()
    rows['Cellname_A'] = ['LEEDS_1', 'YORK_2', 'LEEDS_3']
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', rows)
    login(client)
    state = client.get('/api/non-qualified-calls/state').json()
    assert 'Cellname_A' in state['cdr_columns'] and 'join_id' in state['optional_columns']
    saved = client.put('/api/non-qualified-calls/table-columns', json={'builtin': ['join_id', 'nr_mode'], 'cdr': ['Cellname_A']})
    assert saved.status_code == 200 and saved.json()['table_columns'] == {'builtin': ['join_id', 'nr_mode'], 'cdr': ['Cellname_A'], 'export_cdr': []}
    # Region and Cluster are always in the table, in one column after Operator / Vendor.
    page = client.get('/non-qualified-calls').text
    assert page.index('data-sort="vendor"') < page.index('data-sort="region"') < page.index('data-sort="cluster"') < page.index('data-sort="city"')
    assert 'region' not in client.get('/api/non-qualified-calls/state').json()['optional_columns']
    calls = query(client, sort='cdr:Cellname_A', direction='asc')['calls']
    assert [call['extra']['Cellname_A'] for call in calls] == ['LEEDS_3', 'YORK_2']
    # Every optional and CDR column can be filtered by its values, like the other columns.
    options = client.get('/api/non-qualified-calls/state').json()['filter_options']
    assert options['column:cdr:Cellname_A'] == ['LEEDS_3', 'YORK_2'] and 'column:join_id' in options
    filtered = query(client, filters={'columns': {'cdr:Cellname_A': ['YORK_2']}})['calls']
    assert [call['extra']['Cellname_A'] for call in filtered] == ['YORK_2']
    assert query(client, filters={'columns': {'join_id': [nq.UNASSIGNED]}})['summary']['total'] >= 0
    saved_filters = client.put('/api/non-qualified-calls/filters', json={'filters': {'columns': {'cdr:Cellname_A': ['YORK_2'], 'bad key': ['x']}}})
    assert saved_filters.status_code == 200 and nq.saved_filters(core.repository, 'super')['columns'] == {'cdr:Cellname_A': ['YORK_2']}
    # More CDR columns can be exported to Excel only; the table's are exported too, with Cluster and both vendor identities.
    saved = client.put('/api/non-qualified-calls/table-columns', json={
        'builtin': ['join_id'], 'cdr': ['Cellname_A'], 'export_cdr': ['Cellname_A', 'Call_Status']})
    assert saved.json()['table_columns'] == {'builtin': ['join_id'], 'cdr': ['Cellname_A'], 'export_cdr': ['Call_Status']}
    sheet = load_workbook(io.BytesIO(client.post('/api/non-qualified-calls/export', json={'filters': {}}).content))['NQ Calls']
    headers = [cell.value for cell in sheet[2]]
    assert {'Cluster', 'Operator_Vendor', 'Vendor_Operator', 'CDR', 'Cellname_A', 'Call_Status'} <= set(headers)
    assert headers.index('Call_Status') == headers.index('Cellname_A') + 1 and headers[-1] == 'Updated At'
    rows = [dict(zip(headers, (cell.value for cell in row))) for row in sheet.iter_rows(min_row=3)]
    assert {row['Cellname_A'] for row in rows} == {'LEEDS_3', 'YORK_2'} and all(row['Call_Status'] for row in rows)
    assert client.put('/api/non-qualified-calls/table-columns', json={'builtin': ['unknown'], 'cdr': []}).status_code == 400


def test_field_filters_by_source_have_their_values_and_filter_the_calls(client, tmp_path):
    """Ticket #121: the G_Level columns of NetCheck CDRs, the Failure Subcategory and the short texts of the catalog (RCA,
    CDR, NQ Prioritization IDs and the cells suggested to the analysts) are filters of their own, with their values."""
    enable_module()
    rows = voice_rows()
    rows['Failure_Subcategory'] = ['', 'Low RSRP', 'SIP 503']
    rows['G_Level_1'] = ['Drive', 'Walk', 'Drive']
    rows['G_Level_4'] = ['Leeds', 'York', 'Leeds']
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', rows)
    login(client)
    state = client.get('/api/non-qualified-calls/state').json()
    assert state['cdr_filter_columns'] == ['G_Level_1', 'G_Level_2', 'G_Level_3', 'G_Level_4']
    query(client)
    options = client.get('/api/non-qualified-calls/state').json()['filter_options']
    assert options['failure_subcategory'] == ['Low RSRP', 'SIP 503']
    assert options['column:cdr:G_Level_1'] == ['Drive', 'Walk'] and options['column:cdr:G_Level_4'] == ['Leeds', 'York']
    assert 'field:dta_rca_category' in options and 'field:last_cell_id' in options
    assert [call['failure_subcategory'] for call in query(client, filters={'failure_subcategory': ['SIP 503']})['calls']] == ['SIP 503']
    walk = query(client, filters={'columns': {'cdr:G_Level_1': ['Walk']}})['calls']
    assert [call['failure_subcategory'] for call in walk] == ['Low RSRP']
    # The catalog fields with a filter: lists and Yes / No, the texts found by the tool and those it suggests.
    fields = {field['key']: field for field in state['fields']}
    assert nq.nq_catalog.is_filter_field(fields['analysis_status']) and nq.nq_catalog.is_filter_field(fields['dta_rca_category'])
    assert nq.nq_catalog.is_filter_field(fields['hotspot_id']) and nq.nq_catalog.is_filter_field(fields['serving_cell_when_failure'])
    assert not nq.nq_catalog.is_filter_field(fields['netcheck_suggested_cause'])  # Failure Subcategory filters it
    assert not nq.nq_catalog.is_filter_field(fields['analyst']) and not nq.nq_catalog.is_filter_field(fields['findings'])
    category = options['field:dta_rca_category'][0]
    matching = query(client, filters={'fields': {'dta_rca_category': [category]}})['total']
    assert 0 < matching <= query(client)['total']


def test_session_type_is_a_call_column_with_its_own_filter(client, tmp_path):
    enable_module()
    rows = voice_rows()
    rows['Session_Type'] = ['MO Call', 'MT Call', 'MO Call']
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', rows)
    login(client)
    assert client.get('/api/non-qualified-calls/state').json()['optional_columns']['session_type'] == 'Session Type (CDR)'
    saved = client.put('/api/non-qualified-calls/table-columns', json={'builtin': ['session_type'], 'cdr': []})
    assert saved.status_code == 200
    calls = query(client, sort='session_type', direction='asc')['calls']
    assert [call['session_type'] for call in calls] == ['MO Call', 'MT Call']
    assert client.get('/api/non-qualified-calls/state').json()['filter_options']['column:session_type'] == ['MO Call', 'MT Call']
    filtered = query(client, filters={'columns': {'session_type': ['MT Call']}})['calls']
    assert [call['session_type'] for call in filtered] == ['MT Call']
    sheet = load_workbook(io.BytesIO(client.post('/api/non-qualified-calls/export', json={'filters': {}}).content))['NQ Calls']
    headers = [cell.value for cell in sheet[2]]
    assert headers.index('Session Type (CDR)') == headers.index('Test Name') + 1


def test_follow_up_moves_once_to_the_join_id_call_keys(client, tmp_path):
    enable_module()
    rows = joined_voice([('0x9', 77, 'Failed', '2026-09-03 10:00:00')], campaign='UK_Q3_2026')
    dataset_id = add_cdr(tmp_path, 'UK_Voice_Q3.xlsx', 'voice', rows)
    login(client)
    new_key = query(client)['calls'][0]['call_key']
    # Recreate the index of the previous version: the call keyed by its session, with its follow-up.
    old_key = nq.call_key_for('voice', {'operator': 'Vodafone UK', 'campaign': 'UK_Q3_2026'}, '77')
    with core.repository.connection() as connection:
        connection.execute(f'UPDATE {nq.NQ_CALLS_TABLE} SET call_key = ?', (old_key,))
        connection.execute(f"UPDATE {nq.NQ_CALL_SOURCES_TABLE} SET revision = 'old'")
        connection.execute(f"INSERT INTO {nq.NQ_CALL_TRACKING_TABLE} (call_key, status, version, updated_by, updated_at) "
                           "VALUES (?, 'Under Investigation', 1, 'super', '2026-09-04T10:00:00')", (old_key,))
        connection.execute(f"INSERT INTO {nq.NQ_CALL_COMMENTS_TABLE} (uid, call_key, body, created_by, created_at) "
                           "VALUES ('c1', ?, 'Before the upgrade.', 'super', '2026-09-04T10:00:00')", (old_key,))
    core.repository.set_workspace_state(nq.KEY_SCHEME_STATE_KEY, '')
    call = query(client)['calls'][0]
    assert call['call_key'] == new_key and call['status'] == 'Under Investigation' and call['comment_count'] == 1
    assert core.repository.get_workspace_state(nq.KEY_SCHEME_STATE_KEY) == nq.KEY_SCHEME
    assert dataset_id


def test_calls_found_and_shown_by_their_netcheck_cloudnm_ids(client, tmp_path):
    """Ticket #164: the Session_ID_A and Session_ID_B of a call (Test_ID and Session_id of a test) are shown beside its
    JOIN_ID and find it in the call searches, whatever their case."""
    enable_module()
    rows = joined_voice([('0xA1', 322122547208, 'Failed', '2026-09-03 10:00:00'),
                         ('0xB2', 914828034076, 'Dropped', '2026-09-03 11:00:00')], campaign='UK_Q3_2026')
    rows['Session_ID_B'] = [326417514504, 919123001372]
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q3.xlsx', 'voice', rows)
    login(client)
    assert 'Session_ID_B' in nq.indexed_cdr_columns(core.repository)
    found = query(client, filters={'join_id': ['919123001372']})
    assert found['total'] == 1
    assert query(client, filters={'join_id': ['322122547208', '0xb2']})['total'] == 2
    assert query(client, filters={'join_id': ['999']})['total'] == 0
    key = found['calls'][0]['call_key']
    call = client.get(f'/api/non-qualified-calls/calls/{key}').json()['call']
    assert call['join_id'] == '0xB2'
    assert call['provider_ids'] == [{'label': 'Session_ID_A', 'value': '914828034076'},
                                    {'label': 'Session_ID_B', 'value': '919123001372'}]
    page = client.get('/non-qualified-calls').text
    assert 'id="nq-drawer-provider-ids"' in page and 'Find calls by one or more JOIN_ID, Test_ID, Session_id, Session_ID_A, Session_ID_B…' in page


def test_join_id_filter_and_reindex(client, tmp_path):
    enable_module()
    rows = joined_voice([('0xA1', 70, 'Failed', '2026-09-03 10:00:00'), ('0xB2', 71, 'Dropped', '2026-09-03 11:00:00'),
                         ('0xC3', 72, 'Failed', '2026-09-03 12:00:00')], campaign='UK_Q3_2026')
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q3.xlsx', 'voice', rows)
    login(client)
    first = client.get('/api/non-qualified-calls/state').json()['sync']
    # Join ID: one or more JOIN_IDs typed, whatever their case; it is kept with the shared selection.
    assert query(client, filters={'join_id': ['0xb2']})['total'] == 1
    assert query(client, filters={'join_id': ['0xA1', '0xC3']})['total'] == 2
    assert nq.normalize_saved_filters({'join_id': ['0xA1']}) == {'join_id': ['0xA1']}
    # Reindex indexes every CDR again in the background, also when none has changed.
    assert client.get('/api/non-qualified-calls/state').json()['sync']['pending'] == 0
    reindexed = client.post('/api/non-qualified-calls/reindex').json()['sync']
    assert reindexed['calls'] == first['calls'] and not reindexed['indexing']
    assert nq.nq_index_job(core.repository.db_path)['result']['reindexed'] == 1
    # Only admins and super-admins reindex: the button is not on the page of the other users.
    workspace_user('editor', 'user-editor')
    login(client, 'editor', 'editor123')
    assert client.post('/api/non-qualified-calls/reindex').status_code == 403
    assert 'id="nq-refresh"' not in client.get('/non-qualified-calls').text


def test_calls_are_indexed_in_the_background_when_the_server_is_idle(client, tmp_path, monkeypatch):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', voice_rows())
    login(client)
    # The first time the module opens, its CDRs are indexed at once.
    assert client.get('/api/non-qualified-calls/state').json()['sync']['pending'] == 0
    calls = client.post('/api/non-qualified-calls/calls', json={}).json()['sync']['calls']
    # A new CDR waits: the requests of the page never index.
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q2.xlsx', 'voice', voice_rows())
    waiting = client.post('/api/non-qualified-calls/calls', json={}).json()['sync']
    assert waiting['pending'] == 1 and waiting['calls'] == calls and not waiting['indexing']
    # The idle server indexes it only at night, with no long work running.
    queued = []
    monkeypatch.setattr(core, 'submit_background_task', lambda callback, *args: queued.append((callback, args)))
    idle_task = next(callback for seconds, callback in core.IDLE_TASK_CALLBACKS
                     if seconds == nq.NQ_INDEX_IDLE_SECONDS and callback.__name__ == 'index_when_idle')
    assert nq.nq_index_night(datetime(2026, 11, 12, 3)) and not nq.nq_index_night(datetime(2026, 11, 12, 7))
    monkeypatch.setattr(nq, 'nq_index_night', lambda now=None: False)
    idle_task()
    monkeypatch.setattr(nq, 'nq_index_night', lambda now=None: True)
    monkeypatch.setattr(core, '_server_busy', lambda: True)
    idle_task()
    assert not queued
    # The indexing of the idle server is a background task, shown with the others, and an App Event.
    monkeypatch.setattr(core, '_server_busy', lambda: False)
    idle_task()
    assert len(queued) == 1
    card = next(task for task in core._workspace_background_tasks(core.active_workspace) if task['id'].startswith('nq-index:'))
    assert card['status'] == 'queued' and card['label'] == 'Non-Qualified Calls indexing'
    callback, args = queued[0]
    callback(*args)
    done = client.get('/api/non-qualified-calls/index-status').json()['sync']
    assert done['pending'] == 0 and not done['indexing']
    assert '"indexed_cdrs": 1' in next(row['details'] for row in core.repository.list_logs() if row['action'] == 'nq_calls_reindexed')


def test_new_cdr_columns_of_a_layout_are_added_without_indexing_the_cdrs_again(client, tmp_path, monkeypatch):
    from src.modules.cdr import cdr_store

    enable_module()
    rows = voice_rows()
    rows['Drive_Route'] = ['R1', 'R2', 'R3']
    rows['Drive_Team'] = ['T1', 'T2', 'T3']
    dataset_id = add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', rows)
    monkeypatch.setattr(cdr_store, 'free_space', lambda path: 1024 ** 4)
    repository = core.Repository(core.active_workspace.database_path, global_db_path=core.repository.global_db_path)
    cdr_store.start_store_sync(repository, lambda run: run(), lambda: cdr_store.included_cdrs(repository))
    workspace_user('viewer', 'user-viewer')
    login(client, 'viewer', 'viewer123')
    assert client.get('/api/non-qualified-calls/state').json()['sync']['pending'] == 0
    revision = nq._indexed_columns_state(core.repository)
    assert revision is not None and 'Drive_Route' not in revision

    def extras():
        with core.repository.connection() as connection:
            return {table: sorted(json.loads(row[0]).get('Drive_Route', '-') for row in connection.execute(
                f'SELECT extra_json FROM {table} WHERE dataset_id = ?', (dataset_id,)))
                for table in (nq.NQ_CALLS_TABLE, nq.NQ_CALL_LATEST_TABLE)}

    # Any user adds a CDR column to their layout: only that column of the Non-Qualified rows is read, at once.
    reindexed = []
    monkeypatch.setattr(nq, '_dataset_calls', lambda *args, **kwargs: reindexed.append(args) or {'calls': [], 'population': [],
                                                                                                    'data_date': ''})
    saved = client.put('/api/non-qualified-calls/table-layout/mine', json={'cdr': ['Drive_Route', 'Drive_Team']})
    assert saved.status_code == 200, saved.text
    assert nq.nq_index_job(core.repository.db_path)['result']['columns_patched'] == 1 and not reindexed
    assert extras() == {nq.NQ_CALLS_TABLE: ['R2', 'R3'], nq.NQ_CALL_LATEST_TABLE: ['R2', 'R3']}
    assert client.get('/api/non-qualified-calls/index-status').json()['sync']['pending'] == 0
    calls = client.post('/api/non-qualified-calls/calls', json={}).json()['calls']
    assert sorted(call['extra']['Drive_Team'] for call in calls) == ['T2', 'T3']
    # Nothing is left for the indexing of the night.
    assert nq.sync_nq_calls(core.repository)['reindexed'] == 0 and not reindexed
    # A column no layout keeps leaves the calls the same way.
    with core.repository.connection() as connection:
        connection.execute(f"UPDATE {nq.NQ_CALLS_TABLE} SET extra_json = json_set(extra_json, '$.Gone_Column', 'x')")
    monkeypatch.setattr(nq, 'indexed_cdr_columns', lambda task_repository: ['Drive_Route', 'Drive_Team'])
    nq._set_indexed_columns_state(core.repository, ['Drive_Route', 'Drive_Team', 'Gone_Column'])
    with core.repository.connection() as connection:
        connection.execute(f'UPDATE {nq.NQ_CALL_SOURCES_TABLE} SET revision = ?',
                           (nq._dataset_revision(core.repository.get_dataset(dataset_id),
                                                 nq._columns_signature(['Drive_Route', 'Drive_Team', 'Gone_Column'])),))
    assert nq.refresh_nq_columns(core.repository)['columns_patched'] == 1 and not reindexed
    with core.repository.connection() as connection:
        assert not connection.execute(f"SELECT 1 FROM {nq.NQ_CALLS_TABLE} WHERE json_extract(extra_json, '$.Gone_Column') "
                                      'IS NOT NULL').fetchone()
    assert nq.sync_nq_calls(core.repository)['reindexed'] == 0


def test_page_polls_are_not_activity():
    # Pages poll the API on their own: only the pages opened and what someone sends count as activity.
    assert core.is_interactive_request('GET', '/non-qualified-calls', 'text/html,application/xhtml+xml')
    assert not core.is_interactive_request('GET', '/api/non-qualified-calls/index-status', 'application/json')
    assert not core.is_interactive_request('GET', '/api/scoring/saved-scorings', '*/*')
    assert core.is_interactive_request('POST', '/api/non-qualified-calls/calls', 'application/json')
    assert not core.is_interactive_request('POST', '/api/non-qualified-calls/calls', 'application/json', background_refresh=True)
    assert not core.is_interactive_request('POST', '/api/scoring/saved-scorings/match', 'application/json')



def serving_voice_rows() -> pd.DataFrame:
    """The voice calls with the cell that served them (Vendor Mapping) and where they ran."""
    rows = pd.concat([voice_rows()] * 2, ignore_index=True)
    rows['Session_ID_A'] = range(2001, 2001 + len(rows))
    rows['Vendor'] = ['Ericsson', 'Ericsson', 'Nokia'] * 2
    rows['Serving_Host_Network'] = ['EE', 'EE', 'Telefonica'] * 2
    rows['Serving_Site_ID'] = ['S1', 'S1', 'S9'] * 2
    rows['G_Level_2'] = ['City', 'City', 'Connecting Roads'] * 2
    return rows


def test_failures_by_type_technology_and_serving_cell(client, tmp_path, monkeypatch):
    from pptx import Presentation

    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', serving_voice_rows())
    login(client)
    index_cdrs()
    monkeypatch.setattr(nq, 'MIN_SITE_CALLS', 2)
    failures = client.post('/api/non-qualified-calls/failures', json={'filters': {}}).json()
    # Each result of the Non-Qualified Calls is a share of every call of its operator and environment.
    voice = next(item for item in failures['types'] if item['service'] == 'voice')
    ee = next(row for row in voice['rows'] if row['operator'] == 'EE')
    assert (ee['environment'], ee['calls'], ee['nq'], ee['rates']) == ('City', 4, 2, {'Failed': 50.0})
    # The technology at the failure against the NetCheck classification.
    technology = next(item for item in failures['technology'] if item['service'] == 'voice')
    assert sum(sum(counts.values()) for counts in technology['cells']['EE'].values()) == 2
    assert 'RF Problems' in technology['classes']
    # The calls and NQ rate of each Vendor and host network of the serving cell, and the sites.
    serving = next(item for item in failures['serving'] if item['service'] == 'voice')
    row = next(operator for operator in serving['operators'] if operator['operator'] == 'EE')['rows'][0]
    assert (row['vendor'], row['host_network'], row['calls'], row['nq'], row['rate']) == ('Ericsson', 'EE', 4, 2, 50.0)
    sites = next(item for item in failures['sites'] if item['operator'] == 'EE')['rows']
    assert [(site['site_id'], site['calls'], site['nq'], site['city']) for site in sites] == [('S1', 4, 2, 'Leeds')]
    # Only the CDRs, Service, Campaign, Operator and NR Mode filters change the calls the shares divide by.
    filtered = client.post('/api/non-qualified-calls/failures', json={'filters': {'result': ['Failed']}}).json()
    voice = next(item for item in filtered['types'] if item['service'] == 'voice')
    assert next(row for row in voice['rows'] if row['operator'] == 'EE')['calls'] == 4
    deck = client.post('/api/non-qualified-calls/export/powerpoint', json={'filters': {}})
    titles = [slide.shapes.title.text_frame.text for slide in Presentation(io.BytesIO(deck.content)).slides
              if slide.shapes.title is not None]
    assert any(title.startswith('Failures by Type, Technology & Serving Cell') for title in titles)


def test_the_failure_panels_read_the_counts_of_the_indexing(client, tmp_path, monkeypatch):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', serving_voice_rows())
    login(client)
    index_cdrs()
    repository = core.repository
    # The indexing counted the latest versions of the calls once, by the fields of the failure panels.
    assert repository.get_workspace_state(nq.POPULATION_COUNTS_STATE_KEY)
    with repository.connection() as connection:
        stored = connection.execute(f'SELECT SUM(total), SUM(nq) FROM {nq.NQ_POPULATION_COUNTS_TABLE}').fetchone()
        scanned = connection.execute(
            f'SELECT COUNT(*), SUM(is_nq) FROM {nq.NQ_CALL_POPULATION_TABLE} WHERE is_latest = 1').fetchone()
    assert tuple(stored) == tuple(scanned)
    # ...and wrote them to a Parquet copy in the columnar store, which DuckDB adds up for the panels.
    from src.modules.cdr import cdr_store
    folder = cdr_store.store_root(repository.db_path) / nq.POPULATION_COUNTS_COPY_FOLDER
    assert len(list(folder.glob('population-counts-*.parquet'))) == 1
    monkeypatch.setattr(nq, 'MIN_SITE_CALLS', 1)
    every_filter = ({}, {'in_scope': True}, {'service': ['voice']}, {'operator': ['EE']}, {'nr_mode': ['Unassigned']})

    def panels():
        nq._rate_counts_cache.clear()
        return [{key: value for key, value in nq.failure_breakdowns(repository, dict(filters), 'admin').items()
                 if key != 'operator_colors'} for filters in every_filter]
    from_copy = panels()
    assert from_copy[0]['sites']
    # The same panels as the stored counts and as counting every call of the population.
    with monkeypatch.context() as patched:
        patched.setattr(nq, '_population_counts_copy', lambda task_repository, filters: None)
        assert panels() == from_copy
    with monkeypatch.context() as patched:
        patched.setattr(nq, 'refresh_population_counts', lambda task_repository: False)
        assert panels() == from_copy
    # A removed copy is written again from the stored counts.
    for path in folder.glob('population-counts-*.parquet'):
        path.unlink()
    assert panels() == from_copy
    assert len(list(folder.glob('population-counts-*.parquet'))) == 1
    # Counts of another indexing are counted again before they are read.
    repository.set_workspace_state(nq.POPULATION_COUNTS_STATE_KEY, 'another indexing')
    assert panels() == from_copy
    assert repository.get_workspace_state(nq.POPULATION_COUNTS_STATE_KEY) != 'another indexing'


def test_counting_again_never_blocks_a_request_that_keeps_its_writes(client, tmp_path):
    # Ticket #208: a panel request keeps what it wrote in its shared connection (and so the write lock of the workspace)
    # until it ends. Asking for the counts then, while another request was counting them again and waiting for the
    # write lock, left both waiting and nobody could write to the workspace again.
    import threading
    import time

    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', serving_voice_rows())
    login(client)
    index_cdrs()
    repository = core.repository
    repository.set_workspace_state(nq.POPULATION_COUNTS_STATE_KEY, 'another indexing')
    writing, counting = threading.Event(), threading.Event()
    results: dict[str, bool] = {}

    def request_that_keeps_its_writes():
        with repository.shared_connection():
            repository.set_workspace_state('nq_test_kept_write', 'written')
            writing.set()
            counting.wait(5)
            time.sleep(0.5)
            results['keeps its writes'] = nq.refresh_population_counts(repository)

    def request_that_counts_again():
        writing.wait(5)
        counting.set()
        results['counts again'] = nq.refresh_population_counts(repository)

    threads = [threading.Thread(target=request_that_keeps_its_writes, daemon=True),
               threading.Thread(target=request_that_counts_again, daemon=True)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert not any(thread.is_alive() for thread in threads)
    assert results == {'keeps its writes': True, 'counts again': True}
    assert repository.get_workspace_state(nq.POPULATION_COUNTS_STATE_KEY) != 'another indexing'
    repository.set_workspace_state('nq_test_kept_write', 'written again')


def test_workspaces_indexed_before_get_the_serving_cell_columns(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'NetCheck_UK_CDR_Voice_2026_Q1.xlsx', 'voice', serving_voice_rows())
    login(client)
    index_cdrs()
    repository = core.repository
    # A workspace of the previous version: no serving-cell columns in the population of the calls, which were indexed
    # by the previous index version.
    with repository.connection() as connection:
        # Nor the index of the serving sites of later versions, which reads two of those columns.
        connection.execute(f'DROP INDEX IF EXISTS idx_{nq.NQ_CALL_POPULATION_TABLE}_site')
        for column in nq.POPULATION_FIELDS:
            connection.execute(f'ALTER TABLE {nq.NQ_CALL_POPULATION_TABLE} DROP COLUMN {column}')
        connection.execute(f"UPDATE {nq.NQ_CALL_SOURCES_TABLE} SET revision = replace(revision, '|v{nq.INDEX_VERSION}|', '|v4|')")
    repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '2026-10-16.1')
    nq.ensure_nq_tables(repository)
    with repository.connection() as connection:
        columns = {row[1] for row in connection.execute(f'PRAGMA table_info({nq.NQ_CALL_POPULATION_TABLE})')}
    assert set(nq.POPULATION_FIELDS) <= columns
    assert repository.get_workspace_state(nq.SCHEMA_STATE_KEY) == nq.SCHEMA_VERSION
    # The calls are indexed again, so their serving cells are known.
    index_cdrs()
    failures = client.post('/api/non-qualified-calls/failures', json={'filters': {}}).json()
    assert any(item['service'] == 'voice' for item in failures['serving'])


def test_the_reindex_reads_the_same_calls_from_the_columnar_copies(client, tmp_path, monkeypatch):
    from src.modules.cdr import cdr_store

    datasets = [add_cdr(tmp_path, 'voice.csv', 'voice', voice_rows()), add_cdr(tmp_path, 'data.csv', 'data', data_rows())]

    def calls_of(dataset_id):
        with core.repository.connection() as connection:
            return nq._dataset_calls(connection, core.repository.get_dataset(dataset_id), ('City',))

    monkeypatch.setattr(cdr_store, 'fresh_copies', lambda database_path, dataset_ids: set())
    from_sqlite = {dataset_id: calls_of(dataset_id) for dataset_id in datasets}
    # Read two rows at a time, the calls are the same.
    monkeypatch.setattr(nq, '_COLUMN_CHUNK_ROWS', 2)
    assert {dataset_id: calls_of(dataset_id) for dataset_id in datasets} == from_sqlite
    monkeypatch.undo()
    monkeypatch.setattr(nq, '_COLUMN_CHUNK_ROWS', 2)
    monkeypatch.setattr(cdr_store, 'free_space', lambda path: 1024 ** 4)
    repository = core.Repository(core.active_workspace.database_path, global_db_path=core.repository.global_db_path)
    cdr_store.start_store_sync(repository, lambda run: run(), lambda: cdr_store.included_cdrs(repository))
    reads = []
    # The reads of this test only (the background tasks of the application read the copies too).
    reader = threading.get_ident()
    for name in ('cdr_columns', 'cdr_rows_by_rowids', 'provide_rows'):
        monkeypatch.setattr(cdr_store, name, lambda *args, _read=getattr(cdr_store, name), _name=name, **kwargs: (
            threading.get_ident() == reader and reads.append((_name, args[2] if _name != 'provide_rows' else args[1]))
        ) or _read(*args, **kwargs))

    from_copies = {dataset_id: calls_of(dataset_id) for dataset_id in datasets}

    # Both passes of each CDR (every call, then its Non-Qualified rows, found from its result column) read the copy, never
    # the rows put back in SQLite, and give the same calls.
    assert sorted(reads) == sorted((name, dataset_id) for dataset_id in datasets
                                   for name in ('cdr_columns', 'cdr_columns', 'cdr_rows_by_rowids'))
    if workspace_store.in_postgresql(core.repository.db_path):
        # (A table read with SQL gives its rows in the order PostgreSQL plans; the copies, in the order SQLite gave them.)
        def unordered(results):
            return {dataset_id: {name: sorted(value, key=repr) if isinstance(value, list) else value for name, value in result.items()}
                    for dataset_id, result in results.items()}
        assert unordered(from_copies) == unordered(from_sqlite) and all(result['calls'] for result in from_copies.values())
    else:
        assert from_copies == from_sqlite and all(result['calls'] for result in from_copies.values())


def indexed_tables() -> dict[str, list[tuple]]:
    """Every row of the indexed tables, in their order, without the times of the indexing."""
    tables = {}
    with core.repository.connection() as connection:
        for table in (nq.NQ_CALLS_TABLE, nq.NQ_CALL_POPULATION_TABLE, nq.NQ_CALL_VERSIONS_TABLE, nq.NQ_CALL_LATEST_TABLE,
                      nq.NQ_DTA_RESULTS_TABLE, nq.NQ_POPULATION_COUNTS_TABLE):
            columns = [row[1] for row in connection.execute(f'PRAGMA table_info({table})') if not str(row[1]).endswith('_at')]
            rows = [tuple(row) for row in connection.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY rowid")]
            # (PostgreSQL numbers the rows an INSERT … SELECT writes in the order its plan reads them, which two indexings
            # need not share: there the same rows are compared, whatever their order.)
            tables[table] = sorted(rows, key=repr) if workspace_store.in_postgresql(core.repository.db_path) else rows
        tables['sources'] = [tuple(row) for row in connection.execute(
            f'SELECT dataset_id, revision, call_count, stage_rank, data_date, population_count, combined_rank '
            f'FROM {nq.NQ_CALL_SOURCES_TABLE} ORDER BY rowid')]
    return tables


def test_the_reindex_keeps_the_population_that_did_not_change(client, tmp_path, monkeypatch):
    add_cdr(tmp_path, 'voice.csv', 'voice', voice_rows())
    add_cdr(tmp_path, 'data.csv', 'data', data_rows())
    index_cdrs()
    # (The rows are compared whatever their order: a Reindex and the indexing of each new CDR write them in other orders.)
    unordered = lambda tables: {table: sorted(rows, key=repr) for table, rows in tables.items()}
    indexed = unordered(indexed_tables())
    assert indexed[nq.NQ_CALLS_TABLE] and indexed[nq.NQ_CALL_POPULATION_TABLE] and indexed[nq.NQ_CALL_VERSIONS_TABLE]
    kept = []
    monkeypatch.setattr(nq, '_index_unchanged', lambda *args, _check=nq._index_unchanged: kept.append(_check(*args)) or kept[-1])
    # The first Reindex writes every table again, the same, and records the population of each CDR; the next one finds it
    # as it was written and keeps it, with the same tables.
    nq.sync_nq_calls(core.repository, force=True)
    assert unordered(indexed_tables()) == indexed
    nq.sync_nq_calls(core.repository, force=True)
    assert unordered(indexed_tables()) == indexed and kept == [(False, False), (True, True)]
    # A new CDR indexed on its own keeps its population recorded: the next Reindex keeps it too. (A Reindex writes the
    # CDRs in another order than the indexing of each new one.)
    add_cdr(tmp_path, 'voice-2.csv', 'voice', voice_rows().assign(Session_ID_A=[2001, 2002, 2003]))
    index_cdrs()
    changed = unordered(indexed_tables())
    nq.sync_nq_calls(core.repository, force=True)
    assert unordered(indexed_tables()) == changed and kept[-1] == (True, True)
    # A population that is not the one recorded is written again.
    with core.repository.connection() as connection:
        connection.execute(f'DELETE FROM {nq.NQ_CALL_POPULATION_TABLE} WHERE rowid = (SELECT MAX(rowid) FROM {nq.NQ_CALL_POPULATION_TABLE})')
    nq.sync_nq_calls(core.repository, force=True)
    assert unordered(indexed_tables()) == changed and kept[-1] == (False, False)


def test_the_cdrs_are_read_in_processes_of_their_own(client, tmp_path, monkeypatch):
    datasets = [add_cdr(tmp_path, f'voice-{index}.csv', 'voice', voice_rows().assign(Session_ID_A=[index * 10 + 1, index * 10 + 2, index * 10 + 3]))
                for index in range(3)] + [add_cdr(tmp_path, 'data.csv', 'data', data_rows())]
    rows = [core.repository.get_dataset(dataset_id) for dataset_id in datasets]
    profile = nq.workspace_field_profile(core.repository)
    with core.repository.connection() as connection:
        here = {dataset_id: nq._dataset_calls(connection, row, ('City',), profile) for dataset_id, row in zip(datasets, rows)}
    # Read by two processes at once, each CDR gives the same calls, in the order of the CDRs.
    monkeypatch.setattr(nq, 'NQ_INDEX_WORKERS', 2)
    monkeypatch.setattr(nq, 'NQ_INDEX_WORKERS_FROM', 2)
    fingerprints: dict = {}
    with core.repository.connection() as connection:
        apart = nq._read_cdrs(connection, core.repository, rows, ['City'], profile, None, fingerprints)
    assert list(apart) == datasets and apart == here
    # The processes work out the fingerprint of each CDR they read, the same as here.
    assert fingerprints == {dataset_id: nq._index_fingerprint(content) for dataset_id, content in here.items()}
    assert nq._read_cdrs_apart(core.repository, rows, ['City'], profile, None) == here
    # A CDR a process could not read is read here.
    monkeypatch.setattr(nq, '_read_cdrs_apart', lambda *args: {datasets[0]: here[datasets[0]]})
    with core.repository.connection() as connection:
        assert nq._read_cdrs(connection, core.repository, rows, ['City'], profile, None) == here


def test_the_app_event_counts_the_parts_of_a_phase_as_one(client, monkeypatch):
    key = nq._workspace_key(core.repository.db_path)
    monkeypatch.setitem(nq._index_jobs, key, {'status': 'processing'})
    clock = iter([10.0, 11.0, 12.5, 13.0, 15.0, 16.0])
    # (Only the clock of the module, not that of the rest of the application.)
    monkeypatch.setattr(nq, 'time', SimpleNamespace(time=lambda: next(clock), perf_counter=time.perf_counter, monotonic=time.monotonic, sleep=time.sleep))
    for phase in ('Reading CDR 1 of 2', 'Reading CDR 2 of 2', 'Writing the population of the calls (0%)',
                  'Writing the population of the calls (50%)', 'Counting the population', 'Done'):
        nq._progress(core.repository, phase, 0)
    assert nq._index_jobs[key]['phases'] == {'Reading CDR': 2.5, 'Writing the population of the calls': 2.5,
                                             'Counting the population': 1.0}


def test_the_indexing_stops_from_its_card(client, tmp_path, monkeypatch):
    enable_module()
    add_cdr(tmp_path, 'voice.csv', 'voice', voice_rows())
    login(client)
    assert client.get('/api/non-qualified-calls/state').json()['sync']['pending'] == 0
    indexed = indexed_tables()
    workspace_id = core.active_workspace.id
    # Nothing to stop.
    stop = lambda: client.post(f'/api/background-tasks/{workspace_id}/stop', data={'task_id': f'nq-index:{workspace_id}'})
    assert stop().status_code == 409
    # A queued Reindex shows Stop on its card; stopped, it does not run and waits for the idle server.
    queued = []
    monkeypatch.setattr(core, 'submit_background_task', lambda callback, *args: queued.append((callback, args)))
    client.post('/api/non-qualified-calls/reindex')
    card = next(task for task in core._workspace_background_tasks(core.active_workspace) if task['id'].startswith('nq-index:'))
    assert card['stop_task_id'] == f'nq-index:{workspace_id}' and card['stop_url'].endswith(f'/{workspace_id}/stop')
    assert stop().status_code == 200
    callback, args = queued.pop()
    callback(*args)
    assert nq.nq_index_job(core.repository.db_path)['status'] == 'stopped' and indexed_tables() == indexed
    assert client.get('/api/non-qualified-calls/index-status').json()['sync']['reindex_pending']
    # Stopped while it reads the CDRs, or while it writes the indexed calls, the indexed calls stay as they were.
    for stage in ('_dataset_calls', '_store_index_fingerprints'):
        monkeypatch.setattr(nq, stage, lambda *args, _run=getattr(nq, stage), **kwargs: (
            nq.stop_nq_index(core.repository.db_path), _run(*args, **kwargs))[1])
        client.post('/api/non-qualified-calls/reindex')
        callback, args = queued.pop()
        callback(*args)
        job = nq.nq_index_job(core.repository.db_path)
        assert job['status'] == 'stopped' and not job['error'] and indexed_tables() == indexed
        card = next(task for task in core._workspace_background_tasks(core.active_workspace) if task['id'].startswith('nq-index:'))
        assert card['status'] == 'stopped' and 'stop_url' not in card and card['detail'].startswith('Stopped: ')
        monkeypatch.undo()
        monkeypatch.setattr(core, 'submit_background_task', lambda callback, *args: queued.append((callback, args)))
    actions = [row['action'] for row in core.repository.list_logs()]
    assert actions.count('nq_calls_index_stop_requested') == 1 and actions.count('nq_calls_index_stopped') == 2
    # The idle server runs the stopped Reindex at night; once done, nothing waits.
    monkeypatch.setattr(nq, 'nq_index_night', lambda now=None: True)
    monkeypatch.setattr(core, '_server_busy', lambda: False)
    idle_task = next(callback for seconds, callback in core.IDLE_TASK_CALLBACKS
                     if seconds == nq.NQ_INDEX_IDLE_SECONDS and callback.__name__ == 'index_when_idle')
    idle_task()
    callback, args = queued.pop()
    assert nq.nq_index_job(core.repository.db_path)['force']
    callback(*args)
    status = client.get('/api/non-qualified-calls/index-status').json()['sync']
    assert not status['reindex_pending'] and status['pending'] == 0 and indexed_tables() == indexed


def test_the_view_stays_in_place_while_the_calls_reload():
    """A change of the filters keeps what was in use (or read) where it was while every panel on screen is drawn again."""
    script = (Path(__file__).parents[2] / 'src/web_interface/static/js/nq/non_qualified_calls.js').read_text(encoding='utf-8')
    # Before the chips and the loading bars change the panels, and not for the quiet reloads of the page.
    load = script.split('async function loadCalls(', 1)[1].split('const filters = currentFilters();', 1)[0]
    assert 'if (!quiet) keepViewWhileLoading();' in load
    keeper = script.split('function keepViewWhileLoading() {', 1)[1].split("$('nq-column-order-reset')", 1)[0]
    # A reload returning to its position and a section chosen in a menu are followed instead.
    assert "if (restoring || (typeof sectionKeptInView === 'function' && sectionKeptInView())" in keeper
    # The browser's own anchoring is off meanwhile, back once the calls and the panels are drawn or the page is scrolled.
    assert "document.documentElement.style.overflowAnchor = 'none';" in keeper
    assert "document.documentElement.style.overflowAnchor = '';" in keeper and 'window.pageSectionBusy()' in keeper
    assert 'if (window.scrollY > expected || window.scrollY < end - 1) {' in keeper
    # Where the filters were changed leads, else what is read a third of the way down the window.
    assert 'const used = lastUse && Date.now() - lastUse.time < 10000' in script and 'const y = window.innerHeight / 3;' in script


def test_a_reindex_stopped_while_it_replaces_the_population_leaves_nothing_apart(client, tmp_path):
    add_cdr(tmp_path, 'voice.csv', 'voice', voice_rows())
    index_cdrs()
    indexed = indexed_tables()
    with core.repository.connection() as connection:
        index_names = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = ?", (nq.NQ_CALL_POPULATION_TABLE,))}
        # As if a restart stopped it once the population was swapped: the one replaced still holds the indexes.
        connection.execute(f'ALTER TABLE {nq.NQ_CALL_POPULATION_TABLE} RENAME TO {nq._POPULATION_OLD}')
        connection.execute(f'CREATE TABLE {nq.NQ_CALL_POPULATION_TABLE} AS SELECT * FROM {nq._POPULATION_OLD}')
        connection.execute(f'CREATE TABLE {nq._POPULATION_NEXT} (dataset_id INTEGER)')
    nq._clean_reindex_leftovers(core.repository)
    with core.repository.connection() as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        rebuilt = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = ?", (nq.NQ_CALL_POPULATION_TABLE,))}
    assert nq._POPULATION_NEXT not in tables and nq._POPULATION_OLD not in tables
    # The indexes of the population are built again (the key of a table made from a query aside).
    assert {name for name in index_names if not name.startswith('sqlite_autoindex')} <= rebuilt
    assert indexed_tables()[nq.NQ_CALLS_TABLE] == indexed[nq.NQ_CALLS_TABLE]


def population_indexes() -> set[str]:
    with core.repository.connection() as connection:
        return {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",
            (nq.NQ_CALL_POPULATION_TABLE,))}


def test_an_indexing_puts_back_the_indexes_a_reindex_left_out(client, tmp_path):
    """Ticket #167: a restart while a Reindex replaced the population left it without indexes and the table replaced in
    place, with the schema of the version ready: the next indexing builds them before reading anything."""
    add_cdr(tmp_path, 'voice.csv', 'voice', voice_rows())
    index_cdrs()
    expected = {name for name, _sql in nq._population_indexes()}
    assert expected and expected <= population_indexes()
    with core.repository.connection() as connection:
        for name in expected:
            connection.execute(f'DROP INDEX {name}')
        connection.execute(f'CREATE TABLE {nq._POPULATION_OLD} AS SELECT * FROM {nq.NQ_CALL_POPULATION_TABLE}')
    assert not population_indexes()
    add_cdr(tmp_path, 'voice-2.csv', 'voice', voice_rows().assign(Session_ID_A=[2001, 2002, 2003]))
    index_cdrs()
    assert expected <= population_indexes()
    # (With the App Events written through the inbox of PostgreSQL, those waiting are moved first, as App Logs does.)
    from src.modules.core import app_event_inbox
    app_event_inbox.flush(core.repository.db_path)
    with core.repository.connection() as connection:
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (nq._POPULATION_OLD,)).fetchone()
        logged = connection.execute("SELECT details FROM audit_logs WHERE action = 'nq_population_indexes_restored'").fetchall()
    assert len(logged) == 1 and sorted(json.loads(logged[0][0])['built_indexes']) == sorted(expected)
    # Nothing left to put right: the next check only reads.
    assert nq.restore_population_indexes(core.repository) == []


def test_a_reindex_builds_the_indexes_of_the_schema_on_its_population(client, tmp_path):
    """A Reindex replacing a population that had lost its indexes builds those of the schema, not only those it had."""
    add_cdr(tmp_path, 'voice.csv', 'voice', voice_rows())
    index_cdrs()
    expected = {name for name, _sql in nq._population_indexes()}
    with core.repository.connection() as connection:
        for name in expected:
            connection.execute(f'DROP INDEX {name}')
    # (As the population of an older process, out of the repair at the start of the indexing.)
    original = nq.restore_population_indexes
    nq.restore_population_indexes = lambda task_repository: []
    try:
        nq.sync_nq_calls(core.repository, force=True)
    finally:
        nq.restore_population_indexes = original
    assert expected <= population_indexes()


def test_the_filters_of_the_calls_are_of_each_user(client):
    """Two users change their filters at the same time: each finds their own, never those of the other."""
    enable_module()
    login(client)
    for username in ('eone', 'etwo'):
        workspace_user(username, 'user-editor')
    # Before the filters were of each user the workspace shared one selection: it is where a user starts.
    core.repository.set_workspace_state(nq.SAVED_FILTERS_STATE_KEY, json.dumps({'operator': ['VF']}))
    login(client, 'eone', 'eone123')
    assert client.get('/api/non-qualified-calls/state').json()['saved_filters']['operator'] == ['VF']
    assert client.put('/api/non-qualified-calls/filters', json={'filters': {'operator': ['EE'], 'in_scope': True}}).status_code == 200
    login(client, 'etwo', 'etwo123')
    assert client.get('/api/non-qualified-calls/state').json()['saved_filters']['operator'] == ['VF']
    assert client.put('/api/non-qualified-calls/filters', json={'filters': {'operator': ['O2']}}).status_code == 200
    login(client, 'eone', 'eone123')
    assert client.get('/api/non-qualified-calls/state').json()['saved_filters'] == {'operator': ['EE'], 'in_scope': True}
    assert nq.saved_filters(core.repository, 'ETWO') == {'operator': ['O2']}
    # The shared selection is not changed by anybody any more, and a rename reaches the filters of every user.
    assert json.loads(core.repository.get_workspace_state(nq.SAVED_FILTERS_STATE_KEY)) == {'operator': ['VF']}
    assert nq.saved_filter_keys(core.repository) == [nq.SAVED_FILTERS_STATE_KEY, nq.user_filters_key('eone'), nq.user_filters_key('etwo')]



def test_users_without_mine_or_a_table_of_their_own_share_the_answers_of_the_calls(client, monkeypatch):
    """Load test of the high-concurrency architecture (ticket #244): 300 users each read every call again for the same
    answer; only Mine and the columns of a user's table make it theirs."""
    from src.modules.nq import non_qualified_calls as nq
    layouts = {'ana': {'columns': ['a']}, 'bea': {'columns': ['a']}, 'carl': {'columns': ['b']}}
    monkeypatch.setattr(nq, 'table_layouts', lambda _repository, username: {'effective': layouts[username]})
    assert nq.query_owner(None, {'operator': ['EE']}, 'ana') == nq.query_owner(None, {'operator': ['EE']}, 'bea') == ''
    assert nq.query_owner(None, {'mine': True}, 'ana') == 'ana' != nq.query_owner(None, {'mine': True}, 'bea')
    assert nq.query_owner(None, {}, 'ana', layout=True) == nq.query_owner(None, {}, 'bea', layout=True)
    assert nq.query_owner(None, {}, 'ana', layout=True) != nq.query_owner(None, {}, 'carl', layout=True)


def test_the_users_without_mine_share_the_list_of_calls(client, tmp_path, monkeypatch):
    """The list of the calls is read once for every user; with Mine, once for each (ticket #244)."""
    workspace_user('analyst', 'user-editor')
    login(client)
    add_cdr(tmp_path, 'Voice_2026_Q1.xlsx', 'voice', voice_rows())
    index_cdrs()
    read, read_for = nq.query_calls, []
    monkeypatch.setattr(nq, 'query_calls',
                        lambda repository, request, username: read_for.append(username) or read(repository, request, username))
    url = '/api/non-qualified-calls/calls'
    first = client.post(url, json={'filters': {}}).json()
    login(client, 'analyst', 'analyst123')
    second = client.post(url, json={'filters': {}}).json()
    assert {key: (second[key], first[key]) for key in first if second[key] != first[key]} == {}
    assert first['total'] == 2
    assert read_for == ['super']
    client.post(url, json={'filters': {'mine': True}})
    login(client)
    client.post(url, json={'filters': {'mine': True}})
    assert read_for == ['super', 'analyst', 'super']


def test_the_row_of_a_call_is_read_with_its_neighbours_and_kept(client, tmp_path, monkeypatch):
    """Opening the calls one after another reads the columnar copy of their CDR once (ticket #244)."""
    from src.modules.cdr import cdr_store

    repository = core.repository
    frame = {'Operator': ['Orange', 'Orange', 'Orange'], 'Score': [1, None, 2.5], 'Note': ['a', None, 'ñ']}
    rows = [dict(zip(frame, values)) for values in zip(*frame.values())]
    store = cdr_store.store_root(repository.db_path) / 'voice'
    store.mkdir(parents=True, exist_ok=True)
    (store / '7.json').write_text('{}', encoding='utf-8')
    reads = []

    def fresh(_database, dataset_id, columns, rowids):
        reads.append(sorted(rowids))
        return {rowid: tuple(rows[rowid - 1][column] for column in columns) for rowid in rowids}
    monkeypatch.setattr(cdr_store, 'fresh_rows_by_rowid', fresh)
    monkeypatch.setattr(cdr_store, 'read_manifest', lambda _path: {'columns': []})
    nq.ensure_nq_tables(repository)
    with repository.connection() as connection:
        connection.execute('CREATE TABLE dataset_rows_7 (Operator TEXT, Score REAL, Note TEXT)')
        required = [str(row[1]) for row in connection.execute(f'PRAGMA table_info({nq.NQ_CALLS_TABLE})') if row[3] and row[4] is None]
        for row_id in (1, 3):
            values = {name: f'{name}-{row_id}' for name in required} | {'dataset_id': 7, 'source_row_id': row_id}
            connection.execute(f"INSERT INTO {nq.NQ_CALLS_TABLE} ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
                               list(values.values()))
    with repository.connection() as connection:
        opened = [nq.kept_source_row(repository, connection, 'voice', 7, row_id) for row_id in (1, 3, 1)]
    # (The second call is read with the first one; nothing else is read.)
    assert opened == [rows[0], rows[2], rows[0]] and reads == [[1, 3]]


def test_the_database_never_guesses_how_many_calls_several_filters_leave():
    """Ticket #277: with two filters that go together PostgreSQL took that one call was left and read the follow-up of all
    again for each call. Only the conditions that name a few calls are given to it as they are."""
    import re
    from src.modules.nq.non_qualified_calls import _filter_sql

    definitions = [{'key': name, 'source': 'dta', 'source_ref': name} for name in ('dta_domain', 'dta_category')]
    where, params = _filter_sql({'campaign': ['Q4'], 'fields': {'dta_domain': ['RF'], 'dta_category': ['Coverage']}, 'state': ['closed'],
                                 'search': 'x', 'join_id': ['0xA'], '_call_keys': ['k']}, 'tester', ['Closed'], definitions)
    plain = re.sub(r'\(CASE WHEN .*? THEN 1 ELSE 0 END\) <> 0', 'guarded', where.removeprefix(' WHERE '))
    assert [part for part in plain.split(' AND ') if part != 'guarded'] == [
        '(lower(join_id) IN (SELECT value FROM json_each(?)))', 'call_key IN (SELECT value FROM json_each(?))']
    assert where.count('?') == len(params)
