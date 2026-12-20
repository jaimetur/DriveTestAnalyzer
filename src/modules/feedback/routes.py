"""The calls of the feedback of the users: the question each is asked, and User Feedback in Super Admin."""
from __future__ import annotations

import html
import json
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src.modules.core import notifications, request_metrics
from src.modules.feedback import user_feedback as feedback
from src.modules.integration import tool_access


class FeedbackPayload(BaseModel):
    scores: dict[str, int | None] = Field(default_factory=dict)
    reasons: dict[str, str] = Field(default_factory=dict)
    comment: str = ''


class SettingsPayload(BaseModel):
    enabled: bool
    days: int
    sign_ins: int


class RequestPayload(BaseModel):
    audience: str = 'all'
    usernames: list[str] = Field(default_factory=list)
    group_ids: list[int] = Field(default_factory=list)
    # (For the users with enough use of the tool; those of the automatic question when not given.)
    days: int | None = None
    sign_ins: int | None = None


class LaterPayload(BaseModel):
    hours: int = feedback.LATER_HOURS[-1]


class DiscardPayload(BaseModel):
    never_again: bool = False


class AskAgainPayload(BaseModel):
    username: str


class HandledPayload(BaseModel):
    handled: bool = True


class ReplyPayload(BaseModel):
    body: str = ''
    handled: bool = False


class AnswerPayload(BaseModel):
    body: str = ''


class ReadPayload(BaseModel):
    replies: list[int] = Field(default_factory=list)


