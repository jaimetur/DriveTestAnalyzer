"""The pages and calls of the portal and of its nodes (see the package)."""
from __future__ import annotations

import base64
import json
import logging
from typing import Any
from urllib.parse import urlencode

from fastapi import Body, Depends, Form, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from src.modules.nodes import agent, moves, registry

LOGGER = logging.getLogger(__name__)
# What the browser keeps while its user signs in to a node through the portal.
SIGN_IN_COOKIE = 'dta_node_sign_in'
PANEL = '/super-admin#nodes'


def node_summary(node: dict[str, Any]) -> dict[str, Any]:
    """A node as Super Admin shows it."""
    return {key: node[key] for key in ('node_id', 'name', 'url', 'active', 'status', 'version', 'last_seen_at', 'seconds_since_seen',
                                       'client_id', 'state', 'created_by', 'created_at')} | {'workspaces': node.get('workspaces') or []}


def install(core: Any) -> None:
    app, log = core.app, core.repository.try_add_log

    def portal_only() -> None:
        if agent.is_node():
            raise HTTPException(404, 'This server is a node: its portal keeps the list of the nodes.')

    # --- the portal: calls of the nodes -------------------------------------------------------------------------------
    def calling_node(authorization: str = Header('')) -> dict[str, Any]:
        """The node that calls, by its credentials."""
        from src.modules.integration import store
        portal_only()
        try:
            client_id, secret = base64.b64decode(authorization.split(None, 1)[1]).decode('utf-8').split(':', 1)
        except (IndexError, ValueError):
            raise HTTPException(401, 'The node says no credentials.') from None
        client = store.check_client(core.repository, client_id, secret)
        node = registry.get_node(core.repository, client_id=client_id) if client else None
        if node is None or not node['active']:
            raise HTTPException(401, 'This node is not registered, or is off.')
        return node

    @app.post('/api/nodes/v1/heartbeat', include_in_schema=False)
    def node_heartbeat(message: dict[str, Any] = Body(...), node: dict[str, Any] = Depends(calling_node)) -> JSONResponse:
        try:
            answer = registry.heartbeat(core.repository, node, message, core.application_config_dir)
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, 'The call of the node is not valid.') from exc
        if node['status'] in ('waiting', 'offline'):
            log('system', 'deployment_node_online', json.dumps({'node': node['name'], 'was': node['status'],
                                                                'version': str(message.get('version') or '')[:40]}))
        return JSONResponse(answer)

    # --- the portal: a workspace moved from or to a node (see moves) ------------------------------------------------------
    def move_of(move_id: str, node: dict[str, Any], side: str) -> dict[str, Any]:
        move = moves.get_move(core.repository, move_id)
        if move is None or move[side] != node['node_id']:
            raise HTTPException(404, 'No such move for this node.')
        return move

    @app.put('/api/nodes/v1/moves/{move_id}/package', include_in_schema=False)
    async def move_upload(move_id: str, request: Request, node: dict[str, Any] = Depends(calling_node)) -> dict[str, Any]:
        move = move_of(move_id, node, 'source')
        if move['status'] not in ('queued', 'packing'):
            raise HTTPException(409, 'The move takes no package now.')
        path = moves.package_path(core.export_package_dir(), move_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix('.partial')
        with partial.open('wb') as output:
            async for chunk in request.stream():
                output.write(chunk)
        partial.replace(path)
        return {'size_bytes': path.stat().st_size}

    @app.get('/api/nodes/v1/moves/{move_id}/package', include_in_schema=False)
    def move_download(move_id: str, node: dict[str, Any] = Depends(calling_node)) -> Response:
        from fastapi.responses import FileResponse
        move = move_of(move_id, node, 'target')
        path = moves.package_path(core.export_package_dir(), move_id)
        if move['status'] not in ('ready', 'receiving') or not path.is_file():
            raise HTTPException(409, 'The move has no package to give now.')
        return FileResponse(path, media_type='application/zip')

    @app.post('/api/nodes/v1/moves/{move_id}/{step}', include_in_schema=False)
    def move_step(move_id: str, step: str, payload: dict[str, Any] = Body(default={}), node: dict[str, Any] = Depends(calling_node)) -> dict[str, Any]:
        if step == 'failed':
            move = moves.get_move(core.repository, move_id) or {}
            if node['node_id'] not in (move.get('source'), move.get('target')):
                raise HTTPException(404, 'No such move for this node.')
        else:
            move = move_of(move_id, node, 'target' if step in ('receiving', 'received') else 'source')
        if step == 'told':
            moves.update(core.repository, move_id, source_told=1)
            return {'ok': True}
        if move['status'] not in moves.OPEN:
            raise HTTPException(409, 'The move has ended.')
        if step in ('packing', 'receiving'):
            moves.update(core.repository, move_id, status=step)
        elif step == 'packed':
            path = moves.package_path(core.export_package_dir(), move_id)
            if not path.is_file() or moves.sha256_of(path) != payload.get('sha256'):
                raise HTTPException(409, 'The package did not arrive whole: send it again.')
            moves.packed(core, move, payload)
        elif step == 'received':
            return {'whole': not moves.received(core, move, payload)}
        elif step == 'failed':
            moves.fail(core, move, str(payload.get('error') or 'The node could not do its step.'))
        else:
            raise HTTPException(404)
        return {'ok': True}

    @app.post('/api/super-admin/moves')
    def moves_create(payload: dict[str, Any] = Body(...), user: Any = Depends(core.super_admin_user)) -> dict[str, Any]:
        portal_only()
        uid, target = str(payload.get('uid') or ''), str(payload.get('target') or '')
        local = next((item for item in core.workspace_registry.list() if item.uid == uid), None)
        remote = next((item for item in registry.remote_workspaces(core.repository) if item['uid'] == uid), None)
        if local is None and remote is None:
            raise HTTPException(404, 'The workspace is on no server of this portal.')
        if local is not None and len(core.workspace_registry.list()) < 2:
            raise HTTPException(400, 'It is the only workspace of this server, which needs one: create another first.')
        try:
            move = moves.create(core.repository, uid=uid, name=local.name if local else remote['name'], target=target,
                                source=moves.PORTAL if local else remote['node_id'], created_by=user.username)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log(user.username, 'workspace_move_asked', json.dumps({key: move[key] for key in ('name', 'source', 'target')}))
        moves.advance(core, move['id'])
        return {'move': move}

    @app.delete('/api/super-admin/moves/copies/{uid}')
    def moves_delete_copy(uid: str, user: Any = Depends(core.super_admin_user)) -> dict[str, Any]:
        """Delete the closed copy a moved workspace left on this server."""
        removed = core.remove_moved_copy(uid)
        if removed is None:
            raise HTTPException(404, 'This server keeps no copy of that workspace.')
        log(user.username, 'workspace_moved_copy_deleted', json.dumps({'workspace': removed.name}))
        return {'removed': removed.name}

    # --- the portal: the users go to the node of a workspace --------------------------------------------------------------
    @app.get('/nodes/open/{uid}')
    def open_remote_workspace(uid: str, user: Any = Depends(core.current_user)) -> Response:
        """A workspace of a node chosen in the portal: the browser goes to that node, which signs the user in through the
        portal (without asking anything: the user is signed in here)."""
        portal_only()
        workspace = next((item for item in registry.accessible_remote_workspaces(core.repository, user.username, user.role)
                          if item['uid'] == uid), None)
        if workspace is None:
            log(user.username, 'deployment_node_workspace_refused', json.dumps({'workspace': uid}))
            raise HTTPException(404, 'The workspace is not on any server, or you have no access to it.')
        log(user.username, 'deployment_node_workspace_opened', json.dumps(
            {'workspace': workspace['name'], 'node': workspace['node_name'], 'status': workspace['status']}))
        return RedirectResponse(f"{workspace['node_url']}/node/open?{urlencode({'workspace': uid})}", status_code=303)

    # --- the portal: Super Admin → Workspace / Customer Servers -----------------------------------------------------------------------------------
    @app.get('/api/super-admin/nodes')
    def nodes_list(user: Any = Depends(core.super_admin_user)) -> dict[str, Any]:
        return {'node': agent.status() if agent.is_node() else None,
                'moves': [] if agent.is_node() else moves.list_moves(core.repository),
                'here': [] if agent.is_node() else [{'uid': item.uid, 'name': item.name} for item in core.workspace_registry.list()],
                'copies': [{'uid': item.uid, 'name': item.name} for item in core.workspace_registry.list_away() if item.status == 'moved'],
                'nodes': [] if agent.is_node() else [node_summary(node) for node in registry.list_nodes(core.repository)]}

    def changed(user: Any, action: str, node: dict[str, Any], **details: Any) -> dict[str, Any]:
        registry.forget_accounts()
        log(user.username, action, json.dumps({'node': node.get('name'), 'url': node.get('url'), **details}))
        return node_summary(node)

    @app.post('/api/super-admin/nodes')
    def nodes_create(payload: dict[str, Any] = Body(...), user: Any = Depends(core.super_admin_user)) -> dict[str, Any]:
        portal_only()
        try:
            node, secret = registry.create_node(core.repository, core.application_config_dir, name=str(payload.get('name') or ''),
                                                url=str(payload.get('url') or ''), created_by=user.username)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {'node': changed(user, 'deployment_node_registered', node), 'secret': secret}

    @app.put('/api/super-admin/nodes/{node_id}')
    def nodes_update(node_id: str, payload: dict[str, Any] = Body(...), user: Any = Depends(core.super_admin_user)) -> dict[str, Any]:
        portal_only()
        before = registry.get_node(core.repository, node_id=node_id)
        try:
            node = registry.update_node(core.repository, node_id, name=payload.get('name'), url=payload.get('url'),
                                        active=payload.get('active') if isinstance(payload.get('active'), bool) else None)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if node is None or before is None:
            raise HTTPException(404, 'The node is no longer registered.')
        return {'node': changed(user, 'deployment_node_changed', node,
                                changes={key: [before[key], node[key]] for key in ('name', 'url', 'active') if before[key] != node[key]})}

    @app.post('/api/super-admin/nodes/{node_id}/secret')
    def nodes_secret(node_id: str, user: Any = Depends(core.super_admin_user)) -> dict[str, Any]:
        portal_only()
        try:
            secret = registry.new_secret(core.repository, node_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {'node': changed(user, 'deployment_node_secret_renewed', registry.get_node(core.repository, node_id=node_id) or {}),
                'secret': secret}

    @app.delete('/api/super-admin/nodes/{node_id}')
    def nodes_delete(node_id: str, user: Any = Depends(core.super_admin_user)) -> dict[str, Any]:
        portal_only()
        node = registry.delete_node(core.repository, node_id)
        if node is None:
            raise HTTPException(404, 'The node is no longer registered.')
        changed(user, 'deployment_node_removed', node)
        return {'removed': node_id}

    # --- a node: its users sign in through the portal ------------------------------------------------------------------------
    def callback_url(request: Request) -> str:
        return f"{str(request.base_url).rstrip('/')}/node/callback"

    def refused(message: str, status: int = 403) -> Response:
        from html import escape
        return Response(
            '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>DT Analyzer</title>'
            '<body style="font:16px/1.5 system-ui;margin:15vh auto;max-width:30rem;padding:0 1.2rem;color:#16323f">'
            f'<h1 style="font-size:1.25rem">You could not be signed in</h1><p>{escape(message)}</p>'
            f'<p><a href="/node/sign-in">Try again</a> · <a href="{escape(agent.portal_url())}/">Go to the DT Analyzer Portal Server</a></p>',
            status_code=status, media_type='text/html')

    @app.get('/node/sign-in', include_in_schema=False)
    def node_sign_in(request: Request, next_url: str = Query('', alias='next')) -> Response:
        if not agent.is_node():
            return RedirectResponse('/login', status_code=303)
        if request.headers.get('sec-fetch-mode', 'navigate') != 'navigate':
            # What an open page asks on its own once its session ended: only a user opening a page goes to the portal.
            raise HTTPException(401, 'The session ended: sign in again.')
        address, ticket = agent.begin_sign_in(callback_url(request), core.safe_next_url(next_url) or '')
        response = RedirectResponse(address, status_code=303)
        response.set_cookie(SIGN_IN_COOKIE, ticket, max_age=agent.SIGN_IN_SECONDS, httponly=True, samesite='lax',
                            secure=request.url.scheme == 'https', path='/node')
        return response

    @app.get('/node/callback', include_in_schema=False)
    def node_callback(request: Request, code: str = Query(''), state: str = Query(''), error: str = Query('')) -> Response:
        if not agent.is_node():
            raise HTTPException(404)
        if error or not code:
            return refused('The portal says you have no access to this server. Ask for it in the portal.')
        try:
            claims, next_url = agent.finish_sign_in(request.cookies.get(SIGN_IN_COOKIE) or '', code, state, callback_url(request))
        except agent.PortalUnavailable as exc:
            LOGGER.warning('A sign-in through the portal failed: %s', exc)
            return refused('The portal is not answering. Try again in a moment.', 503)
        except ValueError as exc:
            return refused(str(exc), 400)
        username = str(claims.get('sub') or '')
        record = core.repository.get_user(username)
        if record is None or not record.active:
            # (Given access a moment ago: the node asks the portal now instead of at its next call.)
            try:
                core.call_portal_now()
                record = core.repository.get_user(username)
            except Exception:  # noqa: BLE001 - refused below
                LOGGER.exception('The accounts could not be asked to the portal.')
        if record is None or not record.active:
            log('system', 'login', json.dumps({'success': False, 'result': 'failed', 'reason': 'no_access_to_this_node', 'username': username}))
            return refused('You have no access to any workspace of this server. Ask for it in the portal.')
        user = core.SessionUser(username=record.username, role=record.role)
        response = RedirectResponse(core.safe_next_url(next_url) or '/workspace', status_code=303)
        core.create_session(response, user, secure=request.url.scheme == 'https')
        core.repository.record_user_login(user.username)
        core.count_feedback_sign_in(user.username, user.role)
        response.delete_cookie(SIGN_IN_COOKIE, path='/node')
        log(record.username, 'login', json.dumps({'success': True, 'through': 'portal'}))
        return response

    @app.get('/node/open', include_in_schema=False)
    def node_open(request: Request, workspace: str = Query('')) -> Response:
        """Where the portal sends a user who chose a workspace of this node: signed in first when needed, then in it."""
        if not agent.is_node():
            raise HTTPException(404)
        user = core.session_user(request.cookies.get(core.SESSION_COOKIE))
        if user is None:
            return RedirectResponse(f"/node/sign-in?{urlencode({'next': f'/node/open?' + urlencode({'workspace': workspace})})}", status_code=303)
        found = next((item for item in core.accessible_workspaces(user) if item.uid == workspace), None)
        if found is None:
            return refused('The workspace is no longer on this server, or you have no access to it.', 404)
        core.activate_workspace(found.id, user=user.username)
        return RedirectResponse('/workspace', status_code=303)
