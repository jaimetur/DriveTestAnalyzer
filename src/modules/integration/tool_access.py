"""Which tools each user may enter (DT Analyzer, GenBox, ETNA, ATAS, SPECTRE, AURA) and the requests to enter one
(ticket #247).

DT Analyzer signs the users in for every tool (OpenID Connect, see integration.api): a tool sends its users to DT Analyzer,
which lets them back in only when they have that tool, and tells the tool their role in it. Each tool keeps no users of
its own.

- **Catalog**: every tool, DT Analyzer first, with its title, description, address (the launcher opens it there), the
  roles it knows and its approvers (who decide the requests for it, besides the super-admins).
- **Access**: the tools of each user and the role in each. Super-admins have every tool. With the access off
  (``ENFORCED_KEY`` set to ``0``) every active user enters every tool, as before this ticket.
- **Requests**: a user asks for a tool (with a role and a reason); its approvers grant or refuse it.

When it is first set up every user of the application keeps DT Analyzer (nobody loses what they had); the other tools
start with nobody. Everything lives in the control database (``application.db``, or PostgreSQL once the control state
lives there), through ``Repository.global_connection``: the same SQL on both.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Iterable

# The tool every user of DT Analyzer itself has.
DT_ANALYZER = 'dt-analyzer'
# The tools of the catalog when it is made (their order is that of the launcher): DT Analyzer and the active testing tools
# of the Integration API.
DEFAULT_TOOLS = (
    (DT_ANALYZER, 'DT Analyzer', 'Drive test analysis: CDRs, Scoring, Network Insights, Non-Qualified Calls, reports.', '#08736D'),
    ('genbox', 'GenBox', 'Generation of the test campaigns and their scripts.', '#7751B9'),
    ('etna', 'ETNA', 'End-to-end troubleshooting of the network.', '#1F6FBF'),
    ('atas', 'ATAS', 'Automated test analysis.', '#B85B20'),
    ('spectre', 'SPECTRE', 'Spectrum analysis.', '#4F46E5'),
    ('aura', 'AURA', 'Ad hoc tests and their results.', '#B0234F'),
)
# The logo of a tool (Super Admin → Integration API → Tools, or with the registration of its client): shown on My tools,
# its sign-in page, the page of a tool a user lacks and Super Admin; kept as a data URL, its version (a short hash) in
# the address it is served at (/tools/logos/<tool>), so browsers keep it until it changes.
LOGO_MAX_BYTES = 512 * 1024
# (Columns added after the first version of the catalog.)
ADDED_CATALOG_COLUMNS = {'logo': "TEXT NOT NULL DEFAULT ''", 'logo_version': "TEXT NOT NULL DEFAULT ''"}
# Names that are no tools, taken out of the catalog, the access and the requests where the first version of 0.12.11 put
# them: Golden Cluster is the network cluster where the changes and recommendations of the tools are applied.
NOT_TOOLS = ('golden_cluster',)
# Whether the access to the tools is checked (application state): '0' lets every active user enter every tool.
ENFORCED_KEY = 'tool_access_enforced'
# Set once the users of the application were given DT Analyzer.
INITIALIZED_KEY = 'tool_access_initialized'
PENDING, APPROVED, REFUSED, CANCELLED = 'pending', 'approved', 'refused', 'cancelled'
STATUSES = (PENDING, APPROVED, REFUSED, CANCELLED)
MAX_REASON = 1000
SUPER_ADMIN = 'super-admin'

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tool_catalog (
    tool TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    launch_url TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '',
    roles_json TEXT NOT NULL DEFAULT '[]',
    approvers_json TEXT NOT NULL DEFAULT '[]',
    position INTEGER NOT NULL DEFAULT 0,
    updated_by TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    logo TEXT NOT NULL DEFAULT '',
    logo_version TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS user_tool_access (
    username TEXT NOT NULL,
    tool TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    granted_by TEXT NOT NULL DEFAULT '',
    granted_at TEXT NOT NULL,
    PRIMARY KEY (username, tool)
);
CREATE INDEX IF NOT EXISTS idx_user_tool_access_tool ON user_tool_access(tool);
CREATE TABLE IF NOT EXISTS tool_access_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    tool TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    requested_at TEXT NOT NULL,
    decided_by TEXT NOT NULL DEFAULT '',
    decided_at TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tool_access_requests_status ON tool_access_requests(status, tool);
CREATE INDEX IF NOT EXISTS idx_tool_access_requests_user ON tool_access_requests(username);
"""

