"""RadioLogs RCA → RCA Logic: versions of the RCA logic, chosen per workspace, compared and edited by its editors."""
from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

import pandas as pd

import src.DriveTestAnalyzer as core
from src.modules.radiologs_rca_integration import logic
from tests.radiologs_rca.test_integration import login

PACKAGE = Path(__file__).resolve().parents[2] / 'src' / 'modules' / 'radiologs_rca'


def test_the_package_keeps_each_version_and_runs_the_one_chosen():
    names = [item['name'] for item in logic.versions(Path('/nonexistent'))]
    assert names[:2] == ['V1.2', 'V1.1'] and logic.resolve(Path('/nonexistent'), 'latest') == 'V1.2'
    assert logic.resolve(Path('/nonexistent'), 'V1.1') == 'V1.1'
    # Yuri's version stays as he sent it.
    assert (logic.PACKAGE_VERSIONS / 'V1.1' / 'VERSION').read_text().strip() == 'V1.1'
    sys.path.insert(0, str(PACKAGE / 'radiologs_rca_runner'))
    try:
        import radiologs_rca_settings as S
        settings = S.load_settings(None)
        assert S.logic_dir(settings).name == 'V1.2' and S.rules_path(settings).parent.name == 'V1.2'
        settings['pipeline']['version'] = 'V1.1'
        assert S.logic_dir(settings).name == 'V1.1'
    finally:
        sys.path.remove(str(PACKAGE / 'radiologs_rca_runner'))


