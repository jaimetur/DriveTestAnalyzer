"""The Logs RCA pipeline run by this server (Admin → Logs RCA, In this server).

The package of src/modules/logs_rca runs with the Python of the tool: its runner gets a settings file written from the
Admin settings (folders under the data folder, the download server, the schedule; the password in its environment)
and the RCA rules of this server (a copy of logs_rca_config.json in the configuration folder, edited in Admin, which
travels with the configuration exports and backups).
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

PACKAGE_DIR = Path(__file__).resolve().parent.parent / 'logs_rca'
RUNNER = PACKAGE_DIR / 'logs_rca_runner' / 'logs_rca_run.py'
RUN_LOCK = threading.Lock()


def folders(data_dir: Path, settings: dict[str, Any]) -> dict[str, Path]:
    root = Path(settings['folders'].get('root') or (Path(data_dir) / 'logs-rca'))
    return {'root': root, 'cdr': root / 'CDR', 'logs': root / 'LOGFILES', 'work': root / 'work', 'output': root / 'OUTPUT'}


def rules_path(config_dir: Path) -> Path:
    """The RCA rules of this server, first copied from the package."""
    path = Path(config_dir) / 'logs-rca' / 'logs_rca_config.json'
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PACKAGE_DIR / 'logs_rca' / 'logs_rca_config.json', path)
    return path


def rules(config_dir: Path) -> list[dict[str, Any]]:
    """The rules for the Admin table: section, key, value, unit and description."""
    config = json.loads(rules_path(config_dir).read_text(encoding='utf-8'))
    out = []
    for section, items in config.items():
        if not isinstance(items, dict):
            continue
        for key, item in items.items():
            if isinstance(item, dict) and 'value' in item and not key.startswith('_'):
                out.append({'section': section, 'key': key, 'value': item['value'], 'unit': item.get('unit', ''),
                            'description': item.get('description', ''), 'boolean': isinstance(item['value'], bool)})
    return out


def save_rules(config_dir: Path, form: dict[str, Any]) -> dict[str, Any]:
    """Store the values of the rules form (``rule__<section>__<key>``). Returns the changes."""
    path = rules_path(config_dir)
    config = json.loads(path.read_text(encoding='utf-8'))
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
    if changed:
        path.write_text(json.dumps(config, indent=4, ensure_ascii=False) + '\n', encoding='utf-8')
    return changed


def write_runner_settings(config_dir: Path, data_dir: Path, settings: dict[str, Any]) -> Path:
    paths = folders(data_dir, settings)
    download = settings['download']
    schedule = settings['schedule']
    runner_settings = {
        'settings_version': 1,
        'paths': {'cdr_dir': str(paths['cdr']), 'logs_dir': str(paths['logs']), 'work_dir': str(paths['work']),
                  'output_dir': str(paths['output'])},
        'pipeline': {'dir': str(PACKAGE_DIR / 'logs_rca'), 'config': str(rules_path(config_dir)), 'python': sys.executable,
                     'rebuild_kmz': 'auto', 'merge_all_days': True},
        # The CDRs come from the CDR datasets of the tool (cdr_export), never from the download server.
        'download': {**{key: download[key] for key in ('enabled', 'protocol', 'host', 'ftp_port', 'sftp_port', 'username',
                                                       'remote_base', 'delete_logs_after_processing',
                                                       'only_failed_call_logs')},
                     'remote_cdr_dir': '', 'cdr_pattern': '*.csv',
                     'password': '', 'password_env': 'LOGS_RCA_DOWNLOAD_PASSWORD', 'key_file': '',
                     'command': ['{python}', '{package}/logs_rca_download/logs_rca_download.py', '--job', '{job_file}'],
                     'timeout_minutes': 180},
        'output': {'folder': True, 'keep_runs': 60, 'keep_staged_days': 7},
        'database': {'enabled': False},
        'schedule': {'mode': schedule['mode'], 'poll_minutes': settings['poll_minutes'], 'nightly_at': schedule['nightly_at'],
                     'settle_minutes': schedule['settle_minutes'], 'reprocess_on_change': schedule['reprocess_on_change'],
                     'max_days_back': schedule['max_days_back']},
    }
    path = Path(config_dir) / 'logs-rca' / 'logs_rca_settings.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(runner_settings, indent=2) + '\n', encoding='utf-8')
    for folder in paths.values():
        folder.mkdir(parents=True, exist_ok=True)
    return path


def run(config_dir: Path, data_dir: Path, settings: dict[str, Any], download_password: str, *args: str,
        timeout_s: float = 24 * 3600) -> dict[str, Any]:
    """Run the runner once (``--once`` by default, or ``--check``) and return its exit code and the end of its output.
    One run at a time: a second call while one is going on returns at once."""
    if not RUN_LOCK.acquire(blocking=False):
        return {'code': None, 'output': 'A Logs RCA run is already going on.', 'busy': True}
    try:
        settings_file = write_runner_settings(config_dir, data_dir, settings)
        log_dir = folders(data_dir, settings)['work'] / 'logs'
        log_dir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, LOGS_RCA_DOWNLOAD_PASSWORD=download_password, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
        started = datetime.now().replace(microsecond=0).isoformat()
        result = subprocess.run([sys.executable, str(RUNNER), *(args or ('--once',)), '--settings', str(settings_file)],
                                capture_output=True, text=True, encoding='utf-8', errors='replace', env=env,
                                cwd=str(PACKAGE_DIR), timeout=timeout_s)
        output = (result.stdout or '') + (result.stderr or '')
        (log_dir / 'dt_analyzer_last_run.log').write_text(f'{started} {" ".join(args) or "--once"}\n{output}', encoding='utf-8')
        return {'code': result.returncode, 'output': output[-6000:], 'started_at': started}
    finally:
        RUN_LOCK.release()


def status(data_dir: Path, settings: dict[str, Any]) -> dict[str, Any]:
    """The state the runner keeps (logs_rca_status.json) and its days."""
    import sqlite3
    work = folders(data_dir, settings)['work']
    out: dict[str, Any] = {'state': {}, 'days': []}
    status_file = work / 'logs_rca_status.json'
    if status_file.is_file():
        try:
            out['state'] = json.loads(status_file.read_text(encoding='utf-8'))
        except ValueError:
            pass
    state = work / 'logs_rca_state.sqlite'
    if state.is_file():
        try:
            conn = sqlite3.connect(f'file:{state}?mode=ro', uri=True, timeout=2)
            conn.row_factory = sqlite3.Row
            out['days'] = [dict(row) for row in conn.execute(
                'SELECT day, status, logfiles, cdr_rows, calls, last_run_id, message FROM days ORDER BY day DESC LIMIT 60')]
            conn.close()
        except sqlite3.Error:
            pass
    return out
