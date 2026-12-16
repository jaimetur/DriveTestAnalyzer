"""The customers of the platform, and what belongs to each (ticket #244): nothing of one is ever seen from another.

A **workspace** and the **client of a tool** (a deployment of GenBox, ETNA, ATAS…) belong to one customer. From that:

- a tool reads, opens, claims and is told of the hand-offs of its own customer only, whatever its type: the ETNA of one
  customer never sees those of the ETNA of another;
- a user enters a tool of a customer when the tool was given to them **and** they can open a workspace of that customer
  (see ``may_enter``); its tokens name the workspaces of that customer only.

What has no customer is shut, never open: a tool without one sees nothing and nobody enters it, and a workspace without
one is seen by no tool. The customer of a workspace goes by its identity (``uid``), so it follows the workspace to
another server. Everything lives in the control database, through ``Repository.global_connection``."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Iterable

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS customer_workspaces (
    workspace_uid TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    assigned_by TEXT NOT NULL DEFAULT '',
    assigned_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_customer_workspaces_customer ON customer_workspaces(customer_id);
"""
# Titles of the tables in Database Management.
TABLE_TITLES = {'customers': 'Customers', 'customer_workspaces': 'Customer Workspaces'}
# Set once the workspaces that were there got their customer.
INITIALIZED_KEY = 'customers_initialized'
SUPER_ADMIN = 'super-admin'


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _connection(repository: Any) -> Any:
    return repository.global_connection()


def _ensure(conn: Any) -> None:
    conn.executescript(SCHEMA_SQL)


def clean_id(name: str) -> str:
    found = re.sub(r'[^a-z0-9]+', '-', str(name or '').strip().casefold()).strip('-')[:40]
    if not found:
        raise ValueError('Give the customer a name with letters or numbers.')
    return found


def every_workspace(core: Any) -> list[dict[str, str]]:
    """The workspaces of this server and of its nodes: their identity, name, id in this server and node ('' here)."""
    from src.modules.nodes import registry
    found = [{'uid': str(item.uid or ''), 'name': str(item.name), 'id': str(item.id), 'node': ''} for item in core.workspace_registry.list()]
    found += [{'uid': item['uid'], 'name': item['name'], 'id': item['id'], 'node': item['node_name']}
              for item in registry.remote_workspaces(core.repository)]
    return [item for item in found if item['uid']]


def initialize(core: Any) -> bool:
    """Once: each workspace there was becomes a customer of its own, with its name (a super-admin renames them, or puts two
    workspaces of one customer together), and each tool that named the workspaces of one customer only is of that one. A
    tool that named none, or those of several, is left without customer: shut until a super-admin says whose it is."""
    from src.modules.integration import store
    from src.modules.nodes import agent
    repository = core.repository
    if agent.is_node() or repository.get_application_state(INITIALIZED_KEY):
        return False  # (A node is told its customers by the portal, see take_from_portal.)
    with _connection(repository) as conn:
        _ensure(conn)
        store.ensure_schema(conn)
        for item in every_workspace(core):
            if conn.execute('SELECT 1 FROM customer_workspaces WHERE workspace_uid = ?', (item['uid'],)).fetchone():
                continue
            customer_id = clean_id(item['name']) if re.search(r'[a-z0-9]', item['name'].casefold()) else f"customer-{item['uid'][:8]}"
            conn.execute('INSERT INTO customers (customer_id, name, created_by, created_at) VALUES (?, ?, ?, ?) '
                         'ON CONFLICT(customer_id) DO NOTHING', (customer_id, item['name'], 'system', _now()))
            conn.execute('INSERT INTO customer_workspaces (workspace_uid, customer_id, assigned_by, assigned_at) VALUES (?, ?, ?, ?)',
                         (item['uid'], customer_id, 'system', _now()))
        of_name: dict[str, set[str]] = {}
        customers_of = {str(row[0]): str(row[1]) for row in conn.execute('SELECT workspace_uid, customer_id FROM customer_workspaces').fetchall()}
        for item in every_workspace(core):
            of_name.setdefault(item['name'], set()).add(customers_of.get(item['uid'], ''))
        for row in conn.execute("SELECT client_id, workspaces_json FROM integration_clients WHERE customer_id = ''").fetchall():
            named = [of_name.get(str(name), {''}) for name in json.loads(row['workspaces_json'] or '[]')]
            owners = set().union(*named) if named else set()
            if len(owners) == 1 and '' not in owners:
                conn.execute('UPDATE integration_clients SET customer_id = ? WHERE client_id = ?', (owners.pop(), row['client_id']))
        for name, owners in of_name.items():
            if len(owners) == 1:
                owner = next(iter(owners))
                conn.execute("UPDATE integration_handoffs SET customer_id = ? WHERE workspace = ? AND customer_id = ''", (owner, name))
    repository.set_application_state(INITIALIZED_KEY, _now())
    return True