def install(core: Any) -> None:
    app = core.app

    def log(username: str, action: str, details: dict[str, Any]) -> None:
        core.repository.try_add_log(username, action, json.dumps(details, ensure_ascii=False))

    def asked_users() -> dict[str, dict[str, Any]]:
        """The users who can be asked, by lower-case username: the active ones with DT Analyzer who have used
        it since they have their account, without the shared accounts nor who discarded every question."""
        left_out = feedback.SHARED_ACCOUNTS | feedback.not_used_yet(core.repository) | set(feedback.never_asked(core.repository))
        return {str(row['username']).casefold(): row for row in core.repository.list_users()
                if row['active'] and str(row['username']).casefold() not in left_out and row['last_login_at']
                and tool_access.DT_ANALYZER in tool_access.checked_tools(core.repository, str(row['username']), str(row['role']))}

    # -- every user ---------------------------------------------------------------------------------------------------------
    @app.get('/api/feedback/due')
    def feedback_due(user=Depends(core.current_user)) -> JSONResponse:
        """Whether the user is asked for its feedback now, with the areas to score, and the replies it has not read."""
        shared = user.username.casefold() in feedback.SHARED_ACCOUNTS
        asked = '' if shared else feedback.due(core.repository, user.username)
        replies = [] if shared else [{**item, 'from': core.person_name(item['created_by']), 'own': item['about'].casefold() == user.username.casefold(),
                                           'about': core.person_name(item['about'])} for item in feedback.unread_replies(core.repository, user.username)]
        return JSONResponse({'due': asked, 'replies': replies, **({
            'areas': [{'key': key, 'title': title, 'hint': hint} for key, (title, hint) in feedback.AREAS.items()],
            'low_score': feedback.LOW_SCORE, 'later_hours': feedback.LATER_HOURS, 'version': core.__version__} if asked else {})}, headers={'Cache-Control': 'no-store'})

    def send_message(sent: dict[str, Any], by: str, request: Request) -> tuple[bool, bool]:
        """Email a reply, or what a user answers to it, to its reader: whether it was sent, and whether the reader has an address."""
        addresses = core.repository.user_emails([sent['to'], by])
        address = addresses.get(sent['to'].casefold(), '')
        subject, body = message_email(sent, core.person_name(by), core.email_base_url(request))
        emailed = bool(address) and notifications.deliver(
            core.repository, kind='feedback_reply', recipients=[address], subject=subject, html_body=body, actor=by, background=False,
            reply_to=addresses.get(by.casefold(), ''), details={'feedback': sent['feedback']['id'], 'reply': sent['id']})
        if emailed:
            feedback.reply_emailed(core.repository, sent['id'])
        return emailed, bool(address)

    def message_email(sent: dict[str, Any], by: str, base_url: str) -> tuple[str, str]:
        """The subject and body of the email of a reply, with what its reader wrote before."""
        def lines(text: str) -> str:
            return '<br>'.join(html.escape(line) for line in text.splitlines())

        found, quote = sent['feedback'], sent['quote']
        own = str(found['username']).casefold() == sent['to'].casefold()
        said = [] if quote else feedback.said(found)
        parts = [f'<p><strong>{html.escape(by)}</strong> ' + (f'replied to the feedback you sent on {found["created_at"][:10]}.</p>' if own else
                                                             f'answered your reply to the feedback of {html.escape(core.person_name(found["username"]))}.</p>'),
                 notifications.text_block(sent['body'], base_url=base_url),
                 *(['<p style="color:#6b7280">What you wrote:</p>', notifications.text_block(quote['body'], base_url=base_url)] if quote else []),
                 *([notifications.callout('What you wrote', '<br>'.join((f'<strong>{html.escape(title)}:</strong> ' if title else '') + lines(text) for title, text in said),
                                          colour='#6b7280', background='#f5f6f8')] if said else []),
                 f'<p>You can answer in the dialog {html.escape(core.__app_name__)} shows you, or answer this email.</p>']
        link = (f'Open {core.__app_name__}', base_url) if own else ('Open User Feedback', f'{base_url}/super-admin#user-feedback')
        subject = 'Reply to your feedback' if own else f'Feedback: {by} answered your reply'
        return subject, notifications.email_page(core.__app_name__, subject, parts, link=link)

    @app.post('/api/feedback/replies/{reply_id}/answer')
    def feedback_reply_answer(reply_id: int, payload: AnswerPayload, request: Request, user=Depends(core.current_user)) -> JSONResponse:
        """Answer a reply from its dialog: who wrote it gets the answer by email and in the same dialog."""
        try:
            sent = feedback.answer(core.repository, reply_id, user.username, payload.body)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        emailed, _has_email = send_message(sent, user.username, request)
        log(user.username, 'feedback_reply_answered', {'feedback': sent['feedback'].get('id'), 'reply': reply_id, 'answer': sent['id'], 'username': sent['to'],
                                                       'emailed': emailed})
        return JSONResponse({'ok': True})

    @app.post('/api/feedback/replies/read')
    def feedback_replies_read(payload: ReadPayload, user=Depends(core.current_user)) -> JSONResponse:
        read = feedback.read_replies(core.repository, user.username, payload.replies)
        if read:
            log(user.username, 'feedback_reply_read', {'replies': read})
        return JSONResponse({'ok': True})

    @app.post('/api/feedback/shown')
    def feedback_shown(user=Depends(core.current_user)) -> JSONResponse:
        feedback.shown(core.repository, user.username)
        return JSONResponse({'ok': True})

    @app.post('/api/feedback/later')
    def feedback_later(payload: LaterPayload, user=Depends(core.current_user)) -> JSONResponse:
        try:
            until = feedback.later(core.repository, user.username, payload.hours)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log(user.username, 'feedback_left_for_later', {'hours': payload.hours, 'until': until})
        return JSONResponse({'until': until})

    @app.post('/api/feedback/discard')
    def feedback_discard(payload: DiscardPayload, user=Depends(core.current_user)) -> JSONResponse:
        request_id = feedback.discard(core.repository, user.username, payload.never_again, core.__version__)
        log(user.username, 'feedback_turned_off' if payload.never_again else 'feedback_discarded', {'request': request_id})
        return JSONResponse({'ok': True})

    @app.post('/api/feedback')
    def feedback_send(payload: FeedbackPayload, user=Depends(core.current_user)) -> JSONResponse:
        workspace = core.current_workspace()
        try:
            sent = feedback.send(core.repository, user.username, scores=payload.scores, reasons=payload.reasons, comment=payload.comment,
                                 app_version=core.__version__, workspace=workspace.name if workspace else '', role=user.role)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log(user.username, 'feedback_sent', {'feedback': sent['id'], 'origin': sent['origin'], 'scores': sent['scores'], 'comment': bool(sent['comment'])})
        return JSONResponse({'ok': True})

    # -- Super Admin → User Feedback --------------------------------------------------------------------------------------------
    def overview() -> dict[str, Any]:
        names = {username.casefold(): name for username, name in core.person_names().items()}
        users = asked_users()
        waiting = {name: item for name, item in feedback.waiting(core.repository).items() if name in users}
        use = feedback.use_of_users(core.repository)
        ids = {int(row['id']) for row in users.values()}
        groups = [{'id': int(group['id']), 'name': group['name'], 'users': len(ids.intersection(map(int, group['member_ids'])))}
                  for group in core.repository.list_workspace_groups()]
        measured = request_metrics.summary(15)
        replies = feedback.replies(core.repository)
        times = {name: '–' if measured.get(f'{name}_ms') is None else f"{measured[f'{name}_ms'] / 1000:.1f} s" for name in ('p95', 'p99')}
        return {'settings': feedback.settings(core.repository), 'measured': times, 'version': core.__version__, 'low_score': feedback.LOW_SCORE,
                'areas': [{'key': key, 'title': title, 'hint': hint} for key, (title, hint) in feedback.AREAS.items()],
                'answers': [{**item, 'name': names.get(item['username'].casefold(), item['username']),
                             'replies': [{**reply, 'from_user': reply['created_by'].casefold() == item['username'].casefold(), 'created_by': names.get(reply['created_by'].casefold(), reply['created_by'])}
                                         for reply in replies.get(int(item['id']), [])]} for item in feedback.answers(core.repository)],
                'requests': [{**item, 'created_by': names.get(item['created_by'].casefold(), item['created_by'])}
                             for item in feedback.requests(core.repository)], 'waiting': len(waiting), 'later': sum(1 for item in waiting.values() if item['later']),
                'users': sorted(({'username': str(row['username']), 'name': names.get(name, str(row['username'])),
                                   **use.get(name, {'days': -1, 'sign_ins': 0})} for name, row in users.items()),
                                key=lambda item: item['name'].casefold()), 'groups': groups,
                'never_asked': [{'username': name, 'name': names.get(name, name), 'since': since}
                                for name, since in sorted(feedback.never_asked(core.repository).items())]}

    @app.get('/api/super-admin/feedback')
    def feedback_overview(user=Depends(core.super_admin_user)) -> JSONResponse:
        return JSONResponse(overview(), headers={'Cache-Control': 'no-store'})

    @app.put('/api/super-admin/feedback/settings')
    def feedback_settings(payload: SettingsPayload, user=Depends(core.super_admin_user)) -> JSONResponse:
        try:
            changed = feedback.save_settings(core.repository, enabled=payload.enabled, days=payload.days, sign_ins=payload.sign_ins)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if changed:
            log(user.username, 'feedback_settings_changed', {'changes': changed})
        return JSONResponse(overview())

    @app.post('/api/super-admin/feedback/requests')
    def feedback_request(payload: RequestPayload, user=Depends(core.super_admin_user)) -> JSONResponse:
        active = asked_users()
        if payload.audience == 'all':
            chosen, audience = [str(row['username']) for row in active.values()], 'All users'
        elif payload.audience == 'experienced':
            config = feedback.settings(core.repository)
            days = config['days'] if payload.days is None else payload.days
            sign_ins = config['sign_ins'] if payload.sign_ins is None else payload.sign_ins
            try:
                known = feedback.experienced(core.repository, days, sign_ins)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            chosen = [str(row['username']) for name, row in active.items() if name in known]
            audience = f'Users for {days} days or with {sign_ins} sign-ins'
        elif payload.audience == 'groups':
            groups = [group for group in core.repository.list_workspace_groups() if int(group['id']) in payload.group_ids]
            members = {int(member) for group in groups for member in group['member_ids']}
            chosen, audience = [str(row['username']) for row in active.values() if int(row['id']) in members], ', '.join(str(group['name']) for group in groups)
        else:
            chosen = [str(active[name.casefold()]['username']) for name in payload.usernames if name.casefold() in active]
            audience = f"{len(chosen)} user{'' if len(chosen) == 1 else 's'}"
        try:
            asked = feedback.request(core.repository, chosen, user.username, audience)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        log(user.username, 'feedback_requested', {'request': asked['id'], 'audience': audience, 'users': asked['users']})
        return JSONResponse({**overview(), 'asked': len(asked['users'])})

    @app.post('/api/super-admin/feedback/ask-again')
    def feedback_ask_again(payload: AskAgainPayload, user=Depends(core.super_admin_user)) -> JSONResponse:
        try:
            feedback.ask_again(core.repository, payload.username)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        log(user.username, 'feedback_turned_on_again', {'username': payload.username})
        return JSONResponse(overview())

    @app.post('/api/super-admin/feedback/{feedback_id}/handled')
    def feedback_handled(feedback_id: int, payload: HandledPayload, user=Depends(core.super_admin_user)) -> JSONResponse:
        try:
            feedback.handle(core.repository, feedback_id, user.username, payload.handled)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        log(user.username, 'feedback_handled' if payload.handled else 'feedback_reopened', {'feedback': feedback_id})
        return JSONResponse(overview())

    @app.post('/api/super-admin/feedback/{feedback_id}/reply')
    def feedback_reply(feedback_id: int, payload: ReplyPayload, request: Request, user=Depends(core.super_admin_user)) -> JSONResponse:
        """Reply to a user: by email, and in a dialog the next time it opens a page."""
        found = feedback.get(core.repository, feedback_id)
        if found is None:
            raise HTTPException(404, 'The feedback no longer exists.')
        if not any(row['active'] and str(row['username']).casefold() == found['username'].casefold() for row in core.repository.list_users()):
            raise HTTPException(409, 'This user no longer has an active account.')
        try:
            sent = feedback.reply(core.repository, feedback_id, user.username, payload.body)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if payload.handled and not found['handled_at']:
            feedback.handle(core.repository, feedback_id, user.username)
        emailed, has_email = send_message(sent, user.username, request)
        log(user.username, 'feedback_replied', {'feedback': feedback_id, 'reply': sent['id'], 'username': found['username'], 'emailed': emailed,
                                                'handled': payload.handled})
        return JSONResponse({**overview(), 'emailed': emailed, 'has_email': has_email})

    @app.post('/api/super-admin/feedback/{feedback_id}/ticket')
    def feedback_ticket(feedback_id: int, user=Depends(core.super_admin_user)) -> JSONResponse:
        """Open a ticket with what a user wrote: its low scores, what it would improve and its comment."""
        from src.modules.ticket_center.ticket_center import DEFAULT_PRIORITY, create_ticket
        found = feedback.get(core.repository, feedback_id)
        if found is None:
            raise HTTPException(404, 'The feedback no longer exists.')
        if found['ticket_id']:
            raise HTTPException(409, f"Ticket #{found['ticket_id']} was already opened from this feedback.")
        low = [feedback.AREAS[area][0] for area, score in found['scores'].items() if area in feedback.AREAS and score <= feedback.LOW_SCORE]
        lines = [f"**Feedback of {core.person_name(found['username'])}** · {found['created_at'][:10]} · v{found['app_version']}"
                 + (f" · {found['workspace']}" if found['workspace'] else ''), '',
                 *(f'- **{feedback.AREAS[area][0]}:** {score}/5' + (f" · {found['reasons'][area]}" if found['reasons'].get(area) else '')
                   for area, score in found['scores'].items() if area in feedback.AREAS),
                 *(['', f"**Comment:** {found['comment']}"] if found['comment'] else [])]
        ticket_id = create_ticket(core.repository, title=f"User feedback: {', '.join(low) or 'comment'}", description='\n'.join(lines), module='',
                                  priority=DEFAULT_PRIORITY, username=user.username, app_version=core.__version__, ticket_type='improvement')
        feedback.handle(core.repository, feedback_id, user.username, True, ticket_id)
        log(user.username, 'ticket_created', {'ticket_id': ticket_id, 'from_feedback': feedback_id})
        return JSONResponse({**overview(), 'ticket': ticket_id})
