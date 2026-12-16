"""Ticket #247: the access per tool as the users live it: a request from the sign-in page, its approver deciding it in My
tools, the account let in to its tools only, and DT Analyzer's pages kept for those who have it."""
from __future__ import annotations

import src.DriveTestAnalyzer as core
from src.modules.integration import customers, tool_access


def workspace_group(name: str) -> int:
    return core.repository.save_workspace_group(None, name, '', [core.active_workspace.id])


def login(client, username: str, password: str) -> None:
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303, response.text
    return response


def test_a_user_asks_for_etna_only_is_let_in_by_its_approver_and_lands_on_my_tools(client):
    core.repository.create_user('EAPPROV', 'approve123', 'user-viewer', email='approver@ericsson.com')
    tool_access.update_tool(core.repository, 'etna', roles=['Viewer', 'Editor'], approvers=['EAPPROV'], by='super')
    options = client.get('/api/access-requests/options').json()
    assert [tool['tool'] for tool in options['tools']][:3] == ['dt-analyzer', 'genbox', 'etna']

    group = workspace_group('UK')
    wanted = {
        'username': 'ENEWONE', 'first_name': 'New', 'last_name': 'User', 'email': 'new.user@ericsson.com',
        'password': 'secret123', 'password_confirmation': 'secret123', 'tools': ['etna'], 'tool_reason': 'UK troubleshooting'}
    # Every tool is of a workspace: the request says which (ticket #271).
    refused = client.post('/api/access-requests', json=wanted)
    assert refused.status_code == 400 and 'workspace' in refused.json()['detail']
    asked = client.post('/api/access-requests', json={**wanted, 'workspace_group_ids': [group]})
    assert asked.status_code == 201, asked.text
    assert asked.json()['tools_only'] is True and asked.json()['tools'] == ['ETNA']
    # Created inactive, without DT Analyzer, its request waiting for the approvers of ETNA.
    record = core.repository.get_user('ENEWONE')
    assert record is not None and not record.active
    assert tool_access.granted_tools(core.repository, 'ENEWONE') == {}
    waiting = tool_access.requests(core.repository, status='pending', username='ENEWONE')
    assert [(item['tool'], item['role'], item['reason']) for item in waiting] == [('etna', 'Viewer', 'UK troubleshooting')]

    # The approver decides it in My tools.
    login(client, 'EAPPROV', 'approve123')
    page = client.get('/tools')
    assert page.status_code == 200 and 'data-tools-page' in page.text
    overview = client.get('/api/tools').json()
    assert [(item['workspaces'], item['super_admin_only']) for item in overview['approvals']] == [(['UK'], False)]
    assert [item['username'] for item in overview['approvals']] == ['ENEWONE'] and overview['approver_of'] == ['etna']
    decided = client.post(f"/api/tools/requests/{waiting[0]['id']}/decision", json={'approve': True, 'note': 'Welcome', 'role': 'Editor'})
    assert decided.status_code == 200, decided.text
    assert core.repository.get_user('ENEWONE').active
    assert core.repository.user_has_workspace_access('ENEWONE', core.active_workspace.id)
    assert tool_access.user_tools(core.repository, 'ENEWONE', 'user-viewer') == {'etna': 'Editor'}

    # The user lands on My tools, and DT Analyzer's pages send it there; its API answers that it does not have it.
    landing = login(client, 'ENEWONE', 'secret123')
    assert landing.headers['location'] == '/tools'
    assert client.get('/workspace', follow_redirects=False).headers['location'] == '/tools'
    assert client.get('/api/scoring/saved-scorings').status_code == 403
    mine = client.get('/api/tools').json()
    assert {item['tool']: item['has'] for item in mine['tools']}['etna'] is True
    # It asks for DT Analyzer too: once more for its approvers (the super-admins here).
    assert client.post('/api/tools/requests', json={'tool': 'dt-analyzer', 'reason': 'Reports'}).status_code == 200
    assert client.post('/api/tools/requests', json={'tool': 'etna'}).status_code == 400  # (already has it)
    events = {row['action'] for row in core.repository.list_logs(limit=100)}
    assert {'tool_access_requested', 'tool_access_request_decided', 'user_activated_by_tool_approval'} <= events


