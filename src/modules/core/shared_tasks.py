"""The background tasks of every process of the server, seen from any of them (phase 7 of the high-concurrency
architecture, ticket #244).

Each process keeps the tasks it runs in its own memory (exports, transfers, backups, the jobs of the modules). Through
Redis each one publishes its tasks of every workspace every ``PUBLISH_SECONDS`` (and whenever it works them out for a
page): the status panel of any process shows them all, each once (by its id; this process's own first), and the
deployments wait for them. Asked to stop a task another process runs, a process tells it (``ask_to_stop``) and that one
stops it. Without Redis each process shows its own tasks, as before.
"""
from __future__ import annotations

import json
import time
from threading import Event, Thread
from typing import Any, Callable

from src.modules.core import process_notices, shared_cache

KEY = 'tasks:{workspace}'
PUBLISH_SECONDS = 5.0
# The tasks of a process not heard of for this long are no longer shown (it stopped).
STALE_SECONDS = 20.0
STOP_REQUESTED = 'stop-background-task'
_stop = Event()
_thread: Thread | None = None


def _key(workspace_id: str) -> str:
    return shared_cache.KEY_PREFIX + KEY.format(workspace=workspace_id)


def publish(workspace_id: str, tasks: list[dict[str, Any]]) -> None:
    """The tasks of this process in ``workspace_id`` (none: removed)."""
    if not shared_cache.available():
        return
    try:
        client = shared_cache.client()
        if tasks:
            payload = json.dumps({'at': time.time(), 'tasks': tasks}, default=str, separators=(',', ':'))
            pipe = client.pipeline(transaction=False)
            pipe.hset(_key(workspace_id), shared_cache.origin(), payload)
            pipe.expire(_key(workspace_id), int(STALE_SECONDS * 6))
            pipe.execute()
        else:
            client.hdel(_key(workspace_id), shared_cache.origin())
    except Exception:  # noqa: BLE001 - shown by this process only meanwhile
        shared_cache._failed()  # noqa: SLF001


def others(workspace_id: str) -> dict[str, list[dict[str, Any]]]:
    """The tasks the other live processes published for ``workspace_id``, by process."""
    if not shared_cache.available():
        return {}
    try:
        entries = shared_cache.client().hgetall(_key(workspace_id))
    except Exception:  # noqa: BLE001
        shared_cache._failed()  # noqa: SLF001
        return {}
    now = time.time()
    found: dict[str, list[dict[str, Any]]] = {}
    for origin, raw in entries.items():
        origin = origin.decode() if isinstance(origin, bytes) else str(origin)
        if origin == shared_cache.origin():
            continue
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if now - float(value.get('at') or 0) <= STALE_SECONDS:
            found[origin] = list(value.get('tasks') or [])
    return found


def merged(workspace_id: str, own: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tasks of this process and those of the others, each once (by its id)."""
    tasks = list(own)
    seen = {str(task.get('id') or '') for task in own}
    for published in others(workspace_id).values():
        for task in published:
            task_id = str(task.get('id') or '')
            if task_id and task_id not in seen:
                seen.add(task_id)
                tasks.append(task)
    return tasks


def run_elsewhere(workspace_id: str, task_id: str) -> bool:
    """Whether another process published ``task_id`` (or its stop id) as its own."""
    for published in others(workspace_id).values():
        for task in published:
            if task_id in {str(task.get('id') or ''), str(task.get('stop_task_id') or '')}:
                return True
    return False


def ask_to_stop(workspace_id: str, task_id: str, username: str, role: str) -> bool:
    """Tell the process that runs ``task_id`` to stop it."""
    return process_notices.announce(STOP_REQUESTED, workspace_id=workspace_id, task_id=task_id, username=username, role=role)


def start(publish_all: Callable[[], None]) -> bool:
    """Publish the tasks of this process every PUBLISH_SECONDS (with Redis)."""
    global _thread
    if not shared_cache.configured() or (_thread is not None and _thread.is_alive()):
        return False
    _stop.clear()

    def loop() -> None:
        while not _stop.wait(PUBLISH_SECONDS):
            try:
                publish_all()
            except Exception:  # noqa: BLE001 - next round
                pass
    _thread = Thread(target=loop, name='dta-shared-tasks', daemon=True)
    _thread.start()
    return True


def stop() -> None:
    _stop.set()
