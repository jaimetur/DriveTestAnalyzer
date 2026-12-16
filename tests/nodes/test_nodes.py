"""Workspaces on several servers (src/modules/nodes, ticket #244): what the portal keeps and tells, and what a node does.

The node of these tests is a second control database of this process; what it asks the portal goes to the application of
the test, as a request, with the credentials of the node."""
from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import src.DriveTestAnalyzer as core
from src.modules.core.repository import Repository
from src.modules.nodes import agent, registry

UID = 'a' * 32
OTHER = 'b' * 32


def login(client, username='super', password='super123'):
    client.cookies.clear()
    assert client.post('/login', data={'username': username, 'password': password}, follow_redirects=False).status_code == 303


def user_id(username):
    return next(int(row['id']) for row in core.repository.list_users() if row['username'] == username)


@pytest.fixture
def node(client):
    """A node registered in the portal, with its secret and a call in its name."""
    registry.forget_accounts()
    login(client)
    answer = client.post('/api/super-admin/nodes', json={'name': 'Germany', 'url': 'https://ge.example.com/'})
    assert answer.status_code == 200, answer.text
    registered, secret = answer.json()['node'], answer.json()['secret']
    basic = 'Basic ' + base64.b64encode(f"{registered['client_id']}:{secret}".encode()).decode()

    def call(**message):
        registry.forget_accounts()
        return client.post('/api/nodes/v1/heartbeat', json={'version': '1', 'workspaces': [], **message}, headers={'Authorization': basic})
    return SimpleNamespace(**registered, secret=secret, basic=basic, call=call)


def test_a_node_is_registered_once_and_calls_with_its_secret(client, node):
    assert node.url == 'https://ge.example.com' and node.status == 'waiting' and node.client_id == 'dta-node-germany'
    assert client.post('/api/super-admin/nodes', json={'name': 'germany', 'url': 'https://x.example.com'}).status_code == 400
    assert client.post('/api/super-admin/nodes', json={'name': 'Spain', 'url': 'https://x.example.com/path'}).status_code == 400
    assert client.post('/api/nodes/v1/heartbeat', json={}).status_code == 401
    wrong = 'Basic ' + base64.b64encode(f'{node.client_id}:nothing'.encode()).decode()
    assert client.post('/api/nodes/v1/heartbeat', json={}, headers={'Authorization': wrong}).status_code == 401
    assert node.call(workspaces=[{'uid': UID, 'name': 'GE', 'size_bytes': 5}]).status_code == 200
    [shown] = client.get('/api/super-admin/nodes').json()['nodes']
    assert shown['status'] == 'online' and [item['name'] for item in shown['workspaces']] == ['GE'] and 'secret' not in json.dumps(shown)
    # Off: neither its calls nor its workspaces count. A new secret: the former one stops working.
    assert client.put('/api/super-admin/nodes/germany', json={'active': False}).json()['node']['status'] == 'off'
    assert node.call().status_code == 401 and registry.remote_workspaces(core.repository) == []
    client.put('/api/super-admin/nodes/germany', json={'active': True})
    assert node.call().status_code == 200
    assert client.post('/api/super-admin/nodes/germany/secret').json()['secret'] != node.secret and node.call().status_code == 401
    assert client.delete('/api/super-admin/nodes/germany').status_code == 200
    assert client.get('/api/super-admin/nodes').json()['nodes'] == []
    # Only super-admins see and change them.
    login(client, 'admin', 'admin123')
    assert client.get('/api/super-admin/nodes').status_code == 403


def test_a_node_is_told_only_the_accounts_that_may_enter_it_and_never_a_password(client, node):
    workspaces = [{'uid': UID, 'name': 'GE', 'size_bytes': 5}]
    names = lambda answer: sorted(user['username'] for user in answer['accounts']['users'])
    first = node.call(workspaces=workspaces).json()
    assert names(first) == ['super']
    demo = core.repository.get_user('demo')
    core.repository.set_user_workspace_access(user_id('demo'), [registry.workspace_key(UID)])
    second = node.call(workspaces=workspaces, accounts_mark=first['accounts_mark']).json()
    assert names(second) == ['demo', 'super']
    given = next(user for user in second['accounts']['users'] if user['username'] == 'demo')
    assert given['workspaces'] == [UID] and given['password_hash'] == registry.NO_PASSWORD
    assert demo.password_hash not in json.dumps(second) and 'last_login_at' not in given
    # The same accounts again: not sent. A workspace of another node says nothing to this one.
    assert node.call(workspaces=workspaces, accounts_mark=second['accounts_mark']).json()['accounts'] is None
    core.repository.set_user_workspace_access(user_id('demo'), [registry.workspace_key(OTHER)])
    assert names(node.call(workspaces=workspaces).json()) == ['super']


