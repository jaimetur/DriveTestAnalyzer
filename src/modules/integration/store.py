"""The hand-offs, events, idempotency keys and clients of the Integration API v1, in the control database of the
application (``application.db``, or PostgreSQL once the control state lives there: see control_store), through
``Repository.global_connection``: the same SQL on both.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.modules.integration.models import SCHEMA, Kind, Status, Tool, Verdict

# A ready hand-off nobody claims is cancelled after this long.
EXPIRES_DAYS = 14
# Idempotency keys are kept this long.
IDEMPOTENCY_DAYS = 2

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS integration_handoffs (
    id TEXT PRIMARY KEY,
    chain_id TEXT NOT NULL,
    parent_id TEXT,
    tool TEXT NOT NULL,
    kind TEXT NOT NULL,
    problem_type TEXT,
    status TEXT NOT NULL,
    workspace TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    description TEXT,
    join_ids_json TEXT NOT NULL DEFAULT '[]',
    files_json TEXT NOT NULL DEFAULT '[]',
    outcome_json TEXT,
    claimed_by TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_integration_handoffs_tool ON integration_handoffs(tool, status, id);
CREATE INDEX IF NOT EXISTS idx_integration_handoffs_chain ON integration_handoffs(chain_id);
CREATE TABLE IF NOT EXISTS integration_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event TEXT NOT NULL,
    handoff_id TEXT NOT NULL,
    chain_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_integration_events_tool ON integration_events(tool, id);
CREATE TABLE IF NOT EXISTS integration_idempotency (
    client_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS integration_clients (
    client_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tool TEXT NOT NULL,
    secret_hash TEXT NOT NULL,
    scopes TEXT NOT NULL DEFAULT 'integration:read integration:write',
    workspaces_json TEXT NOT NULL DEFAULT '[]',
    webhook_url TEXT NOT NULL DEFAULT '',
    webhook_secret TEXT NOT NULL DEFAULT '',
    webhook_cursor INTEGER NOT NULL DEFAULT 0,
    redirect_uris_json TEXT NOT NULL DEFAULT '[]',
    case_url_template TEXT NOT NULL DEFAULT '',
    backchannel_logout_uri TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS integration_auth_codes (
    code_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    username TEXT NOT NULL,
    redirect_uri TEXT NOT NULL,
    code_challenge TEXT NOT NULL,
    scope TEXT NOT NULL,
    nonce TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS integration_refresh_tokens (
    token_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    username TEXT NOT NULL,
    scope TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_integration_refresh_tokens_user ON integration_refresh_tokens(username);
"""

# Titles of the tables in Database Management.
TABLE_TITLES = {
    'integration_handoffs': 'Integration Hand-offs',
    'integration_events': 'Integration Events',
    'integration_idempotency': 'Integration Idempotency Keys',
    'integration_clients': 'Integration Clients',
    'integration_signing_keys': 'Integration Signing Keys',
    'integration_auth_codes': 'Integration Authorization Codes',
    'integration_refresh_tokens': 'Integration Refresh Tokens',
}

_CROCKFORD = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'


def ulid() -> str:
    """A ULID: 48 bits of milliseconds and 80 random bits, in Crockford base 32 (26 characters, sorted by time)."""
    value = (int(time.time() * 1000) << 80) | int.from_bytes(os.urandom(10), 'big')
    return ''.join(_CROCKFORD[(value >> (5 * index)) & 31] for index in reversed(range(26)))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


ADDED_CLIENT_COLUMNS = {'case_url_template': "TEXT NOT NULL DEFAULT ''", 'backchannel_logout_uri': "TEXT NOT NULL DEFAULT ''",
                        'logo': "TEXT NOT NULL DEFAULT ''", 'logo_version': "TEXT NOT NULL DEFAULT ''"}
# The logo of a client (ticket #247): shown for its tool on My tools, the sign-in page and Super Admin; kept as a data URL
# (its version: a short hash, which the addresses of the logo carry so browsers keep it until it changes).
LOGO_MAX_BYTES = 512 * 1024
LOGO_TYPES = {'image/png': 'PNG', 'image/jpeg': 'JPEG', 'image/gif': 'GIF', 'image/webp': 'WebP', 'image/svg+xml': 'SVG'}
# The databases whose tables were made, and when (checked again after a while: a restored control database).
_SCHEMA_READY: dict[str, float] = {}
SCHEMA_RECHECK_SECONDS = 60.0


