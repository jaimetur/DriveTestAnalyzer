"""Work done while nobody uses the application gives way to the users as soon as one of them comes back.

The idle tasks (reports generated in advance, Favourite Scorings refreshed, design warm-ups...) start only after minutes
without users, but one of them can last minutes and holds the interpreter while it runs: a user coming back then finds
every page slow. Code of that work calls ``give_way()`` at points where it holds no lock a user may need (before each
scoring view, each saved scoring, each section of a report): in a thread marked with ``idle_work()``, it waits there
while a user has made a request in the last ``QUIET_SECONDS`` seconds, and goes on once they are quiet again.
Anywhere else (the work a user asked for) it returns at once.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator

# The idle work waits while a user has made a request in this many seconds.
QUIET_SECONDS = 20.0
_POLL_SECONDS = 1.0

_local = threading.local()
_idle_seconds: Callable[[], float] | None = None
_stopping: Callable[[], bool] | None = None


def configure(idle_seconds: Callable[[], float], stopping: Callable[[], bool]) -> None:
    """How long the application has been without user requests, and whether it is shutting down."""
    global _idle_seconds, _stopping
    _idle_seconds, _stopping = idle_seconds, stopping


@contextmanager
def idle_work() -> Iterator[None]:
    """Mark the work of this thread as idle work, which gives way to the users."""
    previous = getattr(_local, 'active', False)
    _local.active = True
    try:
        yield
    finally:
        _local.active = previous


def is_idle_work() -> bool:
    return bool(getattr(_local, 'active', False))


def give_way(max_seconds: float | None = None) -> float:
    """Wait while users are active, in idle work only (``max_seconds`` at most: work that must not wait for the users
    to go, such as the fields of the CDRs); the seconds waited."""
    if not is_idle_work() or _idle_seconds is None:
        return 0.0
    waited = 0.0
    while (_idle_seconds() < QUIET_SECONDS and not (_stopping is not None and _stopping())
           and (max_seconds is None or waited < max_seconds)):
        time.sleep(_POLL_SECONDS)
        waited += _POLL_SECONDS
    return waited


# How much lower the background work runs than the requests of the users (``nice``: 0 normal, 19 lowest).
BACKGROUND_NICE = 5


def lower_thread_priority(step: int = BACKGROUND_NICE) -> bool:
    """Run this thread (and the processes it starts, which inherit it) below the requests of the users, so a page keeps
    answering while background work uses every core. Linux only (each thread has its own priority); elsewhere, nothing.
    Returns whether it did."""
    import os
    import sys
    if not sys.platform.startswith('linux') or not hasattr(os, 'setpriority'):
        return False
    try:
        thread_id = threading.get_native_id()
        os.setpriority(os.PRIO_PROCESS, thread_id, min(19, os.getpriority(os.PRIO_PROCESS, thread_id) + int(step)))
        return True
    except OSError:
        return False
