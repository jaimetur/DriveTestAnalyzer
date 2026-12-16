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

from fastapi import APIRouter, Depends, Form, Header, Query, Request, Response, Security
from fastapi.openapi.models import OAuthFlowAuthorizationCode, OAuthFlowClientCredentials, OAuthFlows
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.security import APIKeyCookie, OAuth2, SecurityScopes

from src.modules.integration import customers, store, tokens, tool_access
from src.modules.integration.models import (
    Catalog, Claim, EventPage, Handoff, HandoffCreate, HandoffPage, Outcome, OutcomeResult, Problem, TokenAnswer,
    TokenError, UploadResult, WebhookEvent, problem_response,
)

READ, WRITE = 'integration:read', 'integration:write'
USER_SCOPES = ('openid', 'profile', 'email')
# Calls a caller may make in a minute.
RATE_LIMIT_PER_MINUTE = 600
FILE_LINK_SECONDS = 24 * 3600
# (The session cookie of DT Analyzer, SESSION_COOKIE of src/DriveTestAnalyzer.py: a test checks they are the same.)
SESSION_COOKIE_NAME = 'bench_automations_session'

def _only_the_portal() -> None:
    """The sign-in of the tools and their users is of the portal: the server of a customer only checks the tokens it gives."""
    from src.modules.nodes import agent
    if agent.is_node():
        raise ApiError(404, 'Not Found', f'This server takes the tokens of its portal: ask for them at {agent.portal_url()}.')


def _verify(token: str) -> dict[str, Any]:
    from src.modules.nodes import agent
    return agent.verify_token(token) if agent.is_node() else tokens.verify(_core().repository, token)


router = APIRouter(tags=['Identity'], dependencies=[Depends(_only_the_portal)])
api = APIRouter(prefix='/api/v1/integration')
# The calls DT Analyzer makes to the tools (documented in the contract, not served here).
webhooks = APIRouter(tags=['Webhooks'])

SCOPES = {READ: 'Read the hand-offs, their files, the catalog and the events.',
          WRITE: 'Open, claim and close hand-offs and upload their files.'}
oauth2 = OAuth2(
    flows=OAuthFlows(
        clientCredentials=OAuthFlowClientCredentials(tokenUrl='/oauth/token', scopes=SCOPES),
        authorizationCode=OAuthFlowAuthorizationCode(
            authorizationUrl='/oauth/authorize', tokenUrl='/oauth/token', refreshUrl='/oauth/token',
            scopes={'openid': 'Sign the user in (ID token).', 'profile': 'The name and username of the user.',
                    'email': 'The email of the user.', **SCOPES})),
    scheme_name='OAuth2', auto_error=False,
    description='The back end of a tool: client credentials with its Client ID and secret (Super Admin → Integration API). '
                'A user inside a tool: authorization code with PKCE (S256). Tokens are RS256 JWTs valid 1 hour; '
                'their keys are at /oauth/jwks.')
session_cookie = APIKeyCookie(name=SESSION_COOKIE_NAME, scheme_name='DTASession', auto_error=False,
                              description=f'The session cookie of DT Analyzer itself ({SESSION_COOKIE_NAME} is its name): a '
                                          'user signed in to its pages. Admins and super-admins may write. Tools use OAuth2.')


def _problem(description: str, headers: dict[str, Any] | None = None) -> dict[str, Any]:
    """A documented error answer: an RFC 9457 problem (application/problem+json, see openapi())."""
    return {'model': Problem, 'description': description, **({'headers': headers} if headers else {})}


RETRY_AFTER = {'Retry-After': {'description': 'Seconds to wait before calling again.', 'schema': {'type': 'integer'}}}
ERRORS = {
    401: _problem('No token, or one that is not valid, has expired, or whose client or user is not active.'),
    403: _problem('The token lacks the scope of the call.'),
    422: _problem('The request is not valid; `errors` lists the fields.'),
    429: _problem('More than 600 calls in the last minute.', RETRY_AFTER),
}
NOT_FOUND = {404: _problem('No such hand-off for this caller (another tool, or a workspace it may not read).')}
IDEMPOTENCY_KEY = Header(None, alias='Idempotency-Key', description='Any unique text (a UUID): a repeat with the same key '
                                                                     'gets the first answer; another request with it gets '
                                                                     '409. Kept 2 days.')


def _core() -> Any:
    import src.DriveTestAnalyzer as core
    return core


class ApiError(Exception):
    def __init__(self, status: int, title: str, detail: str | None = None, headers: dict[str, str] | None = None) -> None:
        super().__init__(detail or title)
        self.status, self.title, self.detail, self.headers = status, title, detail, headers


