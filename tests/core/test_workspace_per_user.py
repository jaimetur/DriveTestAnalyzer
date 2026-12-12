"""Phase 7 of the high-concurrency architecture (ticket #244): each user has its own workspace open. Opening one changes
what that user works on, never what another user has open; the work a request queues works on the workspace of its
user; and the server keeps no single workspace for every request."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

import src.DriveTestAnalyzer as core
from src.modules.core import workspace_context

ROOT = Path(__file__).parents[2]


def login(client, username, password):
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303, response.text


PROBE = '/__test/per-user-probe'


@pytest.fixture(autouse=True)
def probe_route():
    """A route of the test that tells what its request works on."""
    @core.app.get(PROBE)
    def probe(user=Depends(core.current_user)):
        return {'workspace': core.active_workspace.id if core.active_workspace else None,
                'state': core.repository.get_workspace_state('per-user-probe'), 'database': str(core.settings.database_path)}
    yield
    core.app.router.routes = [route for route in core.app.router.routes if getattr(route, 'path', '') != PROBE]


def open_one(client) -> str:
    """The workspace the requests of the user of ``client`` work on."""
    return client.get(PROBE).json()['workspace']


def user_id(username: str) -> int:
    return next(int(row['id']) for row in core.repository.list_users() if row['username'] == username)


def second_client():
    return TestClient(core.app)


def test_each_user_keeps_the_workspace_it_opened(client):
    core.repository.create_user('ana244', 'ana12345', 'admin', first_name='Ana', last_name='User')
    login(client, 'super', 'super123')
    first = open_one(client)
    assert client.post('/workspace/create', data={'name': 'Second', 'cdr_type': 'netcheck'},
                       follow_redirects=False).status_code == 303
    second = next(item.id for item in core.workspace_registry.list() if item.name == 'Second')
    assert open_one(client) == second
    core.repository.set_user_workspace_access(user_id('ana244'), [first, second])

    other = second_client()
    login(other, 'ana244', 'ana12345')
    assert other.post('/workspace/select', data={'workspace_id': first}, follow_redirects=False).status_code == 303
    assert open_one(other) == first
    # The first user still works on the workspace it opened, and each request on that of its user.
    assert open_one(client) == second
    for _ in range(3):
        assert open_one(other) == first and open_one(client) == second
    # Opening another one changes it for that user only.
    assert client.post('/workspace/select', data={'workspace_id': first}, follow_redirects=False).status_code == 303
    assert other.post('/workspace/select', data={'workspace_id': second}, follow_redirects=False).status_code == 303
    assert open_one(client) == first and open_one(other) == second
    # Kept in the database of the application: another process (or a restart) finds it.
    workspace_context.forget()
    assert workspace_context.open_workspace_id(core.repository, 'ana244') == second
    assert workspace_context.open_workspace_id(core.repository, 'super') == first


def test_the_pages_and_their_data_are_those_of_the_workspace_of_the_user(client):
    login(client, 'super', 'super123')
    first = open_one(client)
    core.repository.set_workspace_state('per-user-probe', 'first')
    assert client.post('/workspace/create', data={'name': 'Probe', 'cdr_type': 'netcheck'},
                       follow_redirects=False).status_code == 303
    second = next(item.id for item in core.workspace_registry.list() if item.name == 'Probe')
    core.repository.set_workspace_state('per-user-probe', 'second')
    other = second_client()
    core.repository.create_user('bea244', 'bea12345', 'admin', first_name='Bea', last_name='User')
    core.repository.set_user_workspace_access(user_id('bea244'), [first, second])
    login(other, 'bea244', 'bea12345')
    other.post('/workspace/select', data={'workspace_id': first}, follow_redirects=False)
    seen = {name: each.get(PROBE).json() for name, each in (('super', client), ('bea', other))}
    assert seen['super']['state'] == 'second' and seen['super']['workspace'] == second
    assert seen['bea']['state'] == 'first' and seen['bea']['workspace'] == first
    assert seen['super']['database'] != seen['bea']['database']


def test_the_work_a_request_queues_works_on_the_workspace_of_its_user(tmp_path):
    from types import SimpleNamespace

    from src.modules.core.background_scheduler import BackgroundTaskScheduler
    scheduler = BackgroundTaskScheduler(max_workers=1)
    mine = SimpleNamespace(id='mine', database_path=tmp_path / 'mine.db', input_dir=tmp_path, output_dir=tmp_path,
                           export_dir=tmp_path, slides_templates_dir=tmp_path)
    try:
        with workspace_context.using(mine):
            future = scheduler.submit_ordered(lambda: (workspace_context.current().id, str(core.repository.db_path)),
                                              workspace_key='mine')
            bound = workspace_context.bind(lambda: workspace_context.current().id)
        assert future.result(timeout=10) == ('mine', str(tmp_path / 'mine.db'))
        assert bound() == 'mine'
        # Work queued with no user works on the workspace of the server.
        assert scheduler.submit_ordered(lambda: workspace_context.in_context()).result(timeout=10) is None
    finally:
        scheduler.shutdown(wait=True)


def test_the_server_keeps_no_single_workspace_for_every_request():
    """Guard: no request may go back to one workspace for the whole server (``global active_workspace``)."""
    source = (ROOT / 'src' / 'DriveTestAnalyzer.py').read_text(encoding='utf-8')
    assert not re.search(r'^\s*global\b[^\n]*\bactive_workspace\b', source, re.M)
    assert not re.search(r'^active_workspace\s*[:=]', source, re.M)
    assert 'active_workspace' not in vars(core)
    for path in (ROOT / 'src').rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        assert not re.search(r'\bcore\.active_workspace\s*=[^=]', text), path
        assert 'setattr(core, \'active_workspace\'' not in text, path


def test_the_tasks_are_worked_out_once_for_every_page_and_their_fingerprint_says_when_they_change(client):
    core.refresh_background_tasks_snapshot()
    first = core._TASKS_FINGERPRINT[0]
    core.refresh_background_tasks_snapshot()
    assert first and core._TASKS_FINGERPRINT[0] == first
    with core.WORKSPACE_LIFECYCLE_JOBS_LOCK:
        core.WORKSPACE_LIFECYCLE_JOBS['probe'] = {'id': 'probe', 'status': 'processing', 'operation': 'cache-clear'}
    try:
        core.refresh_background_tasks_snapshot()
        assert core._TASKS_FINGERPRINT[0] != first
    finally:
        with core.WORKSPACE_LIFECYCLE_JOBS_LOCK:
            core.WORKSPACE_LIFECYCLE_JOBS.pop('probe', None)


def test_each_request_finds_the_workspace_of_its_user_in_memory(client):
    login(client, 'super', 'super123')
    assert client.post('/workspace/create', data={'name': 'Memory', 'cdr_type': 'netcheck'}, follow_redirects=False).status_code == 303
    second = next(item.id for item in core.workspace_registry.list() if item.name == 'Memory')
    assert core.open_workspace_of('super').id == second
    known, workspace = core._open_workspace_in_memory('super')
    assert known and workspace.id == second
    workspace_context.forget('super')
    assert core._open_workspace_in_memory('super') == (False, None)


def test_a_workspace_another_process_closes_is_closed_for_the_users_here_until_it_opens_again(monkeypatch):
    announced = []
    monkeypatch.setattr(workspace_context, '_announce', lambda kind, **fields: announced.append((kind, fields)))
    monkeypatch.setattr(workspace_context, '_SERVER', [None])
    monkeypatch.setattr(workspace_context, '_SERVER_CLOSED', [None])
    from types import SimpleNamespace
    uk = SimpleNamespace(id='uk')
    workspace_context.set_server_workspace(uk)
    workspace_context.set_server_workspace(None)
    assert announced == [(workspace_context.SERVER_CLOSED, {'workspace_id': 'uk'})]
    workspace_context.set_server_workspace(uk)
    assert announced[-1] == (workspace_context.SERVER_REOPENED, {'workspace_id': 'uk'})
    # Heard by another process.
    workspace_context._heard_closed({'workspace_id': 'uk'})
    assert workspace_context.closed_by_server('uk')
    workspace_context._heard_reopened({'workspace_id': 'uk'})
    assert not workspace_context.closed_by_server('uk')
