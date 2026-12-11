"""Leases on work a process of the server is doing (phase 7 of the high-concurrency architecture, ticket #244).

A process that starts a piece of work no other process may start too (a CDR being processed) takes its lease in Redis
and renews it every ``RENEW_SECONDS`` while it works; the lease ends with the work, or ``TTL_SECONDS`` after its process
stopped. Another process finding work it believes interrupted leaves it alone while its lease is someone else's.
Without Redis there is one process: every lease is taken.
"""
from __future__ import annotations

import time
from threading import Event, Lock, Thread

from src.modules.core import shared_cache

TTL_SECONDS = 60.0
RENEW_SECONDS = 20.0
_held: dict[str, str] = {}
_guard = Lock()
_thread: Thread | None = None
_stop = Event()


def _key(name: str) -> str:
    return 'lease:' + name


def take(name: str) -> bool:
    """Take the lease ``name`` for this process; False while another process holds it."""
    token = shared_cache.acquire(_key(name), TTL_SECONDS)
    if token is None:
        return False
    with _guard:
        _held[name] = token
    _ensure_renewer()
    return True


def release(name: str) -> None:
    with _guard:
        token = _held.pop(name, None)
    if token is not None:
        shared_cache.release(_key(name), token)


def held() -> list[str]:
    with _guard:
        return list(_held)


def _renew_all() -> None:
    with _guard:
        items = list(_held.items())
    for name, token in items:
        if not shared_cache.renew(_key(name), token, TTL_SECONDS):
            # (Lost: it expired while this process could not renew it, and another process may have it now.)
            with _guard:
                if _held.get(name) == token:
                    _held.pop(name, None)


def _ensure_renewer() -> None:
    global _thread
    if not shared_cache.configured() or (_thread is not None and _thread.is_alive()):
        return

    def loop() -> None:
        while not _stop.wait(RENEW_SECONDS):
            try:
                _renew_all()
            except Exception:  # noqa: BLE001 - next round
                pass
    _thread = Thread(target=loop, name='dta-leases', daemon=True)
    _thread.start()
