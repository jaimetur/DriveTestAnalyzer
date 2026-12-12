"""The connections of the tool to the database of Smart Orchestrator: profiles, encrypted password and diagnosis."""
from __future__ import annotations

import io
import json
import socket
import stat
import zipfile

import OpenSSL.SSL
import pytest

import src.DriveTestAnalyzer as core
from src.modules.core import secret_store
from src.modules.core.app_event_details import app_event_origin, describe_app_event
from src.modules.smart_orchestrator import connector, settings

SECRET = 'S3cret-pa$$word'
FORM = {'name': 'VF3 UK', 'host': '10.1.1.45', 'port': '1433', 'database': 'VFUK_DB_5', 'username': 'tool_reader',
        'password': SECRET, 'encrypt': 'mandatory', 'trust_server_certificate': 'true', 'login_timeout': '15',
        'query_timeout': '600'}


def login(client, username='super', password='super123'):
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303


def logged(action):
    return [json.loads(row['details']) for row in core.repository.list_logs() if row['action'] == action]


def every_log_text():
    return json.dumps([dict(row) for row in core.repository.list_logs()], default=str)


class Repository:
    def __init__(self):
        self.state = {}

    def get_application_state(self, key):
        return self.state.get(key)

    def set_application_state(self, key, value):
        self.state[key] = value

    # The connections are kept in the workspace.
    get_workspace_state = get_application_state
    set_workspace_state = set_application_state


def test_a_secret_is_stored_encrypted_with_a_key_of_the_server_readable_only_by_it(tmp_path, monkeypatch):
    monkeypatch.delenv(secret_store.KEY_ENVIRONMENT_VARIABLE, raising=False)
    token = secret_store.encrypt(tmp_path, SECRET)
    assert SECRET not in token and secret_store.decrypt(tmp_path, token) == SECRET
    key_file = secret_store.key_path(tmp_path)
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    # Another server (another key) cannot read it: the password has to be entered again there.
    other = tmp_path / 'other'
    with pytest.raises(secret_store.SecretUnreadable):
        secret_store.decrypt(other, token)
    assert not secret_store.readable(other, token) and secret_store.encrypt(tmp_path, '') == ''


def test_profiles_keep_the_password_encrypted_never_show_it_and_keep_it_when_the_form_leaves_it_empty(tmp_path):
    repository = Repository()
    saved = settings.save_profile(repository, tmp_path, FORM, username='EUSER01', updated_at='2026-12-03T18:00')
    assert saved['is_default'] and saved['password_configured'] and saved['password_readable']
    assert SECRET not in json.dumps(saved) and SECRET not in repository.state[settings.STATE_KEY]
    # Saved again without a password: the saved one is kept.
    settings.save_profile(repository, tmp_path, {**FORM, 'password': '', 'database': 'VFUK_DB_4'}, profile_id=saved['id'])
    connection = settings.connection_settings(repository, tmp_path)
    assert (connection.database, connection.password, connection.encrypt, connection.trust_server_certificate) == (
        'VFUK_DB_4', SECRET, 'mandatory', True)
    # A second profile can be made the default one; deleting it gives the default back to the first.
    second = settings.save_profile(repository, tmp_path, {**FORM, 'name': 'Other', 'is_default': 'true',
                                                          'trust_server_certificate': ''})
    views = settings.profiles(repository, tmp_path)
    assert [view['name'] for view in views] == ['Other', 'VF3 UK'] and views[0]['is_default']
    assert settings.connection_settings(repository, tmp_path).trust_server_certificate is False
    assert settings.delete_profile(repository, second['id']) == 'Other'
    assert settings.profiles(repository, tmp_path)[0]['is_default']
    # Removing the password leaves the profile without one.
    settings.save_profile(repository, tmp_path, {**FORM, 'password': '', 'clear_password': 'true'}, profile_id=saved['id'])
    with pytest.raises(ValueError, match='password'):
        settings.connection_settings(repository, tmp_path)


