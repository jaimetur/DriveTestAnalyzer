"""The days of RadioLogs RCA of a workspace at a glance (Workspace Config → RadioLogs RCA): for each day of the pipeline, whether
it is imported, processed and waiting for its import, failed (tried again), being processed or waiting, with its
failed calls, matched calls and imported rows."""
from __future__ import annotations

from typing import Any

# state: (label, what it means)
STATES = {
    'imported': ('Imported', 'Its RadioLogs RCA results and Layer3 Logs are in this workspace.'),
    'processed': ('Processed', 'Done by the pipeline; imported at the next check.'),
    'running': ('In progress', 'Being downloaded or processed now.'),
    'failed': ('Failed', 'The pipeline could not process it; it is tried again once a day.'),
    'waiting': ('Waiting', 'Not processed yet.'),
    'deleted': ('Deleted', 'Its imported data was deleted; Process & Import Again brings it back.'),
}
WAITING = {
    'waiting_cdr': 'No failed call of this day in the CDRs yet.',
    'not_on_server': 'Its logs are not on the download server yet.',
    'download_failed': 'The download failed; tried again at the next check.',
    'no_logs': 'No logfile of its failed calls.',
    'settling': 'Its logs are still arriving.',
    'requested': 'Asked to be processed again: in the queue of the pipeline.',
    'interrupted': 'Its run was cut off by a restart: processed again.',
}


def _reason(message: str) -> str:
    text = (message or '').strip()
    if 'Stage 1' in text:
        return 'Stage 1 of the pipeline failed (it read no failed call from the logs).'
    if 'Stage 2' in text:
        return 'Stage 2 of the pipeline failed.'
    return text


def days(local: dict[str, Any], imported: list[dict[str, Any]]) -> dict[str, Any]:
    """The days, newest first, and the count of each state."""
    imported_days: dict[str, dict[str, Any]] = {}
    for run in reversed(imported or []):  # the latest import of a day wins
        for day in run.get('days') or []:
            imported_days[day] = run
    step = str((local.get('state') or {}).get('step') or '') if (local.get('state') or {}).get('state') == 'running' else ''
    out = []
    seen = set()
    for row in local.get('days') or []:
        day = str(row.get('day') or '')
        seen.add(day)
        status = row.get('status') or ''
        run = imported_days.get(day)
        if day and day in step:
            state = 'running'
        elif status == 'deleted' or (status == 'done' and run and run.get('status') == 'deleted'
                                     and run.get('run_id') == row.get('last_run_id')):
            state = 'deleted'
        elif status == 'done':
            # Imported when its latest run is (a day processed again stays Processed until its new run is imported).
            state = 'imported' if run and run.get('run_id') in (row.get('last_run_id'), None) or (run and not row.get('last_run_id')) else 'processed'
        elif status == 'failed':
            state = 'failed'
        else:
            state = 'waiting'
        note = WAITING.get(status, '') if state == 'waiting' else (_reason(row.get('message') or '') if state == 'failed' else '')
        if state == 'running':
            note = step[:1].upper() + step[1:]
        elif state == 'failed' and run and run.get('status') != 'deleted':
            note += ' An earlier result of this day stays imported.'
        elif state == 'deleted':
            note = (f"Deleted {(run.get('deleted_at') or '')[:16].replace('T', ' ')}" if run and run.get('status') == 'deleted'
                    else 'Deleted; processed again only with Process & Import Again.')
            run = None
        out.append({'day': day, 'state': state, 'label': STATES[state][0], 'note': note, 'raw': row.get('message') or '',
                    'failed_calls': row.get('cdr_rows') or 0, 'matched': row.get('calls'), 'logs': row.get('logfiles') or 0,
                    'rca_rows': run.get('rca_rows') if run else None, 'layer3_rows': run.get('layer3_rows') if run else None,
                    'version': (run.get('logic_version') or '') if run else '',
                    'imported_at': (run.get('imported_at') or '')[:16].replace('T', ' ') if run else ''})
    for day, run in imported_days.items():  # imported runs of days the pipeline of this server does not know (remote)
        if day not in seen:
            state = 'deleted' if run.get('status') == 'deleted' else 'imported'
            out.append({'day': day, 'state': state, 'label': STATES[state][0], 'note': '', 'raw': '',
                        'failed_calls': None, 'matched': None, 'logs': None, 'rca_rows': run.get('rca_rows'),
                        'version': run.get('logic_version') or '',
                        'layer3_rows': run.get('layer3_rows'),
                        'imported_at': (run.get('imported_at') or '')[:16].replace('T', ' ')})
    out.sort(key=lambda item: item['day'], reverse=True)
    counts = {state: sum(1 for item in out if item['state'] == state) for state in STATES}
    return {'days': out, 'counts': counts, 'states': STATES, 'step': step}
