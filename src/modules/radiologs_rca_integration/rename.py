"""Once: what the tool kept under the former name Logs RCA takes the name RadioLogs RCA.

- the settings of the server (application state) and of each workspace (its settings and the runs it imported);
- the folders of the pipelines (``<data>/logs-rca`` → ``<data>/radiologs-rca``) and of the RCA rules of the server
  (``<config>/logs-rca``), and the files of the runner in them (``logs_rca_state.sqlite``…), so no day is processed again;
- in each workspace, the store of the Layer3 Logs of every day imported (``<input>/.logs-rca``) and the files and datasets
  of its Layer3 Logs (``Logs RCA - Layer3 Logs…``), which keep their ids.

Each step only runs while the former name is there and the new one is not, so it can run at every start.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Iterable

FORMER_STATE_KEY = 'logs_rca_v1'
FORMER_WORKSPACE_KEYS = {'logs_rca_import_v1': 'radiologs_rca_import_v1', 'logs_rca_imported_runs': 'radiologs_rca_imported_runs'}
FORMER_FILE_PREFIX = 'logs_rca'
FILE_PREFIX = 'radiologs_rca'
FORMER_LAYER3 = 'Logs RCA - Layer3 Logs'
LAYER3 = 'RadioLogs RCA - Layer3 Logs'
# The folders whose files are renamed (the logs and the results of the runs keep theirs).
RUNNER_FOLDERS = ('work', 'work/logs')


def _move(source: Path, target: Path) -> bool:
    if not source.exists() or target.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))
    return True


def _rename_files(folder: Path) -> int:
    count = 0
    if not folder.is_dir():
        return 0
    for path in folder.iterdir():
        if path.is_file() and path.name.startswith(FORMER_FILE_PREFIX):
            if _move(path, path.with_name(FILE_PREFIX + path.name[len(FORMER_FILE_PREFIX):])):
                count += 1
    return count


def rename_folders(data_dir: Path, config_dir: Path) -> dict[str, int]:
    """The folders of the pipelines and of the RCA rules of the server, with the files of their runners."""
    out = {'folders': 0, 'files': 0}
    data_root, config_root = Path(data_dir) / 'radiologs-rca', Path(config_dir) / 'radiologs-rca'
    for former, target in ((Path(data_dir) / 'logs-rca', data_root), (Path(config_dir) / 'logs-rca', config_root)):
        out['folders'] += _move(former, target)
    out['files'] += _rename_files(config_root)
    if data_root.is_dir():
        # The folders of a workspace (<id>/work…), and those of the server before Logs RCA was set per workspace.
        for base in [data_root, *(path for path in data_root.iterdir() if path.is_dir())]:
            for name in RUNNER_FOLDERS:
                out['files'] += _rename_files(base / name)
    return out


def rename_settings(repository: Any, workspaces: Iterable[tuple[Any, Any]]) -> int:
    """The settings of the server and, in each workspace, its settings and the runs it imported."""
    count = 0
    former = repository.get_application_state(FORMER_STATE_KEY)
    if former and not repository.get_application_state('radiologs_rca_v1'):
        repository.set_application_state('radiologs_rca_v1', former)
        count += 1
    for _workspace, task_repository in workspaces:
        for old, new in FORMER_WORKSPACE_KEYS.items():
            value = task_repository.get_workspace_state(old)
            if value and not task_repository.get_workspace_state(new):
                task_repository.set_workspace_state(new, value)
                count += 1
    return count


def rename_layer3(workspace: Any, task_repository: Any) -> int:
    """The store of the Layer3 Logs of every day imported, the files of its delivery and campaign datasets, and those
    datasets (their name and stored file; their ids, and so everything that points at them, stay)."""
    input_dir = Path(workspace.input_dir)
    count = 0
    if _move(input_dir / '.logs-rca', input_dir / '.radiologs-rca'):
        count += 1
    store = input_dir / '.radiologs-rca'
    if store.is_dir():
        for path in store.iterdir():
            if path.is_file() and path.name.startswith(FORMER_LAYER3):
                count += _move(path, path.with_name(LAYER3 + path.name[len(FORMER_LAYER3):]))
    if input_dir.is_dir():
        for path in input_dir.iterdir():
            if path.is_file() and path.name.startswith(FORMER_LAYER3):
                count += _move(path, path.with_name(LAYER3 + path.name[len(FORMER_LAYER3):]))
    with task_repository.connection() as connection:
        rows = connection.execute('SELECT id, file_name, stored_path FROM datasets WHERE file_name LIKE ?',
                                  (f'{FORMER_LAYER3}%',)).fetchall()
        for dataset_id, file_name, stored_path in rows:
            name = LAYER3 + str(file_name)[len(FORMER_LAYER3):]
            stored = str(stored_path or '')
            folder, base = os.path.split(stored)
            if base.startswith(FORMER_LAYER3):
                stored = os.path.join(folder, LAYER3 + base[len(FORMER_LAYER3):])
            connection.execute('UPDATE datasets SET file_name = ?, stored_path = ? WHERE id = ?', (name, stored, dataset_id))
            count += 1
    return count
