"""The result of a Saved Scoring as served, built in a process of its own (see scoring_served_result, ticket #188).

Building the views of a large result keeps a processor busy for up to a minute: in the process of the application it
would slow down the requests of every other user meanwhile. Its pieces (the whole result and each NR Mode, the Best
Network and the Most Reliable scoring of each, and their areas, split in parts) are built at the same time, each in a
process forked from this one. The parent sends the inputs pickled on stdin (it may start the process a little before it
has them, so it is ready by then); the process leaves the result as served (JSON compressed with gzip) in the file it was
given, or the error in its error file.
"""
from __future__ import annotations

import gc
import logging
import marshal
import os
import pickle
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

# How many pieces of a result are built at the same time (up to twelve: three parts, two scorings, their views and areas;
# and the parts of the areas), whatever their number: half the processors at most, the others are for the users.
PIECES_AT_ONCE = max(1, min(8, (os.cpu_count() or 1) // 2))

# The exit code of a result whose views cannot be built (its message is in the error file).
VIEWS_ERROR = 3
# The exit code of a process started ahead that was given nothing to build for this long.
NOT_NEEDED = 4
NOT_NEEDED_SECONDS = 60


def _end_with_the_application() -> None:
    """End this process when the application that started it ends (a restart, a deployment)."""
    parent = os.getppid()
    while True:
        time.sleep(2)
        if os.getppid() != parent:
            os._exit(1)


def _watch_the_parent() -> None:
    threading.Thread(target=_end_with_the_application, name='scoring-result-parent', daemon=True).start()


def _piece(number: int) -> Any:
    global _in_a_piece
    with _room:
        _in_a_piece = True
        try:
            return _pieces[number]()
        finally:
            _in_a_piece = False


# What the processes of the pieces build: they are forked once it is set, so nothing is sent to them.
_pieces: list[Callable[[], Any]] = []
# The places of the pieces being built, shared by every process of a result, and whether this process has one.
_room: Any = None
_in_a_piece = False


def run_at_once(pieces: list[Callable[[], Any]]) -> list[Any]:
    """What each piece returns, in their order, each built in a process forked from this one (Linux, where the server
    runs; elsewhere one after the other). A piece may split its own work with it: its place is for its parts meanwhile."""
    global _pieces, _room
    if PIECES_AT_ONCE < 2 or len(pieces) < 2 or not sys.platform.startswith('linux'):
        return [piece() for piece in pieces]
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    context = multiprocessing.get_context('fork')
    before, inside = _pieces, _in_a_piece
    if _room is None:
        _room = context.BoundedSemaphore(PIECES_AT_ONCE)
    _pieces = pieces
    if inside:
        _room.release()
    try:
        with ProcessPoolExecutor(min(PIECES_AT_ONCE, len(pieces)), context, _watch_the_parent) as pool:
            return list(pool.map(_piece, range(len(pieces))))
    finally:
        _pieces = before
        if inside:
            _room.acquire()


# A calculation worked out apart takes seconds: past this it is given up, and worked out where it was asked for.
CALCULATIONS_AT_ONCE_SECONDS = 180


def _quiet_child() -> None:
    # (Its memory is that of the process it comes from: nothing of it is collected here, connections among it.)
    gc.disable()
    _watch_the_parent()


def _calculation(number: int) -> Any:
    try:
        return _pieces[number]()
    except Exception:  # noqa: BLE001 - it is worked out again where it was asked for, which tells its error.
        return None


def calculate_at_once(pieces: list[Callable[[], Any]]) -> list[Any]:
    """What each calculation of a scoring returns (see saved_scorings.CALCULATE_AT_ONCE), each in a process forked from
    this one, a worker process of the server: they use nothing but what they were given, never its database connections. None
    for those that could not be worked out there."""
    global _pieces
    nothing: list[Any] = [None] * len(pieces)
    if PIECES_AT_ONCE < 2 or len(pieces) < 2 or not sys.platform.startswith('linux'):
        return nothing
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    _pieces = pieces
    pool = ProcessPoolExecutor(min(PIECES_AT_ONCE, len(pieces)), multiprocessing.get_context('fork'), _quiet_child)
    try:
        found = list(pool.map(_calculation, range(len(pieces)), timeout=CALCULATIONS_AT_ONCE_SECONDS))
        pool.shutdown()
        return found
    except Exception:  # noqa: BLE001 - a process ended or took too long: they are worked out one after the other.
        logging.getLogger(__name__).warning('The calculations of a scoring could not be worked out at the same time.', exc_info=True)
        pool.kill_workers()
        return nothing
    finally:
        _pieces = []


# The areas of a result are kept a day in Redis: its Points Lost Map and its GAP by Core Node, which end soon after its
# scores, build it again without them.
AREAS_REDIS_SECONDS = 24 * 3600
AREAS_LOCK_SECONDS = 300


def _keep_areas(key: str, build: Callable[[], bytes]) -> bytes:
    """The areas kept in Redis by ``key``, else built here and kept; built meanwhile by another process, waited for."""
    from src.modules.core import shared_cache
    name = f'scoring-areas:{key}'
    found = shared_cache.get_bytes(name)
    if found is not None:
        return found
    token = shared_cache.acquire(name, AREAS_LOCK_SECONDS)
    while token is None:
        time.sleep(0.3)
        found = shared_cache.get_bytes(name)
        if found is not None:
            return found
        token = shared_cache.acquire(name, AREAS_LOCK_SECONDS)
    try:
        # (Kept by another process between looking for it and taking the lock.)
        found = shared_cache.get_bytes(name)
        if found is None:
            found = build()
            shared_cache.set_bytes(name, found, AREAS_REDIS_SECONDS)
        return found
    finally:
        shared_cache.release(name, token)


def inputs_of(saved_scoring: dict[str, Any], **others: Any) -> bytes:
    """What the process is sent: its result by marshal, several times faster than pickle (which takes any other value)."""
    result = saved_scoring.get('result')
    try:
        packed = marshal.dumps(result)
    except ValueError:
        return pickle.dumps({'saved_scoring': saved_scoring, **others}, protocol=pickle.HIGHEST_PROTOCOL)
    return pickle.dumps({'saved_scoring': {key: value for key, value in saved_scoring.items() if key != 'result'},
                         'result': pickle.PickleBuffer(packed), **others}, protocol=pickle.HIGHEST_PROTOCOL)


def main() -> int:
    _watch_the_parent()
    not_needed = threading.Timer(NOT_NEEDED_SECONDS, os._exit, (NOT_NEEDED,))
    not_needed.daemon = True
    not_needed.start()
    from src.modules.cdr.column_names import use_campaign_map
    from src.modules.scoring import scoring_area_summary, scoring_insights, scoring_views, scoring_where_to_act  # noqa: F401
    from src.modules.scoring.scoring_served_result import ResultViewsError, packed_saved_scoring
    sys.stdin.buffer.peek(1)
    not_needed.cancel()
    payload = pickle.load(sys.stdin.buffer)
    if 'result' in payload:
        payload['saved_scoring']['result'] = marshal.loads(payload.pop('result'))
    try:
        with use_campaign_map(payload['campaign_map']):
            packed = packed_saved_scoring(payload['saved_scoring'], payload['operator_groups'], payload['vendor_groups'],
                                          payload['fallback'], run_at_once, _keep_areas)
    except ResultViewsError as exc:
        Path(payload['error_path']).write_text(str(exc), encoding='utf-8')
        return VIEWS_ERROR
    result = Path(payload['result_path'])
    writing = result.with_name(f'.writing-{result.name}')
    writing.write_bytes(packed)
    os.replace(writing, result)
    return 0


if __name__ == '__main__':
    sys.exit(main())
