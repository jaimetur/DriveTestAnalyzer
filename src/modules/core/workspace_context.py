"""The workspace each request works on (phase 7 of the high-concurrency architecture, ticket #244).

Each user has a workspace of its own open (``user_open_workspaces`` of the database of the application): opening one
changes what that user sees, never what the others see. Every request runs with the workspace of its user in a context
variable (set by a middleware of the server), and so does the work it queues (``bind``: the jobs of the scheduler, the
threads it starts): the paths of ``settings``, the database of the global repository and ``active_workspace`` of the
server follow it.

Work with no user (the start of the server, its schedules, idle work, a user with no workspace chosen yet) works on the
workspace of the server: the one opened last (``server_workspace``).

What each user has open is the state of this server, as its sessions are: it goes with the backups of the database of
the application, and deliberately not with exports or transfers (the workspaces of another server are others).
"""
from __future__ import annotations

import contextvars
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Callable, Iterator

_CURRENT: contextvars.ContextVar[Any] = contextvars.ContextVar('dta_open_workspace', default=None)
_SERVER: list[Any] = [None]
# The workspace the server closed (an import replacing it, for instance): closed for the users that have it open too,
# until the server opens it again.
_SERVER_CLOSED: list[str | None] = [None]
# A user that closed its workspace has none open (its pages say so) until it opens one; kept as an empty id.
CLOSED = object()
CLOSED_ID = ''

TABLE = 'user_open_workspaces'
SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    username TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    opened_at TEXT NOT NULL DEFAULT ''
);
"""
TABLE_TITLES = {TABLE: 'User Open Workspaces'}
# What each user has open, as this process read it, for this long (another process tells its changes through Redis).
KEPT_SECONDS = 30.0
_kept: dict[str, tuple[float, str | None]] = {}
_kept_guard = Lock()
_ready: set[str] = set()


def current() -> Any:
    """The workspace of this request (or of the request that queued this work), else the workspace of the server."""
    workspace = _CURRENT.get()
    if workspace is CLOSED:
        return None
    return workspace or _SERVER[0]


def in_context() -> Any:
    """The workspace of this request only (None for work with no user, or a user with its workspace closed)."""
    workspace = _CURRENT.get()
    return None if workspace is CLOSED else workspace


def server_workspace() -> Any:
    return _SERVER[0]


def set_server_workspace(workspace: Any) -> None:
    previous = _SERVER[0]
    _SERVER[0] = workspace
    if workspace is not None:
        if _SERVER_CLOSED[0] is not None:
            # (Open again: the other processes of the server let their users work on it again.)
            _announce(SERVER_REOPENED, workspace_id=_SERVER_CLOSED[0])
        _SERVER_CLOSED[0] = None
    elif previous is not None:
        _SERVER_CLOSED[0] = str(previous.id)
        # (Closed by an import replacing it, for instance: closed for the users of every process meanwhile.)
        _announce(SERVER_CLOSED, workspace_id=str(previous.id))


SERVER_CLOSED = 'server-workspace-closed'
SERVER_REOPENED = 'server-workspace-reopened'


def _announce(kind: str, **fields: Any) -> None:
    try:
        from src.modules.core import process_notices
        process_notices.announce(kind, **fields)
    except Exception:  # noqa: BLE001 - without Redis there is one process
        pass


def _heard_closed(notice: dict[str, Any]) -> None:
    _SERVER_CLOSED[0] = str(notice.get('workspace_id') or '') or None


def _heard_reopened(notice: dict[str, Any]) -> None:
    if _SERVER_CLOSED[0] is not None and _SERVER_CLOSED[0] == str(notice.get('workspace_id') or ''):
        _SERVER_CLOSED[0] = None


def closed_by_server(workspace_id: str) -> bool:
    """Whether the server closed ``workspace_id`` and has not opened it again."""
    return _SERVER_CLOSED[0] is not None and _SERVER_CLOSED[0] == str(workspace_id)


@contextmanager
def using(workspace: Any) -> Iterator[None]:
    """Work on ``workspace`` meanwhile (None: the workspace of the server)."""
    token = _CURRENT.set(workspace)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def set_for_request(workspace: Any) -> contextvars.Token:
    return _CURRENT.set(workspace)


def reset(token: contextvars.Token) -> None:
    _CURRENT.reset(token)


def bind(callback: Callable[..., Any]) -> Callable[..., Any]:
    """``callback`` run later (in a job, a thread) on the workspace it was given now."""
    workspace = _CURRENT.get()
    if workspace is None or workspace is CLOSED:
        return callback

    def bound(*args: Any, **kwargs: Any) -> Any:
        with using(workspace):
            return callback(*args, **kwargs)
    bound.__wrapped__ = callback  # type: ignore[attr-defined]
    return bound


# -- the settings and the repository of the server follow it ---------------------------------------------------------
# The paths of ``settings`` that are those of the workspace.
PATHS = ('database_path', 'input_dir', 'output_dir', 'export_dir', 'slides_templates_dir')


def follow(settings: Any, repository: Any) -> None:
    """The workspace paths of ``settings`` and the database of ``repository`` (both of the server) are those of the
    workspace of the request; outside a request, those of the workspace of the server (set on them as before)."""
    settings_class = type(settings)
    if not getattr(settings_class, '_follows_workspace', False):
        def settings_attribute(self: Any, name: str) -> Any:
            if name in PATHS:
                workspace = in_context()
                if workspace is not None:
                    return getattr(workspace, name)
            return settings_class.__getattribute__(self, name)
        followed = type(settings_class.__name__, (settings_class,), {
            '__slots__': (), '_follows_workspace': True, '__getattribute__': settings_attribute,
            '__doc__': settings_class.__doc__, '__module__': settings_class.__module__})
        object.__setattr__(settings, '__class__', followed)
    repository_class = type(repository)
    if not getattr(repository_class, '_follows_workspace', False):
        def get_path(self: Any) -> Any:
            workspace = in_context()
            return workspace.database_path if workspace is not None else self.__dict__['_server_db_path']

        def set_path(self: Any, value: Any) -> None:
            self.__dict__['_server_db_path'] = value
        repository.__dict__['_server_db_path'] = repository.__dict__.pop('db_path')
        repository.__class__ = type(repository_class.__name__, (repository_class,), {
            '_follows_workspace': True, 'db_path': property(get_path, set_path),
            '__doc__': repository_class.__doc__, '__module__': repository_class.__module__})


# -- what each user has open ------------------------------------------------------------------------------------------

def _key(conn: Any) -> str:
    if getattr(conn, 'dialect', 'sqlite') == 'sqlite':
        return 'sqlite:' + str(conn.execute('PRAGMA database_list').fetchone()[2])
    return f"{getattr(conn, 'dialect', '')}:{getattr(conn, '_schema', '')}"


def ensure_schema(conn: Any) -> None:
    key = _key(conn)
    if key in _ready:
        return
    conn.executescript(SCHEMA_SQL)
    _ready.add(key)


def open_workspace_id(repository: Any, username: str) -> str | None:
    """The workspace ``username`` has open (None: it chose none, it works on the workspace of the server)."""
    name = str(username or '').casefold()
    if not name:
        return None
    now = time.monotonic()
    with _kept_guard:
        found = _kept.get(name)
        if found is not None and now - found[0] < KEPT_SECONDS:
            return found[1]
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute(f'SELECT workspace_id FROM {TABLE} WHERE username = ?', (name,)).fetchone()
    workspace_id = str(row[0]) if row else None
    with _kept_guard:
        _kept[name] = (now, workspace_id)
    return workspace_id


def kept_open_workspace_id(username: str) -> tuple[bool, str | None]:
    """What open_workspace_id gives, from the memory of this process only: (whether it knows it, the id)."""
    name = str(username or '').casefold()
    with _kept_guard:
        found = _kept.get(name)
    if found is None or time.monotonic() - found[0] >= KEPT_SECONDS:
        return False, None
    return True, found[1]


def set_open_workspace(repository: Any, username: str, workspace_id: str | None) -> None:
    """``username`` opens ``workspace_id`` (None: none, the workspace of the server); the other processes are told."""
    name = str(username or '').casefold()
    if not name:
        return
    with repository.global_connection() as conn:
        ensure_schema(conn)
        if workspace_id is None:
            conn.execute(f'DELETE FROM {TABLE} WHERE username = ?', (name,))
        else:
            conn.execute(f'INSERT INTO {TABLE} (username, workspace_id, opened_at) VALUES (?, ?, ?) '
                         'ON CONFLICT(username) DO UPDATE SET workspace_id = excluded.workspace_id, opened_at = excluded.opened_at',
                         (name, str(workspace_id), datetime.now(timezone.utc).isoformat(timespec='seconds')))
    forget(name)
    from src.modules.core import process_notices
    process_notices.announce(OPENED, username=name)


def forget(username: str | None = None) -> None:
    with _kept_guard:
        if username is None:
            _kept.clear()
        else:
            _kept.pop(str(username).casefold(), None)


def forget_schemas() -> None:
    """(The databases of the application deleted, by Reset Application.) Their tables are made again when used."""
    _ready.clear()


def workspaces_in_use(repository: Any) -> set[str]:
    """The workspaces some user has open."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        return {str(row[0]) for row in conn.execute(f'SELECT DISTINCT workspace_id FROM {TABLE}').fetchall()}


