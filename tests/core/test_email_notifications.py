"""The emails of the tool through Email Delivery (an SMTP server): access requests and the
activation of their users, password resets from the login page, the email address of each user, the updates of Ticket
Center for the reporters of the tickets, and the download links of the Reporting emails."""
import json
from datetime import datetime, timedelta
import re
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

import src.DriveTestAnalyzer as core
from src.modules.core import email_delivery, notifications
from src.modules.core.email_markdown import markdown_html
from src.modules.reporting import report_tasks
from src.modules.core.repository import derived_email

class FakeSMTP:
    """An SMTP server that takes every email (the settings of the tests send through ``mail.example.com``)."""
    esmtp_features: dict = {}

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def starttls(self, **kwargs):
        pass

    def login(self, *args):
        pass

    def send_message(self, message):
        pass


@pytest.fixture()
def outbox(monkeypatch):
    """The emails the tool sends through its SMTP server, sent at once (not in the background)."""
    received = []
    real_send = email_delivery.send_email

    def send(settings, recipients, subject, text, html, attachments=None, *, cc=None, reply_to='', kind='message', thread=''):
        real_send(settings, recipients, subject, text, html, attachments, cc=cc, reply_to=reply_to, kind=kind, thread=thread)
        received.append({'kind': kind, 'to': ';'.join(recipients), 'cc': ';'.join(cc or []),
                         'reply_to': reply_to or settings.get('from_address') or '', 'subject': email_delivery.subject_line(subject),
                         'html': html, 'attachments': [name for name, _path in attachments or []]})

    monkeypatch.setattr(email_delivery.smtplib, 'SMTP', FakeSMTP)
    monkeypatch.setattr(email_delivery, 'send_email', send)
    monkeypatch.setattr(notifications, 'send_email', send)
    monkeypatch.setattr(core, 'send_email', send)
    monkeypatch.setattr(notifications, 'submit', lambda task: task())
    # Each change of a ticket emailed at once (the changes made one after another wait for each other otherwise).
    monkeypatch.setattr(notifications, 'TICKET_EMAIL_WAIT_SECONDS', 0)
    return received


def use_smtp(**values):
    email_delivery.save_email_delivery_settings(core.repository, {
        'host': 'mail.example.com', 'port': 587, 'security': 'none', 'from_address': 'admin@example.com', 'max_attachments_mb': 20,
        'link_days': 7, **values,
    }, keep_password=False)
    # The links of the emails take the Public address of the server of Application Runtime.
    core.repository.set_application_state(core.RUNTIME_CONFIGURATION_STATE_KEY, json.dumps({'public_address': 'https://tool.example:8443'}))


def login(client, username='super', password='super123'):
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303


def logged(action):
    return [json.loads(row['details']) for row in core.repository.list_logs() if row['action'] == action]


def test_email_delivery_sends_through_an_smtp_server(client, outbox):
    # The download links of the report emails work 60 days unless Email Delivery says otherwise.
    assert core.email_delivery_settings(core.repository)['link_days'] == 60
    # A outbox address saved by an earlier version is dropped once Email Delivery is saved.
    core.repository.set_application_state(email_delivery.EMAIL_DELIVERY_STATE_KEY, json.dumps({
        'transport': 'webhook', 'webhook_url': 'https://flow.example/secret-signature'}))
    login(client)
    form = {'host': 'mail.example.com', 'port': '587', 'security': 'none', 'username': 'admin', 'password': 'secret-password',
            'from_address': 'admin@example.com', 'max_attachments_mb': '20', 'link_days': '5', 'notify_tickets': 'true'}
    saved = client.post('/admin/email-delivery', data=form, follow_redirects=False)
    assert saved.status_code == 303 and 'error' not in saved.headers['location']
    settings = core.email_delivery_settings(core.repository, include_password=True)
    assert (settings['configured'], settings['host'], settings['password'], settings['link_days']) == (True, 'mail.example.com', 'secret-password', 5)
    assert 'transport' not in settings and 'webhook' not in core.repository.get_application_state(email_delivery.EMAIL_DELIVERY_STATE_KEY)
    # Unchecked switches are off; the password is a secret the page never shows, kept when left empty.
    assert (settings['notify_tickets'], settings['notify_access_requests']) == (True, False)
    page = client.get('/admin').text
    assert 'Configured · SMTP server' in page and 'secret-password' not in page
    assert 'Power Automate' not in page and 'name="transport"' not in page and 'name="webhook_url"' not in page
    client.post('/admin/email-delivery', data={**form, 'password': ''})
    assert core.email_delivery_settings(core.repository, include_password=True)['password'] == 'secret-password'
    assert 'secret-password' not in json.dumps(logged('save_email_delivery'))
    invalid = client.post('/admin/email-delivery', data={**form, 'port': '0'}, follow_redirects=False)
    assert 'error=' in invalid.headers['location']
    tested = client.post('/admin/email-delivery/test', data={'recipient': 'someone@example.com'}, follow_redirects=False)
    assert 'notice=' in tested.headers['location'], tested.headers['location']
    message = outbox[-1]
    assert message['kind'] == 'test' and message['to'] == 'someone@example.com'
    # Every email of the tool starts its subject with the prefix of the tool, once.
    assert message['subject'] == 'DT Analyzer - Test email' and email_delivery.subject_line(message['subject']) == message['subject']
    assert message['reply_to'] == 'admin@example.com' and 'can deliver its emails' in message['html']


def test_signed_links_expire_and_cannot_be_forged(client):
    token = email_delivery.sign_link(core.repository, {'k': 'report-file', 'p': 'run/file.pptx'}, seconds=60)
    assert email_delivery.read_link(core.repository, token, 'report-file')['p'] == 'run/file.pptx'
    assert email_delivery.read_link(core.repository, token, 'password-reset') is None
    body, signature = token.split('.')
    assert email_delivery.read_link(core.repository, f'{body[:-2]}xx.{signature}', 'report-file') is None
    expired = email_delivery.sign_link(core.repository, {'k': 'report-file', 'p': 'x'}, seconds=-1)
    assert email_delivery.read_link(core.repository, expired, 'report-file') is None