# Titles of the tables in Database Management.
TABLE_TITLES = {
    'tool_catalog': 'Tool Catalog',
    'user_tool_access': 'User Tool Access',
    'tool_access_requests': 'Tool Access Requests',
}

# (Added later: the customers a tool is given for, when not every one whose workspaces the user can open.)
ADDED_ACCESS_COLUMNS = {'customers_json': "TEXT NOT NULL DEFAULT '[]'"}

_READY: set[str] = set()
# The tools of each user as the pages check them (every request of a user without DT Analyzer is turned away): kept a few
# seconds, forgotten at any change of the access.
CHECK_SECONDS = 10.0
_checked: dict[tuple[str, str], tuple[float, dict[str, str]]] = {}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _key(conn: Any) -> str:
    if getattr(conn, 'dialect', 'sqlite') == 'sqlite':
        return 'sqlite:' + str(conn.execute('PRAGMA database_list').fetchone()[2])
    return f"{getattr(conn, 'dialect', '')}:{getattr(conn, '_schema', '')}"


def ensure_schema(conn: Any) -> None:
    """The tables, the tools of the catalog, and (once) DT Analyzer for every user of the application."""
    key = _key(conn)
    if key in _READY:
        return
    conn.executescript(SCHEMA_SQL)
    present = {str(row[1]) for row in conn.execute('PRAGMA table_info(tool_catalog)').fetchall()}
    for column, definition in ADDED_CATALOG_COLUMNS.items():
        if column not in present:
            conn.execute(f'ALTER TABLE tool_catalog ADD COLUMN {column} {definition}')
    present = {str(row[1]) for row in conn.execute('PRAGMA table_info(user_tool_access)').fetchall()}
    for column, definition in ADDED_ACCESS_COLUMNS.items():
        if column not in present:
            conn.execute(f'ALTER TABLE user_tool_access ADD COLUMN {column} {definition}')
    for table in ('tool_catalog', 'user_tool_access', 'tool_access_requests'):
        conn.execute(f"DELETE FROM {table} WHERE tool IN ({', '.join('?' for _ in NOT_TOOLS)})", NOT_TOOLS)
    known = {str(row[0]) for row in conn.execute('SELECT tool FROM tool_catalog').fetchall()}
    for position, (tool, title, description, color) in enumerate(DEFAULT_TOOLS):
        if tool not in known:
            conn.execute('INSERT INTO tool_catalog (tool, title, description, color, position, updated_at) VALUES (?, ?, ?, ?, ?, ?)',
                         (tool, title, description, color, position, now_iso()))
    if conn.execute('SELECT 1 FROM application_state WHERE key = ?', (INITIALIZED_KEY,)).fetchone() is None:
        # Nobody loses what they had: every user of the application keeps DT Analyzer.
        when = now_iso()
        for (username,) in conn.execute('SELECT username FROM users').fetchall():
            conn.execute('INSERT INTO user_tool_access (username, tool, role, granted_by, granted_at) VALUES (?, ?, ?, ?, ?) '
                         'ON CONFLICT(username, tool) DO NOTHING', (str(username), DT_ANALYZER, '', 'system', when))
        conn.execute('INSERT INTO application_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                     (INITIALIZED_KEY, when))
    _READY.add(key)


def forget_schema() -> None:
    """(Tests, a restored control database.) Check the tables again."""
    _READY.clear()
    forget_checks()


# -- catalog ---------------------------------------------------------------------------------------------------------

def _tool_row(row: Any) -> dict[str, Any]:
    return {'tool': str(row['tool']), 'title': str(row['title']), 'description': str(row['description'] or ''),
            'launch_url': str(row['launch_url'] or ''), 'color': str(row['color'] or ''),
            'roles': [str(item) for item in json.loads(row['roles_json'] or '[]')],
            'approvers': [str(item) for item in json.loads(row['approvers_json'] or '[]')],
            'position': int(row['position'] or 0),
            'logo_url': f"/tools/logos/{row['tool']}?v={row['logo_version']}" if row['logo_version'] else ''}


def catalog(repository: Any) -> list[dict[str, Any]]:
    """Every tool, in the order of the launcher (DT Analyzer first), with the address of its logo ('' without one)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT tool, title, description, launch_url, color, roles_json, approvers_json, position, logo_version '
                            'FROM tool_catalog ORDER BY position, title').fetchall()
    return [_tool_row(row) for row in rows]


# -- logos -------------------------------------------------------------------------------------------------------------

def logo_type(content: bytes) -> str:
    """The type of an uploaded logo, by its first bytes (PNG, JPEG, GIF, WebP or SVG, at most 512 KB)."""
    if not content:
        raise ValueError('The logo file is empty.')
    if len(content) > LOGO_MAX_BYTES:
        raise ValueError(f'The logo is {len(content) // 1024} KB: at most {LOGO_MAX_BYTES // 1024} KB.')
    if content.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if content.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if content[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if content[:4] == b'RIFF' and content[8:12] == b'WEBP':
        return 'image/webp'
    head = content[:4096].decode('utf-8', 'ignore').lstrip('\ufeff \t\r\n').lower()
    if (head.startswith('<?xml') or head.startswith('<svg') or head.startswith('<!--')) and '<svg' in head:
        return 'image/svg+xml'
    raise ValueError('The logo must be a PNG, JPEG, GIF, WebP or SVG image.')


def logo_data_url(content: bytes) -> str:
    """An uploaded logo as it is kept (a data URL); ValueError when it is no image of those taken."""
    return f'data:{logo_type(content)};base64,{base64.b64encode(content).decode("ascii")}'


def _logo_parts(logo: str) -> tuple[str, bytes] | None:
    found = re.fullmatch(r'data:([a-z+/]+);base64,(.+)', str(logo or ''), flags=re.DOTALL)
    return (found.group(1), base64.b64decode(found.group(2))) if found else None


def tool_logo(repository: Any, name: str) -> tuple[str, bytes] | None:
    """The logo of a tool: its type and bytes (None without one)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT logo FROM tool_catalog WHERE tool = ?', (name,)).fetchone()
    return _logo_parts(str(row['logo'] or '')) if row else None


def set_logo(repository: Any, name: str, logo: str, by: str) -> bool:
    """Give a tool its logo (a data URL, as logo_data_url gives it), or take it away with ''; whether it changed."""
    if tool(repository, name) is None:
        raise LookupError(f'Unknown tool: {name}.')
    version = hashlib.sha256(logo.encode('utf-8')).hexdigest()[:12] if logo else ''
    with repository.global_connection() as conn:
        changed = conn.execute('UPDATE tool_catalog SET logo = ?, logo_version = ?, updated_by = ?, updated_at = ? '
                               'WHERE tool = ? AND logo_version <> ?', (logo, version, by, now_iso(), name, version)).rowcount
    return bool(changed)


def tool(repository: Any, name: str) -> dict[str, Any] | None:
    return next((item for item in catalog(repository) if item['tool'] == name), None)


def update_tool(repository: Any, name: str, *, title: str | None = None, description: str | None = None,
                launch_url: str | None = None, color: str | None = None, roles: Iterable[str] | None = None,
                approvers: Iterable[str] | None = None, by: str) -> dict[str, Any]:
    """Change a tool of the catalog; what changed (before and after) for App Events."""
    current = tool(repository, name)
    if current is None:
        raise LookupError(f'Unknown tool: {name}.')
    wanted = {
        'title': current['title'] if title is None else (str(title).strip()[:80] or current['title']),
        'description': current['description'] if description is None else str(description).strip()[:400],
        'launch_url': current['launch_url'] if launch_url is None else _address(launch_url),
        'color': current['color'] if color is None else str(color).strip()[:16],
        'roles': current['roles'] if roles is None else _names(roles),
        'approvers': current['approvers'] if approvers is None else sorted(_names(approvers), key=str.casefold),
    }
    changed = {key: [current[key], value] for key, value in wanted.items() if current[key] != value}
    if changed:
        forget_checks()
        with repository.global_connection() as conn:
            conn.execute('UPDATE tool_catalog SET title = ?, description = ?, launch_url = ?, color = ?, roles_json = ?, '
                         'approvers_json = ?, updated_by = ?, updated_at = ? WHERE tool = ?',
                         (wanted['title'], wanted['description'], wanted['launch_url'], wanted['color'],
                          json.dumps(wanted['roles']), json.dumps(wanted['approvers']), by, now_iso(), name))
    return changed


def _names(values: Iterable[str]) -> list[str]:
    seen: dict[str, str] = {}
    for value in values or ():
        text = str(value).strip()[:60]
        if text and text.casefold() not in seen:
            seen[text.casefold()] = text
    return list(seen.values())


def _address(value: str) -> str:
    text = str(value or '').strip()[:500]
    if text and not (text.startswith('https://') or text.startswith('http://') or text.startswith('/')):
        raise ValueError('The address of a tool starts with https://, http:// or /.')
    return text


# -- the access of each user -----------------------------------------------------------------------------------------

def enforced(repository: Any) -> bool:
    """Whether the access to the tools is checked (on unless set off)."""
    return str(repository.get_application_state(ENFORCED_KEY) or '1') != '0'


def set_enforced(repository: Any, value: bool) -> None:
    repository.set_application_state(ENFORCED_KEY, '1' if value else '0')
    forget_checks()


def user_tools(repository: Any, username: str, role: str) -> dict[str, str]:
    """The tools a user may enter and the role in each ('' when the tool has no roles): super-admins, and every user
    while the access is not checked, have every tool."""
    tools = catalog(repository)
    if role == SUPER_ADMIN or not enforced(repository):
        # Super-admins: the role given, else the last of the tool (the roles go from the fewest rights to the most);
        # everyone while the access is not checked: the role given, else the first.
        granted = granted_tools(repository, username)
        return {item['tool']: granted.get(item['tool']) or (item['roles'][-1 if role == SUPER_ADMIN else 0] if item['roles'] else '')
                for item in tools}
    granted = granted_tools(repository, username)
    return {item['tool']: granted[item['tool']] for item in tools if item['tool'] in granted}


def granted_tools(repository: Any, username: str) -> dict[str, str]:
    """The tools given to a user (whatever the switch), with the role in each."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT tool, role FROM user_tool_access WHERE username = ? COLLATE NOCASE', (username,)).fetchall()
    return {str(row['tool']): str(row['role'] or '') for row in rows}


def tools_told(repository: Any) -> dict[str, dict[str, dict[str, Any]]]:
    """The tools of every user, by lower-case username, with the role and the customers of each, for the nodes of the portal."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT username, tool, role, customers_json FROM user_tool_access').fetchall()
    found: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        found.setdefault(str(row['username']).casefold(), {})[str(row['tool'])] = {
            'role': str(row['role'] or ''), 'customers': sorted(json.loads(row['customers_json'] or '[]'))}
    return found


def customers_of_tool(repository: Any, username: str, name: str) -> set[str]:
    """The customers a tool was given to a user for (none: every one whose workspaces they can open, see customers.may_enter;
    this only ever narrows)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT customers_json FROM user_tool_access WHERE username = ? COLLATE NOCASE AND tool = ?', (username, name)).fetchone()
    return {str(item) for item in json.loads(row[0] or '[]')} if row is not None else set()


def set_customers_of_tool(repository: Any, username: str, name: str, customers: Iterable[str]) -> list[list[str]] | None:
    """Give a tool a user has for some customers only (none: every one of theirs); [before, after] when it changed."""
    wanted, before = sorted({str(item) for item in customers if str(item)}), sorted(customers_of_tool(repository, username, name))
    if wanted == before:
        return None
    with repository.global_connection() as conn:
        conn.execute('UPDATE user_tool_access SET customers_json = ? WHERE username = ? COLLATE NOCASE AND tool = ?',
                     (json.dumps(wanted), username, name))
    forget_checks()
    return [before, wanted]


def has_tool(repository: Any, username: str, role: str, name: str) -> bool:
    return name in user_tools(repository, username, role)


def checked_tools(repository: Any, username: str, role: str) -> dict[str, str]:
    """The tools of a user for the check of every request (kept ``CHECK_SECONDS``, see forget_checks)."""
    import time
    key = (username.casefold(), role)
    found = _checked.get(key)
    if found is not None and time.monotonic() - found[0] < CHECK_SECONDS:
        return found[1]
    tools = user_tools(repository, username, role)
    _checked[key] = (time.monotonic(), tools)
    return tools


def forget_checks() -> None:
    _checked.clear()


def access_of_users(repository: Any) -> dict[str, dict[str, str]]:
    """The tools given to every user (Users & Access), by username."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT username, tool, role FROM user_tool_access ORDER BY username, tool').fetchall()
    found: dict[str, dict[str, str]] = {}
    for row in rows:
        found.setdefault(str(row['username']), {})[str(row['tool'])] = str(row['role'] or '')
    return found


def set_user_tools(repository: Any, username: str, tools: dict[str, str], by: str) -> dict[str, list[Any]]:
    """Give a user exactly these tools (with their roles); what changed, by tool: [before, after] (None: not given)."""
    known = {item['tool']: item for item in catalog(repository)}
    wanted = {name: _role(known[name], role) for name, role in tools.items() if name in known}
    current = granted_tools(repository, username)
    changed: dict[str, list[Any]] = {}
    when = now_iso()
    forget_checks()
    with repository.global_connection() as conn:
        for name in sorted(set(current) | set(wanted)):
            before, after = current.get(name), wanted.get(name)
            if before == after:
                continue
            changed[name] = [before, after]
            if after is None:
                conn.execute('DELETE FROM user_tool_access WHERE username = ? COLLATE NOCASE AND tool = ?', (username, name))
            else:
                conn.execute('INSERT INTO user_tool_access (username, tool, role, granted_by, granted_at) VALUES (?, ?, ?, ?, ?) '
                             'ON CONFLICT(username, tool) DO UPDATE SET role = excluded.role, granted_by = excluded.granted_by, '
                             'granted_at = excluded.granted_at', (username, name, after, by, when))
                # A request still waiting for this tool is answered by the access given.
                conn.execute('UPDATE tool_access_requests SET status = ?, decided_by = ?, decided_at = ?, role = ?, note = ? '
                             'WHERE username = ? COLLATE NOCASE AND tool = ? AND status = ?',
                             (APPROVED, by, when, after, 'Given in Users & Access.', username, name, PENDING))
    return changed


def grant(repository: Any, username: str, name: str, role: str, by: str) -> dict[str, list[Any]]:
    return set_user_tools(repository, username, {**granted_tools(repository, username), name: role}, by)


def revoke(repository: Any, username: str, name: str, by: str) -> dict[str, list[Any]]:
    current = granted_tools(repository, username)
    current.pop(name, None)
    return set_user_tools(repository, username, current, by)


def bulk(repository: Any, usernames: Iterable[str], name: str, role: str, give: bool, by: str) -> dict[str, dict[str, list[Any]]]:
    """Give (or take away) a tool to several users at once; what changed for each."""
    changes = {}
    for username in dict.fromkeys(str(item) for item in usernames if str(item).strip()):
        changed = grant(repository, username, name, role, by) if give else revoke(repository, username, name, by)
        if changed:
            changes[username] = changed
    return changes


def forget_user(repository: Any, username: str) -> None:
    """A user deleted: their tools and requests go too."""
    forget_checks()
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('DELETE FROM user_tool_access WHERE username = ? COLLATE NOCASE', (username,))
        conn.execute('DELETE FROM tool_access_requests WHERE username = ? COLLATE NOCASE', (username,))


def rename_user(repository: Any, old: str, new: str) -> None:
    """A user renamed: their tools and requests follow."""
    forget_checks()
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('UPDATE user_tool_access SET username = ? WHERE username = ? COLLATE NOCASE', (new, old))
        conn.execute('UPDATE tool_access_requests SET username = ? WHERE username = ? COLLATE NOCASE', (new, old))


def _role(entry: dict[str, Any], role: str | None) -> str:
    """A role the tool knows (its first one when none is chosen), or '' for a tool without roles."""
    roles = entry['roles']
    if not roles:
        return ''
    chosen = str(role or '').strip()
    return next((item for item in roles if item.casefold() == chosen.casefold()), roles[0])


# -- requests --------------------------------------------------------------------------------------------------------

def _request_row(row: Any) -> dict[str, Any]:
    return {key: (int(row[key]) if key == 'id' else str(row[key] or '')) for key in row.keys()}


def request_tool(repository: Any, username: str, name: str, role: str = '', reason: str = '') -> dict[str, Any]:
    """Ask for a tool (one request waiting per user and tool: asking again changes it)."""
    entry = tool(repository, name)
    if entry is None:
        raise LookupError(f'Unknown tool: {name}.')
    chosen = _role(entry, role)
    text = str(reason or '').strip()[:MAX_REASON]
    with repository.global_connection() as conn:
        ensure_schema(conn)
        waiting = conn.execute("SELECT id FROM tool_access_requests WHERE username = ? COLLATE NOCASE AND tool = ? AND status = ?",
                               (username, name, PENDING)).fetchone()
        if waiting:
            conn.execute('UPDATE tool_access_requests SET role = ?, reason = ?, requested_at = ? WHERE id = ?',
                         (chosen, text, now_iso(), int(waiting['id'])))
            request_id = int(waiting['id'])
        else:
            cursor = conn.execute('INSERT INTO tool_access_requests (username, tool, role, reason, status, requested_at) '
                                  'VALUES (?, ?, ?, ?, ?, ?) RETURNING id', (username, name, chosen, text, PENDING, now_iso()))
            request_id = int(cursor.fetchone()[0])
        row = conn.execute('SELECT * FROM tool_access_requests WHERE id = ?', (request_id,)).fetchone()
    return _request_row(row)


def requests(repository: Any, *, status: str | None = None, username: str | None = None,
             tools: Iterable[str] | None = None, limit: int = 500) -> list[dict[str, Any]]:
    """The requests, newest first: those of a status, of a user, of some tools."""
    clauses, params = [], []
    if status:
        clauses.append('status = ?')
        params.append(status)
    if username:
        clauses.append('username = ? COLLATE NOCASE')
        params.append(username)
    names = list(tools) if tools is not None else None
    if names is not None:
        if not names:
            return []
        clauses.append(f"tool IN ({', '.join('?' for _ in names)})")
        params.extend(names)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ''
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(f'SELECT * FROM tool_access_requests{where} ORDER BY id DESC LIMIT ?', [*params, int(limit)]).fetchall()
    return [_request_row(row) for row in rows]


def approvable_tools(repository: Any, username: str, role: str) -> list[str]:
    """The tools whose requests a user decides: every one for super-admins, else those naming them as approver."""
    tools = catalog(repository)
    if role == SUPER_ADMIN:
        return [item['tool'] for item in tools]
    return [item['tool'] for item in tools if username.casefold() in {name.casefold() for name in item['approvers']}]


def approvers(repository: Any, name: str) -> list[str]:
    """Who decides the requests for a tool: its approvers (the super-admins also can)."""
    entry = tool(repository, name)
    return list(entry['approvers']) if entry else []


def decide(repository: Any, request_id: int, approve: bool, by: str, by_role: str, note: str = '',
           role: str | None = None) -> dict[str, Any]:
    """Grant (with the role asked, or ``role``) or refuse a request waiting, as one of the approvers of its tool."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM tool_access_requests WHERE id = ?', (int(request_id),)).fetchone()
    if row is None:
        raise LookupError('The request no longer exists.')
    found = _request_row(row)
    if found['status'] != PENDING:
        raise ValueError(f"The request was already {found['status']}.")
    if found['tool'] not in approvable_tools(repository, by, by_role):
        raise PermissionError('Only the approvers of the tool or a super-admin can decide this request.')
    status = APPROVED if approve else REFUSED
    chosen = role if role is not None else found['role']
    with repository.global_connection() as conn:
        conn.execute('UPDATE tool_access_requests SET status = ?, decided_by = ?, decided_at = ?, note = ?, role = ? WHERE id = ?',
                     (status, by, now_iso(), str(note or '').strip()[:MAX_REASON], chosen, int(request_id)))
    if approve:
        grant(repository, found['username'], found['tool'], chosen, by)
    return {**found, 'status': status, 'decided_by': by, 'role': chosen}


def cancel(repository: Any, request_id: int, username: str) -> dict[str, Any]:
    """Withdraw one's own request still waiting."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM tool_access_requests WHERE id = ?', (int(request_id),)).fetchone()
        if row is None or str(row['username']).casefold() != username.casefold():
            raise LookupError('The request no longer exists.')
        if str(row['status']) != PENDING:
            raise ValueError(f"The request was already {row['status']}.")
        conn.execute('UPDATE tool_access_requests SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?',
                     (CANCELLED, username, now_iso(), int(request_id)))
    return {**_request_row(row), 'status': CANCELLED}