@dataclass
class Caller:
    """Who calls: a tool (its client) or a user of DT Analyzer. ``workspaces`` and ``customers`` are what it may see: an empty
    list is nothing, and only None (a super-admin, or a user for the customers) is not limited by it."""
    key: str
    tool: str | None
    scopes: set[str]
    workspaces: list[str] | None = field(default_factory=list)
    username: str = ''
    customers: list[str] | None = field(default_factory=list)
    # Its client, and the role of the user that calls ('' for a tool itself).
    client: dict[str, Any] | None = None
    role: str = ''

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


def caller(request: Request, security_scopes: SecurityScopes, authorization: str | None = Depends(oauth2),
           _session: str | None = Depends(session_cookie)) -> Caller:
    """The caller of an API call: a Bearer token signed by this portal, or the session of a signed-in user; it must
    have the scopes of the call."""
    core = _core()
    if authorization and authorization.lower().startswith('bearer '):
        try:
            claims = _verify(authorization.split(None, 1)[1].strip())
        except tokens.InvalidToken as exc:
            raise ApiError(401, 'Unauthorized', str(exc), {'WWW-Authenticate': 'Bearer'}) from exc
        client_id = str(claims.get('azp') or claims.get('sub') or '')
        # (A client deactivated in Admin, or a user deactivated in Super Admin, stops at once, not when the token expires; what
        # it may see is that of its customer now, not what the token said when it was given.)
        client = store.get_client(core.repository, client_id)
        if client is None:
            raise ApiError(401, 'Unauthorized', 'The client of this token is not active.', {'WWW-Authenticate': 'Bearer'})
        workspaces = customers.client_workspaces(core, client)
        user_token = 'dta_role' in claims
        if user_token:
            record = core.repository.get_user(str(claims.get('sub')))
            if record is None or not record.active:
                raise ApiError(401, 'Unauthorized', 'The user of this token is not active.', {'WWW-Authenticate': 'Bearer'})
            if not customers.may_enter(core, record.username, record.role, client):
                raise ApiError(401, 'Unauthorized', 'The user of this token has no access to this tool of this customer.',
                               {'WWW-Authenticate': 'Bearer'})
            own = _user_workspaces(record)
            workspaces = [name for name in workspaces if name in own]
        found = Caller(key=f"user:{claims.get('sub')}@{client_id}" if user_token else f'client:{client_id}',
                       tool=client['tool'], scopes=set(str(claims.get('scope') or '').split()),
                       workspaces=workspaces, customers=[client['customer_id']], client=client, role=record.role if user_token else '',
                       username=str(claims.get('preferred_username') or claims.get('sub') or ''))
    else:
        user = core.session_user(request.cookies.get(core.SESSION_COOKIE))
        if not user:
            raise ApiError(401, 'Unauthorized', 'Sign in, or send a Bearer token.', {'WWW-Authenticate': 'Bearer'})
        writes = user.role in {'admin', 'super-admin'}
        found = Caller(key=f'user:{user.username}', tool=None, scopes={READ, WRITE} if writes else {READ},
                       workspaces=None if user.role == 'super-admin' else [item.name for item in core.accessible_workspaces(user)],
                       username=user.username, customers=None, role=user.role)
    _rate_limited(found.key)
    for scope in security_scopes.scopes:
        found.needs(scope)
    return found


def _user_workspaces(record: Any) -> set[str]:
    from src.modules.core.auth import SessionUser
    return {item.name for item in _core().accessible_workspaces(SessionUser(record.username, record.role))}


def _check_workspace(who: Caller, workspace: str) -> None:
    if who.workspaces is not None and workspace not in who.workspaces:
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
    """Where everything is: the endpoints, the keys, the grants, scopes and claims. OIDC libraries configure
    themselves from it."""
    issuer = _issuer(request)
    return {
        'issuer': issuer, 'authorization_endpoint': f'{issuer}/oauth/authorize', 'token_endpoint': f'{issuer}/oauth/token',
        'userinfo_endpoint': f'{issuer}/oauth/userinfo', 'end_session_endpoint': f'{issuer}/oauth/logout',
        'jwks_uri': f'{issuer}/oauth/jwks', 'response_types_supported': ['code'],
        'grant_types_supported': ['authorization_code', 'refresh_token', 'client_credentials'],
        'code_challenge_methods_supported': ['S256'], 'subject_types_supported': ['public'],
        'token_endpoint_auth_methods_supported': ['client_secret_basic', 'client_secret_post'],
        'scopes_supported': [*USER_SCOPES, READ, WRITE], 'id_token_signing_alg_values_supported': ['RS256'],
        'claims_supported': ['sub', 'preferred_username', 'name', 'email', 'dta_role', 'workspaces', 'tools', 'tool_roles',
                             'tool', 'tool_role', 'customer', 'customer_name'],
    }