def test_the_portal_sends_a_user_to_the_node_of_a_workspace_it_may_open(client, node):
    node.call(workspaces=[{'uid': UID, 'name': 'GE', 'size_bytes': 5}])
    opened = client.get(f'/nodes/open/{UID}', follow_redirects=False)
    assert opened.status_code == 303 and opened.headers['location'] == f'https://ge.example.com/node/open?workspace={UID}'
    login(client, 'demo', 'demo123')
    assert client.get(f'/nodes/open/{UID}', follow_redirects=False).status_code == 404
    core.repository.set_user_workspace_access(user_id('demo'), [registry.workspace_key(UID)])
    assert client.get(f'/nodes/open/{UID}', follow_redirects=False).status_code == 303


def test_a_node_takes_the_accounts_of_its_portal_and_ends_the_sessions_of_those_gone(client, node, tmp_path):
    local = Repository(tmp_path / 'node.db', global_db_path=tmp_path / 'application.db')
    local.initialize()
    local.create_user('leftover', 'a-password-1', 'user-editor')
    workspace = SimpleNamespace(uid=UID, id='here-1', name='GE')
    group = core.repository.save_workspace_group(None, 'Germans', '', [registry.workspace_key(UID)])
    core.repository.set_user_workspace_groups(user_id('demo'), [group])
    ended = []
    apply = lambda payload: agent.apply_accounts(local, payload, [workspace], ended.append)
    answer = node.call(workspaces=[{'uid': UID, 'name': 'GE', 'size_bytes': 1}]).json()
    apply(answer['accounts'])
    assert local.get_user('demo').active and local.user_has_workspace_access('demo', 'here-1')
    # The accounts the node had of its own enter no more, and nobody signs in with a password there.
    assert not local.get_user('leftover').active and 'leftover' in ended
    assert local.get_user('demo').password_hash == registry.NO_PASSWORD
    # Out of the group: the access and the session end.
    ended.clear()
    core.repository.delete_workspace_group(group)
    apply(node.call(workspaces=[{'uid': UID, 'name': 'GE', 'size_bytes': 1}]).json()['accounts'])
    assert ended == ['demo'] and not local.get_user('demo').active and not local.user_has_workspace_access('demo', 'here-1')


def test_the_users_signed_out_in_the_portal_are_told_to_the_nodes_once(client, node):
    since = node.call().json()['sign_outs_until']
    core.end_user_sessions('demo')
    answer = node.call(sign_outs_since=since).json()
    assert answer['sign_outs'] == ['demo']
    assert node.call(sign_outs_since=answer['sign_outs_until']).json()['sign_outs'] == []


