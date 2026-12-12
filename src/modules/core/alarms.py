"""Alarms of the server (phase F7 of the high-concurrency architecture, ticket #244).

Every minute one process of the server (it holds the lock ``alarms``) checks the figures of the server against the goals
of the architecture and keeps a sample of them:

- an alarm is raised once its figure is over its threshold ``RAISE_AFTER`` checks in a row, and cleared once it is back
  under it ``CLEAR_AFTER`` checks in a row, so a single moment over it never warns;
- raised and cleared alarms are recorded in App Events and emailed to the super-admins (Email Delivery, its Server
  alarms switch; an alarm is emailed again at most every ``EMAIL_EVERY_SECONDS``), and the status panel shows those
  raised;
- a sample of the figures is kept every minute for ``SAMPLES_DAYS`` days.

The state of the alarms and the samples are the server's own (in the database of the application, or the control schema
of PostgreSQL): they describe that server at that time, so they are deliberately left out of exports, transfers, backups
and restores.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

RAISE_AFTER = 3
CLEAR_AFTER = 3
EMAIL_EVERY_SECONDS = 3600
SAMPLES_DAYS = 14
CHECK_SECONDS = 60
# The response times are judged over the requests of the last WINDOW_MINUTES, only when there are at least MIN_REQUESTS
# (a few slow requests of a quiet server are no alarm).
WINDOW_MINUTES = 5
MIN_REQUESTS = 20

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS server_alarms (
    key TEXT PRIMARY KEY,
    raised INTEGER NOT NULL DEFAULT 0,
    over_count INTEGER NOT NULL DEFAULT 0,
    under_count INTEGER NOT NULL DEFAULT 0,
    value REAL,
    raised_at TEXT NOT NULL DEFAULT '',
    cleared_at TEXT NOT NULL DEFAULT '',
    emailed_at TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS server_samples (
    sampled_at TEXT PRIMARY KEY,
    figures TEXT NOT NULL DEFAULT '{}'
);
"""
TABLE_TITLES = {'server_alarms': 'Server Alarms', 'server_samples': 'Server Samples'}


@dataclass(frozen=True)
class Rule:
    key: str
    label: str
    threshold: float
    unit: str
    severity: str
    value: Callable[[dict[str, Any]], float | None]
    description: str


def _requests(figures: dict[str, Any]) -> dict[str, Any]:
    requests = figures.get('requests') or {}
    return requests if int(requests.get('count') or 0) >= MIN_REQUESTS else {}


def _seconds(figures: dict[str, Any], key: str) -> float | None:
    value = _requests(figures).get(key)
    return None if value is None else round(float(value) / 1000, 3)


def _errors(figures: dict[str, Any]) -> float | None:
    requests = _requests(figures)
    return round(100 * int(requests.get('errors') or 0) / int(requests['count']), 2) if requests else None


def _down(figures: dict[str, Any], service: str) -> float | None:
    """1 when the service is configured and does not answer, 0 when it answers, None when it is not configured."""
    state = (figures.get('services') or {}).get(service) or {}
    if not state.get('configured'):
        return None
    return 0.0 if state.get('available') else 1.0


def _waiting(figures: dict[str, Any], key: str) -> float | None:
    value = (figures.get('jobs') or {}).get(key)
    return None if value is None else round(float(value), 1)


def _percent(figures: dict[str, Any], part: str, key: str) -> float | None:
    value = (figures.get(part) or {}).get(key)
    return None if value is None else float(value)


def _evicted(figures: dict[str, Any]) -> float | None:
    redis = figures.get('redis') or {}
    return None if 'evicted_per_minute' not in redis else float(redis['evicted_per_minute'])


RESPONSE_ALARM_FACTOR = 4

