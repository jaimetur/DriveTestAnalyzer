"""How many users a server serves within the goals, from a load test whose users start one after another (phase 7 of the
high-concurrency architecture, ticket #244).

Reads the requests a load test kept (the ``.json`` beside its report: each request with its route, status, time and when
it ended) and, minute by minute of the ramp, how many users were working and the p95, the p99 and the errors of the
requests started in that minute (the status bar and sign-ins included, the stream of the background tasks not). The
capacity is the most users of a minute that met every goal while every minute before it met them too (the first two, while
the caches fill, do not count).

    python tools/loadtest/capacity.py results/2026-12-12-1400.json --users 300 --ramp 30
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

GOAL_P95_MS = 500
GOAL_P99_MS = 1000
GOAL_ERRORS_PERCENT = 2.0


def percentile(values: list[float], share: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(share * len(ordered)) - 1))]


def minutes(samples: list[dict], users: int, ramp_minutes: float, window: float = 60.0) -> list[dict]:
    """The figures of each minute of the test (by when each request started), with the users working then."""
    if not samples:
        return []
    starts = [(float(item['at']) - float(item['ms']) / 1000.0, item) for item in samples]
    begun = min(start for start, _item in starts)
    rows: dict[int, list[dict]] = {}
    for start, item in starts:
        rows.setdefault(int((start - begun) // window), []).append(item)
    found = []
    for index in sorted(rows):
        items = rows[index]
        times = [float(item['ms']) for item in items]
        errors = sum(1 for item in items if int(item['status']) == 0 or int(item['status']) >= 500)
        elapsed = (index + 1) * window / 60.0
        working = users if ramp_minutes <= 0 else min(users, round(users * elapsed / ramp_minutes))
        p95, p99 = percentile(times, 0.95), percentile(times, 0.99)
        errors_percent = errors * 100.0 / len(items)
        found.append({'minute': index + 1, 'users': working, 'requests': len(items), 'p95_ms': round(p95),
                      'p99_ms': round(p99), 'errors_percent': round(errors_percent, 2),
                      'met': p95 < GOAL_P95_MS and p99 < GOAL_P99_MS and errors_percent < GOAL_ERRORS_PERCENT})
    return found


# The first minutes of a test, while the caches of the copy just started fill, do not count.
WARM_UP_MINUTES = 2


def capacity(rows: list[dict], warm_up: int = WARM_UP_MINUTES) -> int:
    """The most users of a minute that met every goal, every minute before it (after the warm-up) meeting them too (0
    when the first did not)."""
    best = 0
    for row in rows[warm_up:]:
        if not row['met']:
            break
        best = max(best, row['users'])
    return best


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('samples', help='the .json of the requests of a load test')
    parser.add_argument('--users', type=int, required=True)
    parser.add_argument('--ramp', type=float, required=True, help='minutes over which the users started')
    args = parser.parse_args(argv)
    rows = minutes(json.loads(Path(args.samples).read_text()), args.users, args.ramp)
    print('| Minute | Users | Requests | p95 | p99 | Errors | Goals |\n| ---: | ---: | ---: | ---: | ---: | ---: | --- |')
    for row in rows:
        print(f"| {row['minute']} | {row['users']} | {row['requests']} | {row['p95_ms']} ms | {row['p99_ms']} ms | "
              f"{row['errors_percent']}% | {'met' if row['met'] else '**not met**'} |")
    print(f'\nCapacity within the goals (after {WARM_UP_MINUTES} minutes of warm-up): {capacity(rows)} users')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
