"""Ticket #246: the status bar of the header, with the background tasks and, for every user, the users with a page open
and the CPU, memory and disk the tool uses, and the panel it opens."""
import re
from pathlib import Path

import src.DriveTestAnalyzer as core
from src.modules.core import server_metrics, shared_cache

ROOT = Path(__file__).parents[2]


def login(client, username='super', password='super123'):
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303


def test_administrators_see_the_figures_of_the_server(client):
    login(client)
    status = client.get('/api/server-status')
    assert status.status_code == 200 and status.headers['cache-control'] == 'no-store'
    figures = status.json()
    assert figures['visible'] is True
    assert 0 <= figures['cpu']['tool_percent'] <= 100 and figures['cpu']['cores'] >= 1
    assert figures['memory']['total'] > 0 and 0 <= figures['memory']['tool_percent'] <= 100
    assert figures['disk']['total'] > 0 and 0 <= figures['disk']['percent'] <= 100

    page = client.get('/workspace').text
    for marker in ('class="status-bar has-times"', 'data-status-value="cpu"', 'data-status-value="memory"', 'data-status-value="disk"',
                   'data-status-value="running"', 'data-status-value="queued"', 'id="status-panel"',
                   'class="status-panel-body has-server"', 'data-status-server', 'js/core/status_bar.js'):
        assert marker in page, marker
    for metric in ('cpu', 'memory', 'disk'):
        assert f'aria-describedby="usage-tip-{metric}"' in page
        assert f'id="usage-tip-{metric}"' in page
        for service in ('tool', 'postgresql', 'redis', 'other'):
            assert page.count(f'data-usage="{metric}-{service}"') == 2
    # The page brings it at the end of the row of Help / App Logs / Config, and status_bar.js moves it into the corner of
    # the application bar, whose links stay as they were.
    secondary = page.index('class="module-tabs-secondary"')
    assert secondary < page.index('class="status-bar has-times"') < page.index('class="module-tabs-primary"')
    topnav = page[page.index('<nav class="topnav">'):page.index('</header>')]
    assert 'status-bar' not in topnav
    # The cards of the tasks live in the panel now, not floating at the bottom of the page.
    panel = page[page.index('id="status-panel"'):]
    assert 'id="background-task-panels"' in panel and 'data-background-task-dock="active"' in panel
    assert page.count('id="background-task-panels"') == 1


def test_every_user_sees_the_figures_of_the_server_and_how_many_users_not_who(client):
    core.repository.create_user('field246', 'field123', 'user-viewer', first_name='Field', last_name='User')
    login(client, 'field246', 'field123')
    page = client.get('/workspace').text
    figures = client.get('/api/server-status').json()
    assert figures['visible'] is True and figures['cpu']['cores'] >= 1 and figures['memory']['total'] > 0
    assert figures['users']['count'] >= 1 and figures['users']['users'] == []
    assert 'requests' in client.get('/api/server-status?requests=1').json()
    # With the panel open, the CPU and memory of the server minute by minute over the last hour (the samples it keeps).
    from datetime import datetime, timedelta, timezone
    from src.modules.core import alarms
    now = datetime.now(timezone.utc)
    for minutes_ago, cpu, memory in ((2, 40.0, 25.0), (1, 96.3, 25.4)):
        alarms.check(core.repository, {'cpu': {'machine_percent': cpu}, 'memory': {'machine_percent': memory}},
                     moment=now - timedelta(minutes=minutes_ago))
    core._server_history[:] = [0.0, None]
    history = client.get('/api/server-status?requests=1').json()['history']
    assert history['cpu'][-2:] == [40.0, 96.3] and history['memory'][-2:] == [25.0, 25.4] and len(history['minutes']) >= 2
    assert 'data-status-history' in page and 'data-status-history-chart="cpu"' in page
    assert 'class="status-bar"' in page and 'data-status-value="running"' in page and 'id="status-panel"' in page
    for marker in ('data-status-value="users"', 'data-status-value="cpu"', 'data-status-server', 'has-server'):
        assert marker in page, marker
    # Administrators see who they are: by first and last name (the username of an account without them).
    login(client)
    client.get('/workspace')
    users = client.get('/api/server-status').json()['users']
    assert {'Field User', 'super'} <= set(users['users']) and {'field246', 'super'} <= set(users['usernames'])
    assert users['users'][users['usernames'].index('field246')] == 'Field User'
    # With the role of each and the colour of its Modules Profile: its dot has the colour of its chip in the header.
    assert users['roles'][users['usernames'].index('super')] == 'super-admin'
    assert users['roles'][users['usernames'].index('field246')] == 'user-viewer' and len(users['colors']) == len(users['usernames'])


