"""A workspace moved from one server to another: the portal to a node, a node to the portal, or a node to another.

The portal leads every move. Its package (the one of Import / Export, whole) goes through the portal, since a node calls the
portal and nobody calls a node:

1. the server that has it closes the workspace for everyone (``moving``), so nothing is written to it meanwhile, and
   makes its package;
2. the package reaches the portal (it is made there, or the node uploads it), checked by its SHA-256;
3. the other server takes it, checks it and imports it, and says what it holds (``inventory``);
4. only when that is exactly what the first server had, the workspace is open in its new server, with the same accesses, and
   the first one keeps its copy closed (``moved``) until a super-admin deletes it. Anything else leaves it as it was, open
   where it was.

A server that stops midway does its step again: the portal asks for it at each call until it ends."""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock, Thread
from typing import Any, Callable

from src.modules.core import job_times
from src.modules.nodes import registry

LOGGER = logging.getLogger(__name__)
PORTAL = 'portal'
# What a workspace is while it moves and once it moved, in the registry of the server it leaves.
MOVING, MOVED = 'moving', 'moved'
AWAY = frozenset({MOVING, MOVED})
STEPS = {'queued': 'Waiting for its server', 'packing': 'Making its package', 'ready': 'Package ready', 'receiving': 'Being received',
         'done': 'Moved', 'failed': 'Not moved'}
OPEN = ('queued', 'packing', 'ready', 'receiving')
SCHEMA = """
CREATE TABLE IF NOT EXISTS deployment_moves (
    id TEXT PRIMARY KEY,
    uid TEXT NOT NULL,
    name TEXT NOT NULL,
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    inventory_json TEXT NOT NULL DEFAULT '',
    source_told INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT ''
);
"""
# Tables whose rows change on their own (events, caches, states of the server) or are made again by the server that receives.
VOLATILE = ('audit_logs', 'workspace_state', 'cdr_filter_facets', 'cdr_catalogues', 'scoring_history_files', 'background_', 'sqlite_',
            'design_drafts', 'transfer_', 'app_event')

_running: set[str] = set()
_guard = Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _schema(repository: Any, conn: Any) -> None:
    registry.ensure_schema(repository, conn)
    conn.executescript(SCHEMA)


def _row(row: Any) -> dict[str, Any]:
    return {**dict(zip(row.keys(), row)), 'step': STEPS.get(str(row['status']), str(row['status']))}


def list_moves(repository: Any, limit: int = 20) -> list[dict[str, Any]]:
    with repository.global_connection() as conn:
        _schema(repository, conn)
        rows = conn.execute('SELECT * FROM deployment_moves ORDER BY created_at DESC, id LIMIT ?', (limit,)).fetchall()
    return [{key: value for key, value in _row(row).items() if key != 'inventory_json'} for row in rows]


def get_move(repository: Any, move_id: str) -> dict[str, Any] | None:
    with repository.global_connection() as conn:
        _schema(repository, conn)
        row = conn.execute('SELECT * FROM deployment_moves WHERE id = ?', (move_id,)).fetchone()
    return _row(row) if row is not None else None


def update(repository: Any, move_id: str, **values: Any) -> None:
    if values.get('status') in ('done', 'failed'):
        values['finished_at'] = _now()
    with repository.global_connection() as conn:
        conn.execute(f"UPDATE deployment_moves SET {', '.join(f'{key} = ?' for key in values)} WHERE id = ?", [*values.values(), move_id])