def list_customers(core: Any) -> list[dict[str, Any]]:
    """Every customer, by name, with its workspaces and the clients of its tools."""
    from src.modules.integration import store
    initialize(core)
    with _connection(core.repository) as conn:
        _ensure(conn)
        rows = [dict(zip(row.keys(), row)) for row in conn.execute('SELECT * FROM customers ORDER BY name, customer_id').fetchall()]
    owners = owners_of_workspaces(core.repository)
    workspaces = every_workspace(core)
    clients = store.list_clients(core.repository)
    return [{**row, 'workspaces': [item for item in workspaces if owners.get(item['uid']) == row['customer_id']],
             'clients': [{key: item[key] for key in ('client_id', 'tool', 'name', 'active')}
                         for item in clients if item['customer_id'] == row['customer_id']]} for row in rows]


def get_customer(repository: Any, customer_id: str) -> dict[str, Any] | None:
    with _connection(repository) as conn:
        _ensure(conn)
        row = conn.execute('SELECT * FROM customers WHERE customer_id = ?', (str(customer_id),)).fetchone()
    return dict(zip(row.keys(), row)) if row is not None else None


def create_customer(repository: Any, *, name: str, region: str = '', by: str) -> dict[str, Any]:
    customer_id, name = clean_id(name), str(name).strip()[:80]
    with _connection(repository) as conn:
        _ensure(conn)
        if conn.execute('SELECT 1 FROM customers WHERE customer_id = ?', (customer_id,)).fetchone():
            raise ValueError(f'There is already a customer named {name}.')
        conn.execute('INSERT INTO customers (customer_id, name, region, created_by, created_at) VALUES (?, ?, ?, ?, ?)',
                     (customer_id, name, str(region or '').strip()[:60], by, _now()))
    return get_customer(repository, customer_id) or {}


def update_customer(repository: Any, customer_id: str, *, name: str | None = None, region: str | None = None) -> dict[str, list[str]]:
    """Change the name or the region of a customer (its id stays); what changed, for App Events."""
    current = get_customer(repository, customer_id)
    if current is None:
        raise LookupError('The customer does not exist.')
    wanted = {'name': current['name'] if name is None else (str(name).strip()[:80] or current['name']),
              'region': current['region'] if region is None else str(region).strip()[:60]}
    changed = {key: [current[key], value] for key, value in wanted.items() if current[key] != value}
    if changed:
        with _connection(repository) as conn:
            conn.execute('UPDATE customers SET name = ?, region = ? WHERE customer_id = ?', (wanted['name'], wanted['region'], customer_id))
    return changed


def delete_customer(core: Any, customer_id: str) -> dict[str, Any]:
    """Only a customer with nothing left: its workspaces and tools are given to another one, or taken away, first."""
    found = next((item for item in list_customers(core) if item['customer_id'] == customer_id), None)
    if found is None:
        raise LookupError('The customer does not exist.')
    if found['workspaces'] or found['clients']:
        raise ValueError(f"{found['name']} still has workspaces or tools: give them to another customer first.")
    with _connection(core.repository) as conn:
        conn.execute('DELETE FROM customer_workspaces WHERE customer_id = ?', (customer_id,))
        conn.execute('DELETE FROM customers WHERE customer_id = ?', (customer_id,))
    return found


def assign_workspace(core: Any, uid: str, customer_id: str, by: str) -> list[str]:
    """Give a workspace to a customer ('' leaves it without one: no tool sees it); [before, after]. The hand-offs opened on
    it stay of the customer they were opened for: they never change hands."""
    if uid not in {item['uid'] for item in every_workspace(core)}:
        raise LookupError('The workspace does not exist.')
    if customer_id and get_customer(core.repository, customer_id) is None:
        raise LookupError('The customer does not exist.')
    before = owners_of_workspaces(core.repository).get(uid, '')
    if before != customer_id:
        with _connection(core.repository) as conn:
            conn.execute('DELETE FROM customer_workspaces WHERE workspace_uid = ?', (uid,))
            if customer_id:
                conn.execute('INSERT INTO customer_workspaces (workspace_uid, customer_id, assigned_by, assigned_at) VALUES (?, ?, ?, ?)',
                             (uid, customer_id, by, _now()))
    return [before, customer_id]