def test_the_page_tells_the_bar_how_many_tasks_run_and_wait():
    app_script = (ROOT / 'src/web_interface/static/js/core/app.js').read_text(encoding='utf-8')
    status_script = (ROOT / 'src/web_interface/static/js/core/status_bar.js').read_text(encoding='utf-8')
    assert "new CustomEvent('dta:background-tasks'" in app_script
    assert "document.addEventListener('dta:background-tasks'" in status_script
    assert "'/api/server-status'" in status_script
    # The panel and Last 24 Hours close by dragging them down, with the same gesture.
    assert status_script.count('closeByDragging(') == 2 and "closeByDragging(dialog, {handle: 'header'" in status_script
    # A module opened from the bar of the modules of a phone shows at once that it opens.
    app_css = (ROOT / 'src/web_interface/static/css/core/app.css').read_text(encoding='utf-8')
    assert "link.classList.add('is-opening');" in app_script and "document.documentElement.classList.add('is-navigating');" in app_script
    assert 'html.is-navigating body::after' in app_css and '.mobile-bottom-nav .is-opening svg' in app_css


def test_a_sample_measures_the_tool_and_the_server(tmp_path):
    figures = server_metrics.sample(tmp_path)
    assert figures['cpu']['processes'] >= 1 and figures['memory']['tool'] > 0
    assert figures['disk']['total'] >= figures['disk']['free'] > 0


def test_the_last_sample_comes_from_another_process_through_redis(tmp_path, monkeypatch):
    monkeypatch.setattr(server_metrics, '_latest', None)
    kept = {'cpu': {'tool_percent': 12.5}, 'sampled_at': 1.0}
    monkeypatch.setattr(shared_cache, 'get_json', lambda key: kept if key == server_metrics.CACHE_KEY else None)
    assert server_metrics.latest(tmp_path) == kept

    monkeypatch.setattr(shared_cache, 'get_json', lambda key: None)
    assert server_metrics.latest(tmp_path)['disk']['total'] > 0


def test_the_host_collector_counts_the_containers_of_each_kind(monkeypatch):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location('dta_host_metrics', Path(__file__).parents[2] / 'tools/dta_host_metrics.py')
    collector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collector)
    names = ['dta-caddy-proxy-lb', 'dta-web-01-control', 'dta-web-02-worker', 'dta-web-96-worker', 'dta-bg-01-worker-general',
             'dta-bg-02-worker-interactive', 'dta-bg-03-worker', 'dta-postgresql-db', 'dta-redis-cache', 'server-caddy-proxy-gw', 'homarr']
    monkeypatch.setattr(collector, 'docker', lambda *args: '\n'.join(f'{name} id-{name}' for name in names))
    groups, roles = collector.containers()
    assert roles == {'control': 1, 'web': 2, 'background': 3, 'balancer': 1, 'database': 1, 'cache': 1}
    assert len(groups) == 9 and 'id-homarr' not in groups


def test_host_breakdown_and_available_space(tmp_path, monkeypatch):
    import json
    import time

    path = tmp_path / 'host.json'
    host = dict(at=time.time(), busy=40, cpu=dict(tool=10, postgresql=5, redis=2),
                memory=dict(tool=100, postgresql=50, redis=10), disk=dict(postgresql=60, redis=10))
    path.write_text(json.dumps(host))
    monkeypatch.setattr(server_metrics, '_sizes', dict(data=100, backups=120, postgresql=40))
    monkeypatch.setattr(server_metrics.shutil, 'disk_usage', lambda path: type('Disk', (), dict(total=1000, used=300)))
    monkeypatch.setattr(server_metrics, 'available_disk_space', lambda path: 650)
    monkeypatch.setattr(server_metrics, '_process_counts', {})
    figures = server_metrics.sample(tmp_path, host_path=path)
    assert figures['disk']['percent'] == 35
    assert figures['breakdown']['disk'] == dict(tool=220, postgresql=60, redis=10, other=60)
    assert figures['breakdown']['cpu']['other'] == 23
    assert sum(figures['breakdown']['memory'].values()) == figures['memory']['used']
    assert server_metrics.split_usage(10, 10, 10, None) == dict(tool=5, postgresql=5, redis=None, other=0)
    # The containers of each kind, as the host counts them, over what the processes say themselves.
    monkeypatch.setattr(server_metrics, '_process_counts', {'web': 3, 'background': 2})
    assert figures['processes'] == {} and server_metrics.sample(tmp_path, host_path=path)['processes'] == {'web': 3, 'background': 2}
    path.write_text(json.dumps({**host, 'processes': {'web': 16, 'balancer': 1, 'unknown': 4}}))
    assert server_metrics.sample(tmp_path, host_path=path)['processes'] == {'web': 16, 'background': 2, 'balancer': 1}
    path.write_text(json.dumps({**host, 'at': 0}))
    assert server_metrics._host_metrics(path) == {}


