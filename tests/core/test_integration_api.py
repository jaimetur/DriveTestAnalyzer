"""Ticket #244: the Integration API v1 of the active testing tools (docs/integration/openapi-v1.json).

A tool signs in with its client (OAuth 2.0 client credentials), reads its queue of hand-offs, claims one and posts
its outcome; a forward opens the child for the next tool, an inconclusive one with an ad hoc request opens a test for
AURA, which uploads its results; every POST and PUT is idempotent and every error an RFC 9457 problem.
"""
from __future__ import annotations

import json
from pathlib import Path

import src.DriveTestAnalyzer as core
from src.modules.integration import customers, store


def _login(client) -> None:
    assert client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False).status_code == 303


def _customer() -> str:
    """The customer of the workspace open."""
    return customers.customer_of_workspace(core, core.active_workspace.name)


def _token(client, tool: str, workspaces: list[str] | None = None) -> dict[str, str]:
    secret = store.create_client(core.repository, core.application_config_dir, client_id=f'{tool}-test', name=tool.upper(), tool=tool,
                                 customer_id=_customer(), created_by='admin', workspaces=workspaces)
    response = client.post('/oauth/token', data={'grant_type': 'client_credentials', 'client_id': f'{tool}-test',
                                                 'client_secret': secret})
    assert response.status_code == 200, response.text
    return {'Authorization': f"Bearer {response.json()['access_token']}"}