RULES: tuple[Rule, ...] = (
    # (The goals of the architecture, 0.5 s for the p95 and 1 s for the p99, are what is wanted, not an emergency: the
    # alarms are raised at 4 times the goal, when the pages are clearly slow.)
    Rule('response_p95', 'Response times (p95)', 0.5 * RESPONSE_ALARM_FACTOR, 's', 'critical', lambda f: _seconds(f, 'p95_ms'),
         f'The p95 of the requests of the last {WINDOW_MINUTES} minutes (the time within which 95 of every 100 answered) is '
         f'over {RESPONSE_ALARM_FACTOR} times the goal of the architecture (0.5 s).'),
    Rule('response_p99', 'Response times (p99)', 1.0 * RESPONSE_ALARM_FACTOR, 's', 'critical', lambda f: _seconds(f, 'p99_ms'),
         f'The p99 of the requests of the last {WINDOW_MINUTES} minutes (the time within which 99 of every 100 answered) is '
         f'over {RESPONSE_ALARM_FACTOR} times the goal of the architecture (1 s).'),
    Rule('server_errors', 'Server errors', 2.0, '%', 'critical', _errors,
         f'Requests of the last {WINDOW_MINUTES} minutes that ended in a server error.'),
    Rule('interactive_wait', 'A job a user waits for is waiting', 2.0, 's', 'warning',
         lambda f: _waiting(f, 'interactive_seconds'),
         'A calculation a user asked for and waits for on screen has not started yet.'),
    Rule('background_wait', 'A background calculation is waiting', 900.0, 's', 'warning',
         lambda f: _waiting(f, 'background_seconds'),
         'A calculation in the background (a Saved Scoring brought up to date, a map) has not started yet.'),
    Rule('postgresql', 'PostgreSQL does not answer', 0.5, '', 'critical', lambda f: _down(f, 'postgresql'),
         'The database of the application does not answer.'),
    Rule('redis', 'Redis does not answer', 0.5, '', 'critical', lambda f: _down(f, 'redis'),
         'The shared cache does not answer: each process works on its own and pages are slower.'),
    Rule('disk', 'Disk used', 85.0, '%', 'critical', lambda f: _percent(f, 'disk', 'percent'),
         'The data disk of the server is filling up.'),
    Rule('memory', 'Memory used', 90.0, '%', 'critical', lambda f: _percent(f, 'memory', 'machine_percent'),
         'The memory of the server is nearly used up.'),
    Rule('redis_evictions', 'Redis removing values for room', 100.0, '/min', 'warning', _evicted,
         'Redis is full and removes the oldest values to keep new ones: the cache is too small for what is kept.'),
)
RULES_BY_KEY = {rule.key: rule for rule in RULES}


def now_iso(moment: datetime | None = None) -> str:
    # (In UTC: the samples are ordered and pruned by this text.)
    return (moment or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec='seconds')


def value_text(rule: Rule, value: float | None) -> str:
    """A figure as a person reads it (2.1 s, 87%, down)."""
    if value is None:
        return '–'
    if rule.unit == '':
        return 'down' if value >= rule.threshold else 'up'
    if rule.unit == 's':
        return f'{value / 60:.1f} min' if value >= 120 else f'{value:.1f} s' if value >= 10 else f'{value:.2f} s'
    if rule.unit == '%':
        return f'{value:.1f}%'
    return f'{value:,.0f} a minute' if rule.unit == '/min' else f'{value:g} {rule.unit}'


def threshold_text(rule: Rule) -> str:
    return 'not answering' if rule.unit == '' else f'over {value_text(rule, rule.threshold)}'


def status_text(rule: Rule, value: float | None, raised: bool, under_count: int) -> str:
    """What a raised alarm says beside its name: its figure now and the limit, and, once its figure is back under the
    limit, that it is clearing (it stays raised until CLEAR_AFTER checks in a row under it)."""
    if value is None:
        return ''
    if rule.unit == '':
        return 'not answering' if value >= rule.threshold else f'answering again: back to normal within {CLEAR_AFTER - under_count} min'
    figure, limit = value_text(rule, value), value_text(rule, rule.threshold)
    if raised and value <= rule.threshold:
        return f'{figure} now, under the limit of {limit}: back to normal within {max(1, CLEAR_AFTER - under_count)} min'
    return f'{figure} now, over the limit of {limit}'


