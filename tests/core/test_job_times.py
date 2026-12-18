"""The background jobs in the response times (ticket #285): those a user launches are calculations or heavy work of that
user, those of the server are automatic, and the request that launches one is an interaction."""
import ast
from functools import partial
from pathlib import Path
from threading import Thread

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.DriveTestAnalyzer as core
from src.modules.core import alarms, job_times, request_metrics, workspace_context
from src.modules.core.background_scheduler import BackgroundTaskScheduler


@pytest.fixture(autouse=True)
def fresh_counts(monkeypatch):
    monkeypatch.setattr(job_times, '_counting', True)
    from src.modules.core import shared_cache
    monkeypatch.setattr(shared_cache, 'available', lambda: False)
    request_metrics.reset()
    yield
    request_metrics.reset()


@pytest.fixture
def scheduler():
    running = BackgroundTaskScheduler(max_workers=1, thread_name_prefix='test-job-times')
    yield running
    running.shutdown(wait=True)


def counted():
    """The labels counted so far and how many of each."""
    with request_metrics._guard:
        return {label: int(sum(counts[:-2])) for (_minute, label), counts in request_metrics._local.items()}


def figures():
    return request_metrics.summary(5, overrides='', type_goals={group: (1000,) for group in alarms.GROUPS})


def _run_export_job():
    return 'made'


def run_route():
    return 'compared'


def test_a_job_of_a_user_counts_as_work_of_its_type(scheduler):
    with job_times.launched_by('USER_A'):
        export, route = scheduler.submit(_run_export_job), scheduler.submit(run_route)
    assert (export.result(5), route.result(5)) == ('made', 'compared')
    scheduler.shutdown(wait=True)
    assert counted() == {'JOB /Export package': 1, 'JOB datasets-analysis/Route Comparison': 1}
    types = figures()['types']
    assert {name: stats['count'] for name, stats in types.items()} == {'interactive': 0, 'analytical': 1, 'heavy': 1}


def test_a_job_of_the_server_is_automatic(scheduler):
    scheduler.submit(_run_export_job).result(5)
    with job_times.launched_by('system'):
        scheduler.submit(_run_export_job).result(5)
    scheduler.shutdown(wait=True)
    found = figures()
    assert found['count'] == 0 and found['automatic'] == {'count': 2, 'errors': 0, 'jobs': 2}


def test_upkeep_is_of_the_server_whoever_made_it_needed(scheduler):
    def start_store_sync():
        def run():
            pass
        return run
    launcher, token = job_times.begin_request('USER_A')
    try:
        scheduler.submit(start_store_sync()).result(5)
    finally:
        job_times.end_request(token)
    scheduler.shutdown(wait=True)
    # (Nor does it make an interaction of the request that came across it.)
    assert counted() == {'(automatic) JOB workspace/columnar copy of the CDRs': 1} and not launcher.launched


def test_a_job_queued_by_another_one_is_of_the_same_user_and_what_runs_inside_is_part_of_it(scheduler):
    def _run_import_job():
        job_times.run(_run_export_job)
        return scheduler.submit(_run_export_job)
    with job_times.launched_by('USER_A'):
        scheduler.submit(_run_import_job).result(5).result(5)
    scheduler.shutdown(wait=True)
    assert counted() == {'JOB /Import package': 1, 'JOB /Export package': 1}


def test_a_failed_job_is_an_error(scheduler):
    def _run_import_job():
        raise ValueError('not a package')
    with job_times.launched_by('USER_A'):
        with pytest.raises(ValueError):
            scheduler.submit(_run_import_job).result(5)
    scheduler.shutdown(wait=True)
    assert figures()['errors'] == 1


