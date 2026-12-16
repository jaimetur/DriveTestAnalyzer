"""Settings of RadioLogs RCA in DT-Analyzer.

Per workspace (Workspace Config → RadioLogs RCA, admins and super-admins only), in the workspace state
``radiologs_rca_import_v1``: where its runs come from (``off``, ``remote`` = another server writing its runs to SQL Server,
``local`` = this server runs the package of src/modules/radiologs_rca for it), the connection to that database, the download
server of its drive test logs (FTP/SFTP), its schedule, its campaigns and the inputs it imports (RadioLogs RCA results of
Non-Qualified Calls, Layer3 Logs). Each workspace may use another server: a country's logs are on its own server.
The runs a workspace imported are kept in ``radiologs_rca_imported_runs``.

Global, in the application state ``radiologs_rca_v1`` (no page): only the folder under which each workspace gets its own
folders (empty: ``radiologs-rca`` in the data folder); the settings of earlier builds were moved to the workspaces.

The passwords are stored encrypted with the key of this server (``secret_store``) and never returned by the views; an
empty field keeps the saved one. A workspace moved to another server keeps its settings but its passwords must be given
again there (they cannot be read with another key).
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src.modules.core import secret_store

STATE_KEY = 'radiologs_rca_v1'
STATE_VERSION = 2
WORKSPACE_STATE_KEY = 'radiologs_rca_import_v1'
IMPORTED_STATE_KEY = 'radiologs_rca_imported_runs'
# Application state: when the last check of each workspace that ended had begun.
CHECKS_STATE_KEY = 'radiologs_rca_checks'
MODES = ('off', 'remote', 'local')
PROTOCOLS = ('ftp_then_sftp', 'sftp', 'ftp')
SCHEDULES = ('watch', 'nightly', 'manual')
ENCRYPT_MODES = ('mandatory', 'optional')
DEFAULT_DAYS_BACK = 60
# Fields the App Events may show (never a password).
LOGGED_FIELDS = ('mode', 'poll_minutes', 'logic_version', 'campaigns', 'rca', 'layer3', 'remote.host', 'remote.port', 'remote.database', 'remote.username',
                 'remote.encrypt', 'download.enabled', 'download.protocol', 'download.host', 'download.ftp_port',
                 'download.sftp_port', 'download.username', 'download.remote_base',
                 'download.delete_logs_after_processing', 'download.only_failed_call_logs', 'schedule.mode',
                 'schedule.nightly_at', 'schedule.settle_minutes', 'schedule.reprocess_on_change', 'schedule.max_days_back')
IMPORTED_KEEP = 200

DEFAULT_POLL_MINUTES = 360
DEFAULTS: dict[str, Any] = {'version': STATE_VERSION, 'enabled': True, 'poll_minutes': DEFAULT_POLL_MINUTES, 'folders': {'root': ''}}
WORKSPACE_DEFAULTS: dict[str, Any] = {
    'mode': 'off', 'poll_minutes': DEFAULT_POLL_MINUTES, 'campaigns': [], 'rca': True, 'layer3': True,
    # The version of the RCA logic its pipeline runs: latest (the highest one) or a version (V1.1, V1.2…).
    'logic_version': 'latest',
    'remote': {
        'host': '', 'port': 1433, 'database': 'DT_RCA', 'username': 'dt-analyzer', 'password': '',
        'encrypt': 'mandatory', 'trust_server_certificate': True, 'login_timeout_s': 15,
    },
    'download': {
        'enabled': True, 'protocol': 'ftp_then_sftp', 'host': '', 'ftp_port': 21, 'sftp_port': 22,
        'username': '', 'password': '', 'remote_base': '/', 'remote_cdr_dir': '',
        'cdr_pattern': '*.csv', 'delete_logs_after_processing': True, 'only_failed_call_logs': True,
    },
    'schedule': {'mode': 'watch', 'nightly_at': '02:00', 'settle_minutes': 10, 'reprocess_on_change': True,
                 'max_days_back': DEFAULT_DAYS_BACK},
}
# The application settings before RadioLogs RCA was set per workspace (v1): one source for the whole server.
LEGACY_DEFAULTS: dict[str, Any] = {
    'mode': 'off', 'poll_minutes': 15, 'remote': copy.deepcopy(WORKSPACE_DEFAULTS['remote']),
    'download': {**copy.deepcopy(WORKSPACE_DEFAULTS['download']), 'host': '136.243.104.203',
                 'username': 'yuriy.kamlov@ep1658'},
    'schedule': {**copy.deepcopy(WORKSPACE_DEFAULTS['schedule']), 'max_days_back': 30}, 'folders': {'root': ''},
}


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        elif key in out:
            out[key] = value
    return out


def _load(raw: Any, default: Any) -> Any:
    try:
        data = json.loads(raw) if raw else default
    except ValueError:
        data = default
    return data if isinstance(data, type(default)) else default


def _int(value: Any, default: int, low: int, high: int, label: str) -> int:
    try:
        number = int(str(value).strip()) if str(value or '').strip() else default
    except ValueError:
        raise ValueError(f'{label} must be a whole number.')
    if not low <= number <= high:
        raise ValueError(f'{label} must be between {low} and {high}.')
    return number


def _get(data: dict[str, Any], path: str) -> Any:
    for part in path.split('.'):
        data = data.get(part, {}) if isinstance(data, dict) else {}
    return data


def changes(before: dict[str, Any], after: dict[str, Any], fields: tuple[str, ...] = LOGGED_FIELDS) -> dict[str, Any]:
    out = {path: [_get(before, path), _get(after, path)] for path in fields if _get(before, path) != _get(after, path)}
    for section in ('remote', 'download'):
        if section in before and before[section].get('password') != after[section].get('password'):
            out[f'{section}.password'] = 'changed'
    return out


# --- global: the engine ----------------------------------------------------------------------------------------------

def stored(repository: Any) -> dict[str, Any]:
    """The settings of the server: the folder of RadioLogs RCA."""
    data = _load(repository.get_application_state(STATE_KEY), {})
    return _merge(DEFAULTS, data if data.get('version') == STATE_VERSION else
                  {'poll_minutes': data.get('poll_minutes', 15), 'folders': data.get('folders') or {}})


def migrate(repository: Any, workspaces: list[tuple[Any, Any]]) -> list[tuple[Any, str]]:
    """Once, from the settings of the whole server (v1) to the settings of each workspace: a workspace that imported
    the runs takes the source, download server and schedule the server had (60 days back instead of 30), the others
    stay off. Returns the workspaces that took them, with their mode, for the folders of the pipeline."""
    raw = _load(repository.get_application_state(STATE_KEY), {})
    if raw.get('version') == STATE_VERSION:
        return []
    old = _merge(LEGACY_DEFAULTS, raw)
    moved: list[tuple[Any, str]] = []
    for workspace, task_repository in workspaces:
        data = _load(task_repository.get_workspace_state(WORKSPACE_STATE_KEY), {})
        if 'mode' in data:
            continue
        new = {key: data[key] for key in ('campaigns', 'rca', 'layer3') if key in data}
        if data.get('enabled') and old['mode'] != 'off':
            schedule = dict(old['schedule'])
            if int(schedule.get('max_days_back') or 0) == 30:
                schedule['max_days_back'] = DEFAULT_DAYS_BACK
            new.update(mode=old['mode'], poll_minutes=old['poll_minutes'], remote=old['remote'], download=old['download'],
                       schedule=schedule)
            moved.append((workspace, old['mode']))
        else:
            new['mode'] = 'off'
        task_repository.set_workspace_state(WORKSPACE_STATE_KEY, json.dumps(_merge(WORKSPACE_DEFAULTS, new)))
    repository.set_application_state(STATE_KEY, json.dumps(_merge(DEFAULTS, {
        'poll_minutes': old['poll_minutes'], 'folders': old['folders']})))
    return moved


# --- when the next check is ---------------------------------------------------------------------------------------------

def check_before(settings: dict[str, Any], moment: datetime) -> datetime:
    """The last time a check was due, at ``moment`` or before: every ``poll_minutes`` counted from midnight (360: at 00:00,
    06:00, 12:00 and 18:00), and the nightly time of a pipeline of this server that runs once a day."""
    midnight = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    step = max(1, int(settings['poll_minutes']))
    due = midnight + timedelta(minutes=(moment.hour * 60 + moment.minute) // step * step)
    schedule = settings['schedule']
    if settings['mode'] == 'local' and schedule['mode'] == 'nightly':
        hour, minute = (int(part) for part in schedule['nightly_at'].split(':'))
        nightly = midnight.replace(hour=hour, minute=minute)
        if due < nightly <= moment:
            due = nightly
    return due


def check_due(settings: dict[str, Any], checked_at: str, moment: datetime) -> bool:
    """Whether a check is due: none ended since the last time one was (one missed while the server was stopped, or cut
    by a restart, is made up for)."""
    try:
        return datetime.fromisoformat(checked_at) < check_before(settings, moment)
    except (TypeError, ValueError):
        return True


# --- per workspace ---------------------------------------------------------------------------------------------------

def workspace_stored(task_repository: Any) -> dict[str, Any]:
    """The settings of a workspace as stored (encrypted passwords included), with ``enabled`` = not off."""
    data = _load(task_repository.get_workspace_state(WORKSPACE_STATE_KEY), {})
    if 'mode' not in data:  # not migrated yet: v1 kept only what the workspace imported
        data = {key: data[key] for key in ('campaigns', 'rca', 'layer3') if key in data}
    settings = _merge(WORKSPACE_DEFAULTS, data)
    settings['enabled'] = settings['mode'] != 'off'
    return settings


def workspace_settings(task_repository: Any) -> dict[str, Any]:
    return workspace_stored(task_repository)


def workspace_view(task_repository: Any, config_dir: Path) -> dict[str, Any]:
    """The settings for the page: no password, only whether one is saved and readable on this server."""
    settings = workspace_stored(task_repository)
    for section in ('remote', 'download'):
        token = settings[section].pop('password', '')
        settings[section]['password_configured'] = bool(token)
        settings[section]['password_readable'] = secret_store.readable(config_dir, token) if token else False
    return settings


def workspace_password(task_repository: Any, config_dir: Path, section: str) -> str:
    """The password of the workspace (empty when none is saved or it was saved with the key of another server)."""
    token = workspace_stored(task_repository)[section].get('password') or ''
    if not token or not secret_store.readable(config_dir, token):
        return ''
    return secret_store.decrypt(config_dir, token)


def adopt_package_password(task_repository: Any, config_dir: Path, package_download: dict[str, Any]) -> bool:
    """The password of the download server in the settings of the RadioLogs RCA package saved, encrypted, in a workspace
    that uses that server and has none of its own (each workspace keeps its own passwords). Returns whether it was."""
    host = str(package_download.get('host') or '').strip()
    secret = str(package_download.get('password') or '')
    data = _load(task_repository.get_workspace_state(WORKSPACE_STATE_KEY), {})
    download = data.get('download') if isinstance(data.get('download'), dict) else None
    if not host or not secret or 'mode' not in data or download is None:
        return False
    if download.get('password') or str(download.get('host') or '').strip() != host:
        return False
    download['password'] = secret_store.encrypt(config_dir, secret)
    task_repository.set_workspace_state(WORKSPACE_STATE_KEY, json.dumps(data))
    return True


def save_workspace_settings(task_repository: Any, config_dir: Path, form: dict[str, Any]) -> dict[str, Any]:
    """Validate and store the RadioLogs RCA settings of a workspace. Returns the changes for the App Events (no passwords)."""
    before = workspace_stored(task_repository)
    settings = copy.deepcopy(before)
    mode = str(form.get('mode') or 'off')
    if mode not in MODES:
        raise ValueError('Choose where the RadioLogs RCA runs of this workspace come from.')
    settings['mode'] = mode
    settings['poll_minutes'] = _int(form.get('poll_minutes'), DEFAULT_POLL_MINUTES, 1, 1440, 'Check for new runs every (minutes)')
    campaigns = [item.strip() for item in re.split(r'[,;\n]', str(form.get('campaigns') or '')) if item.strip()]
    settings.update(campaigns=sorted(set(campaigns), key=str.casefold), rca=bool(form.get('rca')),
                    layer3=bool(form.get('layer3')))
    logic_version = str(form.get('logic_version') or 'latest').strip()
    if logic_version != 'latest' and not re.fullmatch(r'V\d+(\.\d+){1,3}', logic_version):
        raise ValueError('Choose the version of the RCA logic (latest, V1.1, V1.2…).')
    settings['logic_version'] = logic_version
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
                    max_days_back=_int(form.get('schedule_max_days_back'), DEFAULT_DAYS_BACK, 0, 3650, 'Days back to process'))
    for section, field in (('remote', 'remote_password'), ('download', 'download_password')):
        if form.get(f'clear_{field}'):
            settings[section]['password'] = ''
        elif str(form.get(field) or ''):
            settings[section]['password'] = secret_store.encrypt(config_dir, str(form[field]))
    if mode == 'remote' and (not remote['host'] or not remote['database'] or not remote['username']):
        raise ValueError('Give the host, database and user of the RadioLogs RCA database.')
    if mode == 'local' and download['enabled'] and (not download['host'] or not download['username']):
        raise ValueError('Give the host and user of the download server, or turn the download off.')
    settings.pop('enabled', None)
    task_repository.set_workspace_state(WORKSPACE_STATE_KEY, json.dumps(settings))
    return changes(before, settings)


def imported_runs(task_repository: Any) -> list[dict[str, Any]]:
    return _load(task_repository.get_workspace_state(IMPORTED_STATE_KEY), [])


def set_runs(task_repository: Any, run_ids: set[str], status: str | None) -> None:
    """Mark imported runs (``deleted``: their data taken out, not imported again by itself) or, with None, forget them
    so that the next import takes them again."""
    runs = []
    for item in imported_runs(task_repository):
        if item.get('run_id') in run_ids:
            if status is None:
                continue
            item = {**item, 'status': status, 'deleted_at': datetime.now().replace(microsecond=0).isoformat()}
        runs.append(item)
    task_repository.set_workspace_state(IMPORTED_STATE_KEY, json.dumps(runs[:IMPORTED_KEEP]))


def record_import(task_repository: Any, entry: dict[str, Any]) -> None:
    runs = [item for item in imported_runs(task_repository) if item.get('run_id') != entry.get('run_id')]
    runs.insert(0, {**entry, 'imported_at': datetime.now().replace(microsecond=0).isoformat()})
    task_repository.set_workspace_state(IMPORTED_STATE_KEY, json.dumps(runs[:IMPORTED_KEEP]))