@router.get('/oauth/jwks', summary='The public keys of the tokens (JSON Web Key Set)')
def jwks() -> dict[str, Any]:
    """The RSA keys the tokens are signed with (RS256), by `kid`. A tool or a workspace node checks a token with them,
    without calling the portal; fetch them again when a token names an unknown `kid`."""
    return tokens.jwks(_core().repository)


def _user_claims(username: str, client: dict[str, Any]) -> dict[str, Any] | None:
    """What the tokens of a user say of them: None when the account is not active."""
    core = _core()
    record = core.repository.get_user(username)
    if record is None or not record.active:
        return None
    # The tools the user may enter and the role in each (ticket #247): those given in Users & Access.
    tools = tool_access.user_tools(core.repository, record.username, record.role)
    if client['tool'] == tool_access.DT_ANALYZER:
        # (A node of the portal: told only of the workspaces it has, never the names of those of other customers.)
        from src.modules.nodes import registry
        node = registry.get_node(core.repository, client_id=client['client_id'])
        workspaces = sorted(item['name'] for item in registry.accessible_remote_workspaces(core.repository, record.username, record.role)
                            if node is not None and item['node_id'] == node['node_id'])
        tools = {name: role for name, role in tools.items() if name == tool_access.DT_ANALYZER}
        customer = {}
    else:
        # What belongs to the customer of this tool, and nothing that says which others the user has.
        # (On every server: the workspaces of a customer can be on one of its own.)
        workspaces = sorted({item['name'] for item in customers.workspaces_everywhere(core, client, record.username, record.role)})
        if not customers.may_enter(core, record.username, record.role, client):
            tools.pop(client['tool'], None)
        customer = {'customer': client['customer_id'], 'customer_name': customers.names(core.repository).get(client['customer_id'], '')}
    return {'sub': record.username, 'preferred_username': record.username, 'name': core.person_name(record.username),
            'email': record.email or '', 'dta_role': record.role, 'workspaces': workspaces, 'tools': sorted(tools),
            'tool_roles': {name: role for name, role in sorted(tools.items()) if role},
            'tool_role': tools.get(client['tool'], ''), **customer}


def _user_tokens(request: Request, client: dict[str, Any], username: str, scope: str, nonce: str = '') -> Any:
    core = _core()
    claims = _user_claims(username, client)
    if claims is None:
        return JSONResponse({'error': 'invalid_grant', 'error_description': 'The account is not active.'}, status_code=400)
    if client['tool'] not in claims['tools']:
        # (Taken away since the user signed in: the tool signs them out at its next renewal.)
        return JSONResponse({'error': 'invalid_grant', 'error_description': f"The user has no access to {client['tool']}."},
                            status_code=400)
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


@router.get('/oauth/authorize', summary='Sign a user in to a tool (authorization code with PKCE)',
            response_class=RedirectResponse, status_code=302,
            responses={303: {'description': 'Not signed in yet: the login page of DT Analyzer, which comes back here.'},
                       400: {'model': TokenError, 'description': 'Unknown client, or an address that is not one of its '
                                                                 'sign-in addresses (never redirected to).'}})
def authorize(request: Request, response_type: str = Query(...), client_id: str = Query(...), redirect_uri: str = Query(...),
              scope: str = Query('openid'), state: str = Query(''), code_challenge: str = Query(''),
              code_challenge_method: str = Query(''), nonce: str = Query('')) -> Any:
    """The tool sends the browser of the user here. Once the user is signed in to DT Analyzer (through its login page
    when not yet; there is no consent page), the browser goes back to `redirect_uri` with `code` and `state`. The back
    end of the tool exchanges the code at /oauth/token within 60 seconds, once.

    - `redirect_uri` must be one of the sign-in addresses of the client (Super Admin → Integration API).
    - PKCE is required: `code_challenge` = BASE64URL(SHA-256(code_verifier)), `code_challenge_method=S256`.
    - Other errors go back to `redirect_uri` as `error` (and `state`)."""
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
        return RedirectResponse('/login?' + urlencode({'next': f'{request.url.path}?{request.url.query}',
                                                       'tool': client['tool']}), status_code=303)
    if not customers.may_enter(core, user.username, user.role, client):
        # Not back to the tool: the page that says so and asks for it (ticket #247).
        core.repository.try_add_log(user.username, 'tool_access_refused', json.dumps(
            {'tool': client['tool'], 'client': client['client_id'], 'customer': client['customer_id']}))
        return RedirectResponse('/tools/no-access?' + urlencode({'tool': client['tool'],
                                                                 'next': f'{request.url.path}?{request.url.query}'}), status_code=303)
    allowed = set(USER_SCOPES) | set(str(client['scopes']).split())
    granted = ' '.join(item for item in dict.fromkeys(scope.split()) if item in allowed) or 'openid'
    code = store.issue_code(core.repository, client_id=client_id, username=user.username, redirect_uri=redirect_uri,
                            code_challenge=code_challenge, scope=granted, nonce=nonce)
    return back(code=code)


