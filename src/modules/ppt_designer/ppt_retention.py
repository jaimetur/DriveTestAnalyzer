"""Which generated PPTs of PPT Designer a workspace keeps: only the latest of each Design (by default), the latest of each
Design and selection, or every one.

Each PPT generated keeps its folder (the PowerPoint, its charts and the data of each chart) in the output of the
workspace, and the reports in use generate them again every day: a workspace gathered thousands of them (49 GB for
eleven Designs on the AWS server). The older ones of each Design are removed with Keep Only The Latest (PPT Designer)
and, unless the workspace keeps every one, after each PPT generated; the folders of the output that no job names any
longer go with them.

- ``latest_per_design``: the latest PPT of each Design;
- ``latest_per_selection``: the latest of each Design for each selection (its NR Mode, scope, filters and choices);
- ``all``: every one (only Keep Only The Latest removes the older ones, of each Design).

The PPTs being generated, and those that failed or were stopped after the latest one kept, always stay.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Iterable

TABLE = 'design_ppt_jobs'
STATE_KEY = 'design_ppt_retention_v1'
MODES = ('latest_per_design', 'latest_per_selection', 'all')
DEFAULT_MODE = 'latest_per_design'
MODE_LABELS = {'latest_per_design': 'Only the latest of each Design',
               'latest_per_selection': 'Only the latest of each Design and selection', 'all': 'Every PPT'}
RUNNING = frozenset({'queued', 'processing'})
# A folder of the output no job names is removed once it is this old (a PPT just started has its folder before its job).
ORPHAN_SECONDS = 3600


def mode(repository: Any) -> str:
    """What the workspace keeps (DEFAULT_MODE until it is chosen)."""
    try:
        stored = json.loads(repository.get_workspace_state(STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    chosen = str(stored.get('mode') or '') if isinstance(stored, dict) else ''
    return chosen if chosen in MODES else DEFAULT_MODE


def set_mode(repository: Any, chosen: str) -> str:
    if chosen not in MODES:
        raise ValueError(f'Unknown choice: {chosen}.')
    repository.set_workspace_state(STATE_KEY, json.dumps({'mode': chosen}))
    return chosen


def group_of(row: Any, chosen: str) -> tuple[str, ...]:
    """The PPTs one is kept of: those of the same Design, or of the same Design and selection."""
    if chosen == 'latest_per_selection':
        return tuple(str(row[key] or '') for key in ('design_id', 'nr_mode', 'scope', 'regions_json', 'selections_json',
                                                     'filters_json'))
    return (str(row['design_id'] or ''),)


def older(rows: Iterable[Any], chosen: str) -> list[Any]:
    """The PPTs older than the latest one kept of their group (``all`` keeps them by Design, as Keep Only The Latest
    does): for each group its newest generated PPT stays, and with it those being generated and those that failed or
    were stopped after it; a group without a generated PPT keeps every one."""
    by_group: dict[tuple[str, ...], list[Any]] = {}
    for row in sorted(rows, key=lambda row: (str(row['created_at'] or ''), int(row['id'])), reverse=True):
        by_group.setdefault(group_of(row, 'latest_per_design' if chosen == 'all' else chosen), []).append(row)
    found = []
    for group in by_group.values():
        latest = next((index for index, row in enumerate(group) if str(row['status']) == 'ready'), None)
        if latest is None:
            continue
        found.extend(row for row in group[latest + 1:] if str(row['status']) not in RUNNING)
    return found


def folder_of(output_path: Any, root: Path) -> Path | None:
    """The folder of a PPT (that of its file), never the output itself nor anything outside it."""
    text = str(output_path or '').strip()
    if not text:
        return None
    folder = Path(text).parent.resolve()
    return folder if folder != root and root in folder.parents else None


def size_of(path: Path) -> int:
    total = 0
    try:
        for directory, _folders, files in os.walk(path):
            for name in files:
                try:
                    total += os.lstat(os.path.join(directory, name)).st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def orphans(root: Path, named: set[Path], *, now: float | None = None) -> list[Path]:
    """The folders of the output that no job names (left by jobs deleted before, or by a restart), an hour old at least."""
    now = time.time() if now is None else now
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    found = []
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False) and Path(entry.path).resolve() not in named \
                    and now - entry.stat(follow_symlinks=False).st_mtime > ORPHAN_SECONDS:
                found.append(Path(entry.path).resolve())
        except OSError:
            continue
    return found


def plan(repository: Any, root: Path, chosen: str, *, job_id: int | None = None, with_orphans: bool = True) -> dict[str, Any]:
    """What keeping ``chosen`` removes: the jobs (with their folders), the folders no job names and their size; with
    ``job_id``, only the older ones of the group of that job."""
    root = root.resolve()
    with repository.connection() as connection:
        rows = connection.execute(f'SELECT id, design_id, design_name, nr_mode, scope, regions_json, selections_json, '
                                  f'filters_json, output_path, status, created_at FROM {TABLE}').fetchall()
    if job_id is not None:
        this = next((row for row in rows if int(row['id']) == int(job_id)), None)
        if this is None:
            return {'jobs': [], 'orphans': [], 'bytes': 0, 'kept': len(rows)}
        rows = [row for row in rows if group_of(row, chosen) == group_of(this, chosen)]
    removed = older(rows, chosen)
    named = {folder for row in rows if (folder := folder_of(row['output_path'], root)) is not None}
    left = orphans(root, named) if with_orphans and job_id is None else []
    folders = [folder for row in removed if (folder := folder_of(row['output_path'], root)) is not None]
    return {'jobs': removed, 'orphans': left, 'bytes': sum(size_of(folder) for folder in [*folders, *left]),
            'kept': len(rows) - len(removed)}


def apply(repository: Any, root: Path, found: dict[str, Any]) -> dict[str, Any]:
    """Remove what ``plan`` found; what was removed, for App Events."""
    root = root.resolve()
    ids = [int(row['id']) for row in found['jobs']]
    if ids:
        with repository.connection() as connection:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                connection.execute(f"DELETE FROM {TABLE} WHERE id IN ({','.join('?' * len(chunk))}) "
                                   f"AND status NOT IN ('queued', 'processing')", chunk)
    for row in found['jobs']:
        folder = folder_of(row['output_path'], root)
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
    for folder in found['orphans']:
        if folder != root and root in folder.parents:
            shutil.rmtree(folder, ignore_errors=True)
    by_design: dict[str, int] = {}
    for row in found['jobs']:
        name = str(row['design_name'] or row['design_id'])
        by_design[name] = by_design.get(name, 0) + 1
    return {'ppts_removed': len(ids), 'folders_without_job_removed': len(found['orphans']),
            'megabytes_freed': round(found['bytes'] / 1024 / 1024, 1), 'ppts_kept': found['kept'],
            'by_design': dict(sorted(by_design.items(), key=lambda item: -item[1])[:30])}
