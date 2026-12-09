"""Settings of the RadioLogs RCA runner: radiologs_rca_settings.json, passwords included.

Every relative path in the settings is relative to the folder of the package (the folder that holds
radiologs_rca/, radiologs_rca_runner/ and radiologs_rca_settings.json), so the package can be copied anywhere.

The passwords of the download server and of the database are kept in plain text in radiologs_rca_settings.json
(download.password, database.password), where the settings window writes them. They are read, in this order, from:
  1. the environment variable named in the settings (download.password_env, database.password_env), when it is set;
  2. the password of radiologs_rca_settings.json;
  3. radiologs_rca_secrets.json, which earlier versions of the settings window wrote (encrypted with DPAPI on Windows).
"""
from __future__ import annotations

import base64
import copy
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SETTINGS_VERSION = 1
CONTRACT_VERSION = 1
# The package folder: next to RadioLogsRCA.exe when the settings window runs as an executable, else above this file.
PACKAGE_ROOT = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent.parent


def package_python() -> str:
    """The Python of the package (.venv made by windows/install.ps1), else the one running this code."""
    for candidate in (PACKAGE_ROOT / '.venv' / 'Scripts' / 'python.exe', PACKAGE_ROOT / '.venv' / 'bin' / 'python'):
        if candidate.is_file():
            return str(candidate)
    return '' if getattr(sys, 'frozen', False) else sys.executable


def console_executable() -> str:
    """The executable with a console: RadioLogsRCA_cli.exe beside the window on Windows, else the executable itself."""
    cli = Path(sys.executable).with_name('RadioLogsRCA_cli.exe')
    return str(cli) if cli.is_file() else sys.executable


def runner_command() -> list[str]:
    """How to start the runner (followed by its options, such as --once)."""
    if getattr(sys, 'frozen', False):
        return [console_executable(), 'run']
    return [package_python() or sys.executable, str(PACKAGE_ROOT / 'radiologs_rca_runner' / 'radiologs_rca_run.py')]
SETTINGS_FILE = 'radiologs_rca_settings.json'
SECRETS_FILE = 'radiologs_rca_secrets.json'

DEFAULTS: dict[str, Any] = {
    'settings_version': SETTINGS_VERSION,
    'paths': {
        'cdr_dir': 'data/CDR',
        'logs_dir': 'data/LOGFILES',
        'work_dir': 'data/work',
        'output_dir': 'data/OUTPUT',
    },
    'pipeline': {
        # The folder of the versions of the RCA logic (radiologs_rca/V1.1, radiologs_rca/V1.2…), or one version folder.
        'dir': 'radiologs_rca',
        # The version run: latest (the highest one) or its name (V1.1, V1.2…).
        'version': 'latest',
        # The RCA rules; empty = the radiologs_rca_config.json of the version run.
        'config': '',
        # Python that runs the pipeline; empty = the Python running this runner.
        'python': '',
        # Build the KMZ files again from the merged data when the pipeline left none: auto, always or never.
        'rebuild_kmz': 'auto',
        # Also rebuild OUTPUT/_MERGED (every day processed so far) after each run.
        'merge_all_days': True,
    },
    'download': {
        # The drive test logs are downloaded from a server holding one folder per day under remote_base
        # (/CDR/2026-11-18/...): only the days with failed or dropped calls in the CDR that are not processed yet.
        'enabled': False,
        'protocol': 'ftp_then_sftp',  # ftp_then_sftp, sftp or ftp
        'host': '',
        'ftp_port': 21,
        'sftp_port': 22,
        'username': '',
        'password': '',
        'password_env': 'RADIOLOGS_RCA_DOWNLOAD_PASSWORD',
        'key_file': '',
        # The folder holding the campaign folders (each with its folder of day folders), or the day folders themselves.
        'remote_base': '/',
        # Optional: a remote folder of CDR files, downloaded before each cycle into the CDR folder.
        'remote_cdr_dir': '',
        'cdr_pattern': '*.csv',
        # Delete the downloaded logs of a day once it is processed (a day processed again is downloaded again).
        'delete_logs_after_processing': True,
        # Download only the logfiles (.sqc) holding the failed calls of the CDR, not every logfile of the day.
        'only_failed_call_logs': True,
        # The download script. Placeholders: {python}, {package}, {job_file}. It reads the job file (see
        # radiologs_rca_download/README.md) and leaves the day folders in the logfiles folder.
        'command': ['{python}', '{package}/radiologs_rca_download/radiologs_rca_download.py', '--job', '{job_file}'],
        'timeout_minutes': 180,
    },
    'output': {
        'folder': True,
        'keep_runs': 60,
        'keep_staged_days': 7,
    },
    'database': {
        'enabled': False,
        'host': '',
        'port': 1433,
        'database': 'DT_RCA',
        'username': 'dt-analyzer',
        'password': '',
        'password_env': 'RADIOLOGS_RCA_DB_PASSWORD',
        'encrypt': 'mandatory',
        'trust_server_certificate': True,
        'login_timeout_s': 15,
        'batch_rows': 5000,
    },
    'schedule': {
        # manual: only --once; nightly: --watch runs once a day at nightly_at; watch: every poll_minutes and nightly.
        'mode': 'watch',
        'poll_minutes': 15,
        'nightly_at': '02:00',
        # A day is processed only when none of its logfiles changed for this long.
        'settle_minutes': 10,
        # Process a day again when its logfiles, the CDR files or the RCA rules change.
        'reprocess_on_change': True,
        # Only the days of the last max_days_back days are processed (0: every day of the CDR files).
        'max_days_back': 30,
    },
}


def deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def settings_path(path: str | os.PathLike[str] | None = None) -> Path:
    return Path(path).resolve() if path else PACKAGE_ROOT / SETTINGS_FILE


def load_settings(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    file = settings_path(path)
    data: dict[str, Any] = {}
    if file.is_file():
        data = json.loads(file.read_text(encoding='utf-8-sig'))
    settings = deep_merge(DEFAULTS, data)
    settings['_file'] = str(file)
    return settings


def save_settings(settings: dict[str, Any], path: str | os.PathLike[str] | None = None) -> Path:
    file = settings_path(path or settings.get('_file'))
    data = {key: value for key, value in settings.items() if not key.startswith('_')}
    data['settings_version'] = SETTINGS_VERSION
    _write_json(file, data)
    return file


def resolve(settings: dict[str, Any], value: str) -> Path:
    """A path of the settings: absolute as given, relative to the package folder otherwise."""
    path = Path(os.path.expandvars(os.path.expanduser(str(value or ''))))
    return path if path.is_absolute() else (PACKAGE_ROOT / path).resolve()


LOGIC_SCRIPT = 'radiologs_rca_cdr_pipeline.py'


def _version_key(name: str) -> tuple:
    return tuple(int(part) if part.isdigit() else part for part in re.findall(r'\d+|[A-Za-z]+', name))


def logic_versions(folder: Path) -> list[str]:
    """The versions of the RCA logic in a folder (its sub folders holding the pipeline), oldest first."""
    if not folder.is_dir():
        return []
    return sorted((path.name for path in folder.iterdir() if (path / LOGIC_SCRIPT).is_file()), key=_version_key)


def logic_dir(settings: dict[str, Any]) -> Path:
    """The folder of the version of the RCA logic run (the folder itself when it holds the pipeline)."""
    base = resolve(settings, settings['pipeline']['dir'])
    if (base / LOGIC_SCRIPT).is_file():
        return base
    versions = logic_versions(base)
    wanted = str(settings['pipeline'].get('version') or 'latest')
    if wanted == 'latest':
        return base / versions[-1] if versions else base
    return base / wanted


def rules_path(settings: dict[str, Any]) -> Path:
    """The RCA rules: the file of the settings, else the one of the version run."""
    config = settings['pipeline'].get('config')
    return resolve(settings, config) if config else logic_dir(settings) / 'radiologs_rca_config.json'


def validate(settings: dict[str, Any]) -> list[str]:
    """Problems that stop a run, in plain words (empty when the settings can run)."""
    problems = []
    pipeline_dir = logic_dir(settings)
    for name in ('radiologs_rca_cdr_pipeline.py', 'radiologs_rca_aggregation.py'):
        if not (pipeline_dir / name).is_file():
            problems.append(f'The pipeline folder {pipeline_dir} has no {name}.')
    if not rules_path(settings).is_file():
        problems.append(f'The RCA rules file {settings["pipeline"]["config"]} does not exist.')
    download = settings['download']
    if download['enabled']:
        if not download['host'] or not download['username']:
            problems.append('The download is on but its host or user is empty.')
        if download['protocol'] not in ('ftp_then_sftp', 'sftp', 'ftp'):
            problems.append('The download protocol must be ftp_then_sftp, sftp or ftp.')
        if not download.get('command'):
            problems.append('The download is on but no download command is set.')
    database = settings['database']
    if database['enabled'] and (not database['host'] or not database['database'] or not database['username']):
        problems.append('Database output is on but its host, database or user is empty.')
    if not settings['output']['folder'] and not database['enabled']:
        problems.append('Choose at least one output: the folder or the database.')
    if settings['schedule']['mode'] not in ('manual', 'nightly', 'watch'):
        problems.append('The schedule mode must be manual, nightly or watch.')
    if settings['pipeline']['rebuild_kmz'] not in ('auto', 'always', 'never'):
        problems.append('Rebuild KMZ must be auto, always or never.')
    return problems


# --- secrets ------------------------------------------------------------------------------------------------------

def _secrets_file(settings: dict[str, Any]) -> Path:
    return settings_path(settings.get('_file')).with_name(SECRETS_FILE)


def get_secret(settings: dict[str, Any], name: str) -> str:
    """The password of 'download' or 'database': its environment variable, else the settings file, else the secrets
    file of earlier versions."""
    env = str(settings.get(name, {}).get('password_env') or '')
    if env and os.environ.get(env):
        return os.environ[env]
    if settings.get(name, {}).get('password'):
        return str(settings[name]['password'])
    file = _secrets_file(settings)
    if not file.is_file():
        return ''
    stored = json.loads(file.read_text(encoding='utf-8')).get(name, '')
    return _unprotect(stored) if stored else ''


def set_secret(settings: dict[str, Any], name: str, value: str) -> None:
    """The password in the settings file (plain text, as chosen for this deployment)."""
    settings[name]['password'] = value
    save_settings(settings, settings.get('_file'))
    file = _secrets_file(settings)
    if file.is_file():
        data = json.loads(file.read_text(encoding='utf-8'))
        if data.pop(name, None) is not None:
            _write_json(file, data)


def _set_protected_secret(settings: dict[str, Any], name: str, value: str) -> None:
    file = _secrets_file(settings)
    data = json.loads(file.read_text(encoding='utf-8')) if file.is_file() else {}
    if value:
        data[name] = _protect(value)
    else:
        data.pop(name, None)
    _write_json(file, data)


def has_secret(settings: dict[str, Any], name: str) -> bool:
    return bool(get_secret(settings, name))


def _protect(text: str) -> str:
    raw = text.encode('utf-8')
    if sys.platform == 'win32':
        return 'dpapi:' + base64.b64encode(_dpapi(raw, protect=True)).decode('ascii')
    return 'b64:' + base64.b64encode(raw).decode('ascii')


def _unprotect(stored: str) -> str:
    kind, _, payload = stored.partition(':')
    raw = base64.b64decode(payload)
    if kind == 'dpapi':
        return _dpapi(raw, protect=False).decode('utf-8')
    return raw.decode('utf-8')


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in, blob_out = Blob(len(data), buffer), Blob()
    local_machine = 0x4
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    args = (ctypes.byref(blob_in), None, None, None, None, local_machine, ctypes.byref(blob_out)) if protect else \
        (ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
    if not call(*args):
        raise OSError('Windows could not read the stored password (DPAPI). Enter it again in the settings window.')
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _write_json(file: Path, data: dict[str, Any]) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(file.suffix + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    os.replace(tmp, file)
