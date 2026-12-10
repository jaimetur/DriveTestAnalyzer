"""Locks that hold across the processes of the server (the web and its worker processes), not only across its threads.

The CDR changes run in worker processes of their own (ticket #244), so what coordinated them with the rest of the server
inside one process (the copy of a CDR being swapped while a backup copies the store, the table of a CDR held while SQL
changes it) must hold across processes too: each lock is a lock of the threads of this process and an ``fcntl`` lock on
a file of its own, taken in that order. A process that ends lets its file locks go with it.
"""
from __future__ import annotations

import fcntl
import os
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Lock, RLock
from typing import Iterator

# How often a lock taken by another process is tried again.
_RETRY_SECONDS = 0.05


def _take(fd: int, mode: int, deadline: float | None) -> bool:
    while True:
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(_RETRY_SECONDS)


class FileLock:
    """A lock held by one thread of one process at a time; ``reentrant`` as an RLock (the thread holding it may take it
    again, and only the last release lets it go)."""

    def __init__(self, path: Path | str, reentrant: bool = True) -> None:
        self.path = Path(path)
        self._thread_lock = RLock() if reentrant else Lock()
        self._depth = 0
        self._fd: int | None = None

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        deadline = None if timeout is None or timeout < 0 else time.monotonic() + timeout
        if not blocking:
            deadline = time.monotonic()
        if not self._thread_lock.acquire(True, -1 if deadline is None else max(0.0, deadline - time.monotonic())):
            return False
        if self._depth == 0:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o666)
            if not _take(fd, fcntl.LOCK_EX, deadline):
                os.close(fd)
                self._thread_lock.release()
                return False
            self._fd = fd
        self._depth += 1
        return True

    def release(self) -> None:
        self._depth -= 1
        if self._depth == 0 and self._fd is not None:
            fd, self._fd = self._fd, None
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        self._thread_lock.release()

    def __enter__(self) -> FileLock:
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


@contextmanager
def shared_hold(path: Path | str) -> Iterator[None]:
    """Hold something in place across processes (a shared ``fcntl`` lock): many may hold it at once; whoever wants it
    alone (``held_elsewhere``) sees it held."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_RDWR | os.O_CREAT, 0o666)
    try:
        _take(fd, fcntl.LOCK_SH, None)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def held_elsewhere(path: Path | str) -> bool:
    """Whether some process holds ``path`` (see shared_hold). A hold of this very process counts too only when taken
    through another file descriptor, which is always the case with shared_hold."""
    target = Path(path)
    if not target.exists():
        return False
    fd = os.open(target, os.O_RDWR | os.O_CREAT, 0o666)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)
