"""What the users do, counted by action and not by request to the server (ticket #304).

An action is a click, a key that starts something or a page opened, with everything it makes the server do: its requests
and the background jobs they launch. The pages say which requests are of the same action (the header ``X-User-Action``,
see app.js); those that cannot say it (a page, an image, a form, a file) are told by when they came and from whom.

Each process notes its requests and adds them to Redis every few seconds; once a minute the process that checks the
alarms (``collect``) puts together those of the same action and, when nothing of it is left to end, counts it once: of
the type of its heaviest part, with the time from its first request until its last answer or the end of its jobs. The
sample of that minute keeps it by the hour it ended, and those of the last minutes are kept one by one for the status
panel (``recent``). The requests are still measured apart (request_metrics): the alarms judge them. Only what a page asks by itself is of no action; of who has not signed in, only the pages opened count.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from typing import Any, Iterable

from src.modules.core import request_metrics

LOGGER = logging.getLogger(__name__)
HEADER = 'x-user-action'
# What the header says before anything is clicked: the request is of the page itself.
OPEN = 'open'
# Nothing of an action for this long, and nothing of it running: it ended.
SETTLE_SECONDS = 30.0
# What ended just now waits for the next check: the notes of another process may still be on their way.
ARRIVAL_SECONDS = 2 * request_metrics.FLUSH_SECONDS
# A pause longer than this ends the time of an action: what the page asks later (a list read as it is scrolled) is of
# the same action, but nobody was waiting meanwhile.
PAUSE_SECONDS = 2.0
# A page that opens this soon after a redirect or a change saved is part of the same action.
FOLLOWS_SECONDS = 1.5
# A request that does not say its action is of the one its user has just made, this soon after it.
SAME_SECONDS = 1.0
# The jobs of a request still running wait this long for it, which is what says who asked.
REQUEST_SECONDS = 900.0
# A job lost (cancelled in the queue, or a server restarted) does not keep its action waiting forever.
JOB_WAIT_SECONDS = 6 * 3600.0
TYPES = ('interactive', 'analytical', 'heavy')
NOTES_KEY, STATE_KEY, RECENT_KEY = 'user-actions-notes', 'user-actions-open', 'user-actions-recent'
KEEP_SECONDS = 24 * 3600
MOST_NOTES = 200_000
# The actions ended lately, for the status panel: at most these, for this long.
MOST_RECENT, RECENT_SECONDS = 20_000, 3600

_guard = threading.Lock()
_pending: list[dict[str, Any]] = []
_running: dict[str, tuple[int, float]] = {}
# (Without Redis, what this process keeps between two checks.)
_local_notes: list[dict[str, Any]] = []
_local_state: list[dict[str, Any]] = []
_local_recent: list[list[Any]] = []
_KEY = re.compile(r'([a-z0-9]{8,32})\.(\d{1,9})')
_PARTS = ('image/', 'font/', 'text/css', 'text/javascript', 'application/javascript', 'video/', 'audio/')


def begin(header: str) -> tuple[str, str, int]:
    """The action a request says it is of: its key (one of its own when it says none), how it is known and the seconds
    since the action began in the page."""
    found = _KEY.fullmatch(header)
    key, how, age = (found[1], 'id', int(found[2])) if found else (uuid.uuid4().hex, OPEN if header == OPEN else '', 0)
    with _guard:
        count, since = _running.get(key, (0, time.time()))
        _running[key] = (count + 1, since)
    return key, how, age


def end(action: tuple[str, str, int], *, method: str, route: str, status: int, seconds: float, username: str, address: str,
        signed_in: bool, counted: bool, launched: bool = False, content_type: str = '', attachment: bool = False,
        navigates: bool = False, embedded: bool = False) -> None:
    """The request ended. ``counted``: it is not one the page makes by itself."""
    key, how, age = action
    page = method == 'GET' and content_type.startswith('text/html') and not route.startswith('/api/')
    if not how:
        how = ('part' if embedded or content_type.startswith(_PARTS) else 'file' if attachment else
               'page' if page or navigates or 300 <= status < 400 else 'plain')
    now = time.time()
    note = {'k': key, 'h': how, 'o': age, 's': round(now - max(0.0, seconds), 3), 'e': round(now, 3), 'u': username, 'a': address,
            'r': f"{request_metrics.LAUNCHED if launched else ''}{method} {route}", 'in': int(signed_in),
            'p': int(page and status < 400), 'c': int(method != 'GET' or 300 <= status < 400)}
    with _guard:
        count, since = _running.get(key, (1, now))
        if count > 1:
            _running[key] = (count - 1, since)
        else:
            _running.pop(key, None)
    if counted:
        _note(note)


def job_queued(key: str) -> None:
    """The action queued a background job: it goes on until the job ends."""
    if key:
        _note({'k': key, 'j': 1, 'e': round(time.time(), 3)})


def job_ended(key: str, route: str = '', waited: float = 0.0) -> None:
    """A job of the action ended (``route``: that of its count, none for one that is not counted). ``waited``: how long it
    waited for a person, which is not time of the action."""
    if key:
        _note({'k': key, 'j': -1, 'e': round(time.time(), 3), 'r': route, 'w': round(waited, 3)})


def _note(note: dict[str, Any]) -> None:
    with _guard:
        _pending.append(note)
        if len(_pending) > MOST_NOTES:
            del _pending[:MOST_NOTES // 2]
    request_metrics.start_flusher()


def flush() -> None:
    """Add the notes of this process to those of the server, with the actions that have a request running for long."""
    from src.modules.core import shared_cache
    now = time.time()
    with _guard:
        notes = list(_pending)
        _pending.clear()
        notes += [{'k': key, 'b': 1, 'e': round(now, 3)} for key, (_count, since) in _running.items()
                  if now - since > request_metrics.FLUSH_SECONDS]
    if not notes:
        return
    if not shared_cache.available():
        if not shared_cache.configured():
            with _guard:
                _local_notes.extend(notes)
                del _local_notes[:-MOST_NOTES]
        return
    try:
        key = shared_cache.KEY_PREFIX + NOTES_KEY
        pipe = shared_cache.client().pipeline(transaction=False)
        pipe.rpush(key, *[json.dumps(note, separators=(',', ':')) for note in notes])
        pipe.ltrim(key, -MOST_NOTES, -1)
        pipe.expire(key, KEEP_SECONDS)
        pipe.execute()
    except Exception:  # noqa: BLE001 - the actions of a few seconds
        shared_cache._failed()  # noqa: SLF001


def collect(overrides: str = '', now: float | None = None) -> dict[str, dict[str, Any]] | None:
    """The actions ended since the last check, by the hour ('2026-12-23T19') they ended: of each type how many, their times
    (as request_metrics.sparse) and the slowest, and the pages opened without signing in (``visits``). None when Redis does
    not answer. (Only the process that checks the alarms calls it: what it returns is not returned again.)"""
    from src.modules.core import shared_cache
    flush()
    now = time.time() if now is None else now
    if not shared_cache.configured():
        with _guard:
            notes = list(_local_notes)
            _local_notes.clear()
        ended, _local_state[:] = settle(_local_state, notes, now)
        with _guard:
            _local_recent.extend(outcomes(ended, overrides))
            del _local_recent[:-MOST_RECENT]
        return tally(ended, overrides)
    if not shared_cache.available():
        return None
    try:
        client = shared_cache.client()
        notes_key, state_key = shared_cache.KEY_PREFIX + NOTES_KEY, shared_cache.KEY_PREFIX + STATE_KEY
        raw = client.lrange(notes_key, 0, -1)
        ended, left = settle(json.loads(client.get(state_key) or '[]'), [json.loads(note) for note in raw], now)
        pipe = client.pipeline(transaction=True)
        pipe.ltrim(notes_key, len(raw), -1)
        pipe.set(state_key, json.dumps(left, separators=(',', ':')), ex=KEEP_SECONDS)
        if found := outcomes(ended, overrides):
            recent_key = shared_cache.KEY_PREFIX + RECENT_KEY
            pipe.rpush(recent_key, *[json.dumps(item, separators=(',', ':')) for item in found])
            pipe.ltrim(recent_key, -MOST_RECENT, -1)
            pipe.expire(recent_key, RECENT_SECONDS)
        pipe.execute()
        return tally(ended, overrides)
    except Exception:  # noqa: BLE001 - the figures without them
        shared_cache._failed()  # noqa: SLF001
        LOGGER.warning('The actions of the users could not be counted', exc_info=True)
        return None


def settle(state: Iterable[dict[str, Any]], notes: Iterable[dict[str, Any]], now: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Put each note in its action: the actions that ended, and what is left for the next check (the open actions and the
    notes too recent to be placed)."""
    actions = [item for item in state if 'keys' in item]
    waiting = sorted([*(item for item in state if 'keys' not in item), *notes], key=lambda note: note.get('s', note['e']))
    left = [note for note in waiting if note['e'] > now - ARRIVAL_SECONDS]
    by_key = {key: action for action in actions for key in action['keys']}

    def latest(note: dict[str, Any], within: float | None = None, *, page: bool = False, changed: bool = False) -> dict[str, Any] | None:
        # The latest action of who asked for this. (By the address too after a change: signing in, there was no user yet.)
        found = None
        for action in actions:
            same = action['u'] == note['u'] if note['u'] and not (changed and not action['u']) else action['a'] == note['a']
            if (same and action['s'] <= note['s'] and (not page or action['p']) and (not changed or action['c'])
                    and (not changed or action['e'] <= note['s'] + 0.2)
                    and (within is None or note['s'] - action['e'] <= within) and (found is None or action['s'] >= found['s'])):
                found = action
        return found

    for note in waiting:
        if note['e'] > now - ARRIVAL_SECONDS:
            continue
        action = by_key.get(note['k'])
        if 'h' not in note:
            if action is not None:
                action['seen'] = max(action['seen'], note['e'])
                if 'j' in note:
                    action['jobs'] += note['j']
                    if note['j'] < 0 and note['r']:
                        action['routes'] = sorted({*action['routes'], note['r']})
                        action['waited'] += note['w']
                        action['done'] = max(action['done'], note['e'])
            elif 'j' in note and now - note['e'] < REQUEST_SECONDS:
                left.append(note)
            continue
        how = note['h']
        if action is None:
            if how == 'id':
                # (An action counted already: what its page asks long after it is of no other one.)
                if note['o'] > SETTLE_SECONDS / 2:
                    continue
            elif how in ('part', OPEN):
                action = latest(note, page=how == OPEN)
                if action is None:
                    continue
            elif how == 'page':
                action = latest(note, FOLLOWS_SECONDS, changed=True)
            else:
                action = latest(note, PAUSE_SECONDS if how == 'file' else SAME_SECONDS)
            if action is None:
                action = {'keys': [], 'u': note['u'], 'a': note['a'], 's': note['s'], 'e': note['e'], 'spans': [], 'routes': [], 'took': {}, 'page': '',
                          'in': 0, 'p': 0, 'c': 0, 'n': 0, 'jobs': 0, 'waited': 0.0, 'done': 0.0, 'seen': note['e']}
                actions.append(action)
            action['keys'].append(note['k'])
            by_key[note['k']] = action
        action.update(u=action['u'] or note['u'], s=min(action['s'], note['s']), c=note['c'], n=action['n'] + 1,
                      p=max(action['p'], note['p']), e=max(action['e'], note['e']), seen=max(action['seen'], note['e']))
        action['in'] = max(action['in'], note['in'])
        action['routes'] = sorted({*action['routes'], note['r']})
        # (What it is named by: the page it opened, or what took longest. An action begun by the version before has neither.)
        took = action.setdefault('took', {})
        took[note['r']] = max(took.get(note['r'], 0), round(note['e'] - note['s'], 3))
        if note['p']:
            action['page'] = note['r']
        spans: list[list[float]] = []
        for start, stop in sorted([*action['spans'], [note['s'], note['e']]]):
            if spans and start - spans[-1][1] <= PAUSE_SECONDS:
                spans[-1][1] = max(spans[-1][1], stop)
            else:
                spans.append([start, stop])
        action['spans'] = spans
    ended = []
    for action in actions:
        quiet = now - ARRIVAL_SECONDS - action['seen']
        if quiet > (JOB_WAIT_SECONDS if action['jobs'] > 0 else SETTLE_SECONDS):
            ended.append(action)
        else:
            left.append(action)
    return ended, left