def _pkce_matches(verifier: str, challenge: str) -> bool:
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
    return hmac.compare_digest(digest, challenge)


@router.post('/oauth/token', summary='Tokens: client credentials (back end of a tool), authorization code or refresh token (a user)',
             response_model=TokenAnswer, response_model_exclude_none=True,
             responses={400: {'model': TokenError, 'description': 'invalid_grant or unsupported_grant_type.'},
                        401: {'model': TokenError, 'description': 'invalid_client: unknown or inactive client, or a wrong secret.'}})
def token(request: Request, grant_type: str = Form(...), client_id: str | None = Form(None),
          client_secret: str | None = Form(None), scope: str | None = Form(None), code: str | None = Form(None),
          redirect_uri: str | None = Form(None), code_verifier: str | None = Form(None),
          refresh_token: str | None = Form(None), authorization: str | None = Header(None, include_in_schema=False)) -> Any:
    """The client authenticates with HTTP Basic (Client ID and secret) or with `client_id` and `client_secret` in the
    form.

    - `client_credentials`: a token of the tool itself (`scope` optional: all those of the client).
    - `authorization_code`: `code`, `redirect_uri` and `code_verifier` → the tokens of the user: access, ID (with the
      scope openid) and refresh.
    - `refresh_token`: `refresh_token` → new tokens and a new refresh token; the old one stops working.

    Errors follow OAuth 2.0 (`error`, `error_description`), not RFC 9457."""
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
        'sub': client['client_id'], 'tool': client['tool'], 'scope': ' '.join(granted),
        'workspaces': sorted({item['name'] for item in customers.workspaces_everywhere(core, client)}), 'customer': client['customer_id']})
    core.repository.try_add_log(client['client_id'], 'integration_token_issued', json.dumps(
        {'client': client['client_id'], 'tool': client['tool'], 'scope': granted}))
    return {'access_token': access_token, 'token_type': 'Bearer', 'expires_in': tokens.LIFETIME_SECONDS, 'scope': ' '.join(granted)}


@router.get('/oauth/userinfo', summary='Who the user of a token is', responses={401: ERRORS[401]})
def userinfo(authorization: str | None = Depends(oauth2)) -> Any:
    """The claims of the user of an access token, as they are now: `sub`, `preferred_username`, `name`, `email`,
    `dta_role`, `workspaces` and `tools`."""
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


@router.get('/oauth/logout', summary='Sign the user out of DT Analyzer and of every tool', response_class=RedirectResponse,
            status_code=303)
def logout(request: Request, client_id: str | None = Query(None), post_logout_redirect_uri: str | None = Query(None),
           state: str = Query('')) -> Any:
    """Ends the session of DT Analyzer and stops the refresh tokens of the user in every tool; the tools with a sign-out
    notification address receive a back-channel `logout_token`. The browser then goes to `post_logout_redirect_uri`
    when it is a sign-in address of `client_id` (with `state`), else to the login page."""
    from urllib.parse import urlencode
    core = _core()
    session = request.cookies.get(core.SESSION_COOKIE)
    user = core.session_user(session)
    if user is not None:
        revoked = store.revoke_refresh(core.repository, user.username)
        core.repository.try_add_log(user.username, 'integration_user_signed_out', json.dumps(
            {'client': client_id or '', 'refresh_tokens_revoked': revoked}))
        core.end_session(session)
        from src.modules.integration import backchannel
        backchannel.notify_in_background(core.repository, core.application_config_dir, _issuer(request), user.username, 'signed_out',
                                         lambda name, action, details: core.repository.try_add_log(name, action, json.dumps(details)))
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
    if handoff is None or (who.tool and handoff['tool'] != who.tool) or (
            who.customers is not None and store.customer_of_handoff(_core().repository, handoff_id) not in {item for item in who.customers if item}):
        raise ApiError(404, 'Not Found', 'The hand-off does not exist.')
    _check_workspace(who, handoff['scope']['workspace'])
    return handoff


