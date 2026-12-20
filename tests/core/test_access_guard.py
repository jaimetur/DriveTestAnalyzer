"""Usernames locked after wrong passwords and addresses banned (access_guard), and how they are told."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import src.DriveTestAnalyzer as core
from src.modules.core import access_guard as guard, alarms

ATTACKER, OFFICE = '45.83.64.10', '62.14.200.5'


def login(client, username='super', password='super123'):
    return client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)


def from_address(address):
    return TestClient(core.app, client=(address, 50000))


@pytest.fixture(autouse=True)
def clean(client):
    def forget():
        with core.repository.global_connection() as conn:
            guard.ensure_schema(conn)
            for table in guard.TABLE_TITLES:
                conn.execute(f'DELETE FROM {table}')
        for key in (guard.NEVER_BAN_KEY, core.SECURITY_EMAIL_KEY):
            core.repository.delete_application_state(key)
        guard.clear_counts()
        guard.forget_bans()
    forget()
    yield
    forget()


def actions():
    return [row['action'] for row in core.repository.list_logs(limit=60)]


def free(username):
    """The lock of a username is over."""
    with core.repository.global_connection() as conn:
        conn.execute('UPDATE sign_in_locks SET locked_until = ? WHERE username = ?',
                     (guard.now_iso(datetime.now(timezone.utc) - timedelta(seconds=5)), username))


def test_three_wrong_passwords_lock_a_username_and_each_lock_doubles(client):
    lasted = []
    for _round in range(4):
        assert login(client, 'admin', 'wrong').status_code == 401
        second = login(client, 'ADMIN', 'wrong')
        assert second.status_code == 401 and 'One more wrong password locks this username' in second.text
        third = login(client, 'admin', 'wrong')
        assert third.status_code == 429 and 'Too many wrong passwords' in third.text
        lasted.append(guard.events(core.repository, hours=1)[0]['details']['minutes'] if len(lasted) == 0 else
                      max(event['details']['minutes'] for event in guard.events(core.repository, hours=1)))
        # (Not even with the right password, and another username signs in.)
        assert login(client, 'admin', 'admin123').status_code == 429
        assert login(client).status_code == 303
        client.cookies.clear()
        free('admin')
    assert lasted == [5, 10, 20, 40]
    assert 'sign_in_locked' in actions()
    # The right password starts over.
    assert login(client, 'admin', 'admin123').status_code == 303
    client.cookies.clear()
    assert guard.wrong_password(core.repository, 'admin', '', exists=True)['next_minutes'] == 5


def test_a_lock_lasts_a_day_at_most_and_is_forgotten_a_day_later(client):
    for _lock in range(12):
        for _try in range(3):
            found = guard.wrong_password(core.repository, 'nobody', '', exists=False)
        free('nobody')
    assert found['minutes'] == 24 * 60
    old = guard.now_iso(datetime.now(timezone.utc) - timedelta(hours=25))
    with core.repository.global_connection() as conn:
        conn.execute('UPDATE sign_in_locks SET locked_until = ?, last_failed_at = ?', (old, old))
    assert guard.wrong_password(core.repository, 'nobody', '', exists=False) == {'minutes': 0, 'left': 2, 'next_minutes': 5, 'new': False}


def test_a_super_admin_and_a_new_password_unlock_a_username(client):
    for _try in range(3):
        login(client, 'admin', 'wrong')
    assert login(client).status_code == 303
    page = client.get('/super-admin')
    assert 'Sign-in Security' in page.text and 'value="unlock"' in page.text
    assert client.post('/super-admin/access-security', data={'action': 'unlock', 'username': 'admin'}, follow_redirects=False).status_code == 303
    assert guard.locked_seconds(core.repository, 'admin') == 0 and 'sign_in_unlocked' in actions()


def test_the_right_password_does_not_get_in_once_others_of_the_same_moment_locked_it(client, monkeypatch):
    verify = core.verify_password

    def slow(password, stored):
        for _try in range(3):
            guard.wrong_password(core.repository, 'admin', '', exists=True)
        return verify(password, stored)

    monkeypatch.setattr(core, 'verify_password', slow)
    assert login(client, 'admin', 'admin123').status_code == 429 and guard.locked_seconds(core.repository, 'admin') > 290


def test_an_address_that_tries_many_passwords_is_banned_but_not_the_users_signed_in_from_it(client):
    attacker, colleague = from_address(ATTACKER), from_address(ATTACKER)
    for attempt in range(20):
        assert login(attacker, f'EGUESS{attempt}', 'x').status_code == 401
    refused = attacker.get('/login', headers={'accept': 'text/html'})
    assert refused.status_code == 403 and 'Access blocked' in refused.text and int(refused.headers['retry-after']) > 3500
    assert login(attacker).status_code == 403  # Also with the right password.
    assert attacker.get('/api/startup-status').json()['detail'].startswith('This address is blocked for 60 minutes')
    assert client.get('/login').status_code == 200  # The other addresses go on.
    assert 'address_banned' in actions()
    # A user already signed in works from it.
    assert login(client).status_code == 303
    colleague.cookies.update(dict(client.cookies))
    assert colleague.get('/api/startup-status').status_code == 200
    # Lifted by a super-admin.
    assert client.post('/super-admin/access-security', data={'action': 'unban', 'address': ATTACKER}, follow_redirects=False).status_code == 303
    assert attacker.get('/login').status_code == 200


def test_where_users_sign_in_the_limits_are_higher_and_private_or_listed_addresses_are_never_banned(client):
    office = from_address(OFFICE)
    assert login(office).status_code == 303
    office.cookies.clear()
    for _try in range(59):
        guard.count(core.repository, OFFICE, 'sign_in')
    assert not guard.bans(core.repository)
    assert guard.count(core.repository, OFFICE, 'sign_in')['kind'] == 'address_banned'
    for _try in range(20):
        last = guard.count(core.repository, '172.19.0.1', 'sign_in')
    assert last['kind'] == 'attack_detected' and [ban['address'] for ban in guard.bans(core.repository)] == [OFFICE]
    # Never banned: its ban is lifted, and it does not come back.
    guard.save_never_banned(core.repository, '62.14.200.0/24\n')
    assert not guard.bans(core.repository)
    guard.clear_counts()
    assert all(guard.count(core.repository, OFFICE, 'sign_in') is None for _try in range(200))


def test_probes_missing_pages_and_floods_are_attacks_and_normal_visits_are_not(client):
    visitor = from_address('45.83.64.20')
    for path in ('/favicon.ico', '/robots.txt', '/login', '/tickets', '/documents/view/help'):
        visitor.get(path)
    assert not guard.is_probe('/login', 'next=/tickets/12') and not guard._counts.get(('missing', '45.83.64.20', int(guard.time.time() // 600)))
    for path in ('/.env', '/wp-login.php', '/cgi-bin/test'):
        visitor.get(path)
    assert guard.bans(core.repository)[0]['reason'] == '3 requests looking for weaknesses in 10 minutes'
    lost = from_address('45.83.64.21')
    for number in range(40):
        lost.get(f'/nothing-{number}')
    assert lost.get('/login').status_code == 403
    assert guard.is_probe('/x', 'q=1%20UNION%20SELECT%20password') and guard.is_probe('/static/%2e%2e%2fetc/passwd')


def test_a_ban_doubles_up_to_a_week_and_an_ipv6_address_is_its_network(client):
    hours = []
    for _ban in range(9):
        hours.append(guard.ban(core.repository, ATTACKER, 'x')['hours'])
        assert guard.ban(core.repository, ATTACKER, 'x') is None  # Already banned.
        with core.repository.global_connection() as conn:
            conn.execute('UPDATE network_addresses SET banned_until = ?', (guard.now_iso(datetime.now(timezone.utc) - timedelta(seconds=5)),))
    assert hours == [1, 2, 4, 8, 16, 32, 64, 128, 168]
    assert guard.address_of('2a02:4780:1:2:aaaa::9') == '2a02:4780:1:2::/64' and guard.address_of('::ffff:45.83.64.10') == ATTACKER
    assert guard.address_of('testclient') == ''


def test_bans_by_hand(client):
    assert login(client).status_code == 303
    post = lambda **data: client.post('/super-admin/access-security', data=data, follow_redirects=False).headers['location']  # noqa: E731
    assert 'security_error' in post(action='ban', address='not-an-address')
    assert 'security_error' in post(action='ban', address='192.168.1.10')
    assert 'security_error' in post(action='ban', address='45.0.0.0/8')
    assert 'security_notice' in post(action='ban', address='45.83.64.0/24', hours='48', reason='Scanner')
    assert guard.banned_seconds(ATTACKER) > 47 * 3600 and not guard.banned_seconds(OFFICE)
    assert 'security_error' in post(action='never_ban', never_ban='nonsense')
    client.cookies.clear()
    assert login(client, 'admin', 'admin123').status_code == 303
    assert client.post('/super-admin/access-security', data={'action': 'unban', 'address': '45.83.64.0/24'}).status_code == 403


def test_they_are_alarms_emailed_once_and_grouped(client, monkeypatch):
    sent = []
    monkeypatch.setattr(core, 'email_delivery_settings', lambda repo: {'configured': True, 'notify_server_alarms': True})
    monkeypatch.setattr(core.notifications, 'deliver', lambda repo, **mail: sent.append(mail) or True)
    monkeypatch.setattr(core.repository, 'user_emails', lambda names: {'super': 'super@example.com'})
    config = {**alarms.DEFAULTS, 'muted': []}
    guard.ban(core.repository, ATTACKER, '20 wrong passwords in 10 minutes')
    core.email_security_events(config)
    core.email_security_events(config)
    assert len(sent) == 1 and sent[0]['subject'] == 'Server security: 1 address attacking' and ATTACKER in sent[0]['html_body']
    # What comes next waits for the others of the same minutes.
    for _try in range(3):
        guard.wrong_password(core.repository, 'admin', OFFICE, exists=True)
    core.email_security_events(config)
    assert len(sent) == 1
    core.repository.set_application_state(core.SECURITY_EMAIL_KEY, guard.now_iso(datetime.now(timezone.utc) - timedelta(minutes=16)))
    core.email_security_events(config)
    assert len(sent) == 2 and sent[1]['subject'] == 'Server security: 1 username locked' and ATTACKER not in sent[1]['html_body']
    # The alarms: raised at the first check, without the email of the others.
    found = guard.figures(core.repository)
    assert found == {'attacks': 1, 'sign_in_locked': 1}
    with core.repository.global_connection() as conn:
        alarms.ensure_schema(conn)
        conn.execute('DELETE FROM server_alarms')
    raised = {event['key']: event for event in alarms.check(core.repository, {'security': found, 'policy': alarms.policy(core.repository)})}
    assert raised['attacks']['event'] == 'raised' and not raised['attacks']['send'] and not raised['sign_in_locked']['send']
    row = next(row for row in alarms.overview(core.repository) if row['key'] == 'attacks')
    assert (row['threshold'], row['value'], row['severity']) == ('any in the last hour', '1 in the last hour', 'critical')
    assert login(client).status_code == 303 and 'name="email_attacks"' in client.get('/super-admin').text
    # And the daily summary.
    from src.modules.core import alarm_digest
    day = alarm_digest.figures([], [], config, [], guard.now_iso(), guard.events(core.repository, hours=24))
    page = alarm_digest.page('Tool', '2026-12-20', day)
    assert '1 addresses attacking the server and 1 usernames locked' in page and ATTACKER in page
    with core.repository.global_connection() as conn:
        conn.execute('DELETE FROM server_alarms')