def test_the_users_with_a_page_open_go_by_role_and_then_by_name(client, monkeypatch):
    for username, role, first in (('zadmin', 'admin', 'Álvaro'), ('yadmin', 'admin', 'Bruno'), ('aviewer', 'user-viewer', 'Ana'),
                                  ('beditor', 'user-editor', 'Zoe'), ('ceditor', 'user-editor', 'Carla')):
        core.repository.create_user(username, 'secret123', role, first_name=first, last_name='User')
    monkeypatch.setattr(core.online_users, 'online', lambda *_, **__: {'count': 6, 'users': ['aviewer', 'beditor', 'yadmin', 'ceditor', 'super', 'zadmin']})
    login(client)
    users = client.get('/api/server-status').json()['users']
    assert users['usernames'] == ['super', 'zadmin', 'yadmin', 'ceditor', 'beditor', 'aviewer']
    assert users['users'][1:3] == ['Álvaro User', 'Bruno User'] and users['roles'][0] == 'super-admin'


def test_administrators_open_the_last_24_hours_from_the_panel(client):
    from datetime import datetime, timezone
    from src.modules.core import alarms
    with core.repository.global_connection() as conn:
        alarms.ensure_schema(conn)
        conn.execute("INSERT INTO server_samples (sampled_at, figures) VALUES (?, ?)", (
            datetime.now(timezone.utc).isoformat()[:16], '{"requests": {"count": 500, "errors": 50, "p95_ms": 300, "p99_ms": 900}, "groups": {"interactive": {"count": 500, "p95_ms": 300, "p99_ms": 900}}, "cpu": 12, "users": 3}'))
    login(client)
    assert 'data-status-hours-open' in client.get('/workspace').text
    # The response times apart for each type of request, under the figures of the machine, and their level beside the server.
    page = client.get('/workspace').text
    for kind in ('interactive', 'analytical', 'heavy'):
        assert f'data-status-type="{kind}"' in page and f'data-status-type-chip="{kind}"' in page
    assert page.index('data-status-type-chip') < page.index('data-status-cache ') < page.index('data-status-type="interactive"')
    # Containers and the last hour in a box each, one under the other.
    stack = page[page.index('status-server-stack'):page.index('status-metric-cpu')]
    assert stack.count('class="status-server-box"') == 3 and stack.index('data-status-processes') < stack.index('data-status-history ')
    answer = client.get('/api/server-status?requests=1').json()['requests']
    assert set(answer['types']) == {'interactive', 'analytical', 'heavy'} and all(len(item['goals']) == 2 for item in answer['types'].values())
    table = client.get('/api/server-status/last-24-hours')
    assert table.status_code == 200 and 'server-hour-figure is-critical">10<' in table.text and '0.30 s' in table.text
    # Its hours go in UTC to be said in the local time of who opens it.
    assert re.search(r'data-server-hour="\d{4}-\d\d-\d\dT\d\d:00:00Z"', table.text) and 'data-server-hours-title' in table.text
    # The same table as in Super Admin.
    assert 'server-hour-figure is-critical">10<' in client.get('/super-admin').text
    core.repository.create_user('field273', 'field123', 'user-viewer')
    login(client, 'field273', 'field123')
    assert 'data-status-hours-open' not in client.get('/workspace').text
    assert client.get('/api/server-status/last-24-hours').status_code == 403


