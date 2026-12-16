"""What a node does (see the package): it calls the portal, takes from it the accounts that may enter, and signs its users
in through it.

A server is a node with three settings: ``DTA_PORTAL_URL`` (the address of the portal), ``DTA_NODE_CLIENT_ID`` and
``DTA_NODE_SECRET`` (given by Super Admin → Nodes of the portal). With the portal away the node keeps working with the
accounts it knows: whoever is signed in goes on; nobody new signs in."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from threading import Event, Lock, Thread
from typing import Any, Callable

LOGGER = logging.getLogger(__name__)
STATE_KEY = 'deployment_node_state'
TIMEOUT_SECONDS = 20.0
DEFAULT_EVERY_SECONDS = 15
# How long a sign-in begun may take, and how many are kept waiting.
SIGN_IN_SECONDS = 600
SIGN_INS_KEPT = 2000
KEYS_SECONDS = 3600.0

_guard = Lock()
_keys: dict[str, Any] = {'at': 0.0, 'keys': {}}
_last: dict[str, Any] = {'ok_at': 0.0, 'error': '', 'tried_at': 0.0}


class PortalUnavailable(Exception):
    """The portal did not answer, or refused this node."""


def portal_url() -> str:
    return str(os.environ.get('DTA_PORTAL_URL') or '').strip().rstrip('/')


def client() -> tuple[str, str]:
    return str(os.environ.get('DTA_NODE_CLIENT_ID') or '').strip(), str(os.environ.get('DTA_NODE_SECRET') or '').strip()


def is_node() -> bool:
    """Whether this server is a node of a portal (and not the portal, or a server on its own)."""
    return bool(portal_url() and all(client()))


def _request(method: str, path: str, *, form: dict[str, str] | None = None, body: Any = None) -> Any:
    """Call the portal with the credentials of the node; its JSON answer. (One place, replaced in the tests.)"""
    identity, secret = client()
    headers = {'Accept': 'application/json', 'User-Agent': 'DT-Analyzer-Node',
               'Authorization': 'Basic ' + base64.b64encode(f'{identity}:{secret}'.encode()).decode('ascii')}
    data = None
    if form is not None:
        data, headers['Content-Type'] = urllib.parse.urlencode(form).encode('ascii'), 'application/x-www-form-urlencoded'
    elif body is not None:
        data, headers['Content-Type'] = json.dumps(body).encode('utf-8'), 'application/json'
    request = urllib.request.Request(portal_url() + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - set by whoever deploys it
            return json.loads(response.read() or b'null')
    except urllib.error.HTTPError as exc:
        raise PortalUnavailable(f'The portal answered {exc.code} to {path}.') from exc
    except (OSError, ValueError) as exc:
        raise PortalUnavailable(f'The portal does not answer ({exc}).') from exc


def _stream_client() -> Any:
    import httpx
    return httpx.Client(auth=client(), timeout=httpx.Timeout(60.0, read=3600.0, write=3600.0), headers={'User-Agent': 'DT-Analyzer-Node'})


def upload(path: str, file: Any) -> None:
    """Send a file to the portal as it is read."""
    import httpx

    def chunks() -> Any:
        with open(file, 'rb') as stream:
            yield from iter(lambda: stream.read(4 * 1024 * 1024), b'')
    try:
        with _stream_client() as session:
            session.put(portal_url() + path, content=chunks(), headers={'Content-Type': 'application/zip'}).raise_for_status()
    except httpx.HTTPError as exc:
        raise PortalUnavailable(f'The package could not be sent to the portal ({exc}).') from exc


def download(path: str, file: Any, size: int) -> None:
    """Take a file of the portal, going on from what is already here when a download was cut."""
    import httpx
    from pathlib import Path
    target = Path(file)
    target.parent.mkdir(parents=True, exist_ok=True)
    have = target.stat().st_size if target.is_file() else 0
    if size and have == size:
        return
    have = have if have < size else 0
    try:
        with _stream_client() as session, session.stream(
                'GET', portal_url() + path, headers={'Range': f'bytes={have}-'} if have else {}) as answer:
            answer.raise_for_status()
            with target.open('ab' if have and answer.status_code == 206 else 'wb') as output:
                for chunk in answer.iter_bytes(4 * 1024 * 1024):
                    output.write(chunk)
    except httpx.HTTPError as exc:
        raise PortalUnavailable(f'The package could not be taken from the portal ({exc}).') from exc


# --- the calls to the portal -----------------------------------------------------------------------------------------

def status() -> dict[str, Any]:
    """How the last call to the portal went, for the pages of the node."""
    ago = time.monotonic() - _last['ok_at'] if _last['ok_at'] else None
    return {'node': is_node(), 'portal': portal_url(), 'error': _last['error'],
            'seconds_since_answer': None if ago is None else int(ago)}


def call_portal(repository: Any, *, workspaces: list[dict[str, Any]], version: str, state: dict[str, Any],
                apply_accounts: Callable[[dict[str, Any]], Any], end_sessions: Callable[[str], Any]) -> dict[str, Any]:
    """One call: tell the portal the workspaces and state of this node, and apply what it answers."""
    kept = json.loads(repository.get_application_state(STATE_KEY) or '{}')
    _last['tried_at'] = time.monotonic()
    try:
        answer = _request('POST', '/api/nodes/v1/heartbeat', body={
            'version': version, 'workspaces': workspaces, 'state': state,
            # (Without sign-outs heard before, only those from now on matter: the sessions are newer.)
            'sign_outs_since': kept.get('sign_outs_until'),
            # The accounts are asked again when a workspace came or went: their accesses name it.
            'accounts_mark': kept.get('accounts_mark') if kept.get('workspaces') == sorted(item['uid'] for item in workspaces) else ''})
    except PortalUnavailable as exc:
        _last['error'] = str(exc)
        raise
    for username in answer.get('sign_outs') or []:
        end_sessions(str(username))
    if isinstance(answer.get('accounts'), dict):
        apply_accounts(answer['accounts'])
    changed = {'sign_outs_until': answer.get('sign_outs_until'), 'accounts_mark': answer.get('accounts_mark'),
               'workspaces': sorted(item['uid'] for item in workspaces), 'node': answer.get('node')}
    if changed != kept:
        repository.set_application_state(STATE_KEY, json.dumps(changed))
    _last.update(ok_at=time.monotonic(), error='')
    return answer


def apply_accounts(repository: Any, payload: dict[str, Any], workspaces: list[Any], end_sessions: Callable[[str], Any]) -> dict[str, Any]:
    """The accounts of the portal that may enter this node put in place of those it had: new ones created, changed ones
    updated, and the others made inactive, with their sessions ended (their work stays under their name)."""
    by_uid = {workspace.uid: workspace.id for workspace in workspaces if workspace.uid}
    before = {str(row['username']).casefold(): (str(row['username']), str(row['role']), bool(row['active'])) for row in repository.list_users()}
    summary = repository.merge_users_access(payload, {}, source_workspace_names=[], workspace_ids_by_uid=by_uid,
                                            source_workspace_uids=list(by_uid))
    # A Workspace Group the portal no longer gives this node opens nothing here.
    groups = {str(group['name']).casefold() for group in payload['workspace_groups']}
    for group in repository.list_workspace_groups():
        if str(group['name']).casefold() not in groups:
            repository.delete_workspace_group(int(group['id']))
    allowed = {str(user['username']).casefold() for user in payload['users']}
    ended = []
    for row in repository.list_users():
        name = str(row['username'])
        key = name.casefold()
        if key not in allowed and row['active']:
            repository.update_user(int(row['id']), name, str(row['role']), False)
            ended.append(name)
        elif key in before and before[key][1] != str(row['role']):
            ended.append(name)
    for name in ended:
        end_sessions(name)
    return {**summary, 'ended': ended}


def start(call: Callable[[], dict[str, Any]], *, leader: Callable[[], bool], stop: Event) -> Thread | None:
    """Call the portal every few seconds from the process that leads (with the pages of the others served meanwhile)."""
    if not is_node():
        return None

    def loop() -> None:
        failures, every = 0, DEFAULT_EVERY_SECONDS
        while not stop.is_set():
            if leader():
                try:
                    every = min(300, max(5, int(call().get('every_seconds') or DEFAULT_EVERY_SECONDS)))
                    if failures:
                        LOGGER.info('The portal answers again.')
                    failures = 0
                except PortalUnavailable as exc:
                    failures += 1
                    if failures in (1, 20):
                        LOGGER.warning('%s This node goes on with the accounts it has.', exc)
                except Exception:  # noqa: BLE001 - tried again at the next call
                    failures += 1
                    LOGGER.exception('The answer of the portal could not be applied.')
            # (A little apart from the other nodes, and less often while the portal is away.)
            stop.wait(every * min(4, 1 + failures) + secrets.randbelow(1000) / 1000)
    thread = Thread(target=loop, name='dta-node', daemon=True)
    thread.start()
    return thread


# --- the sign-in of the users, in the portal ---------------------------------------------------------------------------

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def begin_sign_in(callback: str, next_url: str) -> tuple[str, str]:
    """The address of the portal a user is sent to (authorization code with PKCE) and what its browser keeps meanwhile (a
    cookie: any web process of the node may take the answer)."""
    verifier, state, nonce = _b64(secrets.token_bytes(48)), _b64(secrets.token_bytes(24)), _b64(secrets.token_bytes(24))
    query = urllib.parse.urlencode({
        'response_type': 'code', 'client_id': client()[0], 'redirect_uri': callback, 'scope': 'openid profile email',
        'state': state, 'nonce': nonce, 'code_challenge_method': 'S256',
        'code_challenge': _b64(hashlib.sha256(verifier.encode('ascii')).digest())})
    ticket = json.dumps({'verifier': verifier, 'state': state, 'nonce': nonce, 'next': next_url, 'at': int(time.time())})
    return f'{portal_url()}/oauth/authorize?{query}', _b64(ticket.encode('utf-8'))


def _portal_keys(kid: str) -> dict[str, Any]:
    """The public keys of the portal by their id, asked again when a token names another."""
    from cryptography.hazmat.primitives.asymmetric import rsa

    from src.modules.integration.tokens import _unb64
    with _guard:
        if kid in _keys['keys'] and time.monotonic() - _keys['at'] < KEYS_SECONDS:
            return _keys['keys']
    found = {}
    for key in (_request('GET', '/oauth/jwks') or {}).get('keys') or []:
        number = lambda name: int.from_bytes(_unb64(str(key[name])), 'big')  # noqa: B023, E731 - used at once
        found[str(key['kid'])] = rsa.RSAPublicNumbers(number('e'), number('n')).public_key()
    with _guard:
        _keys.update(at=time.monotonic(), keys=found)
    return found


def finish_sign_in(ticket: str, code: str, state: str, callback: str) -> tuple[dict[str, Any], str]:
    """The claims of the user the portal sent back, and the page it asked for. PortalUnavailable or ValueError otherwise."""
    from src.modules.integration import tokens
    try:
        kept = json.loads(tokens._unb64(ticket or ''))  # noqa: SLF001
        assert isinstance(kept, dict)
    except (ValueError, AssertionError) as exc:
        raise ValueError('The sign-in took too long or was begun in another browser. Try again.') from exc
    if not state or not secrets.compare_digest(str(kept.get('state') or ''), state) or time.time() - int(kept.get('at') or 0) > SIGN_IN_SECONDS:
        raise ValueError('The sign-in took too long or was begun in another browser. Try again.')
    answer = _request('POST', '/oauth/token', form={
        'grant_type': 'authorization_code', 'code': code, 'redirect_uri': callback, 'code_verifier': str(kept['verifier'])})
    token = str((answer or {}).get('id_token') or '')
    try:
        kid = str(json.loads(tokens._unb64(token.split('.')[0])).get('kid') or '')  # noqa: SLF001
    except (ValueError, IndexError) as exc:
        raise ValueError('The portal gave no valid answer.') from exc
    claims = tokens.verify_with(_portal_keys(kid), token, audience=client()[0])
    if claims.get('nonce') != kept['nonce']:
        raise ValueError('The answer of the portal is not that of this sign-in.')
    return claims, str(kept.get('next') or '')
