"""What is read from a workspace, kept while the workspace stays as it was.

A read that takes long (the calls of some filters, the values a filter offers) gives the same result until something
is written to the workspace database, so its result is kept and given again while this process has written nothing to
the database and the day is the same. Nothing is kept for longer than ``KEPT_SECONDS``: some results depend on the day
(the calls stalled for some days), and what another process writes (a CDR being processed) is not seen. While the
writes of the other processes are heard through Redis (process_notices), they count as this process's own and a result
is kept up to ``KEPT_SECONDS_HEARING_OTHERS``.

The reads kept with ``refresh`` (those a page opens with, such as the values of every NQ filter) are read again while
the server is idle once the workspace changed (``refresh_outdated``, an idle task): the next visit finds them ready.
"""
from __future__ import annotations

import copy
import json
import time
from collections import OrderedDict
from datetime import date
from pathlib import Path
from threading import Lock
from typing import Any, Callable

from src.modules.core.repository import workspace_data_stamp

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

_kept: OrderedDict[tuple[str, str, str], tuple[Any, float, Any]] = OrderedDict()
_refreshed: OrderedDict[tuple[str, str, str], tuple[Any, Callable[[], Any]]] = OrderedDict()
_guard = Lock()


def data_stamp(repository: Any) -> tuple[Any, ...]:
    """The state of what a read of the workspace depends on: its database as this process wrote it, and the day."""
    return (workspace_data_stamp(repository.db_path), date.today().toordinal())


def kept(repository: Any, name: str, key: Any, read: Callable[[], Any], *, copied: bool = True,
         refresh: bool = False) -> Any:
    """The result of ``read`` for ``key``: the one kept while the workspace has not changed, else read now and kept.

    A result is given as a copy of its own (``copied``), so whoever changes it changes nobody else's; leave the copy out
    only for results nobody changes (bytes, tuples). With ``refresh`` it is read again while the server is idle once the
    workspace changed (see refresh_outdated)."""
    if getattr(repository, 'db_path', None) is None:
        return read()
    entry = (str(Path(str(repository.db_path)).resolve()), name, json.dumps(key, sort_keys=True, default=str))
    if refresh:
        with _guard:
            _refreshed[entry] = (repository, read)
            _refreshed.move_to_end(entry)
            while len(_refreshed) > REFRESHED_READS:
                _refreshed.popitem(last=False)
    hit, found = _current(entry, repository)
    if hit:
        return copy.deepcopy(found) if copied else found
    result = _read_and_keep(entry, repository, read)
    return copy.deepcopy(result) if copied else result


def _current(entry: tuple[str, str, str], repository: Any) -> tuple[bool, Any]:
    """Whether a result is kept for ``entry`` as the workspace is now, and the result."""
    stamp = data_stamp(repository)
    with _guard:
        found = _kept.get(entry)
        if found is not None and found[0] == stamp and time.monotonic() - found[1] < kept_seconds():
            _kept.move_to_end(entry)
            return True, found[2]
    return False, None


def _read_and_keep(entry: tuple[str, str, str], repository: Any, read: Callable[[], Any]) -> Any:
    # The stamp is read before the data: a result read while something was being written is never given later.
    stamp = data_stamp(repository)
    now = time.monotonic()
    result = read()
    with _guard:
        _kept[entry] = (stamp, now, result)
        _kept.move_to_end(entry)
        while len(_kept) > KEPT_RESULTS:
            _kept.popitem(last=False)
    return result


def refresh_outdated(give_way: Callable[[], Any] | None = None) -> int:
    """Read again the reads kept with ``refresh`` whose workspace changed (or that are about to expire), the most
    recently asked for first; ``give_way`` is called before each one (idle work waits there while users are active).
    Returns how many were read."""
    with _guard:
        waiting = list(reversed(_refreshed.items()))
    read_again = 0
    for entry, (repository, read) in waiting:
        stamp = data_stamp(repository)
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