def ensure_schema(conn: Any) -> None:
    key = f"{getattr(conn, 'dialect', 'sqlite')}:{getattr(conn, '_schema', '')}:{id(type(conn))}"
    if getattr(conn, 'dialect', 'sqlite') == 'sqlite':
        key = 'sqlite:' + str(conn.execute('PRAGMA database_list').fetchone()[2])
    if time.monotonic() - _SCHEMA_READY.get(key, -SCHEMA_RECHECK_SECONDS) < SCHEMA_RECHECK_SECONDS:
        return
    conn.executescript(SCHEMA_SQL)
    # (Columns added after the first version of the tables.)
    present = {str(row[1]) for row in conn.execute('PRAGMA table_info(integration_clients)').fetchall()}
    for column, definition in ADDED_CLIENT_COLUMNS.items():
        if column not in present:
            conn.execute(f'ALTER TABLE integration_clients ADD COLUMN {column} {definition}')
    _SCHEMA_READY[key] = time.monotonic()


# ---------------------------------------------------------------------------------------------------------------------
# Hand-offs

def _row(row: Any) -> dict[str, Any]:
    scope = json.loads(row['scope_json'])
    return {
        'schema': SCHEMA, 'id': row['id'], 'chain_id': row['chain_id'], 'parent_id': row['parent_id'], 'tool': row['tool'],
        'kind': row['kind'], 'problem_type': row['problem_type'], 'status': row['status'], 'scope': scope,
        'description': row['description'], 'files': json.loads(row['files_json'] or '[]'),
        'outcome': json.loads(row['outcome_json']) if row['outcome_json'] else None, 'claimed_by': row['claimed_by'],
        'created_by': row['created_by'], 'created_at': row['created_at'], 'updated_at': row['updated_at'],
        'expires_at': row['expires_at'],
    }


def _event(conn: Any, event: str, handoff: dict[str, Any]) -> None:
    conn.execute('INSERT INTO integration_events (event, handoff_id, chain_id, tool, created_at) VALUES (?, ?, ?, ?, ?)',
                 (event, handoff['id'], handoff['chain_id'], handoff['tool'], now_iso()))


def create_handoff(repository: Any, *, tool: str, kind: str, scope: dict[str, Any], created_by: str,
                   problem_type: str | None = None, description: str | None = None, parent_id: str | None = None,
                   join_ids: list[str] | None = None, files: list[dict[str, Any]] | None = None,
                   conn: Any = None) -> dict[str, Any]:
    """Open a hand-off for a tool (ready); its chain is its parent's, or its own."""
    def run(connection: Any) -> dict[str, Any]:
        ensure_schema(connection)
        chain_id = ulid()
        if parent_id:
            parent = connection.execute('SELECT chain_id FROM integration_handoffs WHERE id = ?', (parent_id,)).fetchone()
            if parent is None:
                raise LookupError('The parent hand-off does not exist.')
            chain_id = parent['chain_id']
        now = now_iso()
        expires = (datetime.now(timezone.utc) + timedelta(days=EXPIRES_DAYS)).isoformat(timespec='seconds')
        handoff_id = ulid()
        connection.execute(
            'INSERT INTO integration_handoffs (id, chain_id, parent_id, tool, kind, problem_type, status, workspace, '
            'scope_json, description, join_ids_json, files_json, created_by, created_at, updated_at, expires_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (handoff_id, chain_id, parent_id, str(tool), str(kind), problem_type, Status.ready.value,
             str(scope.get('workspace') or ''), json.dumps(scope, ensure_ascii=False), description,
             json.dumps(join_ids or []), json.dumps(files or []), created_by, now, now, expires))
        handoff = _row(connection.execute('SELECT * FROM integration_handoffs WHERE id = ?', (handoff_id,)).fetchone())
        _event(connection, 'handoff.created', handoff)
        return handoff
    if conn is not None:
        return run(conn)
    with repository.global_connection() as connection:
        return run(connection)


