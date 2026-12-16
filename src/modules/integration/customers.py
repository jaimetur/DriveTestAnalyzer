"""The customers of the platform (tickets #244 and #271): **each workspace is a customer**, and nothing of one is ever seen from
another. There is no list of customers to keep: the identity of the workspace (``uid``) is that of the customer, its name is
the name of the customer, and it follows the workspace when it is renamed or moved to another server.

The **client of a tool** (a deployment of GenBox, ETNA, ATAS…) belongs to one customer (``customer_id``). From that:

- a tool reads, opens, claims and is told of the hand-offs of its own customer only, whatever its type: the ETNA of one
  customer never sees those of the ETNA of another;
- a user enters a tool of a customer when the tool was given to them **and** they can open the workspace of that customer
  (see ``may_enter``); with several workspaces, they enter the tool of each.

A tool without customer, or whose workspace is gone, is shut: it sees nothing and nobody enters it."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Iterable

# Set once the customers that were kept apart from the workspaces (v0.12.11 before its release) became the workspaces.
MIGRATED_KEY = 'customers_are_workspaces'
SUPER_ADMIN = 'super-admin'


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _connection(repository: Any) -> Any:
    return repository.global_connection()


def every_workspace(core: Any) -> list[dict[str, str]]:
    """The workspaces of this server and of its nodes: their identity, name, id in this server, and the node that has them
    with its address ('' here)."""
    from src.modules.nodes import registry
    found = [{'uid': str(item.uid or ''), 'name': str(item.name), 'id': str(item.id), 'node': '', 'url': ''} for item in core.workspace_registry.list()]
    found += [{'uid': item['uid'], 'name': item['name'], 'id': item['id'], 'node': item['node_name'], 'url': item['node_url']}
              for item in registry.remote_workspaces(core.repository)]
    return [item for item in found if item['uid']]


def migrate(core: Any) -> bool:
    """Once, in the portal: what was of a customer of the former list is of its workspace, the list goes, and a tool or a
    hand-off that only named a workspace is of that one. A tool that named several, or none, stays shut until a super-admin
    says whose it is."""
    from src.modules.integration import store
    from src.modules.nodes import agent
    repository = core.repository
    if agent.is_node() or repository.get_application_state(MIGRATED_KEY):
        return False
    workspaces = every_workspace(core)
    of_name: dict[str, list[str]] = {}
    for item in workspaces:
        of_name.setdefault(item['name'], []).append(item['uid'])
    with _connection(repository) as conn:
        store.ensure_schema(conn)
        conn.execute('CREATE TABLE IF NOT EXISTS customer_workspaces (workspace_uid TEXT PRIMARY KEY, customer_id TEXT NOT NULL)')
        of_customer: dict[str, list[str]] = {}
        for row in conn.execute('SELECT workspace_uid, customer_id FROM customer_workspaces').fetchall():
            of_customer.setdefault(str(row[1]), []).append(str(row[0]))
        uids = {item['uid'] for item in workspaces}
        for row in conn.execute('SELECT client_id, customer_id, workspaces_json FROM integration_clients').fetchall():
            if str(row['customer_id'] or '') in uids:
                continue
            named = {uid for name in json.loads(row['workspaces_json'] or '[]') for uid in of_name.get(str(name), ['', '?'])}
            owned = set(of_customer.get(str(row['customer_id'] or ''), []))
            found = (owned & named if owned and named else owned or named) & uids if '' not in named else set()
            conn.execute('UPDATE integration_clients SET customer_id = ? WHERE client_id = ?', (found.pop() if len(found) == 1 else '', row['client_id']))
        for name, found in of_name.items():
            if len(found) == 1:
                conn.execute('UPDATE integration_handoffs SET customer_id = ? WHERE workspace = ?', (found[0], name))
        conn.execute('DROP TABLE IF EXISTS customer_workspaces')
        conn.execute('DROP TABLE IF EXISTS customers')
    repository.set_application_state(MIGRATED_KEY, _now())
    return True


def list_customers(core: Any) -> list[dict[str, Any]]:
    """Every customer (workspace), by name, with the server that has it and the clients of its tools."""
    from src.modules.integration import store
    clients = store.list_clients(core.repository)
    return [{**item, 'customer_id': item['uid'],
             'clients': [{key: client[key] for key in ('client_id', 'tool', 'name', 'active')} for client in clients if client['customer_id'] == item['uid']]}
            for item in sorted(every_workspace(core), key=lambda item: item['name'].casefold())]


def names(core: Any) -> dict[str, str]:
    """The name of each customer by its identity."""
    return {item['uid']: item['name'] for item in every_workspace(core)}


def customer_of_workspace(core: Any, name: str) -> str:
    """The customer of a workspace of this server, by its name ('' when it is not here)."""
    return next((str(item.uid or '') for item in core.workspace_registry.list() if item.name == name), '')


def client_workspaces(core: Any, client: dict[str, Any]) -> list[str]:
    """What the client of a tool may read here: the workspace of its customer, when this server has it."""
    customer_id = str(client.get('customer_id') or '')
    return [item.name for item in core.workspace_registry.list() if customer_id and str(item.uid or '') == customer_id]


def workspaces_everywhere(core: Any, client: dict[str, Any], username: str = '', role: str = '') -> list[dict[str, str]]:
    """The workspace of the customer of a client, on whichever server has it (none when the user given cannot open it)."""
    customer_id = str(client.get('customer_id') or '')
    return [item for item in every_workspace(core) if customer_id and item['uid'] == customer_id
            and (not username or role == SUPER_ADMIN or core.repository.user_has_workspace_access(username, item['id']))]


def may_enter(core: Any, username: str, role: str, client: dict[str, Any]) -> bool:
    """Whether a user enters this deployment of a tool: the tool is given to them and they can open the workspace of its
    customer. DT Analyzer itself (the nodes of the portal) has no customer: each workspace says who opens it."""
    from src.modules.integration import tool_access
    if not tool_access.has_tool(core.repository, username, role, client['tool']):
        return False
    if client['tool'] == tool_access.DT_ANALYZER:
        return True
    return bool(workspaces_everywhere(core, client, username, role))


def workspace_renamed(repository: Any, uid: str, name: str) -> None:
    """The hand-offs of a workspace follow its new name: their scope, and what is searched by it."""
    from src.modules.integration import store
    if not uid:
        return
    with _connection(repository) as conn:
        store.ensure_schema(conn)
        for row in conn.execute('SELECT id, scope_json FROM integration_handoffs WHERE customer_id = ? AND workspace <> ?', (uid, name)).fetchall():
            scope = {**json.loads(row['scope_json'] or '{}'), 'workspace': name}
            conn.execute('UPDATE integration_handoffs SET workspace = ?, scope_json = ? WHERE id = ?', (name, json.dumps(scope), row['id']))


# -- the servers of the customers (nodes of the portal) ---------------------------------------------------------------------

# What a node keeps in place of the hash of the secret of a client: nothing signs in with it (the portal gives the tokens).
NO_SECRET = 'portal'


def told_to_node(repository: Any, config_dir: Any, workspace_uids: Iterable[str]) -> dict[str, Any]:
    """What the portal tells a node of the platform: the active clients of the tools of **its** workspaces (its customers), so its Integration API serves them itself. Nothing of any other customer, and never the secret of a client."""
    from src.modules.core import secret_store
    from src.modules.integration import store
    ids = {str(uid) for uid in workspace_uids if uid}
    with _connection(repository) as conn:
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
    return {'clients': clients}


def take_from_portal(repository: Any, config_dir: Any, told: dict[str, Any]) -> None:
    """Put what the portal says in place of what this node had: a tool it no longer names is gone here too. How far the webhooks of each client were delivered is of this node, and stays."""
    from src.modules.core import secret_store
    from src.modules.integration import store
    with _connection(repository) as conn:
        store.ensure_schema(conn)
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
