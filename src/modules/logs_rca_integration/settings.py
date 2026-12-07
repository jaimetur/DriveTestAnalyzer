"""Settings of Logs RCA in DT-Analyzer.

Global (Admin → Logs RCA, admins and super-admins), in the application state ``logs_rca_v1``: where the pipeline runs
(``off``, ``remote`` = another server writing its runs to SQL Server, ``local`` = this server runs the package of
src/modules/logs_rca), the connection to that database, how often new runs are imported, and the settings the local
pipeline runs with (download by FTP/SFTP, folders, schedule). The passwords are stored encrypted with the key of this
server (``secret_store``) and never returned by the views; an empty field keeps the saved one.

Per workspace (Workspace Config → Logs RCA), in the workspace state ``logs_rca_import_v1``: whether the workspace
imports the runs, of which campaigns, and into which inputs (Logs RCA results of Non-Qualified Calls, Layer3 Logs).
The runs a workspace imported are kept in ``logs_rca_imported_runs``.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from src.modules.core import secret_store

STATE_KEY = 'logs_rca_v1'
WORKSPACE_STATE_KEY = 'logs_rca_import_v1'
IMPORTED_STATE_KEY = 'logs_rca_imported_runs'
MODES = ('off', 'remote', 'local')
PROTOCOLS = ('ftp_then_sftp', 'sftp', 'ftp')
SCHEDULES = ('watch', 'nightly', 'manual')
ENCRYPT_MODES = ('mandatory', 'optional')
# Fields the App Events may show (never a password).
LOGGED_FIELDS = ('mode', 'poll_minutes', 'remote.host', 'remote.port', 'remote.database', 'remote.username',
                 'remote.encrypt', 'download.enabled', 'download.protocol', 'download.host', 'download.username',
                 'download.remote_base', 'download.delete_logs_after_processing', 'download.only_failed_call_logs',
                 'schedule.mode', 'schedule.max_days_back')
IMPORTED_KEEP = 200

DEFAULTS: dict[str, Any] = {
    'mode': 'off',
    'poll_minutes': 15,
    'remote': {
        'host': '', 'port': 1433, 'database': 'DT_RCA', 'username': 'dt-analyzer', 'password': '',
        'encrypt': 'mandatory', 'trust_server_certificate': True, 'login_timeout_s': 15,
    },
    'download': {
        'enabled': True, 'protocol': 'ftp_then_sftp', 'host': '136.243.104.203', 'ftp_port': 21, 'sftp_port': 22,
        'username': 'yuriy.kamlov@ep1658', 'password': '', 'remote_base': '/', 'remote_cdr_dir': '',
        'cdr_pattern': '*.csv', 'delete_logs_after_processing': True, 'only_failed_call_logs': True,
    },
    'schedule': {'mode': 'watch', 'nightly_at': '02:00', 'settle_minutes': 10, 'reprocess_on_change': True,
                 'max_days_back': 30},
    'folders': {'root': ''},
}
WORKSPACE_DEFAULTS: dict[str, Any] = {'enabled': False, 'campaigns': [], 'rca': True, 'layer3': True}


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        elif key in out:
            out[key] = value
    return out


def stored(repository: Any) -> dict[str, Any]:
    """The settings as stored (encrypted passwords included)."""
    raw = repository.get_application_state(STATE_KEY)
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return _merge(DEFAULTS, data if isinstance(data, dict) else {})


def view(repository: Any, config_dir: Path) -> dict[str, Any]:
    """The settings for the page: no password, only whether one is saved and readable on this server."""
    settings = stored(repository)
    for section in ('remote', 'download'):
        token = settings[section].pop('password', '')
        settings[section]['password_configured'] = bool(token)
        settings[section]['password_readable'] = secret_store.readable(config_dir, token) if token else False
    return settings


def password(repository: Any, config_dir: Path, section: str) -> str:
    token = stored(repository)[section].get('password') or ''
    return secret_store.decrypt(config_dir, token) if token else ''


def _int(value: Any, default: int, low: int, high: int, label: str) -> int:
    try:
        number = int(str(value).strip()) if str(value or '').strip() else default
    except ValueError:
        raise ValueError(f'{label} must be a whole number.')
    if not low <= number <= high:
        raise ValueError(f'{label} must be between {low} and {high}.')
    return number


def save(repository: Any, config_dir: Path, form: dict[str, Any]) -> dict[str, Any]:
    """Validate and store the values of the Admin form. Returns the changes for the App Events (no passwords)."""
    before = stored(repository)
    settings = copy.deepcopy(before)
    mode = str(form.get('mode') or 'off')
    if mode not in MODES:
        raise ValueError('Choose where Logs RCA runs.')
    settings['mode'] = mode
    settings['poll_minutes'] = _int(form.get('poll_minutes'), 15, 1, 1440, 'Check for new runs every (minutes)')
    remote = settings['remote']
    remote.update(host=str(form.get('remote_host') or '').strip(), database=str(form.get('remote_database') or '').strip(),
                  username=str(form.get('remote_username') or '').strip(),
                  port=_int(form.get('remote_port'), 1433, 1, 65535, 'Port'),
                  login_timeout_s=_int(form.get('remote_login_timeout'), 15, 1, 120, 'Login timeout'),
                  trust_server_certificate=bool(form.get('remote_trust_server_certificate')))
    encrypt = str(form.get('remote_encrypt') or 'mandatory')
    remote['encrypt'] = encrypt if encrypt in ENCRYPT_MODES else 'mandatory'
    download = settings['download']
    protocol = str(form.get('download_protocol') or 'ftp_then_sftp')
    if protocol not in PROTOCOLS:
        raise ValueError('Choose FTP then SFTP, SFTP or FTP.')
    download.update(enabled=bool(form.get('download_enabled')), protocol=protocol,
                    host=str(form.get('download_host') or '').strip(), username=str(form.get('download_username') or '').strip(),
                    ftp_port=_int(form.get('download_ftp_port'), 21, 1, 65535, 'FTP port'),
                    sftp_port=_int(form.get('download_sftp_port'), 22, 1, 65535, 'SFTP port'),
                    remote_base=str(form.get('download_remote_base') or '').strip() or '/',
                    remote_cdr_dir=str(form.get('download_remote_cdr_dir') or '').strip(),
                    cdr_pattern=str(form.get('download_cdr_pattern') or '*.csv').strip() or '*.csv',
                    delete_logs_after_processing=bool(form.get('download_delete_logs')),
                    only_failed_call_logs=bool(form.get('download_only_failed')))
    schedule = settings['schedule']
    schedule_mode = str(form.get('schedule_mode') or 'watch')
    if schedule_mode not in SCHEDULES:
        raise ValueError('Choose watch, nightly or manual.')
    nightly = str(form.get('schedule_nightly_at') or '02:00').strip()
    if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', nightly):
        raise ValueError('Nightly at must be a time as HH:MM.')
    schedule.update(mode=schedule_mode, nightly_at=nightly,
                    settle_minutes=_int(form.get('schedule_settle_minutes'), 10, 0, 1440, 'Day ready after'),
                    reprocess_on_change=bool(form.get('schedule_reprocess_on_change')),
                    max_days_back=_int(form.get('schedule_max_days_back'), 30, 0, 3650, 'Days back to process'))
    settings['folders']['root'] = str(form.get('folders_root') or '').strip()
    for section, field in (('remote', 'remote_password'), ('download', 'download_password')):
        if form.get(f'clear_{field}'):
            settings[section]['password'] = ''
        elif str(form.get(field) or ''):
            settings[section]['password'] = secret_store.encrypt(config_dir, str(form[field]))
    if mode == 'remote' and (not remote['host'] or not remote['database'] or not remote['username']):
        raise ValueError('Give the host, database and user of the Logs RCA database.')
    if mode == 'local' and download['enabled'] and (not download['host'] or not download['username']):
        raise ValueError('Give the host and user of the download server, or turn the download off.')
    repository.set_application_state(STATE_KEY, json.dumps(settings))
    return changes(before, settings)


def changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    def get(data: dict[str, Any], path: str) -> Any:
        for part in path.split('.'):
            data = data.get(part, {}) if isinstance(data, dict) else {}
        return data
    out = {path: [get(before, path), get(after, path)] for path in LOGGED_FIELDS if get(before, path) != get(after, path)}
    for section in ('remote', 'download'):
        if before[section].get('password') != after[section].get('password'):
            out[f'{section}.password'] = 'changed'
    return out


# --- per workspace ---------------------------------------------------------------------------------------------------

def workspace_settings(task_repository: Any) -> dict[str, Any]:
    raw = task_repository.get_workspace_state(WORKSPACE_STATE_KEY)
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return _merge(WORKSPACE_DEFAULTS, data if isinstance(data, dict) else {})


def save_workspace_settings(task_repository: Any, form: dict[str, Any]) -> dict[str, Any]:
    campaigns = [item.strip() for item in re.split(r'[,;\n]', str(form.get('campaigns') or '')) if item.strip()]
    settings = {'enabled': bool(form.get('enabled')), 'campaigns': sorted(set(campaigns), key=str.casefold),
                'rca': bool(form.get('rca')), 'layer3': bool(form.get('layer3'))}
    task_repository.set_workspace_state(WORKSPACE_STATE_KEY, json.dumps(settings))
    return settings


def imported_runs(task_repository: Any) -> list[dict[str, Any]]:
    raw = task_repository.get_workspace_state(IMPORTED_STATE_KEY)
    try:
        data = json.loads(raw) if raw else []
    except ValueError:
        data = []
    return data if isinstance(data, list) else []


def record_import(task_repository: Any, entry: dict[str, Any]) -> None:
    runs = [item for item in imported_runs(task_repository) if item.get('run_id') != entry.get('run_id')]
    runs.insert(0, {**entry, 'imported_at': datetime.now().replace(microsecond=0).isoformat()})
    task_repository.set_workspace_state(IMPORTED_STATE_KEY, json.dumps(runs[:IMPORTED_KEEP]))
