"""Back-channel logout (OpenID Connect Back-Channel Logout 1.0): when a user signs out of DT Analyzer or is
deactivated, each tool with a sign-out notification address receives a ``logout_token`` (a JWT signed by the portal,
``aud`` = its Client ID, with the user in ``sub`` and the back-channel logout event), and ends the sessions of that user.

Sent in a thread of its own, so that nothing waits for the tools; each answer (or failure) is recorded in App Events.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from threading import Thread
from typing import Any, Callable

from src.modules.integration import store, tokens

LOGGER = logging.getLogger(__name__)
EVENT = 'http://schemas.openid.net/event/backchannel-logout'
TIMEOUT_SECONDS = 5.0
TOKEN_SECONDS = 120


def _post(url: str, logout_token: str) -> int:
    body = urllib.parse.urlencode({'logout_token': logout_token}).encode('ascii')
    request = urllib.request.Request(url, data=body, method='POST', headers={'Content-Type': 'application/x-www-form-urlencoded'})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - URL set by a super-admin
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def notify(repository: Any, config_dir: Path, issuer: str, username: str, reason: str,
           log: Callable[[str, str, dict[str, Any]], None] | None = None, tools: set[str] | None = None) -> dict[str, int]:
    """Tell every active client with a sign-out notification address (of ``tools`` only, when given: those a user lost)
    that ``username`` is signed out; the status each answered (0: not reachable)."""
    answers: dict[str, int] = {}
    for client in store.list_clients(repository):
        if not client['active'] or not client['backchannel_logout_uri'] or (tools is not None and client['tool'] not in tools):
            continue
        logout_token = tokens.issue(repository, config_dir, issuer, {
            'sub': username, 'aud': client['client_id'], 'events': {EVENT: {}}}, lifetime=TOKEN_SECONDS)
        try:
            answers[client['client_id']] = _post(client['backchannel_logout_uri'], logout_token)
        except (OSError, ValueError):
            answers[client['client_id']] = 0
    if answers and log:
        log(username, 'integration_backchannel_logout', {'user': username, 'reason': reason, 'answers': answers})
    return answers


def notify_in_background(repository: Any, config_dir: Path, issuer: str, username: str, reason: str,
                         log: Callable[[str, str, dict[str, Any]], None] | None = None, tools: set[str] | None = None) -> None:
    def run() -> None:
        try:
            notify(repository, config_dir, issuer, username, reason, log, tools)
        except Exception:  # noqa: BLE001 - the tools end their sessions when their tokens expire anyway
            LOGGER.exception('Integration: the back-channel logout of %s failed.', username)
    Thread(target=run, name='integration-backchannel-logout', daemon=True).start()
