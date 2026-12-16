"""Ticket #244: nothing of a customer is ever seen from another: neither by the tools of the suite, whatever their type, nor
by the users. Each workspace is a customer: A and B, each with its own ETNA and GenBox."""
from __future__ import annotations

import base64
import hashlib
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import src.DriveTestAnalyzer as core
from src.modules.integration import customers, store, tool_access, webhooks

API = '/api/v1/integration'


def login(client, username='super', password='super123'):
    client.cookies.clear()
    assert client.post('/login', data={'username': username, 'password': password}, follow_redirects=False).status_code == 303


def user_id(username):
    return next(int(row['id']) for row in core.repository.list_users() if row['username'] == username)


@pytest.fixture
def two(client):
    login(client)
    sides = {}
    for letter in 'AB':
        workspace = core.workspace_registry.create(f'Customer {letter}')
        side = SimpleNamespace(workspace=workspace, id=workspace.uid, letter=letter.lower(), headers={}, secrets={})
        for tool in ('etna', 'genbox'):
            client_id = f'{tool}-{letter.lower()}'
            secret = store.create_client(core.repository, core.application_config_dir, client_id=client_id, name=client_id, tool=tool,
                                         customer_id=side.id, created_by='super', redirect_uris=[f'https://{client_id}.example.com/back'],
                                         case_url_template=f'https://{client_id}.example.com/{{handoff_id}}')
            token = client.post('/oauth/token', data={'grant_type': 'client_credentials', 'client_id': client_id, 'client_secret': secret})
            side.headers[tool], side.secrets[tool] = {'Authorization': f"Bearer {token.json()['access_token']}"}, secret
        side.handoff = client.post(f'{API}/handoffs', json={'tool': 'etna', 'scope': {'workspace': workspace.name}}).json()
        sides[letter] = side
    client.cookies.clear()
    return SimpleNamespace(a=sides['A'], b=sides['B'])


def test_a_tool_sees_only_what_is_of_its_customer(client, two):
    etna_a, etna_b = two.a.headers['etna'], two.b.headers['etna']
    for headers, own, other in ((etna_a, two.a, two.b), (etna_b, two.b, two.a)):
        assert [item['id'] for item in client.get(f'{API}/handoffs', headers=headers).json()['items']] == [own.handoff['id']]
        assert [item['id'] for item in client.get(f'{API}/events', headers=headers).json()['items']] == [own.handoff['id']]
        assert [item['name'] for item in client.get(f'{API}/catalog', headers=headers).json()['workspaces']] == [own.workspace.name]
        assert own.handoff['id'] in client.get(f"{API}/handoffs/{own.handoff['id']}", headers=headers).json()['case_url']
        # The hand-off of the other customer does not exist for it: read, claimed, closed, its files taken or sent.
        theirs = f"{API}/handoffs/{other.handoff['id']}"
        assert client.get(theirs, headers=headers).status_code == 404
        assert client.post(f'{theirs}/claim', headers=headers).status_code == 404
        assert client.post(f'{theirs}/outcome', headers=headers, json={'verdict': 'completed'}).status_code == 404
        assert client.get(f'{theirs}/files/x.zip', headers=headers).status_code == 404
        assert client.put(f'{theirs}/files/x.zip', headers=headers, content=b'x').status_code == 404
        # Nor does it open one there, or hang its own from theirs.
        assert client.post(f'{API}/handoffs', headers=headers, json={'tool': 'genbox', 'scope': {'workspace': other.workspace.name}}).status_code == 404
        assert client.post(f'{API}/handoffs', headers=headers, json={
            'tool': 'genbox', 'scope': {'workspace': own.workspace.name}, 'parent_id': other.handoff['id']}).status_code == 404
    assert 'etna-a' in client.get(f"{API}/handoffs/{two.a.handoff['id']}", headers=etna_a).json()['case_url']
    assert 'etna-b' in client.get(f"{API}/handoffs/{two.b.handoff['id']}", headers=etna_b).json()['case_url']


def test_a_forward_stays_with_the_tools_of_the_customer(client, two):
    sent = client.post(f"{API}/handoffs/{two.a.handoff['id']}/outcome", headers=two.a.headers['etna'],
                       json={'verdict': 'forward', 'forward_to': 'genbox', 'summary': 'x'}).json()
    assert [item['id'] for item in client.get(f'{API}/handoffs', headers=two.a.headers['genbox']).json()['items']] == [sent['child_id']]
    assert client.get(f'{API}/handoffs', headers=two.b.headers['genbox']).json()['items'] == []
    assert client.get(f"{API}/handoffs/{sent['child_id']}", headers=two.b.headers['genbox']).status_code == 404