def test_a_user_signs_in_to_a_node_through_the_portal(client, node, monkeypatch):
    """The whole way: the node sends the browser to the portal, which gives it a code, and the node opens its own session.
    (Both are this application: the node settings are on only while it acts as the node.)"""
    login(client)
    settings = {'DTA_PORTAL_URL': 'http://testserver', 'DTA_NODE_CLIENT_ID': node.client_id, 'DTA_NODE_SECRET': node.secret}
    core.repository.get_user('super')
    client.put('/api/super-admin/nodes/germany', json={'url': 'http://testserver'})

    def as_node(on: bool) -> None:
        for name, value in settings.items():
            monkeypatch.setenv(name, value) if on else monkeypatch.delenv(name, raising=False)

    def portal(method, path, *, form=None, body=None):
        as_node(False)
        answer = client.request(method, path, data=form, json=body, headers={'Authorization': node.basic})
        as_node(True)
        if answer.status_code != 200:
            raise agent.PortalUnavailable(answer.text)
        return answer.json()
    monkeypatch.setattr(agent, '_request', portal)
    as_node(True)
    uid = core.active_workspace.uid
    portal_session = client.cookies.get(core.SESSION_COOKIE)
    client.cookies.delete(core.SESSION_COOKIE)
    # No password is taken by a node.
    assert client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False).status_code == 403
    assert client.get('/login', follow_redirects=False).headers['location'] == '/node/sign-in'
    to_sign_in = client.get(f'/node/open?workspace={uid}', follow_redirects=False).headers['location']
    to_portal = client.get(to_sign_in, follow_redirects=False).headers['location']
    assert to_portal.startswith('http://testserver/oauth/authorize?')
    as_node(False)
    client.cookies.set(core.SESSION_COOKIE, portal_session)
    back = client.get(to_portal, follow_redirects=False).headers['location']
    assert urlsplit(back).path == '/node/callback' and parse_qs(urlsplit(back).query)['code']
    as_node(True)
    client.cookies.delete(core.SESSION_COOKIE)
    signed_in = client.get(back, follow_redirects=False)
    assert signed_in.status_code == 303 and signed_in.headers['location'] == f'/node/open?workspace={uid}', signed_in.text
    assert client.get(signed_in.headers['location'], follow_redirects=False).headers['location'] == '/workspace'
    # The code works once, and only in the browser that began.
    client.cookies.clear()
    assert client.get(back, follow_redirects=False).status_code == 400


def test_a_node_goes_on_without_its_portal(monkeypatch, client):
    monkeypatch.setenv('DTA_PORTAL_URL', 'http://127.0.0.1:9')
    monkeypatch.setenv('DTA_NODE_CLIENT_ID', 'dta-node-x')
    monkeypatch.setenv('DTA_NODE_SECRET', 'x')
    monkeypatch.setattr(agent, 'TIMEOUT_SECONDS', 0.5)
    with pytest.raises(agent.PortalUnavailable):
        core.call_portal_now()
    assert agent.status()['error'] and core.repository.get_user('demo').active


def test_the_pages_offer_the_workspaces_of_the_nodes_and_users_access_gives_them(client, node):
    node.call(workspaces=[{'uid': UID, 'name': 'GE', 'size_bytes': 5}])
    login(client)
    page = client.get('/super-admin').text
    assert 'data-nodes-panel' in page and 'GE · Germany' in page and f'value="{registry.workspace_key(UID)}"' in page
    assert f'href="/nodes/open/{UID}"' in page and 'On other servers' in page
    account = core.repository.get_user_by_id(user_id('demo'))
    assert core.granted_workspace_group_workspaces(core.SessionUser('super', 'super-admin'), [], [registry.workspace_key(UID), 'nothing']) \
        == [registry.workspace_key(UID)]
    core.repository.set_user_workspace_access(int(account['id']), [registry.workspace_key(UID)])
    assert 'GE · Germany' in core.user_account_state(account)['workspaces']
    # Without access it is not offered.
    login(client, 'admin', 'admin123')
    assert f'/nodes/open/{UID}' not in client.get('/workspace').text


def wait_for(check, seconds=30.0):
    import time
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def moving(client, node, monkeypatch):
    """A workspace of the portal with content, about to move to the node."""
    from src.modules.nodes import moves
    monkeypatch.setattr(core, 'sleep', lambda _seconds: None)
    workspace = core.workspace_registry.create('Travels')
    core.activate_workspace(workspace.id)
    Repository(workspace.database_path, core.repository.global_db_path).set_workspace_state('kept', 'yes')
    (workspace.input_dir / 'a.csv').parent.mkdir(parents=True, exist_ok=True)
    (workspace.input_dir / 'a.csv').write_text('x', encoding='utf-8')
    core.repository.set_user_workspace_access(user_id('demo'), [workspace.id])
    node.call()
    workspace = core.workspace_registry.get(workspace.id)
    asked = client.post('/api/super-admin/moves', json={'uid': workspace.uid, 'target': 'germany'})
    assert asked.status_code == 200, asked.text
    move_id = asked.json()['move']['id']
    assert wait_for(lambda: moves.get_move(core.repository, move_id)['status'] in ('ready', 'failed'))
    move = moves.get_move(core.repository, move_id)
    assert move['status'] == 'ready', move['detail']
    say = lambda step, **body: client.post(f'/api/nodes/v1/moves/{move_id}/{step}', json=body, headers={'Authorization': node.basic})
    return SimpleNamespace(moves=moves, id=move_id, move=move, workspace=workspace, say=say)