_READY: set[str] = set()


def _key(conn: Any) -> str:
    if getattr(conn, 'dialect', 'sqlite') == 'sqlite':
        return 'sqlite:' + str(conn.execute('PRAGMA database_list').fetchone()[2])
    return f"{getattr(conn, 'dialect', '')}:{getattr(conn, '_schema', '')}"


def forget_schemas() -> None:
    """(The databases of the application deleted, by Reset Application.) Their tables are made again when used."""
    _READY.clear()


def ensure_schema(conn: Any) -> None:
    key = _key(conn)
    if key in _READY:
        return
    conn.executescript(SCHEMA_SQL)
    _READY.add(key)


def step(state: dict[str, Any], value: float | None, threshold: float) -> tuple[dict[str, Any], str]:
    """One check of an alarm: its new state and what happened ('raised', 'cleared' or '').

    Over its threshold RAISE_AFTER checks in a row it is raised; raised, it is cleared once under it CLEAR_AFTER checks in a
    row. A check with nothing to judge (no figure) keeps the counts as they were."""
    state = dict(state)
    if value is None:
        return state, ''
    state['value'] = value
    # (A service down is 1 against a threshold of 0.5; up, 0.)
    if value > threshold:
        state['over_count'] = int(state.get('over_count') or 0) + 1
        state['under_count'] = 0
    else:
        state['under_count'] = int(state.get('under_count') or 0) + 1
        state['over_count'] = 0
    if not state.get('raised') and state['over_count'] >= RAISE_AFTER:
        state['raised'] = 1
        return state, 'raised'
    if state.get('raised') and state['under_count'] >= CLEAR_AFTER:
        state['raised'] = 0
        return state, 'cleared'
    return state, ''


def _states(conn: Any) -> dict[str, dict[str, Any]]:
    columns = ('key', 'raised', 'over_count', 'under_count', 'value', 'raised_at', 'cleared_at', 'emailed_at', 'checked_at')
    rows = conn.execute(f"SELECT {', '.join(columns)} FROM server_alarms").fetchall()
    return {str(row[0]): dict(zip(columns, tuple(row))) for row in rows}


def check(repository: Any, figures: dict[str, Any], *, moment: datetime | None = None) -> list[dict[str, Any]]:
    """Check every alarm against ``figures``, keep their state and a sample of the figures, and return the alarms raised
    or cleared now (each with its rule, value and what happened)."""
    when = now_iso(moment)
    events = []
    with repository.global_connection() as conn:
        ensure_schema(conn)
        states = _states(conn)
        for rule in RULES:
            previous = states.get(rule.key) or {'key': rule.key, 'raised': 0, 'over_count': 0, 'under_count': 0}
            value = rule.value(figures)
            state, happened = step(previous, value, rule.threshold)
            state['checked_at'] = when
            if happened == 'raised':
                state['raised_at'] = when
            elif happened == 'cleared':
                state['cleared_at'] = when
            conn.execute(
                'INSERT INTO server_alarms (key, raised, over_count, under_count, value, raised_at, cleared_at, emailed_at, checked_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET raised = excluded.raised, '
                'over_count = excluded.over_count, under_count = excluded.under_count, value = excluded.value, '
                'raised_at = excluded.raised_at, cleared_at = excluded.cleared_at, checked_at = excluded.checked_at',
                (rule.key, int(state.get('raised') or 0), int(state.get('over_count') or 0), int(state.get('under_count') or 0),
                 state.get('value'), state.get('raised_at') or '', state.get('cleared_at') or '', state.get('emailed_at') or '',
                 when))
            if happened:
                events.append({'key': rule.key, 'rule': rule, 'event': happened, 'value': state.get('value'),
                               'emailed_at': state.get('emailed_at') or '', 'raised_at': state.get('raised_at') or ''})
        minute = when[:16]
        conn.execute('INSERT INTO server_samples (sampled_at, figures) VALUES (?, ?) ON CONFLICT(sampled_at) DO UPDATE SET figures = excluded.figures',
                     (minute, json.dumps(sample_of(figures), separators=(',', ':'))))
        oldest = now_iso((moment or datetime.now(timezone.utc)) - timedelta(days=SAMPLES_DAYS))[:16]
        conn.execute('DELETE FROM server_samples WHERE sampled_at < ?', (oldest,))
    return events