def create(repository: Any, *, uid: str, name: str, source: str, target: str, created_by: str) -> dict[str, Any]:
    """A move asked for: ValueError when it cannot be."""
    if source == target:
        raise ValueError('The workspace is already on that server.')
    for server in (source, target):
        node = registry.get_node(repository, node_id=server) if server != PORTAL else None
        if server != PORTAL and (node is None or node['status'] != 'online'):
            raise ValueError(f"The server {node['name'] if node else server} is not answering: both must be online to move a workspace.")
    move_id = uuid.uuid4().hex
    with repository.global_connection() as conn:
        _schema(repository, conn)
        if conn.execute(f"SELECT 1 FROM deployment_moves WHERE uid = ? AND status IN ({', '.join('?' for _ in OPEN)})", (uid, *OPEN)).fetchone():
            raise ValueError('The workspace is already being moved.')
        conn.execute('INSERT INTO deployment_moves (id, uid, name, source, target, status, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                     (move_id, uid, name, source, target, 'queued', created_by, _now()))
    return get_move(repository, move_id) or {}


def asked_of(repository: Any, node_id: str) -> list[dict[str, Any]]:
    """What the portal asks of a node now, at each call until it is done."""
    asked = []
    with repository.global_connection() as conn:
        _schema(repository, conn)
        rows = [_row(row) for row in conn.execute(
            'SELECT * FROM deployment_moves WHERE source = ? OR target = ? ORDER BY created_at', (node_id, node_id)).fetchall()]
    for move in rows:
        told = {'id': move['id'], 'uid': move['uid'], 'name': move['name']}
        if move['source'] == node_id and move['status'] in ('queued', 'packing'):
            asked.append({**told, 'action': 'send'})
        elif move['target'] == node_id and move['status'] in ('ready', 'receiving'):
            asked.append({**told, 'action': 'receive', 'size_bytes': move['size_bytes'], 'sha256': move['sha256']})
        elif move['source'] == node_id and move['status'] in ('done', 'failed') and not move['source_told']:
            asked.append({**told, 'action': 'leave' if move['status'] == 'done' else 'reopen'})
    return asked


# --- what a workspace holds ------------------------------------------------------------------------------------------

def inventory(workspace: Any) -> dict[str, Any]:
    """What a workspace holds, to compare both copies: the rows of its tables and the files of its folders."""
    from contextlib import closing

    from src.modules.cdr import cdr_store
    from src.modules.core import workspace_store
    tables = {}
    with closing(workspace_store.connect(workspace.database_path)) as connection, connection:
        # (The table of a CDR kept in its columnar copy counts as it is, empty, in SQLite and in PostgreSQL alike: its rows
        # are in the files compared below.)
        cdr_store._as_it_is(connection)  # noqa: SLF001
        for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall():
            if not str(name).startswith(VOLATILE):
                tables[str(name)] = int(connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
    files = {}
    for label, folder in (('input', workspace.input_dir), ('output', workspace.output_dir),
                          ('cdr', cdr_store.store_root(workspace.database_path))):
        found = [path for path in Path(folder).rglob('*') if path.is_file() and path.suffix in ('.parquet', '') or (
            label != 'cdr' and path.is_file())] if Path(folder).is_dir() else []
        files[label] = [len(found), sum(path.stat().st_size for path in found)]
    return {'tables': tables, 'files': files}


def differences(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What the copy received lacks, or has otherwise (nothing: it is whole). A table only the copy has is one it made
    when it opened (it must be empty of what the other had)."""
    found = []
    for name, rows in (before.get('tables') or {}).items():
        other = (after.get('tables') or {}).get(name)
        if other != rows and not (other is None and rows == 0):
            found.append(f'{name}: {rows} rows sent, {other if other is not None else "none"} received')
    for label, (count, size) in (before.get('files') or {}).items():
        other = (after.get('files') or {}).get(label) or [0, 0]
        if list(other) != [count, size]:
            found.append(f'{label} files: {count} ({size} bytes) sent, {other[0]} ({other[1]} bytes) received')
    return found


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def once(key: str, work: Callable[[], Any]) -> bool:
    """Run a step in the background unless it runs already (the portal asks for it at each call)."""
    with _guard:
        if key in _running:
            return False
        _running.add(key)

    def run() -> None:
        try:
            work()
        except Exception:  # noqa: BLE001 - each step says its own problem; asked again at the next call
            LOGGER.exception('A step of a workspace move failed.')
        finally:
            with _guard:
                _running.discard(key)
    Thread(target=job_times.bind(run), name=f'workspace-move-{key[:12]}', daemon=True).start()
    return True


def package_path(folder: Path, move_id: str) -> Path:
    return Path(folder) / f'workspace-move-{move_id}.zip'


# --- the steps of a server: its own workspace packed, a package taken -------------------------------------------------

def pack(core: Any, uid: str, path: Path) -> dict[str, Any]:
    """Close the workspace for everyone and make its package; what it holds, the size and the SHA-256 of the package."""
    workspace = core.workspace_of_identity(uid)
    if workspace is None:
        raise ValueError('The workspace is no longer on this server.')
    core.close_workspace_to_move(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix('.partial')
    partial.unlink(missing_ok=True)
    # (Brought up to date first, as its package is. What it holds is counted before and after making it: the same, or
    # something was still writing to it.)
    core._upgrade_workspace_database_for_export(workspace, core.Repository(  # noqa: SLF001
        workspace.database_path, global_db_path=core.repository.global_db_path, workspace_registry_db_path=core.workspace_registry.registry_path))
    held = inventory(workspace)
    core.build_export_archive_file(f'workspace:{workspace.id}', partial)
    if changed := differences(held, inventory(workspace)):
        partial.unlink(missing_ok=True)
        raise ValueError('The workspace changed while its package was made (' + '; '.join(changed[:3]) + '). Try again.')
    partial.replace(path)
    return {'inventory': held, 'size_bytes': path.stat().st_size, 'sha256': sha256_of(path)}


def take(core: Any, uid: str, path: Path, sha256: str) -> dict[str, Any]:
    """Check a package and import its workspace, with its identity; what it holds now."""
    if sha256_of(path) != sha256:
        path.unlink(missing_ok=True)
        raise ValueError('The package did not arrive whole.')
    workspace = core.import_moved_workspace(path, uid)
    return {'inventory': inventory(workspace), 'workspace_id': workspace.id}


def reopen(core: Any, uid: str) -> None:
    workspace = core.workspace_of_identity(uid)
    if workspace is not None and workspace.status in AWAY:
        core.workspace_registry.set_status(workspace.id, 'ready')


def leave(core: Any, uid: str) -> None:
    """The workspace is whole in its new server: its copy here stays closed until a super-admin deletes it."""
    workspace = core.workspace_of_identity(uid)
    if workspace is not None and workspace.status != MOVED:
        core.workspace_registry.set_status(workspace.id, MOVED)


# --- the portal -----------------------------------------------------------------------------------------------------------

def fail(core: Any, move: dict[str, Any], problem: str) -> None:
    """The move ends as if it had not begun: the workspace is open again where it was."""
    update(core.repository, move['id'], status='failed', detail=problem[:600])
    package_path(core.export_package_dir(), move['id']).unlink(missing_ok=True)
    if move['source'] == PORTAL:
        reopen(core, move['uid'])
    core.repository.try_add_log('system', 'workspace_move_failed', json.dumps(
        {'workspace': move['name'], 'from': move['source'], 'to': move['target'], 'error': problem[:600]}))


def packed(core: Any, move: dict[str, Any], made: dict[str, Any]) -> None:
    """The package is in the portal: the other server takes it."""
    update(core.repository, move['id'], status='ready', size_bytes=int(made['size_bytes']), sha256=made['sha256'],
           inventory_json=json.dumps(made['inventory']))
    advance(core, move['id'])


def received(core: Any, move: dict[str, Any], result: dict[str, Any]) -> list[str]:
    """What the new server holds is compared with what the first one had: whole, the workspace is its own from now on."""
    found = differences(json.loads(move['inventory_json'] or '{}'), result.get('inventory') or {})
    if found:
        fail(core, move, 'The copy is not whole: ' + '; '.join(found[:6]))
        return found
    remote = registry.workspace_key(move['uid'])
    if move['source'] == PORTAL:
        workspace = core.workspace_of_identity(move['uid'])
        if workspace is not None:
            core.repository.remap_workspace_access({workspace.id: remote})
        leave(core, move['uid'])
    if move['target'] == PORTAL:
        core.repository.remap_workspace_access({remote: str(result['workspace_id'])})
    with core.repository.global_connection() as conn:
        # (The list of the portal says so now, not at the next call of each node.)
        conn.execute('DELETE FROM deployment_node_workspaces WHERE uid = ?', (move['uid'],))
        if move['target'] != PORTAL:
            conn.execute('INSERT INTO deployment_node_workspaces (uid, node_id, name, size_bytes, updated_at) VALUES (?, ?, ?, ?, ?)',
                         (move['uid'], move['target'], move['name'], int(move['size_bytes']), _now()))
    registry.forget_accounts()
    core.invalidate_module_access_cache()
    update(core.repository, move['id'], status='done', detail='', source_told=1 if move['source'] == PORTAL else 0)
    package_path(core.export_package_dir(), move['id']).unlink(missing_ok=True)
    core.repository.try_add_log('system', 'workspace_moved', json.dumps(
        {'workspace': move['name'], 'from': move['source'], 'to': move['target'], 'size_bytes': move['size_bytes'],
         'tables': len((result.get('inventory') or {}).get('tables') or {})}))
    return []


def advance(core: Any, move_id: str) -> None:
    """The step of a move the portal does itself, if any, in the background (also what a restart cut)."""
    move = get_move(core.repository, move_id)
    if move is None:
        return
    path = package_path(core.export_package_dir(), move_id)

    def own_pack() -> None:
        update(core.repository, move_id, status='packing')
        try:
            made = pack(core, move['uid'], path)
        except Exception as exc:  # noqa: BLE001 - told in the panel
            LOGGER.exception('The package of a move could not be made.')
            fail(core, move, str(exc) or type(exc).__name__)
            return
        packed(core, move, made)

    def own_take() -> None:
        update(core.repository, move_id, status='receiving')
        try:
            result = take(core, move['uid'], path, move['sha256'])
        except Exception as exc:  # noqa: BLE001 - told in the panel
            LOGGER.exception('The package of a move could not be taken.')
            fail(core, move, str(exc) or type(exc).__name__)
            return
        if received(core, get_move(core.repository, move_id) or move, result):
            # (Open where it was: the copy that is not whole goes.)
            core.remove_moved_copy(move['uid'], result['workspace_id'])
    if move['source'] == PORTAL and move['status'] in ('queued', 'packing'):
        once(move_id + '-pack', own_pack)
    elif move['target'] == PORTAL and move['status'] in ('ready', 'receiving'):
        once(move_id + '-take', own_take)


def resume(core: Any) -> None:
    """The moves a restart of the portal cut go on."""
    for move in list_moves(core.repository):
        if move['status'] in OPEN:
            advance(core, move['id'])


# --- a node ------------------------------------------------------------------------------------------------------------------

def do_asked(core: Any, asked: list[dict[str, Any]], agent: Any) -> None:
    """What the portal asks of this node, each once at a time, in the background."""
    for order in asked:
        move_id, uid, action = str(order['id']), str(order['uid']), str(order.get('action'))
        path = package_path(core.export_package_dir(), move_id)

        def say(step: str, **values: Any) -> Any:
            return agent._request('POST', f'/api/nodes/v1/moves/{move_id}/{step}', body=values)  # noqa: B023, SLF001 - run at once or bound below

        def send(move_id: str = move_id, uid: str = uid, path: Path = path, say: Callable[..., Any] = say) -> None:
            try:
                say('packing')
                made = pack(core, uid, path)
            except agent.PortalUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001 - told to the portal
                LOGGER.exception('The package of a move could not be made.')
                say('failed', error=str(exc) or type(exc).__name__)
                return
            agent.upload(f'/api/nodes/v1/moves/{move_id}/package', path)
            say('packed', **made)
            path.unlink(missing_ok=True)

        def receive(move_id: str = move_id, uid: str = uid, path: Path = path, say: Callable[..., Any] = say, order: dict[str, Any] = order) -> None:
            say('receiving')
            agent.download(f'/api/nodes/v1/moves/{move_id}/package', path, int(order.get('size_bytes') or 0))
            try:
                result = take(core, uid, path, str(order.get('sha256') or ''))
            except Exception as exc:  # noqa: BLE001 - told to the portal
                LOGGER.exception('The package of a move could not be taken.')
                say('failed', error=str(exc) or type(exc).__name__)
                return
            answer = say('received', inventory=result['inventory'])
            path.unlink(missing_ok=True)
            if not answer.get('whole'):
                # (Open where it was: the copy that is not whole goes.)
                core.remove_moved_copy(uid, result['workspace_id'])

        def end(uid: str = uid, action: str = action, say: Callable[..., Any] = say) -> None:
            leave(core, uid) if action == 'leave' else reopen(core, uid)
            say('told')
        work = {'send': send, 'receive': receive, 'leave': end, 'reopen': end}.get(action)
        if work is not None:
            once(f'{move_id}-{action}', work)
