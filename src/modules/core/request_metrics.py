"""How long the web requests take, per route (ticket #244, phase 7 of the high-concurrency architecture).

Each process counts its requests per minute and route in buckets of response time, and every few seconds adds them to
Redis, where the counts of every process of the server meet (one hash per minute, kept two hours). Without Redis each
process answers with its own counts. From the buckets come the percentiles the design measures itself by (a web request
p95 under 500 ms and p99 under 2.5 s), shown to administrators in the panel of the status bar.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import defaultdict, deque
from typing import Any, Callable

LOGGER = logging.getLogger(__name__)
# Upper bounds of the buckets, in milliseconds (the last bucket holds everything slower): up to 4 hours, so a request
# that keeps a user waiting minutes is told from one of 30 s.
BUCKETS_MS = (10, 25, 50, 100, 250, 500, 750, 1000, 2000, 2500, 3000, 4000, 5000, 6000, 8000, 10000, 15000, 20000,
              25000, 30000, 45000, 60000, 90000, 120000, 180000, 240000, 300000, 450000, 600000, 900000,
              # (The background jobs, such as processing a CDR.)
              1200000, 1800000, 2700000, 3600000, 5400000, 7200000, 10800000, 14400000)
# The goals of p95 and p99 unless Super Admin → Alarms sets others.
GOALS_MS = (1000, 5000)
KEEP_MINUTES = 120
FLUSH_SECONDS = 5.0
# (requests7: older counts have fewer buckets.)
KEY = 'requests7:{minute}'
# The slowest request of each route in a minute, in milliseconds (a sorted set: the counts can only be added up).
MAX_KEY = 'requests-max:{minute}'
# The slowest routes listed need this many requests in the period (a single one may be a file being downloaded).
SLOWEST_MIN_COUNT = 2
# Requests that are not answers a user waits for: files of the interface, streams kept open, health checks.
SKIPPED_PREFIXES = ('/static/',)
SKIPPED_PATHS = frozenset({'/healthz', '/healthz/control', '/favicon.ico', '/api/background-tasks/stream', '/api/startup-status'})

# What an open page asks by itself over and over: who is there, what runs, how a job is going. (Anything else a page asks
# without its user says so with a header, see record.) These are counted apart: no user waits for them, and being many and
# quick they hid the times of those that users do wait for.
AUTOMATIC_ROUTES = frozenset({
    'GET /api/background-tasks', 'GET /api/workspaces/sizes', 'GET /api/workspaces/status', 'GET /api/server-status',
    'POST /api/demo-mode/heartbeat', 'GET /admin/import-export/transfers/offers', 'GET /admin/import-export/transfers/offers/{offer_id}',
    'GET /admin/import-export/transfers/jobs/{job_id}', 'GET /admin/import-export/import/jobs/{job_id}',
    'GET /admin/import-export/export/jobs/{job_id}', 'GET /api/admin-notices', 'GET /api/admin/backup-status',
    'GET /api/mapping-assignments/unassigned', 'GET /api/feedback/due', 'GET /api/datasets/status', 'GET /api/presentations/status',
    'GET /api/demo-videos/status', 'GET /api/ppt-designer/statuses', 'GET /api/ppt-designer/ppt-jobs',
    'GET /api/ppt-designer/preparation-progress/{preparation_id}', 'GET /api/ppt-designer/chart-preview-jobs/{job_id}',
    'GET /api/ppt-designer/comment-jobs/{job_id}', 'GET /api/query-builder/run/{execution_id}', 'GET /api/assistant/jobs/{job_id}',
    'GET /api/non-qualified-calls/index-status', 'GET /api/cdr-analysis/route-comparison/status',
    'GET /api/scoring/saved-scorings/{filter_id}/impact/status', 'POST /api/scoring/saved-scorings/match',
})
# How the counts of the automatic ones are told from the others.
AUTOMATIC = '(automatic) '
# How the requests of who has not signed in are told from those of the users: robots that go round the internet, an expired
# session on its way to the login page, a visitor of the public pages.
VISITOR = '(visitor) '
# The method of a background job, counted as a request when it ends (``JOB module/what it does``, see job_times).
JOB = 'JOB'
# How a request that only launched a job is told from the same one when it did the work itself: it is an interaction.
LAUNCHED = '(launched a job) '

_guard = threading.Lock()
# (minute, route) -> [count per bucket..., errors, total milliseconds]
_local: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0] * (len(BUCKETS_MS) + 3))
_pending: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0] * (len(BUCKETS_MS) + 3))
# (minute, route) -> milliseconds of its slowest request
_local_max: dict[tuple[int, str], float] = {}
_pending_max: dict[tuple[int, str], float] = {}
_flusher_pid = 0
# The slow requests one by one (from SLOW_MS): when, which, how long and who asked, so that an alarm on the response
# times says what made them slow. Kept in Redis for every process (the latest SLOW_KEEP), else in this process.
SLOW_MS = 2000
SLOW_KEEP = 500
SLOW_KEY = 'requests-slow'
_slow_local: deque[dict[str, Any]] = deque(maxlen=SLOW_KEEP)
_slow_pending: list[dict[str, Any]] = []


def skipped(path: str) -> bool:
    return path in SKIPPED_PATHS or path.startswith(SKIPPED_PREFIXES)


def _bucket(milliseconds: float) -> int:
    for index, bound in enumerate(BUCKETS_MS):
        if milliseconds <= bound:
            return index
    return len(BUCKETS_MS)


def bucket_bound(milliseconds: float) -> str:
    """The bucket of a time by its bound, as sparse keeps them."""
    return str((*BUCKETS_MS, '')[_bucket(milliseconds)])


def record(method: str, route: str, status: int, seconds: float, *, path: str = '', username: str = '',
           automatic: bool = False, launched: bool = False, visitor: bool = False) -> None:
    """Count one request of ``route`` (the path template of its handler) that took ``seconds``; a slow one is also kept
    with its address and the user who asked for it. ``automatic``: the page asked for it by itself (its header says so).
    ``launched``: it launched a background job, which is counted apart when it ends. ``visitor``: nobody signed in asked for
    it; one that failed counts among the others, so that no error of the server is lost."""
    milliseconds = max(0.0, seconds * 1000)
    automatic = automatic or f'{method} {route}' in AUTOMATIC_ROUTES
    visitor = visitor and not automatic and status < 500
    route_label = f"{LAUNCHED if launched and not automatic else ''}{method} {route}"
    if milliseconds >= SLOW_MS and not automatic and not visitor:
        slow = {'at': round(time.time(), 1), 'route': route_label, 'path': path[:300], 'ms': round(milliseconds),
                'status': status, 'user': username}
        with _guard:
            _slow_local.append(slow)
            _slow_pending.append(slow)
    minute = int(time.time() // 60)
    label = f"{AUTOMATIC if automatic else VISITOR if visitor else ''}{route_label}"
    errors = len(BUCKETS_MS) + 1
    with _guard:
        for store in (_local, _pending):
            counts = store[(minute, label)]
            counts[_bucket(milliseconds)] += 1
            counts[errors] += 1 if status >= 500 else 0
            counts[errors + 1] += milliseconds
        for slowest_of in (_local_max, _pending_max):
            slowest_of[(minute, label)] = max(slowest_of.get((minute, label), 0.0), milliseconds)
        start_flusher()
    if len(_local) > 20000:
        _forget_old()


def _forget_old() -> None:
    oldest = int(time.time() // 60) - KEEP_MINUTES
    with _guard:
        for key in [key for key in _local if key[0] < oldest]:
            del _local[key]
            _local_max.pop(key, None)


def start_flusher() -> None:
    global _flusher_pid
    if _flusher_pid == os.getpid():
        return
    _flusher_pid = os.getpid()
    threading.Thread(target=_flush_loop, name='dta-request-metrics', daemon=True).start()


def _flush_loop() -> None:
    pid = os.getpid()
    while _flusher_pid == pid:
        time.sleep(FLUSH_SECONDS)
        try:
            from src.modules.core import user_actions
            user_actions.flush()
            flush()
            _forget_old()
        except Exception:  # noqa: BLE001 - counts of requests: never in the way of the requests themselves
            LOGGER.debug('Request metrics not added to Redis', exc_info=True)


def flush() -> bool:
    """Add the counts of this process since the last flush to Redis (whether they went)."""
    from src.modules.core import shared_cache
    with _guard:
        if not _pending and not _slow_pending:
            return True
        pending = dict(_pending)
        _pending.clear()
        longest = dict(_pending_max)
        _pending_max.clear()
        slow = list(_slow_pending)
        _slow_pending.clear()
    if not shared_cache.available():
        return False
    try:
        pipe = shared_cache.client().pipeline(transaction=False)
        if slow:
            slow_key = shared_cache.KEY_PREFIX + SLOW_KEY
            pipe.lpush(slow_key, *[json.dumps(item) for item in slow])
            pipe.ltrim(slow_key, 0, SLOW_KEEP - 1)
            pipe.expire(slow_key, KEEP_MINUTES * 60)
        for (minute, label), counts in pending.items():
            key = shared_cache.KEY_PREFIX + KEY.format(minute=minute)
            for index, value in enumerate(counts):
                if value:
                    if index == len(counts) - 1:
                        pipe.hincrbyfloat(key, f'{label}\t{index}', round(value, 3))
                    else:
                        pipe.hincrby(key, f'{label}\t{index}', int(value))
            pipe.expire(key, KEEP_MINUTES * 60)
        for (minute, label), milliseconds in longest.items():
            key = shared_cache.KEY_PREFIX + MAX_KEY.format(minute=minute)
            pipe.zadd(key, {label: round(milliseconds, 3)}, gt=True)
            pipe.expire(key, KEEP_MINUTES * 60)
        pipe.execute()
        return True
    except Exception:  # noqa: BLE001 - lost counts of a few seconds, the local ones stay
        shared_cache._failed()  # noqa: SLF001
        return False


def slowest(minutes: int, limit: int = 8) -> list[dict[str, Any]]:
    """The slowest requests of the last ``minutes`` (from SLOW_MS), slowest first: of every process (Redis) or of this one."""
    from src.modules.core import shared_cache
    since = time.time() - minutes * 60
    found: list[dict[str, Any]] = []
    if shared_cache.available():
        try:
            flush()
            for raw in shared_cache.client().lrange(shared_cache.KEY_PREFIX + SLOW_KEY, 0, SLOW_KEEP - 1):
                item = json.loads(raw)
                if float(item.get('at') or 0) >= since:
                    found.append(item)
        except Exception:  # noqa: BLE001 - those of this process instead
            shared_cache._failed()  # noqa: SLF001
            found = []
    if not found:
        with _guard:
            found = [dict(item) for item in _slow_local if item['at'] >= since]
    found.sort(key=lambda item: -float(item.get('ms') or 0))
    return found[:limit]


def _read(minutes: int, by_minute: dict[Any, list[float]] | None = None,
          kind: Callable[[str], str] | None = None) -> tuple[dict[str, list[float]], str]:
    """The counts of the last ``minutes`` per route: of every process (Redis) or of this one. ``by_minute`` receives those of
    each minute, of every route together (without the automatic ones and those of visitors) and, with ``kind`` (the type of a route), also those of
    each (minute, type)."""
    from src.modules.core import shared_cache
    now = int(time.time() // 60)
    wanted = range(now - minutes + 1, now + 1)
    merged: dict[str, list[float]] = defaultdict(lambda: [0.0] * (len(BUCKETS_MS) + 3))
    kinds: dict[str, str] = {}

    def add_to_minute(minute: int, label: str, index: int, value: float) -> None:
        if by_minute is None or label.startswith((AUTOMATIC, VISITOR)):
            return
        keys: list[Any] = [minute]
        if kind is not None:
            if label not in kinds:
                kinds[label] = kind(label)
            keys.append((minute, kinds[label]))
        for key in keys:
            by_minute.setdefault(key, [0.0] * (len(BUCKETS_MS) + 3))[index] += value

    if shared_cache.available():
        try:
            flush()
            pipe = shared_cache.client().pipeline(transaction=False)
            for minute in wanted:
                pipe.hgetall(shared_cache.KEY_PREFIX + KEY.format(minute=minute))
            for minute, values in zip(wanted, pipe.execute()):
                for field, value in (values or {}).items():
                    label, _, index = (field.decode() if isinstance(field, bytes) else field).rpartition('\t')
                    merged[label][int(index)] += float(value)
                    add_to_minute(minute, label, int(index), float(value))
            return merged, 'server'
        except Exception:  # noqa: BLE001 - the counts of this process instead
            shared_cache._failed()  # noqa: SLF001
            merged.clear()
            if by_minute is not None:
                by_minute.clear()
    with _guard:
        for (minute, label), counts in _local.items():
            if minute in wanted:
                row = merged[label]
                for index, value in enumerate(counts):
                    row[index] += value
                    add_to_minute(minute, label, index, value)
    return merged, 'process'


def _longest(minutes: int, scope: str, kind: Callable[[str], str]) -> dict[str, tuple[int, float]]:
    """The slowest request of each type in the last ``minutes``: its minute and its milliseconds, without the automatic
    ones and those of visitors. ``scope``: where _read found the counts."""
    from src.modules.core import shared_cache
    now = int(time.time() // 60)
    wanted = range(now - minutes + 1, now + 1)
    rows: list[tuple[int, str, float]] = []
    if scope == 'server':
        try:
            pipe = shared_cache.client().pipeline(transaction=False)
            for minute in wanted:
                pipe.zrange(shared_cache.KEY_PREFIX + MAX_KEY.format(minute=minute), 0, -1, withscores=True)
            rows = [(minute, label.decode() if isinstance(label, bytes) else label, float(value))
                    for minute, values in zip(wanted, pipe.execute()) for label, value in values or ()]
        except Exception:  # noqa: BLE001 - the figures without it
            shared_cache._failed()  # noqa: SLF001
    else:
        with _guard:
            rows = [(minute, label, value) for (minute, label), value in _local_max.items() if minute in wanted]
    found: dict[str, tuple[int, float]] = {}
    for minute, label, value in rows:
        if not label.startswith((AUTOMATIC, VISITOR)):
            name = kind(label)
            if name not in found or value > found[name][1]:
                found[name] = (minute, value)
    return found


def _percentile(counts: list[float], share: float) -> float | None:
    """A percentile from the buckets, by its place between the bounds of its own. With the milliseconds of every request
    after them (the counts of _read) it is never above their sum: a single request gives its own time."""
    total = sum(counts[:len(BUCKETS_MS) + 1])
    if not total:
        return None
    target = total * share
    seen = 0.0
    for index, count in enumerate(counts[:len(BUCKETS_MS) + 1]):
        if count and seen + count >= target:
            low = BUCKETS_MS[index - 1] if index else 0
            high = BUCKETS_MS[index] if index < len(BUCKETS_MS) else BUCKETS_MS[-1] * 2
            value = low + (high - low) * (target - seen) / count
            spent = counts[-1] if len(counts) == len(BUCKETS_MS) + 3 else 0
            return round(min(value, spent) if spent else value)
        seen += count
    return float(BUCKETS_MS[-1] * 2)


def percentile_of(histogram: dict[str, float], share: float) -> float | None:
    """A percentile of a histogram kept by the bound of each bucket in milliseconds ('' the last one), see sparse."""
    counts = [float(histogram.get(str(bound), 0)) for bound in (*BUCKETS_MS, '')]
    return _percentile(counts, share)


def sparse(histogram: list[float]) -> dict[str, int]:
    """The buckets with requests, by their bound in milliseconds ('' the last one), as the samples of the server keep them."""
    return {str(bound): int(count) for bound, count in zip((*BUCKETS_MS, ''), histogram) if count}


def category(route: str, overrides: str = '') -> str:
    from fnmatch import fnmatchcase
    if route.startswith(LAUNCHED):
        return 'interactive'
    method, _, path = route.partition(' ')
    for line in overrides.splitlines():
        if line.strip():
            group, pattern = line.split(maxsplit=1)
            if fnmatchcase(path if pattern.startswith('/') else route, pattern):
                return group
    if method == JOB:
        from src.modules.core import job_times
        return job_times.kind_of(route)
    if path.startswith('/api/e2e-analysis/'):
        # What a change of its filters works out is a calculation; opening a test or a chart, an interaction.
        return ('heavy' if path.endswith(('/csv', '/preview', '/export')) else
                'analytical' if path.endswith(('/view', '/facets', '/panels')) else 'interactive')
    if path.endswith(('/status', '/progress', '/settings', '/theme', '/selection')) or (
            method == 'GET' and path.startswith(('/api/query-builder/run/', '/api/ppt-designer/chart-preview-jobs/'))):
        return 'interactive'
    if (path.startswith(('/api/ppt-designer/chart/', '/api/ppt-designer/charts/', '/api/ppt-designer/data/',
                         '/api/ppt-designer/slides/preview', '/api/ppt-designer/preview/',
                         '/api/ppt-designer/template-preview', '/api/scoring/report/'))
            or (path.startswith('/api/reporting/runs/') and ('/preview/' in path or path.endswith(('/report', '/download', '/rerun'))))
            or (path.startswith('/api/ppt-designer/') and path.endswith(('/comments/generate', '/comments/generate-all')))
            or any(part == 'export' or part.startswith(('export-', 'export.')) for part in path.split('/')) or path.endswith(('-export', '/chart-preview', '/chart-image-preview'))
            or (method == 'POST' and path.startswith(('/api/reporting/', '/reporting/'))
                and path.endswith(('/generate', '/run', '/render')))):
        return 'heavy'
    if path.endswith(('/map', '/recalculate')) or path.startswith(('/api/scoring/', '/api/network-insights/', '/api/maps/', '/api/gap/', '/api/query-builder/run')):
        return 'analytical'
    return 'interactive'


def grouped(merged, overrides, *, jobs=True):
    groups = {name: [0.0] * (len(BUCKETS_MS) + 3) for name in ('interactive', 'analytical', 'heavy')}
    for route, counts in merged.items():
        if not jobs and route.startswith(JOB + ' '):
            continue
        bucket = groups[category(route, overrides)]
        for index, count in enumerate(counts):
            bucket[index] += count
    return {name: {'count': int(sum(counts[:-2])), 'p95_ms': _percentile(counts, .95),
                   'p99_ms': _percentile(counts, .99), 'histogram': counts[:-2]}
            for name, counts in groups.items()}


def _over(counts: list[float], milliseconds: float) -> float:
    """How many requests took longer than a time: exact at a bound of BUCKETS_MS, else by its place between the two around it."""
    total, low = 0.0, 0.0
    for index, count in enumerate(counts[:len(BUCKETS_MS) + 1]):
        high = float(BUCKETS_MS[index] if index < len(BUCKETS_MS) else BUCKETS_MS[-1] * 2)
        if low >= milliseconds:
            total += count
        elif high > milliseconds:
            total += count * (high - milliseconds) / (high - low)
        low = high
    return total


def within(counts: list[float], milliseconds: float) -> float | None:
    """The share (%) of the requests answered within a time."""
    total = sum(counts[:len(BUCKETS_MS) + 1])
    return 100 * (total - _over(counts, milliseconds)) / total if total else None


def above(group, seconds):
    return int(_over(group['histogram'], seconds * 1000) + .5)


def summary(minutes: int = 15, slowest: int = 6, describe: Callable[[str], str] | None = None,
            *, overrides: str | None = None, goals: tuple[int, ...] = GOALS_MS,
            type_goals: dict[str, tuple[int, ...]] | None = None) -> dict[str, Any]:
    """Requests of the last ``minutes``: how many, their percentiles and errors, and the routes slowest on average, each
    with a name a person reads (``describe`` gives it from the route; the route itself without it). All of them of what users
    ask for, the background jobs they launched too; ``automatic`` has how many the open pages made by themselves and the jobs
    of the server (``jobs``), and their errors; ``visitors``, how many came from who has not signed in. ``answers``: the types without the background jobs. With ``type_goals`` (the goals of
    each type of request, see category), ``types`` has the same figures of each type apart."""
    by_minute: dict[Any, list[float]] = {}
    last = int(time.time() // 60)
    merged, scope = _read(max(1, min(KEEP_MINUTES, minutes)), by_minute,
                          (lambda route: category(route, overrides or '')) if type_goals is not None else None)
    errors = len(BUCKETS_MS) + 1
    server_jobs = int(sum(sum(counts[:errors]) for label, counts in merged.items() if label.startswith(f'{AUTOMATIC}{JOB} ')))
    own = [merged.pop(label) for label in list(merged) if label.startswith(AUTOMATIC)]
    automatic = {'count': int(sum(sum(counts[:errors]) for counts in own)), 'errors': int(sum(counts[errors] for counts in own)),
                 'jobs': server_jobs}
    visitors = {'count': int(sum(sum(merged.pop(label)[:errors]) for label in list(merged) if label.startswith(VISITOR)))}
    overall = [0.0] * (len(BUCKETS_MS) + 3)
    routes = []
    for label, counts in merged.items():
        for index, value in enumerate(counts):
            overall[index] += value
        count = int(sum(counts[:errors]))
        if count:
            routes.append({'route': label, 'label': _described(describe, label), 'count': count, 'errors': int(counts[errors]),
                           'mean_ms': round(counts[errors + 1] / count), 'p95_ms': _percentile(counts, .95)})
    count = int(sum(overall[:errors]))
    routes.sort(key=lambda item: (item['mean_ms'], item['count']), reverse=True)

    def timeline(*kind: str) -> list[dict[str, Any]]:
        # (Minute by minute, oldest first: a minute without requests has no times.)
        rows = []
        for minute in range(last - minutes + 1, last + 1):
            counts = by_minute.get((minute, *kind) if kind else minute)
            rows.append({'at': minute * 60, 'count': int(sum(counts[:errors])) if counts else 0,
                         'p95_ms': _percentile(counts, .95) if counts else None, 'p99_ms': _percentile(counts, .99) if counts else None})
        return rows

    types = {}
    for name, its_goals in (type_goals or {}).items():
        total = [0.0] * (len(BUCKETS_MS) + 3)
        for key, counts in by_minute.items():
            if isinstance(key, tuple) and key[1] == name:
                total = [one + other for one, other in zip(total, counts)]
        types[name] = {'count': int(sum(total[:errors])), 'errors': int(total[errors]),
                       'p95_ms': _percentile(total, .95), 'p99_ms': _percentile(total, .99),
                       'within': {str(goal): within(total, goal) for goal in its_goals}, 'timeline': timeline(name),
                       # (Also those asked for once: one slow calculation is what a user waited for.)
                       'slowest': [item for item in routes if category(item['route'], overrides or '') == name][:slowest]}
    groups = grouped(merged, overrides) if overrides is not None else {}
    if groups:
        # (With its minute: a request is in the figures of the minutes after it, maybe of the next hour.)
        for name, (minute, value) in _longest(max(1, min(KEEP_MINUTES, minutes)), scope, lambda route: category(route, overrides)).items():
            groups[name].update(max_ms=round(value), max_at=time.strftime('%Y-%m-%dT%H:%M', time.gmtime(minute * 60)))
    return {**({'types': types} if type_goals is not None else {}),
            **({'groups': groups, 'answers': grouped(merged, overrides, jobs=False)} if overrides is not None else {}),
            'minutes': minutes, 'scope': scope, 'automatic': automatic, 'visitors': visitors, 'count': count, 'errors': int(overall[errors]),
            'mean_ms': round(overall[errors + 1] / count) if count else None,
            'p50_ms': _percentile(overall, .5), 'p95_ms': _percentile(overall, .95), 'p99_ms': _percentile(overall, .99),
            'within': {str(goal): within(overall, goal) for goal in goals},
            'timeline': timeline(),
            'slowest': [item for item in routes if item['count'] >= SLOWEST_MIN_COUNT][:slowest]}


def type_times(minutes: int = 15, overrides: str = '') -> dict[str, dict[str, Any]]:
    """The requests and the p95 and p99 of each type (see category) in the last ``minutes``, the same as in ``summary``
    without the rest of its figures: the status bar asks for them all the time."""
    merged, _scope = _read(max(1, min(KEEP_MINUTES, minutes)))
    own = {label: counts for label, counts in merged.items() if not label.startswith((AUTOMATIC, VISITOR))}
    return {name: {key: found[key] for key in ('count', 'p95_ms', 'p99_ms')} for name, found in grouped(own, overrides).items()}


def _described(describe: Callable[[str], str] | None, route: str) -> str:
    if describe is None:
        return route
    try:
        return describe(route) or route
    except Exception:  # noqa: BLE001 - the route itself
        return route


def reset() -> None:
    """(Tests.) Forget the counts of this process."""
    with _guard:
        _local.clear()
        _pending.clear()
        _local_max.clear()
        _pending_max.clear()
        _slow_local.clear()
        _slow_pending.clear()
