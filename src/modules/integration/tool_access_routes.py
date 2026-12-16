"""The pages and requests of the access to the tools (ticket #247, see tool_access).

- ``/tools`` (My tools): the tools of the user, each opening where it lives (already signed in, through DT Analyzer),
  those it may ask for, its requests, and for the approvers of a tool the requests waiting for them.
- ``/tools/no-access``: where a tool sends a user who does not have it (see integration.api.authorize), with the form
  to ask for it.
- ``/api/tools``: what those pages show, asking for a tool, withdrawing a request, deciding one.
- ``/api/admin/tool-access``: the tools of every user (Users & Access, administrators), several users at once, the
  catalog and the switch of the access (super-admins).

Every change is an App Event; the approvers are told of a request and the user of the decision by email (when Email
Delivery is set up); a user who loses a tool is signed out of it at once (back-channel logout).
"""
from __future__ import annotations

import html
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

from fastapi import Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from src.modules.integration import customers, store, tool_access


class ToolRequestPayload(BaseModel):
    tool: str
    role: str = ''
    reason: str = ''
    workspace_group_ids: list[int] = Field(default_factory=list)


class DecisionPayload(BaseModel):
    approve: bool
    note: str = ''
    role: str | None = None


class UserToolsPayload(BaseModel):
    tools: dict[str, str] = Field(default_factory=dict)


class BulkPayload(BaseModel):
    usernames: list[str] = Field(default_factory=list)
    tool: str
    role: str = ''
    give: bool = True


class CatalogPayload(BaseModel):
    title: str | None = None
    description: str | None = None
    launch_url: str | None = None
    color: str | None = None
    roles: list[str] | None = None
    approvers: list[str] | None = None


class SettingsPayload(BaseModel):
    enforced: bool