def test_a_request_for_dt_analyzer_and_other_tools_keeps_the_usual_path_and_asks_the_others(client):
    options = client.get('/api/access-requests/options').json()
    group = options['workspace_groups'][0]['id'] if options['workspace_groups'] else None
    profile = options['modules_profiles'][0]['id']
    if group is None:
        return  # (no workspace to ask for in this deployment)
    asked = client.post('/api/access-requests', json={
        'username': 'EBOTHTO', 'first_name': 'Both', 'last_name': 'Tools', 'email': 'both.tools@ericsson.com',
        'password': 'secret123', 'password_confirmation': 'secret123', 'workspace_group_ids': [group],
        'modules_profile_id': profile, 'tools': ['dt-analyzer', 'genbox']})
    assert asked.status_code == 201, asked.text
    assert asked.json()['tools'] == ['GenBox']
    # DT Analyzer as before (the account waits for the administrator), GenBox for its approvers.
    assert tool_access.granted_tools(core.repository, 'EBOTHTO') == {'dt-analyzer': ''}
    assert [item['tool'] for item in tool_access.requests(core.repository, status='pending', username='EBOTHTO')] == ['genbox']


def test_the_administrators_give_tools_and_the_catalog_is_kept_by_super_admins(client):
    core.repository.create_user('ETOOLED', 'secret123', 'user-viewer')
    login(client, 'admin', 'admin123')
    changed = client.put('/api/admin/tool-access/users/ETOOLED', json={'tools': {'dt-analyzer': '', 'atas': ''}})
    assert changed.status_code == 200 and changed.json()['changed'] == {'atas': [None, '']}
    bulk = client.post('/api/admin/tool-access/bulk', json={'usernames': ['ETOOLED', 'admin'], 'tool': 'aura', 'give': True})
    assert set(bulk.json()['changed']) == {'ETOOLED', 'admin'}
    assert client.get('/api/admin/tool-access').json()['access']['ETOOLED'] == {'atas': '', 'aura': '', 'dt-analyzer': ''}
    # A request still waiting is answered by the access given in Users & Access.
    asked = tool_access.request_tool(core.repository, 'ETOOLED', 'genbox', '', 'Campaigns')
    client.post('/api/admin/tool-access/bulk', json={'usernames': ['ETOOLED'], 'tool': 'genbox', 'give': True})
    assert tool_access.requests(core.repository, username='ETOOLED')[0]['id'] == asked['id']
    assert [item['status'] for item in tool_access.requests(core.repository, username='ETOOLED')] == ['approved']
    # The catalog and the switch are for super-admins.
    assert client.put('/api/admin/tool-access/catalog/etna', json={'launch_url': 'https://etna.example.test/'}).status_code == 403
    login(client, 'super', 'super123')
    assert client.put('/api/admin/tool-access/catalog/etna', json={'launch_url': 'ftp://bad'}).status_code == 400
    assert client.put('/api/admin/tool-access/catalog/etna', json={'launch_url': 'https://etna.example.test/'}).status_code == 200
    # A user with another tool to open lands on My tools; the tool opens from there.
    tool_access.grant(core.repository, 'ETOOLED', 'etna', '', 'super')
    assert login(client, 'ETOOLED', 'secret123').headers['location'] == '/tools'
    cards = {item['tool']: item for item in client.get('/api/tools').json()['tools']}
    assert cards['etna']['address'] == 'https://etna.example.test/' and cards['dt-analyzer']['has']
    # Switched off: every user enters every tool, as before.
    login(client, 'super', 'super123')
    assert client.put('/api/admin/tool-access/settings', json={'enforced': False}).status_code == 200
    assert set(tool_access.user_tools(core.repository, 'ETOOLED', 'user-viewer')) == {item['tool'] for item in tool_access.catalog(core.repository)}
    client.put('/api/admin/tool-access/settings', json={'enforced': True})