def test_the_webhooks_tell_each_tool_of_its_customer_only(client, two, monkeypatch):
    sent = []
    monkeypatch.setattr(webhooks, '_post', lambda url, body, headers: sent.append((url, json.loads(body)['id'])) or 204)
    for client_id in ('etna-a', 'etna-b'):
        store.update_client(core.repository, client_id, webhook_url=f'https://{client_id}.example.com/hook')
    webhooks.deliver_once(core.repository, core.application_config_dir)
    assert sorted(sent) == [('https://etna-a.example.com/hook', two.a.handoff['id']), ('https://etna-b.example.com/hook', two.b.handoff['id'])]


def test_what_has_no_customer_is_shut(client, two):
    # A tool without customer (nobody said whose it is) sees nothing; before, it saw every workspace.
    secret = store.create_client(core.repository, core.application_config_dir, client_id='etna-lost', name='ETNA', tool='etna', created_by='super',
                                 redirect_uris=['https://lost.example.com/back'])
    token = client.post('/oauth/token', data={'grant_type': 'client_credentials', 'client_id': 'etna-lost', 'client_secret': secret}).json()
    headers = {'Authorization': f"Bearer {token['access_token']}"}
    assert client.get(f'{API}/handoffs', headers=headers).json()['items'] == []
    assert client.get(f'{API}/events', headers=headers).json()['items'] == []
    assert client.get(f'{API}/catalog', headers=headers).json() == {'workspaces': []}
    assert client.get(f"{API}/handoffs/{two.a.handoff['id']}", headers=headers).status_code == 404
    # Nobody enters it, not even a super-admin.
    login(client)
    assert '/tools/no-access' in authorize(client, 'etna-lost', 'https://lost.example.com/back').headers['location']
    # Nor a tool whose workspace is gone.
    core.workspace_registry.delete(two.a.workspace.id)
    assert client.get(f'{API}/catalog', headers=two.a.headers['etna']).json() == {'workspaces': []}
    assert '/tools/no-access' in authorize(client, 'etna-a', 'https://etna-a.example.com/back').headers['location']


def test_the_customer_of_a_tool_counts_as_it_is_now_not_as_its_token_said(client, two):
    assert client.get(f'{API}/catalog', headers=two.a.headers['etna']).json()['workspaces']
    store.update_client(core.repository, 'etna-a', customer_id='')
    assert client.get(f'{API}/catalog', headers=two.a.headers['etna']).json() == {'workspaces': []}
    assert client.get(f'{API}/handoffs', headers=two.a.headers['etna']).json()['items'] == []


def authorize(client, client_id, back, verifier='v' * 64):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    return client.get('/oauth/authorize', params={'response_type': 'code', 'client_id': client_id, 'redirect_uri': back, 'scope': 'openid integration:read',
                                                  'code_challenge': challenge, 'code_challenge_method': 'S256'}, follow_redirects=False)


def sign_in(client, side, tool='etna'):
    client_id = f'{tool}-{side.letter}'
    back = f'https://{client_id}.example.com/back'
    answer = authorize(client, client_id, back)
    code = parse_qs(urlsplit(answer.headers['location']).query).get('code')
    if not code:
        return None
    return client.post('/oauth/token', data={'grant_type': 'authorization_code', 'client_id': client_id, 'client_secret': side.secrets[tool],
                                             'code': code[0], 'redirect_uri': back, 'code_verifier': 'v' * 64}).json()


def test_a_user_of_a_customer_enters_its_tools_and_never_those_of_another(client, two):
    """DT Analyzer and ETNA for customer A: the workspace of A, its ETNA, and nothing else."""
    core.repository.set_user_workspace_access(user_id('demo'), [two.a.workspace.id])
    tool_access.set_user_tools(core.repository, 'demo', {'dt-analyzer': '', 'etna': ''}, 'super')
    login(client, 'demo', 'demo123')
    tokens = sign_in(client, two.a)
    claims = json.loads(base64.urlsafe_b64decode(tokens['access_token'].split('.')[1] + '=='))
    assert claims['workspaces'] == [two.a.workspace.name] and claims['customer'] == two.a.id
    assert sign_in(client, two.b) is None and sign_in(client, two.a, 'genbox') is None
    # The page says why, instead of sending the user round in circles.
    refused = authorize(client, 'etna-b', 'https://etna-b.example.com/back')
    page = client.get(refused.headers['location'])
    assert page.status_code == 200 and 'Customer B' in page.text
    client.cookies.clear()
    headers = {'Authorization': f"Bearer {tokens['access_token']}"}
    assert [item['id'] for item in client.get(f'{API}/handoffs', headers=headers).json()['items']] == [two.a.handoff['id']]
    assert client.get(f"{API}/handoffs/{two.b.handoff['id']}", headers=headers).status_code == 404
    # The workspace taken away, its tokens stop at once and cannot be renewed.
    core.repository.set_user_workspace_access(user_id('demo'), [two.b.workspace.id])
    assert client.get(f'{API}/handoffs', headers=headers).status_code == 401
    assert client.post('/oauth/token', data={'grant_type': 'refresh_token', 'client_id': 'etna-a', 'client_secret': two.a.secrets['etna'],
                                             'refresh_token': tokens['refresh_token']}).status_code == 400


