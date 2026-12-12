"""Cost of each request of the load test, one at a time (phase 7 of the high-concurrency architecture, ticket #244).

Run inside the application container of the copy (DTA_LOADTEST_COPY=1), never in the server in use. It opens the
application in this process (no schedules, no idle work, not the leader), signs in as one simulated user and makes
every request of the load test ``--repeat`` times, measuring for each the time and the CPU of this process; with
``--profile`` it writes, per request, the functions that took most of its CPU (cProfile, cumulative).

    python /loadtest/profile_pages.py --user lt001 --password '…' --repeat 3 --profile /results/profile
"""
from __future__ import annotations

import argparse
import cProfile
import io
import json
import os
import pstats
import statistics
import sys
import time
from pathlib import Path

REQUESTS = [
    ('GET', '/scoring', None),
    ('GET', '/api/scoring/selection', None),
    ('POST', '/api/scoring/cdr-selection', {'nr_mode': 'NSA', 'context_filters': {}, 'default_campaign': True}),
    ('GET', '/api/scoring/saved-scorings', None),
    ('GET', '/api/scoring/saved-scorings/{id}', None),
    ('GET', '/non-qualified-calls', None),
    ('GET', '/api/non-qualified-calls/state', None),
    ('POST', '/api/non-qualified-calls/filters/values', {'filters': {}}),
    ('POST', '/api/non-qualified-calls/progress', {'filters': {}}),
    ('POST', '/api/non-qualified-calls/rates', {'filters': {}}),
    ('POST', '/api/non-qualified-calls/root-causes/stats', {'filters': {}}),
    ('POST', '/api/non-qualified-calls/rca/insights', {'filters': {}}),
    ('POST', '/api/non-qualified-calls/lifecycle', {'filters': {}}),
    ('POST', '/api/non-qualified-calls/calls', {'filters': {}}),
    ('GET', '/api/non-qualified-calls/calls/{call_key}', None),
    ('GET', '/network-insights', None),
    ('POST', '/api/network-insights/filter-options', {'nr_mode': 'NSA'}),
    ('GET', '/ppt-designer', None),
    ('GET', '/api/ppt-designer', None),
    ('GET', '/api/ppt-designer/ppt-jobs', None),
    ('GET', '/reporting', None),
    ('GET', '/api/reporting/state', None),
    ('GET', '/api/reporting/options', None),
    ('GET', '/workspace', None),
    ('GET', '/api/workspaces/sizes', None),
    ('GET', '/app-logs', None),
    ('GET', '/api/app-logs', None),
    ('GET', '/api/server-status', None),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--user', default='lt001')
    parser.add_argument('--password', required=True)
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--only', default='', help='only the requests whose path contains this text')
    parser.add_argument('--profile', default='', help='folder for the functions that took the CPU of each request')
    args = parser.parse_args(argv)
    if os.environ.get('DTA_LOADTEST_COPY') != '1':
        print('Refused: this is not the copy of the load test (DTA_LOADTEST_COPY=1).', file=sys.stderr)
        return 2
    os.environ.update({'DTA_LEADER': '0', 'DTA_NO_IDLE_WORK': '1'})
    from fastapi.testclient import TestClient
    from src.DriveTestAnalyzer import app

    folder = Path(args.profile) if args.profile else None
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
    rows = []
    with TestClient(app, base_url='http://localhost') as client:
        response = client.post('/login', data={'username': args.user, 'password': args.password}, follow_redirects=False)
        if response.status_code not in (302, 303) or 'login' in response.headers.get('location', ''):
            print(f'Could not sign in as {args.user}: HTTP {response.status_code}', file=sys.stderr)
            return 3
        ids = {}
        saved = client.get('/api/scoring/saved-scorings').json()
        items = saved.get('saved_scorings') or saved.get('items') or saved.get('filters') or [] if isinstance(saved, dict) else saved
        ids['{id}'] = str(next((item['id'] for item in items if isinstance(item, dict) and 'id' in item), 0))
        calls = client.post('/api/non-qualified-calls/calls', json={'filters': {}}).json()
        items = calls.get('calls') or calls.get('items') or calls.get('rows') or [] if isinstance(calls, dict) else calls
        ids['{call_key}'] = str(next((item.get('call_key') or item.get('key') for item in items
                                      if isinstance(item, dict) and (item.get('call_key') or item.get('key'))), 'x'))
        for method, route, body in REQUESTS:
            if args.only and args.only not in route:
                continue
            url = route
            for key, value in ids.items():
                url = url.replace(key, value)
            walls, cpus, status = [], [], 0
            for attempt in range(args.repeat):
                profiler = cProfile.Profile() if folder and attempt == args.repeat - 1 else None
                cpu, wall = time.process_time(), time.perf_counter()
                if profiler:
                    profiler.enable()
                response = client.request(method, url, json=body) if body is not None else client.request(method, url)
                if profiler:
                    profiler.disable()
                walls.append((time.perf_counter() - wall) * 1000)
                cpus.append((time.process_time() - cpu) * 1000)
                status = response.status_code
                if profiler:
                    out = io.StringIO()
                    pstats.Stats(profiler, stream=out).sort_stats('cumulative').print_stats(45)
                    name = f'{method}_{route}'.replace('/', '_').replace('{', '').replace('}', '')
                    (folder / f'{name}.txt').write_text(out.getvalue())
                    profiler.dump_stats(str(folder / f'{name}.prof'))
            rows.append({'request': f'{method} {route}', 'status': status, 'size_kb': round(len(response.content) / 1024),
                         'first_ms': round(walls[0]), 'wall_ms': round(statistics.median(walls[1:] or walls)),
                         'cpu_ms': round(statistics.median(cpus[1:] or cpus))})
            print(json.dumps(rows[-1]), flush=True)
    print('\n| Request | Status | KB | First ms | Then ms | CPU ms |\n| --- | ---: | ---: | ---: | ---: | ---: |')
    for row in sorted(rows, key=lambda row: -row['cpu_ms']):
        print(f"| `{row['request']}` | {row['status']} | {row['size_kb']} | {row['first_ms']} | {row['wall_ms']} | {row['cpu_ms']} |")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
