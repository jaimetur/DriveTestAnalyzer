"""Who tries to get in by force (ticket #292): usernames locked after wrong passwords, and addresses banned.

- **Usernames:** LOCK_AFTER wrong passwords in a row lock the sign-in of a username for FIRST_LOCK_MINUTES; each
  further LOCK_AFTER, for twice as long as the time before (up to LONGEST_LOCK_MINUTES). The right password, a new
  password or FORGET_HOURS without wrong ones start over. Any username counts, whether it exists or not: the answer
  never tells which ones do.
- **Addresses:** one that goes over a limit of ATTACKS is banned for FIRST_BAN_HOURS, twice as long each time it comes
  back (up to LONGEST_BAN_HOURS). An address is often that of a whole office: where users signed in lately the limits are
  KNOWN_TIMES higher, and the users already signed in go on working (see refuse_banned_addresses in the application).
  Addresses of a private network are never banned: behind a proxy or a container they may be everybody.

The counts are shared by the processes of the server through Redis (without it, each process counts its own); the locks
and the bans are kept in the database of the application and every process keeps the bans in memory. They describe this
server at this time, so they are deliberately left out of exports, transfers, backups and restores, as its alarms are.
"""
from __future__ import annotations

import ipaddress
import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any
from urllib.parse import unquote

from src.modules.core import process_notices, shared_cache

LOCK_AFTER = 3
FIRST_LOCK_MINUTES = 5
LONGEST_LOCK_MINUTES = 24 * 60
FORGET_HOURS = 24