def _engine(version: str):
    folder = logic.PACKAGE_VERSIONS / version
    sys.path.insert(0, str(folder))
    try:
        spec = importlib.util.spec_from_file_location(f'engine_{version.replace(".", "_")}', folder / 'radiologs_rca_engine.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(folder))


def test_v1_2_says_why_a_call_has_no_radio_root_cause():
    empty = pd.DataFrame(columns=['JoinID', 'UE'])
    v11, v12 = _engine('V1.1'), _engine('V1.2')
    config = {'LTE': {}, 'NR': {}}
    no_log = pd.Series({'JoinID': '0x1', 'UE': 'A', 'Anchor_Access': None, 'Source_File_Name': None})
    with_log = pd.Series({'JoinID': '0x1', 'UE': 'A', 'Anchor_Access': None, 'Source_File_Name': 'a.mf'})
    gsm = pd.Series({'JoinID': '0x1', 'UE': 'A', 'Anchor_Access': 'GSM'})
    assert v11.classify_ue(no_log, empty, empty, empty, empty, config)['RCA_Subcategory'] is None
    assert v12.classify_ue(no_log, empty, empty, empty, empty, config)['RCA_Subcategory'] == 'No logfile matched'
    assert v12.classify_ue(with_log, empty, empty, empty, empty, config)['RCA_Subcategory'] == 'No radio measurements'
    assert v12.classify_ue(gsm, empty, empty, empty, empty, config) == {**v11.classify_ue(gsm, empty, empty, empty, empty, config),
                                                                       'RCA_Subcategory': 'GSM not analysed'}


def test_a_draft_is_published_as_a_new_version_and_compared(tmp_path):
    meta = logic.start_draft(tmp_path, 'V1.2', 'yuri')
    assert meta['name'] == 'V1.3' and logic.draft(tmp_path)['changed'] == ['VERSION']
    # Its number is changed at any time (never one that exists).
    for taken in ('V1.1', 'x'):
        try:
            logic.rename_draft(tmp_path, taken, 'yuri')
            raise AssertionError(taken)
        except ValueError:
            pass
    assert logic.rename_draft(tmp_path, 'V1.5', 'yuri')['name'] == 'V1.5'
    assert logic.draft(tmp_path)['files']['VERSION'].strip() == 'V1.5'
    logic.rename_draft(tmp_path, 'V1.3', 'yuri')
    engine = logic.draft(tmp_path)['files']['radiologs_rca_engine.py']
    logic.save_file(tmp_path, 'radiologs_rca_engine.py', engine.replace("'Other GSM': 1,", "'Other GSM': 1,  # reviewed"), 'yuri')
    assert logic.draft(tmp_path)['changed'] == ['VERSION', 'radiologs_rca_engine.py']
    for name, text in (('requirements.txt', 'x'), ('../run.py', 'x')):
        try:
            logic.save_file(tmp_path, name, text, 'yuri')
            raise AssertionError(f'{name} saved')
        except ValueError:
            pass
    for name, note in (('V1.2', 'x'), ('1.3', 'x'), ('V1.3', '')):
        try:
            logic.publish(tmp_path, 'yuri', name, note)
            raise AssertionError(f'published as {name!r}')
        except ValueError:
            pass
    manifest = logic.publish(tmp_path, 'yuri', 'V1.3', 'Comment on the GSM priority')
    assert manifest['base'] == 'V1.2' and 'radiologs_rca_engine.py' in manifest['changed'] and logic.draft(tmp_path) is None
    items = {item['name']: item for item in logic.versions(tmp_path)}
    assert items['V1.3']['on_server'] and not items['V1.3']['in_image'] and logic.latest(tmp_path) == 'V1.3'
    assert (logic.version_dir(tmp_path, 'V1.3') / 'requirements.txt').is_file()
    assert logic.version_files(tmp_path, 'V1.3')['VERSION'].strip() == 'V1.3'
    files = {item['file']: item for item in logic.code_diff(tmp_path, 'V1.2', 'V1.3')}
    assert set(files) == {'radiologs_rca_engine.py', 'VERSION'} and files['radiologs_rca_engine.py']['added'] == 1
    assert any('# reviewed' in line for line in files['radiologs_rca_engine.py']['lines'])


def test_the_results_of_two_versions_are_compared_on_the_days_processed(tmp_path):
    stage2 = '''import argparse, csv, os
p = argparse.ArgumentParser(); p.add_argument('--input'); p.add_argument('--config'); p.add_argument('--output-dir')
a = p.parse_args()
rows = list(csv.DictReader(open(a.input)))
with open(os.path.join(a.output_dir, 'RCA_Summary.csv'), 'w', newline='') as h:
    w = csv.writer(h); w.writerow(['JoinID', 'UE', 'Campaign', 'Final_RCA_Category', 'Final_RCA_Subcategory', 'RCA_Evidence'])
    for r in rows: w.writerow([r['JoinID'], r['UE'], 'UK', 'UNKNOWN', SUB, 'x'])
'''
    for name, sub in (('V9.1', "''"), ('V9.2', "'No logfile matched' if ROW else ''")):
        folder = logic.root(tmp_path) / 'versions' / name
        (folder / 'files').mkdir(parents=True)
        for script in logic.PIPELINE_SCRIPTS:
            (folder / 'files' / script).write_text('print(1)\n')
        (folder / 'files' / logic.STAGE2_SCRIPT).write_text(stage2.replace('SUB', sub.replace('ROW', "r['JoinID'] == '0x1'")))
        (folder / 'manifest.json').write_text('{}')
    day = tmp_path / 'OUTPUT' / 'days' / '2026-11-18'
    day.mkdir(parents=True)
    with (day / 'Consolidated_Dataset.csv').open('w', newline='') as handle:
        csv.writer(handle).writerows([['JoinID', 'UE'], ['0x1', 'A'], ['0x2', 'A']])
    assert logic.comparable_days(tmp_path / 'OUTPUT') == ['2026-11-18']
    result = logic.compare_results(tmp_path, tmp_path / 'OUTPUT', tmp_path / 'rules.json', ['2026-11-18'], 'V9.1', 'V9.2', tmp_path / 'work')
    assert (result['calls'], result['changed']) == (2, 1)
    assert result['changes'][0]['join_id'] == '0x1' and result['changes'][0]['new'] == 'UNKNOWN · No logfile matched'
    assert {(item['old'], item['new'], item['count']) for item in result['transitions']} == {
        ('UNKNOWN', 'UNKNOWN · No logfile matched', 1), ('UNKNOWN', 'UNKNOWN', 1)}


def test_the_page_shows_the_versions_and_only_editors_edit(client):
    login(client)
    page = client.get('/radiologs-rca/logic')
    assert page.status_code == 200 and 'V1.1' in page.text and 'V1.2' in page.text and 'Create New Version' in page.text
    assert 'radiologs_rca_engine.py' in client.get('/radiologs-rca/logic/files?version=V1.1').json()['files']
    changes = client.get('/radiologs-rca/logic/diff?old=V1.1&new=V1.2').json()['files']
    assert {item['file'] for item in changes} >= {'radiologs_rca_engine.py', 'VERSION'}
    # The access of each user: a user given Edit, the admin taken away, an unknown user left out, a super-admin unchanged.
    core.repository.create_user('yuri2', 'secret123', 'user-viewer')
    saved = client.post('/radiologs-rca/logic/settings', data={'access__admin': 'none', 'access__super': 'none',
                                                               'add_user': 'yuri2', 'add_level': 'edit'}, follow_redirects=False)
    assert saved.status_code == 303 and logic.stored(core.repository)['access'] == {'admin': 'none', 'yuri2': 'edit'}
    rows = {item['username']: item for item in core.radiologs_rca_logic_access()['rows']}
    assert rows['super']['level'] == 'edit' and rows['super']['fixed'] and rows['yuri2']['level'] == 'edit' and 'admin' not in rows
    assert 'admin' in {item['username'] for item in core.radiologs_rca_logic_access()['others']}
    assert 'Access To RCA Logic' in client.get('/radiologs-rca/logic').text
    # Back to the access of their roles.
    client.post('/radiologs-rca/logic/settings', data={'access__admin': 'view', 'access__yuri2': 'none'}, follow_redirects=False)
    assert logic.stored(core.repository)['access'] == {}
    client.post('/radiologs-rca/logic/settings', data={}, follow_redirects=False)
    assert logic.stored(core.repository)['editors'] == []
    login(client, 'admin', 'admin123')
    shown = client.get('/radiologs-rca/logic')
    assert shown.status_code == 200 and 'href="/radiologs-rca/logic#top"' in shown.text and 'href="/workspace-config#top"' in shown.text
    assert client.post('/radiologs-rca/logic/draft/start', data={'base': 'V1.2'}, follow_redirects=False).status_code == 403


def test_an_editor_who_is_no_admin_opens_and_edits_the_rca_logic(client, tmp_path):
    core.repository.create_user('yuri', 'secret123', 'user-viewer')
    login(client, 'yuri', 'secret123')
    assert client.get('/radiologs-rca/logic').status_code == 403
    logic.save_state(core.repository, {**logic.stored(core.repository), 'editors': ['Yuri']})
    page = client.get('/radiologs-rca/logic')
    assert page.status_code == 200 and 'Create New Version' in page.text
    # The Config menu shows its page (and only it: Workspace Config is for the configuration roles).
    assert 'href="/radiologs-rca/logic#top"' in page.text and 'href="/workspace-config#top"' not in page.text
    started = client.post('/radiologs-rca/logic/draft/start', data={'base': 'V1.2'}, follow_redirects=False)
    assert started.status_code == 303 and 'error' not in started.headers['location']
    client.post('/radiologs-rca/logic/draft/discard', follow_redirects=False)
    # Not the settings: super-admins only.
    assert client.post('/radiologs-rca/logic/settings', data={'editors': ''}, follow_redirects=False).status_code == 403


def test_a_version_travels_as_a_zip_to_another_server(tmp_path):
    first, second = tmp_path / 'one', tmp_path / 'two'
    logic.start_draft(first, 'V1.2', 'yuri', 'V1.4')
    engine = logic.draft(first)['files']['radiologs_rca_engine.py']
    logic.save_file(first, 'radiologs_rca_engine.py', engine + '\n# V1.4\n', 'yuri')
    logic.publish(first, 'yuri', 'V1.4', 'A note')
    content = logic.export_zip(first, 'V1.4')
    manifest = logic.import_zip(second, content, 'admin')
    assert manifest['name'] == 'V1.4' and manifest['author'] == 'yuri' and manifest['note'] == 'A note'
    assert logic.version_files(second, 'V1.4')['radiologs_rca_engine.py'].endswith('# V1.4\n')
    # Not twice, and not a ZIP that is no version.
    for data in (content, b'not a zip'):
        try:
            logic.import_zip(second, data, 'admin')
            raise AssertionError('imported')
        except ValueError:
            pass
    assert logic.export_zip(second, 'V1.1')


def test_validate_finds_a_name_nothing_defines_and_the_dry_run_compares_the_new_version_with_its_base(tmp_path):
    logic.start_draft(tmp_path, 'V1.2', 'yuri', 'V1.3')
    stage2 = logic.draft(tmp_path)['files'][logic.STAGE2_SCRIPT]
    logic.save_file(tmp_path, logic.STAGE2_SCRIPT, stage2.replace('    return config\n', '    return configfff\n', 1), 'yuri')
    bad = [item for item in logic.validate(logic.draft_dir(tmp_path)) if not item['ok']]
    assert len(bad) == 1 and 'configfff is not defined' in bad[0]['detail']
    logic.save_file(tmp_path, logic.STAGE2_SCRIPT, stage2, 'yuri')
    assert all(item['ok'] for item in logic.validate(logic.draft_dir(tmp_path)))
    # The dry run reads the new version being edited as "draft".
    assert logic.version_dir(tmp_path, 'draft') == logic.draft_dir(tmp_path)
    assert logic.version_files(tmp_path, 'draft')['VERSION'].strip() == 'V1.3'


def test_a_user_with_access_to_the_rca_logic_sees_the_radiologs_rca_panel_but_not_its_settings(client):
    core.repository.create_user('yuri3', 'secret123', 'user-editor')
    user_id = next(int(row['id']) for row in core.repository.list_users() if row['username'] == 'yuri3')
    core.repository.set_user_workspace_access(user_id, [core.active_workspace.id])
    login(client, 'yuri3', 'secret123')
    page = client.get('/workspace-config').text
    assert 'id="radiologs-rca"' not in page
    logic.save_access(core.repository, {'yuri3': 'edit'})
    page = client.get('/workspace-config').text
    assert 'id="radiologs-rca"' in page and 'Open RCA Logic Editor' in page and 'href="/workspace-config#radiologs-rca"' in page
    assert 'action="/workspace-config/radiologs-rca/save"' not in page and 'data-radiologs-rca-results="technical"' not in page
    assert client.get('/workspace-config/radiologs-rca/overview').status_code == 200
    assert client.post('/workspace-config/radiologs-rca/days', data={'action': 'delete', 'days': ['2026-11-18']},
                       follow_redirects=False).status_code == 403


def test_nobody_changes_the_access_of_a_user_of_their_role_or_a_higher_one(client):
    core.repository.create_user('admin2', 'secret123', 'admin')
    core.repository.create_user('editor2', 'secret123', 'user-editor')
    assert logic.can_manage('super-admin', 'admin') and logic.can_manage('admin', 'user-editor')
    assert not logic.can_manage('admin', 'admin') and not logic.can_manage('admin', 'super-admin')
    assert not logic.can_manage('super-admin', 'super-admin') and not logic.can_manage('user-editor', 'user-viewer')
    login(client, 'admin', 'admin123')
    # An admin takes away another admin, gives a super-admin nothing, and gives a user-editor Edit: only the last counts.
    client.post('/radiologs-rca/logic/settings', data={'access__admin2': 'none', 'access__super': 'none',
                                                       'add_user': 'editor2', 'add_level': 'edit'}, follow_redirects=False)
    assert logic.stored(core.repository)['access'] == {'editor2': 'edit'}
    client.post('/radiologs-rca/logic/settings', data={'add_user': 'admin2', 'add_level': 'edit'}, follow_redirects=False)
    assert logic.stored(core.repository)['access'] == {'editor2': 'edit'}
    rows = {item['username']: item for item in core.radiologs_rca_logic_access('admin')['rows']}
    assert rows['admin2']['fixed'] and rows['super']['fixed'] and not rows['editor2']['fixed']
    assert all(item['role'] in ('user-editor', 'user-viewer') for item in core.radiologs_rca_logic_access('admin')['others'])
    # A user-editor, even an editor of the RCA logic, changes no access.
    login(client, 'editor2', 'secret123')
    assert client.post('/radiologs-rca/logic/settings', data={'access__admin': 'none'}, follow_redirects=False).status_code == 403
    login(client)
    client.post('/radiologs-rca/logic/settings', data={'access__admin2': 'edit', 'access__editor2': 'none'}, follow_redirects=False)
    assert logic.stored(core.repository)['access'] == {'admin2': 'edit'}
