"""Phase 7 of the high-concurrency architecture (ticket #244): the alarms of the server, their history and where they are
told (App Events, the email of the super-admins, the status panel and Super Admin › Alarms)."""
import json
from datetime import datetime, timedelta, timezone

import src.DriveTestAnalyzer as core
from src.modules.core import alarms, request_metrics
from src.modules.core.background_scheduler import BackgroundTaskScheduler


def login(client, username='super', password='super123'):
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303


def busy(p95_ms=31000, p99_ms=61000, count=200, errors=0):
    histogram = [0] * (len(core.request_metrics.BUCKETS_MS) + 1)
    histogram[core.request_metrics._bucket(p99_ms)] = count
    group = dict(count=count, p95_ms=p95_ms, p99_ms=p99_ms, histogram=histogram)
    return {'requests': {'groups': {'interactive': group}, 'count': count, 'errors': errors, 'p50_ms': 80, 'p95_ms': p95_ms, 'p99_ms': p99_ms},
            'services': {'postgresql': {'configured': True, 'available': True}, 'redis': {'configured': False}},
            'disk': {'percent': 40.0}, 'memory': {'machine_percent': 50.0}, 'jobs': {'interactive_seconds': 0.0, 'background_seconds': 0.0}}


def quiet():
    return busy(p95_ms=120, p99_ms=300)


def clear_alarms():
    with core.repository.global_connection() as conn:
        alarms.ensure_schema(conn)
        conn.execute('DELETE FROM server_alarms')
        conn.execute('DELETE FROM server_samples')


def test_an_alarm_is_raised_and_cleared_only_after_minutes_in_a_row():
    state = {'raised': 0}
    happened = []
    for value in (0.9, 0.2, 0.9, 0.9, 0.9, 0.4, 0.4, 0.9, 0.4):
        state, event = alarms.step(state, value, 0.5)
        happened.append(event)
    # A single minute over never raises; three in a row do, and three under clear it (one over in between starts again).
    assert happened == ['', '', '', '', 'raised', '', '', '', '']
    # (Under once already: two more minutes under clear it.)
    state, event = alarms.step(state, 0.1, 0.5)
    assert event == '' and state['raised']
    state, event = alarms.step(state, 0.1, 0.5)
    assert event == 'cleared' and not state['raised']
    # With nothing to judge (no figure) the counts stay as they were.
    assert alarms.step({'raised': 0, 'over_count': 2}, None, 0.5)[0]['over_count'] == 2


def test_the_figures_are_judged_against_the_goals_of_the_architecture():
    rules = alarms.RULES_BY_KEY
    assert rules['response_p95'].value(busy()) == 31 and rules['response_p99'].value(busy()) == 61
    # A few requests of a quiet server are no alarm.
    assert rules['response_p95'].value(busy(count=5)) is None
    assert rules['server_errors'].value(busy(errors=10)) == 5.0
    assert rules['postgresql'].value(busy()) == 0.0 and rules['redis'].value(busy()) is None
    down = busy()
    down['services']['postgresql']['available'] = False
    assert rules['postgresql'].value(down) == 1.0
    assert alarms.value_text(rules['postgresql'], 1.0) == 'down' and alarms.threshold_text(rules['postgresql']) == 'not answering'
    assert alarms.value_text(rules['background_wait'], 1200) == '20.0 min'
    assert alarms.threshold_text(rules['response_p95']) == 'at least 6.00 s'


def test_the_check_keeps_the_state_and_a_sample_and_tells_what_changed(client):
    clear_alarms()
    start = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
    events = []
    for minute in range(6):
        events = alarms.check(core.repository, busy(), moment=start + timedelta(minutes=minute))
    assert sorted(event['key'] for event in events) == ['response_p95', 'response_p95_warning', 'response_p99', 'response_p99_warning']
    assert all(event['event'] == 'raised' for event in events)
    assert {row['key'] for row in alarms.raised(core.repository)} == {'response_p95', 'response_p95_warning', 'response_p99', 'response_p99_warning'}
    # The warnings send an email too, unless their box is cleared (see the settings).
    assert {e['key'] for e in events if e['send']} == {'response_p95', 'response_p95_warning', 'response_p99', 'response_p99_warning'}
    alarms.mark_emailed(core.repository, ['response_p95'], moment=start)
    for minute in range(6, 9):
        events = alarms.check(core.repository, quiet(), moment=start + timedelta(minutes=minute))
    cleared = {event['key']: event for event in events}
    assert set(cleared) == {'response_p95', 'response_p95_warning', 'response_p99', 'response_p99_warning'}
    # Its clearing is emailed when its raising was, not otherwise.
    assert not any(e['send'] for e in events)
    recovery = alarms.check(core.repository, quiet(), moment=start + timedelta(minutes=25))
    assert [(e['key'], e['event']) for e in recovery if e['send']] == [('response_p95', 'recovery')]
    assert not alarms.raised(core.repository)
    with core.repository.global_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM server_samples').fetchone()[0] == 10
    # Samples older than SAMPLES_DAYS days are removed.
    alarms.check(core.repository, quiet(), moment=start + timedelta(days=alarms.SAMPLES_DAYS, minutes=26))
    with core.repository.global_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM server_samples').fetchone()[0] == 1


