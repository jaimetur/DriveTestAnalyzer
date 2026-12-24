"""What the users do is counted by action: a click or a page opened once, with everything it makes the server do (ticket #304)."""
import json

import pytest

import src.DriveTestAnalyzer as core
from src.modules.core import alarms, job_times, request_metrics, shared_cache, user_actions
from tests.core.test_alarms import busy, clear_alarms, login

T = 1_766_500_000.0
CLICK, OTHER = 'a1' * 8, 'b2' * 8


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(shared_cache, 'configured', lambda: False)
    monkeypatch.setattr(shared_cache, 'available', lambda: False)
    monkeypatch.setattr(job_times, '_counting', True)
    user_actions.reset()
    request_metrics.reset()
    yield
    user_actions.reset()
    request_metrics.reset()


def note(at, seconds=.2, key='', how='id', route='POST /api/x', user='USER_A', address='10.0.0.1', signed=1, page=0, change=0, age=0):
    return {'k': key or f'own{at}{route}', 'h': how, 'o': age, 's': T + at, 'e': T + at + seconds, 'u': user, 'a': address, 'r': route,
            'in': signed, 'p': page, 'c': change}


def opened(at, **values):
    return note(at, **{'how': 'page', 'route': 'GET /reporting', 'page': 1, **values})


def job(at, step, key=CLICK, route='', waited=0.0):
    return {'k': key, 'j': step, 'e': T + at, **({'r': route, 'w': waited} if step < 0 else {})}


def counted(notes, later=600):
    ended, left = user_actions.settle([], notes, T + later)
    assert not left
    hours = user_actions.add_up([user_actions.tally(ended)])
    return {name: sum(hour[name] if name == 'visits' else hour[name]['count'] for hour in hours.values())
            for name in (*user_actions.TYPES, 'visits')}, ended


def test_a_click_counts_once_with_everything_it_asks_for():
    found, ended = counted([note(0, 1, CLICK), note(1.1, .5, CLICK, route='POST /api/scoring/calculate'), note(1.2, 3, CLICK),
                            # Minutes later the same page reads more as it is scrolled: neither another action nor more time.
                            note(20, 1, CLICK, age=20)])
    assert found == {'interactive': 0, 'analytical': 1, 'heavy': 0, 'visits': 0}
    assert ended[0]['n'] == 4 and user_actions._seconds(ended[0]) == pytest.approx(4.2)
    assert counted([note(0, 1, CLICK), note(.5, 1, OTHER)])[0]['interactive'] == 2
    # What a page asks long after its action was counted is of no other one.
    assert counted([note(0, 1, CLICK, age=400)])[0]['interactive'] == 0


def test_a_page_counts_once_with_its_images_and_first_requests():
    notes = [opened(0), note(.3, how='part', route='GET /image'), note(.4, how='open'), note(.5, how='open')]
    assert counted(notes)[0] == {'interactive': 1, 'analytical': 0, 'heavy': 0, 'visits': 0}
    # After a redirect or a change saved it is of the same action; another page opened later, not.
    assert counted([note(0, how='page', change=1), opened(.3)])[0]['interactive'] == 1
    assert counted([opened(0), opened(5)])[0]['interactive'] == 2
    # Signing in: who asks for the page after it is known, who signed in was not yet.
    assert counted([note(0, how='page', change=1, user=''), opened(.3)])[0]['interactive'] == 1


def test_who_has_not_signed_in_counts_by_page_opened():
    visitor = {'user': '', 'signed': 0}
    notes = [opened(0, **visitor), *(note(.1 + at / 1000, how='part', route=f'GET /{at}.jpg', **visitor) for at in range(130)),
             note(60, how='plain', route='GET /wp-login.php', **visitor), note(90, how='plain', **visitor)]
    assert counted(notes)[0] == {'interactive': 0, 'analytical': 0, 'heavy': 0, 'visits': 1}


def test_an_action_lasts_until_its_jobs_end():
    notes = [note(0, .3, CLICK, route='(launched a job) POST /api/ppt-designer/{design_id}/export-ppt'), job(.2, 1)]
    ended, left = user_actions.settle([], notes, T + 200)
    assert not ended and len(left) == 1
    ended, left = user_actions.settle(json.loads(json.dumps(left)), [job(240, -1, route='JOB ppt-designer/generating a PPT', waited=30)], T + 600)
    assert not left and user_actions._seconds(ended[0]) == pytest.approx(210)
    assert [row['count'] for row in user_actions.tally(ended).popitem()[1].values() if isinstance(row, dict)] == [0, 0, 1]
    # A job that never ends does not keep it forever, and one queued by a request still running waits for it.
    assert len(user_actions.settle(user_actions.settle([], notes, T + 200)[1], [], T + 7 * 3600)[0]) == 1
    ended, left = user_actions.settle([], [job(1, 1)], T + 60)
    assert not ended and len(left) == 1
    assert user_actions.settle(left, [note(0, 70, CLICK)], T + 200)[1][0]['jobs'] == 1