FIRST_BAN_HOURS = 1
LONGEST_BAN_HOURS = 7 * 24
# A ban this many days old no longer makes the next one longer.
BAN_MEMORY_DAYS = 30
KNOWN_DAYS = 30
KNOWN_TIMES = 3
EVENTS_DAYS = 90
# What an address may do before it is banned: how many, in how many seconds, and how it is told.
ATTACKS = {
    'sign_in': (20, 600, 'wrong passwords'),
    'probe': (3, 600, 'requests looking for weaknesses'),
    'missing': (40, 600, 'pages that do not exist'),
    'key': (60, 600, 'wrong keys or tokens'),
    'flood': (600, 60, 'requests in a minute without signing in'),
}
# The flood is counted in each process and told to the others every so many requests.
FLOOD_STEP = 20
BANS_CHANGED = 'address-bans-changed'
REFRESH_SECONDS = 30.0
NEVER_BAN_KEY = 'security_never_ban'

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sign_in_locks (
    username TEXT PRIMARY KEY,
    failures INTEGER NOT NULL DEFAULT 0,
    locks INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT NOT NULL DEFAULT '',
    last_failed_at TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS network_addresses (
    address TEXT PRIMARY KEY,
    last_sign_in_at TEXT NOT NULL DEFAULT '',
    bans INTEGER NOT NULL DEFAULT 0,
    banned_at TEXT NOT NULL DEFAULT '',
    banned_until TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    banned_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS security_events (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}',
    emailed_at TEXT NOT NULL DEFAULT ''
);
"""
TABLE_TITLES = {'sign_in_locks': 'Sign In Locks', 'network_addresses': 'Network Addresses', 'security_events': 'Security Events'}
# The alarm each kind of event raises (see alarms.SERVICE_RULES).
EVENT_ALARMS = {'address_banned': 'attacks', 'attack_detected': 'attacks', 'sign_in_locked': 'sign_in_locked'}

# What only a program looking for a weakness asks a server like this one for.
_PROBE_PATH = re.compile(
    r'/\.(?:env|git|svn|hg|aws|ssh|docker|htaccess|htpasswd|ds_store|vscode|idea)|/wp-(?:login|admin|content|includes|json)|/wordpress|xmlrpc'
    r'|/phpmyadmin|/pma/|/cgi-bin/|/vendor/phpunit|/actuator|/hnap1|/boaform|/solr/|/jenkins|/manager/html|/owa/|/autodiscover'
    r'|\.(?:php\d?|phtml|aspx?|jspx?|cgi|bak|sql)$', re.IGNORECASE)
_PROBE_TEXT = re.compile(r'\.\./|\.\.\\|/etc/passwd|<script|union\s+(?:all\s+)?select|\$\{jndi:|/bin/(?:ba)?sh|\x00', re.IGNORECASE)
# What browsers and search engines ask for by themselves.
_HARMLESS = re.compile(r'^/(?:favicon\.ico|robots\.txt|sitemap[^/]*\.xml|apple-touch-icon[^/]*|\.well-known/.*|manifest\.json)$')

_READY: set[str] = set()
_guard = Lock()
_bans: dict[str, float] = {}
_bans_read_at = 0.0
_counts: dict[tuple[str, str, int], int] = {}


def now_iso(moment: datetime | None = None) -> str:
    return (moment or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec='seconds')


def _later(**amount: float) -> str:
    return now_iso(datetime.now(timezone.utc) + timedelta(**amount))


def _seconds_until(moment: str) -> float:
    return (datetime.fromisoformat(moment) - datetime.now(timezone.utc)).total_seconds() if moment else 0.0


def ensure_schema(conn: Any) -> None:
    from src.modules.core.alarms import _key
    key = _key(conn)
    if key not in _READY:
        conn.executescript(SCHEMA_SQL)
        _READY.add(key)


def forget_schemas() -> None:
    """(The databases of the application deleted, by Reset Application.) Their tables are made again when used."""
    _READY.clear()
    clear_counts()
    forget_bans()


def duration_text(minutes: float) -> str:
    """How long a lock or a ban lasts, as a person reads it."""
    minutes = max(1, round(minutes))
    if minutes < 120:
        return '1 minute' if minutes == 1 else f'{minutes} minutes'
    hours = minutes / 60
    return f'{hours / 24:g} days' if hours >= 48 and hours % 24 == 0 else f'{round(hours, 1):g} hours'


def _event(conn: Any, kind: str, subject: str, details: dict[str, Any]) -> None:
    conn.execute('INSERT INTO security_events (id, at, kind, subject, details) VALUES (?, ?, ?, ?, ?)',
                 (secrets.token_hex(12), now_iso(), kind, subject, json.dumps(details, ensure_ascii=False)))


# -- usernames ----------------------------------------------------------------------------------------------------------

def _username(username: str) -> str:
    return username.strip().casefold()[:120]


def locked_seconds(repository: Any, username: str) -> int:
    """The seconds the sign-in of a username is still locked (0: it may try)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT locked_until FROM sign_in_locks WHERE username = ?', (_username(username),)).fetchone()
    left = _seconds_until(str(row[0])) if row and row[0] else 0.0
    return int(left) + 1 if left > 0 else 0


def wrong_password(repository: Any, username: str, address: str, *, exists: bool) -> dict[str, Any]:
    """Count a wrong password of a username: ``minutes`` it is locked for now (0: not locked), and ``left``, the tries
    before the next lock, which would last ``next_minutes``."""
    name, now = _username(username), now_iso()
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('INSERT INTO sign_in_locks (username) VALUES (?) ON CONFLICT(username) DO NOTHING', (name,))
        # (Written before it is read: of several tries at once, each is counted.)
        conn.execute('UPDATE sign_in_locks SET failures = failures + 1 WHERE username = ?', (name,))
        failures, locks, until, last = tuple(conn.execute(
            'SELECT failures, locks, locked_until, last_failed_at FROM sign_in_locks WHERE username = ?', (name,)).fetchone())
        if until and until > now:
            # Another try of the same moment locked it.
            conn.execute('UPDATE sign_in_locks SET failures = 0 WHERE username = ?', (name,))
            return {'minutes': max(1, round(_seconds_until(until) / 60)), 'left': 0, 'next_minutes': 0, 'new': False}
        latest = max(until or '', last or '')
        if latest and latest < _later(hours=-FORGET_HOURS):
            failures, locks = 1, 0
        minutes = min(LONGEST_LOCK_MINUTES, FIRST_LOCK_MINUTES * 2 ** min(locks, 20))
        locked = failures >= LOCK_AFTER
        conn.execute('UPDATE sign_in_locks SET failures = ?, locks = ?, locked_until = ?, last_failed_at = ?, address = ? WHERE username = ?',
                     (0 if locked else failures, locks + int(locked), _later(minutes=minutes) if locked else until, now, address, name))
        if locked:
            _event(conn, 'sign_in_locked', name, {'minutes': minutes, 'lock': locks + 1, 'address': address, 'exists': exists})
    return {'minutes': minutes if locked else 0, 'left': 0 if locked else LOCK_AFTER - failures, 'next_minutes': minutes, 'new': locked}


def right_password(repository: Any, username: str) -> int:
    """Forget the wrong passwords of a username that gave the right one, unless others locked it at the same moment: the
    seconds it is locked then (0: it gets in)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        # (Written before it is read: a read the request made already would be answered from memory, see portable_db.)
        conn.execute('DELETE FROM sign_in_locks WHERE username = ? AND locked_until <= ?', (_username(username), now_iso()))
        row = conn.execute('SELECT locked_until FROM sign_in_locks WHERE username = ?', (_username(username),)).fetchone()
    return max(1, int(_seconds_until(str(row[0])))) if row else 0


def unlock(repository: Any, username: str) -> bool:
    """Forget the wrong passwords of a username (the right one, a new one, or a super-admin): whether it had any."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        return bool(conn.execute('DELETE FROM sign_in_locks WHERE username = ?', (_username(username),)).rowcount)


# -- addresses ----------------------------------------------------------------------------------------------------------

def address_of(host: str) -> str:
    """The address a request is counted by: the one of IPv4, the /64 network of IPv6 (the one of a single customer), and
    '' for what is no address."""
    try:
        address = ipaddress.ip_address(str(host or '').split('%')[0])
    except ValueError:
        return ''
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


def parse_network(text: str) -> str:
    """An address or a network written by a person, as it is kept."""
    try:
        network = ipaddress.ip_network(str(text).strip(), strict=False)
    except ValueError:
        raise ValueError(f'{str(text).strip()[:80] or "(blank)"} is not an IP address nor a network such as 203.0.113.0/24.') from None
    return str(network.network_address) if network.prefixlen == network.max_prefixlen else str(network)


def is_public(address: str) -> bool:
    network = ipaddress.ip_network(address, strict=False)
    return network.is_global and not network.is_multicast


def is_never_banned(repository: Any, address: str) -> bool:
    return is_within(address, never_banned(repository))


def never_banned(repository: Any) -> list[str]:
    try:
        return [str(item) for item in json.loads(repository.get_application_state(NEVER_BAN_KEY) or '[]')]
    except ValueError:
        return []


def save_never_banned(repository: Any, text: str) -> list[str]:
    """Keep the addresses never banned, one per line, and lift the bans of those."""
    kept = list(dict.fromkeys(parse_network(line) for line in text.replace(',', '\n').splitlines() if line.strip()))
    if len(kept) > 500:
        raise ValueError('There are too many addresses: at most 500.')
    repository.set_application_state(NEVER_BAN_KEY, json.dumps(kept))
    for ban in bans(repository):
        if is_within(ban['address'], kept):
            unban(repository, ban['address'])
    return kept


def is_within(address: str, networks: list[str]) -> bool:
    asked = ipaddress.ip_network(address, strict=False)
    for item in networks:
        network = ipaddress.ip_network(item, strict=False)
        if network.version == asked.version and asked.overlaps(network):
            return True
    return False


def is_probe(path: str, query: str = '') -> bool:
    """Whether a request without a session looks for a weakness of the server."""
    if _PROBE_PATH.search(path):
        return True
    return bool(_PROBE_TEXT.search(unquote(path)) or (query and _PROBE_TEXT.search(unquote(query.replace('+', ' ')))))


def is_harmless(path: str) -> bool:
    return bool(_HARMLESS.match(path))


def clear_counts() -> None:
    with _guard:
        _counts.clear()


def _add(kind: str, address: str, amount: int, *, shared: bool = True) -> int:
    window = ATTACKS[kind][1]
    period = int(time.time() // window)
    if shared:
        total = shared_cache.increment(f'guard:{kind}:{address}:{period}', amount, window * 2)
        if total is not None:
            return total
    with _guard:
        if len(_counts) > 20000:
            _counts.clear()
        key = (kind if shared else kind + ':local', address, period)
        _counts[key] = _counts.get(key, 0) + amount
        return _counts[key]


def flood_step(address: str) -> bool:
    """Count a request without a session in this process: whether it is time to tell the others (``count`` with
    FLOOD_STEP)."""
    return _add('flood', address, 1, shared=False) % FLOOD_STEP == 0


def count(repository: Any, address: str, kind: str, amount: int = 1) -> dict[str, Any] | None:
    """Count something an attacker does from ``address``; over its limit, the address is banned: what happened then
    (its event), or None."""
    if not address:
        return None
    limit, window, what = ATTACKS[kind]
    total = _add(kind, address, amount)
    if total < limit:
        return None
    if _is_known(repository, address):
        limit *= KNOWN_TIMES
    # (Only the one that goes over the limit: the next ones of the same minutes say nothing new.)
    if not total - amount < limit <= total or is_never_banned(repository, address):
        return None
    reason = f'{total} {what}' + ('' if kind == 'flood' else f' in {window // 60} minutes')
    if not is_public(address):
        with repository.global_connection() as conn:
            ensure_schema(conn)
            _event(conn, 'attack_detected', address, {'reason': reason, 'attack': kind})
        return {'kind': 'attack_detected', 'address': address, 'reason': reason}
    return ban(repository, address, reason, attack=kind)


def _is_known(repository: Any, address: str) -> bool:
    with repository.global_connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT last_sign_in_at FROM network_addresses WHERE address = ?', (address,)).fetchone()
    return bool(row and row[0] and str(row[0]) > _later(days=-KNOWN_DAYS))


def signed_in_from(repository: Any, address: str) -> None:
    """Remember that users sign in from an address."""
    if not address:
        return
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('INSERT INTO network_addresses (address, last_sign_in_at) VALUES (?, ?) '
                     'ON CONFLICT(address) DO UPDATE SET last_sign_in_at = excluded.last_sign_in_at', (address, now_iso()))


def ban(repository: Any, address: str, reason: str, *, attack: str = '', hours: float | None = None, by: str = '') -> dict[str, Any] | None:
    """Ban an address: for ``hours``, or twice as long as its ban before. None when it was banned already."""
    now = now_iso()
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('INSERT INTO network_addresses (address) VALUES (?) ON CONFLICT(address) DO NOTHING', (address,))
        # (Written before it is read: two processes at once ban it once.)
        conn.execute('UPDATE network_addresses SET bans = bans WHERE address = ?', (address,))
        before, until = tuple(conn.execute('SELECT bans, banned_until FROM network_addresses WHERE address = ?', (address,)).fetchone())
        if until and until > now and hours is None:
            return None
        if until and until < _later(days=-BAN_MEMORY_DAYS):
            before = 0
        length = hours if hours is not None else min(LONGEST_BAN_HOURS, FIRST_BAN_HOURS * 2 ** min(before, 20))
        ends = _later(hours=length)
        conn.execute('UPDATE network_addresses SET bans = ?, banned_at = ?, banned_until = ?, reason = ?, banned_by = ? WHERE address = ?',
                     (before + 1, now, ends, reason, by, address))
        # (One banned by a super-admin is no news for the others.)
        if not by:
            _event(conn, 'address_banned', address, {'reason': reason, 'attack': attack, 'hours': length, 'until': ends, 'ban': before + 1})
    _changed(repository)
    return {'kind': 'address_banned', 'address': address, 'reason': reason, 'hours': length, 'until': ends, 'ban': before + 1}


def unban(repository: Any, address: str) -> bool:
    """Lift the ban of an address, which starts over (whether it was banned)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        lifted = conn.execute("UPDATE network_addresses SET banned_until = '', bans = 0 WHERE address = ? AND banned_until > ?",
                              (address, now_iso())).rowcount
    _changed(repository)
    return bool(lifted)


def _changed(repository: Any) -> None:
    refresh(repository)
    process_notices.announce(BANS_CHANGED)


def forget_bans(_notice: Any = None) -> None:
    """Read the bans again at the next request (another process changed them)."""
    global _bans_read_at
    _bans_read_at = 0.0


def stale() -> bool:
    return not _bans_read_at or time.monotonic() - _bans_read_at > REFRESH_SECONDS


def refresh(repository: Any) -> None:
    """Read the bans in force into the memory of this process."""
    global _bans, _bans_read_at
    # (Before reading: one request at a time reads them, and a database that does not answer is not asked by every one.)
    _bans_read_at = time.monotonic()
    found = {ban['address']: datetime.fromisoformat(ban['banned_until']).timestamp() for ban in bans(repository)}
    with _guard:
        _bans = found


def banned_seconds(address: str) -> int:
    """The seconds an address is still banned, from memory (0: it is not)."""
    if not _bans:
        return 0
    until = _bans.get(address)
    if until is None:
        # (A network banned by hand holds many addresses.)
        until = max((ends for item, ends in _bans.items() if '/' in item and is_within(address, [item])), default=0.0)
    left = until - time.time()
    return int(left) + 1 if left > 0 else 0


# -- what Super Admin, the alarms and their emails tell -----------------------------------------------------------------

def bans(repository: Any) -> list[dict[str, Any]]:
    """The addresses banned now, the latest first."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT address, banned_at, banned_until, reason, banned_by, bans FROM network_addresses '
                            'WHERE banned_until > ? ORDER BY banned_at DESC', (now_iso(),)).fetchall()
    return [dict(zip(('address', 'banned_at', 'banned_until', 'reason', 'banned_by', 'bans'), tuple(row))) for row in rows]


def locks(repository: Any) -> list[dict[str, Any]]:
    """The usernames locked now, the last one to be free first."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT username, locks, locked_until, last_failed_at, address FROM sign_in_locks '
                            'WHERE locked_until > ? ORDER BY locked_until DESC', (now_iso(),)).fetchall()
    return [dict(zip(('username', 'locks', 'locked_until', 'last_failed_at', 'address'), tuple(row))) for row in rows]


def event_text(event: dict[str, Any]) -> str:
    """What happened, in one sentence."""
    details, subject = event['details'], event['subject']
    if event['kind'] == 'sign_in_locked':
        return (f"{subject or '(blank)'} locked for {duration_text(details.get('minutes') or 0)} after {LOCK_AFTER} wrong passwords in a row"
                + (f" from {details['address']}" if details.get('address') else '')
                + ('' if details.get('exists') else ' (there is no user with that username)'))
    if event['kind'] == 'attack_detected':
        return f"{subject}: {details.get('reason')}. Not banned: it is an address of a private network"
    return f"{subject} banned for {duration_text(60 * (details.get('hours') or 0))}: {details.get('reason')}"


def events(repository: Any, *, hours: float, unsent: bool = False, limit: int = 200) -> list[dict[str, Any]]:
    """What happened in the last ``hours``, the latest first (``unsent``: only what no email told yet)."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT id, at, kind, subject, details, emailed_at FROM security_events WHERE at > ? '
                            + ("AND emailed_at = '' " if unsent else '') + 'ORDER BY at DESC, id LIMIT ?',
                            (_later(hours=-hours), int(limit))).fetchall()
    found = [dict(zip(('id', 'at', 'kind', 'subject', 'details', 'emailed_at'), tuple(row))) for row in rows]
    for item in found:
        item['details'] = json.loads(item['details'] or '{}')
        item['text'] = event_text(item)
        item['alarm'] = EVENT_ALARMS.get(item['kind'], '')
    return found