def test_the_scheduler_tells_how_long_its_jobs_wait():
    scheduler = BackgroundTaskScheduler(max_workers=1, interactive_reserve=0)
    try:
        with scheduler.defer_dispatch():
            scheduler.submit_ordered(lambda: None, workspace_key='a', priority=(1, 1), interactive=True)
            scheduler.submit_ordered(lambda: None, workspace_key='a', priority=(1, 2))
            waiting = scheduler.waiting()
        assert waiting['queued'] == 2 and waiting['interactive_seconds'] >= 0 and waiting['background_seconds'] >= 0
    finally:
        scheduler.shutdown(wait=True)


def test_raised_alarms_are_recorded_emailed_and_shown(client, monkeypatch):
    clear_alarms()
    login(client)
    sent = []
    monkeypatch.setattr(core, 'server_alarm_figures', busy)
    monkeypatch.setattr(core.notifications, 'deliver', lambda repository, **kwargs: sent.append(kwargs) or True)
    # A slow request of a user: the email says what it was and who asked for it.
    core.request_metrics.reset()
    core.request_metrics.record('GET', '/api/scoring/results', 200, 7.5, path='/api/scoring/results', username='admin')
    monkeypatch.setattr(core.shared_cache, 'available', lambda: False)
    for _ in range(6):
        events = core.server_alarms_check()
    assert {event['key'] for event in events} == {'response_p95', 'response_p95_warning', 'response_p99', 'response_p99_warning'}
    assert len(sent) == 1 and sent[0]['kind'] == 'server_alarm' and sent[0]['switch'] == 'notify_server_alarms'
    assert sent[0]['subject'].startswith('Server alarm: ') and 'Response times' in sent[0]['html_body']
    assert 'Users with a page open' in sent[0]['html_body'] and 'Slowest requests' in sent[0]['html_body']
    assert '/api/scoring/results' in sent[0]['html_body'] and '7.5 s' in sent[0]['html_body'] and '>admin<' in sent[0]['html_body']
    logged = [row for row in core.repository.list_logs(limit=20) if row['action'] == 'server_alarm_raised']
    assert {json.loads(row['details'])['alarm'] for row in logged} >= {'response_p95', 'response_p95_warning', 'response_p99', 'response_p99_warning'}
    # A recurrence inside the grouping window sends no second email.
    sent.clear()
    for _ in range(3):
        alarms.check(core.repository, quiet())
    for _ in range(6):
        core.server_alarms_check()
    assert sent == []

    status = client.get('/api/server-status').json()
    assert {alarm['key'] for alarm in status['alarms']} == {'response_p95', 'response_p95_warning', 'response_p99', 'response_p99_warning'}
    page = client.get('/super-admin').text
    assert 'id="server-alarms"' in page and 'Response times (p95)' in page and '4 raised' in page
    assert 'data-status-alarms' in client.get('/workspace').text
    clear_alarms()


def test_users_who_are_not_administrators_never_see_the_alarms(client):
    core.repository.create_user('alarmviewer', 'viewer123', 'user-viewer', first_name='Alarm', last_name='Viewer')
    login(client, 'alarmviewer', 'viewer123')
    assert 'alarms' not in client.get('/api/server-status').json()


def test_super_admins_read_every_minute_for_the_load_tests(client):
    clear_alarms()
    alarms.check(core.repository, busy())
    login(client)
    figures = client.get('/api/super-admin/alarms', params={'hours': 2}).json()
    assert len(figures['alarms']) == len(alarms.RULES) and len(figures['samples']) == 1
    assert figures['samples'][0]['requests']['p95_ms'] == 31000
    core.repository.create_user('alarmadmin', 'admin1234', 'admin', first_name='Alarm', last_name='Admin')
    login(client, 'alarmadmin', 'admin1234')
    assert client.get('/api/super-admin/alarms').status_code in (401, 403)
    clear_alarms()


def test_a_raised_alarm_back_under_its_limit_says_it_is_going_back_to_normal(client):
    clear_alarms()
    for _ in range(6):
        alarms.check(core.repository, busy())
    alarms.check(core.repository, quiet())
    row = next(row for row in alarms.raised(core.repository) if row['key'] == 'response_p95')
    assert row['clearing'] and row['status'] == '0.12 s now, under the limit of 6.00 s: back to normal within 2 min'
    over = next(row for row in alarms.overview(core.repository) if row['key'] == 'server_errors')
    assert not over['clearing']
    for _ in range(6):
        alarms.check(core.repository, busy())
    row = next(row for row in alarms.raised(core.repository) if row['key'] == 'response_p95')
    assert not row['clearing'] and row['status'] == '31.0 s now, at or above the limit of 6.00 s'
    clear_alarms()


def test_designer_and_route_exceptions(client, monkeypatch):
    metrics = core.request_metrics
    monkeypatch.setattr(core.shared_cache, 'available', lambda: False)
    metrics.reset()
    for seconds in (137.7, 52.8, 46.6, 44.4, 23.1, 21.2):
        metrics.record('GET', '/api/ppt-designer/chart/{token}/{index}', 200, seconds)
    metrics.record('GET', '/api/scoring/results', 200, 21)
    metrics.record('GET', '/api/scoring/results/status', 200, .12)
    summary = metrics.summary(5, overrides='')
    assert summary['p99_ms'] > 6000
    assert summary['groups']['interactive']['count'] == 1
    assert summary['groups']['analytical']['count'] == 1
    assert metrics.above(summary['groups']['heavy'], 120) == 1
    clear_alarms()
    for _ in range(5):
        assert not alarms.check(core.repository, {'requests': summary})
    assert metrics.summary(5, overrides='analytical GET /api/ppt-designer/*')['groups']['analytical']['count'] == 7
    metrics.reset()
    clear_alarms()


