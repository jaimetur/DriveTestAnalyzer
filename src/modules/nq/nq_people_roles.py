"""Analysts & Reviewers of Non-Qualified Calls: which users of the module can be the Analyst and which the Reviewer of a call.

Each workspace keeps, by username, the roles of the users that do not take both: a user left out is Analyst and Reviewer
(every user is, until the roles are set). The lists of Analysts offer only the analysts, those of Reviewers only the
reviewers; the people already in the calls keep showing there.
"""

from __future__ import annotations

import json
from typing import Any, Iterable

PEOPLE_ROLES_STATE_KEY = 'nq_calls_people_roles'
ROLES = ('analyst', 'reviewer')
ROLE_LABELS = {'analyst': 'Analyst', 'reviewer': 'Reviewer'}


def normalize_roles(value: Any) -> dict[str, dict[str, bool]]:
    """The roles by username ({'analyst': bool, 'reviewer': bool}), without the users that take both (the default)."""
    roles: dict[str, dict[str, bool]] = {}
    if not isinstance(value, dict):
        return roles
    for username, item in value.items():
        name = str(username or '').strip()
        if not name or not isinstance(item, dict):
            continue
        entry = {role: bool(item.get(role, True)) for role in ROLES}
        # The same user written with other capitals is one user: the last spelling wins.
        for existing in [key for key in roles if key.casefold() == name.casefold()]:
            del roles[existing]
        if not all(entry.values()):
            roles[name] = entry
    return dict(sorted(roles.items(), key=lambda pair: pair[0].casefold()))


def load_roles(task_repository: Any) -> dict[str, dict[str, bool]]:
    try:
        return normalize_roles(json.loads(task_repository.get_workspace_state(PEOPLE_ROLES_STATE_KEY) or '{}'))
    except (TypeError, ValueError):
        return {}


def store_roles(task_repository: Any, roles: Any) -> dict[str, dict[str, bool]]:
    normalized = normalize_roles(roles)
    task_repository.set_workspace_state(PEOPLE_ROLES_STATE_KEY, json.dumps(normalized, ensure_ascii=False))
    return normalized


def user_roles(roles: dict[str, dict[str, bool]], username: str) -> dict[str, bool]:
    """The roles of a user: those saved for them, else both."""
    key = str(username or '').casefold()
    return next((dict(item) for name, item in roles.items() if name.casefold() == key), {role: True for role in ROLES})


def offered(users: Iterable[str], roles: dict[str, dict[str, bool]], role: str) -> list[str]:
    """The users a list of the role offers."""
    return [username for username in users if user_roles(roles, username)[role]]


def describe(entry: dict[str, bool]) -> str:
    chosen = [ROLE_LABELS[role] for role in ROLES if entry.get(role)]
    return ' and '.join(chosen) if chosen else 'None'


def changes(before: Any, after: Any, names: dict[str, str] | None = None) -> list[str]:
    """One line per user whose roles change: `User A: Analyst and Reviewer → Reviewer`."""
    old, new = normalize_roles(before), normalize_roles(after)
    users = {name.casefold(): name for name in [*old, *new]}
    lines = []
    for key in sorted(users):
        was, now = user_roles(old, users[key]), user_roles(new, users[key])
        if was != now:
            label = (names or {}).get(users[key]) or users[key]
            lines.append(f'{label}: {describe(was)} → {describe(now)}')
    return lines


def save_roles(task_repository: Any, roles: Any, names: dict[str, str] | None = None) -> tuple[dict[str, dict[str, bool]], list[str]]:
    """Save the roles of the workspace (every user not listed takes both); returns them and the lines that changed."""
    if not isinstance(roles, dict):
        raise ValueError('The roles must be given by username.')
    before = load_roles(task_repository)
    saved = store_roles(task_repository, roles)
    return saved, changes(before, saved, names)

