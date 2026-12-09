"""The connection profiles of Smart Orchestrator of a workspace (Workspace Config → Smart Orchestrator, admins and
super-admins), kept in the workspace database: each workspace (market) reads its own Smart Orchestrator databases.

Each profile names a SQL Server database of Smart Orchestrator (one per campaign, for example VFUK_DB_5) and how to
reach it. The password is stored encrypted (``secret_store``) and never returned: the views say only whether it is set
and readable on this server. One profile is the default one, used by the features that do not choose another.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

from src.modules.core import secret_store
from src.modules.smart_orchestrator.connector import (
    DEFAULT_LOGIN_TIMEOUT, DEFAULT_PORT, DEFAULT_QUERY_TIMEOUT, ENCRYPT_MODES, ConnectionSettings,
)

STATE_KEY = 'smart_orchestrator_connections_v1'
MAX_PROFILES = 20
# The fields of a profile the App Events may show (never the password).
LOGGED_FIELDS = ('name', 'host', 'port', 'database', 'username', 'encrypt', 'trust_server_certificate',
                 'login_timeout', 'query_timeout', 'is_default')
_HOST_PATTERN = re.compile(r'^[A-Za-z0-9._:\-\[\]]+$')


def _stored(repository: Any) -> dict[str, Any]:
    try:
        stored = json.loads(repository.get_workspace_state(STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    profiles = [profile for profile in stored.get('profiles') or [] if isinstance(profile, dict) and profile.get('id')]
    return {'profiles': profiles, 'default': str(stored.get('default') or '')}


def _write(repository: Any, stored: dict[str, Any]) -> None:
    repository.set_workspace_state(STATE_KEY, json.dumps(stored, sort_keys=True))


def migrate(app_repository: Any, workspaces: list[tuple[Any, Any, bool]]) -> list[str]:
    """Once: the connections kept for the whole server (application database, before they were set per workspace) go
    to the workspaces that use Smart Orchestrator (``workspaces``: workspace, repository, whether it has Smart
    Orchestrator datasets), or to every workspace when none does; a workspace that has connections of its own keeps
    them. The connections of the server are then removed. Returns the names of the workspaces that took them."""
    try:
        stored = json.loads(app_repository.get_application_state(STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    if not isinstance(stored, dict) or not stored.get('profiles'):
        return []
    users = [item for item in workspaces if item[2]] or list(workspaces)
    taken = []
    for workspace, task_repository, _uses in users:
        if task_repository.get_workspace_state(STATE_KEY):
            continue
        task_repository.set_workspace_state(STATE_KEY, json.dumps(stored, sort_keys=True))
        taken.append(str(getattr(workspace, 'name', '')))
    app_repository.set_application_state(STATE_KEY, '')
    return taken


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _switch(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or '').strip().casefold() in {'1', 'true', 'yes', 'on'}


def _default_id(stored: dict[str, Any]) -> str:
    ids = [str(profile['id']) for profile in stored['profiles']]
    return stored['default'] if stored['default'] in ids else (ids[0] if ids else '')


def _view(profile: dict[str, Any], default_id: str, config_dir: Path) -> dict[str, Any]:
    token = str(profile.get('password') or '')
    return {
        'id': str(profile['id']), 'name': str(profile.get('name') or ''), 'host': str(profile.get('host') or ''),
        'port': _int(profile.get('port'), DEFAULT_PORT), 'database': str(profile.get('database') or ''),
        'username': str(profile.get('username') or ''),
        'encrypt': profile.get('encrypt') if profile.get('encrypt') in ENCRYPT_MODES else 'mandatory',
        'trust_server_certificate': bool(profile.get('trust_server_certificate', True)),
        'login_timeout': _int(profile.get('login_timeout'), DEFAULT_LOGIN_TIMEOUT),
        'query_timeout': _int(profile.get('query_timeout'), DEFAULT_QUERY_TIMEOUT),
        'is_default': str(profile['id']) == default_id,
        'password_configured': bool(token),
        'password_readable': secret_store.readable(config_dir, token) if token else False,
        'updated_at': str(profile.get('updated_at') or ''), 'updated_by': str(profile.get('updated_by') or ''),
    }


def profiles(repository: Any, config_dir: Path) -> list[dict[str, Any]]:
    """The profiles (without their password), the default one first."""
    stored = _stored(repository)
    default_id = _default_id(stored)
    views = [_view(profile, default_id, config_dir) for profile in stored['profiles']]
    return sorted(views, key=lambda view: (not view['is_default'], view['name'].casefold()))


def profile(repository: Any, config_dir: Path, profile_id: str) -> dict[str, Any] | None:
    return next((view for view in profiles(repository, config_dir) if view['id'] == str(profile_id)), None)


def _validated(values: dict[str, Any], others: list[dict[str, Any]]) -> dict[str, Any]:
    name = ' '.join(str(values.get('name') or '').split())
    if not name:
        raise ValueError('Give the connection a name.')
    if any(str(other.get('name') or '').casefold() == name.casefold() for other in others):
        raise ValueError(f'There is already a connection named {name}.')
    host = str(values.get('host') or '').strip()
    if not host or not _HOST_PATTERN.match(host):
        raise ValueError('Enter the host name or IP address of the SQL Server of Smart Orchestrator.')
    port = _int(values.get('port'), 0)
    if not 1 <= port <= 65535:
        raise ValueError('The port must be between 1 and 65535.')
    database = str(values.get('database') or '').strip()
    if not database or len(database) > 128:
        raise ValueError('Enter the name of the database (for example VFUK_DB_5).')
    username = str(values.get('username') or '').strip()
    if not username:
        raise ValueError('Enter the user of SQL Server.')
    encrypt = str(values.get('encrypt') or 'mandatory').strip().casefold()
    if encrypt not in ENCRYPT_MODES:
        raise ValueError('Choose Mandatory or Optional encryption.')
    login_timeout = _int(values.get('login_timeout'), DEFAULT_LOGIN_TIMEOUT)
    if not 1 <= login_timeout <= 120:
        raise ValueError('The login timeout must be between 1 and 120 seconds.')
    query_timeout = _int(values.get('query_timeout'), DEFAULT_QUERY_TIMEOUT)
    if not 10 <= query_timeout <= 86400:
        raise ValueError('The query timeout must be between 10 and 86400 seconds.')
    return {'name': name, 'host': host, 'port': port, 'database': database, 'username': username, 'encrypt': encrypt,
            'trust_server_certificate': _switch(values.get('trust_server_certificate')),
            'login_timeout': login_timeout, 'query_timeout': query_timeout}


def save_profile(repository: Any, config_dir: Path, values: dict[str, Any], *, profile_id: str = '',
                 username: str = '', updated_at: str = '') -> dict[str, Any]:
    """Create (no profile_id) or change a profile; an empty password keeps the saved one unless ``clear_password``."""
    stored = _stored(repository)
    existing = next((item for item in stored['profiles'] if str(item['id']) == str(profile_id)), None) if profile_id else None
    if profile_id and existing is None:
        raise ValueError('That connection no longer exists.')
    if existing is None and len(stored['profiles']) >= MAX_PROFILES:
        raise ValueError(f'There can be up to {MAX_PROFILES} connections.')
    others = [item for item in stored['profiles'] if item is not existing]
    record = _validated(values, others)
    password = str(values.get('password') or '')
    if password:
        record['password'] = secret_store.encrypt(config_dir, password)
    elif _switch(values.get('clear_password')) or existing is None:
        record['password'] = ''
    else:
        record['password'] = str(existing.get('password') or '')
    record.update({'id': str(existing['id']) if existing else uuid4().hex[:12],
                   'updated_at': updated_at, 'updated_by': username})
    if existing is None:
        stored['profiles'].append(record)
    else:
        stored['profiles'][stored['profiles'].index(existing)] = record
    # (The first profile is the default one until another is made it.)
    if _switch(values.get('is_default')) or stored['default'] not in {str(item['id']) for item in stored['profiles']}:
        stored['default'] = record['id']
    _write(repository, stored)
    return profile(repository, config_dir, record['id']) or {}


def duplicate_profile(repository: Any, config_dir: Path, profile_id: str, *, username: str = '',
                      updated_at: str = '') -> dict[str, Any]:
    """A copy of a profile, its password included, named "<name> (copy)" (or copy 2, 3…); it is never the default."""
    stored = _stored(repository)
    existing = next((item for item in stored['profiles'] if str(item['id']) == str(profile_id)), None)
    if existing is None:
        raise ValueError('That connection no longer exists.')
    if len(stored['profiles']) >= MAX_PROFILES:
        raise ValueError(f'There can be up to {MAX_PROFILES} connections.')
    names = {str(item.get('name') or '').casefold() for item in stored['profiles']}
    base = f"{existing.get('name') or 'Connection'} (copy"
    name = f'{base})'
    number = 2
    while name.casefold() in names:
        name = f'{base} {number})'
        number += 1
    record = {**existing, 'id': uuid4().hex[:12], 'name': name, 'updated_at': updated_at, 'updated_by': username}
    stored['profiles'].append(record)
    _write(repository, stored)
    return profile(repository, config_dir, record['id']) or {}


def delete_profile(repository: Any, profile_id: str) -> str:
    """Remove a profile; the name it had (the first one left becomes the default if it was)."""
    stored = _stored(repository)
    existing = next((item for item in stored['profiles'] if str(item['id']) == str(profile_id)), None)
    if existing is None:
        raise ValueError('That connection no longer exists.')
    stored['profiles'].remove(existing)
    if stored['default'] == str(existing['id']):
        stored['default'] = str(stored['profiles'][0]['id']) if stored['profiles'] else ''
    _write(repository, stored)
    return str(existing.get('name') or '')


def connection_settings(repository: Any, config_dir: Path, profile_id: str = '',
                        overrides: dict[str, Any] | None = None) -> ConnectionSettings:
    """The settings to connect with a profile (the default one without profile_id), its password decrypted.

    ``overrides`` are the values of the form not saved yet (Test Connection before Save): validated as on save, with
    the saved password when the form leaves it empty.
    """
    stored = _stored(repository)
    wanted = str(profile_id or _default_id(stored))
    existing = next((item for item in stored['profiles'] if str(item['id']) == wanted), None)
    if overrides is None:
        if existing is None:
            raise ValueError('There is no Smart Orchestrator connection in this workspace: add one in Workspace Config → Smart Orchestrator.')
        values = {**existing, 'name': existing.get('name')}
        password = secret_store.decrypt(config_dir, str(existing.get('password') or ''))
    else:
        others = [item for item in stored['profiles'] if item is not existing]
        values = _validated(overrides, others)
        password = str(overrides.get('password') or '')
        if not password and existing is not None and not _switch(overrides.get('clear_password')):
            password = secret_store.decrypt(config_dir, str(existing.get('password') or ''))
    if not password:
        raise ValueError('Enter the password of the user.')
    return ConnectionSettings(
        host=str(values['host']), port=_int(values.get('port'), DEFAULT_PORT), database=str(values['database']),
        username=str(values['username']), password=password,
        encrypt=values.get('encrypt') if values.get('encrypt') in ENCRYPT_MODES else 'mandatory',
        trust_server_certificate=bool(values.get('trust_server_certificate', True)),
        login_timeout=_int(values.get('login_timeout'), DEFAULT_LOGIN_TIMEOUT),
        query_timeout=_int(values.get('query_timeout'), DEFAULT_QUERY_TIMEOUT), name=str(values.get('name') or ''),
    )
