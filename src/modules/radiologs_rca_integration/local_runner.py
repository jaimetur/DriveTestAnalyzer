"""The RadioLogs RCA pipeline run by this server for a workspace (Workspace Config → RadioLogs RCA, In this server).

The package of src/modules/radiologs_rca runs with the Python of the tool, one workspace and one day at a time (one run at a
time on the server). Each workspace has its own folders under the RadioLogs RCA folder of Admin
(``<root>/<workspace id>/{CDR, LOGFILES, work, OUTPUT}``), its own runner settings file written from its settings (the
password of its download server in the environment) and its own RCA rules (a copy of radiologs_rca_config.json kept in the
workspace, so it travels with the workspace exports and backups).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent.parent / 'radiologs_rca'
RUNNER = PACKAGE_DIR / 'radiologs_rca_runner' / 'radiologs_rca_run.py'
LOGIC_DIR = PACKAGE_DIR / 'radiologs_rca'  # one folder per version of the RCA logic (V1.1, V1.2…)


def package_logic(version: str | None = None) -> Path:
    """A version of the RCA logic of the package (the highest one by default)."""
    import re
    versions = sorted((path for path in LOGIC_DIR.iterdir() if (path / 'radiologs_rca_cdr_pipeline.py').is_file()),
                      key=lambda path: tuple(int(part) for part in re.findall(r'\d+', path.name)))
    chosen = [path for path in versions if path.name == version]
    return chosen[0] if chosen else versions[-1]


PACKAGE_RULES = package_logic() / 'radiologs_rca_config.json'
RULES_STATE_KEY = 'radiologs_rca_rules_v1'
FOLDERS = ('CDR', 'LOGFILES', 'work', 'OUTPUT')
RUN_LOCK = threading.Lock()


def root(data_dir: Path, engine: dict[str, Any]) -> Path:
    return Path(engine['folders'].get('root') or (Path(data_dir) / 'radiologs-rca'))


def folders(data_dir: Path, engine: dict[str, Any], workspace_id: str) -> dict[str, Path]:
    base = root(data_dir, engine) / str(workspace_id)
    return {'root': base, 'cdr': base / 'CDR', 'logs': base / 'LOGFILES', 'work': base / 'work', 'output': base / 'OUTPUT'}


def adopt_legacy_folders(data_dir: Path, engine: dict[str, Any], workspace_id: str) -> list[str]:
    """The folders of the pipeline of the whole server (before RadioLogs RCA was set per workspace) moved to the workspace
    that took its settings, so its days, downloads and runs are kept. Returns the folders moved."""
    base = root(data_dir, engine)
    target = folders(data_dir, engine, workspace_id)['root']
    moved = []
    for name in FOLDERS:
        source = base / name
        if source.is_dir() and not (target / name).exists():
            target.mkdir(parents=True, exist_ok=True)
            source.rename(target / name)
            moved.append(name)
    return moved


# --- RCA rules of a workspace ----------------------------------------------------------------------------------------

def rules_config(task_repository: Any, config_dir: Path) -> dict[str, Any]:
    """The RCA rules of the workspace: those saved in it, else the rules of this server (edited in Admin before RadioLogs RCA
    was set per workspace), else those of the package."""
    raw = task_repository.get_workspace_state(RULES_STATE_KEY)
    if raw:
        try:
            config = json.loads(raw)
            if isinstance(config, dict):
                return config
        except ValueError:
            pass
    server = Path(config_dir) / 'radiologs-rca' / 'radiologs_rca_config.json'
    source = server if server.is_file() else PACKAGE_RULES
    return json.loads(source.read_text(encoding='utf-8'))


def rules(config: dict[str, Any]) -> list[dict[str, Any]]:
    """The rules for the table: section, key, value, unit and description."""
    out = []
    for section, items in config.items():
        if not isinstance(items, dict):
            continue
        for key, item in items.items():
            if isinstance(item, dict) and 'value' in item and not key.startswith('_'):
                out.append({'section': section, 'key': key, 'value': item['value'], 'unit': item.get('unit', ''),
                            'description': item.get('description', ''), 'boolean': isinstance(item['value'], bool)})
    return out


def save_rules(task_repository: Any, config_dir: Path, form: dict[str, Any]) -> dict[str, Any]:
    """Store in the workspace the values of the rules form (``rule__<section>__<key>``). Returns the changes."""
    config = rules_config(task_repository, config_dir)
    changed: dict[str, Any] = {}
    for section, items in config.items():
        if not isinstance(items, dict):
            continue
        for key, item in items.items():
            if not (isinstance(item, dict) and 'value' in item) or key.startswith('_'):
                continue
            field = f'rule__{section}__{key}'
            old = item['value']
            if isinstance(old, bool):
                new: Any = bool(form.get(field))
            else:
                text = str(form.get(field, old)).strip()
                try:
                    number = float(text)
                except ValueError:
                    raise ValueError(f'{section} {key.replace("_", " ")} must be a number.')
                new = int(number) if number.is_integer() and isinstance(old, int) else number
            if new != old:
                item['value'] = new
                changed[f'{section}.{key}'] = [old, new]
    if changed or not task_repository.get_workspace_state(RULES_STATE_KEY):
        task_repository.set_workspace_state(RULES_STATE_KEY, json.dumps(config, ensure_ascii=False))
    return changed


def write_rules_file(task_repository: Any, config_dir: Path, work_dir: Path) -> Path:
    """The rules of the workspace in the file the pipeline reads (written again only when they change, as the runner
    processes a day again when the signature of its rules changes)."""
    path = Path(work_dir) / 'radiologs_rca_config.json'
    text = json.dumps(rules_config(task_repository, config_dir), indent=4, ensure_ascii=False) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or path.read_text(encoding='utf-8') != text:
        path.write_text(text, encoding='utf-8')
    return path


# --- the runner ------------------------------------------------------------------------------------------------------

def write_runner_settings(paths: dict[str, Path], settings: dict[str, Any], poll_minutes: int, rules_file: Path,
                          logic_dir: Path | None = None) -> Path:
    download = settings['download']
    schedule = settings['schedule']
    runner_settings = {
        'settings_version': 1,
        'paths': {'cdr_dir': str(paths['cdr']), 'logs_dir': str(paths['logs']), 'work_dir': str(paths['work']),
                  'output_dir': str(paths['output'])},
        # The version of the RCA logic the workspace runs (its folder), the highest of the package by default.
        'pipeline': {'dir': str(logic_dir or package_logic()), 'config': str(rules_file), 'python': sys.executable,
                     'rebuild_kmz': 'auto', 'merge_all_days': True},
        # The CDRs come from the CDR datasets of the workspace (cdr_export), never from the download server.
        'download': {**{key: download[key] for key in ('enabled', 'protocol', 'host', 'ftp_port', 'sftp_port', 'username',
                                                       'remote_base', 'delete_logs_after_processing',
                                                       'only_failed_call_logs')},
                     'remote_cdr_dir': '', 'cdr_pattern': '*.csv',
                     'password': '', 'password_env': 'RADIOLOGS_RCA_DOWNLOAD_PASSWORD', 'key_file': '',
                     'command': ['{python}', '{package}/radiologs_rca_download/radiologs_rca_download.py', '--job', '{job_file}'],
                     'timeout_minutes': 180},
        'output': {'folder': True, 'keep_runs': 60, 'keep_staged_days': 7},
        'database': {'enabled': False},
        'schedule': {'mode': schedule['mode'], 'poll_minutes': poll_minutes, 'nightly_at': schedule['nightly_at'],
                     'settle_minutes': schedule['settle_minutes'], 'reprocess_on_change': schedule['reprocess_on_change'],
                     'max_days_back': schedule['max_days_back']},
    }
    for folder in paths.values():
        folder.mkdir(parents=True, exist_ok=True)
    path = paths['work'] / 'radiologs_rca_settings.json'
    path.write_text(json.dumps(runner_settings, indent=2) + '\n', encoding='utf-8')
    return path


def run(paths: dict[str, Path], settings: dict[str, Any], poll_minutes: int, rules_file: Path, download_password: str,
        *args: str, timeout_s: float = 24 * 3600, logic_dir: Path | None = None) -> dict[str, Any]:
    """Run the runner of a workspace once (``--once`` by default, or ``--check``) and return its exit code and the end
    of its output. One run at a time on the server: a second call while one is going on returns at once."""
    if not RUN_LOCK.acquire(blocking=False):
        return {'code': None, 'output': 'A RadioLogs RCA run is already going on.', 'busy': True}
    try:
        settings_file = write_runner_settings(paths, settings, poll_minutes, rules_file, logic_dir)
        log_dir = paths['work'] / 'logs'
        log_dir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, RADIOLOGS_RCA_DOWNLOAD_PASSWORD=download_password, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
        started = datetime.now().replace(microsecond=0).isoformat()
        result = subprocess.run([sys.executable, str(RUNNER), *(args or ('--once',)), '--settings', str(settings_file)],
                                capture_output=True, text=True, encoding='utf-8', errors='replace', env=env,
                                cwd=str(PACKAGE_DIR), timeout=timeout_s)
        output = (result.stdout or '') + (result.stderr or '')
        (log_dir / 'dt_analyzer_last_run.log').write_text(f'{started} {" ".join(args) or "--once"}\n{output}', encoding='utf-8')
        return {'code': result.returncode, 'output': output[-6000:], 'started_at': started}
    finally:
        RUN_LOCK.release()


def set_days(paths: dict[str, Path], days: list[str], status: str, message: str) -> int:
    """Set the state of days of the pipeline: ``requested`` (processed again, their logs downloaded again, at its next
    turns) or ``deleted`` (deleted by hand: left alone until processed again on request)."""
    import sqlite3
    state = paths['work'] / 'radiologs_rca_state.sqlite'
    if not state.is_file() or not days:
        return 0
    conn = sqlite3.connect(state, timeout=30)
    try:
        count = 0
        for day in days:
            count += conn.execute('UPDATE days SET status = ?, message = ?, logs_sig = NULL WHERE day = ?',
                                  (status, message, day)).rowcount
        conn.commit()
        return count
    finally:
        conn.close()


def request_days(paths: dict[str, Path], days: list[str]) -> int:
    """Ask the pipeline to process these days again (their logs downloaded again) at its next turns."""
    return set_days(paths, days, 'requested', 'Asked to be processed again.')


def status(paths: dict[str, Path]) -> dict[str, Any]:
    """The state the runner of a workspace keeps (radiologs_rca_status.json) and its days."""
    import sqlite3
    work = paths['work']
    out: dict[str, Any] = {'state': {}, 'days': []}
    status_file = work / 'radiologs_rca_status.json'
    if status_file.is_file():
        try:
            out['state'] = json.loads(status_file.read_text(encoding='utf-8'))
        except ValueError:
            pass
    state = work / 'radiologs_rca_state.sqlite'
    if state.is_file():
        try:
            conn = sqlite3.connect(f'file:{state}?mode=ro', uri=True, timeout=2)
            conn.row_factory = sqlite3.Row
            out['days'] = [dict(row) for row in conn.execute(
                'SELECT day, status, logfiles, cdr_rows, calls, last_run_id, message FROM days ORDER BY day DESC LIMIT 90')]
            conn.close()
        except sqlite3.Error:
            pass
    return out
