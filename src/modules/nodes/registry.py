"""The nodes a portal knows: their address, their client (the secret they call with), their workspaces and their last
contact, in the control database; and the accounts each one is told of (see the package).

A workspace of a node has the id ``node:<identity>`` in the portal, so Users & Access gives it to users and Workspace
Groups as any other."""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Iterable

PREFIX = 'node:'
# A node calls every HEARTBEAT_SECONDS; after OFFLINE_SECONDS without a call it counts as not answering.
HEARTBEAT_SECONDS = 15
OFFLINE_SECONDS = 60
# The accounts of the portal are read at most this often for all its nodes together.
ACCOUNTS_SECONDS = 10.0
# What a node gets for the password of an account: nothing signs in with it (the passwords never leave the portal).
NO_PASSWORD = 'portal'
SIGN_OUTS_KEPT = 2000
SCHEMA = """
CREATE TABLE IF NOT EXISTS deployment_nodes (
    node_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    client_id TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    version TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS deployment_node_workspaces (
    uid TEXT PRIMARY KEY,
    node_id TEXT NOT NULL,
    name TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deployment_node_sign_outs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""
# Titles of the tables in Database Management.
TABLE_TITLES = {
    'deployment_nodes': 'Deployment Nodes',
    'deployment_node_workspaces': 'Deployment Node Workspaces',
    'deployment_node_sign_outs': 'Deployment Node Sign Outs',
    'deployment_moves': 'Deployment Moves',
}

_ready: set[str] = set()
_accounts: dict[str, tuple[float, dict[str, Any]]] = {}
_guard = Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def ensure_schema(repository: Any, conn: Any) -> None:
    key = str(repository.global_db_path)
    if key in _ready and conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'deployment_nodes'").fetchone():
        return
    conn.executescript(SCHEMA)
    _ready.add(key)


def workspace_key(uid: str) -> str:
    """The id of a workspace of a node in the portal."""
    return f'{PREFIX}{uid}'


def clean_url(value: str) -> str:
    """The address of a node as it is kept; ValueError when users could not be sent to it."""
    url = str(value or '').strip().rstrip('/')
    if not re.fullmatch(r'https?://[A-Za-z0-9.\-\[\]:]+', url):
        raise ValueError('The address of the node must be like https://dta.example.com or https://10.1.2.3:8443, without a path.')
    return url


def clean_id(value: str) -> str:
    node_id = re.sub(r'[^a-z0-9]+', '-', str(value or '').strip().casefold()).strip('-')[:40]
    if not node_id:
        raise ValueError('Give the node a name with letters or numbers.')
    return node_id


def _node(row: Any) -> dict[str, Any]:
    node = dict(zip(row.keys(), row))
    try:
        node['state'] = json.loads(node.pop('state_json') or '{}')
    except ValueError:
        node['state'] = {}
    seen = node['last_seen_at']
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(seen)).total_seconds() if seen else None
    node['active'] = bool(node['active'])
    node['seconds_since_seen'] = None if age is None else max(0, int(age))
    node['status'] = 'off' if not node['active'] else 'waiting' if age is None else 'online' if age <= OFFLINE_SECONDS else 'offline'
    return node


def list_nodes(repository: Any) -> list[dict[str, Any]]:
    """Every node with its workspaces, by name."""
    with repository.global_connection() as conn:
        ensure_schema(repository, conn)
        nodes = [_node(row) for row in conn.execute('SELECT * FROM deployment_nodes ORDER BY name, node_id').fetchall()]
        workspaces = [dict(zip(row.keys(), row)) for row in conn.execute(
            'SELECT uid, node_id, name, size_bytes FROM deployment_node_workspaces ORDER BY name').fetchall()]
    for node in nodes:
        node['workspaces'] = [item for item in workspaces if item['node_id'] == node['node_id']]
    return nodes


def get_node(repository: Any, *, node_id: str = '', client_id: str = '') -> dict[str, Any] | None:
    with repository.global_connection() as conn:
        ensure_schema(repository, conn)
        row = conn.execute('SELECT * FROM deployment_nodes WHERE node_id = ? OR (client_id = ? AND client_id <> \'\')',
                           (node_id, client_id)).fetchone()
    return _node(row) if row is not None else None


def remote_workspaces(repository: Any) -> list[dict[str, Any]]:
    """The workspaces of the active nodes: their id in the portal, identity, name, size and node."""
    found = []
    for node in list_nodes(repository):
        if node['active']:
            found += [{'id': workspace_key(item['uid']), 'uid': item['uid'], 'name': item['name'], 'size_bytes': int(item['size_bytes']),
                       'node_id': node['node_id'], 'node_name': node['name'], 'node_url': node['url'], 'status': node['status']}
                      for item in node['workspaces']]
    return found


def accessible_remote_workspaces(repository: Any, username: str, role: str) -> list[dict[str, Any]]:
    """The workspaces of the nodes a user may open."""
    workspaces = remote_workspaces(repository)
    if role == 'super-admin' or not workspaces:
        return workspaces
    return [item for item in workspaces if repository.user_has_workspace_access(username, item['id'])]


def create_node(repository: Any, config_dir: Any, *, name: str, url: str, created_by: str) -> tuple[dict[str, Any], str]:
    """Register a node; returns it with the secret it calls with (shown once, kept only as a hash by its client)."""
    from src.modules.integration import store
    from src.modules.integration.tool_access import DT_ANALYZER
    url, node_id = clean_url(url), clean_id(name)
    if get_node(repository, node_id=node_id) is not None:
        raise ValueError(f'There is already a node named {name}.')
    client_id = f'dta-node-{node_id}'
    secret = store.create_client(repository, config_dir, client_id=client_id, name=f'DT Analyzer node · {name}', tool=DT_ANALYZER,
                                 created_by=created_by, redirect_uris=[f'{url}/node/callback'])
    with repository.global_connection() as conn:
        ensure_schema(repository, conn)
        conn.execute('INSERT INTO deployment_nodes (node_id, name, url, client_id, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)',
                     (node_id, str(name).strip(), url, client_id, created_by, _now()))
    return get_node(repository, node_id=node_id) or {}, secret


def update_node(repository: Any, node_id: str, *, name: str | None = None, url: str | None = None,
                active: bool | None = None) -> dict[str, Any] | None:
    from src.modules.integration import store
    node = get_node(repository, node_id=node_id)
    if node is None:
        return None
    changes: dict[str, Any] = {}
    if name is not None and name.strip():
        changes['name'] = name.strip()
    if url is not None:
        changes['url'] = clean_url(url)
        store.update_client(repository, node['client_id'], redirect_uris=[f"{changes['url']}/node/callback"])
    if active is not None:
        changes['active'] = 1 if active else 0
        store.update_client(repository, node['client_id'], active=active)
    if changes:
        with repository.global_connection() as conn:
            conn.execute(f"UPDATE deployment_nodes SET {', '.join(f'{key} = ?' for key in changes)} WHERE node_id = ?",
                         [*changes.values(), node_id])
    return get_node(repository, node_id=node_id)


def new_secret(repository: Any, node_id: str) -> str:
    from src.modules.integration import store
    node = get_node(repository, node_id=node_id)
    if node is None:
        raise ValueError('The node is no longer registered.')
    return str(store.update_client(repository, node['client_id'], rotate_secret=True) or '')


def delete_node(repository: Any, node_id: str) -> dict[str, Any] | None:
    """Forget a node: its workspaces stay on it, whole, but nobody enters it through this portal any more."""
    from src.modules.integration import store
    node = get_node(repository, node_id=node_id)
    if node is None:
        return None
    store.update_client(repository, node['client_id'], active=False)
    with repository.global_connection() as conn:
        conn.execute('DELETE FROM deployment_node_workspaces WHERE node_id = ?', (node_id,))
        conn.execute('DELETE FROM deployment_nodes WHERE node_id = ?', (node_id,))
        conn.execute('DELETE FROM integration_clients WHERE client_id = ?', (node['client_id'],))
    return node


def record_sign_out(repository: Any, username: str) -> None:
    """A user signed out everywhere: the nodes end its sessions at their next call (nothing to tell without nodes)."""
    with repository.global_connection() as conn:
        ensure_schema(repository, conn)
        if not conn.execute('SELECT 1 FROM deployment_nodes WHERE active = 1 LIMIT 1').fetchone():
            return
        conn.execute('INSERT INTO deployment_node_sign_outs (username, created_at) VALUES (?, ?)', (username, _now()))
        conn.execute('DELETE FROM deployment_node_sign_outs WHERE id <= (SELECT MAX(id) FROM deployment_node_sign_outs) - ?',
                     (SIGN_OUTS_KEPT,))


def _every_account(repository: Any) -> dict[str, Any]:
    """The accounts of the portal with what each may open, read once in ACCOUNTS_SECONDS for all the nodes: with many
    nodes and thousands of accounts, reading them at each call would be most of the work of the portal."""
    from src.modules.integration import tool_access
    key = str(repository.global_db_path)
    with _guard:
        kept = _accounts.get(key)
        if kept is not None and time.monotonic() - kept[0] < ACCOUNTS_SECONDS:
            return kept[1]
        workspaces = {item['id']: item for item in remote_workspaces(repository)}
        # (By identity: two nodes may have a workspace of the same name.)
        payload = repository.users_access_payload({key_: item['uid'] for key_, item in workspaces.items()},
                                                  {key_: item['uid'] for key_, item in workspaces.items()})
        payload['tools'], payload['tools_enforced'] = tool_access.tools_told(repository), tool_access.enforced(repository)
        _accounts[key] = (time.monotonic(), payload)
        return payload


def forget_accounts() -> None:
    """The accounts are read again at the next call of a node (an access or an account changed)."""
    with _guard:
        _accounts.clear()


def accounts_of(repository: Any, node_id: str, config_dir: Any = None) -> dict[str, Any]:
    """What a node is told: the accounts that may open one of its workspaces (and the super-admins), with their Modules
    Profiles, Workspace Groups and tools, without their passwords; the others, unknown to it, cannot enter. And the
    customers of its workspaces with their tools (customers.told_to_node), never those of another customer."""
    from src.modules.integration import customers
    payload = _every_account(repository)
    own = {item['uid'] for item in remote_workspaces(repository) if item['node_id'] == node_id}
    groups = [{**group, 'workspaces': [uid for uid in group['workspaces'] if uid in own]} for group in payload['workspace_groups']]
    groups = [group for group in groups if group['workspaces']]
    names = {group['name'] for group in groups}
    users = []
    for user in payload['users']:
        workspaces = [uid for uid in user['workspaces'] if uid in own]
        member = [name for name in user['workspace_groups'] if name in names]
        if user['active'] and (workspaces or member or user['role'] == 'super-admin'):
            # (Not its last sign-in: it changes at every one, and each node keeps its own.)
            users.append({**{key: value for key, value in user.items() if key != 'last_login_at'},
                          'password_hash': NO_PASSWORD, 'workspaces': workspaces, 'workspace_groups': member,
                          'tools': payload['tools'].get(str(user['username']).casefold(), {})})
    profiles = {user['modules_profile'] for user in users}
    return {'workspace_identities': {uid: uid for uid in own}, 'workspace_groups': groups, 'users': users,
            'modules_profiles': [item for item in payload['modules_profiles'] if item['name'] in profiles or item['default']],
            'tools_enforced': payload['tools_enforced'], 'platform': customers.told_to_node(repository, config_dir, own)}


def fingerprint(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def heartbeat(repository: Any, node: dict[str, Any], message: dict[str, Any], config_dir: Any = None) -> dict[str, Any]:
    """A call of a node: its workspaces and state are kept, and it is told the accounts that may enter it (only when they
    are not those it has) and the users signed out since its last call."""
    node_id, now = node['node_id'], _now()
    reported = {}
    for item in message.get('workspaces') or []:
        uid, name = str(item.get('uid') or '').strip(), str(item.get('name') or '').strip()
        if re.fullmatch(r'[0-9a-fA-F-]{16,64}', uid) and name:
            reported[uid] = (name[:200], max(0, int(item.get('size_bytes') or 0)))
    changed = False
    with repository.global_connection() as conn:
        ensure_schema(repository, conn)
        before = {str(row['uid']): (str(row['name']), int(row['size_bytes'])) for row in conn.execute(
            'SELECT uid, name, size_bytes FROM deployment_node_workspaces WHERE node_id = ?', (node_id,)).fetchall()}
        if before != reported:
            changed = set(before) != set(reported)
            # (A workspace another node reports now has moved there: the last one to say it has it keeps it.)
            for uid, (name, size) in reported.items():
                conn.execute('INSERT INTO deployment_node_workspaces (uid, node_id, name, size_bytes, updated_at) VALUES (?, ?, ?, ?, ?) '
                             'ON CONFLICT(uid) DO UPDATE SET node_id = excluded.node_id, name = excluded.name, '
                             'size_bytes = excluded.size_bytes, updated_at = excluded.updated_at', (uid, node_id, name, size, now))
            for uid in set(before) - set(reported):
                conn.execute('DELETE FROM deployment_node_workspaces WHERE uid = ? AND node_id = ?', (uid, node_id))
        state = message.get('state') if isinstance(message.get('state'), dict) else {}
        conn.execute('UPDATE deployment_nodes SET last_seen_at = ?, version = ?, state_json = ? WHERE node_id = ?',
                     (now, str(message.get('version') or '')[:40], json.dumps(state)[:8000], node_id))
        last = int(conn.execute('SELECT COALESCE(MAX(id), 0) FROM deployment_node_sign_outs').fetchone()[0])
        since = message.get('sign_outs_since')
        signed_out = [] if since is None else [str(row[0]) for row in conn.execute(
            'SELECT DISTINCT username FROM deployment_node_sign_outs WHERE id > ?', (int(since),)).fetchall()]
    if changed:
        forget_accounts()
    accounts = accounts_of(repository, node_id, config_dir)
    mark = fingerprint(accounts)
    return {'node': {'id': node_id, 'name': node['name']}, 'every_seconds': HEARTBEAT_SECONDS, 'sign_outs': signed_out,
            'sign_outs_until': last, 'accounts_mark': mark,
            'accounts': None if message.get('accounts_mark') == mark else accounts, 'moves': _moves_asked(repository, node_id)}


def _moves_asked(repository: Any, node_id: str) -> list[dict[str, Any]]:
    from src.modules.nodes import moves
    return moves.asked_of(repository, node_id)


def workspace_names(repository: Any, ids: Iterable[str]) -> dict[str, str]:
    """``<name> · <node>`` of the workspaces of the nodes among ``ids`` (their ids in the portal)."""
    wanted = set(ids)
    return {item['id']: f"{item['name']} · {item['node_name']}" for item in remote_workspaces(repository) if item['id'] in wanted}
