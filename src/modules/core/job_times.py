"""The background jobs in the response times (ticket #285).

A job a user launches (a PPT, a scoring, a CDR processed, a backup...) counts, when it ends, as a request of its type
with the time it took working: **Calculations** or **Heavy work**. The request that launched it, which answers at once,
counts as an interaction. A job the server starts by itself (its schedules, what it prepares in advance, its upkeep) counts among
the automatic requests. The time a job waited in the queue is not in it: it has figures and alarms of its own.

Who launches what is known by the context: the middleware of the requests says the user (``begin_request``), the
schedulers and ``bind`` take it to the thread of the job, and a job queued by another one is of the same user. Without a
user it is the server's. ``JOBS`` names each job by the function that runs or queues it.

Worker processes count nothing (``count_elsewhere``): the process that waits for them counts the job, once.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
from typing import Any, Callable, Iterator

from src.modules.core import request_metrics, user_actions

HEAVY, CALCULATION = 'heavy', 'analytical'
# What only keeps the server ready (copies, indexes, values read ahead): of the server, also when the request or the job of
# a user made it needed.
UPKEEP = 'upkeep'
# What only queues other jobs: not counted.
NOTHING = ''

# function -> (module, what it does, type). ``file.function`` where two files share the name of the function.
JOBS: dict[str, tuple[str, str, str]] = {
    # Workspace: its CDRs and their fields.
    'enqueue_dataset_processing': ('workspace', 'processing a dataset', HEAVY),
    '_resume_dataset_in_worker': ('workspace', 'processing a dataset', HEAVY),
    'enqueue_region_mapping': ('workspace', 'Region mapping of a CDR', HEAVY),
    'enqueue_vendor_mapping': ('workspace', 'Vendor mapping of a CDR', HEAVY),
    'enqueue_vendor_clearing': ('workspace', 'clearing the Vendor of a CDR', HEAVY),
    '_run_auto_calculated_field_job': ('workspace', 'Auto-calculated Fields', HEAVY),
    'queue_workspace_dimension_materialization.run': ('workspace', 'Auto-calculated Fields', HEAVY),
    'queue_workspace_dimension_materialization': ('workspace', 'queueing the Auto-calculated Fields', NOTHING),
    '_work_out_auto_field_values': ('workspace', 'values of the Auto-calculated Fields', UPKEEP),
    '_run_combined_cdr_recreation_job': ('workspace', 'combined CDR table', HEAVY),
    '_run_combined_inclusion_job': ('workspace', 'combined CDR table', HEAVY),
    '_run_dataset_management_changes': ('workspace', 'Dataset Management changes', HEAVY),
    'tma_logs.queue_fill': ('workspace', 'TMA fields of the CDRs', HEAVY),
    'cdr_fields.queue_fill': ('workspace', 'Smart Orchestrator fields of the CDRs', HEAVY),
    'ca_appendix.queue_fill': ('workspace', 'CA Appendix fields of the CDRs', HEAVY),
    'map_area_columns.queue_fill': ('workspace', 'Map Areas of the CDRs', UPKEEP),
    '_run_smart_orchestrator_enrichment': ('workspace', 'Smart Orchestrator enrichment', HEAVY),
    'start_store_sync': ('workspace', 'columnar copy of the CDRs', UPKEEP),
    'request_missing_facets': ('workspace', 'values of the filters', UPKEEP),
    'duplicate_workspace': ('workspace', 'duplicating a workspace', HEAVY),
    'delete_workspace': ('workspace', 'deleting a workspace', HEAVY),
    'delete_workspace_cache': ('workspace', 'clearing the cache', HEAVY),
    'reconcile_saved_template_comments': ('workspace', 'saving a template', HEAVY),
    'finalize_template_save': ('workspace', 'saving a template', HEAVY),
    'moves.once': ('workspace', 'moving a workspace', HEAVY),
    'start_compare': ('workspace', 'comparison of the RadioLogs RCA', HEAVY),
    'radiologs_rca_cycle': ('workspace', 'RadioLogs RCA', HEAVY),
    # Scoring & GAP Analysis.
    '_calculate_saved_scoring_job': ('scoring', 'calculating a scoring', CALCULATION),
    'calculate_saved_scoring': ('scoring', 'calculating a scoring', CALCULATION),
    '_keep_saved_scoring_result': ('scoring', 'result of a scoring', UPKEEP),
    'complete_saved_scoring_points_loss': ('scoring', 'Points Lost Map', CALCULATION),
    'queue_core_nodes': ('scoring', 'GAP by core node', CALCULATION),
    'run_impact': ('scoring', 'Methodology Impact', CALCULATION),
    'start_history_sync': ('scoring', 'Scoring History', UPKEEP),
    '_resume_interrupted_saved_scorings': ('scoring', 'queueing interrupted scorings', NOTHING),
    'run_route': ('datasets-analysis', 'Route Comparison', CALCULATION),
    # Non-Qualified Calls.
    'start_nq_index': ('non-qualified-calls', 'indexing the calls', HEAVY),
    'nq_prioritization.start': ('non-qualified-calls', 'calculating the NQ Prioritization', CALCULATION),
    'nq_new_routes.start': ('non-qualified-calls', 'calls in new routes', CALCULATION),
    'nq_analyses_import': ('non-qualified-calls', 'importing analyses', HEAVY),
    '_calculate_dta_later': ('non-qualified-calls', 'DT Analyzer RCA', UPKEEP),
    '_learn_later': ('non-qualified-calls', 'learning of the DT Analyzer RCA', UPKEEP),
    # Network Insights, PPT Designer, Reporting, Builders and the assistant.
    'warm_snapshots': ('network-insights', 'preparing the inventory', UPKEEP),
    'prepare_and_render_design_ppt_job': ('ppt-designer', 'generating a PPT', HEAVY),
    'install_design_routes.prepare': ('ppt-designer', 'preparing a Design', HEAVY),
    'run_interactive_chart_filter_preview': ('ppt-designer', 'chart with other filters', HEAVY),
    'run_design_comment_job': ('ppt-designer', 'comments of the slides', HEAVY),
    'run_kiro_brief_job': ('ppt-designer', 'Kiro Brief', HEAVY),
    'schedule_campaign_backfill': ('ppt-designer', 'Campaigns of the CDRs', UPKEEP),
    'run_warmup': ('ppt-designer', 'preparing the Designs in advance', UPKEEP),
    'install_report_task_routes.run_in_worker': ('reporting', 'generating a report', HEAVY),
    'execute_run': ('reporting', 'generating a report', HEAVY),
    'pregenerate_when_idle': ('reporting', 'preparing the reports in advance', UPKEEP),
    'complete_catalogues_in_background': ('reporting', 'values of the CDRs', UPKEEP),
    '_run_query_builder_job': ('builders', 'running a query', CALCULATION),
    'query_exports._write': ('builders', 'exporting a query', HEAVY),
    '_chart_builder_read_ahead': ('builders', 'fields of the CDRs', UPKEEP),
    'start_question': ('assistant', 'answering a question', HEAVY),
    # Admin and the server.
    '_run_export_job': ('', 'Export package', HEAVY),
    '_run_import_job': ('', 'Import package', HEAVY),
    '_run_received_transfer': ('', 'Importing a transfer', HEAVY),
    '_prepare_transfer_preview': ('', 'Preview of a transfer', HEAVY),
    '_run_transfer_job': ('', 'Sending a transfer', HEAVY),
    '_run_transfer_request_job': ('', 'Receiving a requested transfer', HEAVY),
    'run_recurring_backup_scheduler': ('', 'Scheduled backup', HEAVY),
    'start_manual_database_backup': ('', 'Backup', HEAVY),
    'start_manual_database_restore': ('', 'Restoring a backup', HEAVY),
    'PresentationGenerator._generate': ('', 'Presentations of the Help', HEAVY),
    'DemoVideoGenerator._generate': ('', 'Videos of the Help', HEAVY),
    'prepare_help_guides': ('', 'Guides of the Help', UPKEEP),
    'make_help_guide': ('', 'Guides of the Help', UPKEEP),
    'empty_workspace_trash': ('', 'Emptying the trash of the workspaces', UPKEEP),
    'fill_feedback_use_from_app_events': ('', 'Upkeep of the server', UPKEEP),
    'fill_user_last_logins_from_app_events': ('', 'Upkeep of the server', UPKEEP),
    '_record_shared_services': ('', 'Upkeep of the server', UPKEEP),
    'moves.resume': ('', 'Upkeep of the server', UPKEEP),
}
OTHER = 'Other background work'
_KINDS = {f'{module}/{name}': kind for module, name, kind in JOBS.values()}


class Launcher:
    """Who launches the jobs of a context: a user, or the server (no username). ``launched``: a job was queued, so the
    request that did it counts as an interaction. ``action``: what the user did, which its jobs are part of (user_actions)."""
    __slots__ = ('username', 'launched', 'within', 'action')

    def __init__(self, username: str = '', within: Launcher | None = None, action: str = '') -> None:
        self.within = within
        self.action = action
        self.username = '' if username == 'system' else str(username or '')
        self.launched = False


class _Clock:
    """The time a job has worked, without what it waited for a person (see ``pause``)."""

    def __init__(self) -> None:
        self.worked, self.since = 0.0, time.monotonic()

    def pause(self) -> None:
        if self.since is not None:
            self.worked += time.monotonic() - self.since
            self.since = None

    def resume(self) -> None:
        if self.since is None:
            self.since = time.monotonic()

    def seconds(self) -> float:
        return self.worked + (time.monotonic() - self.since if self.since is not None else 0.0)


_launcher: ContextVar[Launcher | None] = ContextVar('dta_job_launcher', default=None)
# The clock of the job running in this context: what it runs inside it is part of it, not another job.
_clock: ContextVar[_Clock | None] = ContextVar('dta_job_clock', default=None)
_counting = True


def count_elsewhere() -> None:
    """This process works for another one, which counts its jobs."""
    global _counting
    _counting = False


def begin_request(username: str, *, automatic: bool = False, action: str = '') -> tuple[Launcher, Any]:
    """What this request launches is of its user; of nobody when the page asked for it by itself."""
    launcher = Launcher('' if automatic else username, action='' if automatic else action)
    return launcher, _launcher.set(launcher)


def end_request(token: Any) -> None:
    _launcher.reset(token)


@contextmanager
def launched_by(username: str) -> Iterator[None]:
    """What is launched inside is of ``username`` (of the server with 'system' or without one)."""
    current = _launcher.get()
    token = _launcher.set(Launcher(username, within=current, action=current.action if current and current.username == username else ''))
    try:
        yield
    finally:
        _launcher.reset(token)


@contextmanager
def on_the_side() -> Iterator[None]:
    """A job queued inside is of the same user, but is not what the request was made for: it keeps its type."""
    current = _launcher.get()
    token = _launcher.set(Launcher(current.username if current else '', action=current.action if current else ''))
    try:
        yield
    finally:
        _launcher.reset(token)


def launching(callback: Callable[..., Any]) -> Launcher | None:
    """Who launches this job, being queued now. Its request has launched one, unless it is upkeep it came across."""
    found = _launcher.get()
    if found is not None and job_of(callback)[2] not in (UPKEEP, NOTHING):
        launcher: Launcher | None = found
        while launcher is not None:
            launcher.launched = True
            launcher = launcher.within
    if found is not None and job_of(callback)[2] != UPKEEP:
        user_actions.job_queued(found.action)
    return found


def job_of(callback: Callable[..., Any], kind: str = HEAVY) -> tuple[str, str, str]:
    """The module, the name and the type of the job a function runs (``kind``: that of one not in JOBS)."""
    while True:
        if isinstance(callback, partial):
            callback = callback.func
        elif hasattr(callback, '__wrapped__'):
            callback = callback.__wrapped__
        else:
            break
    file = str(getattr(callback, '__module__', '') or '').rpartition('.')[2]
    parts = [part for part in str(getattr(callback, '__qualname__', '') or '').split('.') if part != '<locals>']
    for index in range(len(parts) - 1, -1, -1):
        names = ['.'.join(parts[max(0, index - 1):index + 1]), f'{file}.{parts[index]}', parts[index]]
        for name in names:
            if name in JOBS:
                return JOBS[name]
    return '', OTHER, kind


def kind_of(route: str) -> str:
    """The type of a job by its route (``JOB module/name``), of the types of request."""
    return CALCULATION if _KINDS.get(route.partition(' ')[2]) == CALCULATION else HEAVY


def run(callback: Callable[..., Any], *args: Any, _launched: Launcher | None = None, _kind: str = HEAVY, **kwargs: Any) -> Any:
    """Run a job of ``_launched`` and count it, with the time it worked. One that runs inside another is part of it."""
    action = _launched.action if _launched else ''
    if _clock.get() is not None:
        try:
            return callback(*args, **kwargs)
        finally:
            if job_of(callback, _kind)[2] != UPKEEP:
                user_actions.job_ended(action)
    module, name, kind = job_of(callback, _kind)
    username = _launched.username if _launched else ''
    launcher_token, clock = _launcher.set(Launcher(username, action=action)), _Clock()
    clock_token = _clock.set(clock)
    status, began = 500, time.monotonic()
    try:
        result = callback(*args, **kwargs)
        status = 200
        return result
    finally:
        _clock.reset(clock_token)
        _launcher.reset(launcher_token)
        if _counting and kind != NOTHING:
            owner = '' if kind == UPKEEP else username
            request_metrics.record(request_metrics.JOB, f'{module}/{name}', status, clock.seconds(), username=owner, automatic=not owner)
        if kind != UPKEEP:
            user_actions.job_ended(action, f'{request_metrics.JOB} {module}/{name}' if kind != NOTHING else '',
                                   waited=time.monotonic() - began - clock.seconds())


def count(function: str, seconds: float, username: str = '') -> None:
    """Count a job that ended and was not run by a scheduler nor with ``bind``, by its function in JOBS."""
    module, name, _kind = JOBS[function]
    if _counting:
        owner = Launcher(username).username
        request_metrics.record(request_metrics.JOB, f'{module}/{name}', 200, seconds, username=owner, automatic=not owner)


def bind(callback: Callable[..., Any], username: str | None = None) -> Callable[..., Any]:
    """A job for a thread of its own: of who launches it now (or of ``username``), counted when it ends."""
    launched = launching(callback)
    if username is not None:
        launched = Launcher(username, action=launched.action if launched else '')

    def bound(*args: Any, **kwargs: Any) -> Any:
        return run(callback, *args, _launched=launched, **kwargs)
    bound.__wrapped__ = callback  # type: ignore[attr-defined]
    return bound


def pause() -> None:
    """The job running here waits for a person (or for another server): that time is not its own."""
    clock = _clock.get()
    if clock is not None:
        clock.pause()


def resume() -> None:
    clock = _clock.get()
    if clock is not None:
        clock.resume()
