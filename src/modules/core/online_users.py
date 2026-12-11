"""Who is using the application now (ticket #244): the users with a page open, for the status bar.

A page that is open and shown asks the server something at least every 30 seconds (the sizes of the workspaces, the
figures of the status bar, the tasks), so a user who made a request in the last ``ONLINE_SECONDS`` has a page open.
Each process notes the users of its requests in memory (nothing waits for it) and every few seconds adds them to Redis
(a sorted set by the time each was last seen), where those of every process meet; without Redis each process answers
with its own.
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

_guard = threading.Lock()
_seen: dict[str, float] = {}
_pending: dict[str, float] = {}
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
        pending = dict(_pending)
        _pending.clear()
        oldest = time.time() - ONLINE_SECONDS
        for username in [name for name, moment in _seen.items() if moment < oldest]:
            del _seen[username]
    if not pending:
        return True
    if not shared_cache.available():
        return False
    try:
        pipe = shared_cache.client().pipeline(transaction=False)
        key = shared_cache.KEY_PREFIX + KEY
        pipe.zadd(key, pending)
        pipe.zremrangebyscore(key, '-inf', time.time() - 24 * 3600)
        pipe.expire(key, 24 * 3600)
        pipe.execute()
        return True
    except Exception:  # noqa: BLE001 - noted again at the next request
        shared_cache._failed()  # noqa: SLF001
        return False


def online(seconds: float = ONLINE_SECONDS) -> dict[str, Any]:
    """The users with a request in the last ``seconds``: how many and who (most recent first), of every process of the
    server (``scope`` ``server``) or of this one (``process``)."""
    from src.modules.core import shared_cache
    since = time.time() - seconds
    found: dict[str, float] = {}
    scope = 'process'
    if shared_cache.available():
        try:
            flush()
            for name, moment in shared_cache.client().zrangebyscore(shared_cache.KEY_PREFIX + KEY, since, '+inf', withscores=True):
                found[name.decode() if isinstance(name, bytes) else str(name)] = float(moment)
            scope = 'server'
        except Exception:  # noqa: BLE001 - those of this process instead
            shared_cache._failed()  # noqa: SLF001
    with _guard:
        for name, moment in _seen.items():
            if moment >= since:
                found[name] = max(moment, found.get(name, 0.0))
    users = sorted(found, key=lambda name: (-found[name], name))
    return {'count': len(users), 'users': users, 'seconds': int(seconds), 'scope': scope}


def reset() -> None:
    """(Tests.) Forget the users of this process."""
    with _guard:
        _seen.clear()
        _pending.clear()