def get_handoff(repository: Any, handoff_id: str) -> dict[str, Any] | None:
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM integration_handoffs WHERE id = ?', (str(handoff_id),)).fetchone()
    return _row(row) if row else None


def list_handoffs(repository: Any, *, tool: str | None, status: str | None = None, after: str | None = None,
                  limit: int = 50) -> tuple[list[dict[str, Any]], str | None]:
    """The hand-offs of a tool (all of them with no tool), oldest first after the cursor ``after`` (an id)."""
    clauses, parameters = [], []
    if tool:
        clauses.append('tool = ?')
        parameters.append(str(tool))
    if status:
        clauses.append('status = ?')
        parameters.append(str(status))
    if after:
        clauses.append('id > ?')
        parameters.append(str(after))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ''
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(f'SELECT * FROM integration_handoffs{where} ORDER BY id LIMIT ?', (*parameters, int(limit) + 1)).fetchall()
    items = [_row(row) for row in rows[:limit]]
    return items, (items[-1]['id'] if len(rows) > limit else None)


def claim(repository: Any, handoff_id: str, *, tool: str | None, analyst: str) -> dict[str, Any]:
    """The tool takes a ready hand-off of its own; ValueError when it is not ready, LookupError when it is not there."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM integration_handoffs WHERE id = ?', (str(handoff_id),)).fetchone()
        if row is None or (tool and row['tool'] != tool):
            raise LookupError('The hand-off does not exist.')
        if row['status'] != Status.ready.value:
            raise ValueError(f"The hand-off is {row['status']}, not ready.")
        taken = conn.execute('UPDATE integration_handoffs SET status = ?, claimed_by = ?, updated_at = ? WHERE id = ? AND status = ?',
                             (Status.claimed.value, analyst, now_iso(), str(handoff_id), Status.ready.value))
        if taken.rowcount == 0:
            raise ValueError('The hand-off was claimed by another call.')
        handoff = _row(conn.execute('SELECT * FROM integration_handoffs WHERE id = ?', (str(handoff_id),)).fetchone())
        _event(conn, 'handoff.updated', handoff)
    return handoff


def set_outcome(repository: Any, handoff_id: str, outcome: dict[str, Any], *, tool: str | None,
                username: str) -> tuple[dict[str, Any], str | None]:
    """Close the tool's part of a hand-off with its outcome (done). A forward opens the child for the next tool; an
    inconclusive one with ``request_adhoc`` opens an ad hoc test for AURA. Returns the hand-off and the child's id."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM integration_handoffs WHERE id = ?', (str(handoff_id),)).fetchone()
        if row is None or (tool and row['tool'] != tool):
            raise LookupError('The hand-off does not exist.')
        if row['status'] not in (Status.ready.value, Status.claimed.value):
            raise ValueError(f"The hand-off is {row['status']}: its outcome is set already.")
        handoff = _row(row)
        verdict = outcome.get('verdict')
        child = None
        if verdict == Verdict.forward.value:
            if not outcome.get('forward_to'):
                raise ValueError('A forward needs forward_to.')
            child = create_handoff(repository, tool=str(outcome['forward_to']), kind=Kind.analysis.value,
                                   scope=handoff['scope'], created_by=username, parent_id=handoff['id'],
                                   problem_type=outcome.get('problem_type') or handoff['problem_type'],
                                   description=outcome.get('summary'), join_ids=outcome.get('join_ids'), conn=conn)
        elif verdict == Verdict.inconclusive.value and outcome.get('request_adhoc'):
            child = create_handoff(repository, tool=Tool.aura.value, kind=Kind.adhoc_test.value, scope=handoff['scope'],
                                   created_by=username, parent_id=handoff['id'], problem_type='adhoc_test',
                                   description=outcome.get('summary'), join_ids=outcome.get('join_ids'),
                                   files=[{'name': 'request.json', 'direction': 'in'}], conn=conn)
            outcome = {**outcome, 'adhoc_request_id': child['id']}
        conn.execute('UPDATE integration_handoffs SET status = ?, outcome_json = ?, claimed_by = COALESCE(claimed_by, ?), '
                     'updated_at = ? WHERE id = ?',
                     (Status.done.value, json.dumps(outcome, ensure_ascii=False, default=str), username, now_iso(), str(handoff_id)))
        handoff = _row(conn.execute('SELECT * FROM integration_handoffs WHERE id = ?', (str(handoff_id),)).fetchone())
        _event(conn, 'handoff.updated', handoff)
    return handoff, child['id'] if child else None


