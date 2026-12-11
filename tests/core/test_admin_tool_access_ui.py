"""Users & Access: the tools of each user (ticket #247), their column, dialog, filter and bulk change in the Users table."""
import re

import src.DriveTestAnalyzer as core


def login(client, username='super', password='super123'):
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303


def test_users_table_has_the_tools_column_dialog_filter_and_bulk_choice(client):
    core.repository.create_user('EUSERTA', 'secret123', 'user-viewer')
    login(client)
    page = client.get('/super-admin')
    assert page.status_code == 200
    html = page.text
    for hook in ('data-users-tools-heading', 'data-user-tools-dialog', 'data-user-tools-choices', 'data-user-tools-form',
                 'data-user-tools-save', 'data-user-tools-cancel', 'data-users-filter="tool"', 'data-users-bulk-tools',
                 'data-users-bulk-tool', 'data-users-bulk-tool-role', 'data-users-bulk-tool-button="give"',
                 'data-users-bulk-tool-button="take"', "fetch('/api/admin/tool-access'"):
        assert hook in html, hook
    rows = {match.group(1): match.group(0) for match in re.finditer(
        r'<tr data-user-row [^>]*data-username="([^"]+)".*?</tr>', html, re.S)}
    # Every row has its tools cell and its Tools button; super-admins have every tool, so theirs is not changed here.
    assert all('data-user-tools>' in row and 'data-user-tools-edit' in row for row in rows.values())
    assert 'All tools' in rows['super'] and re.search(r'data-user-tools-edit[^>]*disabled', rows['super'])
    assert 'title="Tools"' in rows['EUSERTA'] and 'All tools' not in rows['EUSERTA']
    # The creation row keeps one cell per column (its fields are labelled by the column titles).
    header = re.search(r'<table class="users-table">\s*<thead><tr>(.*?)</tr></thead>', html, re.S).group(1)
    create_row = re.search(r'<tr class="users-create-row".*?</tr>', html, re.S).group(0)
    assert header.count('<th') == create_row.count('<td')


def test_tools_of_users_are_given_read_back_and_taken_away(client):
    for username in ('EUSERTA', 'EUSERTB'):
        core.repository.create_user(username, 'secret123', 'user-viewer')
    login(client)
    read = client.get('/api/admin/tool-access')
    assert read.status_code == 200
    payload = read.json()
    tools = [entry['tool'] for entry in payload['catalog']]
    assert tools[0] == 'dt-analyzer' and 'etna' in tools
    assert isinstance(payload['enforced'], bool) and isinstance(payload['pending'], list)
    # ETNA with roles: a user is given it as Editor and reads it back (the chip shows "ETNA · Editor").
    assert client.put('/api/admin/tool-access/catalog/etna', json={'roles': ['Viewer', 'Editor']}).status_code == 200
    given = client.put('/api/admin/tool-access/users/EUSERTA', json={'tools': {'dt-analyzer': '', 'etna': 'Editor'}})
    assert given.status_code == 200
    assert given.json()['tools'] == {'dt-analyzer': '', 'etna': 'Editor'}
    assert client.get('/api/admin/tool-access').json()['access']['EUSERTA']['etna'] == 'Editor'
    # Several users at once: ETNA given to both (the first role when none is chosen), then taken away from both.
    bulk = client.post('/api/admin/tool-access/bulk', json={'usernames': ['EUSERTA', 'EUSERTB'], 'tool': 'etna', 'role': '', 'give': True})
    assert bulk.status_code == 200
    assert set(bulk.json()['changed']) == {'EUSERTA', 'EUSERTB'}
    assert bulk.json()['access']['EUSERTB']['etna'] == 'Viewer'
    taken = client.post('/api/admin/tool-access/bulk', json={'usernames': ['EUSERTA', 'EUSERTB'], 'tool': 'etna', 'give': False})
    assert taken.status_code == 200
    access = client.get('/api/admin/tool-access').json()['access']
    assert all('etna' not in access.get(username, {}) for username in ('EUSERTA', 'EUSERTB'))
    assert access['EUSERTA'] == {'dt-analyzer': ''}
    # One user: every tool taken away.
    assert client.put('/api/admin/tool-access/users/EUSERTA', json={'tools': {}}).json()['tools'] == {}
    assert client.put('/api/admin/tool-access/users/NOBODY', json={'tools': {}}).status_code == 404
    # Only administrators read or change the tools of the users.
    login(client, 'EUSERTB', 'secret123')
    assert client.get('/api/admin/tool-access').status_code == 403