def test_users_have_an_email_derived_from_their_names_that_they_and_the_administrators_change(client):
    assert derived_email('José María', 'García López') == 'jose.maria.garcia.lopez@ericsson.com'
    assert derived_email('Ana', '') == ''
    # The accounts of earlier versions get it once, unless two would share it.
    for username, first, last in (('EAAAAAA', 'Ana', 'Ruiz'), ('EBBBBBB', 'Luis', 'Paz'), ('ECCCCCC', 'Luis', 'Paz')):
        core.repository.create_user(username, 'secret123', 'user-editor', first_name=first, last_name=last)
    with core.repository.global_connection() as conn:
        conn.execute('ALTER TABLE users DROP COLUMN email')
    core.repository.initialize()
    emails = {row['username']: row['email'] for row in core.repository.list_users()}
    assert (emails['EAAAAAA'], emails['EBBBBBB'], emails['ECCCCCC']) == ('ana.ruiz@ericsson.com', '', '')
    # Each user changes it from the account badge.
    login(client)
    page = client.get('/documents/view/help').text
    assert 'data-account-email-open' in page and 'Email preferences' in page
    assert client.post('/account/email', data={'email': 'not an address'}).status_code == 400
    assert client.post('/account/email', data={'email': 'super.user@example.com'}).json()['email'] == 'super.user@example.com'
    assert client.get('/account/email').json()['email'] == 'super.user@example.com'
    assert logged('change_email')[-1] == {'changes': {'email': ['', 'super.user@example.com']}}
    # And the super-admins from Users.
    user_id = next(int(row['id']) for row in core.repository.list_users() if row['username'] == 'EBBBBBB')
    response = client.post(f'/admin/users/{user_id}/update', data={'username': 'EBBBBBB', 'role': 'user-editor', 'active': '1',
                                                                   'email': 'luis.x.paz@example.com', 'edited_field': 'email'},
                           headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'})
    assert response.status_code == 200 and response.json()['user']['email'] == 'luis.x.paz@example.com'
    assert logged('update_user')[-1]['changes']['email'] == ['', 'luis.x.paz@example.com']
    assert 'luis.x.paz@example.com' in client.get('/super-admin').text
    # It travels with Users & Access: a package of before keeps the local address.
    payload = core.repository.users_access_payload({})
    account = next(item for item in payload['users'] if item['username'] == 'EBBBBBB')
    assert account['email'] == 'luis.x.paz@example.com'
    core.repository.set_user_email('EBBBBBB', 'changed@example.com')
    core.repository.merge_users_access(payload, {}, protected_username='super')
    assert core.repository.get_user('EBBBBBB').email == 'luis.x.paz@example.com'
    del account['email']
    core.repository.set_user_email('EBBBBBB', 'kept@example.com')
    core.repository.merge_users_access(payload, {}, protected_username='super')
    assert core.repository.get_user('EBBBBBB').email == 'kept@example.com'


def test_access_requests_are_emailed_and_the_requester_is_told_when_activated(client, outbox):
    use_smtp(notify_access_requests=True)
    uk = core.repository.save_workspace_group(None, 'UK', '', [core.active_workspace.id])
    profile = next(item for item in core.repository.list_modules_profiles() if item['name'] == 'All Modules')
    assert 'data-password-reset-open' in client.get('/login').text
    request = {'username': 'eabcdef', 'first_name': 'Ana', 'last_name': 'García', 'email': 'ana.garcia@ericsson.com',
               'password': 'secret1', 'password_confirmation': 'secret1', 'workspace_group_ids': [uk], 'modules_profile_id': profile['id']}
    assert client.post('/api/access-requests', json={**request, 'email': ''}).json()['detail'] == 'Enter your email address.'
    assert client.post('/api/access-requests', json={**request, 'email': 'nope'}).json()['detail'] == 'Enter a valid email address.'
    response = client.post('/api/access-requests', json=request)
    assert response.status_code == 201, response.text
    assert response.json()['email_sent'] is True
    message = outbox[-1]
    assert message['kind'] == 'access_request' and message['to'] == 'jaime.tur@ericsson.com'
    assert message['cc'].split(';')[-1] == 'ana.garcia@ericsson.com' and len(message['cc'].split(';')) == 5
    assert message['reply_to'] == 'ana.garcia@ericsson.com' and message['subject'] == 'DT Analyzer - Access request: EABCDEF'
    assert 'on behalf of <strong>Ana García</strong>' in message['html'] and 'mailto:ana.garcia@ericsson.com' in message['html']
    # In sections, not the text of the mail application (whose line breaks a mail client ignores): the approval in a box,
    # the details in a table and a button to Super Admin at the Public address.
    assert 'Approval needed' in message['html'] and 'pre-wrap' not in message['html']
    assert 'href="https://tool.example:8443/super-admin"' in message['html']
    assert 'User EABCDEF' in notifications.html_to_text(message['html'])
    assert core.repository.get_user('EABCDEF').email == 'ana.garcia@ericsson.com'
    assert logged('email_sent')[-1]['kind'] == 'access_request'
    # Once a super-admin activates the user, the requester is told.
    login(client)
    user_id = next(int(row['id']) for row in core.repository.list_users() if row['username'] == 'EABCDEF')
    client.post('/admin/users/bulk', data={'user_ids': [user_id], 'action': 'activate'})
    granted = outbox[-1]
    assert granted['kind'] == 'access_granted' and granted['to'] == 'ana.garcia@ericsson.com'
    # Copied to everyone the request went to: the administrator and the approvers.
    assert granted['cc'].split(';') == [message['to'], *message['cc'].split(';')[:-1]]
    assert granted['subject'] == 'DT Analyzer - Your access has been granted'
    assert 'https://tool.example:8443/login' in granted['html'] and 'EABCDEF' in granted['html']
    # Not again for a user that waits for nothing.
    count = len(outbox)
    client.post('/admin/users/bulk', data={'user_ids': [user_id], 'action': 'activate'})
    assert len(outbox) == count
    # Without the switch, the requester sends it from its mail client.
    use_smtp(notify_access_requests=False)
    other = client.post('/api/access-requests', json={**request, 'username': 'eghijkl', 'email': 'luis@ericsson.com'})
    assert other.json()['email_sent'] is False and len(outbox) == count


def test_a_user_who_forgot_the_password_chooses_a_new_one_from_an_emailed_link(client, outbox):
    use_smtp()
    core.repository.create_user('EPENDNG', 'old-secret', 'user-editor', active=False, email='pending@example.com')
    core.repository.create_user('ENOMAIL', 'old-secret', 'user-editor')
    assert client.post('/api/password-reset', json={'username': 'enobody'}).status_code == 404
    assert 'no email address' in client.post('/api/password-reset', json={'username': 'enomail'}).json()['detail']
    response = client.post('/api/password-reset', json={'username': 'ependng'})
    assert response.status_code == 200, response.text
    assert response.json()['email'] == 'p******@example.com'
    # One link a minute.
    assert client.post('/api/password-reset', json={'username': 'ependng'}).status_code == 429
    message = outbox[-1]
    assert message['kind'] == 'password_reset' and message['to'] == 'pending@example.com'
    assert message['subject'] == 'DT Analyzer - Choose a new password'
    link = re.search(r'href="(https://tool\.example:8443/login\?reset_token=[^"]+)"', message['html']).group(1)
    token = parse_qs(urlsplit(link.replace('&amp;', '&')).query)['reset_token'][0]
    page = client.get(f'/login?reset_token={token}').text
    assert 'Choose a new password' in page and 'EPENDNG' in page
    assert client.post('/api/password-reset/confirm', json={'token': token, 'password': 'new', 'password_confirmation': 'other'}).status_code == 400
    done = client.post('/api/password-reset/confirm', json={'token': token, 'password': 'new-secret', 'password_confirmation': 'new-secret'})
    assert done.json() == {'username': 'EPENDNG', 'active': False}
    assert core.verify_password('new-secret', core.repository.get_user('EPENDNG').password_hash)
    # The link works once.
    assert client.post('/api/password-reset/confirm', json={'token': token, 'password': 'x', 'password_confirmation': 'x'}).status_code == 400
    assert 'expired or was already used' in client.get(f'/login?reset_token={token}').text
    assert [item['email'] for item in logged('password_reset_requested')] == ['pending@example.com'] and logged('password_reset')


def test_the_texts_of_a_ticket_email_read_with_their_formats_as_on_the_page_of_the_ticket():
    text = ('## Problem\nCategory: Bug Fixes:\n- One **bold** `code`\n  - Nested, like #7 and #8\n1. First\n2. Second\n'
            '> [!WARNING] Careful\n> Read it.\n\n```\n<b>raw</b>\n```\n[page](/tickets) [bad](javascript:alert(1)) <script>x</script>')
    markup = markdown_html(text, base_url='https://tool.example:8443', tickets={7: 'Seven'})
    blocks = re.findall(r'<div[^>]*>(.*?)</div>', markup)
    assert blocks[:2] == ['Problem', 'Category: Bug Fixes:'] and 'font-size:1.25em">Problem' in markup
    assert '•&nbsp;</span>One <strong>bold</strong> <code' in markup and '◦&nbsp;</span>Nested' in markup
    assert '1.&nbsp;</span>First' in markup and '2.&nbsp;</span>Second' in markup
    # Only the tickets given are linked; the pages of the tool at its address; never a script.
    assert '<a href="https://tool.example:8443/tickets/7" title="Seven"' in markup and 'tickets/8' not in markup
    assert 'href="https://tool.example:8443/tickets"' in markup and 'javascript' not in markup.replace('(javascript:alert(1))', '')
    assert '<script>' not in markup and '&lt;script&gt;' in markup and '&lt;b&gt;raw&lt;/b&gt;</pre>' in markup
    assert 'border-left:4px solid #a8590a' in markup and 'Careful</div><div>Read it.</div>' in markup
    # The text of the email keeps one line per line.
    assert notifications.html_to_text(markup).splitlines()[:4] == ['Problem', 'Category: Bug Fixes:', '• One bold code', '◦ Nested, like #7 and #8']
    # A text whose formats would make the email too long goes line by line as it was written.
    long = notifications.text_block('\n'.join(f'- **{index}**' for index in range(300)))
    assert len(long) < notifications.TEXT_HTML_LIMIT and '- **0**<br>- **1**<br>' in long


def test_the_changes_of_a_ticket_made_one_after_another_reach_each_recipient_in_one_email(client, outbox, monkeypatch):
    use_smtp(notify_tickets=True)
    monkeypatch.setattr(notifications, 'TICKET_EMAIL_WAIT_SECONDS', 60)
    user_id = core.repository.create_user('EREPORT', 'secret123', 'user-editor', first_name='Ereport', last_name='User',
                                          email='reporter@example.com')
    profile = next(item['id'] for item in core.repository.list_modules_profiles() if item['name'] == 'All Modules')
    core.repository.set_users_modules_profile([user_id], profile)
    core.invalidate_module_access_cache()
    login(client, 'EREPORT', 'secret123')
    number = client.post('/api/tickets', data={'title': 'Export fails', 'description': 'It fails.', 'module': 'scoring',
                                               'priority': 'P2', 'ticket_type': 'bug'}).json()['id']
    login(client)
    client.post(f'/api/tickets/{number}/manage', data={'status': 'in_progress'})
    client.post(f'/api/tickets/{number}/comments', data={'body': 'Looking at it.'})
    client.post(f'/api/tickets/{number}/manage', data={'status': 'resolved'})
    # Nothing goes while more changes may come; then one email tells all of them, in the order they were made.
    assert outbox == []
    notifications.flush_ticket_emails()
    assert [(item['to'], item['subject']) for item in outbox] == [('reporter@example.com', f'DT Analyzer - Ticket #{number}: Export fails')]
    page = outbox[0]['html']
    assert ('<span style="color:#1E61A3">New Ticket</span><span style="color:#9ca3af">, </span><span style="color:#2563EB">In Progress'
            '</span><span style="color:#9ca3af">, </span><span style="color:#0F766E">New Comment</span><span style="color:#9ca3af">, '
            f'</span><span style="color:#15803D">Resolved</span><span style="color:#9ca3af"> · </span>Ticket #{number}: Export fails</p>') in page
    assert page.index('It fails.') < page.index('Looking at it.') < page.rindex('Resolved')
    assert 'Status: Resolved' in page and page.count('border-left:3px solid') == 4
    assert logged('email_sent')[-1]['events'] == ['created', 'managed', 'commented', 'managed']
    # Changes that would make one email too long go in one email each.
    monkeypatch.setattr(notifications, 'TICKET_DIGEST_HTML_LIMIT', 100)
    client.post(f'/api/tickets/{number}/comments', data={'body': 'One more.'})
    client.post(f'/api/tickets/{number}/comments', data={'body': 'And another.'})
    notifications.flush_ticket_emails()
    assert ['One more.' in item['html'] for item in outbox[1:]] == [True, False] and 'And another.' in outbox[-1]['html']


def test_the_reporter_of_a_ticket_is_told_of_its_changes_also_in_the_tickets_that_mention_it(client, outbox):
    use_smtp(notify_tickets=True)
    for username, email in (('EREPORT', 'reporter@example.com'), ('EOTHERS', 'others@example.com')):
        user_id = core.repository.create_user(username, 'secret123', 'user-editor', first_name=username.title(), last_name='User',
                                              email=email)
        profile = next(item['id'] for item in core.repository.list_modules_profiles() if item['name'] == 'All Modules')
        core.repository.set_users_modules_profile([user_id], profile)
    core.invalidate_module_access_cache()
    login(client, 'EREPORT', 'secret123')
    first = client.post('/api/tickets', data={'title': 'Export fails', 'description': 'It fails.', 'module': 'scoring', 'priority': 'P2',
                                              'ticket_type': 'bug'}).json()['id']
    # Its reporter gets the confirmation.
    # Every email of a ticket has the same subject (one conversation in the mail client); its title says what happened.
    assert [(item['to'], item['subject']) for item in outbox] == [('reporter@example.com', f'DT Analyzer - Ticket #{first}: Export fails')]
    assert f'<span style="color:#1E61A3">New Ticket</span><span style="color:#9ca3af"> · </span>Ticket #{first}: Export fails</p>' in outbox[-1]['html']
    assert f'https://tool.example:8443/tickets/{first}' in outbox[-1]['html'] and 'It fails.' in outbox[-1]['html']
    # Its own comments are told to it too.
    client.post(f'/api/tickets/{first}/comments', data={'body': 'More details.'})
    assert [item['to'] for item in outbox] == ['reporter@example.com', 'reporter@example.com'] and 'More details.' in outbox[-1]['html']
    login(client, 'EOTHERS', 'secret123')
    client.post(f'/api/tickets/{first}/comments', data={'body': 'I see it too.'})
    # Whoever comments it is emailed its comment as well.
    commented = {item['to']: item for item in outbox[-2:]}
    assert set(commented) == {'reporter@example.com', 'others@example.com'}
    reported = commented['reporter@example.com']
    assert reported['subject'] == f'DT Analyzer - Ticket #{first}: Export fails'
    assert '<span style="color:#0F766E">New Comment</span>' in reported['html']
    assert 'Eothers User</strong> added a comment' in reported['html'] and 'I see it too.' in reported['html']
    # A ticket of another reporter that mentions it: its reporter is told of the new ticket and of its changes.
    second = client.post('/api/tickets', data={'title': 'Same as before', 'description': f'Like #{first}.', 'priority': 'P3',
                                               'ticket_type': 'bug'}).json()['id']
    told = {item['to']: item for item in outbox[-2:]}
    assert set(told) == {'others@example.com', 'reporter@example.com'}
    assert f'mentions your ticket <strong>#{first}</strong> (Export fails)' in told['reporter@example.com']['html']
    assert f'Like <a href="https://tool.example:8443/tickets/{first}" title="Export fails"' in told['reporter@example.com']['html']
    count = len(outbox)
    login(client)
    client.post(f'/api/tickets/{second}/manage', data={'status': 'in_progress'})
    assert {item['to'] for item in outbox[count:]} == {'others@example.com', 'reporter@example.com'}
    assert all('In Progress' in item['html'] for item in outbox[count:])
    assert all('<span style="color:#2563EB">In Progress</span>' in item['html'] for item in outbox[count:])
    assert {item['subject'] for item in outbox[count:]} == {f'DT Analyzer - Ticket #{second}: Same as before'}
    count = len(outbox)
    client.post(f'/api/tickets/{second}/manage', data={'status': 'resolved'})
    assert all('<span style="color:#15803D">Resolved</span>' in item['html'] for item in outbox[count:]) and outbox[count:]
    assert logged('email_sent')[-1]['kind'] == 'ticket'
    # Without the switch, nothing is sent.
    use_smtp(notify_tickets=False)
    count = len(outbox)
    client.post(f'/api/tickets/{first}/comments', data={'body': 'Quiet.'})
    assert len(outbox) == count


def test_email_delivery_has_no_list_of_users_told_of_their_own_changes_since_everybody_is(client):
    login(client)
    page = client.get('/admin').text
    assert 'own_ticket_changes_users' not in page and 'Their Own Changes' not in page
    assert 'own_ticket_changes_users' not in core.email_delivery_settings(core.repository)


def test_whoever_commented_a_ticket_and_the_users_of_email_every_ticket_to_get_its_emails(client, outbox):
    use_smtp(notify_tickets=True)
    profile = next(item['id'] for item in core.repository.list_modules_profiles() if item['name'] == 'All Modules')
    for username in ('EREPORT', 'EWATCH', 'ECOMMENT', 'EOTHER'):
        user_id = core.repository.create_user(username, 'secret123', 'user-editor', first_name=username.title(), last_name='User',
                                              email=f'{username.lower()}@example.com')
        core.repository.set_users_modules_profile([user_id], profile)
    core.invalidate_module_access_cache()
    assert core.email_delivery_settings(core.repository)['every_ticket_users'] == []
    login(client)
    form = {'host': 'mail.example.com', 'port': '587', 'security': 'none', 'from_address': 'admin@example.com', 'max_attachments_mb': '20',
            'link_days': '7', 'notify_tickets': 'true'}
    saved = client.post('/admin/email-delivery', data={**form, 'every_ticket_users': ['EWATCH']}, follow_redirects=False)
    assert saved.status_code == 303 and 'error' not in saved.headers['location']
    assert core.email_delivery_settings(core.repository)['every_ticket_users'] == ['EWATCH']
    assert logged('save_email_delivery')[-1]['changes']['every_ticket_users'] == [[], ['EWATCH']]
    page = client.get('/admin').text
    assert 'Email Every Ticket To' in page and 'name="every_ticket_users"' in page

    def told(action):
        count = len(outbox)
        action()
        notifications.flush_ticket_emails()
        return sorted(item['to'] for item in outbox[count:])

    # A new ticket: its reporter gets the confirmation and the users of Email Every Ticket To get it too.
    login(client, 'EREPORT', 'secret123')
    ticket = {}
    assert told(lambda: ticket.update(client.post('/api/tickets', data={
        'title': 'It fails', 'description': 'It fails.', 'priority': 'P3', 'ticket_type': 'bug'}).json())) == [
        'ereport@example.com', 'ewatch@example.com']
    number = ticket['id']
    # A comment: the reporter, the users of Email Every Ticket To and who wrote it.
    login(client, 'ECOMMENT', 'secret123')
    assert told(lambda: client.post(f'/api/tickets/{number}/comments', data={'body': 'Same here.'})) == [
        'ecomment@example.com', 'ereport@example.com', 'ewatch@example.com']
    # Whoever commented the ticket gets its later changes; a user who never commented it, does not.
    login(client, 'EREPORT', 'secret123')
    assert told(lambda: client.post(f'/api/tickets/{number}/comments', data={'body': 'More details.'})) == [
        'ecomment@example.com', 'ereport@example.com', 'ewatch@example.com']
    # A form that chooses nobody takes it back.
    login(client)
    client.post('/admin/email-delivery', data=form)
    assert core.email_delivery_settings(core.repository)['every_ticket_users'] == []


def test_reporting_emails_give_links_to_view_online_or_download_the_files_kept_on_the_server_after_signing_in(client, outbox, monkeypatch):
    from tests.reporting.test_reporting_jobs import RECIPIENTS, start_run, wait_for_run
    from src.modules.reporting.report_tasks import register_report_artifact_provider, save_task

    def generate(config, folder, stamp, user):
        path = folder / f'{stamp} - Big report.pptx'
        path.write_bytes(b'big report')
        # The PowerPoint of a report with its preview opens online too.
        (folder / '.report').mkdir(exist_ok=True)
        (folder / '.report' / 'report.json').write_text(json.dumps({'title': 'Big report', 'formats': {
            'powerpoint': {'file_name': path.name, 'previews': 1, 'navigation': []}}}), encoding='utf-8')
        other = folder / f'{stamp} - Big table.xlsx'
        other.write_bytes(b'big table')
        return [{'module': 'fake', 'title': 'Big report', 'file_name': path.name, 'size': 10, 'status': 'ready',
                 'details': ['Filter: everything']},
                {'module': 'fake', 'title': 'Big table', 'file_name': other.name, 'size': 9, 'status': 'ready', 'details': []}]

    register_report_artifact_provider('fake', 'Fake module', 'datasets-analysis', generate)
    try:
        use_smtp()
        # (Larger than the Attachment Size Limit: the email gives the links of the files.)
        monkeypatch.setattr(report_tasks, 'attachments_fit', lambda *args: False)
        login(client)
        task = save_task(core.repository, None, {
            'name': 'Weekly check', 'definition': {'modules': {'fake': {'enabled': True}}}, 'send_email': True,
            'recipients': 'a@example.com; b@example.com', 'schedule': {'mode': 'weekly', 'time': '08:00', 'weekdays': [0]}, 'enabled': False,
        }, 'super', **RECIPIENTS)
        run = wait_for_run(client, start_run(task))
        assert run['status'] == 'sent' and 'as links' in run['email_status'], run
        message = outbox[-1]
        assert message['kind'] == 'report' and message['to'] == 'a@example.com;b@example.com' and message['attachments'] == []
        assert message['subject'].startswith('DT Analyzer - Weekly check · ')
        assert 'onedrive' not in message and 'valid for 7 days' in message['html'] and 'Filter: everything' in message['html']
        assert 'Sign in to DriveTest Analyzer to view each file online or download it' in message['html']
        links = re.findall(r'href="(https://tool\.example:8443/reporting/files/[^"]+)"', message['html'])
        views = re.findall(r'href="(https://tool\.example:8443/reporting/view/[^"]+)"[^>]*>View Online<', message['html'])
        assert len(links) == 2 and run['artifacts'][0]['file_name'] in message['html']
        # Only the file with a preview opens online, with the same signed link as its download, before Download.
        assert len(views) == 1 and urlsplit(views[0]).path.rsplit('/', 1)[1] == urlsplit(links[0]).path.rsplit('/', 1)[1]
        assert message['html'].index(views[0]) < message['html'].index(links[0])
        report_file, table_file = (item['file_name'] for item in run['artifacts'])
        # Without signing in, a link asks to sign in first and the sign-in page returns to it: the download then starts
        # from a page that says so.
        path, view = urlsplit(links[0]).path, urlsplit(views[0]).path
        client.cookies.clear()
        asked = client.get(path, follow_redirects=False)
        assert asked.status_code == 303 and asked.headers['location'] == '/login?' + urlencode({'next': f'{path}?after_sign_in=1'})
        assert client.get(view, follow_redirects=False).headers['location'] == '/login?' + urlencode({'next': view})
        assert not logged('download_reporting_file_link')
        signed = client.post('/login', data={'username': 'super', 'password': 'super123', 'next': f'{path}?after_sign_in=1'},
                             follow_redirects=False)
        assert signed.headers['location'] == f'{path}?after_sign_in=1'
        page = client.get(signed.headers['location'])
        assert page.status_code == 200 and f'Downloading {report_file}' in page.text and f'url={path}"' in page.text
        downloaded = client.get(path)
        assert downloaded.status_code == 200 and downloaded.content == b'big report'
        event = logged('download_reporting_file_link')[-1]
        assert (event['file'], event['run_id'], event['workspace_id'], event['report_owner']) == (
            report_file, run['id'], core.active_workspace.id, 'super')
        assert [row['username'] for row in core.repository.list_logs() if row['action'] == 'download_reporting_file_link'] == ['super']
        assert client.get(path[:-3] + 'abc').status_code == 410
        # View Online opens the report of the run in the viewer of Reporting, in the format of the file.
        opened = client.get(view, follow_redirects=False)
        assert opened.status_code == 303 and opened.headers['location'] == '/reporting?' + urlencode({'report_run': run['id'],
                                                                                                         'format': 'powerpoint'})
        event = logged('view_reporting_file_link')[-1]
        assert (event['file'], event['run_id'], event['format'], event['name']) == (report_file, run['id'], 'powerpoint', 'Weekly check')
        # A file without a preview does not open online.
        table_link = urlsplit(links[1]).path.replace('/reporting/files/', '/reporting/view/')
        assert table_file in message['html'] and client.get(table_link, follow_redirects=False).status_code == 404
        # A user without access to the workspace of the report opens neither link.
        core.repository.create_user('ENOACCS', 'secret123', 'user-editor', email='noaccess@example.com')
        login(client, 'ENOACCS', 'secret123')
        assert client.get(path).status_code == 403 and client.get(view, follow_redirects=False).status_code == 403
        assert logged('report_email_link_denied')[-1] == {'file': report_file, 'workspace_id': core.active_workspace.id,
                                                          'reason': 'workspace_access'}
    finally:
        report_tasks.ARTIFACT_PROVIDERS.pop('fake', None)


def test_the_recipients_of_a_report_can_be_chosen_among_the_users_of_the_tool_with_an_email_address(client):
    core.repository.create_user('EWITHMAIL', 'secret123', 'user-editor', email='with.mail@example.com')
    core.repository.create_user('ENOMAIL', 'secret123', 'user-editor')
    core.repository.create_user('EINACTV', 'secret123', 'user-editor', active=False, email='inactive@example.com')
    member = next(row for row in core.repository.list_users() if row['username'] == 'EWITHMAIL')
    login(client)
    users = {person['username']: person for person in client.get('/api/reporting/recipients').json()['users']}
    # Only the active users with an email address, saying who could not open the links of the email.
    assert 'EWITHMAIL' in users and 'ENOMAIL' not in users and 'EINACTV' not in users
    assert users['EWITHMAIL'] == {'username': 'EWITHMAIL', 'name': 'EWITHMAIL', 'email': 'with.mail@example.com', 'can_open': False}
    core.repository.set_user_workspace_access(int(member['id']), [core.active_workspace.id])
    assert {person['username']: person for person in client.get('/api/reporting/recipients').json()['users']}['EWITHMAIL']['can_open']
    # The editor of a report says how to separate the addresses and offers Add users.
    page = client.get('/reporting').text
    assert 'Separate several addresses with commas, semicolons, spaces or new lines.' in page and 'id="rp-add-users"' in page


def test_report_emails_name_the_format_of_each_file_so_the_powerpoint_and_word_versions_are_told_apart():
    from datetime import datetime

    artifacts = [{'status': 'ready', 'title': f'Bundle Report Template · Weekly ({label})', 'file_name': f'Weekly report.{suffix}',
                  'size': 2 * 1024 * 1024, 'details': ['NR Mode: NSA']} for label, suffix in (('PPT', 'pptx'), ('Word', 'docx'))]
    links = {item['file_name']: f"https://tool.example:8443/reporting/files/{item['file_name']}" for item in artifacts}
    views = {'Weekly report.pptx': 'https://tool.example:8443/reporting/view/Weekly report.pptx'}
    text, markup = report_tasks.email_bodies('Weekly', datetime(2026, 11, 8, 9, 0), artifacts, 'DriveTest Analyzer', links=links,
                                             attached=False, link_days=7, views=views)
    # Each file is a card under a heading of its format, in the colour of its application, with its download link and
    # size on the heading.
    assert '[PowerPoint] Bundle Report Template · Weekly (PPT)' in text and '[Word] Bundle Report Template · Weekly (Word)' in text
    assert 'Download PowerPoint: https://tool.example:8443/reporting/files/Weekly report.pptx' in text
    assert 'View online: https://tool.example:8443/reporting/view/Weekly report.pptx' in text and text.count('View online') == 1
    for name, suffix, colour, tint in (('PowerPoint', 'pptx', '#C43E1C', '#FBEDE8'), ('Word', 'docx', '#185ABD', '#E8EFFA')):
        heading = re.search(rf'<td style="background:{colour};padding:6px 12px"><table[^>]*><tr><td style="color:#ffffff;font-size:15px;'
                            rf'font-weight:bold">{name}</td><td align="right"[^>]*>(.*?)</td></tr></table></td></tr><tr><td '
                            rf'style="background:{tint};', markup)
        assert heading and f'href="https://tool.example:8443/reporting/files/Weekly report.{suffix}"' in heading.group(1)
        assert f'color:{colour};' in heading.group(1) and heading.group(1).endswith('>Download</a> · 2.0 MB')
        # View Online, before Download, for the file whose report opens online.
        assert ('>View Online</a> <a href="https://tool.example:8443/reporting/files/' in heading.group(1)) == (suffix == 'pptx')
    assert markup.count('<table role="presentation"') == 4 and '<ol>' not in markup
    # An email that must be shorter lists the files with their format before each title.
    _text, short = report_tasks.email_bodies('Weekly', datetime(2026, 11, 8, 9, 0), artifacts, 'DriveTest Analyzer', links=links,
                                             attached=False, link_days=7, details=False, cards=False, views=views)
    assert '<strong>View online</strong></a> · <a href="https://tool.example:8443/reporting/files/Weekly report.pptx">' in short
    assert '<table' not in short and 'NR Mode' not in short
    assert 'background:#185ABD;color:#ffffff;font-size:12px;font-weight:bold">Word</span><strong>Bundle Report' in short
    assert '<strong>Download Word</strong></a> · 2.0 MB)' in short
    # Other files name their format too, an unknown one by its extension.
    assert report_tasks.email_file_format('table.xlsx') == ('Excel', '#107C41')
    assert report_tasks.email_file_format('layers.kmz')[0] == 'KMZ'


def test_an_smtp_email_carries_the_headers_the_spam_filters_expect():
    """Ticket #88: without its Date, a message is scored as spam (MISSING_DATE), Microsoft 365 among the filters."""
    message = email_delivery.build_email(
        {'from_name': 'DriveTest Analyzer', 'from_address': 'sender@example.com'}, ['user@example.com'],
        'Test email', 'Text', '<p>Text</p>', [])
    from email.utils import parsedate_to_datetime
    assert parsedate_to_datetime(message['Date']).tzinfo is not None
    assert message['Message-ID'].endswith('@example.com>') and message['From'] == 'DriveTest Analyzer <sender@example.com>'


def test_the_login_page_tells_to_look_in_the_junk_folder_only_for_a_sender_outside_ericsson(client):
    """Ericsson's mailboxes take the emails of an SMTP server outside Ericsson for junk: the access request and the Forgot
    your password? dialogs say where to look once they emailed; not for an Ericsson sender."""
    client.cookies.clear()

    def smtp(sender):
        email_delivery.save_email_delivery_settings(core.repository, {
            'host': 'mail.example.com', 'port': 465, 'security': 'ssl', 'username': sender,
            'password': 'secret', 'from_address': sender, 'max_attachments_mb': 20, 'link_days': 7,
        }, keep_password=False)

    smtp('dt-analyzer@example.com')
    page = client.get('/login').text
    # Hidden until an email is sent, in both dialogs.
    assert page.count('data-junk-notice hidden>') == 2 and '<strong>dt-analyzer@example.com</strong> to your <strong>Safe senders</strong>' in page
    assert "item.hidden = !result.email_sent;" in page and "junk.forEach((item) => { item.hidden = false; });" in page
    for sender in ('dt-analyzer@ericsson.com', 'dt-analyzer@mail.ericsson.com'):
        smtp(sender)
        assert 'data-junk-notice hidden>' not in client.get('/login').text


def test_every_email_of_a_ticket_goes_in_one_conversation_of_the_mail_clients(client, outbox, monkeypatch):
    """Through SMTP the emails of a ticket carry the same conversation headers (Outlook: Thread-Index and Thread-Topic;
    Gmail and others: References), each with a Message-ID of its own; other tickets go in other conversations."""
    settings = {'from_name': 'DriveTest Analyzer', 'from_address': 'dt-analyzer@example.com'}
    first, second, other, plain = (
        email_delivery.build_email(settings, ['user@example.com'], 'Ticket #168: Slow', 'Text', '<p>Text</p>', [], thread=thread)
        for thread in ('ticket-168', 'ticket-168', 'ticket-169', ''))
    for name in ('In-Reply-To', 'References', 'Thread-Index', 'Thread-Topic'):
        assert first[name] and first[name] == second[name] and plain[name] is None
    assert first['References'] == '<dt-analyzer-ticket-168@example.com>' and first['Thread-Topic'] == 'DT Analyzer - Ticket #168: Slow'
    assert len(__import__('base64').b64decode(first['Thread-Index'])) == 22
    assert first['Thread-Index'] != other['Thread-Index'] and first['Message-ID'] != second['Message-ID']
    # The ticket emails are sent with the conversation of their ticket.
    use_smtp(notify_tickets=True)
    sent = []
    monkeypatch.setattr(notifications, 'send_email', lambda *args, **kwargs: sent.append(kwargs))
    user_id = core.repository.create_user('ETHREAD', 'secret123', 'user-editor', first_name='Ethread', last_name='User',
                                          email='thread@example.com')
    profile = next(item['id'] for item in core.repository.list_modules_profiles() if item['name'] == 'All Modules')
    core.repository.set_users_modules_profile([user_id], profile)
    core.invalidate_module_access_cache()
    login(client, 'ETHREAD', 'secret123')
    number = client.post('/api/tickets', data={'title': 'Export fails', 'description': 'It fails.', 'module': 'scoring',
                                               'priority': 'P2', 'ticket_type': 'bug'}).json()['id']
    notifications.flush_ticket_emails()
    assert sent and all(item['thread'] == f'ticket-{number}' and item['kind'] == 'ticket' for item in sent)


def test_each_user_chooses_how_often_it_gets_the_emails_of_its_tickets(client, outbox):
    """Ticket #194: the ticket emails at once by default, or in a summary every hour, day or Friday at 17:00, or never,
    chosen apart from those of the NQ calls."""
    use_smtp(notify_tickets=True)
    user_id = core.repository.create_user('EREPORT', 'secret123', 'user-editor', first_name='Ereport', last_name='User',
                                          email='reporter@example.com')
    profile = next(item['id'] for item in core.repository.list_modules_profiles() if item['name'] == 'All Modules')
    core.repository.set_users_modules_profile([user_id], profile)
    core.invalidate_module_access_cache()
    login(client, 'EREPORT', 'secret123')
    assert client.get('/account/email').json()['ticket_email_frequency'] == 'immediate'
    saved = client.post('/account/email', data={'email': 'reporter@example.com', 'nq_email_frequency': 'daily',
                                                'ticket_email_frequency': 'weekly'})
    assert saved.json()['ticket_email_frequency_label'] == 'Weekly on Friday at 17:00'
    number = client.post('/api/tickets', data={'title': 'Export fails', 'description': 'It fails.', 'module': 'scoring',
                                               'priority': 'P2', 'ticket_type': 'bug'}).json()['id']
    login(client)
    client.post(f'/api/tickets/{number}/comments', data={'body': 'Looking at it.'})
    notifications.flush_ticket_emails()
    assert [item['to'] for item in outbox if item['to'] == 'reporter@example.com'] == []
    with core.repository.global_connection() as conn:
        created = conn.execute('SELECT MAX(created_at) FROM ticket_email_queue').fetchone()[0]
    made = datetime.fromisoformat(created).astimezone()
    friday = made.replace(hour=17, minute=0, second=0, microsecond=0) + timedelta(days=(4 - made.weekday()) % 7)
    if friday <= made:
        friday += timedelta(days=7)
    assert notifications.send_due_ticket_summaries(core.repository, 'DT Analyzer', now=friday - timedelta(minutes=1)) == 0
    assert notifications.send_due_ticket_summaries(core.repository, 'DT Analyzer', now=friday) == 1
    summary = [item for item in outbox if item['to'] == 'reporter@example.com']
    assert len(summary) == 1 and summary[0]['subject'] == 'DT Analyzer - Tickets - Weekly summary - 1 ticket'
    page = summary[0]['html']
    assert f'Ticket #{number}: Export fails' in page and page.index('It fails.') < page.index('Looking at it.')
    assert logged('email_sent')[-1]['kind'] == 'ticket_summary'
    exported = next(user for user in core.repository.users_access_payload({})['users'] if user['username'] == 'EREPORT')
    assert exported['ticket_email_frequency'] == 'weekly'


class SizedSMTP:
    """An SMTP server that announces the largest email it takes (SIZE) and may answer 552 to a message."""
    sent: list = []

    def __init__(self, size='', answer=None):
        self.esmtp_features = {'size': size} if size else {}
        self.answer = answer

    def __call__(self, *args, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def ehlo(self):
        pass

    def login(self, *args):
        pass

    def send_message(self, message):
        if self.answer:
            raise self.answer
        SizedSMTP.sent.append(message)


def test_attachments_count_their_size_in_the_email_against_the_limit_of_application_config_and_of_the_smtp_server(tmp_path, monkeypatch):
    """Ticket #203: attachments take about 37% more once encoded in the email; they must fit Max attachments MB and the
    SIZE the SMTP server announces, and a 552 answer of the server is an email too large, not a failure of the run."""
    assert email_delivery.encoded_size(57) == 78 and email_delivery.encoded_size(7_000_000) > 9_500_000
    settings = {'configured': True, 'host': 'mail.example.com', 'port': 465, 'security': 'ssl',
                'from_address': 'dt-analyzer@example.com', 'max_attachments_mb': 10}
    assert email_delivery.attachments_fit(settings, 7 * 1024 * 1024) and not email_delivery.attachments_fit(settings, 8 * 1024 * 1024)
    assert not email_delivery.attachments_fit({**settings, 'max_attachments_mb': 100}, 8 * 1024 * 1024, server_limit=10_240_000)
    file = tmp_path / 'report.pptx'
    file.write_bytes(b'x' * 1_000_000)
    send = lambda: email_delivery.send_email(settings, ['user@example.com'], 'Report', 'Text', '<p>Text</p>', [(file.name, file)])
    # Larger than the server takes: refused before it is sent.
    monkeypatch.setattr(email_delivery.smtplib, 'SMTP_SSL', SizedSMTP(size='1000000'))
    with pytest.raises(email_delivery.EmailTooLarge, match='the email server takes'):
        send()
    # A server that does not announce its size answers 552.
    monkeypatch.setattr(email_delivery.smtplib, 'SMTP_SSL', SizedSMTP(answer=email_delivery.smtplib.SMTPDataError(
        552, b'5.3.4 Message size exceeds fixed limit')))
    with pytest.raises(email_delivery.EmailTooLarge, match='Message size exceeds fixed limit'):
        send()
    # Within both limits it is sent.
    SizedSMTP.sent.clear()
    monkeypatch.setattr(email_delivery.smtplib, 'SMTP_SSL', SizedSMTP(size='10240000'))
    send()
    assert len(SizedSMTP.sent) == 1


def test_a_report_email_too_large_for_the_smtp_server_is_sent_again_with_the_links_of_the_files(client, monkeypatch):
    from tests.reporting.test_reporting_jobs import RECIPIENTS, start_run, wait_for_run
    from src.modules.reporting.report_tasks import register_report_artifact_provider, save_task

    def generate(config, folder, stamp, user):
        path = folder / f'{stamp} - Large report.pptx'
        path.write_bytes(b'large report')
        return [{'module': 'fake', 'title': 'Large report', 'file_name': path.name, 'size': 12, 'status': 'ready', 'details': []}]

    sent = []

    def send_email(settings, recipients, subject, text, html, attachments=None, **kwargs):
        if attachments:
            raise email_delivery.EmailTooLarge('The email server refused the email for its size: 552 5.3.4 Message size exceeds fixed limit')
        sent.append(html)

    register_report_artifact_provider('fake', 'Fake module', 'datasets-analysis', generate)
    try:
        email_delivery.save_email_delivery_settings(core.repository, {
            'host': 'mail.example.com', 'port': 465, 'security': 'ssl', 'username': 'dt-analyzer@example.com',
            'password': 'secret', 'from_address': 'dt-analyzer@example.com', 'max_attachments_mb': 10, 'link_days': 7,
        }, keep_password=False)
        core.repository.set_application_state(core.RUNTIME_CONFIGURATION_STATE_KEY, json.dumps({'public_address': 'https://tool.example:8443'}))
        monkeypatch.setattr(core, 'send_email', send_email)
        login(client)
        task = save_task(core.repository, None, {
            'name': 'Quarterly check', 'definition': {'modules': {'fake': {'enabled': True}}}, 'send_email': True,
            'recipients': 'a@example.com', 'schedule': {'mode': 'weekly', 'time': '08:00', 'weekdays': [0]}, 'enabled': False,
        }, 'super', **RECIPIENTS)
        run = wait_for_run(client, start_run(task))
        assert run['status'] == 'sent' and 'as links: the files are larger than the email server takes' in run['email_status'], run
        assert len(sent) == 1 and 'https://tool.example:8443/reporting/files/' in sent[0]
        assert logged('report_email_sent_as_links')[-1]['task'] == 'Quarterly check'
    finally:
        report_tasks.ARTIFACT_PROVIDERS.pop('fake', None)