def install(core: Any) -> None:
    app = core.app

    def log(username: str, action: str, details: dict[str, Any]) -> None:
        core.repository.try_add_log(username, action, json.dumps(details, ensure_ascii=False))

    def base_url(request: Request) -> str:
        return str(request.base_url).rstrip('/')

    def launch_address(entry: dict[str, Any]) -> str:
        # DT Analyzer opens its own pages; another tool where its address says (none yet: not opened from here).
        return entry['launch_url'] or ('/documents/view/help' if entry['tool'] == tool_access.DT_ANALYZER else '')

    def overview(user: Any) -> dict[str, Any]:
        """What My tools shows the user."""
        groups = core.access_request_options()['workspace_groups']
        titles_of_groups = {group['id']: group['name'] for group in core.repository.list_workspace_groups()}
        named = lambda item: {**item, 'workspaces': [titles_of_groups[group] for group in item['workspace_groups'] if group in titles_of_groups]}
        mine = tool_access.user_tools(core.repository, user.username, user.role)
        waiting = {item['tool']: item for item in tool_access.requests(core.repository, status=tool_access.PENDING,
                                                                       username=user.username)}
        tools = [{**entry, 'has': entry['tool'] in mine, 'role': mine.get(entry['tool'], ''),
                  'address': launch_address(entry), 'pending': waiting.get(entry['tool'])}
                 for entry in tool_access.catalog(core.repository)]
        # A tool deployed for several customers opens at the address of each: one card per customer the user has it for.
        of_tool: dict[str, list[dict[str, Any]]] = {}
        titles = customers.names(core)
        for client in core.deployments_of_user(user):
            of_tool.setdefault(client['tool'], []).append({'customer': titles.get(client['customer_id'], client['customer_id']),
                                                           'address': client['launch_url']})
        tools = [card for entry in tools for card in (
            [{**entry, **found, 'title': f"{entry['title']} · {found['customer']}"} for found in of_tool[entry['tool']]]
            if entry['has'] and entry['tool'] in of_tool else [entry])]
        approvable = tool_access.approvable_tools(core.repository, user.username, user.role)
        names = core.person_names()
        approvals = [{**named(item), 'name': names.get(item['username'].casefold(), item['username']),
                      'super_admin_only': needs_super_admin(core, item) and user.role != 'super-admin'}
                     for item in tool_access.requests(core.repository, status=tool_access.PENDING, tools=approvable)]
        return {'tools': tools, 'requests': [named(item) for item in tool_access.requests(core.repository, username=user.username, limit=50)],
                # The workspaces the user has, and those it may ask for with a tool (every tool is of a workspace).
                'workspaces': sorted({*(item.name for item in core.accessible_workspaces(user)), *(item['name'] for item in core.remote_workspaces_of(user))}, key=str.casefold),
                'workspace_groups': groups,
                'approvals': approvals, 'approver_of': approvable, 'enforced': tool_access.enforced(core.repository)}

    def page_user(user: Any) -> Any:
        # The header of DT Analyzer (its modules) for those who have it; the others see the page alone.
        return user if tool_access.has_tool(core.repository, user.username, user.role, tool_access.DT_ANALYZER) else None

    @app.get('/tools', response_class=HTMLResponse)
    def tools_page(request: Request, user=Depends(core.current_user)) -> HTMLResponse:
        """My tools: the launcher of the tools of the user."""
        return core.render_template(request, 'tools.html', {
            'user': page_user(user), 'tools_user': user, 'tools_user_name': core.person_name(user.username),
            'overview': overview(user), 'no_access': None, 'next_url': ''})

    @app.get('/tools/no-access', response_class=HTMLResponse)
    def no_access_page(request: Request, tool: str = '', next: str = '', user=Depends(core.current_user)) -> HTMLResponse:
        """Where a tool sends a user who does not have it: the tool named, and the form to ask for it."""
        entry = tool_access.tool(core.repository, tool)
        if entry is None:
            return RedirectResponse('/tools', status_code=303)
        asked = parse_qs(urlsplit(next).query).get('client_id', [''])[0] if next.startswith('/oauth/authorize') else ''
        client = store.get_client(core.repository, asked) if asked else None
        if client is not None and customers.may_enter(core, user.username, user.role, client):
            # (Given since: back to the tool.)
            return RedirectResponse(next, status_code=303)
        if client is not None and tool_access.has_tool(core.repository, user.username, user.role, tool):
            # The tool is theirs, but not that of this customer.
            name = customers.names(core).get(client['customer_id'], '')
            entry = {**entry, 'other_customer': name or 'this customer'}
        return core.render_template(request, 'tools.html', {
            'user': page_user(user), 'tools_user': user, 'tools_user_name': core.person_name(user.username),
            'overview': overview(user), 'no_access': entry, 'next_url': next if next.startswith('/oauth/authorize') else ''})

    @app.get('/api/tools')
    def tools_api(user=Depends(core.current_user)) -> JSONResponse:
        return JSONResponse(overview(user), headers={'Cache-Control': 'no-store'})

    @app.post('/api/tools/requests')
    def ask_for_tool(payload: ToolRequestPayload, request: Request, user=Depends(core.current_user)) -> JSONResponse:
        if tool_access.has_tool(core.repository, user.username, user.role, payload.tool):
            raise HTTPException(status_code=400, detail='You already have this tool.')
        offered = {group['id'] for group in core.access_request_options()['workspace_groups']}
        if not set(payload.workspace_group_ids) <= offered:
            raise HTTPException(status_code=400, detail='Choose workspaces of the list.')
        if payload.tool != tool_access.DT_ANALYZER and not payload.workspace_group_ids and not (
                core.accessible_workspaces(user) or core.remote_workspaces_of(user)):
            raise HTTPException(status_code=400, detail='Choose at least one workspace: the tool opens that of each customer.')
        try:
            asked = tool_access.request_tool(core.repository, user.username, payload.tool, payload.role, payload.reason, payload.workspace_group_ids)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        log(user.username, 'tool_access_requested', {'request': asked['id'], 'tool': asked['tool'], 'role': asked['role'],
                                                     'reason': asked['reason'], 'workspace_groups': asked['workspace_groups']})
        tell_approvers(request, asked)
        return JSONResponse({'request': asked, **overview(user)})

    @app.post('/api/tools/requests/{request_id}/cancel')
    def withdraw_request(request_id: int, user=Depends(core.current_user)) -> JSONResponse:
        try:
            withdrawn = tool_access.cancel(core.repository, request_id, user.username)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        log(user.username, 'tool_access_request_withdrawn', {'request': request_id, 'tool': withdrawn['tool']})
        return JSONResponse(overview(user))

    @app.post('/api/tools/requests/{request_id}/decision')
    def decide_request(request_id: int, payload: DecisionPayload, request: Request, user=Depends(core.current_user)) -> JSONResponse:
        waiting = next((item for item in tool_access.requests(core.repository, status=tool_access.PENDING) if item['id'] == request_id), None)
        if payload.approve and waiting is not None and user.role != 'super-admin' and needs_super_admin(core, waiting):
            raise HTTPException(status_code=403, detail='This user has DT Analyzer, and the request opens other workspaces in it too: a super-admin decides it.')
        try:
            decided = tool_access.decide(core.repository, request_id, payload.approve, user.username, user.role,
                                         payload.note, payload.role)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        log(user.username, 'tool_access_request_decided', {
            'request': request_id, 'user': decided['username'], 'tool': decided['tool'], 'role': decided['role'],
            'decision': decided['status'], 'note': payload.note})
        row = next((item for item in core.repository.list_users()
                    if str(item['username']).casefold() == decided['username'].casefold()), None)
        if decided['status'] == tool_access.APPROVED and row is not None and (added := missing_groups(core, decided)):
            core.repository.set_user_workspace_groups(int(row['id']), sorted(groups_of(core, int(row['id'])) | added))
            log(user.username, 'workspaces_given_by_tool_approval', {'user': str(row['username']), 'tool': decided['tool'], 'workspace_groups': sorted(added)})
        if decided['status'] == tool_access.APPROVED and row is not None and not row['active'] and row['access_requested_at'] \
                and tool_access.DT_ANALYZER not in tool_access.granted_tools(core.repository, str(row['username'])):
            # A new account asked from the sign-in page for this tool: granting it lets the user in (to its tools only). One
            # that asked for DT Analyzer too waits for the administrator.
            core.repository.update_user(int(row['id']), str(row['username']), str(row['role']), True)
            log(user.username, 'user_activated_by_tool_approval', {'user': str(row['username']), 'tool': decided['tool']})
        tell_requester(request, decided, user.username, payload.note)
        return JSONResponse(overview(user))

    # -- administration ------------------------------------------------------------------------------------------------

    @app.get('/api/admin/tool-access')
    def tool_access_admin(user=Depends(core.admin_user)) -> JSONResponse:
        return JSONResponse({'catalog': tool_access.catalog(core.repository), 'access': tool_access.access_of_users(core.repository),
                             'enforced': tool_access.enforced(core.repository),
                             'pending': tool_access.requests(core.repository, status=tool_access.PENDING)},
                            headers={'Cache-Control': 'no-store'})

    @app.put('/api/admin/tool-access/users/{username}')
    def set_tools_of_user(username: str, payload: UserToolsPayload, request: Request, user=Depends(core.admin_user)) -> JSONResponse:
        record = core.repository.get_user(username)
        if record is None:
            raise HTTPException(status_code=404, detail='Unknown user.')
        changed = tool_access.set_user_tools(core.repository, record.username, payload.tools, user.username)
        if changed:
            log(user.username, 'tool_access_changed', {'user': record.username, 'changed': changed})
            sign_out_of_lost(request, record.username, {name for name, (_before, after) in changed.items() if after is None})
        return JSONResponse({'user': record.username, 'tools': tool_access.granted_tools(core.repository, record.username),
                             'changed': changed})

    @app.post('/api/admin/tool-access/bulk')
    def bulk_tools(payload: BulkPayload, request: Request, user=Depends(core.admin_user)) -> JSONResponse:
        if tool_access.tool(core.repository, payload.tool) is None:
            raise HTTPException(status_code=404, detail='Unknown tool.')
        known = {row.username.casefold(): row.username for row in (core.repository.get_user(name) for name in payload.usernames) if row}
        changes = tool_access.bulk(core.repository, known.values(), payload.tool, payload.role, payload.give, user.username)
        if changes:
            log(user.username, 'tool_access_bulk_changed', {'tool': payload.tool, 'role': payload.role, 'give': payload.give,
                                                            'users': sorted(changes)})
            if not payload.give:
                for username in changes:
                    sign_out_of_lost(request, username, {payload.tool})
        return JSONResponse({'changed': changes, 'access': tool_access.access_of_users(core.repository)})

    @app.put('/api/admin/tool-access/catalog/{tool}')
    def change_tool(tool: str, payload: CatalogPayload, user=Depends(core.super_admin_user)) -> JSONResponse:
        try:
            changed = tool_access.update_tool(core.repository, tool, by=user.username, **payload.model_dump())
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if changed:
            log(user.username, 'tool_catalog_changed', {'tool': tool, 'changed': changed})
        return JSONResponse({'tool': tool_access.tool(core.repository, tool), 'changed': changed})

    @app.post('/api/admin/tool-access/catalog/{tool}/logo')
    async def change_tool_logo(tool: str, logo: UploadFile | None = File(None), remove: str = Form(''),
                               user=Depends(core.super_admin_user)) -> JSONResponse:
        """Upload, change or remove the logo of a tool (Integration API → Tools)."""
        try:
            if remove:
                kept = ''
            elif logo is None or not logo.filename:
                raise ValueError('Choose the image of the logo.')
            else:
                kept = tool_access.logo_data_url(await logo.read(tool_access.LOGO_MAX_BYTES + 1))
            changed = tool_access.set_logo(core.repository, tool, kept, user.username)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if changed:
            log(user.username, 'tool_logo_changed', {'tool': tool, 'logo': 'removed'} if remove else {
                'tool': tool, 'file': logo.filename, 'type': kept.split(';', 1)[0][5:], 'kilobytes': round(len(kept) * 3 / 4 / 1024, 1)})
        return JSONResponse({'tool': tool_access.tool(core.repository, tool), 'changed': changed})

    @app.get('/tools/logos/{tool}')
    def tool_logo(tool: str) -> Response:
        """The logo of a tool, for everyone, the sign-in page included: kept by browsers until it changes (its address
        carries its version); an SVG never runs anything (sandboxed)."""
        found = tool_access.tool_logo(core.repository, tool)
        if found is None:
            raise HTTPException(status_code=404, detail='This tool has no logo.')
        return Response(content=found[1], media_type=found[0], headers={
            'Cache-Control': 'public, max-age=31536000, immutable', 'X-Content-Type-Options': 'nosniff',
            'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"})

    @app.put('/api/admin/tool-access/settings')
    def tool_access_settings(payload: SettingsPayload, user=Depends(core.super_admin_user)) -> JSONResponse:
        before = tool_access.enforced(core.repository)
        tool_access.set_enforced(core.repository, payload.enforced)
        if before != payload.enforced:
            log(user.username, 'tool_access_enforced_changed', {'enforced': [before, payload.enforced]})
        return JSONResponse({'enforced': payload.enforced})

    # -- emails and sign-outs ----------------------------------------------------------------------------------------

    def tell_approvers(request: Request, asked: dict[str, Any]) -> None:
        notify_approvers(core, base_url(request), asked)

    def tell_requester(request: Request, decided: dict[str, Any], by: str, note: str) -> None:
        from src.modules.core import notifications
        record = core.repository.get_user(decided['username'])
        if record is None or not record.email:
            return
        entry = tool_access.tool(core.repository, decided['tool']) or {'title': decided['tool']}
        granted = decided['status'] == tool_access.APPROVED
        verb = 'granted' if granted else 'refused'
        title = f"Access to {entry['title']} {verb}"
        role = f" (role {html.escape(decided['role'])})" if granted and decided['role'] else ''
        greeting = html.escape(getattr(record, 'first_name', '') or record.username)
        body = notifications.email_page(core.__app_name__, title, [
            f'<p>Hello {greeting},</p>',
            f"<p>{html.escape(core.person_name(by))} has {verb} your access to <strong>{html.escape(entry['title'])}</strong>{role}.</p>",
            *([notifications.callout('Note', html.escape(note))] if note else []),
        ], link=('Open My tools', f'{base_url(request)}/tools'))
        notifications.deliver(core.repository, kind='tool_access_decision', recipients=[record.email], subject=title,
                              html_body=body, actor=by, switch='notify_access_requests',
                              details={'tool': decided['tool'], 'user': decided['username'], 'decision': decided['status']})

    def sign_out_of_lost(request: Request, username: str, tools: set[str]) -> None:
        if not tools:
            return
        from src.modules.integration import backchannel
        backchannel.notify_in_background(core.repository, core.application_config_dir, base_url(request), username,
                                         'tool_access_removed', lambda actor, action, details: log(actor, action, details), tools)


def groups_of(core: Any, user_id: int) -> set[int]:
    """The Workspace Groups of a user."""
    return {int(group['id']) for group in core.repository.list_workspace_groups() if user_id in group['member_ids']}


def missing_groups(core: Any, asked: dict[str, Any]) -> set[int]:
    """The Workspace Groups of a request its user does not have yet (those that still exist)."""
    if not asked['workspace_groups']:
        return set()
    row = next((item for item in core.repository.list_users() if str(item['username']).casefold() == asked['username'].casefold()), None)
    known = {int(group['id']) for group in core.repository.list_workspace_groups()}
    return (set(asked['workspace_groups']) & known) - groups_of(core, int(row['id'])) if row is not None else set()


def needs_super_admin(core: Any, asked: dict[str, Any]) -> bool:
    """Whether a request opens more than its tool: new workspaces for a user of DT Analyzer, who would open them there too. Not
    for the approvers of a tool to decide."""
    record = core.repository.get_user(asked['username'])
    return bool(record and tool_access.has_tool(core.repository, record.username, record.role, tool_access.DT_ANALYZER) and missing_groups(core, asked))


def notify_approvers(core: Any, base: str, asked: dict[str, Any]) -> None:
    """Email the approvers of the tool of a request (when Email Delivery is set up): who asks, the role and why."""
    from src.modules.core import notifications
    entry = tool_access.tool(core.repository, asked['tool']) or {'title': asked['tool']}
    addresses = [record.email for record in (core.repository.get_user(name) for name in tool_access.approvers(core.repository, asked['tool']))
                 if record and record.active and record.email]
    if not addresses:
        return
    requester = core.repository.get_user(asked['username'])
    name = core.person_name(asked['username'])
    body = notifications.email_page(core.__app_name__, f"Access to {entry['title']} requested", [
        f"<p><strong>{html.escape(name)}</strong> ({html.escape(asked['username'])}) asks for access to "
        f"<strong>{html.escape(entry['title'])}</strong>. As one of its approvers, please grant or refuse it.</p>",
        notifications.details_table([('Tool', html.escape(entry['title'])), ('Role', html.escape(asked['role'] or '—')),
                                     ('Workspaces', html.escape(', '.join(group['name'] for group in core.repository.list_workspace_groups()
                                                                          if int(group['id']) in asked['workspace_groups']) or 'Those the user has')),
                                     ('Reason', html.escape(asked['reason'] or '—'))], title='Request'),
    ], link=('Open My tools', f'{base}/tools'))
    notifications.deliver(core.repository, kind='tool_access_request', recipients=addresses,
                          subject=f"Access to {entry['title']} requested: {asked['username']}", html_body=body,
                          reply_to=(requester.email or '') if requester else '', actor=asked['username'],
                          switch='notify_access_requests', details={'tool': asked['tool'], 'request': asked['id']})