@pytest.mark.parametrize(('change', 'message'), [
    ({'name': ''}, 'name'), ({'host': 'bad host'}, 'host'), ({'port': '70000'}, 'port'), ({'database': ''}, 'database'),
    ({'username': ''}, 'user'), ({'encrypt': 'strict'}, 'encryption'), ({'login_timeout': '0'}, 'login timeout'),
    ({'query_timeout': '5'}, 'query timeout'),
])
def test_a_profile_with_a_wrong_value_is_refused_with_what_to_correct(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        settings.save_profile(Repository(), tmp_path, {**FORM, **change})


def test_a_duplicated_profile_keeps_every_value_and_the_password_under_a_new_name_and_is_not_the_default(tmp_path):
    repository = Repository()
    saved = settings.save_profile(repository, tmp_path, FORM)
    copy = settings.duplicate_profile(repository, tmp_path, saved['id'], username='EUSER01', updated_at='2026-12-03T21:00')
    assert copy['id'] != saved['id'] and copy['name'] == 'VF3 UK (copy)' and not copy['is_default']
    assert {key: copy[key] for key in ('host', 'port', 'database', 'username', 'encrypt', 'query_timeout')} == {
        key: saved[key] for key in ('host', 'port', 'database', 'username', 'encrypt', 'query_timeout')}
    assert settings.connection_settings(repository, tmp_path, copy['id']).password == SECRET
    # A second copy takes the next free name; the default stays the first one, and any of them can be deleted.
    again = settings.duplicate_profile(repository, tmp_path, saved['id'])
    assert again['name'] == 'VF3 UK (copy 2)'
    assert settings.delete_profile(repository, saved['id']) == 'VF3 UK'
    assert [view['name'] for view in settings.profiles(repository, tmp_path)][0] in {'VF3 UK (copy)', 'VF3 UK (copy 2)'}
    with pytest.raises(ValueError, match='no longer exists'):
        settings.duplicate_profile(repository, tmp_path, saved['id'])


def test_two_profiles_cannot_share_a_name(tmp_path):
    repository = Repository()
    settings.save_profile(repository, tmp_path, FORM)
    with pytest.raises(ValueError, match='already'):
        settings.save_profile(repository, tmp_path, {**FORM, 'name': 'vf3 uk'})


SETTINGS = connector.ConnectionSettings(host='so.example', database='VFUK_DB_5', username='tool_reader', password=SECRET,
                                        login_timeout=2)


def resolver(*_args, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.1.1.45', 1433))]


class Opened:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def opener(*_args, **_kwargs):
    return Opened()


class Cursor:
    def __init__(self, answers):
        self.answers, self.rows = answers, []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params=None):
        self.rows = next((rows for marker, rows in self.answers.items() if marker in sql), [])

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows


class Connection:
    def __init__(self, answers):
        self.answers, self.closed = answers, False

    def cursor(self):
        return Cursor(self.answers)

    def close(self):
        self.closed = True


def answers(**changes):
    base = {
        'SUSER_SNAME': [('tool_reader', '16.0.4135.4', 'Standard Edition (64-bit)', 0)],
        'DB_ID': [(7, 1)], 'HAS_PERMS_BY_NAME': [(1,)],
        'WHERE name IN': [(name,) for name in connector.EXPECTED_TABLES], 'COUNT(*)': [(312,)],
        'COUNT(DISTINCT': [('2026-05-11', '2026-06-20', 120, '2026-05-11-10-20-54-0000-0798-0041-3621-S.mf')],
        'sys.databases': [('VFUK_DB_4',), ('VFUK_DB_5',)],
    }
    return {**base, **changes}


def statuses(steps):
    return {step['key']: step['status'] for step in steps}


def test_a_connection_that_works_is_ok_in_every_step_and_left_closed():
    opened = []

    def connect(settings_, database=None):
        assert database == 'master'
        opened.append(Connection(answers()))
        return opened[-1]

    steps = connector.diagnose(SETTINGS, connector=connect, resolver=resolver, opener=opener)
    assert statuses(steps) == dict.fromkeys(('dns', 'tcp', 'tls', 'login', 'database', 'read'), 'ok')
    assert '10.1.1.45' in steps[0]['detail'] and 'tool_reader' in steps[3]['detail'] and '312 tables' in steps[5]['detail']
    # What the database holds, to choose that of a campaign.
    assert 'capacity tests from 2026-05-11 to 2026-06-20 in 120 log files' in steps[5]['detail']
    assert 'Other databases the user reads: VFUK_DB_4.' in steps[5]['detail']
    assert opened[0].closed and SECRET not in json.dumps(steps)


def test_a_sysadmin_login_and_a_database_that_is_not_of_smart_orchestrator_are_warned():
    def connect(settings_, database=None):
        return Connection(answers(SUSER_SNAME=[('sa', '16.0', 'Standard', 1)], **{'WHERE name IN': [('FactTest',)]}))

    steps = connector.diagnose(SETTINGS, connector=connect, resolver=resolver, opener=opener)
    assert statuses(steps)['login'] == 'warning' and 'read access only' in steps[3]['hint']
    assert statuses(steps)['read'] == 'warning' and 'DmnTest' in steps[5]['hint']


def test_the_first_step_that_fails_says_what_to_check_and_the_next_ones_are_not_tried():
    def unknown(*_args, **_kwargs):
        raise socket.gaierror(8, 'nodename nor servname provided')

    steps = connector.diagnose(SETTINGS, resolver=unknown, opener=opener)
    assert statuses(steps) == {'dns': 'failed', 'tcp': 'skipped', 'tls': 'skipped', 'login': 'skipped',
                               'database': 'skipped', 'read': 'skipped'}
    assert 'private IP address' in steps[0]['hint']

    def dropped(*_args, **_kwargs):
        raise TimeoutError('timed out')

    steps = connector.diagnose(SETTINGS, resolver=resolver, opener=dropped)
    assert statuses(steps)['tcp'] == 'failed' and 'Security Group' in steps[1]['hint'] and 'Windows Firewall' in steps[1]['hint']


def test_a_port_where_nothing_listens_is_told_apart_from_a_port_the_firewall_drops():
    # A real socket: a port of this machine nobody listens on refuses the connection.
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    local = connector.ConnectionSettings(host='127.0.0.1', port=port, database='VFUK_DB_5', username='u', password='p',
                                         login_timeout=2)
    steps = connector.diagnose(local)
    assert statuses(steps)['tcp'] == 'failed' and 'SQL Server Configuration Manager' in steps[1]['hint']


class LoginFailed(Exception):
    msg_no = 18456


def test_encryption_and_sign_in_failures_have_their_own_hints():
    def tls_failure(settings_, database=None):
        raise OpenSSL.SSL.Error([('SSL routines', '', 'certificate verify failed')])

    steps = connector.diagnose(SETTINGS, connector=tls_failure, resolver=resolver, opener=opener)
    assert statuses(steps)['tls'] == 'failed' and statuses(steps)['login'] == 'skipped'
    assert 'Trust Server Certificate' in steps[2]['hint']

    def rejected(settings_, database=None):
        raise LoginFailed("Login failed for user 'tool_reader'.", None)

    steps = connector.diagnose(SETTINGS, connector=rejected, resolver=resolver, opener=opener)
    assert statuses(steps)['tls'] == 'ok' and statuses(steps)['login'] == 'failed' and statuses(steps)['database'] == 'skipped'
    assert 'user or the password' in steps[3]['hint'] and steps[3]['detail'] == "Login failed for user 'tool_reader'."


def test_a_database_that_does_not_exist_or_cannot_be_read_is_reported():
    steps = connector.diagnose(SETTINGS, connector=lambda *_a, **_k: Connection(answers(DB_ID=[(None, None)])),
                               resolver=resolver, opener=opener)
    assert statuses(steps)['database'] == 'failed' and 'VFUK_DB_5' in steps[4]['detail'] and statuses(steps)['read'] == 'skipped'
    steps = connector.diagnose(SETTINGS, connector=lambda *_a, **_k: Connection(answers(HAS_PERMS_BY_NAME=[(0,)])),
                               resolver=resolver, opener=opener)
    assert statuses(steps)['read'] == 'failed' and 'db_datareader' in steps[5]['hint']


def test_the_connection_uses_tls_as_configured(monkeypatch):
    calls = []
    monkeypatch.setattr(connector.pytds, 'connect', lambda **kwargs: calls.append(kwargs))
    connector.connect(SETTINGS)
    connector.connect(connector.ConnectionSettings(**{**SETTINGS.__dict__, 'trust_server_certificate': False, 'encrypt': 'optional'}))
    trusted, checked = calls
    assert trusted['validate_host'] is False and trusted['enc_login_only'] is False and trusted['readonly'] and trusted['autocommit']
    assert checked['validate_host'] is True and checked['enc_login_only'] is True and checked['cafile'].endswith('.pem')
    # Trust Server Certificate gives a context that accepts the self-signed certificate of SQL Server.
    context = connector.pytds_tls.create_context(trusted['cafile'])
    assert context.get_verify_mode() == OpenSSL.SSL.VERIFY_NONE


def test_admins_save_and_test_connections_without_the_password_ever_leaving_the_server(client, monkeypatch):
    login(client)
    saved = client.post('/workspace-config/smart-orchestrator', data=FORM, follow_redirects=False)
    assert saved.status_code == 303 and 'notice=' in saved.headers['location'] and saved.headers['location'].endswith('#smart-orchestrator')
    profile = settings.profiles(core.repository, core.application_config_dir)[0]
    # The notice shows in the panel of Smart Orchestrator, with the connection saved open.
    page = client.get(saved.headers['location'].split('#')[0]).text
    panel = page[page.index('id="smart-orchestrator" data-smart-orchestrator'):]
    assert 'Smart Orchestrator connection VF3 UK saved.' in panel and '<details class="so-connection" open>' in panel
    page = client.get('/workspace-config').text
    assert 'id="smart-orchestrator"' in page and 'VFUK_DB_5' in page and SECRET not in page
    assert 'id="smart-orchestrator"' not in client.get('/admin').text
    assert 'Saved · leave empty to keep it' in page

    tested = []

    def diagnose(connection):
        tested.append(connection)
        return [{'key': 'dns', 'label': 'Host name', 'status': 'ok', 'detail': '', 'hint': '', 'elapsed_ms': 1},
                {'key': 'tcp', 'label': 'Network', 'status': 'failed', 'detail': 'No answer', 'hint': 'Security Group',
                 'elapsed_ms': 2000}]

    monkeypatch.setattr(connector, 'diagnose', diagnose)
    # The form is tested as it is (another database, not saved), with the saved password.
    result = client.post('/workspace-config/smart-orchestrator/test',
                         data={**FORM, 'profile_id': profile['id'], 'password': '', 'database': 'VFUK_DB_6'}).json()
    assert result['ok'] is False and result['steps'][1]['hint'] == 'Security Group'
    assert (tested[0].database, tested[0].password) == ('VFUK_DB_6', SECRET)
    assert logged('smart_orchestrator_connection_test_failed')[0]['steps'][1]['status'] == 'failed'
    event = next(row for row in core.repository.list_logs() if row['action'] == 'smart_orchestrator_connection_test_failed')
    assert describe_app_event(event['action'], json.loads(event['details'])) == (
        'Smart Orchestrator connection VF3 UK tested (10.1.1.45:1433, database VFUK_DB_6, user tool_reader): network failed: No answer')
    assert app_event_origin(event['action'], json.loads(event['details'])) == 'module:config'
    assert logged('smart_orchestrator_connection_saved')[0]['database'] == 'VFUK_DB_5'
    # Nothing the tool records, nor the configuration export, carries the password; the key never leaves the server.
    assert SECRET not in every_log_text()
    archive, _name = core.build_export_archive('config')
    with zipfile.ZipFile(io.BytesIO(archive)) as package:
        names = package.namelist()
        assert 'config/application.db' in names and f'config/{secret_store.KEY_FILE}' not in names
        assert not any(SECRET.encode() in package.read(name) for name in names)

    # Duplicate makes a copy and opens it; each connection has Duplicate and Delete in its header too.
    duplicated = client.post('/workspace-config/smart-orchestrator/duplicate', data={'profile_id': profile['id']}, follow_redirects=False)
    copy = next(view for view in settings.profiles(core.repository, core.application_config_dir) if view['id'] != profile['id'])
    assert copy['name'] == 'VF3 UK (copy)' and f"profile={copy['id']}" in duplicated.headers['location']
    assert logged('smart_orchestrator_connection_duplicated')[0]['source_profile_id'] == profile['id']
    page = client.get('/workspace-config').text
    assert f'form="so-duplicate-{copy["id"]}"' in page and f'form="so-delete-{copy["id"]}"' in page
    assert client.post('/workspace-config/smart-orchestrator/delete', data={'profile_id': copy['id']}, follow_redirects=False).status_code == 303

    deleted = client.post('/workspace-config/smart-orchestrator/delete', data={'profile_id': profile['id']}, follow_redirects=False)
    assert 'notice=' in deleted.headers['location'] and settings.profiles(core.repository, core.application_config_dir) == []
    assert logged('smart_orchestrator_connection_deleted')[0]['name'] == 'VF3 UK'


def test_only_admins_change_or_test_the_connections(client):
    core.repository.create_user('editor', 'editor123', 'user-editor')
    login(client, 'editor', 'editor123')
    page = client.get('/application-config').text
    assert 'id="smart-orchestrator"' not in page and 'action="/workspace-config/smart-orchestrator"' not in page
    core.repository.set_user_workspace_access(
        next(int(row['id']) for row in core.repository.list_users() if row['username'] == 'editor'), [core.active_workspace.id])
    page = client.get('/workspace-config').text
    assert 'id="smart-orchestrator"' not in page and 'action="/workspace-config/smart-orchestrator"' not in page
    assert client.get('/admin').status_code == 403
    assert client.post('/workspace-config/smart-orchestrator', data=FORM, follow_redirects=False).status_code == 403
    assert client.post('/workspace-config/smart-orchestrator/test', data=FORM).status_code == 403
    assert client.post('/workspace-config/smart-orchestrator/duplicate', data={'profile_id': 'x'}, follow_redirects=False).status_code == 403


def test_a_workspace_is_measured_by_one_thread_and_its_last_size_survives_a_restart(tmp_path, monkeypatch):
    root = tmp_path / 'workspace'
    root.mkdir()
    (root / 'data.bin').write_bytes(b'x' * 4096)
    workspace = type('Workspace', (), {'database_path': root / 'workspace.db'})()
    walks = []
    original = core._directory_disk_usage

    def walk(path):
        walks.append(path)
        return original(path)

    monkeypatch.setattr(core, '_directory_disk_usage', walk)
    monkeypatch.setattr(core, '_workspace_size_cache', {})
    monkeypatch.setattr(core, '_workspace_cache_size_cache', {})
    monkeypatch.setattr(core, '_workspace_sizes_loaded', True)
    # Never measured: shown as "…" while one thread measures it, however many pages ask.
    sizes = [core.workspace_disk_usage(workspace) for _ in range(5)]
    assert core.workspace_disk_usage(workspace, wait=True) == 4096 and len(walks) == 1
    assert set(sizes) <= {core.UNKNOWN_SIZE, 4096} and core.format_workspace_size(core.UNKNOWN_SIZE) == '…'
    # Out of date (files changed): the last size is shown at once and measured again in the background.
    (root / 'more.bin').write_bytes(b'x' * 4096)
    core.invalidate_workspace_size_cache(root)
    assert core.workspace_disk_usage(workspace) == 4096
    assert core.workspace_disk_usage(workspace, wait=True) == 8192
    # After a restart the size saved is shown without walking the workspace first.
    monkeypatch.setattr(core, '_workspace_size_cache', {})
    monkeypatch.setattr(core, '_workspace_sizes_loaded', False)
    walks.clear()
    assert core.workspace_disk_usage(workspace) == 8192
    core.workspace_disk_usage(workspace, wait=True)


def test_the_connections_of_the_server_move_to_the_workspaces_that_use_smart_orchestrator():
    server, uses, other = Repository(), Repository(), Repository()
    server.state[settings.STATE_KEY] = json.dumps({'profiles': [{'id': 'a1', 'name': 'VF3 UK'}], 'default': 'a1'})
    workspace = type('Workspace', (), {'name': 'UK'})()
    taken = settings.migrate(server, [(workspace, uses, True), (type('Workspace', (), {'name': 'GE'})(), other, False)])
    assert taken == ['UK'] and json.loads(uses.state[settings.STATE_KEY])['default'] == 'a1'
    assert settings.STATE_KEY not in other.state and server.state[settings.STATE_KEY] == ''
    # Once: nothing left on the server.
    assert settings.migrate(server, [(workspace, other, True)]) == []