def test_a_case_goes_from_genbox_to_etna_and_on_to_aura_through_dt_analyzer(client):
    _login(client)
    workspace = core.active_workspace.name
    genbox, etna, aura = _token(client, 'genbox'), _token(client, 'etna'), _token(client, 'aura')
    # The keys of the tokens, for the nodes and the tools.
    assert client.get('/oauth/jwks').json()['keys'][0]['alg'] == 'RS256'
    assert client.get('/.well-known/openid-configuration').json()['token_endpoint'].endswith('/oauth/token')

    # DT Analyzer (a signed-in admin) sends NQ calls to GenBox.
    created = client.post('/api/v1/integration/handoffs', headers={'Idempotency-Key': 'send-1'}, json={
        'tool': 'genbox', 'problem_type': 'non_qualifier', 'scope': {'workspace': workspace, 'campaign': '2026 Q4'},
        'description': 'Data NQ calls of OP-A'})
    assert created.status_code == 201, created.text
    handoff = created.json()
    assert handoff['schema'] == 'dta.handoff/v1' and handoff['status'] == 'ready' and len(handoff['id']) == 26
    # The same call again (a retry) is the same hand-off; another body under the key is refused.
    assert client.post('/api/v1/integration/handoffs', headers={'Idempotency-Key': 'send-1'}, json={
        'tool': 'genbox', 'problem_type': 'non_qualifier', 'scope': {'workspace': workspace, 'campaign': '2026 Q4'},
        'description': 'Data NQ calls of OP-A'}).json()['id'] == handoff['id']
    refused = client.post('/api/v1/integration/handoffs', headers={'Idempotency-Key': 'send-1'}, json={
        'tool': 'etna', 'scope': {'workspace': workspace}})
    assert refused.status_code == 409 and refused.headers['content-type'] == 'application/problem+json'

    # GenBox sees it in its queue (ETNA does not), claims it and forwards it to ETNA.
    client.cookies.clear()
    queue = client.get('/api/v1/integration/handoffs?status=ready', headers=genbox).json()['items']
    assert [item['id'] for item in queue] == [handoff['id']]
    assert client.get('/api/v1/integration/handoffs?status=ready', headers=etna).json()['items'] == []
    assert client.get(f"/api/v1/integration/handoffs/{handoff['id']}", headers=etna).status_code == 404
    assert client.post(f"/api/v1/integration/handoffs/{handoff['id']}/claim", headers=genbox, json={'analyst': 'EUSER02'}).json()['status'] == 'claimed'
    assert client.post(f"/api/v1/integration/handoffs/{handoff['id']}/claim", headers=genbox).status_code == 409
    forwarded = client.post(f"/api/v1/integration/handoffs/{handoff['id']}/outcome", headers=genbox, json={
        'verdict': 'forward', 'forward_to': 'etna', 'problem_type': 'suspected_e2e', 'summary': 'Failures after attach'}).json()
    assert forwarded['status'] == 'done' and forwarded['child_id']

    # ETNA takes the child (same chain) and is inconclusive: DT Analyzer opens an ad hoc test for AURA.
    child = client.get(f"/api/v1/integration/handoffs/{forwarded['child_id']}", headers=etna).json()
    assert child['chain_id'] == handoff['chain_id'] and child['parent_id'] == handoff['id'] and child['problem_type'] == 'suspected_e2e'
    inconclusive = client.post(f"/api/v1/integration/handoffs/{child['id']}/outcome", headers=etna, json={
        'verdict': 'inconclusive', 'summary': 'Not enough logs', 'request_adhoc': {'services': ['Data'], 'repeat_tests': 37}}).json()
    test = client.get(f"/api/v1/integration/handoffs/{inconclusive['child_id']}", headers=aura).json()
    assert test['kind'] == 'adhoc_test' and test['tool'] == 'aura' and test['chain_id'] == handoff['chain_id']

    # AURA uploads its CDRs in two parts (resumable), then downloads them back through a signed link.
    content = b'PK' + bytes(range(256)) * 64
    first = client.put(f"/api/v1/integration/handoffs/{test['id']}/files/cdrs.zip", headers={**aura, 'Upload-Length': str(len(content))},
                       content=content[:1000])
    assert first.json() == {'name': 'cdrs.zip', 'received': 1000, 'complete': False, 'sha256': None, 'dataset_id': None}
    assert client.put(f"/api/v1/integration/handoffs/{test['id']}/files/cdrs.zip", headers={**aura, 'Upload-Offset': '0'},
                      content=b'x').status_code == 409
    done = client.put(f"/api/v1/integration/handoffs/{test['id']}/files/cdrs.zip",
                      headers={**aura, 'Upload-Offset': '1000', 'Upload-Length': str(len(content))}, content=content[1000:]).json()
    assert done['complete'] and done['received'] == len(content)
    files = client.get(f"/api/v1/integration/handoffs/{test['id']}", headers=aura).json()['files']
    assert {'name': 'cdrs.zip', 'direction': 'out', 'size': len(content)}.items() <= next(item for item in files if item['name'] == 'cdrs.zip').items()
    link = client.get(f"/api/v1/integration/handoffs/{test['id']}/files/cdrs.zip", headers=aura, follow_redirects=False)
    assert link.status_code == 302 and client.get(link.headers['location']).content == content
    assert client.get('/api/v1/integration/files/not-a-link').status_code == 404
    assert client.post(f"/api/v1/integration/handoffs/{test['id']}/outcome", headers=aura, json={'verdict': 'completed'}).json()['status'] == 'done'

    # Each tool polls its events after a cursor.
    events = client.get('/api/v1/integration/events', headers=etna).json()['items']
    assert [item['event'] for item in events] == ['handoff.created', 'handoff.updated']


def test_the_calls_need_a_token_of_this_portal_and_its_scope(client):
    response = client.get('/api/v1/integration/handoffs')
    assert response.status_code == 401 and response.json()['title'] == 'Unauthorized'
    assert client.get('/api/v1/integration/handoffs', headers={'Authorization': 'Bearer abc.def.ghi'}).status_code == 401
    assert client.post('/oauth/token', data={'grant_type': 'client_credentials', 'client_id': 'nobody', 'client_secret': 'x'}).status_code == 401
    secret = store.create_client(core.repository, core.application_config_dir, client_id='spectre-test', name='SPECTRE', tool='spectre', customer_id=_customer(), created_by='admin')
    granted = client.post('/oauth/token', data={'grant_type': 'client_credentials', 'client_id': 'spectre-test',
                                                'client_secret': secret, 'scope': 'integration:read'}).json()
    assert granted['scope'] == 'integration:read'
    headers = {'Authorization': f"Bearer {granted['access_token']}"}
    assert client.get('/api/v1/integration/catalog', headers=headers).status_code == 200
    forbidden = client.post('/api/v1/integration/handoffs', headers=headers, json={'tool': 'aura', 'scope': {'workspace': 'UK'}})
    assert forbidden.status_code == 403 and 'integration:write' in forbidden.json()['detail']


