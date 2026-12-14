"""The preparations of the PPT Designs and the models of their charts, kept in the cache folder of the workspace
(``.cache/ppt-designer``) so a restart restores them instead of working them out again.

Each one is a gzip file named after its key, which changes with what it was made from (the CDRs and their revisions,
the selection, the template and format, the mappings and the renderer), so any change works it out again. A file is
written to a temporary file and then renamed, so a file under its final name is always complete; one that cannot be read
(cut by a crash or a full disk) is deleted and worked out again. The most recently used are kept, up to ``MAX_MB`` per
workspace (``DRIVETEST_ANALYZER_PPT_CHART_CACHE_MB``), and what nothing has used for ``UNUSED_DAYS`` days goes.

A cache: left out of backups, exports and transfers, moved with its workspace when it is renamed, deleted with it, and
emptied by Clear workspace cache (the folder is set aside at once and deleted in the background).

With Redis (shared_cache, when the deployment gives one) each value is kept there too, for ``REDIS_SECONDS``: the same
gzip bytes as its file, after a header with the time the value took to work out. A value is looked for in Redis first,
then in its file (and then put in Redis), so what one process of the server worked out serves the others, and a value
whose file the size limit removed is still found. Each answer is counted (cache_stats) with the time it saved.
"""
from __future__ import annotations

import gzip
import json
import os
import shutil
import sqlite3
import threading
import time
import zlib
from collections import OrderedDict
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from src.modules.core import cache_stats, shared_cache, workspace_cache, workspace_store

MODULE_FOLDER = workspace_cache.PPT_DESIGNER
# The cache folder, relative to the workspace folder.
CACHE_FOLDER = f'{workspace_cache.CACHE_FOLDER}/{MODULE_FOLDER}'
# A folder set aside by Clear workspace cache (beside it), deleted in the background (and when the workspace opens, if
# the deletion was cut short).
TRASH_PREFIX = f'{MODULE_FOLDER}{workspace_cache.REMOVING_SUFFIX}'
MAX_MB = 1024
UNUSED_DAYS = 30
# The unused files and the temporary files left by a write cut short are looked for again after this many seconds.
RESCAN_SECONDS = 24 * 60 * 60
STALE_TEMPORARY_SECONDS = 60 * 60
# A file read or found again is marked as used at most this often (its modification time).
TOUCH_SECONDS = 60 * 60
# The tables of the workspace database that held them in earlier versions.
DATABASE_TABLES = ('design_chart_models', 'design_preview_manifests')
# The kinds of value cache_stats counts, by the folder that holds them in the cache folder.
CHART_KIND = 'ppt:chart-data'
PREPARATION_KIND = 'ppt:preparation'
KINDS = {'charts': CHART_KIND, 'preparations': PREPARATION_KIND}
# How long a value stays in Redis, and the largest file kept there too (Redis holds the caches of every module).
# (Two weeks: the data of the charts are among the slowest to make again, with the Scoring results.)
REDIS_SECONDS = 14 * 24 * 3600
REDIS_MAX_BYTES = 16 * 1024 * 1024
REDIS_KEY = 'ppt-designer:{hash}'
# A token of each cache folder in Redis, part of the keys of its values: Clear workspace cache gives it a new one, so
# what was kept before is never read again (it expires on its own). Kept longer than the values.
EPOCH_KEY = 'ppt-designer-epoch:{hash}'
EPOCH_SECONDS = 30 * 24 * 3600

_lock = threading.Lock()
# What each cache folder holds (path -> (last use, size)), read once and then kept up to date.
_indexes: dict[str, dict[str, Any]] = {}
# The time each value took to work out (by the name of its file), as this process knows it: given when it is written,
# read with it from Redis. The answers from memory and from the files tell it as the time they saved (0 when not known).
MILLISECONDS_KEPT = 8192
_milliseconds: OrderedDict[str, float] = OrderedDict()
_milliseconds_guard = threading.Lock()


def limit_bytes() -> int:
    try:
        megabytes = float(os.environ.get('DRIVETEST_ANALYZER_PPT_CHART_CACHE_MB') or MAX_MB)
    except ValueError:
        megabytes = MAX_MB
    return int(max(0.0, megabytes) * 1024 * 1024)


