"""Thin webhooks of the Integration API v1: each client with a webhook URL is told of the events of its hand-offs
(``handoff.created``, ``handoff.updated``, ``handoff.cancelled``) with a small JSON body; the tool reads the hand-off
with GET. Each delivery is signed with the secret of the client: ``X-DTA-Signature: sha256=<hex>``, the HMAC-SHA256
of ``<X-DTA-Timestamp>.<raw body>``, so that a captured request cannot be sent again later (the tool refuses a
timestamp more than 5 minutes away). Each carries its id (``X-DTA-Delivery``: the cursor of its event, after the
name of the node when a node sends it): at least once, the same id for a repeat.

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


# How far the timestamp of a delivery may be from the clock of the tool.
TOLERANCE_SECONDS = 300


def signature(secret: str, timestamp: str, body: bytes) -> str:
    """``sha256=<hex>``: the HMAC-SHA256 of ``timestamp + "." + body`` with the secret of the client."""
    return 'sha256=' + hmac.new(secret.encode('utf-8'), timestamp.encode('ascii') + b'.' + body, hashlib.sha256).hexdigest()


def verify(secret: str, headers: dict[str, str], body: bytes, now: float | None = None) -> bool:
    """What a tool does with a delivery (the reference of the Help): the signature matches, in constant time, and the
    timestamp is within TOLERANCE_SECONDS."""
    found = {key.lower(): value for key, value in headers.items()}
    timestamp = found.get('x-dta-timestamp', '')
    if not timestamp.isdigit() or abs((now or time.time()) - int(timestamp)) > TOLERANCE_SECONDS:
        return False
    return hmac.compare_digest(signature(secret, timestamp, body), found.get('x-dta-signature', ''))


def _post(url: str, body: bytes, headers: dict[str, str]) -> int:
    request = urllib.request.Request(url, data=body, method='POST', headers={'Content-Type': 'application/json', **headers})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - URL set by an admin
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def _server_mark() -> str:
    """What comes before the cursor of an event sent by the server of a customer: each server counts its own, and a tool told by
    several must not take two events for the same."""
    from src.modules.nodes import agent
    return f'{agent.client()[0]}:' if agent.is_node() else ''


def deliver_once(repository: Any, config_dir: Path, log: Callable[[str, str, dict[str, Any]], None] | None = None) -> int:
    """Deliver the pending events of every client with a webhook; how many were delivered."""
    from src.modules.core import secret_store
    delivered = 0
    with repository.global_connection() as conn:
        store.ensure_schema(conn)
        clients = [dict(zip(row.keys(), row)) for row in conn.execute(
            "SELECT client_id, tool, customer_id, workspaces_json, webhook_url, webhook_secret, webhook_cursor FROM integration_clients "
            "WHERE active = 1 AND webhook_url <> ''").fetchall()]
    now = time.monotonic()
    server = _server_mark()
    for client in clients:
        failures, not_before = _backoff.get(client['client_id'], (0, 0.0))
        if now < not_before:
            continue
        try:
            secret = secret_store.decrypt(config_dir, str(client['webhook_secret']))
        except secret_store.SecretUnreadable:
            LOGGER.warning('Integration webhooks: the secret of %s cannot be read on this server.', client['client_id'])
            continue
        # (Those of its own customer only, and of the workspaces it was narrowed to: without a customer, none.)
        events, _ = store.list_events(repository, tool=client['tool'], after=str(client['webhook_cursor'] or 0) or None, limit=BATCH,
                                      customers=[client['customer_id']], workspaces=json.loads(client['workspaces_json'] or '[]') or None)
        for event in events:
            body = json.dumps({'event': event['event'], 'id': event['id'], 'chain_id': event['chain_id'],
                               'tool': event['tool'], 'created_at': event['created_at']}, separators=(',', ':')).encode()
            timestamp = str(int(time.time()))
            try:
                status = _post(client['webhook_url'], body, {
                    'X-DTA-Event': event['event'], 'X-DTA-Delivery': server + event['cursor'], 'X-DTA-Timestamp': timestamp,
                    'X-DTA-Signature': signature(secret, timestamp, body)})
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
        from src.modules.core import leadership
        while not _stop.wait(DELIVERY_SECONDS):
            # (Only the leader of the processes of the server delivers them: each one would send every event again.)
            if not leadership.is_leader():
                continue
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