def test_a_workspace_moves_to_a_node_only_when_its_copy_is_whole(client, node, moving):
    moves, workspace = moving.moves, moving.workspace
    # Closed for everyone while it moves.
    assert workspace.id not in {item.id for item in core.workspace_registry.list()}
    with pytest.raises(ValueError, match='being moved'):
        core.activate_workspace(workspace.id)
    assert client.post('/api/super-admin/moves', json={'uid': workspace.uid, 'target': 'germany'}).status_code == 404
    [order] = node.call().json()['moves']
    assert order['action'] == 'receive' and order['uid'] == workspace.uid
    package = client.get(f'/api/nodes/v1/moves/{moving.id}/package', headers={'Authorization': node.basic})
    assert package.status_code == 200 and len(package.content) == order['size_bytes']
    assert client.get(f'/api/nodes/v1/moves/{moving.id}/package').status_code == 401
    held = json.loads(moves.get_move(core.repository, moving.id)['inventory_json'])
    assert held['files']['input'] == [1, 1] and held['tables']['datasets'] == 0
    assert moving.say('receiving').status_code == 200
    assert moving.say('received', inventory=held).json() == {'whole': True}
    # It is of the node now, with the same accesses; the copy left stays closed until it is deleted.
    key = registry.workspace_key(workspace.uid)
    assert core.repository.user_has_workspace_access('demo', key) and not core.repository.user_has_workspace_access('demo', workspace.id)
    assert [item['name'] for item in registry.remote_workspaces(core.repository)] == ['Travels']
    state = client.get('/api/super-admin/nodes').json()
    assert state['moves'][0]['step'] == 'Moved' and [item['name'] for item in state['copies']] == ['Travels']
    assert workspace.database_path.is_file()
    assert client.delete(f'/api/super-admin/moves/copies/{workspace.uid}').status_code == 200
    assert not workspace.database_path.exists() and core.repository.user_has_workspace_access('demo', key)


def test_a_copy_that_is_not_whole_leaves_the_workspace_open_where_it_was(client, node, moving):
    moves, workspace = moving.moves, moving.workspace
    held = json.loads(moves.get_move(core.repository, moving.id)['inventory_json'])
    held['files']['input'] = [0, 0]
    assert moving.say('received', inventory=held).json() == {'whole': False}
    failed = moves.get_move(core.repository, moving.id)
    assert failed['status'] == 'failed' and 'input files' in failed['detail']
    assert workspace.id in {item.id for item in core.workspace_registry.list()}
    assert core.repository.user_has_workspace_access('demo', workspace.id)
    assert core.activate_workspace(workspace.id).id == workspace.id
    assert not moves.package_path(core.export_package_dir(), moving.id).exists() and moving.say('receiving').status_code == 409


def test_a_package_is_taken_with_the_name_and_identity_of_its_workspace(client, node, moving):
    """What a node does with the package: here the same server, once the first copy is out of the way."""
    moves, workspace = moving.moves, moving.workspace
    package = moves.package_path(core.export_package_dir(), moving.id)
    core.workspace_registry.set_status(workspace.id, 'moved')
    with pytest.raises(ValueError, match='whole'):
        spoiled = package.with_name('spoiled.zip')
        spoiled.write_bytes(package.read_bytes()[:-5])
        moves.take(core, workspace.uid, spoiled, moving.move['sha256'])
    taken = moves.take(core, workspace.uid, package, moving.move['sha256'])
    assert moves.differences(json.loads(moving.move['inventory_json']), taken['inventory']) == []
    here = core.workspace_registry.get(taken['workspace_id'])
    assert (here.name, here.uid, here.status) == ('Travels', workspace.uid, 'ready')
    assert Repository(here.database_path, core.repository.global_db_path).get_workspace_state('kept') == 'yes'
    # The copy that had stayed here when it left is gone.
    assert core.workspace_registry.list_away() == []