def root_of(workspace: str | Path) -> Path:
    """The cache folder of a workspace, given its database."""
    return workspace_cache.of_database(workspace, MODULE_FOLDER)


def _root_of_file(path: Path) -> Path | None:
    """The cache folder that holds a file."""
    return next((parent for parent in path.parents
                 if parent.name == MODULE_FOLDER and parent.parent.name == workspace_cache.CACHE_FOLDER), None)


def chart_path(workspace: str | Path, key: str) -> Path:
    return root_of(workspace) / 'charts' / key[:2] / f'{key}.json.gz'


def preparation_key(version: int, design_id: str, fingerprint: str) -> str:
    return sha256(f'{version}:{design_id}:{fingerprint}'.encode()).hexdigest()


def _design_folder(workspace: str | Path, design_id: str) -> Path:
    return root_of(workspace) / 'preparations' / sha256(design_id.encode()).hexdigest()[:32]


def preparation_path(workspace: str | Path, design_id: str, key: str) -> Path:
    return _design_folder(workspace, design_id) / f'{key}.json.gz'


def _index(root: Path) -> dict[str, Any]:
    """The index of a cache folder (with the lock held): read again when it is new or old."""
    index = _indexes.get(str(root))
    if index is not None and time.time() - index['scanned'] < RESCAN_SECONDS:
        return index
    now = time.time()
    files: dict[str, tuple[float, int]] = {}
    if root.is_dir():
        for folder, _folders, names in os.walk(root):
            for name in names:
                path = os.path.join(folder, name)
                try:
                    stat = os.stat(path)
                    if name.endswith('.tmp'):
                        # Left by a write cut short (a crash, a full disk).
                        if now - stat.st_mtime > STALE_TEMPORARY_SECONDS:
                            os.unlink(path)
                    elif not name.endswith('.json.gz') or now - stat.st_mtime > UNUSED_DAYS * 86400:
                        os.unlink(path)
                    else:
                        files[path] = (stat.st_mtime, stat.st_size)
                except OSError:
                    continue
    index = {'scanned': now, 'files': files, 'total': sum(size for _mtime, size in files.values())}
    _indexes[str(root)] = index
    return index


def _noted(path: Path, size: int | None) -> None:
    """Note a file written (with its size), used again (``size`` None) or removed (``size`` -1)."""
    root = _root_of_file(path)
    if root is None:
        return
    with _lock:
        index = _indexes.get(str(root))
        if index is None:
            return
        previous = index['files'].pop(str(path), None)
        if previous:
            index['total'] -= previous[1]
        if size is None and previous:
            size = previous[1]
        if size is not None and size >= 0:
            index['files'][str(path)] = (time.time(), size)
            index['total'] += size


def _prune(root: Path) -> None:
    """Delete the least recently used files beyond the size kept, down to nine tenths of it."""
    limit = limit_bytes()
    with _lock:
        index = _index(root)
        if index['total'] <= limit:
            return
        for path, (_mtime, size) in sorted(index['files'].items(), key=lambda item: item[1][0]):
            if index['total'] <= limit * 0.9:
                break
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            except OSError:
                continue
            del index['files'][path]
            index['total'] -= size


def _touch(path: Path, mtime: float) -> None:
    if time.time() - mtime > TOUCH_SECONDS:
        try:
            os.utime(path)
        except OSError:
            return
        _noted(path, None)


def kind_of(path: Path) -> str:
    """The kind of the value kept in ``path``, as cache_stats counts it: by its folder (charts/<xx>/<key> or
    preparations/<design>/<key>)."""
    return KINDS.get(path.parent.parent.name, CHART_KIND)


def built_milliseconds(path: Path) -> float:
    """The time the value kept in ``path`` took to work out, as this process knows it (0 when not known)."""
    with _milliseconds_guard:
        return _milliseconds.get(path.name, 0.0)


def _remember(path: Path, milliseconds: float) -> None:
    if not milliseconds or milliseconds <= 0:
        return
    with _milliseconds_guard:
        _milliseconds[path.name] = float(milliseconds)
        _milliseconds.move_to_end(path.name)
        while len(_milliseconds) > MILLISECONDS_KEPT:
            _milliseconds.popitem(last=False)