def figures(repository: Any, *, hours: float = 1) -> dict[str, int]:
    """How many events of each alarm the last ``hours`` had."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('SELECT kind, COUNT(*) FROM security_events WHERE at > ? GROUP BY kind', (_later(hours=-hours),)).fetchall()
    found = dict.fromkeys(EVENT_ALARMS.values(), 0)
    for kind, number in (tuple(row) for row in rows):
        if kind in EVENT_ALARMS:
            found[EVENT_ALARMS[kind]] += int(number)
    return found


def mark_emailed(repository: Any, ids: list[str]) -> None:
    if ids:
        with repository.global_connection() as conn:
            conn.execute(f"UPDATE security_events SET emailed_at = ? WHERE id IN ({', '.join('?' for _ in ids)})", (now_iso(), *ids))


def prune(repository: Any) -> None:
    """Forget what is too old to matter."""
    with repository.global_connection() as conn:
        ensure_schema(conn)
        conn.execute('DELETE FROM security_events WHERE at < ?', (_later(days=-EVENTS_DAYS),))
        old = _later(hours=-FORGET_HOURS)
        conn.execute('DELETE FROM sign_in_locks WHERE last_failed_at < ? AND locked_until < ?', (old, old))
        known, remembered = _later(days=-KNOWN_DAYS), _later(days=-BAN_MEMORY_DAYS)
        conn.execute('DELETE FROM network_addresses WHERE last_sign_in_at < ? AND banned_until < ?', (known, remembered))