def test_policy_access_validation_and_email_selection(client):
    login(client)
    data = {**alarms.DEFAULTS, 'daily': 'on', 'email_disk': 'on', 'overrides': 'heavy /api/custom/*'}
    url = '/super-admin/alarms'
    try:
        assert client.post(url, data={**data, 'interactive_p95_warning': 6}).status_code == 422
        assert client.post(url, data={**data, 'heavy_p99_warning': 180}).status_code == 422
        assert client.post(url, data=data, follow_redirects=False).status_code == 303
        cfg = alarms.policy(core.repository)
        assert cfg['daily'] and 'disk' not in cfg['muted'] and {'response_p95', 'response_p95_warning'} <= set(cfg['muted'])
        assert 'heavy /api/custom/*' in client.get('/super-admin').text
        login(client, 'admin', 'admin123')
        assert client.post(url, data=data).status_code in (401, 403)
    finally:
        core.repository.delete_application_state(alarms.POLICY_KEY)


def test_p99_needs_volume_and_slow_requests(client):
    clear_alarms()
    for count, slow in ((49, 6), (50, 2), (50, 3)):
        figures = busy(p95_ms=100, count=count)
        histogram = figures['requests']['groups']['interactive']['histogram']
        histogram[core.request_metrics._bucket(61000)] = slow
        histogram[0] = count - slow
        for _ in range(6):
            events = alarms.check(core.repository, figures)
        assert any(e['send'] for e in events) == (count == 50 and slow >= 3)
    clear_alarms()


def test_p95_needs_three_slow_requests_too(client):
    clear_alarms()
    for slow in (2, 3):
        figures = busy(p95_ms=31000, p99_ms=300, count=20)
        histogram = figures['requests']['groups']['interactive']['histogram']
        histogram[core.request_metrics._bucket(300)], histogram[core.request_metrics._bucket(31000)] = 20 - slow, slow
        for _ in range(6):
            events = alarms.check(core.repository, figures)
        assert ('response_p95' in {e['key'] for e in events if e['send']}) == (slow == 3)
    clear_alarms()


def test_reminder_interval_and_daily_summary(client, monkeypatch):
    clear_alarms()
    start = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
    for minute in range(6):
        alarms.check(core.repository, busy(), moment=start + timedelta(minutes=minute))
    alarms.mark_emailed(core.repository, ['response_p99'], moment=start + timedelta(minutes=4))
    assert not alarms.check(core.repository, busy(), moment=start + timedelta(minutes=123))
    events = alarms.check(core.repository, busy(), moment=start + timedelta(minutes=124))
    assert [(e['key'], e['event']) for e in events if e['send']] == [('response_p99', 'reminder')]
    sent = []
    monkeypatch.setattr(core, 'email_delivery_settings', lambda repo: dict(configured=True, notify_server_alarms=True))
    monkeypatch.setattr(core.repository, 'user_emails', lambda users: {'super': 'test@example.invalid'})
    monkeypatch.setattr(core.notifications, 'deliver', lambda repo, **kwargs: sent.append(kwargs) or True)
    try:
        core.server_alarm_digest({'daily': False}, moment=start)
        core.server_alarm_digest({'daily': True}, moment=start - timedelta(minutes=1))
        assert not sent
        for _ in range(2):
            core.server_alarm_digest({'daily': True}, moment=start)
        body = sent[0]['html_body']
        assert len(sent) == 1 and all(text in body for text in ('Server performance', 'User actions', 'Heavy work', 'Alarms'))
        assert sent[0]['details']['summary']['verdict'] == 'critical'
    finally:
        core.repository.delete_application_state('server_alarm_digest_day')
        clear_alarms()


def test_p95_colours_and_warning_boundary(client):
    assert [alarms.time_level(ms, alarms.DEFAULTS) for ms in (999, 1000, 3000, 5999, 6000)] == [
        'goal', 'above-goal', 'warning', 'warning', 'critical']
    clear_alarms()
    try:
        for _ in range(6):
            events = alarms.check(core.repository, busy(p95_ms=3000, p99_ms=4500))
        assert [(event['key'], event['send']) for event in events] == [('response_p95_warning', True)]
    finally:
        clear_alarms()


def test_every_type_is_judged_by_its_p95_and_its_p99(client):
    assert [rule.key for rule in alarms.RULES if rule.group] == [
        f'{group}_{metric}{warning}' for group in ('response', 'analytical', 'heavy') for metric in ('p95', 'p99') for warning in ('', '_warning')]
    for goal, warning, critical, needed, slow in alarms.TIMES.values():
        assert (warning, critical) == (3 * goal, 6 * goal) and slow <= needed
    clear_alarms()
    histogram = [0] * (len(request_metrics.BUCKETS_MS) + 1)
    histogram[request_metrics._bucket(100000)] = 2
    figures = {'requests': {'groups': {'heavy': dict(count=2, p95_ms=100000, p99_ms=100000, histogram=histogram)}}}
    try:
        for _ in range(6):
            events = alarms.check(core.repository, figures)
        assert {event['key'] for event in events} == {'heavy_p95', 'heavy_p95_warning', 'heavy_p99_warning'}
    finally:
        clear_alarms()