def _with_links(handoff: dict[str, Any], templates: dict[tuple[str, str], str] | None = None) -> dict[str, Any]:
    """The hand-off with the links of its built files and where it opens in the tool of its customer."""
    template = (store.case_url_templates(_core().repository) if templates is None else templates).get(
        (handoff['tool'], store.customer_of_handoff(_core().repository, handoff['id'])))
    handoff = {**handoff, 'case_url': template.replace('{handoff_id}', handoff['id']) if template else None}
    files = []
    for item in handoff['files']:
        if item.get('direction') == 'in' and _file_path(handoff, item['name']).is_file():
            item = {**item, 'url': f"/api/v1/integration/handoffs/{handoff['id']}/files/{item['name']}"}
        files.append(item)
    return {**handoff, 'files': files}


@api.get('/handoffs', response_model=HandoffPage, summary="The caller's hand-offs, oldest first", tags=['Hand-offs'],
         responses=ERRORS)
def list_handoffs(who: Caller = Security(caller, scopes=[READ]),
                  status: str | None = Query(None, description='ready, claimed, done or cancelled.'),
                  cursor: str | None = Query(None, description='The next_cursor of the previous page.'),
                  limit: int = Query(50, ge=1, le=200)) -> Any:
    """The queue of a tool: only its own hand-offs, in the workspaces it may read. Poll it with `status=ready`, or wait
    for a webhook. The `url` of each `in` file is there once the file is built."""
    items, next_cursor = store.list_handoffs(_core().repository, tool=who.tool, status=status, after=cursor, limit=limit,
                                             customers=who.customers, workspaces=who.workspaces)
    templates = store.case_url_templates(_core().repository)
    items = [_with_links(item, templates) for item in items]
    return {'items': items, 'next_cursor': next_cursor}


@api.post('/handoffs', response_model=Handoff, status_code=201, summary='Open a hand-off for a tool', tags=['Hand-offs'],
          responses={**ERRORS, 409: _problem('The Idempotency-Key was used for another request.')})
async def create_handoff(request: Request, body: HandoffCreate, who: Caller = Security(caller, scopes=[WRITE]),
                         idempotency_key: str | None = IDEMPOTENCY_KEY) -> Any:
    """Usually DT Analyzer opens them; a tool may too (with `integration:write`). `parent_id` puts it in the chain of
    another; `kind=adhoc_test` asks AURA for a drive test. It starts `ready` and is cancelled when nobody claims it
    within 14 days."""
    _check_workspace(who, body.scope.workspace)

    def run() -> Any:
        files = [{'name': 'request.json', 'direction': 'in'}] if body.kind.value == 'adhoc_test' else []
        # (Of the customer of its workspace: only its tools see it, and its parent is one of the same customer.)
        customer_id = customers.customer_of_workspace(_core(), body.scope.workspace)
        if not customer_id:
            raise ApiError(409, 'Conflict', f'The workspace {body.scope.workspace} has no customer yet: a super-admin gives it one '
                                            'in Super Admin → Integration API.')
        try:
            handoff = store.create_handoff(_core().repository, tool=body.tool.value, kind=body.kind.value,
                                           scope=body.scope.model_dump(by_alias=True, exclude_none=True),
                                           created_by=who.username or who.key, problem_type=body.problem_type,
                                           description=body.description, parent_id=body.parent_id, join_ids=body.join_ids, files=files,
                                           customer_id=customer_id)
        except LookupError as exc:
            raise ApiError(404, 'Not Found', str(exc)) from exc
        _log(who, request, 201, {'handoff': handoff['id'], 'for': handoff['tool']})
        return _with_links(handoff)
    return await _idempotent(request, who, idempotency_key, run, 201)


@api.get('/handoffs/{handoff_id}', response_model=Handoff, summary='The envelope of a hand-off', tags=['Hand-offs'],
         responses={**ERRORS, **NOT_FOUND})
def get_handoff(handoff_id: str, who: Caller = Security(caller, scopes=[READ])) -> Any:
    """Read it after a webhook or an event: its status, scope, files (with their links) and outcome."""
    return _with_links(_visible(who, handoff_id))


@api.post('/handoffs/{handoff_id}/claim', response_model=Handoff, summary='Take a ready hand-off', tags=['Hand-offs'],
          responses={**ERRORS, **NOT_FOUND, 409: _problem('The hand-off is not ready (claimed by another call, done or '
                                                          'cancelled), or the Idempotency-Key was used for another request.')})
async def claim_handoff(request: Request, handoff_id: str, body: Claim | None = None,
                        who: Caller = Security(caller, scopes=[WRITE]), idempotency_key: str | None = IDEMPOTENCY_KEY) -> Any:
    """`ready` → `claimed`, once: a second claim gets 409. `analyst` names who works on it when the back end of the tool
    claims it; with the token of a user, it is that user."""
    handoff = _visible(who, handoff_id)

    def run() -> Any:
        try:
            claimed = store.claim(_core().repository, handoff['id'], tool=who.tool,
                                  analyst=(body.analyst if body and body.analyst else who.username or who.key))
        except ValueError as exc:
            raise ApiError(409, 'Conflict', str(exc)) from exc
        _log(who, request, 200, {'handoff': handoff['id'], 'action': 'claim'})
        return _with_links(claimed)
    return await _idempotent(request, who, idempotency_key, run)


