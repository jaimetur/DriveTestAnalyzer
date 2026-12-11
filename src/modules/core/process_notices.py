"""What one process of the server changes, the others hear at once (ticket #244, phase 6 of the high-concurrency
architecture).

The web process and the worker processes keep in memory what they read (frames of the CDRs, Campaign Maps, reads of a
workspace kept while it does not change). A change made by one of them is announced through Redis (see
shared_cache.publish) and every other process forgets what it kept of it, so each can keep its reads for as long as
nothing changes instead of a few minutes. Without Redis nothing is announced and each process keeps its reads for the
short times it always did.

A notice lost while Redis was away is made up for when the processes hear it again: each of them then forgets
everything it kept (kind ``reconnected``).
"""
from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Any, Callable

from src.modules.core import shared_cache

LOGGER = logging.getLogger(__name__)
RECONNECTED = 'reconnected'

_handlers: dict[str, list[Callable[[dict[str, Any]], None]]] = defaultdict(list)
_guard = threading.Lock()


def on(kind: str, handler: Callable[[dict[str, Any]], None]) -> None:
    """Call ``handler(notice)`` for every notice of ``kind`` another process sends (and, for ``reconnected``, when this
    process hears the notices again after Redis was away)."""
    with _guard:
        if handler not in _handlers[kind]:
            _handlers[kind].append(handler)


def announce(kind: str, **fields: Any) -> bool:
    """Tell the other processes of the server (whether Redis took the notice)."""
    return shared_cache.publish(kind, **fields)


def start() -> bool:
    """Hear the notices of the other processes from now on (whether Redis is there to hear them from)."""
    shared_cache.on_listening(_reconnected)
    return shared_cache.subscribe(_dispatch)


def listening() -> bool:
    """Whether this process hears the notices of the others now: what it keeps can then be kept for long."""
    return shared_cache.listening()


def _dispatch(notice: dict[str, Any]) -> None:
    with _guard:
        handlers = list(_handlers.get(str(notice.get('kind') or ''), ()))
    for handler in handlers:
        try:
            handler(notice)
        except Exception:  # noqa: BLE001 - one handler that fails leaves the others their notice
            LOGGER.exception('A handler of the process notices failed (%s)', notice.get('kind'))


def _reconnected() -> None:
    # (Also the first time: what this process kept before it listened may have changed meanwhile.)
    _dispatch({'kind': RECONNECTED})