def test_the_contract_handed_to_the_owners_is_the_one_served(client):
    served = client.get('/api/v1/integration/openapi.json').json()
    kept = json.loads((Path(core.PROJECT_ROOT) / 'docs' / 'integration' / 'openapi-v1.json').read_text(encoding='utf-8'))
    # (Write it again with: python -m src.modules.integration.api docs/integration/openapi-v1.json)
    assert served == kept
    assert len([path for path in served['paths'] if path.startswith('/api/v1/integration')]) == 8


def test_a_tool_is_told_of_its_hand_offs_by_a_signed_webhook_and_a_failed_one_is_sent_again(client):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from src.modules.core import secret_store
    from src.modules.integration import webhooks

    received, answers = [], [500]

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - the name http.server calls
            body = self.rfile.read(int(self.headers['Content-Length']))
            received.append((self.headers, body))
            self.send_response(answers.pop(0) if answers else 204)
            self.end_headers()

        def log_message(self, *args):  # quiet
            pass

    server = HTTPServer(('127.0.0.1', 0), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        store.create_client(core.repository, core.application_config_dir, client_id='atas-test', name='ATAS', tool='atas',
                            customer_id=_customer(), created_by='admin', webhook_url=f'http://127.0.0.1:{server.server_port}/dta')
        handoff = store.create_handoff(core.repository, customer_id=_customer(), tool='atas', kind='analysis', scope={'workspace': 'UK'}, created_by='admin')
        store.create_handoff(core.repository, customer_id=_customer(), tool='genbox', kind='analysis', scope={'workspace': 'UK'}, created_by='admin')
        # The first delivery is refused (500): nothing is lost, it goes again (after its wait) from the same event.
        assert webhooks.deliver_once(core.repository, core.application_config_dir) == 0
        webhooks._backoff.clear()
        assert webhooks.deliver_once(core.repository, core.application_config_dir) == 1
        assert webhooks.deliver_once(core.repository, core.application_config_dir) == 0
        (first_headers, first_body), (headers, body) = received
        assert first_body == body and first_headers['X-DTA-Delivery'] == headers['X-DTA-Delivery']
        assert json.loads(body) == {'event': 'handoff.created', 'id': handoff['id'], 'chain_id': handoff['chain_id'],
                                    'tool': 'atas', 'created_at': handoff['created_at']}
        with core.repository.global_connection() as conn:
            stored = conn.execute("SELECT webhook_secret FROM integration_clients WHERE client_id = 'atas-test'").fetchone()[0]
        secret = secret_store.decrypt(core.application_config_dir, stored)
        assert headers['X-DTA-Signature'] == webhooks.signature(secret, headers['X-DTA-Timestamp'], body)
        # What the tool checks: the signature with its timestamp, never older than 5 minutes.
        delivered = dict(headers.items())
        assert webhooks.verify(secret, delivered, body)
        assert not webhooks.verify(secret, delivered, body + b' ')
        assert not webhooks.verify(secret, delivered, body, now=int(headers['X-DTA-Timestamp']) + 301)
    finally:
        server.shutdown()
        webhooks._backoff.clear()


def test_a_super_admin_registers_the_client_of_a_tool_and_sees_its_secret_once(client):
    assert client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False).status_code == 303
    page = client.post('/admin/integration/clients', data={'customer_id': _customer(), 'tool': 'genbox', 'client_id': 'genbox-prod', 'name': 'GenBox',
                                                         'webhook_address': 'https://genbox.example.com/dta',
                                                         'redirect_uris': 'https://genbox.example.com/cb\n\nhttps://genbox.example.com/cb'})
    assert page.status_code == 200 and 'Secrets of genbox-prod' in page.text
    secret = page.text.split('data-integration-secret>', 1)[1].split('<', 1)[0]
    assert len(secret) > 30 and client.get('/super-admin').text.count(secret) == 0
    assert store.get_client(core.repository, 'genbox-prod')['redirect_uris'] == ['https://genbox.example.com/cb']
    token = client.post('/oauth/token', data={'grant_type': 'client_credentials', 'client_id': 'genbox-prod', 'client_secret': secret}).json()
    headers = {'Authorization': f"Bearer {token['access_token']}"}
    assert client.get('/api/v1/integration/handoffs', headers=headers).status_code == 200
    assert 'already exists' in client.post('/admin/integration/clients', data={'customer_id': _customer(), 'tool': 'etna', 'client_id': 'genbox-prod'}).text
    assert 'must start with https://' in client.post('/admin/integration/clients', data={'customer_id': _customer(), 'tool': 'etna', 'client_id': 'etna-1', 'webhook_address': 'ftp://x'}).text
    # Deactivated, its token stops at once; a new secret replaces the old one.
    client.post('/admin/integration/clients/genbox-prod', data={'action': 'deactivate'})
    assert client.get('/api/v1/integration/handoffs', headers=headers).status_code == 401
    client.post('/admin/integration/clients/genbox-prod', data={'action': 'activate'})
    rotated = client.post('/admin/integration/clients/genbox-prod', data={'action': 'rotate'}).text
    assert 'Secrets of genbox-prod' in rotated
    assert client.post('/oauth/token', data={'grant_type': 'client_credentials', 'client_id': 'genbox-prod', 'client_secret': secret}).status_code == 401