@api.post('/handoffs/{handoff_id}/outcome', response_model=OutcomeResult, summary="Close the tool's part with its outcome",
          tags=['Hand-offs'], responses={**ERRORS, **NOT_FOUND, 409: _problem(
              'The outcome is set already (done or cancelled), a forward has no forward_to, or the Idempotency-Key was '
              'used for another request.')})
async def post_outcome(request: Request, handoff_id: str, body: Outcome, who: Caller = Security(caller, scopes=[WRITE]),
                       idempotency_key: str | None = IDEMPOTENCY_KEY) -> Any:
    """The hand-off becomes `done` with the outcome. DT Analyzer then:

    - `rca_defined` / `completed`: keeps the outcome (root cause, summary) with the case;
    - `forward`: opens the child hand-off for `forward_to`, in the same chain (`child_id`);
    - `inconclusive` with `request_adhoc`: opens an ad hoc drive test for AURA (`child_id`)."""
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
         response_class=RedirectResponse, status_code=302, tags=['Files'],
         responses={**ERRORS, 404: _problem('No such hand-off, or the file is not there (yet).')})
def get_file(handoff_id: str, name: str, who: Caller = Security(caller, scopes=[READ])) -> Any:
    """Answers 302 to a link of the portal signed for 24 hours, which needs no token: hand it to a download library."""
    handoff = _visible(who, handoff_id)
    if not _file_path(handoff, name).is_file():
        raise ApiError(404, 'Not Found', 'The file is not there (yet).')
    token = _sign(handoff['id'], name)
    return RedirectResponse(f'/api/v1/integration/files/{token}', status_code=302)


@api.get('/files/{token}', summary='Download a file through its signed link', tags=['Files'], response_class=FileResponse,
         responses={200: {'content': {'application/octet-stream': {}}, 'description': 'The file.'},
                    404: _problem('The link is not valid, has expired, or the file is gone.'), 422: ERRORS[422]})
def download(token: str) -> Any:
    """The target of the redirect of GET /handoffs/{id}/files/{name}; no token needed."""
    from src.modules.core.email_delivery import read_link
    link = read_link(_core().repository, token, FILE_LINK_KIND)
    if link is None:
        raise ApiError(404, 'Not Found', 'The link is not valid or has expired.')
    handoff_id, name = str(link.get('h')), str(link.get('f'))
    handoff = store.get_handoff(_core().repository, handoff_id)
    if handoff is None or not _file_path(handoff, name).is_file():
        raise ApiError(404, 'Not Found', 'The file is not there.')
    return FileResponse(_file_path(handoff, name), filename=name)


@api.put('/handoffs/{handoff_id}/files/{name}', response_model=UploadResult, tags=['Files'],
         summary='Upload a file of the hand-off, resumable (Upload-Offset, Upload-Length)',
         openapi_extra={'requestBody': {'required': True, 'content': {
             'application/octet-stream': {'schema': {'type': 'string', 'format': 'binary'}}}}},
         responses={**ERRORS, **NOT_FOUND, 409: _problem(
             'Upload-Offset is not where the file stands: resume from the Upload-Offset answered.',
             {'Upload-Offset': {'description': 'The bytes received so far.', 'schema': {'type': 'integer'}}})})
async def put_file(request: Request, handoff_id: str, name: str, who: Caller = Security(caller, scopes=[WRITE]),
                   upload_offset: int = Header(0, alias='Upload-Offset', description='Where this part starts (0 for the first).'),
                   upload_length: int | None = Header(None, alias='Upload-Length', description='The size of the whole file.')) -> Any:
    """The body is the raw bytes of a part (AURA: `cdrs.zip`). Send the parts in order; after a broken connection, a
    PUT with a wrong offset answers 409 with the `Upload-Offset` to resume from. Once `Upload-Length` bytes are in, the
    file is listed in the hand-off (`direction=out`) with its size and SHA-256."""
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

@api.get('/catalog', response_model=Catalog, summary='The workspaces, campaigns and operators the caller may see',
         tags=['Catalog'], responses=ERRORS)
