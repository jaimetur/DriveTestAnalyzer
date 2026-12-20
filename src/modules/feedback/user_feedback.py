"""What the users think of the tool: asked from time to time in a short dialog, and seen in Super Admin → User Feedback.

**When a user is asked:** every so many days or sign-ins (``settings``), whichever comes first, or when a super-admin asks
for it (``request``), whatever the automatic settings say. Sending the feedback, or being shown a request of a super-admin,
starts both counts again; *Remind me later* leaves the question for some hours later, and it can be
discarded: only this one, which starts both counts again, or every one, so the user is never asked again (until a super-admin
asks it again, ``ask_again``). A new account starts from zero
when it is activated for the first time, and no request reaches it until it has signed in; one activated again keeps its counts.

A super-admin can reply to an answer (``reply``): the user gets it by email and in a dialog the next time it opens a page,
until it closes it (``unread_replies``, ``read_replies``). It can answer there (``answer``), which reaches who replied in the same way.

Each answer keeps the user, the date, the version of the tool, the workspace open and whether it was asked automatically
or by a super-admin. It is an opinion about this server: it goes with the backups of the database of the application and
deliberately not with exports or transfers to another server."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

# The areas, in their order, with what each one asks about.
AREAS: dict[str, tuple[str, str]] = {
    'response_times': ('Response times', 'How fast pages open and filter'),
    'features': ('Features', 'It does what you need'),
    'reports': ('Reports & exports', 'PPT, Word and Excel results'),
    'ease_of_use': ('Ease of use', 'Simple to learn and to use'),
    'documentation': ('Documentation', 'Help and guides'),
    'videos': ('Videos & presentations', 'Demos of each module'),
    'support': ('Tickets & support', 'Answers to what you report'),
}
# A score of this or less asks what to improve.
LOW_SCORE = 2
DEFAULTS = {'enabled': False, 'days': 30, 'sign_ins': 60}
LATER_HOURS = (1, 4, 12, 24)
MAX_TEXT = 2000
MAX_REPLY = 10000
# Accounts shared by visitors, never asked.
SHARED_ACCOUNTS = frozenset({'demo'})
SETTINGS_KEY = 'user_feedback_settings'
AUTOMATIC, REQUESTED = 'automatic', 'requested'
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS user_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    created_at TEXT NOT NULL,
    app_version TEXT NOT NULL DEFAULT '',
    workspace TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'automatic',
    request_id INTEGER NOT NULL DEFAULT 0,
    scores_json TEXT NOT NULL DEFAULT '{}',
    reasons_json TEXT NOT NULL DEFAULT '{}',
    comment TEXT NOT NULL DEFAULT '',
    handled_by TEXT NOT NULL DEFAULT '',
    handled_at TEXT NOT NULL DEFAULT '',
    ticket_id INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_user_feedback_created ON user_feedback(created_at);
CREATE TABLE IF NOT EXISTS user_feedback_turns (
    username TEXT PRIMARY KEY,
    since TEXT NOT NULL,
    sign_ins INTEGER NOT NULL DEFAULT 0,
    later_until TEXT NOT NULL DEFAULT '',
    request_id INTEGER NOT NULL DEFAULT 0,
    asked_at TEXT NOT NULL DEFAULT '',
    not_used_yet INTEGER NOT NULL DEFAULT 0,
    used_from TEXT NOT NULL DEFAULT '',
    total_sign_ins INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS user_feedback_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    audience TEXT NOT NULL DEFAULT '',
    users_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS user_feedback_discards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    created_at TEXT NOT NULL,
    app_version TEXT NOT NULL DEFAULT '',
    request_id INTEGER NOT NULL DEFAULT 0,
    never_again INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS user_feedback_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feedback_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    body TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    emailed INTEGER NOT NULL DEFAULT 0,
    read_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_user_feedback_replies_user ON user_feedback_replies(username);
"""
TABLE_TITLES = {'user_feedback': 'User Feedback', 'user_feedback_turns': 'User Feedback Turns',
                'user_feedback_requests': 'User Feedback Requests', 'user_feedback_discards': 'User Feedback Discards',
                'user_feedback_replies': 'User Feedback Replies'}


