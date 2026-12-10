"""The Integration API v1 of DT Analyzer (OpenAPI generated from models.py): the sign-in of the tools (OAuth 2.0
client credentials, OpenID Connect discovery and keys) and the hand-offs, their files, the catalog and the events,
under ``/api/v1/integration`` of the portal.

Every call is authenticated (a Bearer token of a tool, or the session of a user of DT Analyzer), limited per caller
(429 + Retry-After), idempotent with ``Idempotency-Key`` on POST and PUT, answered with RFC 9457 problems on errors,
and recorded in App Events.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import APIRouter, Depends, Form, Header, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from src.modules.integration import store, tokens
from src.modules.integration.models import (
    Catalog, Claim, EventPage, Handoff, HandoffCreate, HandoffPage, Outcome, OutcomeResult, UploadResult, problem_response,
)

READ, WRITE = 'integration:read', 'integration:write'
# Calls a caller may make in a minute.
RATE_LIMIT_PER_MINUTE = 600
FILE_LINK_SECONDS = 24 * 3600

router = APIRouter(tags=['identity'])
api = APIRouter(prefix='/api/v1/integration', tags=['integration'])


def _core() -> Any:
    import src.DriveTestAnalyzer as core
    return core


class ApiError(Exception):
    def __init__(self, status: int, title: str, detail: str | None = None, headers: dict[str, str] | None = None) -> None:
        super().__init__(detail or title)
        self.status, self.title, self.detail, self.headers = status, title, detail, headers


@dataclass
class Caller:
    """Who calls: a tool (its client) or a user of DT Analyzer."""
    key: str
    tool: str | None
    scopes: set[str]
    workspaces: list[str] = field(default_factory=list)
    username: str = ''

    def needs(self, scope: str) -> None:
        if scope not in self.scopes:
            raise ApiError(403, 'Forbidden', f'This call needs the scope {scope}.')


_calls: dict[str, deque] = {}
_calls_guard = Lock()


def _rate_limited(key: str) -> None:
    now = time.monotonic()
    with _calls_guard:
        recent = _calls.setdefault(key, deque())
        while recent and now - recent[0] > 60:
            recent.popleft()
        if len(recent) >= RATE_LIMIT_PER_MINUTE:
            retry = max(1, int(60 - (now - recent[0])) + 1)
            raise ApiError(429, 'Too Many Requests', 'Too many calls in the last minute.', {'Retry-After': str(retry)})
        recent.append(now)


def _issuer(request: Request) -> str:
    return str(request.base_url).rstrip('/')


def caller(request: Request, authorization: str | None = Header(None)) -> Caller:
    """The caller of an API call: a Bearer token signed by this portal, or the session of a signed-in user."""
    core = _core()
    if authorization and authorization.lower().startswith('bearer '):
        try:
            claims = tokens.verify(core.repository, authorization.split(None, 1)[1].strip())
        except tokens.InvalidToken as exc:
            raise ApiError(401, 'Unauthorized', str(exc), {'WWW-Authenticate': 'Bearer'}) from exc
        client_id = str(claims.get('azp') or claims.get('sub') or '')
        # (A client deactivated in Admin, or a user deactivated in Super Admin, stops at once, not when the token expires.)
        if claims.get('tool') and store.get_client(core.repository, client_id) is None:
            raise ApiError(401, 'Unauthorized', 'The client of this token is not active.', {'WWW-Authenticate': 'Bearer'})
        user_token = 'dta_role' in claims
        if user_token:
            record = core.repository.get_user(str(claims.get('sub')))
            if record is None or not record.active:
                raise ApiError(401, 'Unauthorized', 'The user of this token is not active.', {'WWW-Authenticate': 'Bearer'})
        found = Caller(key=f"user:{claims.get('sub')}@{client_id}" if user_token else f'client:{client_id}',
                       tool=claims.get('tool') or None, scopes=set(str(claims.get('scope') or '').split()),
                       workspaces=list(claims.get('workspaces') or []),
                       username=str(claims.get('preferred_username') or claims.get('sub') or ''))
    else:
        user = core.session_user(request.cookies.get(core.SESSION_COOKIE))
        if not user:
            raise ApiError(401, 'Unauthorized', 'Sign in, or send a Bearer token.', {'WWW-Authenticate': 'Bearer'})
        writes = user.role in {'admin', 'super-admin'}
        found = Caller(key=f'user:{user.username}', tool=None, scopes={READ, WRITE} if writes else {READ},
                       workspaces=[workspace.name for workspace in core.accessible_workspaces(user)], username=user.username)
    _rate_limited(found.key)
    return found


def _check_workspace(who: Caller, workspace: str) -> None:
    if who.workspaces and workspace not in who.workspaces:
        raise ApiError(404, 'Not Found', 'The hand-off does not exist.')


def _log(who: Caller, request: Request, status: int, details: dict[str, Any]) -> None:
    _core().repository.try_add_log(who.username or who.key, 'integration_api_call', json.dumps({
        'caller': who.key, 'tool': who.tool, 'method': request.method, 'path': request.url.path, 'status': status,
        **details}, ensure_ascii=False, default=str))


async def _idempotent(request: Request, who: Caller, key: str | None, run: Any, status_code: int = 200) -> Any:
    """Run a POST/PUT once per Idempotency-Key: a repeated call gets the first answer, a different body under the same
    key a 409."""
    core = _core()
    if not key:
        return run()
    body = await request.body()
    hashed = store.request_hash(request.method, request.url.path, body)
    seen = store.remembered(core.repository, who.key, key)
    if seen is not None:
        if seen['request_hash'] != hashed:
            raise ApiError(409, 'Conflict', 'This Idempotency-Key was used for another request.')
        return JSONResponse(json.loads(seen['response_json']), status_code=int(seen['status_code']))
    result = run()
    payload = result.model_dump(by_alias=True, mode='json') if hasattr(result, 'model_dump') else result
    store.remember(core.repository, who.key, key, hashed, status_code, payload)
    return result


# ---------------------------------------------------------------------------------------------------------------------
# Identity

@router.get('/.well-known/openid-configuration', summary='OpenID Connect discovery')
def discovery(request: Request) -> dict[str, Any]:
    issuer = _issuer(request)
    return {
        'issuer': issuer, 'authorization_endpoint': f'{issuer}/oauth/authorize', 'token_endpoint': f'{issuer}/oauth/token',
        'userinfo_endpoint': f'{issuer}/oauth/userinfo', 'end_session_endpoint': f'{issuer}/oauth/logout',
        'jwks_uri': f'{issuer}/oauth/jwks', 'response_types_supported': ['code'],
        'grant_types_supported': ['authorization_code', 'refresh_token', 'client_credentials'],
        'code_challenge_methods_supported': ['S256'], 'subject_types_supported': ['public'],
        'token_endpoint_auth_methods_supported': ['client_secret_basic', 'client_secret_post'],
        'scopes_supported': [*USER_SCOPES, READ, WRITE], 'id_token_signing_alg_values_supported': ['RS256'],
        'claims_supported': ['sub', 'preferred_username', 'name', 'email', 'dta_role', 'workspaces', 'tools', 'tool'],
    }


@router.get('/oauth/jwks', summary='The public keys of the tokens (JSON Web Key Set)')
def jwks() -> dict[str, Any]:
    return tokens.jwks(_core().repository)


USER_SCOPES = ('openid', 'profile', 'email')


def _user_claims(username: str, client: dict[str, Any]) -> dict[str, Any] | None:
    """What the tokens of a user say of them: None when the account is not active."""
    core = _core()
    record = core.repository.get_user(username)
    if record is None or not record.active:
        return None
    from src.modules.core.auth import SessionUser
    workspaces = [workspace.name for workspace in core.accessible_workspaces(SessionUser(record.username, record.role))]
    if client['workspaces']:
        workspaces = [name for name in workspaces if name in client['workspaces']]
    tools = sorted({item['tool'] for item in store.list_clients(core.repository) if item['active']})
    return {'sub': record.username, 'preferred_username': record.username, 'name': core.person_name(record.username),
            'email': record.email or '', 'dta_role': record.role, 'workspaces': workspaces, 'tools': tools}


def _user_tokens(request: Request, client: dict[str, Any], username: str, scope: str, nonce: str = '') -> Any:
    core = _core()
    claims = _user_claims(username, client)
    if claims is None:
        return JSONResponse({'error': 'invalid_grant', 'error_description': 'The account is not active.'}, status_code=400)
    issuer = _issuer(request)
    access_token = tokens.issue(core.repository, core.application_config_dir, issuer, {
        **claims, 'tool': client['tool'], 'azp': client['client_id'], 'scope': scope})
    answer = {'access_token': access_token, 'token_type': 'Bearer', 'expires_in': tokens.LIFETIME_SECONDS, 'scope': scope,
              'refresh_token': store.issue_refresh(core.repository, client_id=client['client_id'], username=username, scope=scope)}
    if 'openid' in scope.split():
        answer['id_token'] = tokens.issue(core.repository, core.application_config_dir, issuer, {
            **claims, 'aud': client['client_id'], 'azp': client['client_id'], **({'nonce': nonce} if nonce else {})})
    core.repository.try_add_log(username, 'integration_user_signed_in', json.dumps(
        {'client': client['client_id'], 'tool': client['tool'], 'scope': scope}))
    return answer


@router.get('/oauth/authorize', summary='Sign a user in to a tool (authorization code with PKCE)', response_class=RedirectResponse)
def authorize(request: Request, response_type: str = Query(...), client_id: str = Query(...), redirect_uri: str = Query(...),
              scope: str = Query('openid'), state: str = Query(''), code_challenge: str = Query(''),
              code_challenge_method: str = Query(''), nonce: str = Query('')) -> Any:
    """The tool sends the browser of the user here; once signed in to DT Analyzer (the login page when not yet), the
    browser goes back to ``redirect_uri`` with a code the back end of the tool exchanges at /oauth/token."""
    from urllib.parse import urlencode
    core = _core()
    client = store.get_client(core.repository, client_id)
    # (Never sent back to an address that is not one of the client: the error is shown here.)
    if client is None or redirect_uri not in client['redirect_uris']:
        return JSONResponse({'error': 'invalid_request', 'error_description': 'Unknown client or sign-in address.'}, status_code=400)

    def back(**values: str) -> RedirectResponse:
        separator = '&' if '?' in redirect_uri else '?'
        return RedirectResponse(f"{redirect_uri}{separator}{urlencode({**values, **({'state': state} if state else {})})}", status_code=302)
    if response_type != 'code':
        return back(error='unsupported_response_type')
    if code_challenge_method != 'S256' or not 43 <= len(code_challenge) <= 128:
        return back(error='invalid_request', error_description='PKCE with S256 is required.')
    user = core.session_user(request.cookies.get(core.SESSION_COOKIE))
    if user is None:
        return RedirectResponse('/login?' + urlencode({'next': f'{request.url.path}?{request.url.query}'}), status_code=303)
    allowed = set(USER_SCOPES) | set(str(client['scopes']).split())
    granted = ' '.join(item for item in dict.fromkeys(scope.split()) if item in allowed) or 'openid'
    code = store.issue_code(core.repository, client_id=client_id, username=user.username, redirect_uri=redirect_uri,
                            code_challenge=code_challenge, scope=granted, nonce=nonce)
    return back(code=code)


def _pkce_matches(verifier: str, challenge: str) -> bool:
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
    return hmac.compare_digest(digest, challenge)


@router.post('/oauth/token', summary='Tokens: client credentials (back end of a tool), authorization code or refresh token (a user)')
def token(request: Request, grant_type: str = Form(...), client_id: str | None = Form(None),
          client_secret: str | None = Form(None), scope: str | None = Form(None), code: str | None = Form(None),
          redirect_uri: str | None = Form(None), code_verifier: str | None = Form(None),
          refresh_token: str | None = Form(None), authorization: str | None = Header(None)) -> Any:
    core = _core()
    if authorization and authorization.lower().startswith('basic '):
        try:
            client_id, client_secret = base64.b64decode(authorization.split(None, 1)[1]).decode('utf-8').split(':', 1)
        except ValueError:
            return JSONResponse({'error': 'invalid_client'}, status_code=401)
    client = store.check_client(core.repository, client_id or '', client_secret or '')
    if client is None:
        return JSONResponse({'error': 'invalid_client'}, status_code=401)
    if grant_type == 'authorization_code':
        grant = store.take_code(core.repository, code or '')
        if grant is None or grant['client_id'] != client['client_id'] or grant['redirect_uri'] != (redirect_uri or '') \
                or not _pkce_matches(code_verifier or '', grant['code_challenge']):
            return JSONResponse({'error': 'invalid_grant'}, status_code=400)
        return _user_tokens(request, client, grant['username'], grant['scope'], grant['nonce'])
    if grant_type == 'refresh_token':
        grant = store.take_refresh(core.repository, refresh_token or '', client['client_id'])
        if grant is None:
            return JSONResponse({'error': 'invalid_grant'}, status_code=400)
        return _user_tokens(request, client, grant['username'], grant['scope'])
    if grant_type != 'client_credentials':
        return JSONResponse({'error': 'unsupported_grant_type'}, status_code=400)
    allowed = set(str(client['scopes']).split())
    granted = sorted(set((scope or ' '.join(allowed)).split()) & allowed)
    access_token = tokens.issue(core.repository, core.application_config_dir, _issuer(request), {
        'sub': client['client_id'], 'tool': client['tool'], 'scope': ' '.join(granted), 'workspaces': client['workspaces']})
    core.repository.try_add_log(client['client_id'], 'integration_token_issued', json.dumps(
        {'client': client['client_id'], 'tool': client['tool'], 'scope': granted}))
    return {'access_token': access_token, 'token_type': 'Bearer', 'expires_in': tokens.LIFETIME_SECONDS, 'scope': ' '.join(granted)}


@router.get('/oauth/userinfo', summary='Who the user of a token is')
def userinfo(authorization: str | None = Header(None)) -> Any:
    core = _core()
    if not authorization or not authorization.lower().startswith('bearer '):
        raise ApiError(401, 'Unauthorized', 'Send the access token of a user.', {'WWW-Authenticate': 'Bearer'})
    try:
        claims = tokens.verify(core.repository, authorization.split(None, 1)[1].strip())
    except tokens.InvalidToken as exc:
        raise ApiError(401, 'Unauthorized', str(exc), {'WWW-Authenticate': 'Bearer'}) from exc
    client = store.get_client(core.repository, str(claims.get('azp') or ''))
    found = _user_claims(str(claims.get('sub')), client) if 'dta_role' in claims and client else None
    if found is None:
        raise ApiError(401, 'Unauthorized', 'The token is not of an active user.', {'WWW-Authenticate': 'Bearer'})
    return found


@router.get('/oauth/logout', summary='Sign the user out of DT Analyzer and of every tool', response_class=RedirectResponse)
def logout(request: Request, client_id: str | None = Query(None), post_logout_redirect_uri: str | None = Query(None),
           state: str = Query('')) -> Any:
    from urllib.parse import urlencode
    core = _core()
    session = request.cookies.get(core.SESSION_COOKIE)
    user = core.session_user(session)
    if user is not None:
        revoked = store.revoke_refresh(core.repository, user.username)
        core.repository.try_add_log(user.username, 'integration_user_signed_out', json.dumps(
            {'client': client_id or '', 'refresh_tokens_revoked': revoked}))
        core.end_session(session)
    client = store.get_client(core.repository, client_id) if client_id else None
    target = '/login'
    if post_logout_redirect_uri and client and post_logout_redirect_uri in client['redirect_uris']:
        separator = '&' if '?' in post_logout_redirect_uri else '?'
        target = post_logout_redirect_uri + (f"{separator}{urlencode({'state': state})}" if state else '')
    response = RedirectResponse(target, status_code=303)
    response.delete_cookie(core.SESSION_COOKIE)
    return response


# ---------------------------------------------------------------------------------------------------------------------
# Hand-offs

def _visible(who: Caller, handoff_id: str) -> dict[str, Any]:
    handoff = store.get_handoff(_core().repository, handoff_id)
    if handoff is None or (who.tool and handoff['tool'] != who.tool):
        raise ApiError(404, 'Not Found', 'The hand-off does not exist.')
    _check_workspace(who, handoff['scope']['workspace'])
    return handoff


def _with_links(handoff: dict[str, Any]) -> dict[str, Any]:
    files = []
    for item in handoff['files']:
        if item.get('direction') == 'in' and _file_path(handoff, item['name']).is_file():
            item = {**item, 'url': f"/api/v1/integration/handoffs/{handoff['id']}/files/{item['name']}"}
        files.append(item)
    return {**handoff, 'files': files}


@api.get('/handoffs', response_model=HandoffPage, summary="The caller's hand-offs, oldest first")
def list_handoffs(who: Caller = Depends(caller), status: str | None = Query(None), cursor: str | None = Query(None),
                  limit: int = Query(50, ge=1, le=200)) -> Any:
    who.needs(READ)
    items, next_cursor = store.list_handoffs(_core().repository, tool=who.tool, status=status, after=cursor, limit=limit)
    items = [_with_links(item) for item in items if not who.workspaces or item['scope']['workspace'] in who.workspaces]
    return {'items': items, 'next_cursor': next_cursor}


@api.post('/handoffs', response_model=Handoff, status_code=201, summary='Open a hand-off for a tool')
async def create_handoff(request: Request, body: HandoffCreate, who: Caller = Depends(caller),
                         idempotency_key: str | None = Header(None)) -> Any:
    who.needs(WRITE)
    _check_workspace(who, body.scope.workspace)

    def run() -> Any:
        files = [{'name': 'request.json', 'direction': 'in'}] if body.kind.value == 'adhoc_test' else []
        handoff = store.create_handoff(_core().repository, tool=body.tool.value, kind=body.kind.value,
                                       scope=body.scope.model_dump(by_alias=True, exclude_none=True),
                                       created_by=who.username or who.key, problem_type=body.problem_type,
                                       description=body.description, parent_id=body.parent_id, join_ids=body.join_ids, files=files)
        _log(who, request, 201, {'handoff': handoff['id'], 'for': handoff['tool']})
        return handoff
    return await _idempotent(request, who, idempotency_key, run, 201)


@api.get('/handoffs/{handoff_id}', response_model=Handoff, summary='The envelope of a hand-off')
def get_handoff(handoff_id: str, who: Caller = Depends(caller)) -> Any:
    who.needs(READ)
    return _with_links(_visible(who, handoff_id))


@api.post('/handoffs/{handoff_id}/claim', response_model=Handoff, summary='Take a ready hand-off')
async def claim_handoff(request: Request, handoff_id: str, body: Claim | None = None, who: Caller = Depends(caller),
                        idempotency_key: str | None = Header(None)) -> Any:
    who.needs(WRITE)
    handoff = _visible(who, handoff_id)

    def run() -> Any:
        try:
            claimed = store.claim(_core().repository, handoff['id'], tool=who.tool,
                                  analyst=(body.analyst if body and body.analyst else who.username or who.key))
        except ValueError as exc:
            raise ApiError(409, 'Conflict', str(exc)) from exc
        _log(who, request, 200, {'handoff': handoff['id'], 'action': 'claim'})
        return claimed
    return await _idempotent(request, who, idempotency_key, run)


@api.post('/handoffs/{handoff_id}/outcome', response_model=OutcomeResult, summary="Close the tool's part with its outcome")
async def post_outcome(request: Request, handoff_id: str, body: Outcome, who: Caller = Depends(caller),
                       idempotency_key: str | None = Header(None)) -> Any:
    who.needs(WRITE)
    handoff = _visible(who, handoff_id)

    def run() -> Any:
        try:
            done, child_id = store.set_outcome(_core().repository, handoff['id'], body.model_dump(mode='json', exclude_none=True),
                                               tool=who.tool, username=who.username or who.key)
        except ValueError as exc:
            raise ApiError(409, 'Conflict', str(exc)) from exc
        _log(who, request, 200, {'handoff': handoff['id'], 'verdict': body.verdict.value, 'child': child_id})
        return {'id': done['id'], 'status': done['status'], 'child_id': child_id}
    return await _idempotent(request, who, idempotency_key, run)


# ---------------------------------------------------------------------------------------------------------------------
# Files: built or received on the node of the workspace, served by the portal through signed links

def _file_path(handoff: dict[str, Any], name: str) -> Path:
    core = _core()
    if Path(name).name != name or name.startswith('.'):
        raise ApiError(400, 'Bad Request', 'A file name has no folders.')
    workspace = next((item for item in core.workspace_registry.list() if item.name == handoff['scope']['workspace']), None)
    if workspace is None:
        raise ApiError(404, 'Not Found', 'The workspace of the hand-off does not exist.')
    return Path(workspace.database_path).parent / 'integration' / handoff['id'] / name


FILE_LINK_KIND = 'integration-file'


def _sign(handoff_id: str, name: str) -> str:
    """A link to a file of a hand-off, signed with the secret of this server (the one of the links of the emails)."""
    from src.modules.core.email_delivery import sign_link
    return sign_link(_core().repository, {'k': FILE_LINK_KIND, 'h': handoff_id, 'f': name}, seconds=FILE_LINK_SECONDS)


@api.get('/handoffs/{handoff_id}/files/{name}', summary='A file of the hand-off (redirect to a signed link, 24 h)',
         response_class=RedirectResponse, status_code=302)
def get_file(handoff_id: str, name: str, who: Caller = Depends(caller)) -> Any:
    who.needs(READ)
    handoff = _visible(who, handoff_id)
    if not _file_path(handoff, name).is_file():
        raise ApiError(404, 'Not Found', 'The file is not there (yet).')
    token = _sign(handoff['id'], name)
    return RedirectResponse(f'/api/v1/integration/files/{token}', status_code=302)


@api.get('/files/{token}', summary='Download a file through its signed link', include_in_schema=True)
def download(token: str) -> Any:
    from src.modules.core.email_delivery import read_link
    link = read_link(_core().repository, token, FILE_LINK_KIND)
    if link is None:
        raise ApiError(404, 'Not Found', 'The link is not valid or has expired.')
    handoff_id, name = str(link.get('h')), str(link.get('f'))
    handoff = store.get_handoff(_core().repository, handoff_id)
    if handoff is None or not _file_path(handoff, name).is_file():
        raise ApiError(404, 'Not Found', 'The file is not there.')
    return FileResponse(_file_path(handoff, name), filename=name)


@api.put('/handoffs/{handoff_id}/files/{name}', response_model=UploadResult,
         summary='Upload a file of the hand-off, resumable (Upload-Offset, Upload-Length)')
async def put_file(request: Request, handoff_id: str, name: str, who: Caller = Depends(caller),
                   upload_offset: int = Header(0), upload_length: int | None = Header(None)) -> Any:
    who.needs(WRITE)
    handoff = _visible(who, handoff_id)
    target = _file_path(handoff, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f'.{name}.part')
    received = partial.stat().st_size if partial.exists() else 0
    if int(upload_offset) != received:
        raise ApiError(409, 'Conflict', f'Resume from Upload-Offset {received}.', {'Upload-Offset': str(received)})
    with partial.open('ab') as output:
        async for chunk in request.stream():
            output.write(chunk)
    received = partial.stat().st_size
    complete = upload_length is None or received >= int(upload_length)
    digest = None
    if complete:
        partial.replace(target)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        files = [item for item in handoff['files'] if item['name'] != name]
        files.append({'name': name, 'direction': 'out', 'size': received, 'sha256': digest})
        store.set_files(_core().repository, handoff['id'], files)
    _log(who, request, 200, {'handoff': handoff['id'], 'file': name, 'received': received, 'complete': complete})
    return {'name': name, 'received': received, 'complete': complete, 'sha256': digest}


# ---------------------------------------------------------------------------------------------------------------------
# Catalog and events

@api.get('/catalog', response_model=Catalog, summary='The workspaces, campaigns and operators the caller may see')
def catalog(who: Caller = Depends(caller)) -> Any:
    who.needs(READ)
    core = _core()
    workspaces = []
    for workspace in core.workspace_registry.list():
        if who.workspaces and workspace.name not in who.workspaces:
            continue
        campaigns, operators = set(), set()
        try:
            task_repository = core.Repository(workspace.database_path, global_db_path=core.repository.global_db_path,
                                              workspace_registry_db_path=core.workspace_registry.registry_path)
            for row in task_repository.list_datasets():
                keys = row.keys()
                if 'campaign' in keys and row['campaign']:
                    campaigns.add(str(row['campaign']))
                if 'dataset_operator' in keys and row['dataset_operator']:
                    operators.add(str(row['dataset_operator']))
        except Exception:  # noqa: BLE001 - a workspace that cannot be read shows without its lists
            pass
        workspaces.append({'name': workspace.name, 'campaigns': sorted(campaigns), 'operators': sorted(operators)})
    return {'workspaces': workspaces}


@api.get('/events', response_model=EventPage, summary="The events of the caller's hand-offs after a cursor (polling)")
def events(who: Caller = Depends(caller), after: str | None = Query(None), limit: int = Query(100, ge=1, le=500)) -> Any:
    who.needs(READ)
    items, next_cursor = store.list_events(_core().repository, tool=who.tool, after=after, limit=limit)
    return {'items': items, 'next_cursor': next_cursor}


TITLE = 'DT Analyzer Integration API'
VERSION = '1.0.0'
DESCRIPTION = ('DT Analyzer as identity provider and hub of the active testing tools (GenBox, ETNA, ATAS, SPECTRE, AURA). '
               'Hand-offs (schema dta.handoff/v1), their files, the catalog and the events; tokens by OAuth 2.0 client '
               'credentials. Errors follow RFC 9457; POST and PUT take an Idempotency-Key.')


def openapi() -> dict[str, Any]:
    """The contract handed to the owners of the tools: only the routes of this API."""
    from fastapi.openapi.utils import get_openapi
    return get_openapi(title=TITLE, version=VERSION, description=DESCRIPTION, routes=[*router.routes, *api.routes])


@api.get('/openapi.json', include_in_schema=False)
def openapi_document() -> dict[str, Any]:
    return openapi()


@api.get('/docs', include_in_schema=False)
def documentation() -> Any:
    from fastapi.openapi.docs import get_swagger_ui_html
    return get_swagger_ui_html(openapi_url='/api/v1/integration/openapi.json', title=TITLE)


def install(app: Any) -> None:
    """Mount the API on the application, with its problems answered as RFC 9457."""
    @app.exception_handler(ApiError)
    async def _problem(request: Request, exc: ApiError) -> Response:
        return problem_response(exc.status, exc.title, exc.detail, str(request.url.path), exc.headers)
    app.include_router(router)
    app.include_router(api)


if __name__ == '__main__':
    import sys
    # python -m src.modules.integration.api <file>: write the contract (docs/integration/openapi-v1.json).
    Path(sys.argv[1]).write_text(json.dumps(openapi(), indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