def catalog(who: Caller = Security(caller, scopes=[READ])) -> Any:
    """What a `scope` can name: the workspaces the caller may read, with their campaigns and operator codes."""
    core = _core()
    workspaces = []
    for workspace in core.workspace_registry.list():
        if who.workspaces is not None and workspace.name not in who.workspaces:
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
    # Those on a server of their customer: named here with its address, and served there.
    from src.modules.nodes import registry
    if who.client is not None:
        ids = {item['uid'] for item in customers.workspaces_everywhere(core, who.client, who.username if who.role else '', who.role)}
        elsewhere = [item for item in registry.remote_workspaces(core.repository) if item['uid'] in ids]
    else:
        elsewhere = registry.accessible_remote_workspaces(core.repository, who.username, who.role)
    workspaces += [{'name': item['name'], 'api_url': item['node_url']} for item in elsewhere]
    return {'workspaces': workspaces}


@api.get('/events', response_model=EventPage, summary="The events of the caller's hand-offs after a cursor (polling)",
         tags=['Events'], responses=ERRORS)
def events(who: Caller = Security(caller, scopes=[READ]),
           after: str | None = Query(None, description='The last cursor seen (none: from the first event).'),
           limit: int = Query(100, ge=1, le=500)) -> Any:
    """For tools without a webhook, or to catch up after one was down: every event is here, in order."""
    items, next_cursor = store.list_events(_core().repository, tool=who.tool, after=after, limit=limit,
                                           customers=who.customers, workspaces=who.workspaces)
    return {'items': items, 'next_cursor': next_cursor}


WEBHOOK_DOC = """DT Analyzer POSTs this to the webhook address of the client (Super Admin → Integration API), every 5
seconds while there are events, one request per event, in order.

- **Headers:** `X-DTA-Event` (the event), `X-DTA-Delivery` (the id of the delivery: the same in a repeat, so a
  duplicate is recognised by it; from the server of a customer it is `<node>:<cursor>`, so it is not the `after` of
  GET /events), `X-DTA-Timestamp` (Unix seconds) and `X-DTA-Signature: sha256=<hex>`, the HMAC-SHA256 of
  `<X-DTA-Timestamp>.<raw body>` with the webhook secret of the client.
- **Check:** compare the signature in constant time and refuse a timestamp more than 5 minutes away.
- **Answer:** any 2xx within 10 seconds. Anything else is sent again from the same event, waiting longer each time
  (at most 10 minutes apart) until delivered; GET /events always has them.
- **Then:** read the hand-off with GET /api/v1/integration/handoffs/{id}."""

_RECEIVED = {200: {'description': 'Received (any 2xx, within 10 seconds).'},
             'default': {'description': 'Any other answer, or none within 10 seconds: the event is sent again, at most 10 '
                                        'minutes apart, until delivered.'}}


def _event_header() -> Any:
    return Header(..., alias='X-DTA-Event', description='handoff.created, handoff.updated or handoff.cancelled.')


def _delivery_header() -> Any:
    return Header(..., alias='X-DTA-Delivery', description='The id of the delivery: the same in a repeat. Only to recognise repeats, not '
                                                                   'the `after` of GET /events.')


def _timestamp_header() -> Any:
    return Header(..., alias='X-DTA-Timestamp', description='Unix seconds; refuse one more than 5 minutes away.')


def _signature_header() -> Any:
    return Header(..., alias='X-DTA-Signature', description='sha256=<hex>: the HMAC-SHA256 of "<timestamp>.<raw body>".')


@webhooks.post('handoff.created', summary='A hand-off was opened for the tool', responses=_RECEIVED, status_code=200)
def webhook_handoff_created(body: WebhookEvent, x_dta_event: str = _event_header(), x_dta_delivery: str = _delivery_header(),
                            x_dta_timestamp: str = _timestamp_header(), x_dta_signature: str = _signature_header()) -> None:
    pass


@webhooks.post('handoff.updated', summary='A hand-off of the tool changed (claimed, files, outcome)', responses=_RECEIVED,
               status_code=200)
def webhook_handoff_updated(body: WebhookEvent, x_dta_event: str = _event_header(), x_dta_delivery: str = _delivery_header(),
                            x_dta_timestamp: str = _timestamp_header(), x_dta_signature: str = _signature_header()) -> None:
    pass


@webhooks.post('handoff.cancelled', summary='A hand-off of the tool was cancelled (nobody claimed it in 14 days)',
               responses=_RECEIVED, status_code=200)
def webhook_handoff_cancelled(body: WebhookEvent, x_dta_event: str = _event_header(), x_dta_delivery: str = _delivery_header(),
                              x_dta_timestamp: str = _timestamp_header(), x_dta_signature: str = _signature_header()) -> None:
    pass


for _route in webhooks.routes:
    _route.description = WEBHOOK_DOC