def owners_of_workspaces(repository: Any) -> dict[str, str]:
    """The customer of each workspace, by the identity of the workspace."""
    with _connection(repository) as conn:
        _ensure(conn)
        return {str(row[0]): str(row[1]) for row in conn.execute('SELECT workspace_uid, customer_id FROM customer_workspaces').fetchall()}


def customer_of_workspace(core: Any, name: str) -> str:
    """The customer of a workspace of this server, by its name ('' without one)."""
    initialize(core)
    workspace = next((item for item in core.workspace_registry.list() if item.name == name), None)
    return owners_of_workspaces(core.repository).get(str(workspace.uid), '') if workspace is not None else ''


def workspaces_of(core: Any, customer_id: str) -> list[str]:
    """The names of the workspaces of a customer on this server (none for no customer)."""
    if not customer_id:
        return []
    initialize(core)
    owners = owners_of_workspaces(core.repository)
    return [item.name for item in core.workspace_registry.list() if owners.get(str(item.uid)) == customer_id]


def workspaces_everywhere(core: Any, client: dict[str, Any], username: str = '', role: str = '') -> list[dict[str, str]]:
    """The workspaces of the customer of a client on every server (those a user can open, when one is given)."""
    customer_id = str(client.get('customer_id') or '')
    if not customer_id:
        return []
    owners = owners_of_workspaces(core.repository)
    return [item for item in every_workspace(core) if owners.get(item['uid']) == customer_id
            and (not client['workspaces'] or item['name'] in client['workspaces'])
            and (not username or role == SUPER_ADMIN or core.repository.user_has_workspace_access(username, item['id']))]


def customers_of_user(core: Any, username: str, role: str) -> set[str]:
    """The customers of a user: those with a workspace, on this server or on a node, they can open."""
    initialize(core)
    owners = owners_of_workspaces(core.repository)
    if role == SUPER_ADMIN:
        with _connection(core.repository) as conn:
            return {str(row[0]) for row in conn.execute('SELECT customer_id FROM customers').fetchall()}
    return {owners[item['uid']] for item in every_workspace(core)
            if item['uid'] in owners and core.repository.user_has_workspace_access(username, item['id'])}


def client_workspaces(core: Any, client: dict[str, Any]) -> list[str]:
    """What the client of a tool may read here: the workspaces of its customer, or those of them it was narrowed to."""
    names = workspaces_of(core, str(client.get('customer_id') or ''))
    return [name for name in names if name in client['workspaces']] if client['workspaces'] else names


def may_enter(core: Any, username: str, role: str, client: dict[str, Any]) -> bool:
    """Whether a user enters this deployment of a tool: the tool is given to them, for this customer, and they can open a
    workspace of it. DT Analyzer itself (the nodes of the portal) has no customer: each workspace says who opens it."""
    from src.modules.integration import tool_access
    if client['tool'] == tool_access.DT_ANALYZER:
        return tool_access.has_tool(core.repository, username, role, client['tool'])
    customer_id = str(client.get('customer_id') or '')
    if not customer_id or not tool_access.has_tool(core.repository, username, role, client['tool']):
        return False
    if role == SUPER_ADMIN:
        return True
    limited = tool_access.customers_of_tool(core.repository, username, client['tool'])
    return (not limited or customer_id in limited) and customer_id in customers_of_user(core, username, role)


def names(repository: Any, ids: Iterable[str] | None = None) -> dict[str, str]:
    with _connection(repository) as conn:
        _ensure(conn)
        found = {str(row[0]): str(row[1]) for row in conn.execute('SELECT customer_id, name FROM customers').fetchall()}
    return found if ids is None else {key: found[key] for key in ids if key in found}


# -- transfers (Users & Access) ------------------------------------------------------------------------------------------

def export_state(repository: Any) -> dict[str, Any]:
    """The customers and the one of each workspace, by its identity."""
    with _connection(repository) as conn:
        _ensure(conn)
        rows = conn.execute('SELECT customer_id, name, region FROM customers ORDER BY customer_id').fetchall()
    return {'customers': [{key: str(row[key]) for key in ('customer_id', 'name', 'region')} for row in rows],
            'customer_workspaces': owners_of_workspaces(repository)}