def sample_of(figures: dict[str, Any]) -> dict[str, Any]:
    """What is kept of the figures every minute."""
    requests = figures.get('requests') or {}
    return {
        'requests': {key: requests.get(key) for key in ('count', 'errors', 'p50_ms', 'p95_ms', 'p99_ms')},
        'cpu': (figures.get('cpu') or {}).get('machine_percent'),
        'memory': (figures.get('memory') or {}).get('machine_percent'),
        'disk': (figures.get('disk') or {}).get('percent'),
        'jobs': figures.get('jobs') or {},
        'redis': {key: (figures.get('redis') or {}).get(key) for key in ('used_bytes', 'max_bytes', 'evicted_per_minute')},
        'users': figures.get('users'),
    }


def mark_emailed(repository: Any, keys: Iterable[str], *, moment: datetime | None = None) -> None:
    keys = list(keys)
    if not keys:
        return
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute(f"UPDATE server_alarms SET emailed_at = ? WHERE key IN ({', '.join('?' for _ in keys)})",
                     (now_iso(moment), *keys))


def due_for_email(event: dict[str, Any], *, moment: datetime | None = None) -> bool:
    """Whether an alarm raised now is emailed: not when it was emailed less than EMAIL_EVERY_SECONDS ago. A clearing is
    emailed when its raising was."""
    if event['event'] == 'cleared':
        return bool(event.get('emailed_at'))
    emailed = event.get('emailed_at') or ''
    if not emailed:
        return True
    try:
        last = datetime.fromisoformat(emailed)
    except ValueError:
        return True
    return ((moment or datetime.now(timezone.utc)) - last).total_seconds() >= EMAIL_EVERY_SECONDS


def overview(repository: Any) -> list[dict[str, Any]]:
    """Every alarm with its threshold, its last figure and whether it is raised, for Super Admin and the status panel."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        states = _states(conn)
    rows = []
    for rule in RULES:
        state = states.get(rule.key) or {}
        value = state.get('value')
        rows.append({'key': rule.key, 'label': rule.label, 'severity': rule.severity, 'description': rule.description,
                     'threshold': threshold_text(rule), 'value': value_text(rule, value) if value is not None else '–',
                     'status': status_text(rule, value, bool(state.get('raised')), int(state.get('under_count') or 0)),
                     'clearing': bool(state.get('raised')) and value is not None and value <= rule.threshold,
                     'raised': bool(state.get('raised')), 'raised_at': state.get('raised_at') or '',
                     'cleared_at': state.get('cleared_at') or '', 'checked_at': state.get('checked_at') or ''})
    return rows


def raised(repository: Any) -> list[dict[str, Any]]:
    return [row for row in overview(repository) if row['raised']]


def samples(repository: Any, *, hours: int = 24) -> list[dict[str, Any]]:
    """The samples of the last ``hours``, oldest first."""
    since = now_iso(datetime.now(timezone.utc) - timedelta(hours=hours))[:16]
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT sampled_at, figures FROM server_samples WHERE sampled_at >= ? ORDER BY sampled_at', (since,)).fetchall()
    return [{'minute': str(row[0]), **json.loads(str(row[1]) or '{}')} for row in rows]