def set_files(repository: Any, handoff_id: str, files: list[dict[str, Any]]) -> None:
    with repository.global_connection() as conn:
        conn.execute('UPDATE integration_handoffs SET files_json = ?, updated_at = ? WHERE id = ?',
                     (json.dumps(files, ensure_ascii=False), now_iso(), str(handoff_id)))


def expire_ready(repository: Any) -> int:
    """Cancel the ready hand-offs nobody claimed in time (reason expired); how many."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT * FROM integration_handoffs WHERE status = ? AND expires_at < ?',
                            (Status.ready.value, now_iso())).fetchall()
        cancelled = 0
        for row in rows:
            outcome = json.dumps({'verdict': None, 'reason': 'expired'})
            changed = conn.execute('UPDATE integration_handoffs SET status = ?, outcome_json = ?, updated_at = ? WHERE id = ? AND status = ?',
                                   (Status.cancelled.value, outcome, now_iso(), row['id'], Status.ready.value))
            if changed.rowcount:
                cancelled += 1
                _event(conn, 'handoff.cancelled', _row(row))
    return cancelled


def list_events(repository: Any, *, tool: str | None, after: str | None, limit: int = 100) -> tuple[list[dict[str, Any]], str | None]:
    clauses, parameters = [], []
    if tool:
        clauses.append('tool = ?')
        parameters.append(str(tool))
    if after:
        clauses.append('id > ?')
        parameters.append(int(after))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ''
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(f'SELECT * FROM integration_events{where} ORDER BY id LIMIT ?', (*parameters, int(limit) + 1)).fetchall()
    items = [{'cursor': str(row['id']), 'event': row['event'], 'id': row['handoff_id'], 'chain_id': row['chain_id'],
              'tool': row['tool'], 'created_at': row['created_at']} for row in rows[:limit]]
    return items, (items[-1]['cursor'] if len(rows) > limit else None)


# ---------------------------------------------------------------------------------------------------------------------
# Idempotency keys

def request_hash(method: str, path: str, body: bytes) -> str:
    return hashlib.sha256(method.encode() + b' ' + path.encode() + b'\n' + body).hexdigest()


def remembered(repository: Any, client_id: str, key: str) -> dict[str, Any] | None:
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM integration_idempotency WHERE client_id = ? AND idempotency_key = ?',
                           (client_id, key)).fetchone()
    return dict(zip(row.keys(), row)) if row else None


def remember(repository: Any, client_id: str, key: str, hash_value: str, status_code: int, response: Any) -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=IDEMPOTENCY_DAYS)).isoformat(timespec='seconds')
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('DELETE FROM integration_idempotency WHERE created_at < ?', (cutoff,))
        conn.execute('INSERT OR IGNORE INTO integration_idempotency (client_id, idempotency_key, request_hash, status_code, '
                     'response_json, created_at) VALUES (?, ?, ?, ?, ?, ?)',
                     (client_id, key, hash_value, int(status_code), json.dumps(response, default=str), now_iso()))


# ---------------------------------------------------------------------------------------------------------------------
# Clients (one per tool)

def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode('utf-8')).hexdigest()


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


def _logo_version(logo: str) -> str:
    return hashlib.sha256(logo.encode('utf-8')).hexdigest()[:12] if logo else ''


def logo_url(client_id: str, version: str) -> str:
    """Where the logo of a client is served (/integration/logos/<client>, with its version)."""
    return f'/integration/logos/{client_id}?v={version}' if version else ''


def client_logo(repository: Any, client_id: str) -> tuple[str, bytes] | None:
    """The logo of a client: its type and bytes (None without one)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT logo FROM integration_clients WHERE client_id = ?', (client_id,)).fetchone()
    found = re.fullmatch(r'data:([a-z+/]+);base64,(.+)', str(row['logo'] or '') if row else '', flags=re.DOTALL)
    return (found.group(1), base64.b64decode(found.group(2))) if found else None


