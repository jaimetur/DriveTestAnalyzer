"""Phase 7 of the high-concurrency architecture (ticket #244): one process of the server leads (its schedules, idle
work, what a start recovers), another takes over when it stops, and the background tasks of every process are seen
and stopped from any of them."""
from __future__ import annotations

import json
from types import SimpleNamespace

import src.DriveTestAnalyzer as core
from src.modules.core import app_database, leadership, shared_cache, shared_tasks


class FakeLockServer:
    """A PostgreSQL that holds one advisory lock: the first connection to ask takes it until it closes."""

    def __init__(self):
        self.holder = None

    def connect(self, *_args, **_kwargs):
        server = self

        class Connection:
            closed = False

            def execute(self, statement, parameters=None):
                if self.closed:
                    raise OSError('connection lost')
                if 'pg_try_advisory_lock' in statement:
                    if server.holder in (None, self):
                        server.holder = self
                        return SimpleNamespace(fetchone=lambda: (True,))
                    return SimpleNamespace(fetchone=lambda: (False,))
                return SimpleNamespace(fetchone=lambda: (1,))

            def close(self):
                self.closed = True
                if server.holder is self:
                    server.holder = None
        return Connection()


def reset_leadership(monkeypatch):
    monkeypatch.setattr(leadership, '_connection', None)
    monkeypatch.setattr(leadership, '_leader', False)
    monkeypatch.setattr(leadership, '_listeners', [])


def test_without_postgresql_the_one_process_leads_unless_told_never_to(monkeypatch):
    monkeypatch.setattr(app_database, 'configured', lambda: False)
    assert leadership.is_leader()
    monkeypatch.setenv('DTA_LEADER', '0')
    assert not leadership.is_leader()


def test_one_process_takes_the_lead_and_another_takes_over_when_it_stops(monkeypatch):
    import psycopg
    server = FakeLockServer()
    monkeypatch.setattr(psycopg, 'connect', server.connect)
    monkeypatch.setattr(app_database, 'configured', lambda: True)
    monkeypatch.setattr(app_database, '_conninfo', lambda: 'postgresql://fake')
    reset_leadership(monkeypatch)
    changes = []
    leadership.on_change(changes.append)
    leadership._try_once()
    assert leadership.is_leader() and changes == [True]
    first = leadership._connection
    # Another process (its own connection) does not take it while the first holds it.
    monkeypatch.setattr(leadership, '_connection', None)
    monkeypatch.setattr(leadership, '_leader', False)
    leadership._try_once()
    assert not leadership.is_leader()
    second = leadership._connection
    # The first process ends (its connection closes): the second takes the lead at its next try.
    first.close()
    leadership._try_once()
    assert leadership.is_leader() and leadership._connection is second
    # Its own connection drops: it stops leading at once.
    second.close()
    monkeypatch.setattr(psycopg, 'connect', lambda *_a, **_k: (_ for _ in ()).throw(OSError('down')))
    try:
        leadership._try_once()
    except OSError:
        pass
    assert not leadership.is_leader() and changes[-1] is False


def test_the_schedules_run_only_in_the_leader(client, monkeypatch):
    assert core.SCHEDULER_THREADS, 'the only process of the tests leads'
    core._leadership_changed(False)
    assert core.SCHEDULER_THREADS == []
    core._leadership_changed(True)
    assert sorted(thread.name for thread in core.SCHEDULER_THREADS) == [
        'nq-email-summaries', 'radiologs-rca', 'recurring-backup-scheduler', 'reporting-jobs-scheduler', 'server-alarms']
    assert all(thread.is_alive() for thread in core.SCHEDULER_THREADS)


class FakeRedis:
    def __init__(self):
        self.hashes = {}

    def pipeline(self, transaction=False):
        redis, calls = self, []

        class Pipeline:
            def hset(self, key, field, value):
                calls.append(lambda: redis.hset(key, field, value))

            def expire(self, *_args):
                calls.append(lambda: None)

            def execute(self):
                return [call() for call in calls]
        return Pipeline()

    def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value

    def hdel(self, key, field):
        self.hashes.get(key, {}).pop(field, None)

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))