def _seconds(action: dict[str, Any]) -> float:
    return max(action['spans'][0][1], action['done'] - action['waited']) - action['s']


def _new_hour() -> dict[str, Any]:
    return {'visits': 0, **{name: {'count': 0, 'times': {}, 'max_ms': 0} for name in TYPES}}


def outcomes(actions: Iterable[dict[str, Any]], overrides: str = '') -> list[list[Any]]:
    """Of each action that counts: when it ended, its type ('visits' for a page opened without signing in), its milliseconds
    and the route it is named by (the job it launched, the page it opened, or its request that took longest)."""
    found = []
    for action in actions:
        if not action['in'] and not action['p']:
            continue
        kinds = {route: request_metrics.category(route, overrides) for route in action['routes']}
        kind = next(name for name in reversed(TYPES) if name in kinds.values())
        its = [route for route in action['routes'] if kinds[route] == kind]
        jobs = [route for route in its if route.startswith(request_metrics.JOB + ' ')]
        took = action.get('took') or {}
        route = jobs[0] if jobs else action['page'] if action.get('page') in its else max(its, key=lambda name: took.get(name, 0))
        found.append([round(max(action['spans'][0][1], action['done']), 3), kind if action['in'] else 'visits',
                      round(max(0.0, _seconds(action) * 1000)), route])
    return found


