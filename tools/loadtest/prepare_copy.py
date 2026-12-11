"""Prepare the copy the load test runs against (phase 7 of the high-concurrency architecture, ticket #244).

Run inside the application container of the copy (tools/loadtest/compose.yaml sets DTA_LOADTEST_COPY=1), never in the
server in use: it refuses otherwise. On the copy only, it

- turns off what reaches people or other tools: Email Delivery (no SMTP server, every automatic email off) and the
  clients of the Integration API (deactivated, so no webhook is sent);
- creates the accounts of the simulated users (``--users`` of ``--account-pattern``, all with ``--password``), each
  with DT Analyzer, the Modules Profile with the most modules and every Workspace Group, as the users of the copy
  have; and one super-admin (``--admin-user``) for the figures of the server in the report.

    python tools/loadtest/prepare_copy.py --users 300 --password '…' --admin-user ltadmin --admin-password '…'
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from src.config import settings
from src.modules.core.email_delivery import EMAIL_DELIVERY_STATE_KEY, EMAIL_SWITCHES
from src.modules.core.repository import Repository
from src.modules.integration import tool_access


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--users', type=int, default=300)
    parser.add_argument('--account-pattern', default='lt{n:03d}')
    parser.add_argument('--password', required=True)
    parser.add_argument('--admin-user', default='ltadmin')
    parser.add_argument('--admin-password', required=True)
    args = parser.parse_args(argv)
    if os.environ.get('DTA_LOADTEST_COPY') != '1':
        print('Refused: this is not the copy of the load test (DTA_LOADTEST_COPY=1).', file=sys.stderr)
        return 2
    repository = Repository(settings.database_path)

    # Nothing reaches people or other tools from the copy.
    raw = repository.get_application_state(EMAIL_DELIVERY_STATE_KEY)
    stored = json.loads(raw) if raw else {}
    stored.update({'host': '', 'username': '', 'password': '', **{key: False for key in EMAIL_SWITCHES}})
    repository.set_application_state(EMAIL_DELIVERY_STATE_KEY, json.dumps(stored, sort_keys=True))
    with repository.global_connection() as conn:
        try:
            deactivated = conn.execute('UPDATE integration_clients SET active = 0 WHERE active = 1').rowcount
        except Exception:  # noqa: BLE001 - no client was ever registered
            deactivated = 0

    with repository.global_connection() as conn:
        profiles = conn.execute('SELECT id, modules_json FROM modules_profiles').fetchall()
        groups = [int(row[0]) for row in conn.execute('SELECT id FROM workspace_groups').fetchall()]
    profile_id = max(profiles, key=lambda row: len(json.loads(row[1] or '[]')))[0] if profiles else None
    known = {str(row['username']).casefold(): int(row['id']) for row in repository.list_users()}
    created = 0
    accounts = [(args.account_pattern.format(n=n), args.password, 'user-editor') for n in range(1, args.users + 1)]
    accounts.append((args.admin_user, args.admin_password, 'super-admin'))
    for username, password, role in accounts:
        user_id = known.get(username.casefold())
        if user_id is None:
            user_id = repository.create_user(username, password, role, first_name='Load', last_name=f'Test {username}')
            created += 1
        else:
            repository.update_password(username, password)
        with repository.global_connection() as conn:
            conn.execute('UPDATE users SET active = 1, modules_profile_id = ? WHERE id = ?', (profile_id, user_id))
        repository.set_user_workspace_groups(user_id, groups)
        tool_access.grant(repository, username, tool_access.DT_ANALYZER, '', 'loadtest')
    print(json.dumps({'accounts_created': created, 'accounts': len(accounts), 'modules_profile': profile_id,
                      'workspace_groups': groups, 'integration_clients_deactivated': deactivated,
                      'email_delivery': 'off'}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