def test_a_user_with_the_workspaces_of_two_customers_enters_the_tool_of_both(client, two):
    core.repository.set_user_workspace_access(user_id('demo'), [two.a.workspace.id, two.b.workspace.id])
    tool_access.set_user_tools(core.repository, 'demo', {'dt-analyzer': '', 'etna': ''}, 'super')
    login(client, 'demo', 'demo123')
    assert sign_in(client, two.a)['access_token'] and sign_in(client, two.b)['access_token']


def test_a_user_without_workspaces_reads_nothing_of_the_api(client, two):
    core.repository.set_user_workspace_access(user_id('demo'), [])
    login(client, 'demo', 'demo123')
    assert client.get(f'{API}/handoffs').json()['items'] == [] and client.get(f'{API}/events').json()['items'] == []
    assert client.get(f"{API}/handoffs/{two.a.handoff['id']}").status_code == 404
    # (Those everybody opens, at most: never those of a customer not given to them.)
    assert not {item['name'] for item in client.get(f'{API}/catalog').json()['workspaces']} & {two.a.workspace.name, two.b.workspace.name}


def test_the_switch_of_the_access_never_opens_a_customer_to_the_users_of_another(client, two):
    core.repository.set_user_workspace_access(user_id('demo'), [two.a.workspace.id])
    tool_access.set_enforced(core.repository, False)
    try:
        login(client, 'demo', 'demo123')
        assert sign_in(client, two.a) and sign_in(client, two.b) is None
    finally:
        tool_access.set_enforced(core.repository, True)


def test_what_was_of_the_former_customers_is_of_their_workspaces(client):
    """The list of customers kept apart from the workspaces (v0.12.11 before its release) becomes the workspaces, once."""
    core.repository.delete_application_state(customers.MIGRATED_KEY)
    uk, ge = core.workspace_registry.create('UK'), core.workspace_registry.create('GE')
    for client_id, customer, names in (('etna-uk', 'uk', []), ('etna-named', '', ['GE']), ('etna-both', '', ['UK', 'GE']), ('etna-any', '', [])):
        store.create_client(core.repository, core.application_config_dir, client_id=client_id, name='ETNA', tool='etna', created_by='super',
                            customer_id=customer, workspaces=names)
    handoff = store.create_handoff(core.repository, tool='etna', kind='analysis', scope={'workspace': 'UK'}, created_by='super', customer_id='uk')
    with core.repository.global_connection() as conn:
        conn.execute('CREATE TABLE customer_workspaces (workspace_uid TEXT PRIMARY KEY, customer_id TEXT NOT NULL)')
        conn.execute('INSERT INTO customer_workspaces VALUES (?, ?)', (uk.uid, 'uk'))
    assert customers.migrate(core) and not customers.migrate(core)
    found = {item['client_id']: item['customer_id'] for item in store.list_clients(core.repository)}
    assert found == {'etna-uk': uk.uid, 'etna-named': ge.uid, 'etna-both': '', 'etna-any': ''}
    assert store.customer_of_handoff(core.repository, handoff['id']) == uk.uid
    with core.repository.global_connection() as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'customer%'").fetchall()


def test_a_super_admin_says_whose_each_tool_is(client, two):
    login(client)
    page = client.get('/super-admin').text
    assert 'Each workspace is a customer' in page and 'Tool Connections' in page
    assert 'Choose the customer' in client.post('/admin/integration/clients', data={'tool': 'atas', 'client_id': 'atas-c'}).text
    assert 'atas-a' in client.post('/admin/integration/clients', data={'tool': 'atas', 'client_id': 'atas-a', 'customer_id': two.a.id}).text
    client.post('/admin/integration/clients/etna-b', data={'action': 'customer', 'customer_id': two.a.id, 'launch_url': 'https://etna-b.example.com/'})
    # Given to A, it reads A and nothing of B; what was opened for B stays of B.
    assert [item['name'] for item in client.get(f'{API}/catalog', headers=two.b.headers['etna']).json()['workspaces']] == ['Customer A']
    assert client.get(f"{API}/handoffs/{two.b.handoff['id']}", headers=two.b.headers['etna']).status_code == 404
    assert 'integration_client_customer' in {row['action'] for row in core.repository.list_logs(limit=60)}


