"""The PowerPoint and Word of Scoring & GAP Analysis, generated in a process of their own (ticket #297).

Drawing a large document (200 slides) keeps a processor busy for about a minute: in the process of the application it
would slow down the requests of every other user meanwhile. The process reads the Saved Scorings itself, so their
results never pass through the application, and works out their areas at the same time (see scoring_result_worker). The
parent sends the request pickled on stdin; the process leaves the document and its file name in the folder it was
given, or the error of a document that cannot be generated.
"""
from __future__ import annotations

import os
import pickle
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from src.modules.scoring.scoring_result_worker import VIEWS_ERROR, _watch_the_parent, run_at_once

# What the process leaves in its folder.
DOCUMENT_FILE, NAME_FILE, ERROR_FILE = 'document', 'name.txt', 'error.txt'


def scoring_document(repository: Any, request: dict[str, Any]) -> tuple[bytes, str]:
    """The document of a request and its file name.

    ``entries``: its Saved Scorings, each with its ``saved_scoring_id`` (or the ``saved_scoring`` already read with its
    result), the ``job`` settings of the export and, for a scoring report, its ``scenario``. ``options``: those of
    export_scoring_powerpoint, or of export_scoring_report when the entries have scenarios. ``format``: powerpoint or word,
    composed as the Scoring section of a Bundle Report Template; without it, the slides as they are.
    """
    from src.modules.cdr.cdr_report_filenames import build_scoring_report_filename
    from src.modules.cdr.nr_mode import nr_mode_label
    from src.modules.scoring import scoring_exports
    from src.modules.scoring.saved_scorings import get_saved_scoring
    from src.modules.scoring.scoring_vendors import normalize_scoring_vendor_result
    from src.modules.scoring.scoring_views import normalize_result_gaps

    template = Path(request['template'])
    operator_groups, options = request['operator_groups'], request['options']
    entries = []
    for entry in request['entries']:
        saved_scoring = entry.get('saved_scoring') or get_saved_scoring(repository, int(entry['saved_scoring_id']), include_result=True)
        if not saved_scoring or saved_scoring['status'] != 'completed':
            raise ValueError('The Saved Scoring must finish calculating before export.')
        result = normalize_scoring_vendor_result(normalize_result_gaps(saved_scoring.get('result') or {}), operator_groups)
        job = {**saved_scoring, **entry['job']}
        if not job.get('configuration') and not result.get('configuration'):
            job['configuration'] = repository.get_scoring_configuration()
        job['_scoring_display_selections'] = scoring_exports.prepare_scoring_display_selections(job, result, template)
        entries.append({'scenario': entry.get('scenario'), 'job': job, 'result': result})
    first = entries[0]['job']
    if entries[0]['scenario'] is None:
        content = scoring_exports.export_scoring_powerpoint(first, entries[0]['result'], template, operator_groups, **options)
    else:
        content = scoring_exports.export_scoring_report(entries, template, operator_groups, **options)
    if len(entries) == 1:
        name = build_scoring_report_filename(datetime.now(), first.get('nr_mode') or 'NSA', first.get('context_filters'),
                                             display_selections=first['_scoring_display_selections'])
    else:
        names = ', '.join(entry['scenario']['name'] for entry in entries)
        stem = re.sub(r'[\\/:*?"<>|]+', '-', f"{datetime.now():%Y%m%d_%H%M%S} - Scoring & GAP Analysis - "
                                             f"{nr_mode_label(first.get('nr_mode') or 'NSA')} - {names}")[:200].rstrip(' .-')
        name = f'{stem}.pptx'
    if request.get('format'):
        from src.modules.reporting.bundle_report_templates import module_document
        content = module_document('scoring', content, request['format'], 'Scoring & GAP Analysis', theme=options.get('theme'))
        if request['format'] == 'word':
            name = str(Path(name).with_suffix('.docx'))
    return content, name


def main() -> int:
    _watch_the_parent()
    try:
        # Below the clicks of the users, as the other heavy jobs.
        os.nice(5)
    except OSError:
        pass
    request = pickle.load(sys.stdin.buffer)
    from src.modules.cdr.column_names import use_campaign_map
    from src.modules.core.repository import Repository
    from src.modules.scoring import scoring_exports
    scoring_exports.RUN_AT_ONCE = run_at_once
    folder = Path(request['folder'])
    repository = Repository(Path(request['database']), global_db_path=Path(request['global_database']),
                            workspace_registry_db_path=Path(request['workspace_registry']))
    try:
        with use_campaign_map(request['campaign_map']):
            content, name = scoring_document(repository, request)
    except ValueError as exc:
        (folder / ERROR_FILE).write_text(str(exc), encoding='utf-8')
        return VIEWS_ERROR
    (folder / NAME_FILE).write_text(name, encoding='utf-8')
    (folder / DOCUMENT_FILE).write_bytes(content)
    return 0


if __name__ == '__main__':
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    # (The threads of the database pool are not waited for.)
    os._exit(code)
