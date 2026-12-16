"""Who is using the application now (ticket #244): the users with a page open, for the status bar.

A page that is open and shown asks the server something at least every 30 seconds (the sizes of the workspaces, the
figures of the status bar, the tasks), so a user who made a request in the last ``ONLINE_SECONDS`` has a page open.
Each process notes the users of its requests in memory (nothing waits for it) and every few seconds adds them to Redis
(a sorted set by the time each was last seen), where those of every process meet; without Redis each process answers
with its own.

A page left open asks by itself for ever, so each one also tells how long ago its user touched the mouse, the keyboard or the
screen (``used``): a user who has not for ``ACTIVE_SECONDS`` has a page open but is idle.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

LOGGER = logging.getLogger(__name__)
ONLINE_SECONDS = 120
FLUSH_SECONDS = 5.0
KEY = 'online-users'
USED_KEY = 'online-users-used'
ACTIVE_SECONDS = 600
USED_KEPT_SECONDS = 7 * 24 * 3600

_guard = threading.Lock()
_seen: dict[str, float] = {}
_pending: dict[str, float] = {}
_used: dict[str, float] = {}
_used_pending: dict[str, float] = {}
_flusher_pid = 0


def seen(username: str) -> None:
    """Note that ``username`` made a request now."""
    if not username:
        return
    now = time.time()
    with _guard:
        _seen[username] = now
        _pending[username] = now
        _start_flusher()


def used(username: str, moment: float | None = None) -> None:
    """Note that ``username`` used the application itself (now, or at ``moment``), unless a later use is known."""
    if not username:
        return
    moment = time.time() if moment is None else min(float(moment), time.time())
    with _guard:
        if moment > _used.get(username, 0.0):
            _used[username] = moment
            _used_pending[username] = moment
            _start_flusher()


def _start_flusher() -> None:
    global _flusher_pid
    if _flusher_pid == os.getpid():
        return
    _flusher_pid = os.getpid()
    threading.Thread(target=_flush_loop, name='dta-online-users', daemon=True).start()


def _flush_loop() -> None:
    pid = os.getpid()
    while _flusher_pid == pid:
        time.sleep(FLUSH_SECONDS)
        try:
            flush()
        except Exception:  # noqa: BLE001 - who is online: never in the way of the requests
            LOGGER.debug('Online users not added to Redis', exc_info=True)


def flush() -> bool:
    """Add the users seen by this process since the last flush to Redis (whether they went)."""
    from src.modules.core import shared_cache
    with _guard:
        pending, used_pending = dict(_pending), dict(_used_pending)
        _pending.clear()
        _used_pending.clear()
        oldest = time.time() - ONLINE_SECONDS
        for username in [name for name, moment in _seen.items() if moment < oldest]:
            del _seen[username]
    if not pending and not used_pending:
        return True
    if not shared_cache.available():
        return False
    try:
        pipe = shared_cache.client().pipeline(transaction=False)
        key = shared_cache.KEY_PREFIX + KEY
        if pending:
            pipe.zadd(key, pending)
            pipe.zremrangebyscore(key, '-inf', time.time() - 24 * 3600)
            pipe.expire(key, 24 * 3600)
        if used_pending:
            # (The latest use of all the pages and processes.)
            pipe.zadd(key := shared_cache.KEY_PREFIX + USED_KEY, used_pending, gt=True)
            pipe.zremrangebyscore(key, '-inf', time.time() - USED_KEPT_SECONDS)
            pipe.expire(key, USED_KEPT_SECONDS)
        pipe.execute()
        return True
    except Exception:  # noqa: BLE001 - noted again at the next request
        shared_cache._failed()  # noqa: SLF001
        return False


def online(seconds: float = ONLINE_SECONDS) -> dict[str, Any]:
    """The users with a request in the last ``seconds``: how many and who (most recent first), of every process of the
    server (``scope`` ``server``) or of this one (``process``); ``idle`` tells for how many seconds each has not used it
    (None when no page said), and ``active`` how many have within ACTIVE_SECONDS."""
    from src.modules.core import shared_cache
    since = time.time() - seconds
    found: dict[str, float] = {}
    last_use: dict[str, float] = {}
    scope = 'process'
    if shared_cache.available():
        try:
            flush()
            for name, moment in shared_cache.client().zrangebyscore(shared_cache.KEY_PREFIX + KEY, since, '+inf', withscores=True):
                found[name.decode() if isinstance(name, bytes) else str(name)] = float(moment)
            for name, moment in shared_cache.client().zrange(shared_cache.KEY_PREFIX + USED_KEY, 0, -1, withscores=True):
                last_use[name.decode() if isinstance(name, bytes) else str(name)] = float(moment)
            scope = 'server'
        except Exception:  # noqa: BLE001 - those of this process instead
            shared_cache._failed()  # noqa: SLF001
    with _guard:
        for name, moment in _seen.items():
            if moment >= since:
                found[name] = max(moment, found.get(name, 0.0))
        for name, moment in _used.items():
            last_use[name] = max(moment, last_use.get(name, 0.0))
    users = sorted(found, key=lambda name: (-found[name], name))
    now = time.time()
    idle = {name: max(0, int(now - last_use[name])) if name in last_use else None for name in users}
    return {'count': len(users), 'users': users, 'idle': idle,
            'active': sum(1 for value in idle.values() if value is None or value < ACTIVE_SECONDS), 'seconds': int(seconds), 'scope': scope}


def reset() -> None:
    """(Tests.) Forget the users of this process."""
    with _guard:
        for kept in (_seen, _pending, _used, _used_pending):
            kept.clear()
