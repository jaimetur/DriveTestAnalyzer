"""What is read from a workspace, kept while the workspace stays as it was.

A read that takes long (the calls of some filters, the values a filter offers) gives the same result until something
is written to the workspace database, so its result is kept and given again while this process has written nothing to
the database and the day is the same. Nothing is kept for longer than ``KEPT_SECONDS``: some results depend on the day
(the calls stalled for some days), and what another process writes (a CDR being processed) is not seen. While the
writes of the other processes are heard through Redis (process_notices), they count as this process's own and a result
is kept up to ``KEPT_SECONDS_HEARING_OTHERS``.

The reads kept with ``refresh`` (those a page opens with, such as the values of every NQ filter) are read again while
the server is idle once the workspace changed (``refresh_outdated``, an idle task): the next visit finds them ready.

With Redis, a result is kept there too, by the version of the workspace every process sees (shared_cache.
workspace_version, changed at every write any process counts), for ``REDIS_SECONDS``: what one process read serves the
web and the workers, and the process itself after a restart or a deploy. Only results that come back as they went (JSON,
or bytes) go there. Each answer is counted (cache_stats): from memory, from Redis, or read, with the time it saved.

A read that never reads some groups of tables (``ignores``, see TABLE_GROUPS) is kept across the writes that only wrote
them, in this process and in Redis (phase 7 of the high-concurrency architecture, ticket #244): a Saved Scoring
calculated again no longer makes Non-Qualified Calls read every call again. While this process writes the workspace,
such a read is kept as any other (until the write ends), and not in Redis.
"""
from __future__ import annotations

import copy
import json
import time
from collections import OrderedDict
from concurrent.futures import Future
from datetime import date
from pathlib import Path
from threading import Lock
from typing import Any, Callable

from src.modules.core.repository import workspace_data_stamp, workspace_write_state

# The tables of a workspace by what they hold, for the reads that never read some of them (``ignores``): a name ending in
# ``*`` covers every table it begins. A table of no group (and ``*``, a write whose tables are not known) changes
# every read.
TABLE_GROUPS: dict[str, tuple[str, ...]] = {
    'saved_scorings': ('saved_scorings',),
    'ppt': ('design_drafts', 'design_filter_selections', 'design_ppt_jobs'),
    'reports': ('bundle_report_templates', 'bundle_report_template_slides', 'report_tasks', 'report_task_runs',
                'report_templates'),
    'assistant': ('assistant_*',),
    'query_builder': ('saved_query_builder_queries',),
    'favourites': ('network_insights_favourites',),
    'app_events': ('audit_logs',),
    'nq': ('nq_*',),
}
# What the pages that read the CDRs and the calls never read: the results of the Saved Scorings, PPT Designer, the
# reports, the AI Assistant, Query Builder, the favourites of Network Insights and App Events.
PAGES_IGNORE = ('saved_scorings', 'ppt', 'reports', 'assistant', 'query_builder', 'favourites', 'app_events')


def table_group(table: str) -> str | None:
    """The group of ``table`` (None for a table of no group)."""
    for group, names in TABLE_GROUPS.items():
        if any(table == name or (name.endswith('*') and table.startswith(name[:-1])) for name in names):
            return group
    return None

KEPT_SECONDS = 300.0
# While the process hears what the others write (Redis, process_notices), a result is kept until the workspace changes,
# at most this long.
KEPT_SECONDS_HEARING_OTHERS = 3600.0


def kept_seconds() -> float:
    """How long a result is kept at most: long while the writes of the other processes are heard, else short."""
    from src.modules.core import process_notices
    return KEPT_SECONDS_HEARING_OTHERS if process_notices.listening() else KEPT_SECONDS
KEPT_RESULTS = 384
# The reads refreshed while idle: the most recently asked for, so a page nobody opens any more is not read again.
REFRESHED_READS = 16
# How long a result stays in Redis (it is never given once the workspace changed), and the largest kept there.
REDIS_SECONDS = 12 * 3600
REDIS_MAX_BYTES = 16 * 1024 * 1024

# (stamp, when it was read, result, the milliseconds it took to read)
_kept: OrderedDict[tuple[str, str, str], tuple[Any, float, Any, float]] = OrderedDict()
_refreshed: OrderedDict[tuple[str, str, str], tuple[Any, Callable[[], Any], frozenset[str]]] = OrderedDict()
# The groups each read ignores, by its entry (the same read always ignores the same).
_ignored: dict[tuple[str, str, str], frozenset[str]] = {}
_guard = Lock()


