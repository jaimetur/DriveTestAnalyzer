"""Thin webhooks of the Integration API v1: each client with a webhook URL is told of the events of its hand-offs
(``handoff.created``, ``handoff.updated``, ``handoff.cancelled``) with a small JSON body; the tool reads the hand-off
with GET. The body is signed with the secret of the client (HMAC-SHA256, header ``X-DTA-Signature: sha256=<hex>``)
and each delivery carries its cursor (``X-DTA-Delivery``): at least once, the same cursor for a repeat.

A thread of the portal delivers every DELIVERY_SECONDS; a client that does not answer 2xx is tried again at the next
passes, waiting longer each time (up to MAX_BACKOFF_SECONDS), from the same event.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path
from threading import Event, Thread
from typing import Any, Callable

from src.modules.integration import store

LOGGER = logging.getLogger(__name__)
DELIVERY_SECONDS = 5.0
TIMEOUT_SECONDS = 10.0
BATCH = 50
MAX_BACKOFF_SECONDS = 600.0

_stop = Event()
_thread: Thread | None = None
# Client id → (failures in a row, monotonic time before which it is not tried again).
_backoff: dict[str, tuple[int, float]] = {}


def signature(secret: str, body: bytes) -> str:
    return 'sha256=' + hmac.new(secret.encode('utf-8'), body, hashlib.sha256).hexdigest()


def _post(url: str, body: bytes, headers: dict[str, str]) -> int:
    request = urllib.request.Request(url, data=body, method='POST', headers={'Content-Type': 'application/json', **headers})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - URL set by an admin
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def deliver_once(repository: Any, config_dir: Path, log: Callable[[str, str, dict[str, Any]], None] | None = None) -> int:
    """Deliver the pending events of every client with a webhook; how many were delivered."""
    from src.modules.core import secret_store
    delivered = 0
    with repository.global_connection() as conn:
        store.ensure_schema(conn)
        clients = [dict(zip(row.keys(), row)) for row in conn.execute(
            "SELECT client_id, tool, webhook_url, webhook_secret, webhook_cursor FROM integration_clients "
            "WHERE active = 1 AND webhook_url <> ''").fetchall()]
    now = time.monotonic()
    for client in clients:
        failures, not_before = _backoff.get(client['client_id'], (0, 0.0))
        if now < not_before:
            continue
        try:
            secret = secret_store.decrypt(config_dir, str(client['webhook_secret']))
        except secret_store.SecretUnreadable:
            LOGGER.warning('Integration webhooks: the secret of %s cannot be read on this server.', client['client_id'])
            continue
        events, _ = store.list_events(repository, tool=client['tool'], after=str(client['webhook_cursor'] or 0) or None, limit=BATCH)
        for event in events:
            body = json.dumps({'event': event['event'], 'id': event['id'], 'chain_id': event['chain_id'],
                               'tool': event['tool'], 'created_at': event['created_at']}, separators=(',', ':')).encode()
            try:
                status = _post(client['webhook_url'], body, {'X-DTA-Signature': signature(secret, body),
                                                             'X-DTA-Event': event['event'], 'X-DTA-Delivery': event['cursor']})
            except (OSError, ValueError) as exc:
                status, error = 0, str(exc)
            else:
                error = ''
            if not 200 <= status < 300:
                failures += 1
                _backoff[client['client_id']] = (failures, time.monotonic() + min(MAX_BACKOFF_SECONDS, DELIVERY_SECONDS * 2 ** failures))
                if log and (failures in (1, 5, 10) or failures % 50 == 0):
                    log(client['client_id'], 'integration_webhook_failed', {
                        'client': client['client_id'], 'event': event['event'], 'handoff': event['id'],
                        'status': status, 'error': error[:300], 'failures': failures})
                break
            failures = 0
            _backoff.pop(client['client_id'], None)
            delivered += 1
            with repository.global_connection() as conn:
                conn.execute('UPDATE integration_clients SET webhook_cursor = ? WHERE client_id = ?',
                             (int(event['cursor']), client['client_id']))
    return delivered


def start(context: Callable[[], tuple[Any, Path]], log: Callable[[str, str, dict[str, Any]], None] | None = None) -> None:
    """Deliver in a thread every DELIVERY_SECONDS (and cancel the hand-offs nobody claimed in time); ``context`` gives
    the repository and the folder of the configuration at each pass."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()

    def loop() -> None:
        while not _stop.wait(DELIVERY_SECONDS):
            try:
                repository, config_dir = context()
                deliver_once(repository, config_dir, log)
                store.expire_ready(repository)
            except Exception:  # noqa: BLE001 - tried again at the next pass
                LOGGER.exception('Integration webhooks: a delivery pass failed.')
    _thread = Thread(target=loop, name='integration-webhooks', daemon=True)
    _thread.start()


def stop() -> None:
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=TIMEOUT_SECONDS + 1)
        _thread = None