# -- transfers ------------------------------------------------------------------------------------------------------

def export_state(repository: Any) -> dict[str, Any]:
    """The catalog (with the logos) and the access of every user, for the Users & Access export (the requests are not
    exported)."""
    entries = []
    for entry in catalog(repository):
        found = tool_logo(repository, entry['tool'])
        entries.append({**{key: value for key, value in entry.items() if key != 'logo_url'},
                        'logo': f'data:{found[0]};base64,{base64.b64encode(found[1]).decode("ascii")}' if found else ''})
    with repository.global_connection() as conn:
        rows = conn.execute("SELECT username, tool, customers_json FROM user_tool_access WHERE customers_json <> '[]'").fetchall()
    limited: dict[str, dict[str, list[str]]] = {}
    for row in rows:
        limited.setdefault(str(row['username']), {})[str(row['tool'])] = json.loads(row['customers_json'])
    from src.modules.integration import customers
    return {'catalog': entries, 'access': access_of_users(repository), 'enforced': enforced(repository), 'limited': limited,
            **customers.export_state(repository)}


def import_state(repository: Any, state: dict[str, Any], by: str, usernames: Iterable[str] | None = None) -> dict[str, int]:
    """Bring a Users & Access export in: the tools of the catalog (merged by tool) and the access of its users (those of
    ``usernames`` only, when given); how many tools and users changed."""
    tools_changed = users_changed = 0
    known = {item['tool'] for item in catalog(repository)}
    for entry in state.get('catalog') or []:
        name = str(entry.get('tool') or '')
        if name not in known:
            continue
        changed = bool(update_tool(repository, name, title=entry.get('title'), description=entry.get('description'),
                                   launch_url=entry.get('launch_url'), color=entry.get('color'), roles=entry.get('roles'),
                                   approvers=entry.get('approvers'), by=by))
        # (Its logo, when the package carries the key: checked as an upload is; '' takes it away.)
        if isinstance(entry.get('logo'), str):
            parts = _logo_parts(entry['logo'])
            try:
                logo = logo_data_url(parts[1]) if parts else ''
            except ValueError:
                logo = None
            if logo is not None and set_logo(repository, name, logo, by):
                changed = True
        tools_changed += int(changed)
    wanted = {name.casefold() for name in usernames} if usernames is not None else None
    for username, tools in (state.get('access') or {}).items():
        if wanted is not None and str(username).casefold() not in wanted:
            continue
        if set_user_tools(repository, str(username), {str(name): str(role or '') for name, role in (tools or {}).items()}, by):
            users_changed += 1
        # (The customers a tool is given for: a package without them, of an earlier version, leaves those there are.)
        for name, chosen in ((state.get('limited') or {}).get(username) or {}).items():
            set_customers_of_tool(repository, str(username), str(name), chosen)
    from src.modules.integration import customers
    customers.import_state(repository, state, by)
    return {'tools': tools_changed, 'users': users_changed}