def drop_workspace(repository: Any, workspace_id: str) -> int:
    """A workspace deleted: the users that had it open work on the workspace of the server again."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        removed = conn.execute(f'DELETE FROM {TABLE} WHERE workspace_id = ?', (str(workspace_id),)).rowcount or 0
    forget()
    return int(removed)


SEEDED_STATE_KEY = 'user_open_workspaces_seeded'


def seed_once(repository: Any, workspace_id: str) -> int:
    """Once: every account keeps the workspace open when each user got a workspace of its own (that of the server then),
    so opening another one later never changes it for the others. Returns how many accounts were given it."""
    if repository.get_application_state(SEEDED_STATE_KEY):
        return 0
    seeded = 0
    with repository.global_connection() as conn:
        ensure_schema(conn)
        when = datetime.now(timezone.utc).isoformat(timespec='seconds')
        for (username,) in conn.execute('SELECT username FROM users').fetchall():
            seeded += conn.execute(f'INSERT INTO {TABLE} (username, workspace_id, opened_at) VALUES (?, ?, ?) '
                                   'ON CONFLICT(username) DO NOTHING', (str(username).casefold(), str(workspace_id), when)).rowcount or 0
    repository.set_application_state(SEEDED_STATE_KEY, datetime.now(timezone.utc).isoformat(timespec='seconds'))
    forget()
    return seeded


OPENED = 'workspace-opened'


def _heard_opened(notice: dict[str, Any]) -> None:
    forget(notice.get('username'))


def listen() -> None:
    """Forget what another process tells a user opened; close for the users of this process what another process closed
    (an import replacing a workspace), until it opens it again."""
    from src.modules.core import process_notices
    process_notices.on(OPENED, _heard_opened)
    process_notices.on(SERVER_CLOSED, _heard_closed)
    process_notices.on(SERVER_REOPENED, _heard_reopened)