def test_a_job_is_part_of_the_action_that_launched_it():
    def _run_export_job():
        return 'made'
    for username, notes in (('USER_A', 2), ('system', 0)):
        user_actions.reset()
        launcher, token = job_times.begin_request('USER_A', action=CLICK)
        try:
            with job_times.launched_by(username):
                bound = job_times.bind(_run_export_job)
        finally:
            job_times.end_request(token)
        assert bound() == 'made' and [item['k'] for item in user_actions._pending] == [CLICK] * notes


def test_the_status_panel_counts_the_actions_of_the_last_minutes():
    launched = [note(300, .3, OTHER, route='(launched a job) POST /api/x'), job(300.2, 1, OTHER), job(330, -1, OTHER, route='JOB ppt-designer/generating a PPT')]
    ended = counted([opened(0, seconds=.4), note(.5, 3, how='open', route='GET /api/slow'), *(note(400 + at, .5, f'c{at}' * 4) for at in range(3)), *launched])[1]
    user_actions._local_recent[:] = user_actions.outcomes(ended)
    found = user_actions.recent(15, goals={'interactive': (1000, 5000)}, now=T + 600)
    clicks, heavy = found['types']['interactive'], found['types']['heavy']
    # The page with all it asks for, named by itself and not by its slowest request; the job, by what it did.
    assert (found['count'], clicks['count'], heavy['count']) == (5, 4, 1)
    assert clicks['slowest'][0]['route'] == 'GET /reporting' and clicks['slowest'][0]['mean_ms'] == pytest.approx(3500, abs=2)
    assert clicks['within'] == {'1000': 75, '5000': 100} and len(clicks['timeline']) == 15 and sum(item['count'] for item in clicks['timeline']) == 4
    assert heavy['slowest'][0]['route'] == 'JOB ppt-designer/generating a PPT' and heavy['slowest'][0]['mean_ms'] == 30000
    assert user_actions.recent(5, now=T + 600)['count'] == 4


def test_the_requests_of_the_pages_are_put_together(client, monkeypatch):
    login(client)
    user_actions.reset()
    client.get('/api/scoring/theme', headers={'X-User-Action': f'{CLICK}.0'})
    client.get('/api/scoring/theme', headers={'X-User-Action': f'{CLICK}.1'})
    client.get('/api/scoring/theme', headers={'X-Background-Refresh': '1'})
    client.get('/api/background-tasks', headers={'X-User-Action': f'{OTHER}.0'})
    assert not user_actions._running
    hours = user_actions.collect(now=user_actions.time.time() + 100)
    assert [hour['interactive']['count'] for hour in hours.values()] == [1]
    assert user_actions.collect(now=user_actions.time.time() + 200) == {}


def test_the_hours_show_the_actions_and_keep_the_requests_of_before(client):
    clear_alarms()
    try:
        figures = busy(count=50, p95_ms=300, p99_ms=900)
        figures['requests']['visitors'] = {'count': 660}
        hour = alarms.now_iso()[:13]
        row = {'count': 9, 'times': {'1000': 8, '5000': 1}, 'max_ms': 4200}
        figures['actions'] = {hour: {'visits': 1, 'interactive': row, 'heavy': {'count': 1, 'times': {'60000': 1}, 'max_ms': 52000}}}
        alarms.check(core.repository, figures)
        figures['actions'] = {hour: {'visits': 1, 'interactive': row}}
        alarms.check(core.repository, figures)
        found = core.server_hours()[0]
        # (Two checks in one minute add up; or, over the change of minute, two samples.)
        assert found['by_action'] and (found['shown'], found['visits']) == (19, 2)
        assert found['groups']['heavy']['p95'] == 52000 and found['groups']['interactive']['max'] == 4200
        login(client)
        table = client.get('/api/server-status/last-24-hours').text
        assert 'User<br>Actions' in table and 'to the server' in table and 'not counted yet' not in table
    finally:
        clear_alarms()