def tool_logo_urls(repository: Any) -> dict[str, str]:
    """The logo of each tool: that of its active client with one registered last (no tool without one)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute("SELECT client_id, tool, logo_version FROM integration_clients WHERE active = 1 AND logo_version <> '' "
                            'ORDER BY created_at DESC, client_id').fetchall()
    found: dict[str, str] = {}
    for row in rows:
        found.setdefault(str(row['tool']), logo_url(str(row['client_id']), str(row['logo_version'])))
    return found


def create_client(repository: Any, config_dir: Path, *, client_id: str, name: str, tool: str, created_by: str,
                  workspaces: list[str] | None = None, webhook_url: str = '', redirect_uris: list[str] | None = None,
                  case_url_template: str = '', backchannel_logout_uri: str = '', logo: str = '') -> str:
    """Register the client of a tool; returns its secret (shown once, kept only as a hash). The secret its webhooks are
    signed with is kept encrypted with the key of this server."""
    from src.modules.core import secret_store
    secret = secrets.token_urlsafe(32)
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('INSERT INTO integration_clients (client_id, name, tool, secret_hash, workspaces_json, webhook_url, '
                     'webhook_secret, redirect_uris_json, case_url_template, backchannel_logout_uri, logo, logo_version, created_by, '
                     'created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                     (client_id, name, str(tool), hash_secret(secret), json.dumps(workspaces or []), webhook_url,
                      secret_store.encrypt(config_dir, secrets.token_urlsafe(32)), json.dumps(redirect_uris or []),
                      case_url_template, backchannel_logout_uri, logo, _logo_version(logo), created_by, now_iso()))
    return secret


def get_client(repository: Any, client_id: str) -> dict[str, Any] | None:
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM integration_clients WHERE client_id = ? AND active = 1', (client_id,)).fetchone()
    if row is None:
        return None
    client = dict(zip(row.keys(), row))
    client['workspaces'] = json.loads(client.pop('workspaces_json') or '[]')
    client['redirect_uris'] = json.loads(client.pop('redirect_uris_json') or '[]')
    return client


def check_client(repository: Any, client_id: str, secret: str) -> dict[str, Any] | None:
    client = get_client(repository, client_id)
    if client is None or not secrets.compare_digest(client['secret_hash'], hash_secret(secret)):
        return None
    return client


def list_clients(repository: Any) -> list[dict[str, Any]]:
    """Every client (active or not), without its secrets."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT client_id, name, tool, scopes, workspaces_json, webhook_url, redirect_uris_json, '
                            'case_url_template, backchannel_logout_uri, logo_version, active, created_by, created_at '
                            'FROM integration_clients ORDER BY tool, client_id').fetchall()
    return [{**dict(zip(row.keys(), row)), 'workspaces': json.loads(row['workspaces_json'] or '[]'),
             'redirect_uris': json.loads(row['redirect_uris_json'] or '[]'),
             'logo_url': logo_url(str(row['client_id']), str(row['logo_version'] or ''))} for row in rows]


def update_client(repository: Any, client_id: str, *, active: bool | None = None, webhook_url: str | None = None,
                  workspaces: list[str] | None = None, redirect_uris: list[str] | None = None,
                  rotate_secret: bool = False, logo: str | None = None) -> str | None:
    """Change a client; with ``rotate_secret`` returns its new secret (the old one stops working). ``logo`` '' removes
    its logo."""
    changes, values = [], []
    if logo is not None:
        changes.append('logo = ?, logo_version = ?')
        values.extend([logo, _logo_version(logo)])
    if active is not None:
        changes.append('active = ?')
        values.append(1 if active else 0)
    if webhook_url is not None:
        changes.append('webhook_url = ?')
        values.append(webhook_url)
    if workspaces is not None:
        changes.append('workspaces_json = ?')
        values.append(json.dumps(workspaces))
    if redirect_uris is not None:
        changes.append('redirect_uris_json = ?')
        values.append(json.dumps(redirect_uris))
    secret = None
    if rotate_secret:
        secret = secrets.token_urlsafe(32)
        changes.append('secret_hash = ?')
        values.append(hash_secret(secret))
    if not changes:
        return None
    with repository.global_connection() as conn:
        ensure_schema(conn)
        if conn.execute(f"UPDATE integration_clients SET {', '.join(changes)} WHERE client_id = ?", (*values, client_id)).rowcount == 0:
            raise LookupError('The client does not exist.')
    return secret


