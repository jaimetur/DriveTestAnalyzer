"""The load test of the high-concurrency architecture (tools/loadtest, ticket #244 phase 7): the simulated users go
through every module, and the report gives the goals and each request, without a server (a transport of its own)."""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

import httpx

ROOT = Path(__file__).parents[2]


def load_tool():
    spec = importlib.util.spec_from_file_location('loadtest', ROOT / 'tools' / 'loadtest' / 'loadtest.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def server(asked: list[str]) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(f'{request.method} {path}')
        if path == '/login':
            return httpx.Response(303, headers={'location': '/workspace', 'set-cookie': 'session=1; Path=/'})
        if path == '/api/background-tasks/stream':
            return httpx.Response(200, text='event: tasks\ndata: {}\n\n')
        if path == '/api/scoring/saved-scorings':
            return httpx.Response(200, json={'saved_scorings': [{'id': 7}, {'id': 8}]})
        if path == '/api/non-qualified-calls/calls':
            return httpx.Response(200, json={'calls': [{'call_key': 'k-1'}]})
        if path == '/api/non-qualified-calls/rates':
            return httpx.Response(500, json={'detail': 'boom'})
        if path == '/api/server-status':
            return httpx.Response(200, json={'cpu': {'machine_percent': 40.0}, 'memory': {'machine_percent': 30.0},
                                             'requests': {'p95_ms': 420, 'p99_ms': 900},
                                             'jobs': {'interactive_seconds': 0.5, 'background_seconds': 3.0}})
        return httpx.Response(200, json={})
    return httpx.MockTransport(answer)


def test_the_simulated_users_go_through_every_module_and_the_report_gives_the_goals(tmp_path) -> None:
    tool = load_tool()
    asked: list[str] = []
    tool.TRANSPORT = server(asked)
    tool.STATUS_SECONDS = 0.05
    tool.RECONNECT_SECONDS = 0.05
    tool.OBSERVE_SECONDS = 0.05
    # Every user in turn: each starts in another module.
    modules = iter(['scoring', 'nq', 'network_insights', 'ppt_designer', 'reporting', 'administration'] * 3)
    tool._choose_module = lambda: next(modules)
    report = tmp_path / 'results' / 'run.md'
    args = tool.parse_arguments(['--base-url', 'http://copy', '--users', '6', '--ramp', '0.005', '--hold', '0.03',
                                 '--password', 'x', '--think-min', '0.01', '--think-max', '0.02', '--admin-user', 'ltadmin',
                                 '--admin-password', 'y', '--report', str(report)])
    assert asyncio.run(tool.main(args)) == 0
    for request in ('GET /api/scoring/saved-scorings/7', 'GET /api/non-qualified-calls/state',
                    'GET /api/non-qualified-calls/calls/k-1', 'POST /api/network-insights/filter-options',
                    'GET /api/ppt-designer', 'GET /api/reporting/state', 'GET /api/app-logs',
                    'GET /api/server-status', 'GET /api/background-tasks/stream'):
        assert any(item.startswith(request) for item in asked), request
    text = report.read_text(encoding='utf-8')
    assert '6 signed in' in text and '## Goals' in text and 'p95 of the requests under 0.5 s' in text
    # The errors of the server are counted and listed; the figures it measured come from Super Admin › Alarms.
    assert '`POST /api/non-qualified-calls/rates: HTTP 500`' in text
    assert 'CPU up to 40.0%' in text and '0.5 s at most | met' in text
    samples = json.loads(report.with_suffix('.json').read_text(encoding='utf-8'))
    assert samples and {'route', 'status', 'ms', 'at'} <= set(samples[0])
    # (The report lists only the slowest requests: each is counted by its route, not by its address.)
    assert 'GET /api/scoring/saved-scorings/{id}' in {sample['route'] for sample in samples}


def test_the_report_tells_a_goal_not_met() -> None:
    tool = load_tool()
    results = tool.Results()
    for index in range(100):
        results.add('GET /slow', 200, 2000.0 if index >= 90 else 100.0)
    for sample in results.samples:
        sample.at = 10.0
    args = tool.parse_arguments(['--base-url', 'http://copy', '--password', 'x', '--users', '1'])
    text = tool.report(results, args, 0.0, 5.0, 65.0, None)
    assert '| p95 of the requests under 0.5 s | 2.00 s | **not met** |' in text
    assert '| Errors under 2% | 0.0% (0) | met |' in text


def test_a_server_too_busy_to_answer_its_administrator_never_loses_the_report(tmp_path) -> None:
    tool = load_tool()

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == '/login' and request.content and b'ltadmin' in request.content:
            raise httpx.ReadTimeout('busy', request=request)
        if request.url.path == '/login':
            return httpx.Response(303, headers={'location': '/workspace'})
        return httpx.Response(200, json={})
    tool.TRANSPORT = httpx.MockTransport(answer)
    tool.STATUS_SECONDS = tool.RECONNECT_SECONDS = tool.OBSERVE_SECONDS = 0.05
    report = tmp_path / 'run.md'
    args = tool.parse_arguments(['--base-url', 'http://copy', '--users', '2', '--ramp', '0.002', '--hold', '0.01',
                                 '--password', 'x', '--think-min', '0.01', '--think-max', '0.02', '--admin-user', 'ltadmin',
                                 '--admin-password', 'y', '--report', str(report)])
    assert asyncio.run(tool.main(args)) == 0
    assert '## Goals' in report.read_text(encoding='utf-8')



def test_the_capacity_is_the_most_users_of_a_minute_within_the_goals():
    """Ticket #244: minute by minute of a ramp, the users working and the times of the requests started then."""
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location('capacity', Path(__file__).resolve().parents[2] / 'tools' / 'loadtest' / 'capacity.py')
    capacity = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(capacity)
    samples = []
    for minute, ms in enumerate((100, 200, 400, 900, 300)):
        for second in range(0, 60, 2):
            samples.append({'route': 'GET /scoring', 'status': 200, 'ms': ms, 'at': 1000 + minute * 60 + second + ms / 1000})
    rows = capacity.minutes(samples, 100, 5)
    assert [row['users'] for row in rows] == [20, 40, 60, 80, 100]
    assert [row['met'] for row in rows] == [True, True, True, False, True]
    # The minute after one that failed does not count: the capacity is the last before it.
    assert capacity.capacity(rows, warm_up=0) == 60
    # The first minutes, while the caches fill, do not count.
    rows[0]['met'] = False
    assert capacity.capacity(rows, warm_up=0) == 0 and capacity.capacity(rows, warm_up=1) == 60