def test_a_users_and_access_package_of_an_earlier_version_keeps_its_new_accounts_in_dt_analyzer(client):
    import json

    core.repository.create_user('EOLDONE', 'secret123', 'user-viewer')
    tool_access.revoke(core.repository, 'EOLDONE', tool_access.DT_ANALYZER, 'super')
    payload = json.loads(core._users_access_archive_payload())
    payload.pop('tool_access')
    template = next(item for item in payload['users'] if item['username'] == 'EOLDONE')
    payload['users'].append({**template, 'username': 'ENEWOLD', 'uid': ''})
    core.import_users_access(json.dumps(payload).encode('utf-8'), {}, 'super')
    # The account it creates enters DT Analyzer; the existing one keeps what it had here.
    assert tool_access.granted_tools(core.repository, 'ENEWOLD') == {'dt-analyzer': ''}
    assert tool_access.granted_tools(core.repository, 'EOLDONE') == {}


PNG_LOGO = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\r'
            b'IDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82')


def test_a_tool_has_the_logo_uploaded_in_the_catalog_or_with_its_client_and_without_one_its_initials(client):
    login(client, 'super', 'super123')
    # Not an image: refused; a client without its Client ID: said plainly, never a raw error.
    refused = client.post('/api/admin/tool-access/catalog/etna/logo', files={'logo': ('logo.txt', b'hello', 'text/plain')})
    assert refused.status_code == 400 and 'PNG, JPEG' in refused.json()['detail']
    missing = client.post('/admin/integration/clients', data={'tool': 'etna'}, follow_redirects=False)
    assert missing.status_code == 303 and 'Connection+ID' in missing.headers['location']
    # Only the tool and its logo: the logo of the tool is saved, no client registered.
    only_logo = client.post('/admin/integration/clients', data={'tool': 'atas'}, files={'logo': ('atas.png', PNG_LOGO, 'image/png')},
                            follow_redirects=False)
    assert only_logo.status_code == 303 and 'Logo+of+ATAS+saved' in only_logo.headers['location']
    from src.modules.integration import store
    assert tool_access.tool(core.repository, 'atas')['logo_url'] and not [item for item in store.list_clients(core.repository) if item['tool'] == 'atas']
    assert tool_access.tool(core.repository, 'etna')['logo_url'] == ''
    # Uploaded in the catalog, without any client.
    saved = client.post('/api/admin/tool-access/catalog/etna/logo', files={'logo': ('etna.png', PNG_LOGO, 'image/png')})
    assert saved.status_code == 200 and saved.json()['tool']['logo_url'].startswith('/tools/logos/etna?v=')
    etna = tool_access.tool(core.repository, 'etna')
    assert tool_access.tool(core.repository, 'genbox')['logo_url'] == ''
    # Served to everyone (the sign-in page shows it), kept by browsers, an SVG sandboxed.
    client.cookies.clear()
    served = client.get(etna['logo_url'])
    assert served.status_code == 200 and served.content == PNG_LOGO and served.headers['content-type'] == 'image/png'
    assert 'immutable' in served.headers['cache-control'] and 'sandbox' in served.headers['content-security-policy']
    assert f'src="{etna["logo_url"]}"' in client.get('/login?tool=etna').text
    # With the registration of a client: the logo of its tool; it travels with Users & Access.
    login(client, 'super', 'super123')
    svg = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>'
    assert client.post('/admin/integration/clients', data={'customer_id': customers.customer_of_workspace(core, core.active_workspace.name), 'tool': 'etna', 'client_id': 'etna-prod'},
                       files={'logo': ('etna.svg', svg, 'image/svg+xml')}).status_code == 200
    changed = tool_access.tool(core.repository, 'etna')['logo_url']
    assert changed != etna['logo_url'] and client.get(changed).headers['content-type'] == 'image/svg+xml'
    exported = tool_access.export_state(core.repository)
    assert next(item for item in exported['catalog'] if item['tool'] == 'etna')['logo'].startswith('data:image/svg+xml;base64,')
    assert client.post('/api/admin/tool-access/catalog/etna/logo', data={'remove': '1'}).json()['tool']['logo_url'] == ''
    assert client.get(changed).status_code == 404
    tool_access.import_state(core.repository, exported, 'super')
    assert tool_access.tool(core.repository, 'etna')['logo_url'] == changed
    actions = [row['action'] for row in core.repository.list_logs(limit=50)]
    assert actions.count('tool_logo_changed') == 4