def test_the_tasks_of_every_process_are_seen_once_and_stopped_where_they_run(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(shared_cache, 'available', lambda: True)
    monkeypatch.setattr(shared_cache, 'client', lambda: redis)
    announced = []
    monkeypatch.setattr(shared_tasks.process_notices, 'announce', lambda kind, **fields: announced.append((kind, fields)) or True)
    # Another process runs an export and sees the Saved Scoring every process sees.
    monkeypatch.setattr(shared_cache, 'origin', lambda: 'other-process')
    shared_tasks.publish('ws', [{'id': 'export:1', 'stop_task_id': 'export:1'}, {'id': 'saved-scoring:7'}])
    monkeypatch.setattr(shared_cache, 'origin', lambda: 'this-process')
    own = [{'id': 'saved-scoring:7'}, {'id': 'transfer:3'}]
    shared_tasks.publish('ws', own)
    assert [task['id'] for task in shared_tasks.merged('ws', own)] == ['saved-scoring:7', 'transfer:3', 'export:1']
    assert shared_tasks.run_elsewhere('ws', 'export:1') and not shared_tasks.run_elsewhere('ws', 'transfer:3')
    assert shared_tasks.ask_to_stop('ws', 'export:1', 'ana', 'admin')
    assert announced == [(shared_tasks.STOP_REQUESTED, {'workspace_id': 'ws', 'task_id': 'export:1', 'username': 'ana', 'role': 'admin'})]
    # A process not heard of for a while is no longer shown; one with no tasks left removes them.
    stale = json.loads(redis.hashes[shared_cache.KEY_PREFIX + 'tasks:ws']['other-process'])
    stale['at'] -= shared_tasks.STALE_SECONDS + 1
    redis.hashes[shared_cache.KEY_PREFIX + 'tasks:ws']['other-process'] = json.dumps(stale)
    assert shared_tasks.others('ws') == {}
    shared_tasks.publish('ws', [])
    assert 'this-process' not in redis.hashes[shared_cache.KEY_PREFIX + 'tasks:ws']


def test_one_process_at_a_time_prepares_a_workspace_for_the_first_time():
    """Several replicas starting at once upgrade the database of a workspace one after another (PostgreSQL)."""
    import os
    import threading
    import time
    import pytest
    url = os.environ.get('DTA_TEST_DATABASE_URL', '')
    if not url:
        pytest.skip('No PostgreSQL server given to the tests (DTA_TEST_DATABASE_URL).')
    os.environ[app_database.DATABASE_URL_ENV] = url
    try:
        inside, overlaps = [], []

        def prepare():
            with leadership.exclusive('prepare:/test/workspace.db'):
                if inside:
                    overlaps.append(True)
                inside.append(True)
                time.sleep(0.2)
                inside.pop()
        threads = [threading.Thread(target=prepare) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not overlaps
    finally:
        os.environ.pop(app_database.DATABASE_URL_ENV, None)


def test_a_cdr_another_process_is_processing_is_never_processed_here_too(tmp_path, monkeypatch):
    from src.modules.core import leases
    from src.modules.core.repository import Repository
    repository = Repository(tmp_path / 'workspace.db')
    held_elsewhere = set()

    def acquire(key, ttl):
        return None if key in held_elsewhere else f'here:{key}'
    monkeypatch.setattr(shared_cache, 'acquire', acquire)
    monkeypatch.setattr(shared_cache, 'release', lambda key, token: None)
    key = core._dataset_stop_key(5, repository)
    held_elsewhere.add('lease:' + core._dataset_lease(key))
    assert not core._register_dataset_processing(5, repository)
    held_elsewhere.clear()
    assert core._register_dataset_processing(5, repository)
    assert 'dataset:' + str(key[0]) + ':5' in leases.held()
    # (Twice in this process: no.)
    assert not core._register_dataset_processing(5, repository)
    core._unregister_dataset_processing(5, repository)
    # (Work another test left in the background may hold its own.)
    assert not [name for name in leases.held() if str(tmp_path) in name]


def test_the_emptied_cdr_tables_another_process_changes_are_read_again(monkeypatch):
    from src.modules.cdr import cdr_store
    from src.modules.core import repository as repository_module
    forgotten = []
    monkeypatch.setattr(cdr_store, 'forget_shadow_sets', lambda database=None: forgotten.append(database))
    repository_module._heard_workspace_writes({'databases': ['/w.db'], 'tables': {'/w.db': ['saved_scorings']}})
    assert forgotten == []
    repository_module._heard_workspace_writes({'databases': ['/w.db'], 'tables': {'/w.db': ['cdr_store_shadows']}})
    repository_module._heard_workspace_writes({'databases': ['/w.db']})
    assert forgotten == ['/w.db', '/w.db']
    repository_module._heard_again({})
    assert forgotten[-1] is None


def test_the_sessions_a_process_ends_end_in_the_other_processes_at_once(monkeypatch):
    announced = []
    monkeypatch.setattr(core.process_notices, 'announce', lambda kind, **fields: announced.append((kind, fields)) or True)
    monkeypatch.setattr(core.repository, 'end_user_login_sessions', lambda *_args: None)
    for token, name in (('t-ana-1', 'ana'), ('t-ana-2', 'ana'), ('t-bea', 'bea')):
        core.SESSIONS[token] = core.SessionUser(username=name, role='user-editor')
    try:
        core.end_user_sessions('ana', keep_token='t-ana-2')
        assert 't-ana-1' not in core.SESSIONS and 't-ana-2' in core.SESSIONS
        kind, fields = announced[-1]
        assert kind == core.SESSIONS_ENDED and fields['username'] == 'ana'
        # Another process hears it: the sessions of the user end there too, but the one kept.
        core.SESSIONS['t-ana-3'] = core.SessionUser(username='ana', role='user-editor')
        core._heard_sessions_ended(fields)
        assert 't-ana-3' not in core.SESSIONS and 't-ana-2' in core.SESSIONS and 't-bea' in core.SESSIONS
    finally:
        for token in ('t-ana-1', 't-ana-2', 't-ana-3', 't-bea'):
            core.SESSIONS.pop(token, None)


# -- the stand-in of the control process --------------------------------------------------------------------------------

class LockServer:
    """The advisory locks of a PostgreSQL by name, with the connections that hold them."""

    def __init__(self):
        self.holders, self.connections = {}, []

    def connect(self, *_args, application_name='', **_kwargs):
        server = self

        class Connection:
            def __init__(self):
                self.closed, self.name, self.pid = False, application_name, len(server.connections) + 1
                server.connections.append(self)

            def execute(self, statement, parameters=None):
                if self.closed:
                    raise OSError('connection lost')
                result = [(1,)]
                if 'pg_locks' in statement:
                    holder = server.holders.get(parameters['name'])
                    result = [(holder.pid, holder.name)] if holder else []
                elif 'pg_terminate_backend' in statement:
                    next(item for item in server.connections if item.pid == parameters[0]).close()
                elif 'advisory_unlock' in statement:
                    server.holders.pop(parameters[0], None)
                elif 'advisory_lock' in statement:
                    free = server.holders.get(parameters[0]) in (None, self)
                    if free:
                        server.holders[parameters[0]] = self
                    result = [(free,)]
                return SimpleNamespace(fetchone=lambda: result[0], fetchall=lambda: result)

            def close(self):
                self.closed = True
                for name in [name for name, holder in server.holders.items() if holder is self]:
                    del server.holders[name]
        return Connection()


def standing_by(monkeypatch):
    """A stand-in, with a clock and a control process the test moves."""
    import psycopg
    server, state = LockServer(), {'now': 1000.0, 'answers': True}
    monkeypatch.setattr(psycopg, 'connect', server.connect)
    monkeypatch.setattr(app_database, 'configured', lambda: True)
    monkeypatch.setattr(app_database, '_conninfo', lambda: 'postgresql://fake')
    monkeypatch.setenv('DTA_LEADER', 'standby')
    reset_leadership(monkeypatch)
    monkeypatch.setattr(leadership, '_silent_since', None)
    monkeypatch.setattr(leadership, '_answers', 0)
    monkeypatch.setattr(leadership, '_control_answers', lambda: state['answers'])
    monkeypatch.setattr(leadership, 'time', SimpleNamespace(monotonic=lambda: state['now'], time=lambda: state['now']))
    control = server.connect()
    assert control.execute('SELECT pg_try_advisory_lock', (leadership.LOCK_NAME,)).fetchone()[0]
    return server, state, control


def test_the_stand_in_takes_the_lead_only_when_the_control_process_is_silent_long_enough(monkeypatch):
    server, state, control = standing_by(monkeypatch)
    leadership._stand_in_once()
    control.close()
    state['answers'] = False
    leadership._stand_in_once()
    # A deployment: back before the limit.
    state['now'] += leadership.TAKE_OVER_AFTER - 5
    leadership._stand_in_once()
    assert not leadership.is_leader()
    state['answers'] = True
    leadership._stand_in_once()
    state['answers'] = False
    state['now'] += 60
    leadership._stand_in_once()
    state['now'] += leadership.TAKE_OVER_AFTER - 1
    leadership._stand_in_once()
    assert not leadership.is_leader()
    state['now'] += 2
    leadership._stand_in_once()
    assert leadership.is_leader() and server.holders[leadership.LOCK_NAME].name == leadership.STANDBY_CONNECTION
    # It answers again: one answer may be a flicker, two are not.
    state['answers'] = True
    leadership._stand_in_once()
    assert leadership.is_leader()
    leadership._stand_in_once()
    assert not leadership.is_leader() and leadership.LOCK_NAME not in server.holders


def test_a_control_process_that_hangs_loses_the_lead_to_its_stand_in(monkeypatch):
    server, state, control = standing_by(monkeypatch)
    state['answers'] = False
    leadership._stand_in_once()
    state['now'] += leadership.TAKE_OVER_AFTER + 1
    leadership._stand_in_once()
    # (Its connection ends first, and the lock is taken at the next check: never both at once.)
    assert control.closed and not leadership.is_leader()
    leadership._stand_in_once()
    assert leadership.is_leader()


def test_the_stand_in_connects_again_after_postgresql_restarts(monkeypatch):
    server, state, control = standing_by(monkeypatch)
    state['answers'] = False
    leadership._stand_in_once()
    state['now'] += leadership.TAKE_OVER_AFTER + 1
    leadership._stand_in_once()
    leadership._connection.close()
    waits = iter((False, True))
    monkeypatch.setattr(leadership, '_stop', SimpleNamespace(is_set=lambda: False, wait=lambda _s: next(waits) and (_ for _ in ()).throw(StopIteration)))
    try:
        leadership._loop()
    except StopIteration:
        pass
    assert leadership.is_leader()


def test_a_control_process_that_starts_gets_the_lead_back_at_once(monkeypatch):
    server, state, control = standing_by(monkeypatch)
    control.close()
    state['answers'] = False
    leadership._stand_in_once()
    state['now'] += leadership.TAKE_OVER_AFTER + 1
    leadership._stand_in_once()
    assert leadership.is_leader()
    starting = server.connect()
    starting.execute('SELECT pg_advisory_lock', (leadership.CLAIM_NAME,))
    leadership._stand_in_once()
    assert not leadership.is_leader()
    assert starting.execute('SELECT pg_try_advisory_lock', (leadership.LOCK_NAME,)).fetchone()[0]


def test_the_load_balancer_finds_the_administration_in_the_process_that_leads(client, monkeypatch):
    assert client.get('/healthz/control').status_code == 200
    monkeypatch.setenv('DTA_LEADER', '0')
    assert client.get('/healthz/control').status_code == 503
    monkeypatch.setenv('DTA_LEADER', 'standby')
    assert client.get('/healthz').status_code == 200 and client.get('/healthz/control').status_code == 503
    monkeypatch.setattr(leadership, 'is_leader', lambda: True)
    assert client.get('/healthz/control').status_code == 200


def test_the_super_admins_are_told_at_once_that_the_control_process_is_down(client, monkeypatch):
    from src.modules.core import alarms
    with core.repository.global_connection() as conn:
        alarms.ensure_schema(conn)
        conn.execute('DELETE FROM server_alarms')
    assert core.server_alarm_figures()['stand_in'] is False
    down = alarms.check(core.repository, {'stand_in': True})
    assert [(event['key'], event['event'], event['send']) for event in down] == [('control', 'raised', True)]
    again = [event['event'] for _ in range(3) for event in alarms.check(core.repository, {'stand_in': False})]
    assert again == ['cleared']
