"""A worker process of the server: runs heavy background jobs outside the web interpreter (see task_processes).

It imports the application without its web routes, points at the databases of the server, then runs the jobs the
server sends on its task pipe, one at a time, answering on its event pipe: ``followup`` for each piece of work the job
leaves for the server to queue (a Points Lost Map, a GAP by Core Node, a recalculation), then ``done`` or ``error``.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sqlite3
import sys
import traceback
from pathlib import Path
from threading import Lock, Thread
from time import sleep
from typing import Any, Callable

if __name__ == '__main__':
    # The worker never serves requests: the application is imported without building its web routes.
    from fastapi import routing
    routing.APIRouter.add_api_route = lambda self, *args, **kwargs: None

import src.DriveTestAnalyzer as app_module
from src.dataset_worker import use_parent_databases
from src.modules.core.repository import Repository
from src.modules.core.task_processes import FILL_TASKS, json_value
from src.modules.scoring import saved_scorings

# Where the job running now records the work it leaves for the server (see _followup), and how events reach the server.
_current_followups: list[dict[str, Any]] | None = None
_send: Callable[[dict[str, Any]], None] = lambda _message: None


def _progress(*args: Any) -> None:
    """Tell the server how far the job running now is (the page shows it): what the job's own progress callback takes
    (``progress, message`` for most)."""
    _send({'event': 'progress', 'args': list(args)})


def _followup(kind: str, repository: Any, filter_id: int, **extra: Any) -> None:
    if _current_followups is not None:
        _current_followups.append({'kind': kind, 'db_path': str(Path(repository.db_path).resolve()),
                                   'filter_id': int(filter_id), **extra})


def _recalculation(repository: Any, filter_id: int) -> bool:
    _followup('recalculate', repository, filter_id)
    return True


def _prepare_worker() -> None:
    """What a job would queue in this process is sent to the server instead, which queues it with its own machinery
    (the state the pages show lives there)."""
    app_module.RUNNING_IN_TASK_WORKER = True
    app_module.job_times.count_elsewhere()
    saved_scorings.CORE_NODES_QUEUE = lambda repository, filter_id: _followup('core_nodes', repository, filter_id)
    saved_scorings.RECALCULATION_QUEUE = _recalculation
    from src.modules.scoring.scoring_result_worker import calculate_at_once
    saved_scorings.CALCULATE_AT_ONCE = calculate_at_once
    app_module._queue_saved_scoring_calculation = (
        lambda repository, filter_id, defer_points_loss=False: _followup('calculate', repository, filter_id,
                                                                         defer_points_loss=bool(defer_points_loss)))
    # (What the web process and the other workers change, this one forgets at once: Redis, phase 6.)
    app_module.listen_to_other_processes()


def _workspace_repository(payload: dict[str, Any]) -> Repository:
    database = Path(payload['db_path']).resolve()
    try:
        workspace = next((item for item in app_module.workspace_registry.list()
                          if item.database_path.resolve() == database), None)
    except sqlite3.Error:
        # (No workspace registry: the database alone is enough for the job.)
        workspace = None
    if workspace is not None:
        app_module.use_workspace_for_background_job(workspace)
    return Repository(database, global_db_path=app_module.repository.global_db_path,
                      workspace_registry_db_path=app_module.workspace_registry.registry_path)


# -- the jobs ---------------------------------------------------------------------------------------------------------

def _saved_scoring_calculate(payload: dict[str, Any]) -> Any:
    repository = _workspace_repository(payload)
    filter_id = int(payload['filter_id'])

    def submit_points_loss(_job: Callable[[], None]) -> None:
        # (Its map is drawn by the server, which shows it and lets it be stopped.)
        _followup('points_loss', repository, filter_id)
    saved_scoring = saved_scorings.calculate_saved_scoring(repository, filter_id, submit_points_loss, None,
                                                           bool(payload.get('defer_points_loss')))
    return {'status': (saved_scoring or {}).get('status')}


def _saved_scoring_keep_result(payload: dict[str, Any]) -> Any:
    app_module._keep_saved_scoring_result(_workspace_repository(payload), int(payload['filter_id']))
    return None


def _saved_scoring_core_nodes(payload: dict[str, Any]) -> Any:
    return bool(saved_scorings.refresh_core_nodes(_workspace_repository(payload), int(payload['filter_id'])))


def _route_calculate(payload: dict[str, Any]) -> Any:
    from src.modules.scoring.scoring_route_comparison import calculate_route
    return calculate_route(_workspace_repository(payload), payload['prepared'], _progress)


def _impact_calculate(payload: dict[str, Any]) -> Any:
    from src.modules.scoring.scoring_impact import calculate_impact
    return calculate_impact(_workspace_repository(payload), payload['prepared'], _progress)


def _nq_dta_rca(payload: dict[str, Any]) -> Any:
    from src.modules.nq.non_qualified_calls import refresh_dta_rca
    return refresh_dta_rca(_workspace_repository(payload), wait=False)


def _auto_field_values(payload: dict[str, Any]) -> Any:
    _workspace_repository(payload)
    app_module.auto_field_value_shares(tuple(app_module.load_workspace_calculated_dimensions()))
    return None


def _history_sync(payload: dict[str, Any]) -> Any:
    from src.modules.scoring.scoring_history import sync_history
    return sync_history(_workspace_repository(payload), _progress)


def _smart_orchestrator_enrich(payload: dict[str, Any]) -> Any:
    """Read Smart Orchestrator (a connection of the workspace, its password decrypted here, or Smart Orchestrator Exports
    uploaded) for the rows of a dataset of Smart Orchestrator Logs; asked to stop, this process is ended."""
    return app_module.make_smart_orchestrator_logs(
        _workspace_repository(payload), int(payload['dataset_id']), [int(value) for value in payload.get('cdr_ids') or []],
        str(payload.get('source') or ''), str(payload.get('username') or ''), lambda: False)


def _fill_task(module_name: str) -> Callable[[dict[str, Any]], Any]:
    def run(payload: dict[str, Any]) -> Any:
        module = importlib.import_module(module_name)
        return int(module.fill_dataset(_workspace_repository(payload), int(payload['dataset_id']), *(payload.get('args') or []),
                                       lambda: False))
    return run


def _materialization_job(payload: dict[str, Any]) -> str:
    """The job of a materialization, known here so that its stop markers stop it (see the server's _run_materialization)."""
    job = payload.get('job') or {}
    job_id = str(job.get('id') or '')
    with app_module.AUTO_CALCULATED_FIELD_JOBS_LOCK:
        app_module.AUTO_CALCULATED_FIELD_JOBS[job_id] = {
            'id': job_id, 'workspace_id': str(job.get('workspace_id') or ''), 'created_at': job.get('created_at') or 0,
            'status': 'processing'}
    return job_id


def _auto_fields_materialize(payload: dict[str, Any]) -> Any:
    from src.modules.cdr_analysis.cdr_reporting import parse_calculated_dimensions
    repository = _workspace_repository(payload)
    job_id = _materialization_job(payload)
    return app_module.materialize_workspace_auto_fields_incrementally(
        parse_calculated_dimensions(payload.get('previous')), parse_calculated_dimensions(payload.get('current')),
        dict(payload.get('renames') or {}), repository, payload.get('affected_sources') or [], progress_callback=_progress,
        stop_callback=lambda: app_module.ensure_auto_calculated_field_job_not_stopped(job_id))


def _auto_fields_combined_columns(payload: dict[str, Any]) -> Any:
    from src.modules.cdr_analysis.cdr_reporting import parse_calculated_dimensions
    repository = _workspace_repository(payload)
    job_id = _materialization_job(payload)
    return app_module.materialize_workspace_combined_columns(
        repository, parse_calculated_dimensions(payload.get('dimensions')), _progress,
        lambda: app_module.ensure_auto_calculated_field_job_not_stopped(job_id))


TASKS: dict[str, Callable[[dict[str, Any]], Any]] = {
    **{name: _fill_task(module_name) for name, module_name in FILL_TASKS.items()},
    'auto_fields.materialize': _auto_fields_materialize,
    'auto_fields.combined_columns': _auto_fields_combined_columns,
    'auto_fields.values': _auto_field_values,
    'nq.dta_rca': _nq_dta_rca,
    'scoring_history.sync': _history_sync,
    'saved_scoring.calculate': _saved_scoring_calculate,
    'saved_scoring.keep_result': _saved_scoring_keep_result,
    'saved_scoring.core_nodes': _saved_scoring_core_nodes,
    'scoring.route_comparison': _route_calculate,
    'scoring.methodology_impact': _impact_calculate,
    app_module.SMART_ORCHESTRATOR_ENRICH_TASK: _smart_orchestrator_enrich,
}


# -- the process ------------------------------------------------------------------------------------------------------

def main() -> None:
    global _current_followups, _send
    try:
        # Below the requests of the users, as the background threads of the server.
        os.nice(5)
    except OSError:
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument('--task-fd', type=int, required=True)
    parser.add_argument('--event-fd', type=int, required=True)
    parser.add_argument('--parent-pid', type=int)
    parser.add_argument('--global-db', type=Path)
    parser.add_argument('--workspace-registry-db', type=Path)
    args = parser.parse_args()
    use_parent_databases(args)
    if args.parent_pid is not None:
        def stop_with_parent() -> None:
            while True:
                if os.getppid() != args.parent_pid:
                    os._exit(74)
                sleep(0.5)

        Thread(target=stop_with_parent, name='task-worker-parent-watchdog', daemon=True).start()
    _prepare_worker()
    events = os.fdopen(args.event_fd, 'w', encoding='utf-8', buffering=1)
    sending = Lock()

    def send(message: dict[str, Any]) -> None:
        with sending:
            events.write(json.dumps(message, ensure_ascii=False, default=json_value) + '\n')
            events.flush()
    _send = send

    send({'event': 'ready', 'pid': os.getpid()})
    with os.fdopen(args.task_fd, 'r', encoding='utf-8') as tasks:
        for line in tasks:
            if not line.strip():
                continue
            message = json.loads(line)
            followups: list[dict[str, Any]] = []
            _current_followups = followups
            try:
                task = TASKS.get(str(message.get('task')))
                if task is None:
                    raise ValueError(f"Unknown background job {message.get('task')!r}.")
                result = task(dict(message.get('payload') or {}))
                for item in followups:
                    send({'event': 'followup', **item})
                send({'event': 'done', 'result': result})
            except BaseException as exc:  # noqa: BLE001 - the server is told and records it
                for item in followups:
                    send({'event': 'followup', **item})
                send({'event': 'error', 'error': str(exc) or type(exc).__name__, 'type': type(exc).__name__,
                      'traceback': ''.join(traceback.format_exception(exc))[-4000:]})
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
            finally:
                _current_followups = None
    sys.exit(0)


if __name__ == '__main__':
    main()