def test_the_emails_are_chosen_in_the_same_order_by_severity(client):
    warning, critical = alarms.email_panels()
    assert [item['label'] for item in warning['times']] == [item['label'] for item in critical['times']]
    assert len(warning['times']) == 6 and {item['key'] for panel in (warning, critical) for part in ('times', 'server') for item in panel[part]} == set(alarms.RULES_BY_KEY)


def test_a_limit_between_two_bounds_counts_the_requests_by_their_place():
    counts = [0.0] * (len(request_metrics.BUCKETS_MS) + 3)
    counts[request_metrics.BUCKETS_MS.index(8000)] = 10  # From 6 to 8 s.
    group = {'histogram': counts[:-2]}
    assert [request_metrics.above(group, seconds) for seconds in (5, 6, 7, 7.5, 8, 9)] == [10, 10, 5, 3, 0, 0]
    assert request_metrics.within(counts, 7000) == 50


def test_the_settings_saved_before_keep_their_limits(client):
    old = {'p95_goal': 1.0, 'p95_warning': 10.0, 'p95': 30, 'p95_min': 10, 'interactive_goal': 2.0, 'interactive_warning': 20, 'interactive_critical': 60,
           'interactive_min': 20, 'interactive_slow': 4, 'heavy_goal': 6.0, 'heavy_warning': 60, 'heavy_critical': 300, 'heavy_slow': 2, 'persistence': 3,
           'daily': True, 'muted': ['disk'], 'overrides': 'heavy /api/custom/*'}
    core.repository.set_application_state(alarms.FIRST_POLICY_KEY, json.dumps(old))
    try:
        found = alarms.policy(core.repository)
        assert [found[f'interactive_p95_{part}'] for part in alarms.PARTS] == [1.0, 10.0, 30, 10, 4]
        assert [found[f'interactive_p99_{part}'] for part in alarms.PARTS] == [2.0, 20, 60, 20, 4]
        assert [found[f'heavy_p99_{part}'] for part in alarms.PARTS] == [6.0, 60, 300, 2, 2]
        assert found['daily'] and found['muted'] == ['disk'] and found['persistence'] == 3 and found['analytical_p95_goal'] == 10
    finally:
        core.repository.delete_application_state(alarms.FIRST_POLICY_KEY)

def test_the_goals_of_the_status_panel_use_the_limits_of_the_alarms():
    stats = {'p95_ms': 1720, 'p99_ms': 15000, 'within': {'1000': 92.1, '5000': 97.8}}
    first, second = alarms.goals(stats, alarms.DEFAULTS)
    assert (first['level'], first['warning_ms'], first['critical_ms'], first['within_percent']) == ('above-goal', 3000, 6000, 92.1)
    assert (second['level'], second['warning_ms'], second['critical_ms'], second['within_percent']) == ('warning', 15000, 30000, 97.8) and second['goal_ms'] == 5000
    assert alarms.goals(stats, {**alarms.DEFAULTS, 'interactive_p95_warning': 2, 'interactive_p95_critical': 3})[0]['level'] == 'above-goal'
    assert alarms.goals(stats, {**alarms.DEFAULTS, 'interactive_p99_warning': 6, 'interactive_p99_critical': 7})[1]['level'] == 'critical'
    counts = [0.0] * (len(request_metrics.BUCKETS_MS) + 3)
    counts[request_metrics.BUCKETS_MS.index(500)], counts[request_metrics.BUCKETS_MS.index(1000)] = 95, 5
    assert request_metrics.within(counts, 500) == 95 and request_metrics.within(counts, 1000) == 100
    assert request_metrics.within([0.0] * len(counts), 500) is None