def test_a_user_signs_in_to_a_tool_with_dt_analyzer_and_is_signed_out_of_every_tool(client):
    import base64
    import hashlib
    from urllib.parse import parse_qs, urlparse

    from src.modules.integration import tokens

    secret = store.create_client(core.repository, core.application_config_dir, client_id='aura-web', name='AURA', tool='aura',
                                 customer_id=_customer(), created_by='admin', redirect_uris=['https://aura.example.com/callback'])
    verifier = 'v' * 60
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    query = {'response_type': 'code', 'client_id': 'aura-web', 'redirect_uri': 'https://aura.example.com/callback',
             'scope': 'openid profile email integration:read', 'state': 'xyz', 'code_challenge': challenge,
             'code_challenge_method': 'S256', 'nonce': 'n-1'}
    discovery = client.get('/.well-known/openid-configuration').json()
    assert discovery['authorization_endpoint'].endswith('/oauth/authorize') and discovery['code_challenge_methods_supported'] == ['S256']
    # Not signed in yet: the login page, which comes back here.
    first = client.get('/oauth/authorize', params=query, follow_redirects=False)
    assert first.status_code == 303 and first.headers['location'].startswith('/login?next=%2Foauth%2Fauthorize')
    # An address that is not one of the client is never redirected to.
    assert client.get('/oauth/authorize', params={**query, 'redirect_uri': 'https://evil.example.com/'}, follow_redirects=False).status_code == 400
    assert 'PKCE' in client.get('/oauth/authorize', params={**query, 'code_challenge_method': 'plain'}, follow_redirects=False).headers['location'].replace('+', ' ')

    _login(client)
    # Without AURA in Users & Access (ticket #247): not back to it, but to the page that says so and asks for it.
    refused = client.get('/oauth/authorize', params=query, follow_redirects=False)
    assert refused.status_code == 303 and refused.headers['location'].startswith('/tools/no-access?tool=aura&next=%2Foauth%2Fauthorize')
    assert 'You do not have access to AURA' in client.get(refused.headers['location']).text
    from src.modules.integration import tool_access
    tool_access.grant(core.repository, 'admin', 'aura', '', 'super')
    back = client.get('/oauth/authorize', params=query, follow_redirects=False)
    assert back.status_code == 302 and back.headers['location'].startswith('https://aura.example.com/callback?')
    answer = parse_qs(urlparse(back.headers['location']).query)
    assert answer['state'] == ['xyz']
    exchange = {'grant_type': 'authorization_code', 'client_id': 'aura-web', 'client_secret': secret, 'code': answer['code'][0],
                'redirect_uri': 'https://aura.example.com/callback'}
    assert client.post('/oauth/token', data={**exchange, 'code_verifier': 'w' * 60}).json()['error'] == 'invalid_grant'
    # (A code is spent by its first exchange, right or wrong.)
    back = client.get('/oauth/authorize', params=query, follow_redirects=False)
    exchange['code'] = parse_qs(urlparse(back.headers['location']).query)['code'][0]
    granted = client.post('/oauth/token', data={**exchange, 'code_verifier': verifier}).json()
    assert client.post('/oauth/token', data={**exchange, 'code_verifier': verifier}).json()['error'] == 'invalid_grant'
    assert granted['scope'] == 'openid profile email integration:read'
    identity = tokens.verify(core.repository, granted['id_token'], audience='aura-web')
    assert identity['sub'] == 'admin' and identity['nonce'] == 'n-1' and identity['dta_role'] == 'admin'
    assert core.active_workspace.name in identity['workspaces'] and identity['tools'] == ['aura', 'dt-analyzer']
    assert identity['tool_role'] == '' and identity['tool_roles'] == {}

    client.cookies.clear()
    user = {'Authorization': f"Bearer {granted['access_token']}"}
    assert client.get('/oauth/userinfo', headers=user).json()['preferred_username'] == 'admin'
    assert client.get('/api/v1/integration/handoffs', headers=user).status_code == 200
    assert client.post('/api/v1/integration/handoffs', headers=user, json={'tool': 'aura', 'scope': {'workspace': 'UK'}}).status_code == 403
    # A refresh token gives new tokens once.
    renewed = client.post('/oauth/token', data={'grant_type': 'refresh_token', 'client_id': 'aura-web', 'client_secret': secret,
                                                'refresh_token': granted['refresh_token']}).json()
    assert renewed['access_token'] and renewed['refresh_token'] != granted['refresh_token']
    assert client.post('/oauth/token', data={'grant_type': 'refresh_token', 'client_id': 'aura-web', 'client_secret': secret,
                                             'refresh_token': granted['refresh_token']}).json()['error'] == 'invalid_grant'
    # AURA taken away: the next renewal is refused (the tool signs the user out); given back, it renews again.
    tool_access.revoke(core.repository, 'admin', 'aura', 'super')
    lost = client.post('/oauth/token', data={'grant_type': 'refresh_token', 'client_id': 'aura-web', 'client_secret': secret,
                                             'refresh_token': renewed['refresh_token']}).json()
    assert lost['error'] == 'invalid_grant' and 'no access to aura' in lost['error_description']
    tool_access.grant(core.repository, 'admin', 'aura', '', 'super')
    _login(client)
    back = client.get('/oauth/authorize', params=query, follow_redirects=False)
    exchange['code'] = parse_qs(urlparse(back.headers['location']).query)['code'][0]
    renewed = client.post('/oauth/token', data={**exchange, 'code_verifier': verifier}).json()
    client.cookies.clear()
    # Signing out of DT Analyzer signs out of every tool.
    _login(client)
    out = client.get('/oauth/logout', params={'client_id': 'aura-web', 'post_logout_redirect_uri': 'https://aura.example.com/callback',
                                              'state': 's'}, follow_redirects=False)
    assert out.status_code == 303 and out.headers['location'] == 'https://aura.example.com/callback?state=s'
    assert client.post('/oauth/token', data={'grant_type': 'refresh_token', 'client_id': 'aura-web', 'client_secret': secret,
                                             'refresh_token': renewed['refresh_token']}).json()['error'] == 'invalid_grant'
    assert client.get('/oauth/authorize', params=query, follow_redirects=False).status_code == 303