def _epoch_key(root: Path) -> str:
    return EPOCH_KEY.format(hash=sha256(str(root).encode()).hexdigest()[:32])


def _redis_keys(*paths: Path) -> list[str] | None:
    """Where ``paths`` (values, or the folder of the preparations of a Design) of one cache folder are kept in Redis:
    by the folder, its token and their place in it. None without Redis."""
    if not paths or not shared_cache.available():
        return None
    root = _root_of_file(paths[0])
    if root is None:
        return None
    key = _epoch_key(root)
    epoch = shared_cache.get_json(key)
    if not isinstance(epoch, str) or not epoch:
        # (None yet, or Redis lost it: a new one, under which nothing kept before is found.)
        epoch = uuid4().hex
        if not shared_cache.set_json(key, epoch, EPOCH_SECONDS):
            return None
    return [REDIS_KEY.format(hash=sha256(f'{root}\n{epoch}\n{path.relative_to(root).as_posix()}'.encode()).hexdigest())
            for path in paths]


def _redis_value(key: str) -> tuple[dict | None, float]:
    """The value kept in Redis under ``key`` and the time it took to work out (None when there is none)."""
    packed = shared_cache.get_bytes(key)
    if not packed:
        return None, 0.0
    header, _, raw = packed.partition(b'\n')
    try:
        milliseconds = float(json.loads(header).get('ms') or 0.0)
        value = json.loads(gzip.decompress(raw))
    except (OSError, EOFError, ValueError, TypeError, AttributeError, zlib.error):
        return None, 0.0
    return (value, milliseconds) if isinstance(value, dict) else (None, 0.0)


def _keep_in_redis(path: Path, keys: list[str], raw: bytes, milliseconds: float) -> None:
    """Keep the gzip bytes of the file of ``path`` in Redis (``keys`` from _redis_keys of it and, for a preparation, of
    the folder of its Design, which tells has_preparation that the Design has one kept)."""
    if len(raw) > REDIS_MAX_BYTES:
        return
    packed = json.dumps({'ms': round(float(milliseconds or 0.0), 1)}).encode() + b'\n' + raw
    if shared_cache.set_bytes(keys[0], packed, REDIS_SECONDS) and len(keys) > 1:
        shared_cache.set_json(keys[1], 1, REDIS_SECONDS)


def _keys_of(path: Path) -> list[str] | None:
    """The Redis keys _keep_in_redis takes for ``path``."""
    return _redis_keys(path, path.parent) if kind_of(path) == PREPARATION_KIND else _redis_keys(path)


def read(path: Path) -> dict | None:
    """The value kept in ``path`` (in Redis, else in its file, then put in Redis too), or None; a file that cannot be
    read is deleted. Each value found is counted (cache_stats) with the time it saved."""
    keys = _keys_of(path)
    if keys is not None:
        value, milliseconds = _redis_value(keys[0])
        if value is not None:
            _remember(path, milliseconds)
            cache_stats.record(kind_of(path), 'redis', milliseconds)
            return value
    try:
        mtime = path.stat().st_mtime
        raw = path.read_bytes()
        value = json.loads(gzip.decompress(raw))
    except FileNotFoundError:
        return None
    except (OSError, EOFError, ValueError, zlib.error):
        _forget_file(path)
        return None
    if not isinstance(value, dict):
        _forget_file(path)
        return None
    _touch(path, mtime)
    milliseconds = built_milliseconds(path)
    cache_stats.record(kind_of(path), 'disk', milliseconds)
    if keys is not None:
        _keep_in_redis(path, keys, raw, milliseconds)
    return value


def exists(path: Path) -> bool:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return False
    _touch(path, mtime)
    return True