def _now(moment: datetime | None = None) -> str:
    return (moment or datetime.now(timezone.utc)).isoformat(timespec='seconds')


def _ensure(conn: Any) -> None:
    conn.executescript(SCHEMA_SQL)


def settings(repository: Any) -> dict[str, Any]:
    try:
        saved = json.loads(repository.get_application_state(SETTINGS_KEY) or '{}')
    except ValueError:
        saved = {}
    return {**DEFAULTS, **{key: saved[key] for key in (*DEFAULTS, 'enabled_at') if key in saved}}


def _check_limits(days: int, sign_ins: int) -> None:
    if not 1 <= int(days) <= 365 or not 1 <= int(sign_ins) <= 1000:
        raise ValueError('Give from 1 to 365 days and from 1 to 1000 sign-ins.')


def save_settings(repository: Any, *, enabled: bool, days: int, sign_ins: int, moment: datetime | None = None) -> dict[str, list[Any]]:
    """Change the automatic question; what changed. Turned on, everybody starts counting then: nobody is asked at once."""
    _check_limits(days, sign_ins)
    before = settings(repository)
    after = {'enabled': bool(enabled), 'days': int(days), 'sign_ins': int(sign_ins),
             'enabled_at': _now(moment) if enabled and not before['enabled'] else before.get('enabled_at', '')}
    repository.set_application_state(SETTINGS_KEY, json.dumps(after))
    if enabled and not before['enabled']:
        with repository.global_connection() as conn:
            _ensure(conn)
            conn.execute('UPDATE user_feedback_turns SET since = ?, sign_ins = 0 WHERE request_id = 0', (after['enabled_at'],))
    return {key: [before[key], after[key]] for key in DEFAULTS if before[key] != after[key]}


def _turn(conn: Any, username: str, moment: datetime | None = None) -> dict[str, Any]:
    """Where a user is in its turn, begun now the first time it is seen."""
    key = username.casefold()
    conn.execute('INSERT INTO user_feedback_turns (username, since) VALUES (?, ?) ON CONFLICT(username) DO NOTHING', (key, _now(moment)))
    row = conn.execute('SELECT * FROM user_feedback_turns WHERE username = ?', (key,)).fetchone()
    return {name: row[name] for name in ('username', 'since', 'sign_ins', 'later_until', 'request_id', 'asked_at')}


def start_from_zero(repository: Any, username: str, moment: datetime | None = None) -> None:
    """A new account: its counts start now, without what was kept of another one with its name."""
    with repository.global_connection() as conn:
        _ensure(conn)
        _turn(conn, username, moment)
        conn.execute("UPDATE user_feedback_turns SET since = ?, sign_ins = 0, later_until = '', request_id = 0, asked_at = '', not_used_yet = 1, "
                     "used_from = '', total_sign_ins = 0 "
                     'WHERE username = ?', (_now(moment), username.casefold()))
        conn.execute('UPDATE user_feedback_discards SET never_again = 0 WHERE username = ?', (username.casefold(),))
        # (What was replied to the other one is not for this one.)
        conn.execute("UPDATE user_feedback_replies SET username = '' WHERE username = ?", (username.casefold(),))


def activated(repository: Any, username: str, moment: datetime | None = None) -> None:
    """An account activated, or given DT Analyzer: its counts start now the first time; one that used the tool keeps them."""
    if username.casefold() in not_used_yet(repository):
        start_from_zero(repository, username, moment)


def not_used_yet(repository: Any) -> set[str]:
    """The accounts that have not used the tool since they were created, by lower-case username."""
    with repository.global_connection() as conn:
        _ensure(conn)
        return {str(row[0]) for row in conn.execute('SELECT username FROM user_feedback_turns WHERE not_used_yet = 1').fetchall()}


