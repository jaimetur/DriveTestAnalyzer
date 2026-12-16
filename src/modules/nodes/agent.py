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
import urllib.parse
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
KEYS_ASKED_SECONDS = 5.0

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


def _session(seconds: float = 3600.0) -> Any:
    """A connection to the portal with the credentials of the node (httpx brings its list of certificate authorities: the
    Python of a Mac has none)."""
    import httpx
    return httpx.Client(auth=client(), timeout=httpx.Timeout(seconds, connect=20.0), headers={'User-Agent': 'DT-Analyzer-Node'})


def _request(method: str, path: str, *, form: dict[str, str] | None = None, body: Any = None) -> Any:
    """Call the portal with the credentials of the node; its JSON answer. (One place, replaced in the tests.)"""
    import httpx
    try:
        with _session(TIMEOUT_SECONDS) as session:
            answer = session.request(method, portal_url() + path, data=form, json=body if form is None else None,
                                     headers={'Accept': 'application/json'})
    except httpx.HTTPError as exc:
        raise PortalUnavailable(f'The portal does not answer ({exc}).') from exc
    if answer.status_code >= 400:
        raise PortalUnavailable(f'The portal answered {answer.status_code} to {path}.')
    try:
        return answer.json()
    except ValueError as exc:
        raise PortalUnavailable(f'The portal gave no valid answer to {path}.') from exc


def upload(path: str, file: Any) -> None:
    """Send a file to the portal as it is read."""
    import httpx

    def chunks() -> Any:
        with open(file, 'rb') as stream:
            yield from iter(lambda: stream.read(4 * 1024 * 1024), b'')
    try:
        with _session() as session:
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
        with _session() as session, session.stream(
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


def apply_accounts(repository: Any, payload: dict[str, Any], workspaces: list[Any], end_sessions: Callable[[str], Any],
                   config_dir: Any = None) -> dict[str, Any]:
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
    _apply_tools(repository, payload)
    if isinstance(payload.get('platform'), dict):
        from src.modules.integration import customers
        customers.take_from_portal(repository, config_dir, payload['platform'])
    for name in ended:
        end_sessions(name)
    return {**summary, 'ended': ended}


def _apply_tools(repository: Any, payload: dict[str, Any]) -> None:
    """The tools of each account as the portal gives them: DT Analyzer, to open the pages here, and those of the suite."""
    from src.modules.integration import tool_access
    if 'tools_enforced' not in payload:
        return  # (A portal of an earlier version says nothing of them.)
    if tool_access.enforced(repository) != bool(payload['tools_enforced']):
        tool_access.set_enforced(repository, bool(payload['tools_enforced']))
    for user in payload['users']:
        tools = user.get('tools') or {}
        tool_access.set_user_tools(repository, str(user['username']), {name: str(item.get('role') or '') for name, item in tools.items()}, 'portal')
        for name, item in tools.items():
            tool_access.set_customers_of_tool(repository, str(user['username']), name, item.get('customers') or [])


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


def verify_token(token: str) -> dict[str, Any]:
    """The claims of a token of the portal shown to the Integration API of this node, checked with the keys of the portal (kept:
    it goes on without it). InvalidToken otherwise."""
    from src.modules.integration import tokens
    try:
        kid = str(json.loads(tokens._unb64(token.split('.')[0])).get('kid') or '')  # noqa: SLF001
    except (ValueError, IndexError, AttributeError) as exc:
        raise tokens.InvalidToken('The token is malformed.') from exc
    with _guard:
        kept = dict(_keys['keys'])
    if kid not in kept:
        # (A key not known: asked at most once in a while, so made-up tokens do not become calls to the portal.)
        if time.monotonic() - _keys.get('asked', -KEYS_ASKED_SECONDS) < KEYS_ASKED_SECONDS:
            raise tokens.InvalidToken('The token is signed with an unknown key.')
        _keys['asked'] = time.monotonic()
        try:
            kept = _portal_keys(kid)
        except PortalUnavailable as exc:
            raise tokens.InvalidToken('The portal does not answer, and the token is signed with a key not known here.') from exc
    return tokens.verify_with(kept, token)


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