def test_the_portal_reads_its_keys_once_for_many_sign_ins(client, monkeypatch):
    from src.modules.integration import tokens
    tokens.forget_keys()
    reads = []
    read = tokens._read_signing_key
    monkeypatch.setattr(tokens, '_read_signing_key', lambda *args: reads.append(1) or read(*args))
    made = [tokens.issue(core.repository, core.application_config_dir, 'http://portal', {'sub': 'super'}) for _ in range(5)]
    assert len(reads) == 1 and all(tokens.verify(core.repository, token)['sub'] == 'super' for token in made)
    # Another process made a new key after this one read them: they are read again before refusing its tokens.
    tokens._kept[(str(core.repository.global_db_path), 'public')] = (tokens.time.monotonic(), {})
    assert tokens.verify(core.repository, made[0])['sub'] == 'super'


def test_an_open_page_without_a_session_does_not_keep_asking_the_portal(client, monkeypatch):
    monkeypatch.setenv('DTA_PORTAL_URL', 'http://portal.test')
    monkeypatch.setenv('DTA_NODE_CLIENT_ID', 'dta-node-germany')
    monkeypatch.setenv('DTA_NODE_SECRET', 'secret')
    client.cookies.clear()
    asked = client.get('/node/sign-in', headers={'Sec-Fetch-Mode': 'cors'}, follow_redirects=False)
    opened = client.get('/node/sign-in', headers={'Sec-Fetch-Mode': 'navigate'}, follow_redirects=False)
    assert asked.status_code == 401
    assert opened.status_code == 303 and opened.headers['location'].startswith('http://portal.test/oauth/authorize?')


def test_a_copy_that_does_not_arrive_whole_in_the_portal_goes(client, node, moving):
    """From a node to the portal: the workspace is open in the node again, and the portal keeps nothing of it."""
    moves, workspace = moving.moves, moving.workspace
    package, sent = moves.package_path(core.export_package_dir(), moving.id), json.loads(moving.move['inventory_json'])
    kept = package.with_name('kept.zip')
    kept.write_bytes(package.read_bytes())
    core.workspace_registry.delete(workspace.id, delete_files=True)
    moves.update(core.repository, moving.id, status='failed')
    node.call(workspaces=[{'uid': workspace.uid, 'name': 'Travels', 'size_bytes': 1}])
    sent['files']['input'] = [2, 2]
    back = moves.create(core.repository, uid=workspace.uid, name='Travels', source='germany', target='portal', created_by='super')
    kept.replace(moves.package_path(core.export_package_dir(), back['id']))
    moves.packed(core, back, {'inventory': sent, 'size_bytes': 1, 'sha256': moving.move['sha256']})
    assert wait_for(lambda: moves.get_move(core.repository, back['id'])['status'] in ('done', 'failed'))
    assert 'input files' in moves.get_move(core.repository, back['id'])['detail']
    assert wait_for(lambda: core.workspace_of_identity(workspace.uid) is None)
    assert [order['action'] for order in node.call().json()['moves'] if order['id'] == back['id']] == ['reopen']


def test_the_table_of_a_cdr_in_its_copy_counts_the_same_in_both_databases(monkeypatch, tmp_path):
    """The connections of PostgreSQL give the rows of the copy for an emptied table: the count asks for the table as it is."""
    import sqlite3
    from src.modules.core import workspace_store
    from src.modules.nodes import moves
    asked = []

    class Giving(sqlite3.Connection):
        def write_cdr_tables(self):
            asked.append(True)
    database = tmp_path / 'workspace.db'
    with sqlite3.connect(database) as made:
        made.execute('CREATE TABLE dataset_rows_1 (a)')
    monkeypatch.setattr(workspace_store, 'connect', lambda path, **_: sqlite3.connect(path, factory=Giving))
    held = moves.inventory(SimpleNamespace(database_path=database, input_dir=tmp_path / 'input', output_dir=tmp_path / 'output'))
    assert asked and held['tables'] == {'dataset_rows_1': 0}