def signed_in(repository: Any, username: str) -> None:
    with repository.global_connection() as conn:
        _ensure(conn)
        _turn(conn, username)
        conn.execute("UPDATE user_feedback_turns SET sign_ins = sign_ins + 1, total_sign_ins = total_sign_ins + 1, not_used_yet = 0, "
                     "used_from = CASE WHEN used_from = '' THEN ? ELSE used_from END WHERE username = ?", (_now(), username.casefold()))


def fill_use(repository: Any, use: dict[str, tuple[datetime, int]]) -> None:
    """Give the accounts the first sign-in and the number of them that the App Events recorded before they were counted here."""
    with repository.global_connection() as conn:
        _ensure(conn)
        for username, (first, total) in use.items():
            _turn(conn, username)
            start = _now(first.astimezone(timezone.utc))
            conn.execute("UPDATE user_feedback_turns SET used_from = CASE WHEN used_from = '' OR used_from > ? THEN ? ELSE used_from END, "
                         'total_sign_ins = CASE WHEN total_sign_ins < ? THEN ? ELSE total_sign_ins END WHERE username = ?',
                         (start, start, int(total), int(total), username.casefold()))


def use_of_users(repository: Any, moment: datetime | None = None) -> dict[str, dict[str, int]]:
    """How long each user has used the tool (``days`` since its first sign-in, -1 for never) and its ``sign_ins``, by
    lower-case username."""
    now = moment or datetime.now(timezone.utc)
    with repository.global_connection() as conn:
        _ensure(conn)
        rows = conn.execute('SELECT username, used_from, total_sign_ins FROM user_feedback_turns').fetchall()
    return {str(row['username']): {'days': (now - datetime.fromisoformat(row['used_from'])).days if row['used_from'] else -1,
                                   'sign_ins': int(row['total_sign_ins'])} for row in rows}


def experienced(repository: Any, days: int, sign_ins: int, moment: datetime | None = None) -> set[str]:
    """The users who know the tool enough to say what they think, by lower-case username: they have used it for at least
    ``days``, or signed in at least ``sign_ins`` times."""
    _check_limits(days, sign_ins)
    return {name for name, use in use_of_users(repository, moment).items() if use['days'] >= days or use['sign_ins'] >= sign_ins}


def _never_again(conn: Any, username: str) -> bool:
    return conn.execute('SELECT 1 FROM user_feedback_discards WHERE username = ? AND never_again = 1', (username.casefold(),)).fetchone() is not None


def due(repository: Any, username: str, moment: datetime | None = None) -> str:
    """Whether a user is asked now: ``requested`` by a super-admin, ``automatic``, or '' for not yet."""
    now = moment or datetime.now(timezone.utc)
    config = settings(repository)
    with repository.global_connection() as conn:
        _ensure(conn)
        turn = _turn(conn, username, now)
        if _never_again(conn, username):
            return ''
    if turn['later_until'] and turn['later_until'] > _now(now):
        return ''
    if int(turn['request_id'] or 0):
        return REQUESTED
    if not config['enabled']:
        return ''
    since = datetime.fromisoformat(turn['since'])
    return AUTOMATIC if now - since >= timedelta(days=config['days']) or int(turn['sign_ins']) >= config['sign_ins'] else ''


def shown(repository: Any, username: str, moment: datetime | None = None) -> None:
    """The question was shown. That of a super-admin starts both counts again, as the user has received it."""
    with repository.global_connection() as conn:
        _ensure(conn)
        turn = _turn(conn, username, moment)
        if int(turn['request_id'] or 0) and turn['asked_at'] == '':
            conn.execute('UPDATE user_feedback_turns SET since = ?, sign_ins = 0, asked_at = ? WHERE username = ?',
                         (_now(moment), _now(moment), username.casefold()))


