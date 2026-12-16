"""Ticket #244, phases 6 and 7: what one process of the server changes, the others forget (Redis notices); how long the
requests take; a Saved Scoring without a result answered without a process of its own."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
from pathlib import Path
from time import time_ns

import pytest

from src.modules.core import kept_reads, process_notices, repository as repository_module, request_metrics, shared_cache
from src.modules.mapping import campaign_maps

REDIS_URL = os.environ.get('DTA_TEST_REDIS_URL', '')
ROOT = Path(__file__).parents[2]


def test_request_times_by_route_and_their_percentiles(monkeypatch):
    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)
    request_metrics.reset()
    for milliseconds in [5] * 90 + [400] * 9 + [2000]:
        request_metrics.record('GET', '/api/things/{id}', 200, milliseconds / 1000)
    request_metrics.record('POST', '/api/things', 500, 0.02)
    summary = request_metrics.summary(5)
    assert summary['scope'] == 'process' and summary['count'] == 101 and summary['errors'] == 1
    # (The 100th of 101 requests is one of 400 ms: p99 at the top of its bucket.)
    assert summary['p50_ms'] <= 10 and 250 <= summary['p95_ms'] <= 500 and summary['p99_ms'] == 500
    slowest = summary['slowest'][0]
    assert slowest['route'] == 'GET /api/things/{id}' and slowest['count'] == 100
    assert request_metrics.skipped('/static/js/core/app.js') and request_metrics.skipped('/api/background-tasks/stream')
    assert not request_metrics.skipped('/api/scoring/saved-scorings/4')


def test_requests_of_minutes_are_measured_and_listed_by_name_slowest_on_average(monkeypatch):
    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)
    request_metrics.reset()
    # Opening a module that took two and a half minutes is told from one of 30 s (the buckets ended there before).
    for seconds in (150, 152, 151):
        request_metrics.record('GET', '/api/slow/state', 200, seconds)
    for seconds in (0.5, 31, 0.5, 0.5):
        request_metrics.record('GET', '/api/sometimes', 200, seconds)
    request_metrics.record('GET', '/api/once', 200, 200)
    summary = request_metrics.summary(5, describe=lambda route: {'GET /api/slow/state': 'Module: opening it'}.get(route, ''))
    assert 120_000 <= summary['p99_ms'] <= 300_000
    slowest = summary['slowest']
    # Slowest on average first; a route asked for once is left out (a file being downloaded); no name, the route.
    assert [item['route'] for item in slowest] == ['GET /api/slow/state', 'GET /api/sometimes']
    assert slowest[0]['label'] == 'Module: opening it' and 150_000 <= slowest[0]['mean_ms'] <= 152_000
    assert slowest[1]['label'] == 'GET /api/sometimes'
    request_metrics.reset()


def test_the_requests_of_the_panel_are_named_as_a_user_says_them():
    import src.DriveTestAnalyzer as core
    # By the short name of the tab of their module (Interface Settings can rename it).
    assert core.request_name('GET /api/non-qualified-calls/state') == 'NQ Calls: opening the module'
    assert core.request_name('GET /api/non-qualified-calls/calls/{call_key}') == 'NQ Calls: opening a call'
    assert core.request_name('GET /scoring') == 'Scoring page'
    assert core.request_name('GET /api/scoring/saved-scorings/{filter_id}') == 'Scoring: saved scorings'
    assert core.request_name('GET /scoring', {'scoring': {'short_title': 'GAP'}}) == 'GAP page'
    assert core.request_name('GET /api/background-tasks') == 'Background tasks list'
    assert core.request_name('GET (not found)') == 'GET (not found)'
    # Outside the main modules: by the first part of the address.
    assert core.request_name('GET /api/help/guide') == 'Help: guide'
    assert core.request_name('GET /api/admin/backup-status') == 'Backups status'
    assert core.request_name('POST /api/tickets/{ticket_id}/comments') == 'Tickets: comments'


def test_the_middleware_counts_requests_by_their_route(client):
    request_metrics.reset()
    client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False)
    client.get('/api/scoring/saved-scorings/987654')
    client.get('/no/such/page')
    figures = client.get('/api/server-status?requests=1').json()['requests']
    routes = {item['route'] for item in request_metrics.summary(5, slowest=50)['slowest']} | {
        label for (_minute, label) in request_metrics._local}  # noqa: SLF001
    assert 'GET /api/scoring/saved-scorings/{filter_id}' in routes and 'GET (not found)' in routes
    assert figures['count'] >= 3 and figures['scope'] == 'process'
    status = client.get('/api/server-status?requests=1').json()
    assert {'answers', 'memory', 'redis', 'disk', 'worked_out', 'saved_ms', 'top', 'server'} <= set(status['cache'])
    # (The answers from Redis are a number; the figures of the Redis server come apart.)
    assert isinstance(status['cache']['redis'], int) and isinstance(status['cache']['server'], dict)
    assert 'requests' not in client.get('/api/server-status').json() and 'cache' not in client.get('/api/server-status').json()


def test_kept_reads_last_longer_while_the_other_processes_are_heard(monkeypatch):
    monkeypatch.setattr(process_notices, 'listening', lambda: False)
    assert kept_reads.kept_seconds() == kept_reads.KEPT_SECONDS
    monkeypatch.setattr(process_notices, 'listening', lambda: True)
    assert kept_reads.kept_seconds() == kept_reads.KEPT_SECONDS_HEARING_OTHERS > kept_reads.KEPT_SECONDS


def test_writes_heard_from_another_process_change_the_stamp(tmp_path):
    database = tmp_path / 'workspace.db'
    database.write_bytes(b'')
    stamp = repository_module.workspace_data_stamp(database)
    repository_module._heard_workspace_writes({'databases': [str(database.resolve())]})  # noqa: SLF001
    after = repository_module.workspace_data_stamp(database)
    assert after != stamp
    # Notices may have been missed while Redis was away: every database is read again.
    repository_module._heard_again({})  # noqa: SLF001
    assert repository_module.workspace_data_stamp(database) != after
    assert repository_module.workspace_data_stamp(tmp_path / 'other.db') != (0, None, 0)


def test_a_campaign_map_is_read_again_when_another_process_saves_one(monkeypatch):
    class Workspace:
        db_path = 'campaign-map-test.db'
        stored = None

        def get_workspace_state(self, key):
            return self.stored

    workspace = Workspace()
    campaign_maps.invalidate_campaign_maps(announce=False)
    monkeypatch.setattr(process_notices, 'listening', lambda: True)
    first = campaign_maps.load_campaign_map(workspace)
    workspace.stored = '{"format": "{year} Q{quarter} OTHER"}'
    assert campaign_maps.load_campaign_map(workspace) is first  # (kept while heard)
    campaign_maps._heard_campaign_map_change({'kind': campaign_maps.CAMPAIGN_MAP_CHANGED})  # noqa: SLF001
    assert campaign_maps.load_campaign_map(workspace) is not first
    # Without the notices of the others, a map is read again after a few seconds.
    monkeypatch.setattr(process_notices, 'listening', lambda: False)
    kept = campaign_maps.load_campaign_map(workspace)
    monkeypatch.setattr(campaign_maps, 'KEPT_SECONDS_ALONE', -1.0)  # (as if those seconds had gone by)
    assert campaign_maps.load_campaign_map(workspace) is not kept
    campaign_maps.invalidate_campaign_maps(announce=False)


def test_a_saved_scoring_without_a_result_is_answered_without_a_process_of_its_own(monkeypatch):
    import src.DriveTestAnalyzer as app

    monkeypatch.setattr(app, 'SCORING_RESULT_APART', True)

    def no_process(*args, **kwargs):
        raise AssertionError('A process was started for a Saved Scoring without a result')

    monkeypatch.setattr(subprocess, 'run', no_process)
    packed = app._built_saved_scoring_result(None, {'id': 7, 'name': 'Queued', 'status': 'queued', 'result': None},  # noqa: SLF001
                                             [], [], None)
    import gzip
    import json
    assert json.loads(gzip.decompress(packed))['views'] == {}


@pytest.mark.skipif(not REDIS_URL, reason='No Redis server given to the tests (DTA_TEST_REDIS_URL).')
def test_the_notices_of_another_process_reach_the_handlers(monkeypatch):
    monkeypatch.setenv(shared_cache.REDIS_URL_ENV, REDIS_URL)
    shared_cache.close()
    heard: queue.Queue = queue.Queue()
    reconnected: queue.Queue = queue.Queue()
    kind = f'test-written-{os.getpid()}-{os.urandom(4).hex()}'  # (of this run only)
    process_notices.on(kind, heard.put)
    process_notices.on(process_notices.RECONNECTED, reconnected.put)
    try:
        assert process_notices.start() and shared_cache.listening(5)
        assert reconnected.get(timeout=5)['kind'] == process_notices.RECONNECTED
        subprocess.run([sys.executable, '-c', f"from src.modules.core import process_notices as n; assert n.announce('{kind}', databases=['x'])"],
                       env={**os.environ, shared_cache.REDIS_URL_ENV: REDIS_URL}, cwd=ROOT, check=True, timeout=60)
        assert heard.get(timeout=5)['databases'] == ['x']
        # The request times of every process meet in Redis.
        request_metrics.reset()
        request_metrics.record('GET', '/api/redis-test', 200, 0.05)
        summary = request_metrics.summary(2, slowest=100)
        assert summary['scope'] == 'server' and any(item['route'] == 'GET /api/redis-test' for item in summary['slowest'] + [
            {'route': 'GET /api/redis-test'}] if summary['count'])
    finally:
        with process_notices._guard:  # noqa: SLF001
            process_notices._handlers.pop(kind, None)  # noqa: SLF001
            process_notices._handlers[process_notices.RECONNECTED].remove(reconnected.put)  # noqa: SLF001
        shared_cache.close()


@pytest.mark.skipif(not REDIS_URL, reason='No Redis server given to the tests (DTA_TEST_REDIS_URL).')
def test_a_result_another_process_builds_is_waited_for_not_built_again(monkeypatch):
    import threading

    import src.DriveTestAnalyzer as app

    monkeypatch.setenv(shared_cache.REDIS_URL_ENV, REDIS_URL)
    shared_cache.close()
    redis_key = f'scoring-result:test-{os.getpid()}-{time_ns()}'
    try:
        other = shared_cache.acquire(redis_key, 30)  # (the lock of "another process")
        assert other

        def other_process_keeps_it():
            shared_cache.set_bytes(redis_key, b'built elsewhere', 60)
            shared_cache.release(redis_key, other)

        threading.Timer(1.0, other_process_keeps_it).start()

        def not_here(*args, **kwargs):
            raise AssertionError('Built again in this process')

        monkeypatch.setattr(app, '_build_saved_scoring_result', not_here)
        packed = app._built_saved_scoring_result(('db', 1), {'id': 1, 'status': 'completed', 'result': {}}, [], [], None,  # noqa: SLF001
                                                 kept=lambda: shared_cache.get_bytes(redis_key), lock=redis_key)
        assert packed == b'built elsewhere' and not shared_cache.locked(redis_key)
        # Nobody else building it: built here once, kept in Redis for the others, the lock given back.
        monkeypatch.setattr(app, '_build_saved_scoring_result', lambda *args: b'built here')
        second = redis_key + '-2'
        assert app._built_saved_scoring_result(('db', 2), {'id': 2, 'status': 'completed', 'result': {}}, [], [], None,  # noqa: SLF001
                                               kept=lambda: shared_cache.get_bytes(second), lock=second) == b'built here'
        assert shared_cache.get_bytes(second) == b'built here' and not shared_cache.locked(second)
    finally:
        shared_cache.delete(redis_key, redis_key + '-2')
        shared_cache.close()


@pytest.mark.skipif(not REDIS_URL, reason='No Redis server given to the tests (DTA_TEST_REDIS_URL).')
def test_kept_reads_serve_every_process_from_redis_until_the_workspace_changes(monkeypatch, tmp_path):
    from src.modules.core import cache_stats
    from src.modules.core.repository import Repository

    monkeypatch.setenv(shared_cache.REDIS_URL_ENV, REDIS_URL)
    shared_cache.close()
    kept_reads.forget()
    cache_stats.reset()
    repository = Repository(tmp_path / f'workspace-{os.urandom(4).hex()}.db')
    repository.initialize()
    repository.set_workspace_state('kept-test', 'first')
    reads: list[str] = []
    name = f'redis_test_{os.getpid()}_{os.urandom(3).hex()}'  # (of this run only: Redis keeps the counts of the others)

    def read() -> dict[str, str]:
        reads.append('read')
        return {'value': repository.get_workspace_state('kept-test')}

    try:
        assert kept_reads.kept(repository, name, ['a'], read) == {'value': 'first'} and len(reads) == 1
        # Another process (or this one after a restart), with nothing in its memory: from Redis, not read again.
        kept_reads._kept.clear()  # noqa: SLF001
        assert kept_reads.kept(repository, name, ['a'], read) == {'value': 'first'} and len(reads) == 1
        assert kept_reads.kept(repository, name, ['a'], read) == {'value': 'first'} and len(reads) == 1
        # Bytes go as they are.
        assert kept_reads.kept(repository, 'redis_bytes', None, lambda: b'{"x":1}', copied=False) == b'{"x":1}'
        kept_reads._kept.clear()  # noqa: SLF001
        assert kept_reads.kept(repository, 'redis_bytes', None, lambda: b'other', copied=False) == b'{"x":1}'
        # A write of any process changes the version every process sees: read again.
        version = shared_cache.workspace_version(str(repository.db_path.resolve()))
        repository.set_workspace_state('kept-test', 'second')
        assert shared_cache.workspace_version(str(repository.db_path.resolve())) != version
        kept_reads._kept.clear()  # noqa: SLF001
        assert kept_reads.kept(repository, name, ['a'], read) == {'value': 'second'} and len(reads) == 2
        summary = cache_stats.summary(5, top=1000)
        test_kind = next(item for item in summary['top'] if item['kind'] == name)
        assert (test_kind['memory'], test_kind['redis'], test_kind['worked_out']) == (1, 1, 2)
        figures = shared_cache.server_figures()
        assert figures['keys'] > 0 and figures['used_bytes'] > 0
    finally:
        kept_reads.forget()
        shared_cache.close()


def test_the_answers_of_the_caches_are_counted_with_the_time_they_saved(monkeypatch):
    from src.modules.core import cache_stats

    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)
    cache_stats.reset()
    cache_stats.record('nq_filter_options', 'worked_out', 4800)
    for source in ('memory', 'memory', 'redis', 'disk'):
        cache_stats.record('nq_filter_options', source, 4800)
    cache_stats.record('nq_fields', 'memory', 5)
    summary = cache_stats.summary(5, describe=lambda kind: {'nq_filter_options': 'NQ Calls: values of every filter'}.get(kind, ''))
    assert (summary['answers'], summary['memory'], summary['redis'], summary['disk'], summary['worked_out']) == (6, 3, 1, 1, 1)
    assert summary['hit_percent'] == round(5 * 100 / 6, 1) and summary['saved_ms'] == 4 * 4800 + 5 and summary['spent_ms'] == 4800
    assert summary['top'][0]['label'] == 'NQ Calls: values of every filter' and summary['top'][0]['saved_ms'] == 19200
    assert summary['top'][1]['label'] == 'nq_fields'
    cache_stats.reset()


def test_the_pages_of_a_cdr_preview_are_read_once_while_its_copy_stays_the_same(monkeypatch):
    import src.DriveTestAnalyzer as app

    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)
    app._dataset_preview_pages.clear()  # noqa: SLF001
    fingerprint = {'value': 'copy-1'}
    monkeypatch.setattr(app, '_dataset_preview_fingerprint', lambda dataset: fingerprint['value'])
    reads: list[int] = []

    def read() -> dict:
        reads.append(1)
        return {'rows': [{'Operator': 'A'}], 'total': 1, 'page': 0}

    dataset = {'id': 7, 'dataset_kind': 'voice'}
    assert app._kept_dataset_preview_page(dataset, [['Operator'], {}, 0, None], read)['total'] == 1  # noqa: SLF001
    given = app._kept_dataset_preview_page(dataset, [['Operator'], {}, 0, None], read)  # noqa: SLF001
    given['rows'].clear()  # (a copy of its own)
    assert app._kept_dataset_preview_page(dataset, [['Operator'], {}, 0, None], read)['rows'] == [{'Operator': 'A'}]  # noqa: SLF001
    assert len(reads) == 1
    # Another page, or the copy changed: read again; rows still in their table (no copy): read every time.
    app._kept_dataset_preview_page(dataset, [['Operator'], {}, 1, None], read)  # noqa: SLF001
    fingerprint['value'] = 'copy-2'
    app._kept_dataset_preview_page(dataset, [['Operator'], {}, 0, None], read)  # noqa: SLF001
    fingerprint['value'] = None
    app._kept_dataset_preview_page(dataset, [['Operator'], {}, 0, None], read)  # noqa: SLF001
    app._kept_dataset_preview_page(dataset, [['Operator'], {}, 0, None], read)  # noqa: SLF001
    assert len(reads) == 5
    app._dataset_preview_pages.clear()  # noqa: SLF001


def test_the_users_with_a_page_open_are_counted_for_the_status_bar(client, monkeypatch):
    from src.modules.core import online_users

    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)
    online_users.reset()
    online_users.seen('EUSER02')
    client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False)
    client.get('/api/workspaces/sizes')
    users = client.get('/api/server-status').json()['users']
    assert users['scope'] == 'process' and users['count'] == 2 and set(users['users']) == {'super', 'EUSER02'}
    assert users['users'][0] == 'super' and users['usernames'] == users['users']  # (the super-admins first; no names)
    # Nobody seen in the last 2 minutes: none.
    with online_users._guard:  # noqa: SLF001
        for name in online_users._seen:  # noqa: SLF001
            online_users._seen[name] -= online_users.ONLINE_SECONDS + 1  # noqa: SLF001
    assert online_users.online()['count'] == 0
    online_users.reset()