def test_why_the_user_needs_dt_analyzer_goes_in_the_email_of_the_request(client):
    options = client.get('/api/access-requests/options').json()
    if not options['workspace_groups']:
        return  # (no workspace to ask for in this deployment)
    asked = client.post('/api/access-requests', json={
        'username': 'EWHYDTA', 'first_name': 'Why', 'last_name': 'Needed', 'email': 'why.needed@ericsson.com',
        'password': 'secret123', 'password_confirmation': 'secret123', 'workspace_group_ids': [options['workspace_groups'][0]['id']], 'modules_profile_id': options['modules_profiles'][0]['id'],
        'tools': ['dt-analyzer'], 'tool_reason': 'Benchmark reports of the UK campaigns'})
    assert asked.status_code == 201, asked.text
    assert 'Why I need it: Benchmark reports of the UK campaigns' in asked.json()['email']['body']
    log = next(row for row in core.repository.list_logs(limit=20) if row['action'] == 'access_request')
    assert 'Benchmark reports' in log['details']


def test_the_approver_of_a_tool_never_opens_dt_analyzer_nor_its_workspaces(client):
    core.repository.create_user('EAPPROV', 'approve123', 'user-viewer', email='approver@ericsson.com')
    tool_access.update_tool(core.repository, 'genbox', approvers=['EAPPROV'], by='super')
    group = workspace_group('UK')
    profile = client.get('/api/access-requests/options').json()['modules_profiles'][0]['id']
    assert client.post('/api/access-requests', json={
        'username': 'EBOTHTO', 'first_name': 'Both', 'last_name': 'Tools', 'email': 'both.tools@ericsson.com', 'password': 'secret123',
        'password_confirmation': 'secret123', 'workspace_group_ids': [group], 'modules_profile_id': profile, 'tools': ['dt-analyzer', 'genbox']}).status_code == 201
    login(client, 'EAPPROV', 'approve123')
    asked = client.get('/api/tools').json()['approvals'][0]
    assert client.post(f"/api/tools/requests/{asked['id']}/decision", json={'approve': True}).status_code == 200
    # It asked for DT Analyzer too: the account still waits for the administrator.
    assert not core.repository.get_user('EBOTHTO').active
    # A user of DT Analyzer asking for a tool with another workspace would open it there too: only a super-admin grants it.
    core.repository.create_user('EINSIDE', 'inside123', 'user-viewer')
    login(client, 'EINSIDE', 'inside123')
    assert client.post('/api/tools/requests', json={'tool': 'genbox'}).status_code == 400
    assert client.post('/api/tools/requests', json={'tool': 'genbox', 'workspace_group_ids': [group + 99]}).status_code == 400
    assert client.post('/api/tools/requests', json={'tool': 'genbox', 'workspace_group_ids': [group]}).status_code == 200
    login(client, 'EAPPROV', 'approve123')
    asked = client.get('/api/tools').json()['approvals'][0]
    assert asked['super_admin_only'] and client.post(f"/api/tools/requests/{asked['id']}/decision", json={'approve': True}).status_code == 403
    assert not core.repository.user_has_workspace_access('EINSIDE', core.active_workspace.id)
    login(client, 'super', 'super123')
    assert client.post(f"/api/tools/requests/{asked['id']}/decision", json={'approve': True}).status_code == 200
    assert core.repository.user_has_workspace_access('EINSIDE', core.active_workspace.id) and tool_access.has_tool(core.repository, 'EINSIDE', 'user-viewer', 'genbox')