def later(repository: Any, username: str, hours: int = LATER_HOURS[-1], moment: datetime | None = None) -> str:
    """Leave the question for some hours later (one of LATER_HOURS); until when."""
    if hours not in LATER_HOURS:
        raise ValueError(f"Choose to be reminded in {', '.join(map(str, LATER_HOURS[:-1]))} or {LATER_HOURS[-1]} hours.")
    until = _now((moment or datetime.now(timezone.utc)) + timedelta(hours=hours))
    with repository.global_connection() as conn:
        _ensure(conn)
        _turn(conn, username, moment)
        conn.execute('UPDATE user_feedback_turns SET later_until = ? WHERE username = ?', (until, username.casefold()))
    return until


def discard(repository: Any, username: str, never_again: bool, app_version: str, moment: datetime | None = None) -> int:
    """Leave the question without an answer: only this one, which starts both counts again, or every one from now on. The
    request of a super-admin it was, 0 for the automatic one."""
    now = _now(moment)
    with repository.global_connection() as conn:
        _ensure(conn)
        request_id = int(_turn(conn, username, moment)['request_id'] or 0)
        conn.execute('INSERT INTO user_feedback_discards (username, created_at, app_version, request_id, never_again) VALUES (?, ?, ?, ?, ?)',
                     (username.casefold(), now, app_version, request_id, int(never_again)))
        conn.execute("UPDATE user_feedback_turns SET since = ?, sign_ins = 0, later_until = '', request_id = 0, asked_at = '' WHERE username = ?",
                     (now, username.casefold()))
    return request_id


def never_asked(repository: Any) -> dict[str, str]:
    """The users who discarded every question, with when, by lower-case username."""
    with repository.global_connection() as conn:
        _ensure(conn)
        return {str(row[0]): str(row[1]) for row in conn.execute(
            'SELECT username, MAX(created_at) FROM user_feedback_discards WHERE never_again = 1 GROUP BY username').fetchall()}


def ask_again(repository: Any, username: str, moment: datetime | None = None) -> None:
    """Ask a user who discarded every question again, its counts from now."""
    with repository.global_connection() as conn:
        _ensure(conn)
        if not _never_again(conn, username):
            raise LookupError('This user has not discarded the feedback.')
        conn.execute('UPDATE user_feedback_discards SET never_again = 0 WHERE username = ?', (username.casefold(),))
        _turn(conn, username, moment)
        conn.execute('UPDATE user_feedback_turns SET since = ?, sign_ins = 0 WHERE username = ?', (_now(moment), username.casefold()))


def _text(value: Any) -> str:
    return str(value or '').strip()[:MAX_TEXT]


def send(repository: Any, username: str, *, scores: dict[str, Any], reasons: dict[str, Any], comment: str, app_version: str,
         workspace: str = '', role: str = '', moment: datetime | None = None) -> dict[str, Any]:
    """Keep the feedback of a user and start both its counts again."""
    kept = {}
    for area in AREAS:
        if scores.get(area) in (None, ''):
            continue
        if not str(scores[area]).isdigit() or not 1 <= int(scores[area]) <= 5:
            raise ValueError('A score goes from 1 to 5.')
        kept[area] = int(scores[area])
    why = {area: _text(reasons.get(area)) for area, score in kept.items() if score <= LOW_SCORE and _text(reasons.get(area))}
    comment = _text(comment)
    if not kept and not comment:
        raise ValueError('Give at least one score, or write a comment.')
    now = _now(moment)
    with repository.global_connection() as conn:
        _ensure(conn)
        turn = _turn(conn, username, moment)
        request_id = int(turn['request_id'] or 0)
        origin = REQUESTED if request_id else AUTOMATIC
        cursor = conn.execute(
            'INSERT INTO user_feedback (username, created_at, app_version, workspace, role, origin, request_id, scores_json, reasons_json, comment) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id',
            (username, now, app_version, workspace, role, origin, request_id, json.dumps(kept), json.dumps(why, ensure_ascii=False), comment))
        feedback_id = int(cursor.fetchone()[0])
        conn.execute("UPDATE user_feedback_turns SET since = ?, sign_ins = 0, later_until = '', request_id = 0, asked_at = '' WHERE username = ?",
                     (now, username.casefold()))
    return {'id': feedback_id, 'origin': origin, 'scores': kept, 'reasons': why, 'comment': comment}


