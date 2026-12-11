"""Calculations that Saved Scorings share, kept in the cache folder of the workspace (``.cache/scoring``): the National &
Geographical Areas Trends and the Points Lost Map of each methodology. Another Saved Scoring with the same CDRs,
methodology and options (or the same one calculated again) reads them instead of calculating them again.

The key of each one holds everything it depends on (the revision of its CDRs, the methodology, the options, the
Operator Maps, the Map Areas and the code of the scoring modules), so any change calculates it again. The most
recently used ones are kept, up to ``MAX_BYTES`` (compressed) per workspace.

With Redis (shared_cache), the JSON calculations are also kept there, as their files are (compressed), for
``REDIS_SECONDS``: every process of the server reads them from memory, also after their file was deleted to make room.
The Python values (write_object) stay only in their files. Each answer is counted (cache_stats, ``scoring:<kind>``):
from Redis, from the disk or worked out, with the time it saved. That time is the one the calculation took: from the
moment it was not found (or its job started, ``starting``) to the moment it is kept, in the same thread, kept in Redis
beside it. (Timed here, not by its callers: a change in the code of the scoring modules gives every key another value.)
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import pickle
import threading
import time
import zlib
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any

from src.modules.core import cache_stats, shared_cache, workspace_cache

CACHE_VERSION = 1
MAX_BYTES = 1024 ** 3
# The modules whose code calculates what is kept (their paths below src/modules): a change in any of them calculates
# it again.
CODE_MODULES = ('scoring/saved_scorings', 'scoring/scoring', 'scoring/scoring_area_summary', 'scoring/scoring_history',
                'scoring/scoring_methodologies', 'scoring/scoring_points_loss', 'scoring/scoring_vendors',
                'network/map_areas', 'network/map_area_columns')
_prune_lock = threading.Lock()
_code_version: str | None = None
# How long a calculation stays in Redis, and the time it took to work out (a few bytes, kept longer: its file may
# outlive the copy in Redis).
REDIS_SECONDS = 7 * 24 * 3600
REDIS_TIME_SECONDS = 30 * 24 * 3600
# The calculations being worked out: when each one was not found (or its job started), by thread, so the time until it
# is kept is the time it took; and the last ones each thread kept (when they were not found and when kept), so one kept
# after others of its thread that are not part of it (the parts of a map, worked out one after the other) counts only
# its own time.
PENDING_SECONDS = 24 * 3600
PENDING_KEPT = 1024
FINISHED_KEPT = 16
FINISHED_THREADS = 256
_pending: OrderedDict[tuple[int, str], float] = OrderedDict()
_finished: OrderedDict[int, deque[tuple[float, float]]] = OrderedDict()
_pending_guard = threading.Lock()


def code_version() -> str:
    global _code_version
    if _code_version is None:
        digest = hashlib.sha256()
        for name in CODE_MODULES:
            try:
                digest.update((Path(__file__).parents[1] / f'{name}.py').read_bytes())
            except OSError:
                digest.update(name.encode('utf-8'))
        _code_version = digest.hexdigest()
    return _code_version


def key_of(payload: Any) -> str:
    return hashlib.sha256(json.dumps([CACHE_VERSION, code_version(), payload], sort_keys=True, default=str,
                                     ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def _folder(repository: Any, kind: str) -> Path | None:
    db_path = getattr(repository, 'db_path', None)
    return workspace_cache.of_database(db_path, workspace_cache.SCORING) / kind if db_path else None


def stats_kind(kind: str) -> str:
    """The calculations of ``kind`` in the counts of the caches (cache_stats)."""
    return f'scoring:{kind}'


def _redis_keys(folder: Path, key: str) -> tuple[str, str] | None:
    """Where Redis keeps a calculation and the time it took (None without Redis, or before its folder exists): by the
    folder of its kind in its workspace as it is now, so a folder deleted (or another one put in its place) leaves what
    Redis kept of it unread, as its files."""
    if not shared_cache.available():
        return None
    try:
        identity = os.stat(folder).st_ino
    except OSError:
        return None
    space = hashlib.sha1(f'{folder}\0{identity}'.encode('utf-8')).hexdigest()[:20]
    return f'scoring-cache:{folder.name}:{space}:{key}', f'scoring-cache-ms:{folder.name}:{space}:{key}'


def _milliseconds(keys: tuple[str, str] | None) -> float:
    """The time the calculation kept under ``keys`` took to work out (0 when not known)."""
    raw = shared_cache.get_bytes(keys[1]) if keys is not None else None
    try:
        return max(0.0, float(raw or 0.0))
    except (TypeError, ValueError):
        return 0.0


def _from_redis(key: str) -> tuple[bool, Any]:
    """Whether Redis keeps the calculation, and the calculation."""
    raw = shared_cache.get_bytes(key)
    if raw is None:
        return False, None
    try:
        return True, json.loads(gzip.decompress(raw))
    except (OSError, EOFError, ValueError, zlib.error):
        return False, None


def _keep_time(keys: tuple[str, str] | None, milliseconds: float) -> None:
    """Keep in Redis the time a calculation took to work out (what each later answer saves)."""
    if keys is not None and milliseconds > 0:
        shared_cache.set_bytes(keys[1], f'{milliseconds:.1f}'.encode('ascii'), REDIS_TIME_SECONDS)


def _missed(folder: Path, key: str) -> None:
    """The calculation with ``key`` was not found (or its job starts): this thread works it out from now."""
    entry = (threading.get_ident(), f'{folder}/{key}')
    with _pending_guard:
        _pending[entry] = time.perf_counter()
        _pending.move_to_end(entry)
        while len(_pending) > PENDING_KEPT:
            _pending.popitem(last=False)


def _worked_out(folder: Path, kind: str, key: str) -> float:
    """Count the calculation about to be kept as worked out: the milliseconds it took in this thread since it was not
    found (0 when not known, such as one not read first by the thread that keeps it)."""
    thread, now = threading.get_ident(), time.perf_counter()
    milliseconds = 0.0
    with _pending_guard:
        started = _pending.pop((thread, f'{folder}/{key}'), None)
        if started is not None and now - started <= PENDING_SECONDS:
            finished = _finished.pop(thread, None) or deque(maxlen=FINISHED_KEPT)
            # (Not its time: what the thread kept meanwhile that was not found before it, so not a part of it.)
            begun = max([started, *(kept for missed, kept in finished if missed < started < kept)])
            milliseconds = (now - begun) * 1000
            finished.append((started, now))
            _finished[thread] = finished
            while len(_finished) > FINISHED_THREADS:
                _finished.popitem(last=False)
    cache_stats.record(stats_kind(kind), 'worked_out', milliseconds)
    return milliseconds


def starting(repository: Any, kind: str, key: str) -> None:
    """A job starts working out the calculation of ``kind`` with ``key`` (kept without being read first by its thread):
    the time until it is kept counts as the time it took."""
    folder = _folder(repository, kind)
    if folder is not None:
        _missed(folder, key)


def _to_redis(path: Path, key: str) -> None:
    """Put the file of a calculation in Redis as it is (compressed); one too large stays only in its file."""
    try:
        if path.stat().st_size > shared_cache.MAX_BYTES:
            return
        data = path.read_bytes()
    except OSError:
        return
    shared_cache.set_bytes(key, data, REDIS_SECONDS)


def read(repository: Any, kind: str, key: str) -> Any | None:
    """The calculation kept with this key, or None: from Redis, else from its file (then put in Redis too)."""
    folder = _folder(repository, kind)
    if folder is None:
        return None
    path = folder / f'{key}.json.gz'
    keys = _redis_keys(folder, key)
    if keys is not None:
        found, value = _from_redis(keys[0])
        if found:
            try:
                os.utime(path)  # (Its file, if still there, stays among the most recently used.)
            except OSError:
                pass
            cache_stats.record(stats_kind(kind), 'redis', _milliseconds(keys))
            return value
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as handle:
            value = json.load(handle)
    except (OSError, EOFError, ValueError):
        _missed(folder, key)
        return None
    try:
        os.utime(path)  # The most recently used are kept.
    except OSError:
        pass
    if keys is not None:
        _to_redis(path, keys[0])
    cache_stats.record(stats_kind(kind), 'disk', _milliseconds(keys))
    return value


def write(repository: Any, kind: str, key: str, value: Any) -> None:
    """Keep a calculation (JSON values only), in its file and in Redis; a failure to write only leaves it out."""
    folder = _folder(repository, kind)
    if folder is None:
        return
    milliseconds = _worked_out(folder, kind, key)
    temporary = folder / f'.{key}.{os.getpid()}.{threading.get_ident()}.tmp'
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with gzip.open(temporary, 'wt', encoding='utf-8', compresslevel=3) as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        os.replace(temporary, folder / f'{key}.json.gz')
    except (OSError, TypeError, ValueError):
        temporary.unlink(missing_ok=True)
        return
    if (keys := _redis_keys(folder, key)) is not None:
        _to_redis(folder / f'{key}.json.gz', keys[0])
        _keep_time(keys, milliseconds)
    _prune(folder.parent)


def read_object(repository: Any, kind: str, key: str) -> Any | None:
    """A calculation kept with write_object (Python values, such as the parts of a Points Lost Map), or None."""
    folder = _folder(repository, kind)
    if folder is None:
        return None
    path = folder / f'{key}.pkl.gz'
    try:
        with gzip.open(path, 'rb') as handle:
            value = pickle.load(handle)
    except (OSError, EOFError, ValueError, pickle.UnpicklingError, AttributeError, ImportError):
        _missed(folder, key)
        return None
    try:
        os.utime(path)
    except OSError:
        pass
    cache_stats.record(stats_kind(kind), 'disk', _milliseconds(_redis_keys(folder, key)))
    return value


def write_object(repository: Any, kind: str, key: str, value: Any) -> None:
    """Keep a calculation that is not JSON (kept in the workspace's own cache folder); a failure only leaves it out."""
    folder = _folder(repository, kind)
    if folder is None:
        return
    milliseconds = _worked_out(folder, kind, key)
    temporary = folder / f'.{key}.{os.getpid()}.{threading.get_ident()}.tmp'
    try:
        folder.mkdir(parents=True, exist_ok=True)
        # (The fastest compression: a map or a trend kept costs a fraction of a second.)
        with gzip.open(temporary, 'wb', compresslevel=1) as handle:
            pickle.dump(value, handle, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(temporary, folder / f'{key}.pkl.gz')
    except (OSError, TypeError, ValueError, pickle.PicklingError):
        temporary.unlink(missing_ok=True)
        return
    if milliseconds > 0:
        _keep_time(_redis_keys(folder, key), milliseconds)
    _prune(folder.parent)


def _prune(root: Path) -> None:
    """Delete the least recently used calculations beyond ``MAX_BYTES``."""
    with _prune_lock:
        try:
            files = [(path.stat().st_mtime, path.stat().st_size, path)
                     for pattern in ('*/*.json.gz', '*/*.pkl.gz') for path in root.glob(pattern)]
        except OSError:
            return
        total = sum(size for _mtime, size, _path in files)
        for _mtime, size, path in sorted(files):
            if total <= MAX_BYTES:
                break
            path.unlink(missing_ok=True)
            total -= size
