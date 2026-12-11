"""How much the caches of the application save (ticket #244, phase 6 of the high-concurrency architecture).

Every cache that keeps something long to work out (the reads kept of a workspace, the views of E2E Analysis, the tests of
the NQ call maps, the results of the Saved Scorings as served) tells here, each time it is asked, whether it answered
from the memory of the process, from Redis or had to work the answer out, and how long that takes. Each process counts
per minute and kind, and every few seconds adds its counts to Redis (one hash per minute, kept a day), where the counts
of every process meet; without Redis each process answers with its own. The panel of the status bar shows, for
administrators, how many answers came from a cache and the time they saved: the time the answer took to work out, for
each answer given without working it out again.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import defaultdict
from typing import Any, Callable

LOGGER = logging.getLogger(__name__)
KEEP_MINUTES = 24 * 60
FLUSH_SECONDS = 5.0
KEY = 'cache:{minute}'
# The counts of each minute and kind: answers from the memory of the process, from Redis, worked out; the time saved
# and the time spent working answers out (milliseconds); answers from the files of the cache folder of the workspace.
MEMORY, REDIS, WORKED_OUT, SAVED_MS, SPENT_MS, DISK = range(6)
FIELDS = ('memory', 'redis', 'worked_out', 'saved_ms', 'spent_ms', 'disk')
SOURCES = {'memory': MEMORY, 'redis': REDIS, 'disk': DISK}

_guard = threading.Lock()
_local: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0] * len(FIELDS))
_pending: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0] * len(FIELDS))
_flusher_pid = 0


def record(kind: str, source: str, milliseconds: float) -> None:
    """Count one answer of the cache ``kind``: ``source`` is ``memory``, ``redis`` or ``disk`` (``milliseconds`` saved:
    what the answer took to work out, 0 when not known) or ``worked_out`` (``milliseconds`` it took now)."""
    minute = int(time.time() // 60)
    milliseconds = max(0.0, float(milliseconds or 0.0))
    with _guard:
        for store in (_local, _pending):
            counts = store[(minute, kind)]
            if source == 'worked_out':
                counts[WORKED_OUT] += 1
                counts[SPENT_MS] += milliseconds
            else:
                counts[SOURCES.get(source, MEMORY)] += 1
                counts[SAVED_MS] += milliseconds
        _start_flusher()
    if len(_local) > 50000:
        _forget_old()


class Timer:
    """The time a value takes to work out: ``with Timer() as timer: ...`` then ``timer.milliseconds``."""

    def __enter__(self) -> 'Timer':
        self.started = time.perf_counter()
        self.milliseconds = 0.0
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.milliseconds = (time.perf_counter() - self.started) * 1000


def _forget_old() -> None:
    oldest = int(time.time() // 60) - KEEP_MINUTES
    with _guard:
        for key in [key for key in _local if key[0] < oldest]:
            del _local[key]


def _start_flusher() -> None:
    global _flusher_pid
    if _flusher_pid == os.getpid():
        return
    _flusher_pid = os.getpid()
    threading.Thread(target=_flush_loop, name='dta-cache-stats', daemon=True).start()


def _flush_loop() -> None:
    pid = os.getpid()
    while _flusher_pid == pid:
        time.sleep(FLUSH_SECONDS)
        try:
            flush()
            _forget_old()
        except Exception:  # noqa: BLE001 - counts of the caches: never in the way of the caches themselves
            LOGGER.debug('Cache counts not added to Redis', exc_info=True)


def flush() -> bool:
    """Add the counts of this process since the last flush to Redis (whether they went)."""
    from src.modules.core import shared_cache
    with _guard:
        if not _pending:
            return True
        pending = dict(_pending)
        _pending.clear()
    if not shared_cache.available():
        return False
    try:
        pipe = shared_cache.client().pipeline(transaction=False)
        for (minute, kind), counts in pending.items():
            key = shared_cache.KEY_PREFIX + KEY.format(minute=minute)
            for index, value in enumerate(counts):
                if value:
                    if index in (SAVED_MS, SPENT_MS):
                        pipe.hincrbyfloat(key, f'{kind}\t{index}', round(value, 3))
                    else:
                        pipe.hincrby(key, f'{kind}\t{index}', int(value))
            pipe.expire(key, KEEP_MINUTES * 60)
        pipe.execute()
        return True
    except Exception:  # noqa: BLE001 - lost counts of a few seconds, the local ones stay
        shared_cache._failed()  # noqa: SLF001
        return False


def _read(minutes: int) -> tuple[dict[str, list[float]], str]:
    """The counts of the last ``minutes`` per kind: of every process (Redis) or of this one."""
    from src.modules.core import shared_cache
    now = int(time.time() // 60)
    wanted = range(now - minutes + 1, now + 1)
    merged: dict[str, list[float]] = defaultdict(lambda: [0.0] * len(FIELDS))
    if shared_cache.available():
        try:
            flush()
            pipe = shared_cache.client().pipeline(transaction=False)
            for minute in wanted:
                pipe.hgetall(shared_cache.KEY_PREFIX + KEY.format(minute=minute))
            for values in pipe.execute():
                for field, value in (values or {}).items():
                    kind, _, index = (field.decode() if isinstance(field, bytes) else field).rpartition('\t')
                    merged[kind][int(index)] += float(value)
            return merged, 'server'
        except Exception:  # noqa: BLE001 - the counts of this process instead
            shared_cache._failed()  # noqa: SLF001
            merged.clear()
    with _guard:
        for (minute, kind), counts in _local.items():
            if minute in wanted:
                row = merged[kind]
                for index, value in enumerate(counts):
                    row[index] += value
    return merged, 'process'


def summary(minutes: int = 15, top: int = 6, describe: Callable[[str], str] | None = None) -> dict[str, Any]:
    """The answers of the caches in the last ``minutes``: how many came from the memory of a process, from Redis, how
    many were worked out, the time saved and spent, and the kinds that saved the most (named by ``describe``)."""
    merged, scope = _read(max(1, min(KEEP_MINUTES, minutes)))
    totals = [0.0] * len(FIELDS)
    kinds = []
    for kind, counts in merged.items():
        for index, value in enumerate(counts):
            totals[index] += value
        answers = counts[MEMORY] + counts[REDIS] + counts[DISK] + counts[WORKED_OUT]
        if answers:
            kinds.append({'kind': kind, 'label': _described(describe, kind), 'memory': int(counts[MEMORY]),
                          'redis': int(counts[REDIS]), 'disk': int(counts[DISK]), 'worked_out': int(counts[WORKED_OUT]),
                          'saved_ms': round(counts[SAVED_MS]), 'spent_ms': round(counts[SPENT_MS])})
    kinds.sort(key=lambda item: (item['saved_ms'], item['memory'] + item['redis'] + item['disk']), reverse=True)
    answers = totals[MEMORY] + totals[REDIS] + totals[DISK] + totals[WORKED_OUT]
    return {'minutes': minutes, 'scope': scope, 'answers': int(answers), 'memory': int(totals[MEMORY]),
            'redis': int(totals[REDIS]), 'disk': int(totals[DISK]), 'worked_out': int(totals[WORKED_OUT]),
            'hit_percent': round((totals[MEMORY] + totals[REDIS] + totals[DISK]) * 100 / answers, 1) if answers else None,
            'saved_ms': round(totals[SAVED_MS]), 'spent_ms': round(totals[SPENT_MS]),
            'top': [item for item in kinds if item['saved_ms'] or item['worked_out']][:top]}


def _described(describe: Callable[[str], str] | None, kind: str) -> str:
    if describe is None:
        return kind
    try:
        return describe(kind) or kind
    except Exception:  # noqa: BLE001 - the kind itself
        return kind


def reset() -> None:
    """(Tests.) Forget the counts of this process."""
    with _guard:
        _local.clear()
        _pending.clear()