def test_a_thread_of_its_own_and_the_time_it_waited_for_a_person(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(job_times.time, 'monotonic', lambda: now[0])

    def _run_transfer_job():
        now[0] += 3
        job_times.pause()
        now[0] += 1800
        job_times.resume()
        now[0] += 4
    with job_times.launched_by('USER_A'):
        bound = workspace_context.bind(job_times.bind(_run_transfer_job))
    thread = Thread(target=bound)
    thread.start()
    thread.join(5)
    (slow,) = request_metrics.slowest(5)
    assert (slow['route'], slow['ms'], slow['user']) == ('JOB /Sending a transfer', 7000, 'USER_A')


def test_a_worker_process_counts_nothing(monkeypatch):
    monkeypatch.setattr(job_times, '_counting', False)
    with job_times.launched_by('USER_A'):
        job_times.bind(_run_export_job)()
    job_times.count('radiologs_rca_cycle', 5, 'USER_A')
    assert counted() == {}


def test_the_request_that_launches_a_job_is_a_click(monkeypatch, scheduler):
    site = FastAPI()
    site.middleware('http')(core.measure_request_times)

    @site.post('/api/ppt-designer/{design_id}/export-ppt')
    def export(design_id: str):
        if design_id != 'now':
            scheduler.submit(_run_export_job).result(5)
        return {}
    monkeypatch.setitem(core.SESSIONS, 'a-session', core.SessionUser(username='USER_A', role='admin'))
    client = TestClient(site, cookies={core.SESSION_COOKIE: 'a-session'})
    client.post('/api/ppt-designer/one/export-ppt')
    client.post('/api/ppt-designer/now/export-ppt')
    # (Asked by the page by itself: neither the request nor its job is of the user.)
    client.post('/api/ppt-designer/one/export-ppt', headers={'x-background-refresh': '1'})
    scheduler.shutdown(wait=True)
    route = 'POST /api/ppt-designer/{design_id}/export-ppt'
    assert counted() == {f'(launched a job) {route}': 1, route: 1, 'JOB /Export package': 1,
                         f'(automatic) {route}': 1, '(automatic) JOB /Export package': 1}
    found = figures()
    assert {name: stats['count'] for name, stats in found['types'].items()} == {'interactive': 1, 'analytical': 0, 'heavy': 2}
    assert found['automatic'] == {'count': 2, 'errors': 0, 'jobs': 1}


def test_the_alarms_judge_the_answers_and_not_the_jobs():
    for _ in range(5):
        request_metrics.record(request_metrics.JOB, 'workspace/processing a dataset', 200, 900, username='USER_A')
    requests = request_metrics.summary(5, overrides='')
    assert requests['groups']['heavy']['count'] == 5 and requests['answers']['heavy']['count'] == 0
    assert alarms.RULES_BY_KEY['heavy_p95'].value({'requests': requests}) is None
    for _ in range(5):
        request_metrics.record('POST', '/api/scoring/export', 200, 90, username='USER_A')
    assert alarms.RULES_BY_KEY['heavy_p95'].value({'requests': request_metrics.summary(5, overrides='')}) > 60


def test_the_type_of_a_job_can_be_changed_and_its_name_is_read():
    route = 'JOB workspace/processing a dataset'
    assert request_metrics.category(route) == 'heavy'
    assert request_metrics.category(route, f'analytical {route}') == 'analytical'
    assert request_metrics.category('JOB scoring/Points Lost Map') == 'analytical'
    labels = {'ppt-designer': {'short_title': 'PPT Designer'}}
    assert core.request_name('JOB ppt-designer/generating a PPT', labels) == 'PPT Designer: generating a PPT'
    assert core.request_name('JOB /Backup') == 'Backup'
    assert core.request_name('(launched a job) POST /api/ppt-designer/{design_id}/export-ppt', labels).endswith(' (starting it)')


def test_every_job_has_a_name():
    """Every function given to a scheduler, a background task or a thread of a job is in JOBS."""
    source = {path: ast.parse(path.read_text(encoding='utf-8')) for path in Path(core.PROJECT_ROOT, 'src').rglob('*.py')}
    names = {path.stem for path in source} | {
        node.name for tree in source.values() for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    assert [key for key in job_times.JOBS if not all(part in names for part in key.split('.'))] == []
    known, unnamed = {key.rpartition('.')[2] for key in job_times.JOBS}, []

    def visit(node, inside, file):
        for child in ast.iter_child_nodes(node):
            here = [*inside, child.name] if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else inside
            if isinstance(child, ast.Call):
                called = getattr(child.func, 'attr', getattr(child.func, 'id', ''))
                at = {'submit_background_task': 0, '_submit_workspace_job': 1, 'bind': 0}.get(called)
                if called == 'bind' and ast.unparse(child.func) != 'job_times.bind':
                    at = None
                if at is not None and len(child.args) > at:
                    given = ast.unparse(child.args[at]).rpartition('.')[2]
                    # (What only passes on the job of another function: that one is in the table.)
                    passed_on = given in ('callback', 'calculate') or any(name.endswith(('_fill', '_queue_core_nodes')) for name in here)
                    if not passed_on and given not in known:
                        fake = lambda: None  # noqa: E731
                        fake.__module__, fake.__qualname__ = f'src.{file}', '.<locals>.'.join([*here, given])
                        if job_times.job_of(fake)[1] == job_times.OTHER:
                            unnamed.append(f'{file}:{child.lineno} {given}')
            visit(child, here, file)
    for path, tree in source.items():
        visit(tree, [], path.stem)
    assert unnamed == []


def test_the_name_of_a_job_is_found_through_what_wraps_it():
    from src.modules.scoring.saved_scorings import complete_saved_scoring_points_loss
    assert job_times.job_of(partial(complete_saved_scoring_points_loss, None, 1))[1] == 'Points Lost Map'
    assert job_times.job_of(job_times.bind(_run_export_job))[1] == 'Export package'
    assert job_times.job_of(lambda: None, job_times.CALCULATION) == ('', job_times.OTHER, job_times.CALCULATION)