def test_the_contract_documents_security_errors_webhooks_and_examples(client):
    from src.modules.integration import api

    contract = client.get('/api/v1/integration/openapi.json').json()
    assert {'OAuth2', 'DTASession'} <= set(contract['components']['securitySchemes'])
    flows = contract['components']['securitySchemes']['OAuth2']['flows']
    assert flows['clientCredentials']['tokenUrl'] == '/oauth/token' and flows['authorizationCode']['authorizationUrl'] == '/oauth/authorize'
    claim = contract['paths']['/api/v1/integration/handoffs/{handoff_id}/claim']['post']
    assert {'OAuth2': ['integration:write']} in claim['security'] and claim['description'] and claim['tags'] == ['Hand-offs']
    assert claim['responses']['409']['content']['application/problem+json']['schema']['$ref'].endswith('/Problem')
    assert not any(parameter['name'].lower() == 'authorization' for parameter in claim.get('parameters', []))
    assert set(contract['webhooks']) == {'handoff.created', 'handoff.updated', 'handoff.cancelled'}
    headers = {parameter['name'] for parameter in contract['webhooks']['handoff.created']['post']['parameters']}
    assert headers == {'X-DTA-Event', 'X-DTA-Delivery', 'X-DTA-Timestamp', 'X-DTA-Signature'}
    assert [tag['name'] for tag in contract['tags']] == ['Identity', 'Hand-offs', 'Files', 'Catalog', 'Events', 'Webhooks']
    for name in ('Handoff', 'HandoffCreate', 'Outcome', 'UploadResult', 'EventPage', 'Catalog', 'WebhookEvent', 'Problem'):
        assert contract['components']['schemas'][name].get('examples'), name
    assert client.get('/api/v1/integration/docs').status_code == 200 and client.get('/api/v1/integration/redoc').status_code == 200
    assert api.SESSION_COOKIE_NAME == core.SESSION_COOKIE

    # A request that is not valid: an RFC 9457 problem in the API, the usual answer of FastAPI elsewhere.
    _login(client)
    invalid = client.post('/api/v1/integration/handoffs', json={'tool': 'nobody'})
    assert invalid.status_code == 422 and invalid.headers['content-type'] == 'application/problem+json'
    assert invalid.json()['title'] == 'Unprocessable Content' and invalid.json()['errors']
    assert client.get('/api/v1/integration/handoffs?limit=0').headers['content-type'] == 'application/problem+json'
    assert 'detail' in client.post('/oauth/token', data={}).json()