def write(path: Path, value: Any, milliseconds: float | None = None) -> bool:
    """Keep a value (JSON values only): written whole under a temporary name, then renamed, and put in Redis too with
    the time it took to work out (``milliseconds``, when given). Returns whether it was kept; a failure (a full disk)
    only leaves it out."""
    temporary = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    keys = _keys_of(path)
    raw = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(temporary, 'wb', compresslevel=6) as handle:
            handle.write(json.dumps(value, separators=(',', ':'), default=str).encode())
        size = temporary.stat().st_size
        if keys is not None and size <= REDIS_MAX_BYTES:
            raw = temporary.read_bytes()
        os.replace(temporary, path)
    except (OSError, TypeError, ValueError):
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    _remember(path, milliseconds or 0.0)
    if keys is not None and raw is not None:
        _keep_in_redis(path, keys, raw, built_milliseconds(path))
    root = _root_of_file(path)
    if root is None:
        return True
    with _lock:
        _index(root)
    _noted(path, size)
    _prune(root)
    return True


def forget(path: Path) -> None:
    """Forget the value kept in ``path``: its file and what Redis keeps of it."""
    keys = _redis_keys(path)
    if keys is not None:
        shared_cache.delete(*keys)
    _forget_file(path)


def _forget_file(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return
    _noted(path, -1)


def has_preparation(workspace: str | Path, design_id: str) -> bool:
    """Whether a preparation of the Design is kept: in its folder, else (with Redis) in Redis."""
    folder = _design_folder(workspace, design_id)
    try:
        if any(folder.glob('*.json.gz')):
            return True
    except OSError:
        pass
    keys = _redis_keys(folder)
    return keys is not None and shared_cache.get_json(keys[0]) is not None


def usage(workspace: str | Path) -> tuple[int, int]:
    """The files kept for a workspace and their size in bytes."""
    root = root_of(workspace)
    with _lock:
        index = _index(root)
        return len(index['files']), index['total']


def trash_folders(workspace_root: Path) -> list[Path]:
    try:
        root = workspace_cache.cache_root(workspace_root)
        return sorted(path for path in root.glob(f'{TRASH_PREFIX}*') if path.is_dir())
    except OSError:
        return []


def clear(workspace: str | Path) -> Path | None:
    """Empty the cache of a workspace at once: its folder is set aside (returned) for the caller to delete, and what
    Redis keeps of it is never read again (a new token of the folder)."""
    root = root_of(workspace)
    if shared_cache.available():
        shared_cache.set_json(_epoch_key(root), uuid4().hex, EPOCH_SECONDS)
    with _lock:
        _indexes.pop(str(root), None)
        if not root.exists():
            return None
        trash = root.with_name(f'{TRASH_PREFIX}{uuid4().hex[:12]}')
        try:
            os.replace(root, trash)
        except OSError:
            shutil.rmtree(root, ignore_errors=True)
            return None
    return trash


def move_database_rows(database_path: str | Path, preparation_name: Callable[[dict], str | None]) -> dict[str, int]:
    """Move what earlier versions kept in the workspace database to the cache folder and drop their tables.
    ``preparation_name`` gives the key of a preparation (None leaves it out). Returns what was moved."""
    moved = {'charts': 0, 'preparations': 0, 'bytes': 0}
    with closing(workspace_store.connect(database_path, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute(
            f"SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ({', '.join('?' for _ in DATABASE_TABLES)})",
            DATABASE_TABLES,
        )}
        if not tables:
            return moved

        def rows(query: str):
            for row in connection.execute(query):
                try:
                    yield row[0], json.loads(zlib.decompress(row[1]))
                except (zlib.error, ValueError, TypeError):
                    continue

        if 'design_chart_models' in tables:
            for key, value in rows('SELECT cache_key, model FROM design_chart_models'):
                path = chart_path(database_path, key)
                if isinstance(value, dict) and write(path, value):
                    moved['charts'] += 1
                    moved['bytes'] += path.stat().st_size
        if 'design_preview_manifests' in tables:
            for _key, value in rows('SELECT cache_key, manifest FROM design_preview_manifests'):
                key = preparation_name(value) if isinstance(value, dict) else None
                path = preparation_path(database_path, str(value.get('design_id') or ''), key) if key else None
                if path is not None and write(path, value):
                    moved['preparations'] += 1
                    moved['bytes'] += path.stat().st_size
        with connection:
            for table in DATABASE_TABLES:
                connection.execute(f'DROP TABLE IF EXISTS {table}')
    return moved