def test_administrators_see_the_response_times_in_the_bar(client, monkeypatch):
    import time
    from src.modules.core import alarms, user_actions
    login(client)
    page = client.get('/workspace').text
    bar = page[page.index('class="status-bar has-times"'):page.index('class="status-bar-item status-bar-tasks"')]
    # One gauge, that of the Interactions, as those of the other figures.
    assert bar.count('data-status-time-level') == 1 and bar.count('class="status-bar-gauge"') == bar.count('data-status-gauge') + 1
    # The same figures and levels as the cards of the panel: the worst of the p95 and the p99.
    user_actions.reset()
    monkeypatch.setattr(shared_cache, 'configured', lambda: False)
    monkeypatch.setattr(shared_cache, 'available', lambda: False)
    ended = [[time.time(), 'interactive', milliseconds, 'GET /workspace'] for milliseconds in [300] * 98 + [20000] * 2]
    user_actions._local_recent[:] = [*ended, [time.time(), 'analytical', 100000, 'POST /api/scoring/calculate'], [time.time(), 'visits', 90, 'GET /']]
    answer = client.get('/api/server-status?requests=1').json()
    user_actions.reset()
    assert (answer['requests']['actions'], answer['requests']['visits']) == (101, 1)
    for kind, card in answer['requests']['types'].items():
        shown = answer['times'][kind]
        levels = [goal['level'] for goal in card['goals']]
        assert [shown['p95_level'], shown['p99_level']] == levels
        assert shown['level'] == max(levels, key=('', 'goal', 'above-goal', 'warning', 'critical').index)
    assert (answer['times']['interactive']['p95_level'], answer['times']['interactive']['level']) == ('goal', 'warning')
    assert answer['times']['analytical']['level'] == 'critical' and answer['times']['heavy']['p95_ms'] is None
    # The bar asks for them without the rest of the panel; the others get none.
    assert set(client.get('/api/server-status').json()['times']) == set(alarms.GROUPS)
    core.repository.create_user('field300', 'field123', 'user-viewer')
    login(client, 'field300', 'field123')
    assert 'data-status-times' not in client.get('/workspace').text and 'times' not in client.get('/api/server-status').json()


def heartbeat(client, idle, unsaved=()):
    return client.post('/api/demo-mode/heartbeat', json={'tab': 't1', 'unsaved': list(unsaved), 'idle': idle}).json()


def signed_in_hours_ago(username: str, hours: float) -> None:
    from datetime import datetime, timedelta, timezone
    moment = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec='seconds')
    with core.repository.global_connection() as conn:
        conn.execute('UPDATE user_login_sessions SET created_at = ? WHERE username = ?', (moment, username))


def test_the_panel_tells_who_uses_its_open_page_and_who_left_it(client, monkeypatch):
    monkeypatch.setattr(shared_cache, 'available', lambda: False)
    core.online_users.reset()
    core.repository.create_user('field275', 'field123', 'user-viewer', first_name='Field', last_name='User')
    login(client, 'field275', 'field123')
    core.online_users.reset()  # (The sign-in was a use.)
    heartbeat(client, 3 * 3600)
    login(client)
    heartbeat(client, 5)
    users = client.get('/api/server-status').json()['users']
    idle = dict(zip(users['usernames'], users['idle']))
    assert users['count'] == 2 and users['active'] == 1
    assert idle['super'] < 60 and 3 * 3600 <= idle['field275'] < 3 * 3600 + 60
    # Another page used later counts for the user; an older one does not go back.
    core.online_users.used('field275')
    core.online_users.used('field275', core.time_module.time() - 9000)
    assert core.online_users.online()['active'] == 2
    login(client, 'field275', 'field123')
    seen = client.get('/api/server-status').json()['users']
    assert seen['count'] == 2 and seen['users'] == [] and seen['idle'] == []
    core.online_users.reset()


def test_a_session_nobody_uses_for_12_hours_ends_but_never_with_changes_to_save(client, monkeypatch):
    monkeypatch.setattr(shared_cache, 'available', lambda: False)
    for username in ('field275', 'ejaitur'):
        core.repository.create_user(username, 'field123', 'user-viewer')
    long = 13 * 3600
    login(client, 'field275', 'field123')
    # Just signed in: the last use the browser remembers is from before.
    assert 'left_unused' not in heartbeat(client, long)
    signed_in_hours_ago('field275', 20)
    assert 'left_unused' not in heartbeat(client, 11 * 3600)
    assert 'left_unused' not in heartbeat(client, long, ['PPT Design slides'])
    ended = heartbeat(client, long)
    assert ended['left_unused'] is True and ended['authenticated'] is False
    assert client.get('/api/server-status').status_code == 401
    assert 'session_ended_unused' in {row['action'] for row in core.repository.list_logs(limit=30)}
    assert 'Nobody used the page for 12 hours' in client.get('/login?unused=1&next=/scoring').text
    # The accounts with a long session keep it.
    login(client, 'ejaitur', 'field123')
    signed_in_hours_ago('ejaitur', 20)
    assert 'left_unused' not in heartbeat(client, long)
    core.online_users.reset()