def request(repository: Any, usernames: Iterable[str], by: str, audience: str, moment: datetime | None = None) -> dict[str, Any]:
    """Ask some users for their feedback now: each is asked the next time it opens a page, also one that left it for later."""
    names = list(dict.fromkeys(str(name) for name in usernames if str(name).strip()))
    if not names:
        raise ValueError('Choose at least one user.')
    with repository.global_connection() as conn:
        _ensure(conn)
        request_id = int(conn.execute(
            'INSERT INTO user_feedback_requests (created_by, created_at, audience, users_json) VALUES (?, ?, ?, ?) RETURNING id',
            (by, _now(moment), audience, json.dumps(names))).fetchone()[0])
        for name in names:
            _turn(conn, name, moment)
            conn.execute("UPDATE user_feedback_turns SET request_id = ?, later_until = '', asked_at = '' WHERE username = ?", (request_id, name.casefold()))
    return {'id': request_id, 'users': names}


def _row(row: Any) -> dict[str, Any]:
    found = {key: row[key] for key in row.keys() if key not in ('scores_json', 'reasons_json', 'rowid')}
    scores = json.loads(row['scores_json'] or '{}')
    return {**found, 'scores': scores, 'reasons': json.loads(row['reasons_json'] or '{}'),
            'average': round(sum(scores.values()) / len(scores), 2) if scores else None}


def answers(repository: Any, days: int = 0, moment: datetime | None = None) -> list[dict[str, Any]]:
    """The feedback received, the latest first (that of the last ``days``, every one with 0)."""
    with repository.global_connection() as conn:
        _ensure(conn)
        rows = conn.execute('SELECT * FROM user_feedback ORDER BY id DESC').fetchall()
    since = _now((moment or datetime.now(timezone.utc)) - timedelta(days=days)) if days else ''
    return [_row(row) for row in rows if str(row['created_at']) >= since]


def get(repository: Any, feedback_id: int) -> dict[str, Any] | None:
    with repository.global_connection() as conn:
        _ensure(conn)
        row = conn.execute('SELECT * FROM user_feedback WHERE id = ?', (int(feedback_id),)).fetchone()
    return _row(row) if row is not None else None


def handle(repository: Any, feedback_id: int, by: str, handled: bool = True, ticket_id: int | None = None) -> dict[str, Any]:
    """Mark a feedback as handled (or not), with the ticket opened from it."""
    if get(repository, feedback_id) is None:
        raise LookupError('The feedback no longer exists.')
    with repository.global_connection() as conn:
        conn.execute('UPDATE user_feedback SET handled_by = ?, handled_at = ? WHERE id = ?',
                     (by if handled else '', _now() if handled else '', int(feedback_id)))
        if ticket_id is not None:
            conn.execute('UPDATE user_feedback SET ticket_id = ? WHERE id = ?', (int(ticket_id), int(feedback_id)))
    return get(repository, feedback_id) or {}


def _message(conn: Any, feedback_id: int, to: str, by: str, body: str, moment: datetime | None) -> int:
    return int(conn.execute(
        'INSERT INTO user_feedback_replies (feedback_id, username, body, created_by, created_at) VALUES (?, ?, ?, ?, ?) RETURNING id',
        (int(feedback_id), to.casefold(), body, by, _now(moment))).fetchone()[0])


def _reply_text(body: str) -> str:
    body = str(body or '').strip()
    if not body:
        raise ValueError('Write the reply.')
    if len(body) > MAX_REPLY:
        raise ValueError(f'The reply is longer than {MAX_REPLY} characters.')
    return body