TITLE = 'DT Analyzer Integration API'
VERSION = '1.0.0'
DESCRIPTION = """DT Analyzer is the common platform of the active testing tools (GenBox, ETNA, ATAS, SPECTRE, AURA): it
signs them and their users in, and hands them the work.

- **Where to call:** the sign-in is always of the portal. The hand-offs of a workspace are at the server that has it: this
  one, or the one its `api_url` names in GET /catalog, with the same token. Nothing of a customer passes through another.
- **One resource:** the hand-off (`schema: dta.handoff/v1`), a piece of work for one tool: its queue, claim, files and
  outcome. A `forward` opens the step of the next tool; an `inconclusive` outcome can ask AURA for an ad hoc drive test.
- **Sign-in:** the back end of a tool with OAuth 2.0 client credentials; its users with OpenID Connect (authorization
  code with PKCE), with no password of the tool. Tokens are RS256 JWTs checked with `/oauth/jwks`.
- **Events:** signed webhooks (see Webhooks) or `GET /events`.
- **Rules:** POST takes an `Idempotency-Key` (an upload is resumed with `Upload-Offset`); errors are RFC 9457 problems (`application/problem+json`);
  600 calls a minute per caller (429 + `Retry-After`); v1 only ever gains fields.

The guide of each tool (what it reads, sends and exposes) is the chapter
[Integration with Ericsson Active Test Suite](/documents/view/help/integration-api.md) of the Help of DT Analyzer."""
TAGS = [
    {'name': 'Identity', 'description': 'OAuth 2.0 and OpenID Connect: tokens of the tools and sign-in of their users.'},
    {'name': 'Hand-offs', 'description': 'The work handed to each tool: its queue, claim and outcome.'},
    {'name': 'Files', 'description': 'The files of a hand-off: built by DT Analyzer (in) or uploaded by the tool (out).'},
    {'name': 'Catalog', 'description': 'What a scope can name: workspaces, campaigns and operator codes.'},
    {'name': 'Events', 'description': 'What changed, for tools that poll instead of receiving webhooks.'},
    {'name': 'Webhooks', 'description': 'What DT Analyzer sends to the webhook address of each tool, signed.'},
]
SERVERS = [{'url': '/', 'description': 'The DT Analyzer Portal Server, or the server of a customer'}]


def openapi() -> dict[str, Any]:
    """The contract handed to the owners of the tools: only the routes of this API and its webhooks, with every error
    answer as application/problem+json."""
    from fastapi.openapi.utils import get_openapi
    document = get_openapi(title=TITLE, version=VERSION, description=DESCRIPTION, routes=[*router.routes, *api.routes],
                           webhooks=webhooks.routes, tags=TAGS, servers=SERVERS)
    for section in ('paths', 'webhooks'):
        for operations in document.get(section, {}).values():
            for operation in operations.values():
                for code, answer in operation.get('responses', {}).items():
                    content = answer.get('content', {})
                    schema = content.get('application/json', {}).get('schema', {})
                    if code[:1] in {'4', '5'} and schema.get('$ref', '').endswith('/Problem'):
                        content['application/problem+json'] = content.pop('application/json')
    return document


@api.get('/openapi.json', include_in_schema=False)
def openapi_document() -> dict[str, Any]:
    return openapi()


@api.get('/docs', include_in_schema=False)
def documentation() -> Any:
    from fastapi.openapi.docs import get_swagger_ui_html
    return get_swagger_ui_html(openapi_url='/api/v1/integration/openapi.json', title=TITLE, swagger_favicon_url='/favicon.ico',
                               init_oauth={'usePkceWithAuthorizationCodeGrant': True})


@api.get('/redoc', include_in_schema=False)
def reference() -> Any:
    from fastapi.openapi.docs import get_redoc_html
    return get_redoc_html(openapi_url='/api/v1/integration/openapi.json', title=TITLE, redoc_favicon_url='/favicon.ico',
                          with_google_fonts=False)


def install(app: Any) -> None:
    """Mount the API on the application, with its problems answered as RFC 9457 (its validation errors too; those of
    the other routes of the application keep the answer of FastAPI)."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.exception_handlers import request_validation_exception_handler
    from fastapi.exceptions import RequestValidationError

    @app.exception_handler(ApiError)
    async def _api_problem(request: Request, exc: ApiError) -> Response:
        return problem_response(exc.status, exc.title, exc.detail, str(request.url.path), exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> Response:
        if request.url.path.startswith(api.prefix):
            return problem_response(422, 'Unprocessable Content', 'The request is not valid.', str(request.url.path),
                                    errors=jsonable_encoder(exc.errors()))
        return await request_validation_exception_handler(request, exc)
    app.include_router(router)
    app.include_router(api)


if __name__ == '__main__':
    import sys
    # python -m src.modules.integration.api <file>: write the contract (docs/integration/openapi-v1.json).
    Path(sys.argv[1]).write_text(json.dumps(openapi(), indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