def recent(minutes: int = 15, *, goals: dict[str, tuple[int, ...]] | None = None, slowest: int = 3,
           describe: Any = None, now: float | None = None) -> dict[str, Any]:
    """The actions ended in the last ``minutes``, for the status panel and bar: how many (``count``), the pages opened without
    signing in (``visits``) and, of each type, how many, their p95 and p99, the share within its ``goals`` (milliseconds),
    minute by minute, and what took longest on average. An action is here once it is counted, a minute or two after it ends."""
    from src.modules.core import shared_cache
    now = time.time() if now is None else now
    kept: list[list[Any]] = []
    if not shared_cache.configured():
        with _guard:
            kept = list(_local_recent)
    elif shared_cache.available():
        try:
            kept = [json.loads(item) for item in shared_cache.client().lrange(shared_cache.KEY_PREFIX + RECENT_KEY, 0, -1)]
        except Exception:  # noqa: BLE001 - shown without them
            shared_cache._failed()  # noqa: SLF001
    last = int(now // 60)
    kept = [item for item in kept if last - minutes < item[0] // 60 <= last]

    def row(items: list[list[Any]]) -> dict[str, Any]:
        found: dict[str, Any] = {'count': len(items), 'times': {}, 'max_ms': max((item[2] for item in items), default=0)}
        for item in items:
            bound = request_metrics.bucket_bound(item[2])
            found['times'][bound] = found['times'].get(bound, 0) + 1
        return found

    def shown(items: list[list[Any]]) -> dict[str, Any]:
        its = times(row(items))
        return {'count': len(items), 'p95_ms': its['p95'], 'p99_ms': its['p99']}

    types = {}
    for kind in TYPES:
        its = [item for item in kept if item[1] == kind]
        named: dict[str, list[int]] = {}
        for item in its:
            named.setdefault(item[3], []).append(item[2])
        names = [{'route': route, 'label': request_metrics._described(describe, route), 'count': len(found),  # noqa: SLF001
                  'mean_ms': round(sum(found) / len(found))} for route, found in named.items()]
        types[kind] = {**shown(its), 'within': {str(goal): 100 * sum(item[2] <= goal for item in its) / len(its) if its else None
                                                for goal in (goals or {}).get(kind, ())},
                       'timeline': [{'at': minute * 60, **shown([item for item in its if item[0] // 60 == minute])}
                                    for minute in range(last - minutes + 1, last + 1)],
                       'slowest': sorted(names, key=lambda item: (item['mean_ms'], item['count']), reverse=True)[:slowest]}
    return {'count': sum(item['count'] for item in types.values()), 'visits': sum(item[1] == 'visits' for item in kept), 'types': types}


def tally(actions: Iterable[dict[str, Any]], overrides: str = '') -> dict[str, dict[str, Any]]:
    hours: dict[str, dict[str, Any]] = {}
    for action in actions:
        if not action['in'] and not action['p']:
            continue
        milliseconds = max(0.0, _seconds(action) * 1000)
        ended = max(action['spans'][0][1], action['done'])
        hour = hours.setdefault(time.strftime('%Y-%m-%dT%H', time.gmtime(ended)), _new_hour())
        if not action['in']:
            hour['visits'] += 1
            continue
        kinds = {request_metrics.category(route, overrides) for route in action['routes']}
        row = hour[next(name for name in reversed(TYPES) if name in kinds)]
        row['count'] += 1
        row['max_ms'] = max(row['max_ms'], round(milliseconds))
        bound = request_metrics.bucket_bound(milliseconds)
        row['times'][bound] = row['times'].get(bound, 0) + 1
    return hours


def add_up(samples: Iterable[dict[str, dict[str, Any]] | None]) -> dict[str, dict[str, Any]]:
    """The hours of several samples together."""
    hours: dict[str, dict[str, Any]] = {}
    for sample in samples:
        for name, found in (sample or {}).items():
            hour = hours.setdefault(name, _new_hour())
            hour['visits'] += found.get('visits') or 0
            for kind in TYPES:
                row, more = hour[kind], found.get(kind) or {}
                row['count'] += more.get('count') or 0
                row['max_ms'] = max(row['max_ms'], more.get('max_ms') or 0)
                for bound, count in (more.get('times') or {}).items():
                    row['times'][bound] = row['times'].get(bound, 0) + count
    return hours


def times(row: dict[str, Any]) -> dict[str, float | None]:
    """The p95, the p99 and the slowest of the actions of a type in an hour."""
    if not row['count']:
        return {'p95': None, 'p99': None, 'max': None}
    return {**{name: min(request_metrics.percentile_of(row['times'], share) or 0, row['max_ms'])
               for name, share in (('p95', .95), ('p99', .99))}, 'max': row['max_ms']}


def reset() -> None:
    """(Tests.) Forget what this process noted."""
    with _guard:
        _pending.clear()
        _running.clear()
        _local_notes.clear()
        _local_state.clear()
        _local_recent.clear()
