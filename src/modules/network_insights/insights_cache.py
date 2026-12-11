"""The caches of Network Insights in Redis too, and their answers counted (ticket #244, phase 6).

Network Insights keeps what it works out (the analyses, the panels of the inventory snapshots, the samples of each CDR,
the cells of each inventory snapshot...) in the memory of the process and as files of the cache folder of the workspace
(``.cache/network-insights``), whose names already say everything each value depends on. With Redis:

- the values kept as JSON files are kept there too, as the exact bytes of their file: every process of the server, and
  this one after a restart or a deploy, gives them without reading or building them again. A value is looked for in the
  memory of the process, then in Redis, then in the folder (and put in Redis when found there), and only then built;
- the values kept as pickles never go there (no pickled Python objects in Redis), only the time they took to build.

Each value keeps the time it took to build (in the memory of the process and, with Redis, in a small key beside it), so
each later answer counts the time it saved (cache_stats): from memory, from Redis, from the folder, or built now.
Without Redis nothing changes: the values are kept and found as before, and only counted.
"""
from __future__ import annotations

import hashlib
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from typing import Any, Iterable

from src.modules.core import shared_cache

# Their kinds in the counts of the caches (cache_stats).
ANALYSIS = 'ni:analysis'
SNAPSHOT = 'ni:snapshot'
SNAPSHOT_BASE = 'ni:snapshot-base'
SAMPLES = 'ni:samples'
CDR_SAMPLES = 'ni:cdr-samples'
INVENTORY_INDEX = 'ni:inventory-index'
OBSERVED = 'ni:observed'
INVENTORY = 'ni:inventory'
DEPLOYMENT = 'ni:deployment'
CELLS = 'ni:cells'
SNAPSHOT_CELLS = 'ni:snapshot-cells'

# How long a value stays in Redis (a name never gets another value: what the value depends on is in its name).
REDIS_SECONDS = 7 * 24 * 3600
# The value of a file of a cache folder, and the time it took to build, by the folder (one per workspace) and its name.
VALUE_KEY = 'ni-cache:{folder}:{name}'
TIME_KEY = 'ni-ms:{folder}:{name}'
# The build times this process remembers (the newest ones).
TIMES_KEPT = 4096

_times: OrderedDict[tuple[str, str], float] = OrderedDict()
_times_guard = Lock()
_memories: list[Any] = []


def _keys(folder: Path, name: str) -> tuple[str, str]:
    scope = hashlib.sha1(str(folder).encode('utf-8')).hexdigest()[:16]
    return VALUE_KEY.format(folder=scope, name=name), TIME_KEY.format(folder=scope, name=name)


def read(folder: Path, name: str) -> tuple[bytes | None, float]:
    """The bytes of the file ``name`` of the cache folder ``folder`` kept in Redis, and the time they took to build
    (None, 0 without them, or without Redis)."""
    if not shared_cache.configured():
        return None, 0.0
    value = shared_cache.get_bytes(_keys(folder, name)[0])
    if value is None:
        return None, 0.0
    return value, build_time(folder, name)


def build_time(folder: Path, name: str, *, ask_redis: bool = True) -> float:
    """The milliseconds the value of ``name`` took to build: as this process remembers it, else as Redis keeps it (not
    asked for the answers from memory, ``ask_redis`` False), else 0 (not known)."""
    with _times_guard:
        found = _times.get((str(folder), name))
    if found is not None:
        return found
    if not ask_redis or not shared_cache.configured():
        return 0.0
    kept = shared_cache.get_json(_keys(folder, name)[1])
    milliseconds = float(kept) if isinstance(kept, (int, float)) and not isinstance(kept, bool) else 0.0
    if milliseconds:
        _remember(folder, name, milliseconds)
    return milliseconds


def keep(folder: Path, name: str, milliseconds: float, payload: bytes | None = None) -> None:
    """Remember the milliseconds the value of ``name`` took to build (in Redis too, beside the value); with
    ``payload``, the exact bytes of its file (JSON, never a pickle), the value is kept in Redis too."""
    _remember(folder, name, milliseconds)
    if not shared_cache.configured():
        return
    value_key, time_key = _keys(folder, name)
    if payload is not None:
        shared_cache.set_bytes(value_key, payload, REDIS_SECONDS)
    if milliseconds:
        shared_cache.set_json(time_key, round(float(milliseconds), 1), REDIS_SECONDS)


def forget(folder: Path, names: Iterable[str]) -> None:
    """Forget the values and build times of the files ``names`` of ``folder`` (those the folder no longer keeps)."""
    names = list(names)
    if not names:
        return
    with _times_guard:
        for name in names:
            _times.pop((str(folder), name), None)
    if shared_cache.configured():
        shared_cache.delete(*(key for name in names for key in _keys(folder, name)))


def _remember(folder: Path, name: str, milliseconds: float) -> None:
    entry = (str(folder), name)
    with _times_guard:
        _times[entry] = float(milliseconds or 0.0)
        _times.move_to_end(entry)
        while len(_times) > TIMES_KEPT:
            _times.popitem(last=False)


def in_memory(*caches: Any) -> None:
    """Register caches of the memory of this process (dictionaries) for forget_memory."""
    _memories.extend(caches)


def forget_memory() -> None:
    """Empty the caches of the memory of this process and the build times it remembers, as a process that starts
    again (tests)."""
    for cache in _memories:
        cache.clear()
    with _times_guard:
        _times.clear()