def reply(repository: Any, feedback_id: int, by: str, body: str, moment: datetime | None = None) -> dict[str, Any]:
    """Keep the reply of a super-admin to a feedback (Markdown), for its user to read. What the user had answered to who
    replies is read."""
    found = get(repository, feedback_id)
    if found is None:
        raise LookupError('The feedback no longer exists.')
    body = _reply_text(body)
    with repository.global_connection() as conn:
        _ensure(conn)
        reply_id = _message(conn, feedback_id, str(found['username']), by, body, moment)
        conn.execute("UPDATE user_feedback_replies SET read_at = ? WHERE feedback_id = ? AND username = ? AND read_at = '' AND id < ?",
                     (_now(moment), int(feedback_id), by.casefold(), reply_id))
    return {'id': reply_id, 'body': body, 'to': str(found['username']), 'feedback': found, 'quote': _quote(repository, reply_id)}


def answer(repository: Any, reply_id: int, by: str, body: str, moment: datetime | None = None) -> dict[str, Any]:
    """Keep what the reader of a reply answers to it, once, for who wrote it. That of the user of the feedback leaves it as not handled."""
    body = _reply_text(body)
    with repository.global_connection() as conn:
        _ensure(conn)
        row = conn.execute('SELECT * FROM user_feedback_replies WHERE id = ? AND username = ?', (int(reply_id), by.casefold())).fetchone()
        if row is None:
            raise LookupError('The reply no longer exists.')
        feedback_id, to = int(row['feedback_id']), str(row['created_by'])
        if conn.execute('SELECT 1 FROM user_feedback_replies WHERE feedback_id = ? AND id > ? AND username = ? AND created_by = ? COLLATE NOCASE',
                        (feedback_id, int(reply_id), to.casefold(), by)).fetchone() is not None:
            raise ValueError('You have already answered this reply.')
        answer_id = _message(conn, feedback_id, to, by, body, moment)
        conn.execute("UPDATE user_feedback_replies SET read_at = ? WHERE id = ? AND read_at = ''", (_now(moment), int(reply_id)))
    found = get(repository, feedback_id) or {}
    if str(found.get('username', '')).casefold() == by.casefold():
        found = handle(repository, feedback_id, by, False)
    return {'id': answer_id, 'body': body, 'to': to, 'feedback': found, 'quote': _quote(repository, answer_id)}


def _quote(repository: Any, reply_id: int) -> dict[str, Any] | None:
    """What a reply answers: the latest message before it that its reader wrote about the same feedback; None for the feedback itself."""
    with repository.global_connection() as conn:
        row = conn.execute('SELECT before.body, before.created_at FROM user_feedback_replies AS reply JOIN user_feedback_replies AS before '
                           'ON before.feedback_id = reply.feedback_id AND before.id < reply.id AND LOWER(before.created_by) = reply.username '
                           'WHERE reply.id = ? ORDER BY before.id DESC LIMIT 1', (int(reply_id),)).fetchone()
    return {'body': row['body'], 'created_at': row['created_at']} if row is not None else None


def reply_emailed(repository: Any, reply_id: int) -> None:
    with repository.global_connection() as conn:
        conn.execute('UPDATE user_feedback_replies SET emailed = 1 WHERE id = ?', (int(reply_id),))


def replies(repository: Any) -> dict[int, list[dict[str, Any]]]:
    """The replies to each feedback, by its id, the first one first."""
    with repository.global_connection() as conn:
        _ensure(conn)
        rows = conn.execute('SELECT * FROM user_feedback_replies ORDER BY id').fetchall()
    found: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        found.setdefault(int(row['feedback_id']), []).append({key: row[key] for key in ('id', 'body', 'created_by', 'created_at', 'emailed', 'read_at')})
    return found