def _changed_tables(counts: dict[str, int], ignores: frozenset[str]) -> int:
    """The writes of the tables a read that ignores ``ignores`` reads (a count that only grows)."""
    return sum(count for table, count in counts.items() if table_group(table) not in ignores)


def data_stamp(repository: Any, ignores: frozenset[str] = frozenset()) -> tuple[Any, ...]:
    """The state of what a read of the workspace depends on: its database as this process wrote it (the writes of the
    tables it reads, with ``ignores``), and the day."""
    if not ignores:
        return (workspace_data_stamp(repository.db_path), date.today().toordinal())
    writes, running, counts, epoch, file = workspace_write_state(repository.db_path)
    # (While this process writes the workspace, as any read: until the write ends.)
    return ((('tables', _changed_tables(counts, ignores), writes if running else None), file, epoch),
            date.today().toordinal())


def kept(repository: Any, name: str, key: Any, read: Callable[[], Any], *, copied: bool = True,
         refresh: bool = False, ignores: tuple[str, ...] | frozenset[str] = ()) -> Any:
    """The result of ``read`` for ``key``: the one kept while the workspace has not changed, else read now and kept.

    A result is given as a copy of its own (``copied``), so whoever changes it changes nobody else's; leave the copy out
    only for results nobody changes (bytes, tuples). With ``refresh`` it is read again while the server is idle once the
    workspace changed (see refresh_outdated). ``ignores``: the groups of tables (TABLE_GROUPS) the read never reads,
    whose writes leave it kept."""
    if getattr(repository, 'db_path', None) is None:
        return read()
    entry = (str(Path(str(repository.db_path)).resolve()), name, json.dumps(key, sort_keys=True, default=str))
    ignored = frozenset(ignores)
    with _guard:
        _ignored[entry] = ignored
        while len(_ignored) > KEPT_RESULTS * 4:
            _ignored.pop(next(iter(_ignored)))
    if refresh:
        with _guard:
            _refreshed[entry] = (repository, read, ignored)
            _refreshed.move_to_end(entry)
            while len(_refreshed) > REFRESHED_READS:
                _refreshed.popitem(last=False)
    hit, found = _current(entry, repository)
    if hit:
        return copy.deepcopy(found) if copied else found
    result = _read_and_keep(entry, repository, read)
    return copy.deepcopy(result) if copied else result


def _ignores(entry: tuple[str, str, str]) -> frozenset[str]:
    with _guard:
        return _ignored.get(entry, frozenset())


def _current(entry: tuple[str, str, str], repository: Any) -> tuple[bool, Any]:
    """Whether a result is kept for ``entry`` as the workspace is now (in this process, else in Redis), and the
    result."""
    from src.modules.core import cache_stats
    stamp = data_stamp(repository, _ignores(entry))
    with _guard:
        found = _kept.get(entry)
        if found is not None and found[0] == stamp and time.monotonic() - found[1] < kept_seconds():
            _kept.move_to_end(entry)
            cache_stats.record(entry[1], 'memory', found[3])
            return True, found[2]
    key = _redis_key(entry, stamp)
    if key is not None:
        from src.modules.core import shared_cache
        hit, result, milliseconds = _decoded(shared_cache.get_bytes(key))
        if hit:
            _keep(entry, stamp, time.monotonic(), result, milliseconds)
            cache_stats.record(entry[1], 'redis', milliseconds)
            return True, result
    return False, None


# The reads being made now, by entry and stamp: whoever asks for the same meanwhile waits for it instead of reading it
# again (under load, a dozen requests worked out the same answer at once, each slower for the others, ticket #244).
_reading: dict[tuple[Any, str], Future] = {}


def _read_and_keep(entry: tuple[str, str, str], repository: Any, read: Callable[[], Any]) -> Any:
    # The stamps are read before the data: a result read while something was being written is never given later.
    stamp = data_stamp(repository, _ignores(entry))
    flight = (entry, json.dumps(stamp, sort_keys=True, default=str))
    with _guard:
        reading = _reading.get(flight)
        owner = reading is None
        if owner:
            reading = _reading[flight] = Future()
    if not owner:
        return reading.result()
    try:
        result = _read_now(entry, stamp, read)
    except BaseException as exc:
        reading.set_exception(exc)
        raise
    else:
        reading.set_result(result)
        return result
    finally:
        with _guard:
            _reading.pop(flight, None)