def test_a_tool_opens_its_cases_and_is_told_when_a_user_signs_out_or_is_deactivated(client):
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs

    from src.modules.integration import backchannel, tokens

    received = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - the name http.server calls
            received.append(parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())['logout_token'][0])
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):  # quiet
            pass

    server = HTTPServer(('127.0.0.1', 0), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False).status_code == 303
        page = client.post('/admin/integration/clients', data={
            'customer_id': _customer(), 'tool': 'genbox', 'client_id': 'genbox-cases', 'case_url_template': 'https://genbox.example.com/cases/{handoff_id}',
            'backchannel_logout_uri': f'http://127.0.0.1:{server.server_port}/logout', 'redirect_uris': 'https://genbox.example.com/cb'})
        assert 'Secrets of genbox-cases' in page.text and 'Webhook secret' in page.text
        assert 'must contain {handoff_id}' in client.post('/admin/integration/clients', data={
            'customer_id': _customer(), 'tool': 'etna', 'client_id': 'etna-cases', 'case_url_template': 'https://etna.example.com/cases'}).text
        # Every hand-off of the tool says where it opens there.
        handoff = client.post('/api/v1/integration/handoffs', json={'tool': 'genbox', 'scope': {'workspace': core.active_workspace.name}}).json()
        assert handoff['case_url'] == f"https://genbox.example.com/cases/{handoff['id']}"
        assert client.get(f"/api/v1/integration/handoffs/{handoff['id']}").json()['case_url'] == handoff['case_url']

        # Deactivated in Super Admin: the tool is told at once (a logout_token for it, with the user and the event).
        created = client.post('/admin/users', data={'username': 'EUSER77', 'password': 'secret12345', 'role': 'user-viewer'},
                              follow_redirects=False)
        assert created.status_code == 303
        target = next(row for row in core.repository.list_users() if str(row['username']) == 'EUSER77')
        client.post(f"/admin/users/{target['id']}/update", data={'username': 'EUSER77', 'role': 'user-viewer'},
                    headers={'X-Requested-With': 'XMLHttpRequest'})
        deadline = time.monotonic() + 10
        while not received and time.monotonic() < deadline:
            time.sleep(0.05)
        claims = tokens.verify(core.repository, received[-1], audience='genbox-cases')
        assert claims['sub'] == 'EUSER77' and backchannel.EVENT in claims['events']
        # Signing out of every tool tells it too.
        client.get('/oauth/logout', follow_redirects=False)
        deadline = time.monotonic() + 10
        while len(received) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert tokens.verify(core.repository, received[-1], audience='genbox-cases')['sub'] == 'super'
    finally:
        server.shutdown()


