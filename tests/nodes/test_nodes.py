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