def unread_replies(repository: Any, username: str) -> list[dict[str, Any]]:
    """The replies a user has not read yet, the first one first, each with the feedback (``about``: of whom, ``said`` and when) and
    the message of the user it answers (``quote``)."""
    with repository.global_connection() as conn:
        _ensure(conn)
        rows = conn.execute("SELECT * FROM user_feedback_replies WHERE username = ? AND read_at = '' ORDER BY id", (username.casefold(),)).fetchall()
    result = []
    for row in rows:
        about = get(repository, row['feedback_id']) or {}
        result.append({'id': int(row['id']), 'body': row['body'], 'created_by': row['created_by'], 'created_at': row['created_at'],
                       'emailed': bool(row['emailed']), 'about': about.get('username', ''), 'said': said(about),
                       'said_at': about.get('created_at', ''), 'quote': _quote(repository, row['id'])})
    return result


def said(found: dict[str, Any]) -> list[tuple[str, str]]:
    """What a user wrote in its feedback: the title of each area ('' for the comment) and its text."""
    texts = [(AREAS[area][0] if area in AREAS else area, text) for area, text in (found.get('reasons') or {}).items()]
    return texts + ([('', found['comment'])] if found.get('comment') else [])


def read_replies(repository: Any, username: str, reply_ids: Iterable[int], moment: datetime | None = None) -> list[int]:
    """The user closed the dialog of some of its replies: they are not shown again. Those that were unread."""
    ids = sorted({item['id'] for item in unread_replies(repository, username)}.intersection(map(int, reply_ids)))
    with repository.global_connection() as conn:
        for reply_id in ids:
            conn.execute('UPDATE user_feedback_replies SET read_at = ? WHERE id = ?', (_now(moment), reply_id))
    return ids


def waiting(repository: Any) -> dict[str, dict[str, Any]]:
    """The users asked by a super-admin who have not answered yet, by lower-case username."""
    with repository.global_connection() as conn:
        _ensure(conn)
        rows = conn.execute('SELECT username, later_until, asked_at FROM user_feedback_turns WHERE request_id <> 0').fetchall()
    return {str(row['username']): {'shown': bool(row['asked_at']), 'later': bool(row['later_until'])} for row in rows}


def requests(repository: Any, limit: int = 20) -> list[dict[str, Any]]:
    """The last requests, with how many users each asked and how many answered or discarded it."""
    with repository.global_connection() as conn:
        _ensure(conn)
        rows = conn.execute('SELECT * FROM user_feedback_requests ORDER BY id DESC LIMIT ?', (int(limit),)).fetchall()
        answered = {int(row[0]): int(row[1]) for row in conn.execute(
            'SELECT request_id, COUNT(*) FROM user_feedback WHERE request_id <> 0 GROUP BY request_id').fetchall()}
        discarded = {int(row[0]): int(row[1]) for row in conn.execute(
            'SELECT request_id, COUNT(*) FROM user_feedback_discards WHERE request_id <> 0 GROUP BY request_id').fetchall()}
    return [{'id': int(row['id']), 'created_by': row['created_by'], 'created_at': row['created_at'], 'audience': row['audience'],
             'asked': len(json.loads(row['users_json'] or '[]')), 'answered': answered.get(int(row['id']), 0),
             'discarded': discarded.get(int(row['id']), 0)} for row in rows]


def rename_user(repository: Any, old: str, new: str) -> None:
    with repository.global_connection() as conn:
        _ensure(conn)
        conn.execute('UPDATE user_feedback SET username = ? WHERE username = ? COLLATE NOCASE', (new, old))
        conn.execute('UPDATE user_feedback_discards SET username = ? WHERE username = ?', (new.casefold(), old.casefold()))
        conn.execute('UPDATE user_feedback_replies SET username = ? WHERE username = ?', (new.casefold(), old.casefold()))
        conn.execute('UPDATE user_feedback_replies SET created_by = ? WHERE created_by = ? COLLATE NOCASE', (new, old))
        conn.execute('DELETE FROM user_feedback_turns WHERE username = ?', (new.casefold(),))
        conn.execute('UPDATE user_feedback_turns SET username = ? WHERE username = ?', (new.casefold(), old.casefold()))