def test_a_workspace_renamed_keeps_its_tools_and_hand_offs(client, two):
    login(client)
    assert client.post('/workspace/rename', data={'workspace_id': two.a.workspace.id, 'name': 'VF-A'}, follow_redirects=False).status_code == 303
    headers = two.a.headers['etna']
    assert [item['name'] for item in client.get(f'{API}/catalog', headers=headers).json()['workspaces']] == ['VF-A']
    found = client.get(f"{API}/handoffs/{two.a.handoff['id']}", headers=headers).json()
    assert found['scope']['workspace'] == 'VF-A'
    assert [item['id'] for item in client.get(f'{API}/handoffs', headers=headers).json()['items']] == [two.a.handoff['id']]
    assert client.get(f"{API}/handoffs/{two.a.handoff['id']}", headers=two.b.headers['etna']).status_code == 404


def test_my_tools_opens_the_tool_of_each_customer_of_the_user(client, two):
    for side, letter in ((two.a, 'a'), (two.b, 'b')):
        store.update_client(core.repository, f'etna-{letter}', launch_url=f'https://etna-{letter}.example.com/')
    tool_access.set_user_tools(core.repository, 'demo', {'dt-analyzer': '', 'etna': ''}, 'super')
    core.repository.set_user_workspace_access(user_id('demo'), [two.a.workspace.id])
    login(client, 'demo', 'demo123')
    mine = lambda: [(item['title'], item['address']) for item in client.get('/api/tools').json()['tools'] if item['tool'] == 'etna' and item['has']]
    assert mine() == [('ETNA · Customer A', 'https://etna-a.example.com/')]
    core.repository.set_user_workspace_access(user_id('demo'), [two.a.workspace.id, two.b.workspace.id])
    assert [address for _title, address in mine()] == ['https://etna-a.example.com/', 'https://etna-b.example.com/']


def test_a_workspace_renamed_keeps_the_paths_of_its_files(client):
    login(client)
    workspace = core.workspace_registry.create('UK')
    core.ensure_workspace_prepared(workspace)
    root = workspace.database_path.parent
    of = lambda item: core.Repository(item.database_path, global_db_path=core.repository.global_db_path,
                                      workspace_registry_db_path=core.workspace_registry.registry_path)
    with of(workspace).connection() as conn:
        conn.execute("INSERT INTO datasets (file_name, stored_path, uploaded_by, uploaded_at) VALUES ('a.xlsx', ?, 'x', '2026-01-01')", (f'{root}/input/a.xlsx',))
        conn.execute('CREATE TABLE made_files (output_path TEXT, output_dir TEXT)')
        conn.execute('INSERT INTO made_files VALUES (?, ?)', (f'{root}/output/p.pptx', '/elsewhere/UK'))
        conn.execute("INSERT INTO inventory_snapshots (dataset_id, version, revision, cells, sites, summary_json, built_at) VALUES (1, 1, ?, 0, 0, '{}', '')",
                     (f'2026|10||{root}/input/a.xlsx',))
    client.post('/workspace/rename', data={'workspace_id': workspace.id, 'name': 'VF-UK'})
    renamed = core.workspace_registry.get(workspace.id)
    assert renamed.name == 'VF-UK' and renamed.uid == workspace.uid
    new = renamed.database_path.parent
    with of(renamed).connection() as conn:
        assert conn.execute('SELECT stored_path FROM datasets').fetchone()[0] == f'{new}/input/a.xlsx'
        assert tuple(conn.execute('SELECT output_path, output_dir FROM made_files').fetchone()) == (f'{new}/output/p.pptx', '/elsewhere/UK')
        assert conn.execute('SELECT revision FROM inventory_snapshots').fetchone()[0] == f'2026|10||{new}/input/a.xlsx'


def test_the_other_processes_follow_a_workspace_renamed_in_one(client):
    """A process told that the workspace it works on was renamed in another one finds it in its new folder."""
    login(client)
    workspace = core.workspace_context.server_workspace()
    renamed = core.workspace_registry.rename(workspace.id, 'VF-Renamed')
    assert core.repository.db_path == workspace.database_path
    core._heard_workspaces_changed({})
    assert core.repository.db_path == renamed.database_path and core.settings.output_dir == renamed.output_dir
    assert core.workspace_context.server_workspace().name == 'VF-Renamed'
    assert client.get('/super-admin').status_code == 200 and not workspace.database_path.parent.exists()
