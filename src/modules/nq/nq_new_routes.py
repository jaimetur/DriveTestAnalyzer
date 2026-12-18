"""NQ Calls in new routes (ticket #280): the Non-Qualified Calls on the routes a campaign drove and the one before it did not.

The Route Comparison (scoring_route_comparison) finds where two campaigns drove, operator by operator, and splits the cells
driven only in the current one in new stretches: the new cells within 2 km of each other in one route of the CDR, named
``NR-01 · <CDR Route> · <km> km``. A Non-Qualified Call of the current campaign is on a new stretch when the cell of its
start position is one of the stretch of its operator.

- ``locate`` places calls on the cells of a comparison; ``annotate`` adds the Non-Qualified Calls of each new stretch to the
  comparison a page or a document shows (any two campaigns, with the settings of the page).
- The workspace has one comparison of its own for Non-Qualified Calls: the latest campaign of each NR Mode against the one
  before it, with the settings of the NQ Analysis Configuration (``load_settings``), the same for every user. ``refresh``
  keeps the new stretch of each call in ``nq_call_new_routes``, which the filter **NQ Calls in new routes** and the columns
  **New Route** and **CDR Route** read.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np

from src.modules.scoring import scoring_route_comparison as routes

NEW_ROUTES_TABLE = 'nq_call_new_routes'
SETTINGS_STATE_KEY = 'nq_new_routes_settings'
# What the table holds: the comparisons it was filled from and the calls it placed.
FINGERPRINT_STATE_KEY = 'nq_new_routes_fingerprint'
SUMMARY_STATE_KEY = 'nq_new_routes_summary'
# The value of the filter that keeps the calls of every new stretch.
ALL_NEW_ROUTES = 'All new routes'
# A whole route of the CDR in the filter: every new stretch of it.
ROUTE_PREFIX = 'route:'
SETTING_LABELS = {'cell': 'Cell size', 'near': 'Same road tolerance', 'loose_cells': 'Hide patches smaller than',
                  'loose_distance': '…if this close to the other route'}

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {NEW_ROUTES_TABLE} (
    call_key TEXT PRIMARY KEY,
    new_route TEXT NOT NULL DEFAULT '',
    cdr_route TEXT NOT NULL DEFAULT '',
    operator TEXT NOT NULL DEFAULT '',
    nr_mode TEXT NOT NULL DEFAULT '',
    stretch INTEGER NOT NULL DEFAULT 0,
    km REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_{NEW_ROUTES_TABLE}_route ON {NEW_ROUTES_TABLE}(cdr_route);
"""


# ---------------------------------------------------------------------------------------------------------------------
# The settings of the comparison of the workspace
# ---------------------------------------------------------------------------------------------------------------------

def default_settings() -> dict[str, int]:
    return {'cell': routes.CELL_METRES, **{key: default for key, (default, _low, _high) in routes.ROUTE_OPTIONS.items()}}


def normalize_settings(raw: Any, *, strict: bool = False) -> dict[str, int]:
    """The settings, each within its range (its default when not given); ``strict`` refuses what is not valid instead."""
    raw = raw if isinstance(raw, dict) else {}
    settings = default_settings()
    for key in settings:
        if raw.get(key) in (None, ''):
            continue
        try:
            value = int(raw[key])
        except (TypeError, ValueError):
            if strict:
                raise ValueError(f'{SETTING_LABELS[key]} must be a whole number.') from None
            continue
        if key == 'cell':
            if value not in routes.CELL_CHOICES:
                if strict:
                    raise ValueError(f"Cell size must be one of {', '.join(str(choice) for choice in routes.CELL_CHOICES)} m.")
                continue
        else:
            _default, low, high = routes.ROUTE_OPTIONS[key]
            if not low <= value <= high:
                if strict:
                    raise ValueError(f'{SETTING_LABELS[key]} must be from {low} to {high}.')
                value = min(high, max(low, value))
        settings[key] = value
    return settings