def test_the_interactive_references_are_one_click_away_from_the_help_and_admin(client):
    # Help Navigation lists them below the chapter, opened in a new tab, after the page of the integration of the tools.
    documents = {item['relative_path']: item for item in client.get('/api/documents/help-index').json()['documents']}
    assert documents['integration-api.md']['children'][:3] == [
        {'label': 'Active Testing Tools Integration', 'url': '/documents/reports/active-testing-integration'},
        {'label': 'API Reference (Swagger UI)', 'url': '/api/v1/integration/docs', 'new_tab': True},
        {'label': 'API Reference (ReDoc)', 'url': '/api/v1/integration/redoc', 'new_tab': True},
    ]
    # The integration guide of each tool, a page of the Help, for its product owner.
    guides = documents['integration-api.md']['children'][3:]
    assert [item['label'] for item in guides] == [f'{name} Integration Guide' for name in ('GenBox', 'ETNA', 'ATAS', 'SPECTRE', 'AURA')]
    for guide in guides:
        assert 'new_tab' not in guide and client.get(guide['url']).status_code == 200
        page = client.get('/api/documents/help/' + guide['url'].split('/documents/view/help/', 1)[1]).json()['content']
        assert 'Draft to agree with the owner' in page and '../integration-api.md#integration-guides-per-tool' in page
    assert '| [GenBox Integration Guide](integration-guides/genbox.md) |' in client.get('/api/documents/help/integration-api.md').json()['content']
    view = client.get('/documents/view/help/integration-api.md').text
    assert "if (child.new_tab) {" in view
    # Every chapter and its links in view, without a scroll of the panel (it scrolls with the page when taller).
    assert 'fitHelpNavigation();' in view and "classList.toggle('is-taller-than-window'" in view
    css = (Path(core.PROJECT_ROOT) / 'src' / 'web_interface' / 'static' / 'css' / 'core' / 'app.css').read_text(encoding='utf-8')
    assert '.doc-layout > .help-navigator-inline { max-height: none; overflow: visible; }' in css
    # The chapter starts with its buttons; Super Admin → Integration API has them too, and it is a section of Super Admin (its
    # floating bar and Modules & Sections), never of Admin.
    chapter = client.get('/api/documents/help/integration-api.md').json()['content']
    assert '<a class="api-reference-link" href="/api/v1/integration/docs" target="_blank"' in chapter
    assert '<a class="api-reference-link secondary" href="/api/v1/integration/redoc" target="_blank"' in chapter
    assert client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False).status_code == 303
    page = client.get('/super-admin').text
    assert 'class="api-reference-link" href="/api/v1/integration/docs"' in page and 'href="/api/v1/integration/redoc"' in page
    assert 'href="/super-admin#section-integration-api"' in page and 'id="integration-api"' in page
    assert 'id="integration-api"' not in client.get('/admin').text
    # Both open without signing in, with the icon of DT Analyzer.
    client.cookies.clear()
    for path in ('/api/v1/integration/docs', '/api/v1/integration/redoc'):
        page = client.get(path)
        assert page.status_code == 200 and '/favicon.ico' in page.text and '/api/v1/integration/openapi.json' in page.text