def _read_now(entry: tuple[str, str, str], stamp: Any, read: Callable[[], Any]) -> Any:
    from src.modules.core import cache_stats
    key = _redis_key(entry, stamp)
    now = time.monotonic()
    started = time.perf_counter()
    result = read()
    milliseconds = (time.perf_counter() - started) * 1000
    _keep(entry, stamp, now, result, milliseconds)
    cache_stats.record(entry[1], 'worked_out', milliseconds)
    if key is not None and (encoded := _encoded(result, milliseconds)) is not None:
        from src.modules.core import shared_cache
        shared_cache.set_bytes(key, encoded, REDIS_SECONDS)
    return result


def _keep(entry: tuple[str, str, str], stamp: Any, now: float, result: Any, milliseconds: float) -> None:
    with _guard:
        _kept[entry] = (stamp, now, result, milliseconds)
        _kept.move_to_end(entry)
        while len(_kept) > KEPT_RESULTS:
            _kept.popitem(last=False)


def _redis_key(entry: tuple[str, str, str], stamp: tuple[Any, ...]) -> str | None:
    """Where the result of ``entry`` is kept in Redis for the workspace as every process sees it now (None without
    Redis): its version, the file of its database (a restore puts another one in place) and the day."""
    from src.modules.core import shared_cache
    if not shared_cache.configured():
        return None
    ignores = _ignores(entry)
    if ignores:
        state = stamp[0][0]
        if state[2] is not None:
            # (This process is writing the workspace: what it reads meanwhile stays in it.)
            return None
        versions = shared_cache.workspace_table_versions(entry[0])
        version = None if versions is None else f'{versions[0]}.t{_changed_tables(versions[1], ignores)}'
    else:
        version = shared_cache.workspace_version(entry[0])
    if version is None:
        return None
    import hashlib
    file, day = stamp[0][1], stamp[1]
    return 'kept:' + hashlib.sha1(json.dumps([*entry, version, file, day], default=str).encode('utf-8')).hexdigest()


def _encoded(result: Any, milliseconds: float) -> bytes | None:
    """A result as Redis keeps it: a header (bytes or JSON, the time it took) and the result; None for a result that
    would not come back as it went."""
    if isinstance(result, (bytes, bytearray)):
        body, kind = bytes(result), 'bytes'
    else:
        try:
            text = json.dumps(result, allow_nan=False, separators=(',', ':'))
            if json.loads(text) != result:
                return None
        except (TypeError, ValueError):
            return None
        body, kind = text.encode('utf-8'), 'json'
    if len(body) > REDIS_MAX_BYTES:
        return None
    return json.dumps({'kind': kind, 'ms': round(milliseconds, 1)}).encode('utf-8') + b'\n' + body


def _decoded(raw: bytes | None) -> tuple[bool, Any, float]:
    if not raw:
        return False, None, 0.0
    header, _, body = raw.partition(b'\n')
    try:
        meta = json.loads(header)
        value = body if meta.get('kind') == 'bytes' else json.loads(body)
    except (ValueError, AttributeError):
        return False, None, 0.0
    return True, value, float(meta.get('ms') or 0.0)


def refresh_outdated(give_way: Callable[[], Any] | None = None) -> int:
    """Read again the reads kept with ``refresh`` whose workspace changed (or that are about to expire), the most
    recently asked for first; ``give_way`` is called before each one (idle work waits there while users are active).
    Returns how many were read."""
    with _guard:
        waiting = list(reversed(_refreshed.items()))
    read_again = 0
    for entry, (repository, read, ignores) in waiting:
        stamp = data_stamp(repository, ignores)
        with _guard:
            found = _kept.get(entry)
        # (Read again a little before it expires too, so a page opened after an hour without changes finds it ready.)
        if found is not None and found[0] == stamp and time.monotonic() - found[1] < kept_seconds() * 0.9:
            continue
        if give_way is not None:
            give_way()
        try:
            _read_and_keep(entry, repository, read)
            read_again += 1
        except Exception:  # noqa: BLE001 - read when asked for, as before
            with _guard:
                _refreshed.pop(entry, None)
    return read_again


def forget() -> None:
    """Forget every kept result."""
    with _guard:
        _kept.clear()
        _refreshed.clear()
        _ignored.clear()