def load_settings(task_repository: Any) -> dict[str, int]:
    try:
        stored = json.loads(task_repository.get_workspace_state(SETTINGS_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    return normalize_settings(stored)


def store_settings(task_repository: Any, settings: dict[str, int]) -> None:
    """Keep only what is not its default, so that a workspace that changed nothing follows the defaults."""
    defaults = default_settings()
    changed = {key: value for key, value in normalize_settings(settings).items() if value != defaults[key]}
    task_repository.set_workspace_state(SETTINGS_STATE_KEY, json.dumps(changed))


def setting_changes(before: dict[str, int], after: dict[str, int]) -> list[str]:
    return [f'{SETTING_LABELS[key]}: {before[key]} → {after[key]}' for key in SETTING_LABELS if before[key] != after[key]]


def save_settings(task_repository: Any, raw: Any) -> tuple[dict[str, int], list[str]]:
    before = load_settings(task_repository)
    after = normalize_settings({**before, **(raw if isinstance(raw, dict) else {})}, strict=True)
    store_settings(task_repository, after)
    return after, setting_changes(before, after)


# ---------------------------------------------------------------------------------------------------------------------
# Calls on the cells of a comparison
# ---------------------------------------------------------------------------------------------------------------------

def _cell_codes(longitude: Any, latitude: Any, cell_metres: int) -> np.ndarray:
    row, column = routes._grid(latitude, longitude, cell_metres)
    return ((row + routes._HALF) << 21) | (column + routes._HALF)


def locate(route: dict[str, Any], operators: Any, latitude: Any, longitude: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where some positions fall in a whole comparison (as calculated, not as view_route shows it): the part of the cell of
    each one (-1 off the route of its operator, or without a position), its new stretch (0 for none) and the Region of its
    cell (its number, -1 for none). The operators are their Operator Maps labels, whatever their case."""
    operators = np.asarray([str(value or '').casefold() for value in operators], dtype=object)
    latitude = np.asarray(latitude, dtype='float64')
    longitude = np.asarray(longitude, dtype='float64')
    part = np.full(len(operators), -1, dtype='int64')
    stretch = np.zeros(len(operators), dtype='int64')
    region = np.full(len(operators), -1, dtype='int64')
    valid = np.isfinite(latitude) & np.isfinite(longitude) & (np.abs(latitude) <= 90) & (np.abs(longitude) <= 180) \
        & ~((latitude == 0) & (longitude == 0))
    cell_metres = int(route.get('cell_metres') or routes.CELL_METRES)
    for item in route.get('operators') or []:
        cells = item.get('cells') or []
        chosen = np.flatnonzero(valid & (operators == str(item['operator']).casefold()))
        if not cells or not len(chosen):
            continue
        table = np.asarray([[cell[0], cell[1], cell[2], cell[3], cell[6] if len(cell) > 6 else 0] for cell in cells], dtype='float64')
        codes = _cell_codes(table[:, 0], table[:, 1], cell_metres)
        order = np.argsort(codes)
        codes = codes[order]
        wanted = _cell_codes(longitude[chosen], latitude[chosen], cell_metres)
        found = np.minimum(np.searchsorted(codes, wanted), len(codes) - 1)
        hit = codes[found] == wanted
        rows = order[found[hit]]
        part[chosen[hit]] = table[rows, 2].astype('int64')
        region[chosen[hit]] = table[rows, 3].astype('int64')
        stretch[chosen[hit]] = table[rows, 4].astype('int64')
    return part, stretch, region


def fingerprint_of(parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:32]


# ---------------------------------------------------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------------------------------------------------

TABLE_TITLES = {NEW_ROUTES_TABLE: 'NQ Call New Routes'}
# The new stretch of a call and its route of the CDR (its City, as its CDR names it), in the calls query (``{alias}`` is
# the call, ``nr`` its row of the table).
COLUMNS_SQL = "COALESCE(nr.new_route, '') AS new_route, {alias}.city AS cdr_route"
# The version of what the table holds: another one fills it again.
VERSION = 1


def ensure_tables(connection: Any) -> None:
    from src.modules.core.repository import schema_in_place
    if not schema_in_place(connection, SCHEMA):
        connection.executescript(SCHEMA)


def _nq() -> Any:
    from src.modules.nq import non_qualified_calls
    return non_qualified_calls


def route_source(settings: dict[str, int]) -> dict[str, Any]:
    """What the Route Comparison of CDR Analysis compares with these settings (no Saved Scoring: no filters of its own)."""
    from src.modules.cdr.nr_mode import NSA_VS_SA
    options = routes.normalize_route_options(settings)
    return {'id': None, 'name': 'Non-Qualified Calls', 'nr_mode': NSA_VS_SA, 'dataset_ids': [], 'context_filters': {},
            'area_summary': {'route_options': options}}


def workspace_comparisons(task_repository: Any) -> list[dict[str, Any]]:
    """The comparisons of the workspace, prepared: the latest campaign of each NR Mode against the one before it, every
    service, with the settings of the workspace (none for an NR Mode without two campaigns to compare)."""
    settings = load_settings(task_repository)
    source = route_source(settings)
    try:
        offered = routes.route_options(task_repository, source)
    except ValueError:
        return []
    prepared = []
    for nr_mode in offered['nr_modes']:
        chosen = offered['by_nr_mode'].get(nr_mode) or {}
        if not chosen.get('campaign_a') or not chosen.get('campaign_b'):
            continue
        try:
            prepared.append(routes.prepare_route(task_repository, source, {'nr_mode': nr_mode, **chosen, 'cell': settings['cell'],
                                                                           'service': 'all'}))
        except ValueError:
            continue
    return prepared


def fingerprint(task_repository: Any, comparisons: list[dict[str, Any]] | None = None) -> str:
    """What the table depends on: the comparisons of the workspace (their CDRs, campaigns, settings and Operator Maps) and
    the latest versions of the calls."""
    nq = _nq()
    comparisons = workspace_comparisons(task_repository) if comparisons is None else comparisons
    return fingerprint_of([VERSION, [item['key'] for item in comparisons], str(task_repository.get_workspace_state(nq.LATEST_STATE_KEY) or '')])


def campaign_calls(task_repository: Any, route: dict[str, Any], service: str = 'all') -> list[dict[str, Any]]:
    """The Non-Qualified Calls (the latest version of each one, as the module lists them) of the current campaign of a
    comparison: their key, operator and start position."""
    from src.modules.cdr.cdr_auto_selection import campaign_identity
    nq = _nq()
    campaign = route['campaigns']['b']
    wanted = {campaign_identity(value) for value in [campaign.get('value'), *(campaign.get('spellings') or [])] if value}
    nr_mode = str((route.get('selection') or {}).get('nr_mode') or '')
    with task_repository.connection() as connection:
        rows = connection.execute(
            f"SELECT call_key, operator, service, campaign, latitude, longitude FROM {nq.NQ_CALL_LATEST_TABLE} "
            f"WHERE version_state NOT IN {nq.UNLISTED_VERSION_STATES} AND nr_mode = ?", (nr_mode,)).fetchall()
    return [{'call_key': str(row['call_key']), 'operator': str(row['operator'] or ''), 'latitude': row['latitude'], 'longitude': row['longitude'],
             'service': str(row['service'] or '')}
            for row in rows if campaign_identity(row['campaign']) in wanted and (service == 'all' or str(row['service']) == service)]


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float('nan')


def _located(route: dict[str, Any], calls: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return locate(route, [call['operator'] for call in calls], [_number(call['latitude']) for call in calls],
                  [_number(call['longitude']) for call in calls])


# ---------------------------------------------------------------------------------------------------------------------
# The new stretch of each call of the workspace
# ---------------------------------------------------------------------------------------------------------------------

_running: set[str] = set()


def needs_refresh(task_repository: Any) -> bool:
    """Whether what the table depends on changed since it was filled (never while it cannot be told: the idle check of the
    server goes on)."""
    try:
        current = fingerprint(task_repository)
        return str(task_repository.get_workspace_state(FINGERPRINT_STATE_KEY) or '') != current
    except Exception:
        return False


def refresh(task_repository: Any, username: str = 'system') -> dict[str, Any]:
    """Fill the table again: compare the routes of the workspace (read from the scoring cache when they were calculated)
    and place the Non-Qualified Calls of each current campaign on its new stretches."""
    from src.modules.scoring import scoring_cache
    nq = _nq()
    comparisons = workspace_comparisons(task_repository)
    nq.refresh_latest_calls(task_repository)
    stamp = fingerprint(task_repository, comparisons)
    rows: list[tuple[Any, ...]] = []
    summary = []
    for prepared in comparisons:
        route = routes.read_route(task_repository, prepared['key'])
        if not route:
            scoring_cache.starting(task_repository, routes.CACHE_KIND, prepared['key'])
            route = (routes.CALCULATE or routes.calculate_route)(task_repository, prepared, lambda _progress, _message: None)
            scoring_cache.write(task_repository, routes.CACHE_KIND, prepared['key'], route)
        calls = campaign_calls(task_repository, route)
        _part, stretch, _region = _located(route, calls)
        stretches = {(str(item['operator']).casefold(), int(entry['number'])): entry
                     for item in route.get('operators') or [] for entry in item.get('new_routes') or []}
        placed = 0
        for call, number in zip(calls, stretch.tolist()):
            entry = stretches.get((call['operator'].casefold(), int(number))) if number else None
            if entry is None:
                continue
            placed += 1
            rows.append((call['call_key'], entry['name'], entry['cdr_route'], call['operator'], prepared['selection']['nr_mode'],
                         int(number), float(entry['km'])))
        summary.append({'key': prepared['key'], 'nr_mode': prepared['selection']['nr_mode'],
                        'previous': route['campaigns']['a']['label'], 'current': route['campaigns']['b']['label'],
                        'calls': len(calls), 'new': placed})
    with task_repository.connection() as connection:
        ensure_tables(connection)
        connection.execute(f'DELETE FROM {NEW_ROUTES_TABLE}')
        if rows:
            connection.executemany(
                f'INSERT OR REPLACE INTO {NEW_ROUTES_TABLE} (call_key, new_route, cdr_route, operator, nr_mode, stretch, km) '
                'VALUES (?, ?, ?, ?, ?, ?, ?)', rows)
    task_repository.set_workspace_state(SUMMARY_STATE_KEY, json.dumps(summary))
    task_repository.set_workspace_state(FINGERPRINT_STATE_KEY, stamp)
    # (A workspace without two campaigns to compare has nothing to tell, each time its CDRs are indexed.)
    if summary:
        task_repository.try_add_log(username, 'nq_new_routes_calculated', json.dumps({'comparisons': summary, 'settings': load_settings(task_repository)}))
    return {'comparisons': summary}


def start(task_repository: Any, submit: Any, username: str = 'system') -> bool:
    """Fill the table in the background unless it is on its way; whether it was started."""
    key = str(task_repository.db_path)
    if key in _running:
        return False
    _running.add(key)

    def run() -> None:
        try:
            refresh(task_repository, username)
        except Exception as exc:  # The next idle check tries again once what it depends on changes.
            task_repository.try_add_log(username, 'nq_new_routes_failed', json.dumps({'error': str(exc) or type(exc).__name__}))
            try:
                task_repository.set_workspace_state(FINGERPRINT_STATE_KEY, fingerprint(task_repository))
            except Exception:
                pass
        finally:
            _running.discard(key)
    submit(run)
    return True


def summary(task_repository: Any) -> list[dict[str, Any]]:
    try:
        stored = json.loads(task_repository.get_workspace_state(SUMMARY_STATE_KEY) or '[]')
    except (TypeError, ValueError):
        stored = []
    return [item for item in stored if isinstance(item, dict)] if isinstance(stored, list) else []


# When each workspace was last checked for what its table depends on, by a page: at most once a minute.
_checked: dict[str, float] = {}
CHECK_SECONDS = 60


def ensure_fresh(task_repository: Any, submit: Any, username: str = 'system') -> bool:
    """Fill the table in the background when what it depends on changed, as the idle check of the server does, for the
    page that reads it (a busy server is never idle); whether it is being filled."""
    import time
    key = str(task_repository.db_path)
    if key in _running:
        return True
    now = time.monotonic()
    if now - _checked.get(key, -CHECK_SECONDS) < CHECK_SECONDS:
        return False
    _checked[key] = now
    return needs_refresh(task_repository) and start(task_repository, submit, username)


def filter_payload(task_repository: Any, submit: Any = None) -> dict[str, Any]:
    """What the filter **NQ Calls in new routes** offers: the new stretches with calls (their route of the CDR, operator, NR
    Mode and calls), the comparisons they come from and the settings; with ``submit``, the table is filled in the
    background when it is out of date (``pending``)."""
    pending = bool(submit) and ensure_fresh(task_repository, submit)
    with task_repository.connection() as connection:
        try:
            rows = connection.execute(
                f'SELECT new_route, cdr_route, operator, nr_mode, MAX(km) AS km, COUNT(*) AS calls FROM {NEW_ROUTES_TABLE} '
                'GROUP BY new_route, cdr_route, operator, nr_mode').fetchall()
        except Exception:
            rows = []
    stretches = [{'name': str(row['new_route']), 'cdr_route': str(row['cdr_route']), 'operator': str(row['operator']),
                  'nr_mode': str(row['nr_mode']), 'km': float(row['km'] or 0), 'calls': int(row['calls'])} for row in rows]
    stretches.sort(key=lambda item: (item['cdr_route'].casefold(), -item['km'], item['name'], item['operator']))
    return {'all': ALL_NEW_ROUTES, 'stretches': stretches, 'comparisons': summary(task_repository), 'pending': pending,
            'settings': load_settings(task_repository), 'defaults': default_settings(), 'cell_choices': list(routes.CELL_CHOICES),
            'ranges': {key: [low, high] for key, (_default, low, high) in routes.ROUTE_OPTIONS.items()}, 'labels': SETTING_LABELS}


# ---------------------------------------------------------------------------------------------------------------------
# The Non-Qualified Calls of the comparison a page or a document shows
# ---------------------------------------------------------------------------------------------------------------------

def nq_link(values: list[str], operator: str, nr_mode: str) -> str:
    from urllib.parse import quote
    return (f"/non-qualified-calls#new-routes={quote('|'.join(values), safe='')}&operator={quote(operator, safe='')}"
            f"&nr_mode={quote(nr_mode, safe='')}")


def annotate(task_repository: Any, route: dict[str, Any] | None, view: dict[str, Any] | None) -> dict[str, Any] | None:
    """A comparison as shown (``view``, of view_route) with the Non-Qualified Calls of its current campaign: those of each
    new stretch, and of each operator on its new routes and on the routes driven in both campaigns, with their rate over
    the tests. ``route`` is the comparison as calculated. Without the tables of Non-Qualified Calls it is returned as it is."""
    if not route or not view or not view.get('operators'):
        return view
    nq = _nq()
    try:
        if not nq._schema_ready(task_repository):
            return view
        nq.refresh_latest_calls(task_repository)
        service = str((route.get('selection') or {}).get('service') or 'all')
        calls = campaign_calls(task_repository, route, service)
        # (The comparison of the workspace the table was filled from: its key tells its CDRs, campaigns and settings.)
        linked = route.get('key') in {item.get('key') for item in summary(task_repository)}
    except Exception:
        return view
    part, stretch, region = _located(route, calls)
    chosen = view.get('region_filter') or {}
    names = list(route.get('regions') or [])
    wanted = {index for index, name in enumerate(names) if name in (chosen.get('values') or [])}

    def shown(index: int) -> bool:
        return True if not chosen.get('values') else (index in wanted) != bool(chosen.get('exclude'))
    operators = np.asarray([call['operator'].casefold() for call in calls], dtype=object)
    nr_mode = str((route.get('selection') or {}).get('nr_mode') or '')
    comparison = f"{route['campaigns']['a']['label']} against {route['campaigns']['b']['label']}"
    note = '' if linked else ('Non-Qualified Calls filters by the new routes of the comparison of the workspace (the latest campaign '
                              'of each NR Mode against the one before it, every service, with the settings of the NQ Analysis '
                              f'Configuration), not by this one ({comparison}).')
    items = []
    for item in view['operators']:
        own = np.flatnonzero(operators == str(item['operator']).casefold())
        visible = np.asarray([shown(int(value)) for value in region[own]], dtype=bool) if len(own) else np.zeros(0, dtype=bool)
        located = part[own] >= 0
        counts: dict[int, int] = {}
        for number in stretch[own][visible & (stretch[own] > 0)].tolist():
            counts[int(number)] = counts.get(int(number), 0) + 1
        new_routes = [{**entry, 'nq_calls': counts.get(int(entry['number']), 0)} for entry in item.get('new_routes') or []]
        if linked:
            by_route: dict[str, list[str]] = {}
            for entry in new_routes:
                if entry['nq_calls']:
                    by_route.setdefault(entry['cdr_route'], []).append(entry['name'])
            new_routes = [{**entry, 'nq_url': nq_link([entry['name']], item.get('label') or item['operator'], nr_mode),
                           'nq_route_url': nq_link(by_route.get(entry['cdr_route'], [entry['name']]), item.get('label') or item['operator'], nr_mode)}
                          for entry in new_routes]
        new = sum(entry['nq_calls'] for entry in new_routes)
        common = int((visible & (part[own] == routes.BOTH)).sum())
        # Where each call started, for the map: [longitude, latitude, its new stretch (0 on none), its service (the number of
        # routes.NQ_SERVICES: Voice, Data, Speech)].
        points = [[round(_number(calls[index]['longitude']), 5), round(_number(calls[index]['latitude']), 5), int(stretch[index]),
                   routes.NQ_SERVICES.index(calls[index]['service']) if calls[index]['service'] in routes.NQ_SERVICES else 0]
                  for index in own[visible & located].tolist()]
        unlocated = 0 if chosen.get('values') else int((~located).sum())
        tests_new = sum(int(entry['tests']) for entry in new_routes)
        tests_common = int((item.get('summary') or {}).get('tests_b_common') or 0)
        items.append({**item, 'new_routes': new_routes, 'nq_points': points, 'nq': {
            'new': new, 'common': common, 'unlocated': unlocated,
            'campaign': int((visible & located).sum()) + unlocated,
            'rate_new': round(100 * new / tests_new, 2) if tests_new else None,
            'rate_common': round(100 * common / tests_common, 2) if tests_common else None,
            'url': nq_link([ALL_NEW_ROUTES], item.get('label') or item['operator'], nr_mode) if linked else '', 'note': note}})
    return {**view, 'operators': items}
