"""The result of a Saved Scoring as served, built in a process of its own (see scoring_served_result, ticket #188).

Building the views of a large result keeps a processor busy for up to a minute: in the process of the application it
would slow down the requests of every other user meanwhile. Its pieces (the whole result and each NR Mode, the Best
Network and the Most Reliable scoring of each, and their areas) are built at the same time, each in a process forked
from this one. The parent sends the inputs pickled on stdin; the process leaves the result as served (JSON compressed
with gzip) in the file it was given, or the error in its error file.
"""
from __future__ import annotations

import os
import pickle
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

# How many pieces of a result are built at the same time (up to twelve: three parts, two scorings, their views and areas).
PIECES_AT_ONCE = max(1, min(6, (os.cpu_count() or 1) // 2))

# The exit code of a result whose views cannot be built (its message is in the error file).
VIEWS_ERROR = 3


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
    return _pieces[number]()


# What the processes of the pieces build: they are forked once it is set, so nothing is sent to them.
_pieces: list[Callable[[], Any]] = []


def run_at_once(pieces: list[Callable[[], Any]]) -> list[Any]:
    """What each piece returns, in their order, each built in a process forked from this one (Linux, where the server
    runs; elsewhere one after the other)."""
    global _pieces
    if PIECES_AT_ONCE < 2 or len(pieces) < 2 or not sys.platform.startswith('linux'):
        return [piece() for piece in pieces]
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    _pieces = pieces
    try:
        with ProcessPoolExecutor(min(PIECES_AT_ONCE, len(pieces)), multiprocessing.get_context('fork'), _watch_the_parent) as pool:
            return list(pool.map(_piece, range(len(pieces))))
    finally:
        _pieces = []


def main() -> int:
    _watch_the_parent()
    payload = pickle.load(sys.stdin.buffer)
    from src.modules.cdr.column_names import use_campaign_map
    from src.modules.scoring.scoring_served_result import ResultViewsError, packed_saved_scoring
    try:
        with use_campaign_map(payload['campaign_map']):
            packed = packed_saved_scoring(payload['saved_scoring'], payload['operator_groups'], payload['vendor_groups'],
                                          payload['fallback'], run_at_once)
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