def import_state(repository: Any, state: dict[str, Any], by: str) -> None:
    """Add the customers that are missing and the customer of the workspaces that have none. Never changes the customer a
    workspace has here: that only a super-admin does, in the panel."""
    with _connection(repository) as conn:
        _ensure(conn)
        for item in state.get('customers') or []:
            if item.get('customer_id') and item.get('name'):
                conn.execute('INSERT INTO customers (customer_id, name, region, created_by, created_at) VALUES (?, ?, ?, ?, ?) '
                             'ON CONFLICT(customer_id) DO NOTHING', (str(item['customer_id']), str(item['name'])[:80], str(item.get('region') or '')[:60], by, _now()))
        known = {str(row[0]) for row in conn.execute('SELECT customer_id FROM customers').fetchall()}
        for uid, customer_id in (state.get('customer_workspaces') or {}).items():
            if customer_id in known:
                conn.execute('INSERT INTO customer_workspaces (workspace_uid, customer_id, assigned_by, assigned_at) VALUES (?, ?, ?, ?) '
                             'ON CONFLICT(workspace_uid) DO NOTHING', (str(uid), customer_id, by, _now()))


# -- the servers of the customers (nodes of the portal) ---------------------------------------------------------------------

# What a node keeps in place of the hash of the secret of a client: nothing signs in with it (the portal gives the tokens).
NO_SECRET = 'portal'


def told_to_node(repository: Any, config_dir: Any, workspace_uids: Iterable[str]) -> dict[str, Any]:
    """What the portal tells a node of the platform: the customers of **its** workspaces and the active clients of their tools,
    so its Integration API serves them itself. Nothing of any other customer, and never the secret of a client."""
    from src.modules.core import secret_store
    from src.modules.integration import store
    owners = {uid: owner for uid, owner in owners_of_workspaces(repository).items() if uid in set(workspace_uids)}
    ids = set(owners.values())
    with _connection(repository) as conn:
        _ensure(conn)
        rows = conn.execute('SELECT customer_id, name, region FROM customers ORDER BY customer_id').fetchall()
        store.ensure_schema(conn)
        secrets = {str(row[0]): str(row[1] or '') for row in conn.execute('SELECT client_id, webhook_secret FROM integration_clients').fetchall()}
    clients = []
    for client in store.list_clients(repository):
        if not client['active'] or not client['customer_id'] or client['customer_id'] not in ids:
            continue
        try:
            webhook_secret = secret_store.decrypt(config_dir, secrets[client['client_id']]) if config_dir and client['webhook_url'] else ''
        except secret_store.SecretUnreadable:
            webhook_secret = ''
        clients.append({**{key: client[key] for key in ('client_id', 'name', 'tool', 'scopes', 'workspaces', 'webhook_url', 'redirect_uris',
                                                        'case_url_template', 'customer_id', 'launch_url')}, 'webhook_secret': webhook_secret})
    return {'customers': [{key: str(row[key]) for key in ('customer_id', 'name', 'region')} for row in rows if str(row['customer_id']) in ids],
            'workspaces': owners, 'clients': clients}


def take_from_portal(repository: Any, config_dir: Any, told: dict[str, Any]) -> None:
    """Put what the portal says in place of what this node had: a customer, a workspace or a tool it no longer names is gone
    here too. How far the webhooks of each client were delivered is of this node, and stays."""
    from src.modules.core import secret_store
    from src.modules.integration import store
    with _connection(repository) as conn:
        _ensure(conn)
        store.ensure_schema(conn)
        conn.execute('DELETE FROM customers')
        conn.execute('DELETE FROM customer_workspaces')
        for item in told.get('customers') or []:
            conn.execute('INSERT INTO customers (customer_id, name, region, created_by, created_at) VALUES (?, ?, ?, ?, ?)',
                         (str(item['customer_id']), str(item['name']), str(item.get('region') or ''), 'portal', _now()))
        for uid, customer_id in (told.get('workspaces') or {}).items():
            conn.execute('INSERT INTO customer_workspaces (workspace_uid, customer_id, assigned_by, assigned_at) VALUES (?, ?, ?, ?)',
                         (str(uid), str(customer_id), 'portal', _now()))
        cursors = {str(row[0]): int(row[1] or 0) for row in conn.execute('SELECT client_id, webhook_cursor FROM integration_clients').fetchall()}
        conn.execute('DELETE FROM integration_clients')
        for item in told.get('clients') or []:
            secret = str(item.get('webhook_secret') or '')
            conn.execute('INSERT INTO integration_clients (client_id, name, tool, secret_hash, scopes, workspaces_json, webhook_url, webhook_secret, '
                         'webhook_cursor, redirect_uris_json, case_url_template, active, created_by, created_at, customer_id, launch_url) '
                         'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)',
                         (item['client_id'], item['name'], item['tool'], NO_SECRET, item['scopes'], json.dumps(item['workspaces']),
                          item['webhook_url'] if secret else '', secret_store.encrypt(config_dir, secret) if secret and config_dir else '',
                          cursors.get(item['client_id'], 0), json.dumps(item['redirect_uris']), item['case_url_template'], 'portal', _now(),
                          item['customer_id'], item['launch_url']))
