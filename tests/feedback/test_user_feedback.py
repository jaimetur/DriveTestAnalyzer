"""The feedback of the users: when each is asked, what is kept and what a super-admin sees and asks for."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import src.DriveTestAnalyzer as core
from src.modules.feedback import user_feedback as feedback
from src.modules.integration import tool_access

START = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def after(days: float) -> datetime:
    return START + timedelta(days=days)


def login(client, username: str, password: str) -> None:
    client.cookies.clear()
    assert client.post('/login', data={'username': username, 'password': password}, follow_redirects=False).status_code == 303


def send(username: str, moment: datetime | None = None, **scores: int) -> dict:
    return feedback.send(core.repository, username, scores=scores or {'features': 4}, reasons={}, comment='', app_version='0.12.11', moment=moment)


def test_a_user_is_asked_every_so_many_days_or_sign_ins_and_answering_starts_both_again(client):
    repository = core.repository
    assert feedback.due(repository, 'EUSER01', after(90)) == ''  # Off until a super-admin turns it on.
    feedback.save_settings(repository, enabled=True, days=30, sign_ins=3, moment=START)
    assert feedback.due(repository, 'EUSER02', START) == ''
    assert feedback.due(repository, 'EUSER02', after(29.9)) == ''
    assert feedback.due(repository, 'EUSER02', after(30)) == 'automatic'
    send('EUSER02', after(30))
    assert feedback.due(repository, 'EUSER02', after(59)) == '' and feedback.due(repository, 'EUSER02', after(60)) == 'automatic'
    send('EUSER02', after(60))
    for _ in range(3):
        assert feedback.due(repository, 'EUSER02', after(61)) == ''
        feedback.signed_in(repository, 'euser02')
    assert feedback.due(repository, 'EUSER02', after(61)) == 'automatic'
    send('EUSER02', after(61))
    assert feedback.due(repository, 'EUSER02', after(62)) == ''


def test_a_request_asks_at_once_also_when_off_and_starts_the_counts_again_when_received(client):
    repository = core.repository
    feedback.save_settings(repository, enabled=True, days=30, sign_ins=60, moment=START)
    feedback.due(repository, 'EUSER01', START)
    feedback.later(repository, 'EUSER01', moment=after(20))
    feedback.request(repository, ['EUSER01'], 'super', '1 user', after(20))
    assert feedback.due(repository, 'EUSER01', after(20)) == 'requested'
    feedback.shown(repository, 'EUSER01', after(21))
    for hours in feedback.LATER_HOURS:
        until = feedback.later(repository, 'EUSER01', hours, after(21))
        assert until == after(21 + hours / 24).isoformat(timespec='seconds')
        assert feedback.due(repository, 'EUSER01', after(21 + (hours - .5) / 24)) == ''
        assert feedback.due(repository, 'EUSER01', after(21 + hours / 24)) == 'requested'
    with pytest.raises(ValueError):
        feedback.later(repository, 'EUSER01', 72, after(21))
    assert send('EUSER01', after(24))['origin'] == 'requested'
    assert feedback.due(repository, 'EUSER01', after(53)) == '' and feedback.due(repository, 'EUSER01', after(54)) == 'automatic'
    assert [(item['asked'], item['answered']) for item in feedback.requests(repository)] == [(1, 1)]


def test_scores_are_checked_and_what_to_improve_is_kept_only_for_the_low_ones(client):
    kept = feedback.send(core.repository, 'EUSER01', scores={'features': 2, 'videos': 5, 'support': None, 'other': 1},
                         reasons={'features': ' More filters ', 'videos': 'Not kept'}, comment='', app_version='0.12.11')
    assert kept['scores'] == {'features': 2, 'videos': 5} and kept['reasons'] == {'features': 'More filters'}
    for scores in ({'features': 6}, {'features': 0}, {}):
        with pytest.raises(ValueError):
            feedback.send(core.repository, 'EUSER01', scores=scores, reasons={}, comment=' ', app_version='0.12.11')


def test_a_super_admin_asks_everybody_and_acts_on_the_answer(client):
    core.repository.create_user('EUSER01', 'secret123', 'user-viewer', first_name='User', last_name='A')
    core.repository.create_user('ETOOLS1', 'secret123', 'user-viewer')
    tool_access.set_user_tools(core.repository, 'ETOOLS1', {'etna': 'Viewer'}, 'super')
    tool_access.forget_checks()
    login(client, 'super', 'super123')
    asked = client.post('/api/super-admin/feedback/requests', json={'audience': 'all'})
    assert asked.status_code == 200, asked.text
    # A new account is not asked until it has used the tool.
    assert [item['username'] for item in asked.json()['users']] == ['super']
    login(client, 'EUSER01', 'secret123')
    assert client.get('/api/feedback/due').json() == {'due': '', 'replies': []}
    login(client, 'ETOOLS1', 'secret123')
    login(client, 'super', 'super123')
    asked = client.post('/api/super-admin/feedback/requests', json={'audience': 'all'})
    names = {item['username'] for item in asked.json()['users']}
    # Neither the shared account nor who has only other tools.
    assert 'EUSER01' in names and not names & {'demo', 'ETOOLS1'}
    assert asked.json()['asked'] == len(names) == asked.json()['waiting']

    login(client, 'EUSER01', 'secret123')
    due = client.get('/api/feedback/due').json()
    assert due['due'] == 'requested' and [area['key'] for area in due['areas']] == list(feedback.AREAS)
    assert client.get('/api/super-admin/feedback').status_code == 403
    assert due['later_hours'] == [1, 4, 12, 24] and client.post('/api/feedback/later', json={'hours': 5}).status_code == 400
    assert client.post('/api/feedback', json={}).status_code == 400
    assert client.post('/api/feedback', json={'scores': {'response_times': 2}, 'reasons': {'response_times': 'Slow filters'}}).status_code == 200
    assert client.get('/api/feedback/due').json() == {'due': '', 'replies': []}

    login(client, 'super', 'super123')
    found = client.get('/api/super-admin/feedback').json()
    answer = found['answers'][0]
    # Everybody by first and last name; the username of an account without them.
    assert answer['name'] == 'User A' and found['requests'][0]['created_by'] == 'super'
    assert ('EUSER01', 'User A') in {(item['username'], item['name']) for item in found['users']}
    assert (answer['username'], answer['app_version'], answer['origin']) == ('EUSER01', core.__version__, 'requested')
    ticket = client.post(f"/api/super-admin/feedback/{answer['id']}/ticket")
    assert ticket.status_code == 200 and ticket.json()['answers'][0]['ticket_id'] == ticket.json()['ticket']
    assert ticket.json()['answers'][0]['handled_at']
    assert client.post(f"/api/super-admin/feedback/{answer['id']}/ticket").status_code == 409
    again = client.post(f"/api/super-admin/feedback/{answer['id']}/handled", json={'handled': False}).json()
    assert again['answers'][0]['handled_at'] == ''


def test_the_settings_are_for_super_admins_and_recorded(client):
    login(client, 'super', 'super123')
    saved = client.put('/api/super-admin/feedback/settings', json={'enabled': True, 'days': 30, 'sign_ins': 60})
    assert saved.status_code == 200 and saved.json()['settings']['enabled'] is True
    assert client.put('/api/super-admin/feedback/settings', json={'enabled': True, 'days': 0, 'sign_ins': 60}).status_code == 400
    page = client.get('/super-admin').text
    assert 'data-feedback-panel' in page and 'js/core/feedback.js' in page
    assert 'feedback_settings_changed' in {row['action'] for row in core.repository.list_logs(limit=50)}


def test_a_renamed_user_keeps_its_feedback_and_its_turn(client):
    feedback.request(core.repository, ['EUSER01'], 'super', '1 user')
    feedback.rename_user(core.repository, 'EUSER01', 'EUSER09')
    assert feedback.due(core.repository, 'EUSER09') == 'requested'
    send('EUSER09')
    feedback.rename_user(core.repository, 'EUSER09', 'EUSER10')
    assert feedback.answers(core.repository)[0]['username'] == 'EUSER10'


def test_an_account_starts_from_zero_only_the_first_time_it_is_activated(client):
    repository = core.repository
    feedback.save_settings(repository, enabled=True, days=30, sign_ins=60, moment=START)

    def long_ago() -> None:
        with repository.global_connection() as conn:
            conn.execute("UPDATE user_feedback_turns SET since = '2026-01-01T00:00:00+00:00' WHERE username = 'euser01'")

    # Asked for its access long ago, activated today.
    user_id = repository.create_user('EUSER01', 'secret123', 'user-viewer', active=False)
    long_ago()
    repository.update_user(user_id, 'EUSER01', 'user-viewer', True)
    assert feedback.due(repository, 'EUSER01') == ''
    login(client, 'EUSER01', 'secret123')
    assert 'euser01' not in feedback.not_used_yet(repository)
    # Deactivated and activated again: it keeps its counts.
    long_ago()
    repository.update_user(user_id, 'EUSER01', 'user-viewer', False)
    repository.update_user(user_id, 'EUSER01', 'user-viewer', True)
    assert feedback.due(repository, 'EUSER01') == 'automatic'
    # Another account with the name of a deleted one is a new one.
    repository.delete_user(user_id)
    repository.create_user('EUSER01', 'secret123', 'user-viewer')
    assert feedback.due(repository, 'EUSER01') == ''


def test_a_request_can_reach_only_who_has_used_the_tool_long_enough(client):
    repository = core.repository
    for name in ('EUSER01', 'EUSER02', 'EUSER03'):
        repository.create_user(name, 'secret123', 'user-viewer')
        login(client, name, 'secret123')
    feedback.save_settings(repository, enabled=True, days=30, sign_ins=60)
    now = datetime.now(timezone.utc)
    feedback.fill_use(repository, {'EUSER01': (now - timedelta(days=40), 3), 'EUSER02': (now - timedelta(days=5), 75), 'EUSER03': (now - timedelta(days=5), 8)})
    assert feedback.experienced(repository, 30, 60) == {'euser01', 'euser02'}
    login(client, 'super', 'super123')
    asked = client.post('/api/super-admin/feedback/requests', json={'audience': 'experienced'}).json()
    assert asked['asked'] == 2
    assert [feedback.due(repository, name) for name in ('EUSER01', 'EUSER02', 'EUSER03')] == ['requested', 'requested', '']
    # With limits of its own, which leave those of the automatic question as they are.
    use = {item['username']: (item['days'], item['sign_ins']) for item in asked['users']}
    assert use['EUSER01'] == (40, 3) and use['EUSER03'] == (5, 8)
    wider = {'audience': 'experienced', 'days': 90, 'sign_ins': 8}
    answer = client.post('/api/super-admin/feedback/requests', json=wider).json()
    assert answer['asked'] == 2 and feedback.due(repository, 'EUSER03') == 'requested'
    assert answer['requests'][0]['audience'] == 'Users for 90 days or with 8 sign-ins'
    assert (answer['settings']['days'], answer['settings']['sign_ins']) == (30, 60)
    assert client.post('/api/super-admin/feedback/requests', json={**wider, 'days': 0}).status_code == 400


def test_the_sign_ins_of_the_app_events_are_counted_once(client):
    core.repository.create_user('EUSER01', 'secret123', 'user-viewer')
    login(client, 'EUSER01', 'secret123')
    login(client, 'EUSER01', 'secret123')
    core.repository.flush_app_events()
    core.repository.set_application_state(core.FEEDBACK_USE_FILLED_KEY, '')
    with core.repository.global_connection() as conn:
        conn.execute("UPDATE user_feedback_turns SET used_from = '', total_sign_ins = 0")
    for _ in range(2):
        core.fill_feedback_use_from_app_events()
        with core.repository.global_connection() as conn:
            row = conn.execute("SELECT used_from, total_sign_ins FROM user_feedback_turns WHERE username = 'euser01'").fetchone()
        assert row['used_from'] and row['total_sign_ins'] == 2


def test_discarding_one_question_starts_the_counts_again_and_discarding_all_ends_them(client):
    repository = core.repository
    feedback.save_settings(repository, enabled=True, days=30, sign_ins=60, moment=START)
    feedback.due(repository, 'EUSER01', START)
    feedback.request(repository, ['EUSER01'], 'super', '1 user', after(1))
    feedback.discard(repository, 'EUSER01', False, '0.12.11', after(2))
    assert feedback.due(repository, 'EUSER01', after(6)) == '' and feedback.due(repository, 'EUSER01', after(32)) == 'automatic'
    assert [(item['answered'], item['discarded']) for item in feedback.requests(repository)] == [(0, 1)]
    feedback.discard(repository, 'EUSER01', True, '0.12.11', after(32))
    feedback.request(repository, ['EUSER01'], 'super', '1 user', after(33))
    assert feedback.due(repository, 'EUSER01', after(90)) == ''
    feedback.rename_user(repository, 'EUSER01', 'EUSER09')
    assert set(feedback.never_asked(repository)) == {'euser09'}


def test_who_discards_all_is_left_out_of_the_requests_until_a_super_admin_asks_it_again(client):
    core.repository.create_user('EUSER01', 'secret123', 'user-viewer', first_name='User', last_name='A')
    login(client, 'EUSER01', 'secret123')
    assert client.post('/api/feedback/discard', json={'never_again': True}).status_code == 200
    assert client.post('/api/super-admin/feedback/ask-again', json={'username': 'EUSER01'}).status_code == 403
    login(client, 'super', 'super123')
    asked = client.post('/api/super-admin/feedback/requests', json={'audience': 'all'}).json()
    assert [(item['username'], item['name']) for item in asked['never_asked']] == [('euser01', 'User A')]
    assert [item['username'] for item in asked['users']] == ['super'] and asked['asked'] == 1
    again = client.post('/api/super-admin/feedback/ask-again', json={'username': 'euser01'})
    assert again.status_code == 200 and again.json()['never_asked'] == [] and len(again.json()['users']) == 2
    assert client.post('/api/super-admin/feedback/ask-again', json={'username': 'euser01'}).status_code == 404


def test_a_super_admin_replies_by_email_and_in_a_dialog_shown_until_it_is_closed(client, monkeypatch):
    repository = core.repository
    for name in ('EUSER01', 'EUSER02'):
        repository.create_user(name, 'secret123', 'user-viewer', first_name='User', last_name=name[-1])
    repository.set_user_email('EUSER01', 'user.a@example.com')
    kept = feedback.send(repository, 'EUSER01', scores={'features': 2}, reasons={'features': 'More <root causes>'}, comment='', app_version='0.12.11')
    emails = []
    monkeypatch.setattr('src.modules.feedback.routes.notifications.deliver', lambda _repository, **email: emails.append(email) or True)
    path = f"/api/super-admin/feedback/{kept['id']}/reply"
    login(client, 'EUSER02', 'secret123')
    assert client.post(path, json={'body': 'Hello'}).status_code == 403
    login(client, 'super', 'super123')
    assert client.post(path, json={'body': '  '}).status_code == 400
    assert client.post(path, json={'body': 'a' * 10001}).status_code == 400
    assert client.post('/api/super-admin/feedback/999/reply', json={'body': 'Hello'}).status_code == 404
    sent = client.post(path, json={'body': 'An **admin** can\nadd <them>.', 'handled': True}).json()
    reply = sent['answers'][0]['replies'][0]
    assert sent['emailed'] and reply['emailed'] and not reply['read_at'] and sent['answers'][0]['handled_at']
    assert emails[0]['recipients'] == ['user.a@example.com']
    # (Its Markdown, as formats.)
    assert '>admin</strong> can' in emails[0]['html_body'] and 'add &lt;them&gt;.' in emails[0]['html_body'] and 'More &lt;root causes&gt;' in emails[0]['html_body']

    login(client, 'EUSER02', 'secret123')
    assert client.get('/api/feedback/due').json()['replies'] == []
    # Nobody marks the replies of another user as read.
    assert client.post('/api/feedback/replies/read', json={'replies': [reply['id']]}).status_code == 200
    login(client, 'EUSER01', 'secret123')
    shown = client.get('/api/feedback/due').json()['replies']
    assert [(item['body'], item['said']) for item in shown] == [('An **admin** can\nadd <them>.', [['Features', 'More <root causes>']])]
    client.post('/api/feedback/replies/read', json={'replies': [reply['id']]})
    assert client.get('/api/feedback/due').json()['replies'] == []
    login(client, 'super', 'super123')
    assert client.get('/api/super-admin/feedback').json()['answers'][0]['replies'][0]['read_at']


def test_a_reply_without_an_address_is_only_shown_and_never_to_another_account_with_the_name(client):
    repository = core.repository
    user_id = repository.create_user('EUSER01', 'secret123', 'user-viewer')
    kept = send('EUSER01')
    login(client, 'super', 'super123')
    sent = client.post(f"/api/super-admin/feedback/{kept['id']}/reply", json={'body': 'Hello'}).json()
    assert (sent['emailed'], sent['answers'][0]['handled_at']) == (False, '')
    feedback.rename_user(repository, 'EUSER01', 'EUSER09')
    assert len(feedback.unread_replies(repository, 'euser09')) == 1
    feedback.rename_user(repository, 'EUSER09', 'EUSER01')
    repository.delete_user(user_id)
    assert client.post(f"/api/super-admin/feedback/{kept['id']}/reply", json={'body': 'Hello'}).status_code == 409
    repository.create_user('EUSER01', 'secret123', 'user-viewer')
    assert feedback.unread_replies(repository, 'EUSER01') == []


def test_a_user_answers_a_reply_from_its_dialog_and_who_replied_answers_back(client, monkeypatch):
    repository = core.repository
    for name in ('EUSER01', 'EUSER02'):
        repository.create_user(name, 'secret123', 'user-viewer', first_name='User', last_name=name[-1])
    repository.set_user_email('super', 'super@example.com')
    emails = []
    monkeypatch.setattr('src.modules.feedback.routes.notifications.deliver', lambda _repository, **email: emails.append(email) or True)
    kept = feedback.send(repository, 'EUSER01', scores={'reports': 2}, reasons={'reports': 'Time of the PCAP'}, comment='', app_version='0.12.11')
    login(client, 'super', 'super123')
    sent = client.post(f"/api/super-admin/feedback/{kept['id']}/reply", json={'body': 'Which **one**?', 'handled': True}).json()
    path = f"/api/feedback/replies/{sent['answers'][0]['replies'][0]['id']}/answer"
    login(client, 'EUSER02', 'secret123')
    assert client.post(path, json={'body': 'Mine'}).status_code == 404
    login(client, 'EUSER01', 'secret123')
    assert client.post(path, json={'body': ' '}).status_code == 400
    assert client.post(path, json={'body': 'That of *Leeds*'}).status_code == 200
    assert client.post(path, json={'body': 'Again'}).status_code == 400
    assert client.get('/api/feedback/due').json()['replies'] == []
    assert emails[-1]['recipients'] == ['super@example.com'] and 'Which <strong' in emails[-1]['html_body']

    login(client, 'super', 'super123')
    item = client.get('/api/super-admin/feedback').json()['answers'][0]
    assert [(reply['from_user'], bool(reply['read_at'])) for reply in item['replies']] == [(False, True), (True, False)]
    assert item['handled_at'] == ''
    shown = client.get('/api/feedback/due').json()['replies']
    assert [(reply['body'], reply['own'], reply['about'], reply['quote']['body']) for reply in shown] == [('That of *Leeds*', False, 'User 1', 'Which **one**?')]
    assert client.post(f"/api/feedback/replies/{shown[0]['id']}/answer", json={'body': 'Thanks'}).status_code == 200
    assert client.get('/api/feedback/due').json()['replies'] == []
    login(client, 'EUSER01', 'secret123')
    back = client.get('/api/feedback/due').json()['replies']
    assert [(reply['body'], reply['own'], reply['quote']['body']) for reply in back] == [('Thanks', True, 'That of *Leeds*')]


def test_replying_from_the_panel_reads_what_the_user_had_answered(client):
    core.repository.create_user('EUSER01', 'secret123', 'user-viewer')
    kept = send('EUSER01')
    first = feedback.reply(core.repository, kept['id'], 'super', 'One')
    feedback.answer(core.repository, first['id'], 'EUSER01', 'Two')
    assert len(feedback.unread_replies(core.repository, 'super')) == 1
    assert feedback.reply(core.repository, kept['id'], 'super', 'Three')['quote']['body'] == 'Two'
    assert feedback.unread_replies(core.repository, 'super') == []
