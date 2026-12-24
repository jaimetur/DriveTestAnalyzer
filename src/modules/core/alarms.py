"""Alarms of the server (phase F7 of the high-concurrency architecture, ticket #244).

Every minute one process of the server (it holds the lock ``alarms``) checks the figures of the server against the goals
of the architecture and keeps a sample of them:

- thresholds, persistence and delivery are set in Super Admin;
- warnings stay in the application and only critical incidents can send alerts;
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

from src.modules.core import request_metrics, user_actions

RAISE_AFTER = 3
CLEAR_AFTER = 3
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
    group: str = ''
    slow: int = 0
    # Raised at the first check (what it tells was waited for already).
    at_once: bool = False
    # Counts what happened in the last hour: each event has an email of its own (see access_guard).
    events: bool = False


def _requests(figures: dict[str, Any]) -> dict[str, Any]:
    requests = figures.get('requests') or {}
    return requests if int(requests.get('count') or 0) >= MIN_REQUESTS else {}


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


def _happened(figures: dict[str, Any], key: str) -> float | None:
    value = (figures.get('security') or {}).get(key)
    return None if value is None else float(value)


SERVICE_RULES = (
    Rule('server_errors', 'Server errors', 2.0, '%', 'critical', _errors,
         f'Requests users made in the last {WINDOW_MINUTES} minutes that ended in a server error.'),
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
    Rule('control', 'The control process does not answer', 0.5, '', 'critical', lambda f: 1.0 if f.get('stand_in') else 0.0,
         'The web process that runs the administration, the schedules and the alarms is down: another one stands in for it.', at_once=True),
    Rule('disk', 'Disk used', 85.0, '%', 'critical', lambda f: _percent(f, 'disk', 'percent'),
         'The data disk of the server is filling up.'),
    Rule('memory', 'Memory used', 90.0, '%', 'critical', lambda f: _percent(f, 'memory', 'machine_percent'),
         'The memory of the server is nearly used up.'),
    Rule('redis_evictions', 'Redis removing values for room', 100.0, '/min', 'warning', _evicted,
         'Redis is full and removes the oldest values to keep new ones: the cache is too small for what is kept.'),
    Rule('attacks', 'Addresses attacking the server', 0.0, 'in the last hour', 'critical', lambda f: _happened(f, 'attacks'),
         'An address tried many passwords or keys, looked for weaknesses or flooded the server, and was banned.', at_once=True, events=True),
    Rule('sign_in_locked', 'Usernames locked', 0.0, 'in the last hour', 'warning', lambda f: _happened(f, 'sign_in_locked'),
         'Several wrong passwords in a row locked the sign-in of a username.', at_once=True, events=True),
)

POLICY_KEY = 'server_alarm_policy_v2'
# The settings saved when only some of the types had p95 and p99 (read once more, never written: see _from_first_policy).
FIRST_POLICY_KEY = 'server_alarm_policy_v1'
# The types of request, each judged by its p95 and its p99.
# The response times of the status bar, kept in Redis for a few seconds (see bar_times).
BAR_TIMES_KEY = 'status-bar-times'
BAR_TIMES_SECONDS = 10
GROUPS = {'interactive': 'Interactions', 'analytical': 'Calculations', 'heavy': 'Heavy work'}
# (The background jobs a user launches are calculations or heavy work too, see job_times.)
# How the status panel and the last 24 hours name each type: its name, what it holds in two words and in one line.
TYPE_NAMES = {'interactive': ('Interactions', 'pages, filters, …', 'pages, filters, opening a call, …'),
              'analytical': ('Calculations', 'Scoring, maps, …', 'Scoring, Network Insights, maps, …'),
              'heavy': ('Heavy work', 'reports, exports, …', 'reports, exports, PPT, CDR processing, backups, …')}
METRICS = ('p95', 'p99')
# Of each type and percentile: the goal, the warning (3 times the goal) and the critical limit (6 times), in seconds; the requests
# needed in WINDOW_MINUTES to judge it, and how many of them over the limit.
PARTS = ('goal', 'warning', 'critical', 'min', 'slow')
TIMES = {('interactive', 'p95'): (1, 3, 6, 20, 3), ('interactive', 'p99'): (5, 15, 30, 50, 3),
         ('analytical', 'p95'): (10, 30, 60, 5, 2), ('analytical', 'p99'): (30, 90, 180, 5, 2),
         ('heavy', 'p95'): (10, 30, 60, 2, 2), ('heavy', 'p99'): (30, 90, 180, 2, 2)}
# The limits offered in the settings; any other from MIN_LIMIT to MAX_LIMIT can be written.
LIMITS = [0.25, 0.5, 0.75, 1, 2, 3, 5, 6, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300]
MIN_LIMIT, MAX_LIMIT = 0.1, 900
FIELDS = {
    # (Each check looks at the last WINDOW_MINUTES: a single burst is in as many checks in a row, and raises nothing.)
    'persistence': ('Latency checks to raise', WINDOW_MINUTES + 1),
    'other': ('Other checks to raise', 3),
    'recovery': ('Checks to clear', 3),
    'reminder': ('Reminder interval (minutes)', 120),
    'grouping': ('Group recurrences within (minutes)', 15),
}
DEFAULTS = {**{f'{group}_{metric}_{part}': value for (group, metric), values in TIMES.items() for part, value in zip(PARTS, values)},
            **{key: value for key, (_, value) in FIELDS.items()}}


def _from_first_policy(saved):
    """The settings saved with the names of before, with those of now."""
    names = {'p95_goal': 'interactive_p95_goal', 'p95_warning': 'interactive_p95_warning', 'p95': 'interactive_p95_critical',
             'p95_min': 'interactive_p95_min', 'interactive_min': 'interactive_p99_min', 'analytical_min': 'analytical_p99_min',
             **{f'{group}_{part}': f'{group}_p99_{part}' for group in GROUPS for part in ('goal', 'warning', 'critical', 'slow')}}
    found = {names.get(key, key): value for key, value in saved.items()}
    if 'interactive_slow' in saved:
        found['interactive_p95_slow'] = saved['interactive_slow']
    return found


def policy(repository):
    stored = repository.get_application_state(POLICY_KEY)
    saved = json.loads(stored) if stored else _from_first_policy(json.loads(repository.get_application_state(FIRST_POLICY_KEY) or '{}'))
    found = {**DEFAULTS, 'daily': False, 'muted': [], 'overrides': '', **saved}
    for group, metric in TIMES:
        name = f'{group}_{metric}_'
        # (Settings saved before all of them existed may cross the usual ones.)
        if found[name + 'warning'] >= found[name + 'critical']:
            found[name + 'warning'] = _number(found[name + 'critical'] / 2)
        if found[name + 'goal'] >= found[name + 'warning']:
            found[name + 'goal'] = _number(found[name + 'warning'] / 3)
    return found


def _number(value):
    value = round(float(value), 2)
    return int(value) if value == int(value) else value


def goals_ms(config, group='interactive'):
    """The goals of p95 and p99 of a type of requests, in milliseconds."""
    return round(config[f'{group}_p95_goal'] * 1000), round(config[f'{group}_p99_goal'] * 1000)


def exceptions(config):
    """The requests judged as another type than theirs: (type, address) of each."""
    return [tuple(line.split(maxsplit=1)) for line in config['overrides'].splitlines() if line.strip()]


def times_now(repository, config):
    """The response times of the last sample for each type and percentile, with its level: {interactive_p95: {text, level}}."""
    latest = samples(repository, hours=1)[-1:]
    groups = (latest[0].get('groups') or {}) if latest else {}
    found = {}
    for group, metric in TIMES:
        value = (groups.get(group) or {}).get(metric + '_ms')
        if value is not None:
            found[f'{group}_{metric}'] = {'text': f'{value:.0f} ms' if value < 1000 else f'{value / 1000:.1f} s',
                                          'level': time_level(value, config, group, metric)}
    return found


def level(milliseconds, goal, warning, critical):
    """How a response time stands against its goal (ms) and the limits of its alarms (s)."""
    if milliseconds >= critical * 1000:
        return 'critical'
    if milliseconds >= warning * 1000:
        return 'warning'
    return 'goal' if milliseconds < goal else 'above-goal'


def time_level(milliseconds, config, group='interactive', metric='p95'):
    name = f'{group}_{metric}_'
    return level(milliseconds, config[name + 'goal'] * 1000, config[name + 'warning'], config[name + 'critical'])


def hour_levels(hour, config):
    """The level of each figure of an hour, with the limits of the alarms: ``goal``, ``above-goal``, ``warning`` or
    ``critical``, and '' for one without figure."""
    limits = {rule.key: rule.threshold for rule in rules(config)}

    def against(value, limit, near):
        return '' if value is None else 'critical' if value >= limit else 'above-goal' if value >= near else 'goal'

    errors = 100 * hour['errors'] / hour['requests'] if hour['requests'] else None
    times = {}
    for group, metric in TIMES:
        value = ((hour.get('groups') or {}).get(group) or {}).get(metric)
        times[f'{group}_{metric}'] = '' if value is None else time_level(value, config, group, metric)
    return {
        **times,
        'errors': '' if errors is None else 'critical' if errors > limits['server_errors'] else 'above-goal' if errors else 'goal',
        # (The CPU has no alarm: from 90% the server has no room left.)
        'cpu': '' if hour['cpu'] is None else 'warning' if hour['cpu'] >= 90 else 'above-goal' if hour['cpu'] >= 70 else 'goal',
        'memory': against(hour['memory'], limits['memory'], limits['memory'] - 15),
        'disk': against(hour['disk'], limits['disk'], limits['disk'] - 15),
        'wait': '' if hour['wait'] is None else 'warning' if hour['wait'] > limits['interactive_wait'] else 'goal',
    }


def goals(stats, config, group='interactive'):
    """The goals of the response times of a type of requests as the status panel shows them: the time of each percentile and
    the share of the requests within its goal, coloured by the limits of its alarms (without requests, no time nor level)."""
    found = []
    for percent, goal in zip((95, 99), goals_ms(config, group)):
        warning, critical = (config[f'{group}_p{percent}_{part}'] for part in ('warning', 'critical'))
        value = stats.get(f'p{percent}_ms')
        found.append({'percent': percent, 'value_ms': value, 'goal_ms': goal, 'warning_ms': warning * 1000,
                      'critical_ms': critical * 1000, 'level': '' if value is None else level(value, goal, warning, critical),
                      'within_percent': stats['within'].get(str(goal))})
    return found


def bar_times(repository):
    """The times of the user actions of the last 15 minutes for the status bar of the header: the p95 and p99 of each type
    with their levels, and ``level``, the worst of both, as its card in the panel. Shared by every process for
    BAR_TIMES_SECONDS: each open page of an administrator asks for them every few seconds."""
    from src.modules.core import shared_cache
    kept = shared_cache.get_json(BAR_TIMES_KEY)
    if isinstance(kept, dict):
        return kept
    config = policy(repository)
    found = {}
    for group, figures in user_actions.recent(15)['types'].items():
        stats = {key: figures[key] for key in ('count', 'p95_ms', 'p99_ms')}
        levels = ['' if stats[f'{metric}_ms'] is None else time_level(stats[f'{metric}_ms'], config, group, metric) for metric in ('p95', 'p99')]
        found[group] = {**stats, 'p95_level': levels[0], 'p99_level': levels[1],
                        'level': max(levels, key=('', 'goal', 'above-goal', 'warning', 'critical').index)}
    shared_cache.set_json(BAR_TIMES_KEY, found, BAR_TIMES_SECONDS)
    return found


def parse_policy(data):
    result = {}
    for (group, metric) in TIMES:
        name, label = f'{group}_{metric}_', f'{GROUPS[group]} ({metric})'
        for part in PARTS:
            try:
                value = float(str(data.get(name + part, '')).strip().replace(',', '.'))
            except ValueError:
                raise ValueError(f'{label}: write a number in every field.') from None
            if part in ('min', 'slow'):
                if not 1 <= value <= 100000 or value != int(value):
                    raise ValueError(f'{label}: the requests are a whole number, 1 or more.')
            elif not MIN_LIMIT <= value <= MAX_LIMIT:
                raise ValueError(f'{label}: a time goes from {MIN_LIMIT} to {MAX_LIMIT} s.')
            result[name + part] = _number(value)
        if not result[name + 'goal'] < result[name + 'warning'] < result[name + 'critical']:
            raise ValueError(f'{label}: the goal must be lower than the warning, and the warning lower than the critical limit.')
        if result[name + 'slow'] > result[name + 'min']:
            raise ValueError(f'{label}: the requests over the limit cannot be more than the requests needed.')
    for key, (label, _) in FIELDS.items():
        value = int(data.get(key, ''))
        if not 1 <= value <= 1440:
            raise ValueError(f'{label} is outside the allowed range.')
        result[key] = value
    overrides = str(data.get('overrides', '')).strip()
    if len(overrides) > 4000:
        raise ValueError('There are too many exceptions: at most 4000 characters.')
    for line in overrides.splitlines():
        if line.strip():
            parts = line.split(maxsplit=1)
            if len(parts) != 2 or parts[0] not in GROUPS or not parts[1].startswith(('/', 'GET /', 'POST /', 'PUT /', 'DELETE /', 'PATCH /', 'JOB ')):
                raise ValueError('Each exception needs a type (interactive, analytical or heavy) and the address of a request.')
    return dict(result, overrides=overrides, daily=bool(data.get('daily')),
                muted=[r.key for r in RULES if not data.get('email_' + r.key)])


def judged(figures):
    """The figures of each type that the alarms judge: without the background jobs, whose time is that of their data (a CDR takes
    minutes to process with the server in perfect health). Those have the alarms of the jobs that wait."""
    requests = figures.get('requests') or {}
    return requests.get('answers') or requests.get('groups') or {}


def latency_rule(config, group, metric, severity):
    name = f'{group}_{metric}_'
    limit, minimum, slow = config[name + severity], config[name + 'min'], config[name + 'slow']
    key = ('response_' + metric if group == 'interactive' else group + '_' + metric) + ('_warning' if severity == 'warning' else '')

    def measure(figures):
        stats = judged(figures).get(group)
        if not stats or stats['count'] < minimum:
            return None
        return stats[metric + '_ms'] / 1000

    return Rule(key, f'Response times ({metric}) · {group.title()} · {severity.title()}', limit, 's', severity, measure,
                f'{GROUPS[group]}, last {WINDOW_MINUTES} minutes. At least {minimum} requests, {slow} of them over the limit.', group, slow)


def rules(config):
    return (*(latency_rule(config, group, metric, severity) for group, metric in TIMES for severity in ('critical', 'warning')),
            *SERVICE_RULES)


def email_panels():
    """The alarms that can send an email, by severity: the response times, in the same order in both, and those of the server."""
    return [{'severity': severity,
             'times': [{'key': latency_rule(DEFAULTS, group, metric, severity).key, 'label': f'{GROUPS[group]} · {metric}'} for group, metric in TIMES],
             'server': [{'key': rule.key, 'label': rule.label} for rule in SERVICE_RULES if rule.severity == severity]}
            for severity in ('warning', 'critical')]


RULES = rules(DEFAULTS)
RULES_BY_KEY = {rule.key: rule for rule in RULES}


def now_iso(moment: datetime | None = None) -> str:
    # (In UTC: the samples are ordered and pruned by this text.)
    return (moment or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec='seconds')


def value_text(rule: Rule, value: float | None) -> str:
    """A figure as a person reads it (2.1 s, 87%, down)."""
    if value is None:
        return '–'
    if rule.events:
        return f'{value:g} {rule.unit}'
    if rule.unit == '':
        return 'down' if value >= rule.threshold else 'up'
    if rule.unit == 's':
        return f'{value / 60:.1f} min' if value >= 120 else f'{value:.1f} s' if value >= 10 else f'{value:.2f} s'
    if rule.unit == '%':
        return f'{value:.1f}%'
    return f'{value:,.0f} a minute' if rule.unit == '/min' else f'{value:g} {rule.unit}'


def threshold_text(rule: Rule) -> str:
    if rule.events:
        return f'any {rule.unit}'
    if rule.group:
        return f'at least {value_text(rule, rule.threshold)}'
    return 'not answering' if rule.unit == '' else f'over {value_text(rule, rule.threshold)}'


def status_text(rule: Rule, value: float | None, raised: bool, under_count: int, recovery: int = CLEAR_AFTER) -> str:
    """What a raised alarm says beside its name: its figure now and the limit, and, once its figure is back under the
    limit, that it is clearing (it stays raised until CLEAR_AFTER checks in a row under it)."""
    if value is None:
        return ''
    if rule.events:
        return value_text(rule, value)
    if rule.unit == '':
        return 'not answering' if value >= rule.threshold else f'answering again: back to normal within {recovery - under_count} min'
    figure, limit = value_text(rule, value), value_text(rule, rule.threshold)
    if rule.group and value >= rule.threshold:
        return f'{figure} now, at or above the limit of {limit}'
    if raised and value <= rule.threshold:
        return f'{figure} now, under the limit of {limit}: back to normal within {max(1, recovery - under_count)} min'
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


def step(state: dict[str, Any], value: float | None, threshold: float, *, persistence=RAISE_AFTER, recovery=CLEAR_AFTER, eligible=True, inclusive=False) -> tuple[dict[str, Any], str]:
    """One check of an alarm: its new state and what happened ('raised', 'cleared' or '').

    Over its threshold RAISE_AFTER checks in a row it is raised; raised, it is cleared once under it CLEAR_AFTER checks in a
    row. A check with nothing to judge (no figure) keeps the counts as they were."""
    state = dict(state)
    if value is None:
        return state, ''
    state['value'] = value
    # (A service down is 1 against a threshold of 0.5; up, 0.)
    if eligible and (value >= threshold if inclusive else value > threshold):
        state['over_count'] = int(state.get('over_count') or 0) + 1
        state['under_count'] = 0
    else:
        state['under_count'] = int(state.get('under_count') or 0) + 1
        state['over_count'] = 0
    if not state.get('raised') and state['over_count'] >= persistence:
        state['raised'] = 1
        return state, 'raised'
    if state.get('raised') and state['under_count'] >= recovery:
        state['raised'] = 0
        return state, 'cleared'
    return state, ''


def _states(conn: Any) -> dict[str, dict[str, Any]]:
    columns = ('key', 'raised', 'over_count', 'under_count', 'value', 'raised_at', 'cleared_at', 'emailed_at', 'checked_at')
    rows = conn.execute(f"SELECT {', '.join(columns)} FROM server_alarms").fetchall()
    return {str(row[0]): dict(zip(columns, tuple(row))) for row in rows}


def elapsed(now, previous):
    return (datetime.fromisoformat(now) - datetime.fromisoformat(previous)).total_seconds()


def check(repository: Any, figures: dict[str, Any], *, moment: datetime | None = None) -> list[dict[str, Any]]:
    """Check every alarm against ``figures``, keep their state and a sample of the figures, and return the alarms raised
    or cleared now (each with its rule, value and what happened)."""
    when = now_iso(moment)
    config = figures.get("policy") or policy(repository)
    events = []
    with repository.global_connection() as conn:
        ensure_schema(conn)
        states = _states(conn)
        # Older versions kept emailed_at even after sending the recovery.
        if 'response_p99_warning' not in states:
            for key, old in states.items():
                if not old['raised']:
                    old['emailed_at'] = ''
                if key in ('response_p95', 'response_p99'):
                    old.update(over_count=0, under_count=0)
        for rule in rules(config):
            previous = states.get(rule.key) or {'key': rule.key, 'raised': 0, 'over_count': 0, 'under_count': 0}
            value = rule.value(figures)
            eligible = value is None or not rule.slow or request_metrics.above(
                judged(figures)[rule.group], rule.threshold) >= rule.slow
            if rule.group and previous.get('checked_at') and elapsed(when, previous['checked_at']) > 90:
                previous.update(over_count=0, under_count=0)
            state, happened = step(previous, 0 if rule.group and value is None else value, rule.threshold,
                                   persistence=1 if rule.at_once else config['persistence' if rule.group else 'other'],
                                   recovery=config['recovery'], eligible=eligible,
                                   inclusive=bool(rule.group))
            state['value'] = value
            notified = state.get('emailed_at') or ''
            if happened == 'raised' and notified and state.get('cleared_at') and elapsed(
                    when, state['cleared_at']) >= (config['grouping'] + state['over_count'] - 1) * 60:
                notified = state['emailed_at'] = ''
            notify = rule.key not in config['muted'] and not rule.events
            if notified and not state['raised'] and not notify:
                state['emailed_at'] = ''
            if not happened and notified and notify:
                if state['raised'] and value is not None and state['over_count'] and elapsed(when, notified) >= config['reminder'] * 60:
                    happened = 'reminder'
                elif not state['raised'] and not state['over_count'] and state.get('cleared_at') and elapsed(when, state['cleared_at']) >= config['grouping'] * 60:
                    happened = 'recovery'
            state['checked_at'] = when
            if happened == 'raised':
                state['raised_at'] = when
            elif happened == 'cleared':
                state['cleared_at'] = when
            conn.execute(
                'INSERT INTO server_alarms (key, raised, over_count, under_count, value, raised_at, cleared_at, emailed_at, checked_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET raised = excluded.raised, '
                'over_count = excluded.over_count, under_count = excluded.under_count, value = excluded.value, '
                'raised_at = excluded.raised_at, cleared_at = excluded.cleared_at, emailed_at = excluded.emailed_at, checked_at = excluded.checked_at',
                (rule.key, int(state.get('raised') or 0), int(state.get('over_count') or 0), int(state.get('under_count') or 0),
                 state.get('value'), state.get('raised_at') or '', state.get('cleared_at') or '', state.get('emailed_at') or '',
                 when))
            if happened:
                events.append({'key': rule.key, 'rule': rule, 'event': happened, 'value': state.get('value'),
                               'send': notify and (happened in ('reminder', 'recovery') or (happened == 'raised' and not notified)),
                               'emailed_at': state.get('emailed_at') or '', 'raised_at': state.get('raised_at') or ''})
        minute = when[:16]
        kept = conn.execute('SELECT figures FROM server_samples WHERE sampled_at = ?', (minute,)).fetchone()
        if kept and figures.get('actions') is not None:
            # (Another check of the same minute, after a restart: the actions it counted are not counted again.)
            figures = {**figures, 'actions': user_actions.add_up([json.loads(str(kept[0]) or '{}').get('actions'), figures['actions']])}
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
        **{key: requests[key] for key in ('automatic', 'visitors') if requests.get(key)},
        # (With the times of the requests, so that an hour is judged by all of its own, see hour_times.)
        'groups': {name: {**{k: v for k, v in stats.items() if k != 'histogram'},
                          **({'times': times} if (times := request_metrics.sparse(stats.get('histogram') or [])) else {})}
                   for name, stats in requests.get('groups', {}).items()},
        'cpu': (figures.get('cpu') or {}).get('machine_percent'),
        'memory': (figures.get('memory') or {}).get('machine_percent'),
        'disk': (figures.get('disk') or {}).get('percent'),
        'jobs': figures.get('jobs') or {},
        'redis': {key: (figures.get('redis') or {}).get(key) for key in ('used_bytes', 'max_bytes', 'evicted_per_minute')},
        'users': figures.get('users'),
        # (What the users did, by the hour it ended: each action in one sample only, see user_actions.)
        **({'actions': figures['actions']} if figures.get('actions') is not None else {}),
    }


def hour_slowest(samples: Iterable[dict[str, Any]]) -> dict[tuple[str, str], int]:
    """The slowest request (milliseconds) of each hour ('2026-12-21T07') and type. An hour with samples kept before they
    had it has none: only part of its requests would be known."""
    found: dict[tuple[str, str], int] = {}
    unknown: set[tuple[str, str]] = set()
    for sample in samples:
        for group, stats in (sample.get('groups') or {}).items():
            if stats.get('max_ms') is not None:
                key = (str(stats['max_at'])[:13], group)
                found[key] = max(found.get(key, 0), stats['max_ms'])
            elif stats.get('count'):
                unknown.add((sample['minute'][:13], group))
    return {key: value for key, value in found.items() if key not in unknown}


def hour_times(rows: Iterable[dict[str, Any]], group: str = 'interactive', slowest: float | None = None) -> dict[str, float | None]:
    """The p95 and p99 of a type of request over all of its requests in some samples (an hour of them). Each request is in
    the WINDOW_MINUTES samples that follow it, so adding them up changes no percentile. The samples kept before they had the
    times of their requests only give the worst of their 5-minute windows, where one slow request of ten is the p95.
    ``slowest``: the slowest request of the hour (see hour_slowest), which neither is above."""
    stats = [found for row in rows if (found := (row.get('groups') or {}).get(group))]
    histogram: dict[str, float] = {}
    for item in stats:
        for bound, count in (item.get('times') or {}).items():
            histogram[bound] = histogram.get(bound, 0) + count
    # (Of an hour with samples of both kinds, those with times.)
    stats = [item for item in stats if item.get('times')] or stats
    found: dict[str, float | None] = {}
    for metric in METRICS:
        # (No percentile of the hour is above the slowest of its windows: the bounds of a bucket may be far apart.)
        most = max((item['p99_ms'] if histogram else item[metric + '_ms'] for item in stats
                    if item.get('p99_ms' if histogram else metric + '_ms') is not None), default=None)
        value = request_metrics.percentile_of(histogram, int(metric[1:]) / 100) if histogram else most
        limits = [limit for limit in (most, slowest) if limit is not None]
        found[metric] = None if value is None else min(value, *limits)
    return found


def mark_emailed(repository: Any, keys: Iterable[str], *, recovered=False, moment: datetime | None = None) -> None:
    keys = list(keys)
    if not keys:
        return
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute(f"UPDATE server_alarms SET emailed_at = ? WHERE key IN ({', '.join('?' for _ in keys)})",
                     ('' if recovered else now_iso(moment), *keys))


def overview(repository: Any) -> list[dict[str, Any]]:
    """Every alarm with its threshold, its last figure and whether it is raised, for Super Admin and the status panel."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        states = _states(conn)
    config = policy(repository)
    rows = []
    for rule in rules(config):
        state = states.get(rule.key) or {}
        value = state.get('value')
        clearing = bool(state.get('raised') and state.get('under_count'))
        status = status_text(rule, value, bool(state.get('raised')), int(state.get('under_count') or 0), config['recovery'])
        if clearing and (value is None or value > rule.threshold):
            status = 'Insufficient qualifying requests to sustain this alarm'
        rows.append({'key': rule.key, 'label': rule.label, 'severity': rule.severity, 'description': rule.description,
                     'threshold': threshold_text(rule), 'value': value_text(rule, value) if value is not None else '–',
                     'status': status,
                     'clearing': clearing,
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
