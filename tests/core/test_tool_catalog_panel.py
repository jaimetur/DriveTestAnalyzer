"""Ticket #247: Super Admin → Integration API → Tools, the catalog of the tools and the switch of the access."""
from __future__ import annotations


def _login_super(client) -> None:
    assert client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False).status_code == 303


def test_the_tools_section_is_in_the_integration_api_panel(client):
    _login_super(client)
    page = client.get('/super-admin').text
    panel = page.split('id="integration-api"', 1)[1].split('</details>', 1)[0]
    assert 'data-tool-catalog' in panel and '<h3>Active Test Tools</h3>' in panel
    assert 'data-tool-catalog-rows' in panel and '<th>Launch Address</th>' in panel and '<th>Approvers</th>' in panel
    assert 'Check the access to the tools' in panel and 'data-tool-access-enforced' in panel
    assert 'href="/super-admin#users"' in panel and 'href="/tools"' in panel
    # The rows and the switch are read from and saved through the API.
    assert "'/api/admin/tool-access'" in page and '/api/admin/tool-access/catalog/' in page and "'/api/admin/tool-access/settings'" in page


def test_a_tool_is_changed_and_read_back(client):
    _login_super(client)
    catalog = client.get('/api/admin/tool-access').json()['catalog']
    assert catalog[0]['tool'] == 'dt-analyzer' and 'etna' in [item['tool'] for item in catalog]

    changed = client.put('/api/admin/tool-access/catalog/etna',
                         json={'launch_url': 'https://etna.example.com/', 'roles': ['Viewer', 'Editor']})
    assert changed.status_code == 200, changed.text
    assert changed.json()['tool']['launch_url'] == 'https://etna.example.com/'
    etna = next(item for item in client.get('/api/admin/tool-access').json()['catalog'] if item['tool'] == 'etna')
    assert etna['launch_url'] == 'https://etna.example.com/' and etna['roles'] == ['Viewer', 'Editor']

    # An address that is not https://, http:// or a path is refused, with the reason, and nothing changes.
    refused = client.put('/api/admin/tool-access/catalog/etna', json={'launch_url': 'etna.example.com'})
    assert refused.status_code == 400 and 'https://' in refused.json()['detail']
    etna = next(item for item in client.get('/api/admin/tool-access').json()['catalog'] if item['tool'] == 'etna')
    assert etna['launch_url'] == 'https://etna.example.com/'


def test_the_switch_turns_the_access_off_and_on(client):
    _login_super(client)
    assert client.get('/api/admin/tool-access').json()['enforced'] is True
    assert client.put('/api/admin/tool-access/settings', json={'enforced': False}).json() == {'enforced': False}
    assert client.get('/api/admin/tool-access').json()['enforced'] is False
    assert client.put('/api/admin/tool-access/settings', json={'enforced': True}).json() == {'enforced': True}
    assert client.get('/api/admin/tool-access').json()['enforced'] is True