def test_a_node_is_told_only_the_customers_and_tools_of_its_workspaces(client, node, tmp_path):
    from src.modules.integration import customers, store, tool_access
    node.call(workspaces=[{'uid': UID, 'name': 'GE', 'size_bytes': 5}])
    customers.initialize(core)
    for letter, uid in (('a', UID), ('b', core.active_workspace.uid)):
        customer = customers.create_customer(core.repository, name=f'Customer {letter}', by='super')['customer_id']
        customers.assign_workspace(core, uid, customer, 'super')
        store.create_client(core.repository, core.application_config_dir, client_id=f'etna-{letter}', name='ETNA', tool='etna', created_by='super',
                            customer_id=customer, webhook_url=f'https://etna-{letter}.example.com/hook')
    core.repository.set_user_workspace_access(user_id('demo'), [registry.workspace_key(UID)])
    tool_access.set_user_tools(core.repository, 'demo', {'dt-analyzer': '', 'etna': ''}, 'super')
    told = node.call(workspaces=[{'uid': UID, 'name': 'GE', 'size_bytes': 5}]).json()['accounts']
    assert [item['client_id'] for item in told['platform']['clients']] == ['etna-a'] and told['platform']['workspaces'] == {UID: 'customer-a'}
    assert 'customer-b' not in json.dumps(told) and 'etna-b' not in json.dumps(told) and 'secret_hash' not in json.dumps(told)
    # The node keeps it, with its own key for the secret of the webhooks, and opens DT Analyzer to its users.
    local = Repository(tmp_path / 'node.db', global_db_path=tmp_path / 'application.db')
    local.initialize()
    apply = lambda payload: agent.apply_accounts(local, payload, [SimpleNamespace(uid=UID, id='here-1', name='GE')], lambda _name: None, tmp_path)
    apply(told)
    assert tool_access.has_tool(local, 'demo', 'user-editor', 'dt-analyzer') and tool_access.has_tool(local, 'demo', 'user-editor', 'etna')
    kept = store.get_client(local, 'etna-a')
    assert kept['customer_id'] == 'customer-a' and store.check_client(local, 'etna-a', 'portal') is None
    assert store.webhook_secret(local, tmp_path, 'etna-a') == store.webhook_secret(core.repository, core.application_config_dir, 'etna-a')
    with local.global_connection() as conn:
        conn.execute("UPDATE integration_clients SET webhook_cursor = 7 WHERE client_id = 'etna-a'")
    apply(told)
    assert store.get_client(local, 'etna-a')['webhook_cursor'] == 7
    # Taken away in the portal, they are gone there too.
    store.update_client(core.repository, 'etna-a', active=False)
    tool_access.set_user_tools(core.repository, 'demo', {'dt-analyzer': ''}, 'super')
    apply(node.call(workspaces=[{'uid': UID, 'name': 'GE', 'size_bytes': 5}]).json()['accounts'])
    assert store.get_client(local, 'etna-a') is None and not tool_access.has_tool(local, 'demo', 'user-editor', 'etna')


def test_a_node_takes_the_tokens_of_its_portal_and_gives_none(client, monkeypatch):
    from src.modules.integration import customers, store, tokens
    customer = customers.customer_of_workspace(core, core.active_workspace.name)
    secret = store.create_client(core.repository, core.application_config_dir, client_id='etna-node', name='ETNA', tool='etna', created_by='super', customer_id=customer)
    form = {'grant_type': 'client_credentials', 'client_id': 'etna-node', 'client_secret': secret}
    token = client.post('/oauth/token', data=form).json()['access_token']
    monkeypatch.setenv('DTA_PORTAL_URL', 'http://portal.test')
    monkeypatch.setenv('DTA_NODE_CLIENT_ID', 'dta-node-germany')
    monkeypatch.setenv('DTA_NODE_SECRET', 'secret')
    asked = []
    jwks = tokens.jwks(core.repository)
    monkeypatch.setattr(agent, '_request', lambda method, path, **_: asked.append(path) or jwks)
    monkeypatch.setattr(agent, '_keys', {'at': 0.0, 'keys': {}})
    headers = {'Authorization': f'Bearer {token}'}
    for _ in range(3):
        assert [item['name'] for item in client.get('/api/v1/integration/catalog', headers=headers).json()['workspaces']] == [core.active_workspace.name]
    assert asked == ['/oauth/jwks']
    # A made-up token is refused, and does not become a call to the portal each time.
    for _ in range(5):
        assert client.get('/api/v1/integration/catalog', headers={'Authorization': 'Bearer ' + tokens._b64(b'{"alg":"RS256","kid":"x"}') + '.e30.eA'}).status_code == 401
    assert len(asked) <= 2
    assert client.post('/oauth/token', data=form).status_code == 404 and client.get('/oauth/jwks').status_code == 404