# ---------------------------------------------------------------------------------------------------------------------
# Sign-in of users in the tools (OpenID Connect, authorization code with PKCE)

CODE_SECONDS = 60
REFRESH_DAYS = 30


def _later(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec='seconds')


def issue_code(repository: Any, *, client_id: str, username: str, redirect_uri: str, code_challenge: str, scope: str,
               nonce: str = '') -> str:
    """A code for the tool to exchange (once, within CODE_SECONDS) for the tokens of the user; kept only as a hash."""
    code = secrets.token_urlsafe(32)
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('DELETE FROM integration_auth_codes WHERE expires_at < ?', (now_iso(),))
        conn.execute('INSERT INTO integration_auth_codes (code_hash, client_id, username, redirect_uri, code_challenge, scope, '
                     'nonce, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                     (hash_secret(code), client_id, username, redirect_uri, code_challenge, scope, nonce, now_iso(), _later(CODE_SECONDS)))
    return code


def take_code(repository: Any, code: str) -> dict[str, Any] | None:
    """The grant of a code, which can be used once; None when it is unknown, used or expired."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM integration_auth_codes WHERE code_hash = ?', (hash_secret(code),)).fetchone()
        if row is None:
            return None
        grant = dict(zip(row.keys(), row))
        taken = conn.execute('DELETE FROM integration_auth_codes WHERE code_hash = ?', (hash_secret(code),)).rowcount
    if not taken or grant['expires_at'] < now_iso():
        return None
    return grant


def issue_refresh(repository: Any, *, client_id: str, username: str, scope: str) -> str:
    token = secrets.token_urlsafe(48)
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('INSERT INTO integration_refresh_tokens (token_hash, client_id, username, scope, created_at, expires_at) '
                     'VALUES (?, ?, ?, ?, ?, ?)', (hash_secret(token), client_id, username, scope, now_iso(), _later(REFRESH_DAYS * 86400)))
    return token


def take_refresh(repository: Any, token: str, client_id: str) -> dict[str, Any] | None:
    """The grant of a refresh token of the client, which is spent (a new one is given with the new tokens)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM integration_refresh_tokens WHERE token_hash = ? AND client_id = ? AND revoked = 0',
                           (hash_secret(token), client_id)).fetchone()
        if row is None:
            return None
        grant = dict(zip(row.keys(), row))
        spent = conn.execute('UPDATE integration_refresh_tokens SET revoked = 1 WHERE token_hash = ? AND revoked = 0',
                             (hash_secret(token),)).rowcount
    if not spent or grant['expires_at'] < now_iso():
        return None
    return grant


def revoke_refresh(repository: Any, username: str) -> int:
    """Sign a user out of every tool: their refresh tokens stop working."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        return conn.execute('UPDATE integration_refresh_tokens SET revoked = 1 WHERE username = ? AND revoked = 0', (username,)).rowcount


def case_url_templates(repository: Any) -> dict[str, str]:
    """The deep-link template of each tool ("Open in <tool>"), from its active clients."""
    templates: dict[str, str] = {}
    for client in list_clients(repository):
        if client['active'] and client['case_url_template']:
            templates.setdefault(client['tool'], client['case_url_template'])
    return templates


def webhook_secret(repository: Any, config_dir: Path, client_id: str) -> str:
    """The secret the webhooks of a client are signed with, for its tool (shown with the secret of the client)."""
    from src.modules.core import secret_store
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT webhook_secret FROM integration_clients WHERE client_id = ?', (client_id,)).fetchone()
    return secret_store.decrypt(config_dir, str(row[0])) if row and row[0] else ''
