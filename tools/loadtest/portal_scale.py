"""How many nodes and users one portal holds (src/modules/nodes, ticket #244): made-up nodes and accounts on an empty
installation of its own, never on a server in use.

``prepare`` fills an empty configuration folder with N nodes of one workspace and U accounts spread among them;
``run`` plays them against the portal started on that folder: every node calls as often as a real one does, while
users sign in to their node through the portal (its page, the code and the token), as many per second as asked.

    APP_CONFIG_DIR=/tmp/portal/config APP_DATA_DIR=/tmp/portal/data python tools/loadtest/portal_scale.py prepare --nodes 50 --users 5000
    APP_CONFIG_DIR=… APP_DATA_DIR=… python -m uvicorn src.DriveTestAnalyzer:app --port 7420
    python tools/loadtest/portal_scale.py run --base-url http://127.0.0.1:7420 --plan /tmp/portal/config/portal-scale.json --sign-ins 10
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import random
import statistics
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
PASSWORD = 'portal-scale-1'


def prepare(args: argparse.Namespace) -> int:
    import src.DriveTestAnalyzer as core
    from src.modules.core.auth import hash_password
    from src.modules.nodes import registry
    repository, config = core.repository, Path(core.application_config_dir)
    repository.initialize()
    nodes = []
    for index in range(args.nodes):
        node, secret = registry.create_node(repository, config, name=f'Project {index + 1:03d}', url=f'http://node-{index + 1:03d}.invalid',
                                            created_by='portal-scale')
        nodes.append({'client_id': node['client_id'], 'secret': secret, 'url': node['url'], 'uid': uuid.uuid4().hex, 'users': []})
    # (One hash for all: hashing is what a sign-in costs on purpose, not what this measures at its preparation.)
    hashed = hash_password(PASSWORD)
    with repository.global_connection() as conn:
        for index in range(args.users):
            node, name = nodes[index % len(nodes)], f'scale{index + 1:05d}'
            # Some work in two projects.
            uids = [node['uid']] + ([random.choice(nodes)['uid']] if index % 10 == 0 else [])
            conn.execute("INSERT INTO users (username, password_hash, role, active, workspace_ids_json, first_name, last_name, uid) "
                         "VALUES (?, ?, 'user-editor', 1, ?, 'Scale', ?, ?)",
                         (name, hashed, json.dumps(sorted({registry.workspace_key(uid) for uid in uids})), str(index), uuid.uuid4().hex))
            node['users'].append(name)
    from src.modules.integration import tool_access
    tool_access.catalog(repository)
    (config / 'portal-scale.json').write_text(json.dumps(nodes), encoding='utf-8')
    print(f'{args.nodes} nodes and {args.users} accounts in {config}')
    return 0


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[min(len(values) - 1, int(len(values) * share))] if values else 0.0


async def play(args: argparse.Namespace) -> int:
    import httpx
    nodes = json.loads(Path(args.plan).read_text(encoding='utf-8'))
    figures: dict[str, list[float]] = {'node call': [], 'node call with accounts': [], 'password': [], 'code': [], 'token': []}
    errors: dict[str, int] = {}
    sizes: list[int] = []
    end = time.monotonic() + args.seconds

    def failed(what: str, detail: object) -> None:
        errors[f'{what}: {detail}'] = errors.get(f'{what}: {detail}', 0) + 1

    async def timed(what: str, call) -> httpx.Response | None:
        start = time.perf_counter()
        try:
            answer = await call
        except httpx.HTTPError as exc:
            failed(what, type(exc).__name__)
            return None
        figures[what].append((time.perf_counter() - start) * 1000)
        if answer.status_code >= 400:
            failed(what, answer.status_code)
            return None
        return answer

    async with httpx.AsyncClient(base_url=args.base_url, timeout=30, limits=httpx.Limits(max_connections=400)) as client:
        async def node_calls(node: dict) -> None:
            basic = 'Basic ' + base64.b64encode(f"{node['client_id']}:{node['secret']}".encode()).decode()
            mark, since = '', None
            await asyncio.sleep(random.random() * args.every)
            while time.monotonic() < end:
                answer = await timed('node call' if mark else 'node call with accounts', client.post(
                    '/api/nodes/v1/heartbeat', headers={'Authorization': basic},
                    json={'version': 'scale', 'workspaces': [{'uid': node['uid'], 'name': 'Project', 'size_bytes': 1}], 'state': {},
                          'accounts_mark': mark, 'sign_outs_since': since}))
                if answer is not None:
                    told = answer.json()
                    mark, since = told['accounts_mark'], told['sign_outs_until']
                    if told['accounts']:
                        sizes.append(len(answer.content))
                await asyncio.sleep(args.every)

        async def sign_in(node: dict) -> None:
            verifier = uuid.uuid4().hex * 2
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
            back = f"{node['url']}/node/callback"
            async with httpx.AsyncClient(base_url=args.base_url, timeout=30) as browser:
                entered = await timed('password', browser.post('/login', data={'username': random.choice(node['users']), 'password': PASSWORD}))
                if entered is None:
                    return
                sent = await timed('code', browser.get('/oauth/authorize?' + urlencode({
                    'response_type': 'code', 'client_id': node['client_id'], 'redirect_uri': back, 'scope': 'openid profile', 'state': 's',
                    'code_challenge': challenge, 'code_challenge_method': 'S256'})))
            code = (parse_qs(urlsplit(sent.headers.get('location', '')).query).get('code') or [''])[0] if sent is not None else ''
            if not code:
                failed('code', sent.headers.get('location', '')[:80] if sent is not None else 'none')
                return
            await timed('token', client.post('/oauth/token', data={
                'grant_type': 'authorization_code', 'client_id': node['client_id'], 'client_secret': node['secret'], 'code': code,
                'redirect_uri': back, 'code_verifier': verifier}))

        async def users() -> None:
            running = set()
            while time.monotonic() < end and args.sign_ins:
                task = asyncio.create_task(sign_in(random.choice(nodes)))
                running.add(task)
                task.add_done_callback(running.discard)
                await asyncio.sleep(1 / args.sign_ins)
            await asyncio.gather(*running)
        await asyncio.gather(users(), *(node_calls(node) for node in nodes))
    print(f'{len(nodes)} nodes calling every {args.every:g} s, {args.sign_ins:g} sign-ins a second, for {args.seconds:g} s')
    print('| Request | Count | Mean | p95 | p99 |\n| --- | ---: | ---: | ---: | ---: |')
    for what, values in figures.items():
        if values:
            print(f'| {what} | {len(values)} | {statistics.mean(values):.0f} ms | {percentile(values, .95):.0f} ms | {percentile(values, .99):.0f} ms |')
    print(f'accounts told to a node: {max(sizes, default=0) / 1024:.0f} KB at most · errors: {errors or "none"}')
    return 1 if errors else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    first = commands.add_parser('prepare')
    first.add_argument('--nodes', type=int, default=50)
    first.add_argument('--users', type=int, default=5000)
    second = commands.add_parser('run')
    second.add_argument('--base-url', required=True)
    second.add_argument('--plan', required=True)
    second.add_argument('--seconds', type=float, default=60)
    second.add_argument('--every', type=float, default=15)
    second.add_argument('--sign-ins', type=float, default=5)
    args = parser.parse_args(argv)
    if args.command == 'run':
        return asyncio.run(play(args))
    folder = os.environ.get('APP_CONFIG_DIR') or ''
    if not folder or any(Path(folder).glob('*.db')):
        parser.error('Set APP_CONFIG_DIR and APP_DATA_DIR to new, empty folders: this never fills an installation in use.')
    return prepare(args)


if __name__ == '__main__':
    raise SystemExit(main())