def test_the_response_times_are_told_minute_by_minute(monkeypatch):
    from src.modules.core import shared_cache
    monkeypatch.setattr(shared_cache, 'available', lambda: False)
    request_metrics.reset()
    try:
        now = int(request_metrics.time.time() // 60)
        for ago, seconds in ((3, 0.2), (3, 0.2), (1, 4.5)):
            counts = request_metrics._local[(now - ago, 'GET /scoring')]
            counts[request_metrics._bucket(seconds * 1000)] += 1
        found = request_metrics.summary(15)
        minutes = {item['at'] // 60: item for item in found['timeline']}
        assert len(found['timeline']) == 15 and found['count'] == 3
        assert minutes[now - 3]['count'] == 2 and minutes[now - 3]['p95_ms'] <= 250
        assert minutes[now - 1]['p95_ms'] > 4000 and minutes[now - 2] == {'at': (now - 2) * 60, 'count': 0, 'p95_ms': None, 'p99_ms': None}
    finally:
        request_metrics.reset()


def test_each_type_of_request_is_told_apart_against_its_own_goals(monkeypatch):
    from src.modules.core import shared_cache
    monkeypatch.setattr(shared_cache, 'available', lambda: False)
    request_metrics.reset()
    try:
        now = int(request_metrics.time.time() // 60)
        for ago, route, seconds in ((2, 'GET /scoring', 0.2), (2, 'GET /scoring', 0.2), (1, 'POST /api/scoring/results', 14),
                                    (1, request_metrics.AUTOMATIC + 'GET /api/background-tasks', 0.01)):
            counts = request_metrics._local[(now - ago, route)]
            counts[request_metrics._bucket(seconds * 1000)] += 1
            counts[-1] += seconds * 1000
        goals = {group: alarms.goals_ms(alarms.DEFAULTS, group) for group in alarms.GROUPS}
        types = request_metrics.summary(15, overrides='', type_goals=goals)['types']
        assert {name: item['count'] for name, item in types.items()} == {'interactive': 2, 'analytical': 1, 'heavy': 0}
        assert all(len(item['timeline']) == 15 for item in types.values())
        assert [item['count'] for item in types['analytical']['timeline'] if item['count']] == [1]
        # One slow calculation is listed, though nobody asked for it twice; a click never among the calculations.
        assert [item['route'] for item in types['analytical']['slowest']] == ['POST /api/scoring/results']
        assert [goal['level'] for goal in alarms.goals(types['analytical'], alarms.DEFAULTS, 'analytical')] == ['above-goal', 'goal']
        assert [(goal['value_ms'], goal['level']) for goal in alarms.goals(types['heavy'], alarms.DEFAULTS, 'heavy')] == [(None, ''), (None, '')]
        # An exception of Super Admin > Alarms moves a request to another type here too.
        types = request_metrics.summary(15, overrides='heavy /api/scoring/*', type_goals=goals)['types']
        assert (types['analytical']['count'], types['heavy']['count']) == (0, 1)
    finally:
        request_metrics.reset()


def test_the_figures_of_an_hour_take_the_level_of_the_alarms():
    config = alarms.DEFAULTS
    quick = {'interactive': {'p95': 300, 'p99': 1200}, 'analytical': {'p95': 300, 'p99': 1200}, 'heavy': {'p95': 300, 'p99': 1200}}
    hour = {'requests': 1000, 'errors': 0, 'groups': quick, 'cpu': 8, 'memory': 11, 'disk': 35, 'wait': 0, 'users': 3}
    assert set(alarms.hour_levels(hour, config).values()) == {'goal'}
    # (The same times in each type: each is judged with its own goal and limits.)
    busy = {**hour, 'errors': 14, 'groups': dict.fromkeys(quick, {'p95': 1760, 'p99': 21000}), 'cpu': 93, 'memory': 80, 'disk': 86, 'wait': 4}
    assert alarms.hour_levels(busy, config) == {'errors': 'above-goal', 'interactive_p95': 'above-goal', 'interactive_p99': 'warning',
                                                'analytical_p95': 'goal', 'analytical_p99': 'goal', 'heavy_p95': 'goal', 'heavy_p99': 'goal', 'cpu': 'warning',
                                                'memory': 'above-goal', 'disk': 'critical', 'wait': 'warning'}
    assert alarms.hour_levels({**hour, 'errors': 30}, config)['errors'] == 'critical'
    unknown = {key: None for key in hour} | {'requests': 0, 'errors': 0}
    assert set(alarms.hour_levels(unknown, config).values()) == {''}


def test_the_goals_are_set_with_the_limits_and_colour_the_response_times(client):
    login(client)
    url, data = '/super-admin/alarms', {**alarms.DEFAULTS}
    try:
        for wrong in ({'interactive_p95_goal': 3}, {'interactive_p95_goal': 0}, {'interactive_p95_goal': 'x'}, {'heavy_p95_critical': 901},
                      {'heavy_p99_slow': 3}, {'analytical_p95_min': 0}, {'analytical_p95_min': 2.5}):
            assert client.post(url, data={**data, **wrong}).status_code == 422, wrong
        # Any value, also one that is not in the list, written with a comma or a point.
        assert client.post(url, data={**data, 'interactive_p95_goal': '1,4', 'interactive_p95_warning': '4.2'}, follow_redirects=False).status_code == 303
        config = alarms.policy(core.repository)
        assert alarms.goals_ms(config) == (1400, 5000) and alarms.time_level(1300, config) == 'goal' and config['interactive_p95_warning'] == 4.2
        assert alarms.goals({'p95_ms': 1300, 'p99_ms': 4000, 'within': {'1400': 96.0, '5000': 99.5}}, config)[0] == {
            'percent': 95, 'value_ms': 1300, 'goal_ms': 1400, 'warning_ms': 4200, 'critical_ms': 6000, 'level': 'goal', 'within_percent': 96.0}
        assert client.get('/api/server-status?requests=1').status_code == 200
        page = client.get('/super-admin').text
        assert 'name="interactive_p95_goal" value="1.4"' in page and 'name="heavy_p95_slow"' in page and 'alarm-email-panel is-critical' in page
        # Limits saved before all of them existed, under the usual goal.
        core.repository.set_application_state(alarms.POLICY_KEY, '{"interactive_p99_warning": 3, "interactive_p99_critical": 4}')
        assert alarms.policy(core.repository)['interactive_p99_goal'] == 1
    finally:
        core.repository.delete_application_state(alarms.POLICY_KEY)


def test_the_settings_show_the_time_of_each_type_now(client):
    clear_alarms()
    try:
        alarms.check(core.repository, busy(p95_ms=1700, p99_ms=1900))
        now = alarms.times_now(core.repository, alarms.DEFAULTS)
        assert now['interactive_p95'] == {'text': '1.7 s', 'level': 'above-goal'} and now['interactive_p99'] == {'text': '1.9 s', 'level': 'goal'}
        login(client)
        assert 'now 1.7 s' in client.get('/super-admin').text
    finally:
        clear_alarms()


def test_a_request_is_given_another_type_by_its_name(client):
    login(client)
    for _ in range(3):
        client.get('/api/scoring/theme')
        client.get('/workspace')
    found = {item['route']: item for item in client.get('/api/super-admin/alarms/requests').json()['requests']}
    assert found['GET /workspace']['name'] == 'Workspace page' and found['GET /workspace']['type'] == 'interactive'
    try:
        assert client.post('/super-admin/alarms', data={**alarms.DEFAULTS, 'overrides': 'heavy GET /workspace'}, follow_redirects=False).status_code == 303
        assert alarms.exceptions(alarms.policy(core.repository)) == [('heavy', 'GET /workspace')]
        assert request_metrics.category('GET /workspace', alarms.policy(core.repository)['overrides']) == 'heavy'
        page = client.get('/super-admin').text
        assert 'data-alarm-exceptions' in page and 'Workspace page' in page and 'js/core/alarm_settings.js' in page
        core.repository.create_user('field274', 'field123', 'admin')
        login(client, 'field274', 'field123')
        assert client.get('/api/super-admin/alarms/requests').status_code == 403
    finally:
        core.repository.delete_application_state(alarms.POLICY_KEY)


def test_a_restart_does_not_count_as_errors_of_the_server(client, monkeypatch):
    from src.modules.core import shared_cache
    monkeypatch.setattr(shared_cache, 'available', lambda: False)
    login(client)
    request_metrics.reset()
    try:
        core.STARTUP_READY.clear()
        assert [client.get(path).status_code for path in ('/api/server-status', '/workspace')] == [503, 503]
        assert client.post('/api/demo-mode/heartbeat', json={}).status_code == 503
        core.STARTUP_READY.set()
        assert request_metrics.summary(5)['count'] == 0
        # An error once started counts, also one that answers with the same code.
        client.get('/workspace')
        request_metrics.record('GET', '/workspace', 503, .01)
        found = request_metrics.summary(5)
        assert (found['count'], found['errors']) == (2, 1)
    finally:
        core.STARTUP_READY.set()
        request_metrics.reset()


def test_what_open_pages_ask_by_themselves_is_counted_apart(client):
    metrics = core.request_metrics
    metrics.reset()
    for _ in range(90):
        metrics.record('GET', '/api/background-tasks', 200, .005)
    metrics.record('POST', '/api/demo-mode/heartbeat', 500, 30)
    metrics.record('POST', '/api/non-qualified-calls/calls', 200, 4, automatic=True)
    for _ in range(10):
        metrics.record('POST', '/api/non-qualified-calls/calls', 200, .9)
    found = metrics.summary(5, overrides='')
    assert (found['count'], found['errors'], found['automatic']) == (10, 0, {'count': 92, 'errors': 1, 'jobs': 0})
    assert 750 < found['p50_ms'] <= 1000 and found['groups']['interactive']['count'] == 10
    assert sum(minute['count'] for minute in found['timeline']) == 10
    assert [item['route'] for item in found['slowest']] == ['POST /api/non-qualified-calls/calls'] and not metrics.slowest(5)
    assert alarms.sample_of({'requests': found})['automatic'] == {'count': 92, 'errors': 1, 'jobs': 0}
    metrics.reset()


def test_a_page_says_what_it_asks_by_itself(client):
    login(client)
    core.request_metrics.reset()
    client.get('/api/scoring/theme', headers={'X-Background-Refresh': '1'})
    client.get('/api/scoring/theme')
    client.get('/api/background-tasks')
    found = core.request_metrics.summary(5)
    assert found['count'] == 1 and found['automatic']['count'] == 2
    core.request_metrics.reset()


def test_who_has_not_signed_in_is_counted_as_a_visitor(client):
    metrics = core.request_metrics
    client.cookies.clear()
    metrics.reset()
    for path in ('/', '/login', '/reporting', '/robots.txt'):
        client.get(path, follow_redirects=False)
    found = metrics.summary(5, overrides='')
    assert (found['count'], found['visitors'], found['groups']['interactive']['count']) == (0, {'count': 4}, 0)
    assert not any(minute['count'] for minute in found['timeline']) and not found['slowest']
    assert alarms.sample_of({'requests': found})['visitors'] == {'count': 4}
    # Signing in, what a user asks for (a public page too) and what another server asks for with its key are not of visitors.
    login(client)
    client.get('/documents/view/help')
    client.get('/logout', follow_redirects=False)
    client.cookies.clear()
    client.get('/api/unknown', headers={'Authorization': 'Bearer any'})
    found = metrics.summary(5)
    assert (found['count'], found['visitors']['count']) == (4, 4)
    # An error of the server counts whoever asked for it, and what an open page repeats is automatic.
    automatic = found['automatic']['count']
    metrics.record('GET', '/', 500, 3, visitor=True)
    metrics.record('GET', '/', 200, 3, visitor=True)
    metrics.record('GET', '/api/background-tasks', 200, .01, visitor=True)
    found = metrics.summary(5)
    assert (found['count'], found['errors'], found['visitors']['count'], found['automatic']['count'] - automatic) == (5, 1, 5, 1)
    assert [item['status'] for item in metrics.slowest(5)] == [500]
    metrics.reset()


def test_the_automatic_routes_exist():
    routes = {f'{method} {route.path}' for route in core.app.routes for method in getattr(route, 'methods', None) or ()}
    assert core.request_metrics.AUTOMATIC_ROUTES <= routes, core.request_metrics.AUTOMATIC_ROUTES - routes


def test_the_hours_show_the_automatic_jobs_apart(client):
    clear_alarms()
    try:
        figures = busy(count=50, p95_ms=300, p99_ms=900)
        figures['requests']['automatic'] = {'count': 5000, 'errors': 0, 'jobs': 60}
        figures['requests']['visitors'] = {'count': 35}
        figures['requests']['groups'] = {'interactive': {'count': 52, 'p95_ms': 300, 'p99_ms': 900, 'histogram': [0.0] * (len(request_metrics.BUCKETS_MS) + 1)},
                                         'analytical': {'count': 2, 'p95_ms': 31000, 'p99_ms': 31000, 'histogram': [0.0] * (len(request_metrics.BUCKETS_MS) + 1)},
                                         'heavy': {'count': 0, 'p95_ms': None, 'p99_ms': None, 'histogram': [0.0] * (len(request_metrics.BUCKETS_MS) + 1)}}
        alarms.check(core.repository, figures)
        hour = core.server_hours()[0]
        # (The requests of an hour are the sum of its three types, as they show.)
        assert (hour['requests'], hour['automatic_jobs']) == (sum(row['requests'] for row in hour['groups'].values()), 12) == (11, 12)
        # (The visits were not counted yet: their requests are not shown as visits.)
        assert (hour['visitors'], hour['visits'], hour['shares']['visits']) == (7, None, 0)
        # (Two calculations of the 5 minutes of the sample: less than one a minute, still one.)
        assert {name: (row['requests'], row['p95']) for name, row in hour['groups'].items()} == {
            'interactive': (10, 300), 'analytical': (1, 31000), 'heavy': (0, None)}
        assert (hour['levels']['interactive_p95'], hour['levels']['analytical_p95'], hour['levels']['heavy_p95']) == ('goal', 'warning', '')
        login(client)
        table = client.get('/api/server-status/last-24-hours').text
        assert 'Automatic<br>Jobs</th>' in table and 'Anonymous<br>Visits</th>' in table and 'user actions were not counted yet' in table and 'is-automatic' in table and 'server-hour-type is-analytical' in table and 'server-hour-figure is-warning">31.0 s<' in table
    finally:
        clear_alarms()


def test_an_hour_is_judged_by_all_its_requests_and_not_by_its_worst_minutes():
    def minute(at, quick, slow):
        # (A 5-minute window as the samples keep it: its requests of 80 ms and of 4.5 s.)
        histogram = [0] * (len(request_metrics.BUCKETS_MS) + 1)
        histogram[request_metrics._bucket(80)], histogram[request_metrics._bucket(4500)] = quick, slow
        group = {'count': quick + slow, 'p95_ms': request_metrics._percentile(histogram, .95),
                 'p99_ms': request_metrics._percentile(histogram, .99), 'histogram': histogram}
        return {'minute': f'2026-12-21T07:{at:02d}', **alarms.sample_of({'requests': {'groups': {'interactive': group}}})}

    samples = [minute(at, 9, 1 if at in (20, 40) else 0) for at in range(0, 60, 5)]
    assert samples[4]['groups']['interactive']['p95_ms'] > 4000 and 'histogram' not in samples[4]['groups']['interactive']
    assert samples[4]['groups']['interactive']['times'] == {'100': 9, '5000': 1}
    found = alarms.hour_times(samples)
    assert found['p95'] <= 100 and 4000 < found['p99'] <= 5000
    # Without the times of the requests (samples of before), the worst window; with some, only those count.
    before = [{**sample, 'groups': {'interactive': {key: value for key, value in sample['groups']['interactive'].items() if key != 'times'}}}
              for sample in samples]
    assert alarms.hour_times(before)['p95'] > 4000
    assert alarms.hour_times([before[4], *samples[9:]])['p99'] <= 100
    assert alarms.hour_times([]) == alarms.hour_times(samples, 'heavy') == {'p95': None, 'p99': None}


def test_the_slowest_request_of_an_hour_shows_under_its_p99(client):
    request_metrics.reset()
    for seconds in (.08, 4.31, 4.2):
        request_metrics.record('GET', '/api/one', 200, seconds)
    request_metrics.record('GET', '/api/two', 200, 9, automatic=True)
    request_metrics.record('GET', '/api/three', 200, 8, visitor=True)
    request_metrics.record('POST', '/api/scoring/calculate', 200, 12)
    groups = request_metrics.summary(5, overrides='')['groups']
    request_metrics.reset()
    assert (groups['interactive']['max_ms'], groups['analytical']['max_ms'], 'max_ms' in groups['heavy']) == (4310, 12000, False)

    # The request of 07:59 is also in the samples of the first minutes of 08h: it belongs to 07h only.
    def sample(minute, longest, at):
        return {'minute': minute, 'groups': {'interactive': {'count': 9, 'p95_ms': 900, 'p99_ms': 5000, 'max_ms': longest, 'max_at': at,
                                                             'times': {'100': 8, '5000': 1}}}}
    samples = [sample('2026-12-21T07:59', 300, '2026-12-21T07:58'), sample('2026-12-21T08:01', 4310, '2026-12-21T07:59'),
               sample('2026-12-21T08:06', 700, '2026-12-21T08:03')]
    found = alarms.hour_slowest(samples)
    assert found == {('2026-12-21T07', 'interactive'): 4310, ('2026-12-21T08', 'interactive'): 700}
    # No percentile is above it; an hour with samples of before, which did not have it, shows none.
    assert alarms.hour_times(samples[2:], slowest=700)['p99'] == 700
    before = {'minute': '2026-12-21T08:00', 'groups': {'interactive': {'count': 3, 'p95_ms': 90, 'p99_ms': 95}}}
    assert alarms.hour_slowest([before, *samples]) == {('2026-12-21T07', 'interactive'): 4310}

    clear_alarms()
    try:
        figures = busy(p95_ms=300, p99_ms=900)
        figures['requests']['groups']['interactive'].update(max_ms=4310, max_at=alarms.datetime.now(alarms.timezone.utc).strftime('%Y-%m-%dT%H:%M'))
        alarms.check(core.repository, figures)
        assert core.server_hours()[0]['groups']['interactive']['max'] == 4310
        login(client)
        assert '>max 4.31 s</small>' in client.get('/api/server-status/last-24-hours').text
    finally:
        clear_alarms()


def test_a_single_request_gives_its_own_time():
    request_metrics.reset()
    request_metrics.record('POST', '/api/scoring/calculate', 200, 65)
    found = request_metrics.summary(5)
    assert (found['p95_ms'], found['p99_ms']) == (65000, 65000)
    request_metrics.reset()


def test_the_daily_summary_tells_what_the_day_was_like():
    from src.modules.core import alarm_digest
    def minute(hour, at, seconds, count=40, errors=0, day='2026-12-17'):
        bound = request_metrics.bucket_bound(seconds * 1000)
        row = {'count': count, 'times': {str(bound): count}, 'max_ms': seconds * 1000}
        return {'minute': f'{day}T{hour:02d}:{at:02d}', 'requests': {'count': count * 15, 'errors': errors}, 'automatic': {'count': 500, 'jobs': 5},
                'cpu': 20 + hour, 'memory': 30, 'disk': 34, 'jobs': {'interactive_seconds': 1.5 if hour == 9 else 0}, 'users': hour % 5,
                'actions': {f'{day}T{hour:02d}': {'visits': 1, 'interactive': row, 'heavy': {'count': 1, 'times': {'90000': 1}, 'max_ms': 90000}}}}
    samples = [minute(hour, at, 7 if hour == 16 else .4, errors=5 if hour == 16 else 0) for hour in range(8, 18) for at in range(0, 60, 10)]
    before = [minute(10, at, .4, count=19, day='2026-12-16') for at in range(0, 60, 10)]
    states = [{'label': 'Disk used', 'severity': 'critical', 'raised': 1, 'raised_at': '2026-12-10T08:00:00+00:00', 'cleared_at': ''},
              {'label': 'Old one', 'severity': 'warning', 'raised': 0, 'raised_at': '2026-12-12T08:00:00+00:00', 'cleared_at': '2026-12-12T09:00:00+00:00'}]
    found = alarm_digest.figures(samples, before, alarms.DEFAULTS, states, '2026-12-17T08:00')
    # What the users did, as Last 24 Hours counts it, not their requests.
    assert (found['actions'], found['requests'], found['errors'], found['automatic'], found['users']) == (2460, 7200, 6, 60, 4)
    assert found['before']['actions'] == 120
    clicks, _calculations, heavy = found['types']
    assert clicks['actions'] == 2400 and clicks['p95']['within_percent'] == 90
    assert (clicks['p95']['worst_level'], clicks['p99']['worst_ms']) == ('critical', 7000)
    assert heavy['actions'] == 60 and heavy['p95']['day_level'] == 'critical'
    assert len(found['hours']) == 10 and found['hours_within_goal'] == 9 and [hour['hour'] for hour in found['slowest']] == ['16']
    # A day before the actions were counted is not compared.
    older = [{key: value for key, value in sample.items() if key != 'actions'} for sample in before]
    assert alarm_digest.figures(samples, older, alarms.DEFAULTS, states, '2026-12-17T08:00')['before']['actions'] is None
    # An alarm still raised is told, one of days ago is not.
    assert [item['label'] for item in found['alarms']] == ['Disk used'] and found['verdict'] == 'critical'
    assert found['machine']['cpu_max'] == 37 and found['machine']['wait_max'] == 1.5
    page = alarm_digest.page('DT Analyzer', '2026-12-18', found, 'https://server.example/super-admin#server-alarms')
    assert 'Critical alarms raised during the day' in page and 'still raised' in page and '<script' not in page and 'class=' not in page
    empty = alarm_digest.figures([], [], alarms.DEFAULTS, [], '2026-12-17T08:00')
    assert empty['verdict'] == '' and 'No actions of users' in alarm_digest.page('DT Analyzer', '2026-12-18', empty)
