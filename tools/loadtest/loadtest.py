"""Load test of DriveTest Analyzer (phase 7 of the high-concurrency architecture, ticket #244).

Simulates the users of the web interface with asyncio and httpx (no other dependency):

- each user signs in, keeps the stream of the background tasks open, asks for the status bar every 15 seconds, and
  works in one module at a time, chosen by the mix of MODULES (Scoring 35%, Non-Qualified Calls 25%, Network Insights
  15%, PPT Designer 10%, Reporting 10%, administration 5%), with a pause between its actions as a person makes;
- the users start one after another over ``--ramp`` minutes and work ``--hold`` minutes more;
- the report (Markdown) gives, for the whole test and per request, how many, the errors and the times within which
  50, 95 and 99 of every 100 answered, and the five goals of the architecture; with ``--admin-user`` it adds what the
  server measured (Super Admin › Alarms: the waits of the jobs, CPU, memory).

Only reads are made (the pages and their queries): nothing of the workspace is changed. Run it against a copy, never
against the server in use (see run_night.sh).

    python tools/loadtest/loadtest.py --base-url http://app:7278 --users 300 --ramp 10 --hold 30 \\
        --account-pattern 'lt{n:03d}' --password '…' --report results/2026-12-12.md
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

STATUS_SECONDS = 15
RECONNECT_SECONDS = 3.0
OBSERVE_SECONDS = 60.0
# (Tests: the transport of every client, instead of the network.)
TRANSPORT: httpx.AsyncBaseTransport | None = None
# Goals of the architecture (see Super Admin › Alarms).
GOAL_P95_MS = 500
GOAL_P99_MS = 1000
GOAL_ERRORS_PERCENT = 2.0
GOAL_INTERACTIVE_WAIT_S = 2.0
GOAL_BACKGROUND_WAIT_S = 900.0


@dataclass
class Sample:
    route: str
    status: int
    ms: float
    at: float


@dataclass
class Results:
    samples: list[Sample] = field(default_factory=list)
    failures: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    signed_in: int = 0
    sign_in_failed: int = 0

    def add(self, route: str, status: int, ms: float) -> None:
        self.samples.append(Sample(route, status, ms, time.time()))


class User:
    """One user of the interface: its own client, cookies and pauses."""

    def __init__(self, base_url: str, username: str, password: str, results: Results, *, verify: bool,
                 think: tuple[float, float], stop: asyncio.Event) -> None:
        self.client = httpx.AsyncClient(base_url=base_url, verify=verify, timeout=httpx.Timeout(120.0, connect=20.0),
                                        follow_redirects=False, transport=TRANSPORT)
        self.username, self.password, self.results = username, password, results
        self.think, self.stop = think, stop
        self.saved_scorings: list[int] = []
        self.call_keys: list[str] = []

    async def request(self, method: str, url: str, route: str | None = None, **kwargs: Any) -> httpx.Response | None:
        started = time.perf_counter()
        label = f'{method} {route or url}'
        try:
            response = await self.client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            self.results.add(label, 0, (time.perf_counter() - started) * 1000)
            self.results.failures[f'{label}: {type(exc).__name__}'] += 1
            return None
        self.results.add(label, response.status_code, (time.perf_counter() - started) * 1000)
        if response.status_code >= 500:
            self.results.failures[f'{label}: HTTP {response.status_code}'] += 1
        return response

    async def pause(self, scale: float = 1.0) -> None:
        low, high = self.think
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=random.uniform(low, high) * scale)
        except asyncio.TimeoutError:
            pass

    async def sign_in(self) -> bool:
        response = await self.request('POST', '/login', data={'username': self.username, 'password': self.password})
        if response is None or response.status_code not in (302, 303) or 'login' in response.headers.get('location', ''):
            self.results.sign_in_failed += 1
            return False
        self.results.signed_in += 1
        return True

    async def stream(self) -> None:
        """The stream of the background tasks every page keeps open."""
        while not self.stop.is_set():
            try:
                async with self.client.stream('GET', '/api/background-tasks/stream', timeout=httpx.Timeout(None, connect=20.0)) as response:
                    async for _line in response.aiter_lines():
                        if self.stop.is_set():
                            return
            except httpx.HTTPError:
                pass
            # (As a browser does, a few seconds before opening it again.)
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=RECONNECT_SECONDS)
            except asyncio.TimeoutError:
                pass

    async def status_bar(self) -> None:
        while not self.stop.is_set():
            await self.request('GET', '/api/server-status')
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=STATUS_SECONDS)
            except asyncio.TimeoutError:
                pass

    # -- the modules ----------------------------------------------------------------------------------------------
    async def scoring(self) -> None:
        await self.request('GET', '/scoring')
        await self.request('GET', '/api/scoring/selection')
        await self.request('POST', '/api/scoring/cdr-selection', json={'nr_mode': 'NSA', 'context_filters': {}, 'default_campaign': True})
        response = await self.request('GET', '/api/scoring/saved-scorings')
        if response is not None and response.status_code == 200 and not self.saved_scorings:
            items = _items(response.json(), ('saved_scorings', 'items', 'filters'))
            self.saved_scorings = [int(item['id']) for item in items if isinstance(item, dict) and 'id' in item][:40]
        await self.pause()
        if self.saved_scorings:
            await self.request('GET', f'/api/scoring/saved-scorings/{random.choice(self.saved_scorings)}',
                               route='/api/scoring/saved-scorings/{id}')

    async def nq(self) -> None:
        body = {'filters': {}}
        await self.request('GET', '/non-qualified-calls')
        await self.request('GET', '/api/non-qualified-calls/state')
        await asyncio.gather(*(self.request('POST', f'/api/non-qualified-calls/{path}', json=body) for path in
                               ('filters/values', 'progress', 'rates', 'root-causes/stats', 'rca/insights', 'lifecycle')))
        response = await self.request('POST', '/api/non-qualified-calls/calls', json=body)
        if response is not None and response.status_code == 200 and not self.call_keys:
            items = _items(response.json(), ('calls', 'items', 'rows'))
            self.call_keys = [str(item.get('call_key') or item.get('key')) for item in items
                              if isinstance(item, dict) and (item.get('call_key') or item.get('key'))][:50]
        await self.pause()
        if self.call_keys:
            await self.request('GET', f'/api/non-qualified-calls/calls/{random.choice(self.call_keys)}',
                               route='/api/non-qualified-calls/calls/{call_key}')

    async def network_insights(self) -> None:
        await self.request('GET', '/network-insights')
        await self.request('POST', '/api/network-insights/filter-options', json={'nr_mode': 'NSA'})

    async def ppt_designer(self) -> None:
        await self.request('GET', '/ppt-designer')
        await self.request('GET', '/api/ppt-designer')
        await self.request('GET', '/api/ppt-designer/ppt-jobs')

    async def reporting(self) -> None:
        await self.request('GET', '/reporting')
        await self.request('GET', '/api/reporting/state')
        await self.request('GET', '/api/reporting/options')

    async def administration(self) -> None:
        await self.request('GET', '/workspace')
        await self.request('GET', '/api/workspaces/sizes')
        await self.request('GET', '/app-logs')
        await self.request('GET', '/api/app-logs')

    async def run(self) -> None:
        if not await self.sign_in():
            await self.client.aclose()
            return
        tasks = [asyncio.create_task(self.stream()), asyncio.create_task(self.status_bar())]
        module = _choose_module()
        try:
            while not self.stop.is_set():
                await getattr(self, module)()
                await self.pause()
                # A person changes module now and then.
                if random.random() < 0.2:
                    module = _choose_module()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.client.aclose()


MODULES: dict[str, float] = {'scoring': .35, 'nq': .25, 'network_insights': .15, 'ppt_designer': .10, 'reporting': .10,
                             'administration': .05}


def _choose_module() -> str:
    return random.choices(list(MODULES), weights=list(MODULES.values()))[0]


def _items(data: Any, keys: tuple[str, ...]) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            if isinstance(data.get(key), list):
                return data[key]
    return []


# -- the report ---------------------------------------------------------------------------------------------------

def percentile(values: list[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(round(share * len(ordered) + .5)) - 1))]


def _ms(value: float | None) -> str:
    return '–' if value is None else (f'{value / 1000:.2f} s' if value >= 1000 else f'{value:.0f} ms')


def _goal(ok: bool | None) -> str:
    return '–' if ok is None else ('met' if ok else '**not met**')


def report(results: Results, args: argparse.Namespace, started: float, held_from: float, ended: float,
           server: dict[str, Any] | None) -> str:
    """The report: the whole test, the time the users all worked (``held_from``), and each request."""
    def figures(samples: list[Sample]) -> dict[str, Any]:
        times = [sample.ms for sample in samples]
        errors = sum(1 for sample in samples if sample.status >= 500 or sample.status == 0)
        return {'count': len(samples), 'errors': errors, 'errors_percent': round(100 * errors / len(samples), 2) if samples else 0.0,
                'p50': percentile(times, .5), 'p95': percentile(times, .95), 'p99': percentile(times, .99),
                'mean': statistics.fmean(times) if times else None}

    # (The stream of the background tasks stays open for the whole test: it is no request a user waits for.)
    measured = [sample for sample in results.samples if sample.route != 'POST /login']
    held = [sample for sample in measured if sample.at >= held_from]
    whole, steady = figures(measured), figures(held)
    minutes = max(1e-9, (ended - held_from) / 60)
    lines = [
        f'# Load test {datetime.fromtimestamp(started, timezone.utc):%Y-%m-%d %H:%M} UTC',
        '',
        f'- **Server:** {args.base_url}',
        f'- **Users:** {args.users} ({results.signed_in} signed in, {results.sign_in_failed} could not), started over {args.ramp} min and working {args.hold} min more',
        f'- **Pause between actions:** {args.think_min}–{args.think_max} s; the status bar every {STATUS_SECONDS} s; the stream of the background tasks open',
        f'- **Mix:** ' + ', '.join(f'{name} {share:.0%}' for name, share in MODULES.items()),
        f'- **Requests:** {whole["count"]:,} ({steady["count"] / minutes:,.0f} a minute while every user worked)',
        '',
        '## Goals (while every user worked)',
        '',
        '| Goal | Measured | |',
        '| --- | --- | --- |',
        f'| 95% of the requests under 0.5 s | {_ms(steady["p95"])} | {_goal(None if steady["p95"] is None else steady["p95"] < GOAL_P95_MS)} |',
        f'| 99% of the requests under 1 s | {_ms(steady["p99"])} | {_goal(None if steady["p99"] is None else steady["p99"] < GOAL_P99_MS)} |',
        f'| Errors under 2% | {steady["errors_percent"]}% ({steady["errors"]}) | {_goal(steady["errors_percent"] < GOAL_ERRORS_PERCENT)} |',
    ]
    if server:
        interactive, background = server.get('interactive_wait_max'), server.get('background_wait_max')
        lines += [
            f'| A job a user waits for started within 2 s | {interactive if interactive is not None else "–"} s at most | {_goal(None if interactive is None else interactive <= GOAL_INTERACTIVE_WAIT_S)} |',
            f'| A background job started within 15 min | {background if background is not None else "–"} s at most | {_goal(None if background is None else background <= GOAL_BACKGROUND_WAIT_S)} |',
            '',
            f'Server (Super Admin › Alarms, every minute of the test): CPU up to {server.get("cpu_max", "–")}%, memory up to '
            f'{server.get("memory_max", "–")}%, the server measured 95% of its requests under {_ms(server.get("p95_max"))} at worst.',
        ]
    else:
        lines += ['| A job a user waits for started within 2 s | – (without --admin-user) | – |',
                  '| A background job started within 15 min | – (without --admin-user) | – |']
    lines += ['', '## Each request (while every user worked), slowest first', '',
              '| Request | Requests | Errors | 50% under | 95% under | 99% under |', '| --- | ---: | ---: | ---: | ---: | ---: |']
    by_route: dict[str, list[Sample]] = defaultdict(list)
    for sample in held:
        by_route[sample.route].append(sample)
    rows = sorted(((route, figures(samples)) for route, samples in by_route.items()), key=lambda item: -(item[1]['p95'] or 0))
    for route, item in rows:
        lines.append(f'| `{route}` | {item["count"]:,} | {item["errors"]} | {_ms(item["p50"])} | {_ms(item["p95"])} | {_ms(item["p99"])} |')
    if results.failures:
        lines += ['', '## Errors', '', '| Request and error | Times |', '| --- | ---: |']
        for name, count in sorted(results.failures.items(), key=lambda item: -item[1])[:30]:
            lines.append(f'| `{name}` | {count} |')
    lines += ['', f'Whole test, the ramp included: 95% under {_ms(whole["p95"])}, 99% under {_ms(whole["p99"])}, '
              f'{whole["errors"]} errors ({whole["errors_percent"]}%).', '']
    return '\n'.join(lines)


async def observe_server(base_url: str, verify: bool, username: str, password: str, stop: asyncio.Event,
                         samples: list[dict[str, Any]]) -> None:
    """Every minute of the test, what the server measures (an administrator's status panel): CPU and memory, the
    percentiles of its requests of the last 15 minutes and how long its jobs wait. Never ends the test."""
    async with httpx.AsyncClient(base_url=base_url, verify=verify, timeout=httpx.Timeout(30.0, connect=10.0),
                                 follow_redirects=False, transport=TRANSPORT) as client:
        signed = False
        while not stop.is_set():
            try:
                if not signed:
                    answer = await client.post('/login', data={'username': username, 'password': password})
                    signed = answer.status_code in (302, 303)
                if signed:
                    figures = (await client.get('/api/server-status', params={'requests': '1'})).json()
                    requests = figures.get('requests') or {}
                    samples.append({'at': time.time(), 'cpu': (figures.get('cpu') or {}).get('machine_percent'),
                                    'memory': (figures.get('memory') or {}).get('machine_percent'),
                                    'p95_ms': requests.get('p95_ms'), 'p99_ms': requests.get('p99_ms'),
                                    'jobs': figures.get('jobs') or {}})
            except Exception:  # noqa: BLE001 - a server too busy to answer: the next minute
                pass
            try:
                await asyncio.wait_for(stop.wait(), timeout=OBSERVE_SECONDS)
            except asyncio.TimeoutError:
                pass


def server_summary(samples: list[dict[str, Any]], since: float) -> dict[str, Any] | None:
    """The worst of what the server measured while every user worked."""
    taken = [sample for sample in samples if sample['at'] >= since]
    if not taken:
        return None

    def most(values: list[Any]) -> Any:
        values = [value for value in values if value is not None]
        return max(values) if values else None
    return {'interactive_wait_max': most([(s.get('jobs') or {}).get('interactive_seconds') for s in taken]),
            'background_wait_max': most([(s.get('jobs') or {}).get('background_seconds') for s in taken]),
            'cpu_max': most([s.get('cpu') for s in taken]), 'memory_max': most([s.get('memory') for s in taken]),
            'p95_max': most([s.get('p95_ms') for s in taken]), 'minutes': len(taken)}


async def main(args: argparse.Namespace) -> int:
    results = Results()
    stop = asyncio.Event()
    verify = not args.insecure
    started = time.time()
    held_from = started + args.ramp * 60
    users = [User(args.base_url, args.account_pattern.format(n=n), args.password, results, verify=verify,
                  think=(args.think_min, args.think_max), stop=stop) for n in range(1, args.users + 1)]
    tasks: list[asyncio.Task[Any]] = []

    async def abort_when_asked() -> None:
        # (run_night.sh creates this file to stop the test at once: the server in use answers too slowly.)
        while not stop.is_set():
            if args.abort_file and Path(args.abort_file).exists():
                print('Stopped: the abort file exists.', flush=True)
                stop.set()
                return
            await asyncio.sleep(5)

    watcher = asyncio.create_task(abort_when_asked())
    # (The figures of the server, every minute, by an administrator of its own: they never stop the test.)
    observed: list[dict[str, Any]] = []
    observer_stop = asyncio.Event()
    observer = asyncio.create_task(observe_server(args.base_url, verify, args.admin_user, args.admin_password, observer_stop,
                                                  observed)) if args.admin_user else None
    for index, user in enumerate(users):
        if stop.is_set():
            break
        tasks.append(asyncio.create_task(user.run()))
        if args.users > 1 and args.ramp > 0:
            await asyncio.sleep(args.ramp * 60 / args.users)
        if index % 25 == 24:
            print(f'{index + 1} users started, {len(results.samples):,} requests', flush=True)
    end = held_from + args.hold * 60
    while not stop.is_set() and time.time() < end:
        await asyncio.sleep(min(30.0, max(0.0, end - time.time())))
        print(f'{datetime.now(timezone.utc):%H:%M:%S} {len(results.samples):,} requests', flush=True)
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    watcher.cancel()
    ended = time.time()
    observer_stop.set()
    if observer is not None:
        await asyncio.gather(observer, return_exceptions=True)
    text = report(results, args, started, held_from, ended, server_summary(observed, held_from))
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(text, encoding='utf-8')
        Path(args.report).with_suffix('.json').write_text(json.dumps(
            [{'route': s.route, 'status': s.status, 'ms': round(s.ms, 1), 'at': round(s.at, 3)} for s in results.samples]),
            encoding='utf-8')
    print(text)
    return 0


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--users', type=int, default=300)
    parser.add_argument('--ramp', type=float, default=10.0, help='minutes over which the users start')
    parser.add_argument('--hold', type=float, default=30.0, help='minutes every user works after the ramp')
    parser.add_argument('--account-pattern', default='lt{n:03d}')
    parser.add_argument('--password', required=True)
    parser.add_argument('--think-min', type=float, default=5.0)
    parser.add_argument('--think-max', type=float, default=20.0)
    parser.add_argument('--admin-user', default='')
    parser.add_argument('--admin-password', default='')
    parser.add_argument('--insecure', action='store_true', help='accept the self-signed certificate of the server')
    parser.add_argument('--abort-file', default='')
    parser.add_argument('--report', default='')
    parser.add_argument('--seed', type=int, default=244)
    args = parser.parse_args(argv)
    if not re.search(r'\{n', args.account_pattern):
        parser.error('--account-pattern needs {n}')
    random.seed(args.seed)
    return args


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main(parse_arguments())))
