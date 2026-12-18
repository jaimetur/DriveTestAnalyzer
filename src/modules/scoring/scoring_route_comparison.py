"""Route Comparison (ticket #212): where two campaigns drove, operator by operator.

The tests of each campaign (Data tests, Voice calls and Speech samples, at their start position) are grouped in square
cells of about ``CELL_METRES`` on a side, the same grid for both campaigns. Each cell is driven in both campaigns (the other
campaign drove it or a cell next to it), only in the previous one (no longer driven) or only in the current one (new). The cells give the kilometres of route of each
part (a cell stands for its side of road), and the stretches that differ are grouped by the City or Region of their tests.

A comparison is calculated in the background once (its key: the CDRs, the filters, the Operator Maps and the cell size) and
kept in the scoring cache of the workspace, and so are the cells of each CDR: another comparison that uses a CDR again
only compares its cells. It is a mode of CDR Analysis (it was a step of the Scoring), in its PowerPoint and Word and in the
CDR Analysis section of the Bundle Report Templates.
"""
from __future__ import annotations

import json
import math
import threading
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from src.modules.cdr.cdr_auto_selection import campaign_identity
from src.modules.core import job_queue
from src.modules.cdr.cdr_field_profiles import workspace_field_profile
from src.modules.cdr.column_names import campaign_sort_key, resolve_column_name
from src.modules.cdr.nr_mode import NSA_VS_SA, normalize_scoring_nr_mode, nr_mode_label
from src.modules.mapping.value_maps import ValueMapper, field_kind
from src.modules.scoring import scoring_cache
from src.modules.scoring.saved_scorings import _filters_key, _load_source_frames, _read_campaigns, _source_snapshot
from src.modules.scoring.scoring_area_summary import whole_country_filters
from src.modules.scoring.scoring_selection import auto_scoring_cdr_ids

CACHE_KIND = 'route-comparison'
# The cells of each CDR, which every comparison that uses it reads.
CELLS_KIND = 'route-cells'
# The version of the calculation: a new one calculates every comparison again.
ROUTE_VERSION = 8
# The version of the cells of each CDR (read again only when it changes).
CELLS_VERSION = 4
CELL_METRES = 250
CELL_CHOICES = (100, 250, 500, 1000)
METRES_PER_DEGREE = 111_320.0
# The parts of a route: driven in both campaigns, only in the first one, only in the second one.
BOTH, ONLY_A, ONLY_B = 0, 1, 2
PARTS = {BOTH: 'both', ONLY_A: 'only_a', ONLY_B: 'only_b'}
SERVICES = ('data', 'voice', 'speech')
# The stretches that differ listed for each operator.
TOP_STRETCHES = 15
# The fewest cells of a stretch: a few cells apart are a detour, not a route of their own.
MIN_STRETCH_CELLS = 4
# The options of step 7 (Route Comparison), with their default and range: ``near`` (a cell is driven in both when the other
# campaign drove it or a cell this many cells away), ``loose_cells`` (fewer cells of one campaign next to each other than
# this, 0 for none, are the same road...) and ``loose_distance`` (...when they are this many cells or fewer from the route
# of the other campaign).
ROUTE_OPTIONS = {'near': (1, 0, 3), 'loose_cells': (4, 0, 20), 'loose_distance': (2, 0, 5)}
# The new stretches (ticket #280): the cells driven only in the current campaign next to each other inside one route of the
# CDR (its City: G_Level_4 in NetCheck). Cells about this far apart are still the same stretch, whatever the cell size: a
# road driven fast leaves kilometres without a test (in the UK campaigns of 2026 a new road is one stretch with 5 km, and
# was cut in pieces with 1 km). The new cells are gathered in squares of half this side: those of one route in the same
# square or in two squares next to each other are one stretch.
STRETCH_REACH_METRES = 5000
# The pieces shorter than this that touch no other stretch are gathered in one stretch per route of the CDR.
MIN_STRETCH_KM = 1.0
# The route of the cells no test names a route of.
UNKNOWN_ROUTE = 'Unknown route'


def normalize_route_options(raw: Any, *, only_changed: bool = False) -> dict[str, int]:
    """The options of a Route Comparison, each a whole number within its range (its default when not given); with
    ``only_changed``, only those that are not the defaults."""
    raw = raw if isinstance(raw, dict) else {}
    options = {}
    for key, (default, low, high) in ROUTE_OPTIONS.items():
        try:
            value = int(raw.get(key, default))
        except (TypeError, ValueError):
            value = default
        options[key] = min(high, max(low, value))
    return {key: value for key, value in options.items() if value != ROUTE_OPTIONS[key][0]} if only_changed else options
KEPT_JOBS = 20
# Its kind in the jobs kept in PostgreSQL (job_queue), resumed after a restart.
JOB_KIND = 'scoring.route_comparison'

_guard = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}


def _job_key(repository: Any, key: str) -> str:
    return f'{repository.db_path}:{key}'


def _durable_key(repository: Any, key: str) -> str:
    """The key of a comparison among the jobs kept in PostgreSQL (job_queue): its workspace and its own key."""
    return f'{Path(repository.db_path).resolve()}:{key}'


# ---------------------------------------------------------------------------------------------------------------------
# What can be compared
# ---------------------------------------------------------------------------------------------------------------------

def route_options(repository: Any, saved_scoring: dict[str, Any]) -> dict[str, Any]:
    """The campaigns the comparison can choose (of each NR Mode, newest first) and what it compares at first: the latest
    campaign of the Saved Scoring against the campaign before it."""
    from src.modules.scoring.scoring_impact import _campaign_entries, _own_campaigns

    profiles = repository.get_scoring_profiles()
    selected = normalize_scoring_nr_mode(saved_scoring.get('nr_mode')) or 'NSA'
    modes = ['NSA', 'SA'] if selected == NSA_VS_SA else [selected]
    campaigns = {mode: [{key: entry[key] for key in ('value', 'spellings', 'label', 'flex')}
                        for entry in _campaign_entries(repository, mode, profiles)] for mode in modes}
    modes = [mode for mode in modes if campaigns[mode]] or modes
    own = _own_campaigns(saved_scoring)

    def defaults_of(entries: list[dict[str, Any]]) -> dict[str, str]:
        usable = [entry for entry in entries if not entry['flex']] or entries
        latest = next((entry for entry in usable if campaign_identity(entry['value']) in own), usable[0] if usable else None)
        older = usable[usable.index(latest) + 1:] if latest else []
        return {'campaign_a': older[0]['value'] if older else '', 'campaign_b': latest['value'] if latest else ''}

    by_nr_mode = {mode: defaults_of(campaigns.get(mode, [])) for mode in modes}
    return {'nr_modes': modes, 'campaigns': campaigns, 'by_nr_mode': by_nr_mode, 'cell_choices': list(CELL_CHOICES),
            'services': list(SERVICES),
            'defaults': {'nr_mode': modes[0], **by_nr_mode[modes[0]], 'cell': CELL_METRES, 'service': 'all'}}


def normalize_selection(raw: Any, options: dict[str, Any]) -> dict[str, Any]:
    """The comparison asked for: what is not given takes its default, and what cannot be compared is refused."""
    raw = raw if isinstance(raw, dict) else {}
    nr_mode = str(raw.get('nr_mode') or '').strip()
    nr_mode = nr_mode if nr_mode in options['nr_modes'] else options['defaults']['nr_mode']
    defaults = {**options['defaults'], **options['by_nr_mode'].get(nr_mode, {}), 'nr_mode': nr_mode}
    selection = {key: str(raw.get(key) or defaults[key]).strip() for key in ('campaign_a', 'campaign_b')}
    selection['nr_mode'] = nr_mode
    try:
        cell = int(raw.get('cell') or defaults['cell'])
    except (TypeError, ValueError):
        cell = CELL_METRES
    selection['cell'] = cell if cell in CELL_CHOICES else CELL_METRES
    service = str(raw.get('service') or 'all').strip().lower()
    selection['service'] = service if service in SERVICES else 'all'
    values = {entry['value'] for entry in options['campaigns'].get(nr_mode, [])}
    for key in ('campaign_a', 'campaign_b'):
        if selection[key] not in values:
            raise ValueError(f'Choose two campaigns of {nr_mode_label(nr_mode)} with Data, Voice and Speech CDRs.')
    if selection['campaign_a'] == selection['campaign_b']:
        raise ValueError('Choose two different campaigns to compare.')
    # The earlier campaign first, whichever was chosen first.
    if campaign_sort_key(selection['campaign_a']) > campaign_sort_key(selection['campaign_b']):
        selection['campaign_a'], selection['campaign_b'] = selection['campaign_b'], selection['campaign_a']
    return selection


def _campaign_run(repository: Any, saved_scoring: dict[str, Any], nr_mode: str, entry: dict[str, Any]) -> dict[str, Any]:
    """The CDRs and filters of one campaign: those of the Saved Scoring that hold it, else those the campaign uses by itself,
    with the filters of the Saved Scoring on the whole country (the route is the whole drive)."""
    wanted = {campaign_identity(value) for value in entry['spellings']}
    own = [dataset_id for dataset_id, campaigns in _read_campaigns(repository, [int(value) for value in saved_scoring.get('dataset_ids') or []]).items()
           if any(campaign_identity(value) in wanted for value in campaigns)]
    dataset_ids = sorted(own or auto_scoring_cdr_ids(repository, nr_mode, list(entry['spellings'])))
    if not dataset_ids:
        raise ValueError(f"The campaign {entry['label']} has no Data, Voice and Speech CDRs of {nr_mode_label(nr_mode)}.")
    filters = {**whole_country_filters(saved_scoring.get('resolved_context_filters') or saved_scoring.get('context_filters') or {}),
               'Campaign': list(entry['spellings'])}
    # Operator, not Vendor: the route of an operator is the same whatever served it.
    filters.pop('Vendor', None)
    _sources, _campaigns, fingerprint = _source_snapshot(repository, dataset_ids, expected_nr_mode=nr_mode)
    return {'campaign': entry['value'], 'label': entry['label'], 'dataset_ids': dataset_ids, 'filters': filters,
            'fingerprint': fingerprint}


def prepare_route(repository: Any, saved_scoring: dict[str, Any], raw_selection: Any = None) -> dict[str, Any]:
    """What a comparison calculates and its key."""
    options = route_options(repository, saved_scoring)
    selection = normalize_selection(raw_selection, options)
    entries = {entry['value']: entry for entry in options['campaigns'][selection['nr_mode']]}
    runs = {'a': _campaign_run(repository, saved_scoring, selection['nr_mode'], entries[selection['campaign_a']]),
            'b': _campaign_run(repository, saved_scoring, selection['nr_mode'], entries[selection['campaign_b']])}
    # The options of step 7 of the Saved Scoring (its defaults when it has none).
    options = normalize_route_options((saved_scoring.get('area_summary') or {}).get('route_options'))
    key = scoring_cache.key_of({
        'kind': CACHE_KIND, 'version': ROUTE_VERSION, 'selection': selection, 'options': options,
        'runs': {name: [run['fingerprint'], _filters_key(run['filters'])] for name, run in runs.items()},
        'operator_groups': repository.list_operator_mapping_groups(),
    })
    return {'key': key, 'selection': selection, 'options': options, 'runs': runs, 'saved_scoring_id': saved_scoring.get('id'),
            'saved_scoring_name': saved_scoring.get('name') or ''}


# ---------------------------------------------------------------------------------------------------------------------
# The calculation
# ---------------------------------------------------------------------------------------------------------------------

def _positions(frame: pd.DataFrame, kind: str, profile: Any, mapper: ValueMapper) -> pd.DataFrame:
    """The operator, latitude, longitude, City and Region of the located tests of a CDR type."""
    columns = list(frame.columns)
    latitude = pd.Series(float('nan'), index=frame.index)
    longitude = pd.Series(float('nan'), index=frame.index)
    for lat_name, lon_name in profile.coordinate_sources.get(kind, ()):
        lat_column, lon_column = resolve_column_name(columns, lat_name), resolve_column_name(columns, lon_name)
        if lat_column is None or lon_column is None:
            continue
        missing = latitude.isna()
        latitude = latitude.where(~missing, pd.to_numeric(frame[lat_column], errors='coerce'))
        longitude = longitude.where(~missing, pd.to_numeric(frame[lon_column], errors='coerce'))
    operator_column = resolve_column_name(columns, 'Operator')
    if operator_column is None:
        return pd.DataFrame(columns=['operator', 'latitude', 'longitude', 'city', 'region', 'zone'])

    def area(field: str) -> pd.Series:
        for name in profile.area_fields.get(field, (field,)):
            column = resolve_column_name(columns, name)
            if column is not None:
                return frame[column].astype('string').fillna('').str.strip()
        return pd.Series('', index=frame.index, dtype='string')
    # The type of the route (Big Cities, Roads, Highway...): the most detailed environment column that has it.
    zone = pd.Series('', index=frame.index, dtype='string')
    for name in reversed(tuple(profile.environment_columns)):
        column = resolve_column_name(columns, name)
        if column is not None:
            zone = zone.where(zone != '', frame[column].astype('string').fillna('').str.strip())
    raw = frame[operator_column].astype('string').fillna('').str.strip()
    # The Operator Maps label of each operator; those they exclude are left out.
    labels = {value: str(mapper.map(field_kind('operator'), value)) for value in raw.unique() if value}
    labels = {value: label for value, label in labels.items() if not mapper.excludes_operator(value, label)}
    result = pd.DataFrame({'operator': raw.map(labels).fillna(''), 'latitude': latitude, 'longitude': longitude,
                           'city': area('City'), 'region': area('Region'), 'zone': zone})
    valid = (result['operator'] != '') & result['latitude'].between(-90, 90) & result['longitude'].between(-180, 180) \
        & ~((result['latitude'] == 0) & (result['longitude'] == 0))
    return result.loc[valid]


def _grid(latitude: Any, longitude: Any, cell_metres: int) -> tuple[np.ndarray, np.ndarray]:
    """The cell (row, column) of each position on one grid for every CDR: rows of ``cell_metres`` of latitude, and in each
    row columns of ``cell_metres`` of longitude at the latitude of its middle."""
    lat_step = cell_metres / METRES_PER_DEGREE
    row = np.floor(np.asarray(latitude, dtype='float64') / lat_step).astype('int64')
    column = np.floor(np.asarray(longitude, dtype='float64') / _lon_step(row, cell_metres)).astype('int64')
    return row, column


def _lon_step(row: Any, cell_metres: int) -> np.ndarray:
    middle = (np.asarray(row, dtype='float64') + 0.5) * (cell_metres / METRES_PER_DEGREE)
    return cell_metres / (METRES_PER_DEGREE * np.maximum(0.05, np.cos(np.radians(middle))))


CELL_COLUMNS = ['operator', 'row', 'column', 'city', 'region', 'zone', 'tests']


def cells_of(positions: pd.DataFrame, cell_metres: int) -> pd.DataFrame:
    """The tests of some positions in each cell, by operator, City, Region and type of route."""
    if positions.empty:
        return pd.DataFrame(columns=CELL_COLUMNS)
    row, column = _grid(positions['latitude'], positions['longitude'], cell_metres)

    def text(field: str) -> Any:
        return positions[field].astype(str).to_numpy() if field in positions.columns else ''
    frame = pd.DataFrame({'operator': positions['operator'].astype(str).to_numpy(), 'row': row, 'column': column,
                          'city': text('city'), 'region': text('region'), 'zone': text('zone')})
    return frame.groupby(['operator', 'row', 'column', 'city', 'region', 'zone'], sort=False).size().rename('tests').reset_index()


def _cdr_cells(repository: Any, source: dict[str, Any], filters: dict[str, Any], cell_metres: int, profile: Any,
               mapper: ValueMapper, operator_groups: Any) -> pd.DataFrame:
    """The cells of one CDR, kept in the scoring cache: a CDR is read once for every comparison and Saved Scoring that
    uses it with the same filters, cell size and Operator Maps."""
    key = scoring_cache.key_of({'kind': CELLS_KIND, 'version': CELLS_VERSION, 'signature': source['signature'],
                                'filters': _filters_key(filters), 'cell': cell_metres, 'operator_groups': operator_groups})
    kept = scoring_cache.read(repository, CELLS_KIND, key)
    if isinstance(kept, dict) and set(kept) == set(CELL_COLUMNS):
        return pd.DataFrame(kept, columns=CELL_COLUMNS)
    kind = str(source['metadata']['kind'])

    def columns_of(kind: str, _levels: list[str]) -> list[str]:
        wanted = ['Operator', 'Campaign']
        for pair in profile.coordinate_sources.get(kind, ()):
            wanted.extend(pair)
        for field in ('City', 'Region'):
            wanted.extend(profile.area_fields.get(field, (field,)))
        wanted.extend(profile.environment_columns)
        return list(dict.fromkeys(wanted))
    try:
        frames = _load_source_frames(repository, [{**source, 'levels': ['Operator']}], lambda *_args: None, columns_of,
                                     filters, columnar=True, kinds={kind})
    except ValueError:
        # (A CDR without rows for these filters drives nowhere.)
        frames = {}
    frame = frames.get(kind)
    cells = cells_of(_positions(frame, kind, profile, mapper), cell_metres) if frame is not None and len(frame) else \
        pd.DataFrame(columns=CELL_COLUMNS)
    scoring_cache.write(repository, CELLS_KIND, key, {column: cells[column].tolist() for column in CELL_COLUMNS})
    return cells


def _read_cells(repository: Any, run: dict[str, Any], nr_mode: str, service: str, cell_metres: int,
                report: Callable[[str], None]) -> pd.DataFrame:
    """The cells of the tests of a campaign: those of each of its CDRs of the services compared."""
    profile = workspace_field_profile(repository)
    mapper = ValueMapper.from_repository(repository)
    operator_groups = repository.list_operator_mapping_groups()
    report(f"Reading the positions of the tests of {run['label']}")
    sources, _campaigns, _fingerprint = _source_snapshot(repository, run['dataset_ids'], expected_nr_mode=nr_mode)
    kinds = SERVICES if service == 'all' else (service,)
    parts = [_cdr_cells(repository, source, run['filters'], cell_metres, profile, mapper, operator_groups)
             for source in sources if str(source['metadata']['kind']) in kinds]
    parts = [part for part in parts if len(part)]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=CELL_COLUMNS)


def _most_tests(cells: pd.DataFrame, field: str) -> pd.DataFrame:
    """The value of ``field`` (City or Region) most tests of each cell name (none when no test names one)."""
    named = cells.loc[cells[field] != ''].groupby(['operator', 'row', 'column', field], sort=False)['tests'].sum().reset_index()
    named = named.sort_values(['tests', field], ascending=[False, True], kind='stable')
    return named.drop_duplicates(['operator', 'row', 'column'])[['operator', 'row', 'column', field]]


def _codes(cells: pd.DataFrame, operators: dict[str, int]) -> np.ndarray:
    """One number per cell of an operator (rows and columns within a million cells of the equator and meridian)."""
    operator = cells['operator'].map(operators).to_numpy(dtype='int64')
    return (operator << 42) | ((cells['row'].to_numpy(dtype='int64') + _HALF) << 21) | (cells['column'].to_numpy(dtype='int64') + _HALF)


_HALF = 1 << 20
_NEIGHBOURS = np.asarray([(down << 21) + across for down in (-1, 0, 1) for across in (-1, 0, 1)], dtype='int64')


def _offsets(distance: int) -> np.ndarray:
    """The cells within ``distance`` cells of a cell (itself included), as offsets of its number."""
    return np.asarray([(down << 21) + across for down in range(-distance, distance + 1)
                       for across in range(-distance, distance + 1)], dtype='int64')


def _isolated_cells(codes: np.ndarray, parts: np.ndarray, driven: dict[str, np.ndarray],
                    loose_cells: int = MIN_STRETCH_CELLS, loose_distance: int = 2) -> np.ndarray:
    """The cells of one campaign only that are noise, not a route that changed: groups of fewer than MIN_STRETCH_CELLS cells
    next to each other within two cells of the route of the other campaign (its tests fall a little further along the
    same road, or fewer of them). A changed route is a long stretch, which is kept."""
    noise = np.zeros(len(codes), dtype=bool)
    if loose_cells <= 0:
        return noise
    near_offsets = _offsets(loose_distance)
    position = {int(code): index for index, code in enumerate(codes)}
    for part, other in ((ONLY_A, 'b'), (ONLY_B, 'a')):
        members = {int(code) for code in codes[parts == part]}
        if not members:
            continue
        other_near = set(np.unique((driven[other][:, None] + near_offsets[None, :]).ravel()).tolist()) if len(driven[other]) else set()
        seen: set[int] = set()
        for start in members:
            if start in seen:
                continue
            # The cells of this part next to each other (eight neighbours).
            group, queue = [start], [start]
            seen.add(start)
            while queue:
                code = queue.pop()
                for offset in _NEIGHBOURS:
                    neighbour = code + int(offset)
                    if neighbour in members and neighbour not in seen:
                        seen.add(neighbour)
                        group.append(neighbour)
                        queue.append(neighbour)
            if len(group) < loose_cells and any(code in other_near for code in group):
                for code in group:
                    noise[position[code]] = True
    return noise


def compare_cells(first: pd.DataFrame, second: pd.DataFrame, cell_metres: int = CELL_METRES,
                  options: dict[str, Any] | None = None, counted: tuple[pd.DataFrame, pd.DataFrame] | None = None) -> dict[str, Any]:
    """The route of every operator in both campaigns, cell by cell: the cells, their part, the kilometres and tests of each
    part and the stretches that differ most. ``counted``, the cells of the tests to count in each campaign when they are
    not all those that draw the route (the tests of one service: the route is where the car drove, whatever it tested)."""
    both = pd.concat([first.assign(run=0), second.assign(run=1)], ignore_index=True)
    if both.empty:
        return {'cell_metres': cell_metres, 'operators': []}
    both[['row', 'column', 'tests']] = both[['row', 'column', 'tests']].astype('int64')
    counts = both.groupby(['operator', 'row', 'column', 'run'], sort=False)['tests'].sum().unstack('run', fill_value=0)
    for run in (0, 1):
        if run not in counts.columns:
            counts[run] = 0
    counts = counts.rename(columns={0: 'tests_a', 1: 'tests_b'}).reset_index()
    operators = {name: index for index, name in enumerate(sorted(counts['operator'].unique()))}
    codes = _codes(counts, operators)
    # A cell is driven in both when the other campaign drove it or a cell next to it: the tests of a road fall in
    # neighbouring cells from one campaign to the other (a call every few hundred metres, the GPS fix).
    options = normalize_route_options(options)
    neighbours = _offsets(options['near'])
    near, driven = {}, {}
    for name, column in (('a', 'tests_a'), ('b', 'tests_b')):
        driven[name] = codes[counts[column].to_numpy() > 0]
        near[name] = np.isin(codes, np.unique((driven[name][:, None] + neighbours[None, :]).ravel()))
    parts = np.where(near['a'] & near['b'], BOTH, np.where(near['a'], ONLY_A, ONLY_B))
    # A few cells of one campaign only next to the route of the other are the same road, not a route that changed.
    parts[_isolated_cells(codes, parts, driven, options['loose_cells'], options['loose_distance'])] = BOTH
    counts['part'] = parts
    if counted is not None:
        # The tests counted in each cell: those of the service chosen (none where it has no test).
        for column, frame in zip(('tests_a', 'tests_b'), counted):
            frame = frame.astype({'row': 'int64', 'column': 'int64', 'tests': 'int64'}) if len(frame) else frame
            own = frame.groupby(['operator', 'row', 'column'], sort=False)['tests'].sum().rename(column).reset_index() if len(frame) \
                else pd.DataFrame(columns=['operator', 'row', 'column', column])
            counts = counts.drop(columns=[column]).merge(own, on=['operator', 'row', 'column'], how='left')
            counts[column] = counts[column].fillna(0).astype('int64')
    # The City and Region of each cell: those most of its tests name.
    if 'zone' not in both.columns:
        both['zone'] = ''
    for field in ('city', 'region', 'zone'):
        counts = counts.merge(_most_tests(both, field), on=['operator', 'row', 'column'], how='left')
        counts[field] = counts[field].fillna('')
    lat_step = cell_metres / METRES_PER_DEGREE
    counts['latitude'] = (counts['row'] + 0.5) * lat_step
    counts['longitude'] = (counts['column'] + 0.5) * _lon_step(counts['row'], cell_metres)
    cell_km = cell_metres / 1000
    # The Regions of the cells: each cell keeps the number of its Region, so that the comparison can be shown for some
    # Regions only without calculating it again (see view_route).
    regions = sorted(value for value in counts['region'].unique() if value)
    region_index = {value: index for index, value in enumerate(regions)}
    counts['region_index'] = counts['region'].map(region_index).fillna(-1).astype('int64')
    result = []
    for operator, cells in counts.groupby('operator', sort=True):
        numbers, new_routes = _new_stretches(cells, cell_km)
        result.append({
            'operator': str(operator),
            'summary': _summary(cells['part'].to_numpy(), cells['tests_a'].to_numpy(), cells['tests_b'].to_numpy(), cell_km),
            # [longitude, latitude, part, Region (its number, -1 for none), tests of A, tests of B, new stretch (0 for none)]
            'cells': [[float(lon), float(lat), int(part), int(region), int(tests_a), int(tests_b), int(stretch)]
                      for lon, lat, part, region, tests_a, tests_b, stretch
                      in zip(cells['longitude'].round(5), cells['latitude'].round(5), cells['part'], cells['region_index'],
                             cells['tests_a'], cells['tests_b'], numbers)],
            # (Every stretch: view_route keeps the longest of the Regions shown.)
            'stretches': _stretches(cells, cell_km),
            # The new stretches (NR-01...), the longest first.
            'new_routes': new_routes,
        })
    return {'cell_metres': cell_metres, 'regions': regions, 'operators': result}


def stretch_code(number: int) -> str:
    return f'NR-{int(number):02d}'


def _km_text(km: float) -> str:
    return f'{km:,.0f}' if km >= 10 else f'{km:,.1f}'.rstrip('0').rstrip('.')


def stretch_name(number: int, cdr_route: str, km: float) -> str:
    """``NR-01 · Blackburn to Leeds · 62 km``: a new stretch, as every panel and filter names it."""
    return f'{stretch_code(number)} · {cdr_route} · {_km_text(km)} km'


def _new_stretches(cells: pd.DataFrame, cell_km: float) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """The new stretches of the route of one operator: the number of the stretch of each of its cells (0 for the cells that
    are not new) and the stretches, the longest first. A stretch is the new cells about STRETCH_REACH_METRES or less from
    each other in one route of the CDR; the stretches of fewer than MIN_STRETCH_CELLS cells next to another one are part of it (a
    new road that crosses two routes of the CDR is cut where the route changes, not in crumbs)."""
    numbers = np.zeros(len(cells), dtype='int64')
    new = np.flatnonzero(cells['part'].to_numpy() == ONLY_B)
    if not len(new):
        return numbers, []
    codes = ((cells['row'].to_numpy(dtype='int64')[new] + _HALF) << 21) | (cells['column'].to_numpy(dtype='int64')[new] + _HALF)
    routes = cells['city'].to_numpy(dtype=object)[new]
    index_of = {int(code): index for index, code in enumerate(codes)}
    # The squares that gather the new cells (half the reach on a side), by route of the CDR: the cells of a route in one
    # square, or in two squares next to each other, are one stretch.
    side = max(1, round(STRETCH_REACH_METRES / 2 / (cell_km * 1000)))
    square_row = cells['row'].to_numpy(dtype='int64')[new] // side
    square_column = cells['column'].to_numpy(dtype='int64')[new] // side
    squares: dict[tuple[Any, int, int], int] = {}
    square_of = np.asarray([squares.setdefault((routes[index], int(square_row[index]), int(square_column[index])), len(squares))
                            for index in range(len(new))], dtype='int64')
    joined_square = list(range(len(squares)))

    def square_root(item: int) -> int:
        while joined_square[item] != item:
            joined_square[item] = joined_square[joined_square[item]]
            item = joined_square[item]
        return item
    for (route, down, across), item in squares.items():
        for step_down in (-1, 0, 1):
            for step_across in (-1, 0, 1):
                other = squares.get((route, down + step_down, across + step_across))
                if other is not None and square_root(other) != square_root(item):
                    joined_square[square_root(other)] = square_root(item)
    roots: dict[int, int] = {}
    group = np.asarray([roots.setdefault(square_root(int(item)), len(roots)) for item in square_of], dtype='int64')
    members: list[list[int]] = [[] for _ in roots]
    for index, number in enumerate(group.tolist()):
        members[number].append(index)
    # The stretches each one touches: those with a cell within two cells of one of its own.
    touching: list[set[int]] = [set() for _ in roots]
    offsets = [int(offset) for offset in _offsets(2) if offset]
    for index, code in enumerate(codes):
        for offset in offsets:
            other = index_of.get(int(code) + offset)
            if other is not None and group[other] != group[index]:
                touching[group[index]].add(int(group[other]))
    # A short stretch joins the longest one it touches (the shortest ones first, so that crumbs gather on their road).
    parent = list(range(len(members)))

    def root(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item
    size = [len(found) for found in members]
    for item in sorted(range(len(members)), key=lambda value: (len(members[value]), value)):
        if len(members[item]) >= MIN_STRETCH_CELLS or not touching[item]:
            continue
        own = root(item)
        others = {root(other) for other in touching[item]} - {own}
        if not others:
            continue
        target = max(others, key=lambda value: (size[value], -value))
        parent[own] = target
        size[target] += size[own]
    joined: dict[int, list[int]] = {}
    for item, found in enumerate(members):
        joined.setdefault(root(item), []).extend(found)
    # The pieces of less than a kilometre left alone (a detour of a street, a patch of a few cells) are one stretch per
    # route of the CDR, not a row each: with small cells a campaign leaves hundreds of them.
    short_cells = max(1, round(MIN_STRETCH_KM / cell_km))
    gathered: dict[Any, list[int]] = {}
    for key in [key for key, found in joined.items() if len(found) < short_cells]:
        found = joined.pop(key)
        gathered.setdefault(_most_common(pd.Series(routes[found])), []).extend(found)
    for offset, found in enumerate(gathered.values()):
        joined[-1 - offset] = found
    longitude = cells['longitude'].to_numpy(dtype='float64')[new]
    latitude = cells['latitude'].to_numpy(dtype='float64')[new]
    tests = cells['tests_b'].to_numpy(dtype='int64')[new]
    regions = cells['region'].to_numpy(dtype=object)[new]
    zones = cells['zone'].to_numpy(dtype=object)[new] if 'zone' in cells.columns else np.full(len(new), '', dtype=object)
    stretches = []
    for found in joined.values():
        found = np.asarray(sorted(found), dtype='int64')
        # (Its route of the CDR: that of most of its cells, as a stretch that took in a few cells of another route.)
        route = _most_common(pd.Series(routes[found])) or UNKNOWN_ROUTE
        # Where its number is written: its cell nearest to the middle of the stretch.
        middle = int(found[np.argmin((longitude[found] - longitude[found].mean()) ** 2 + (latitude[found] - latitude[found].mean()) ** 2)])
        stretches.append({
            'cells': found, 'cdr_route': route, 'zone': _most_common(pd.Series(zones[found])), 'region': _most_common(pd.Series(regions[found])),
            'km': round(len(found) * cell_km, 2), 'tests': int(tests[found].sum()),
            'bounds': [round(float(longitude[found].min()), 5), round(float(latitude[found].min()), 5),
                       round(float(longitude[found].max()), 5), round(float(latitude[found].max()), 5)],
            'center': [round(float(longitude[middle]), 5), round(float(latitude[middle]), 5)],
            'first': int(codes[found].min()),
        })
    stretches.sort(key=lambda item: (-len(item['cells']), item['cdr_route'], item['first']))
    result = []
    for number, item in enumerate(stretches, start=1):
        numbers[new[item.pop('cells')]] = number
        item.pop('first')
        result.append({'number': number, 'code': stretch_code(number), 'name': stretch_name(number, item['cdr_route'], item['km']), **item})
    return numbers, result


def _summary(parts: np.ndarray, tests_a: np.ndarray, tests_b: np.ndarray, cell_km: float) -> dict[str, Any]:
    """The kilometres of each part of a route and the tests of each campaign, from its cells."""
    parts = np.asarray(parts, dtype='int64')
    tests_a = np.asarray(tests_a, dtype='int64')
    tests_b = np.asarray(tests_b, dtype='int64')
    both = parts == BOTH
    summary = {
        'km_a': round(float((parts != ONLY_B).sum()) * cell_km, 2), 'km_b': round(float((parts != ONLY_A).sum()) * cell_km, 2),
        'km_both': round(float(both.sum()) * cell_km, 2), 'km_only_a': round(float((parts == ONLY_A).sum()) * cell_km, 2),
        'km_only_b': round(float((parts == ONLY_B).sum()) * cell_km, 2),
        'tests_a': int(tests_a.sum()), 'tests_b': int(tests_b.sum()),
        'tests_a_common': int(tests_a[both].sum()), 'tests_b_common': int(tests_b[both].sum()),
    }
    # (Of every cell either campaign drove.)
    summary['common_share'] = round(100 * float(both.sum()) / max(1, len(parts)), 1)
    return summary


def region_filter(raw: Any) -> dict[str, Any]:
    """The Regions a comparison is shown for: ``{'values': [...], 'exclude': bool}`` (Include keeps only those Regions,
    Exclude every Region but them; no value shows them all)."""
    raw = raw if isinstance(raw, dict) else {}
    values = raw.get('regions') or []
    if isinstance(values, str):
        values = values.split('|')
    values = list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))
    exclude = str(raw.get('region_exclude') or '').strip().lower() in {'1', 'true', 'yes', 'exclude'}
    return {'values': values, 'exclude': bool(values) and exclude}


def view_route(route: dict[str, Any] | None, regions: Any = None) -> dict[str, Any] | None:
    """A comparison as the page and the documents show it: the cells, kilometres, tests and stretches of the Regions chosen
    (all of them when none is), the cells as [longitude, latitude, part] and the longest stretches. The Regions offered are
    always those of the whole comparison."""
    if not route:
        return route
    chosen = region_filter(regions)
    names = list(route.get('regions') or [])
    wanted = {index for index, name in enumerate(names) if name in chosen['values']}
    cell_km = int(route.get('cell_metres') or CELL_METRES) / 1000

    def shown(region: int) -> bool:
        if not chosen['values']:
            return True
        # (A cell no test names a Region of is left out by Include and kept by Exclude.)
        return (region in wanted) != chosen['exclude']
    operators = []
    for item in route.get('operators') or []:
        cells = [cell for cell in item.get('cells') or [] if len(cell) < 4 or shown(int(cell[3]))]
        if chosen['values'] and not cells:
            continue
        full = all(len(cell) >= 6 for cell in cells)
        summary = (_summary([cell[2] for cell in cells], [cell[4] for cell in cells], [cell[5] for cell in cells], cell_km)
                   if full and (chosen['values'] or 'summary' not in item) else item.get('summary'))
        stretches = [stretch for stretch in item.get('stretches') or []
                     if not chosen['values'] or (stretch.get('region') in chosen['values']) != chosen['exclude']]
        # The new stretches with the kilometres and tests of their cells in the Regions shown (their number and name stay).
        new_routes = item.get('new_routes') or []
        if chosen['values'] and all(len(cell) >= 7 for cell in cells):
            shown_cells: dict[int, list[int]] = {}
            for cell in cells:
                if cell[6]:
                    entry = shown_cells.setdefault(int(cell[6]), [0, 0])
                    entry[0] += 1
                    entry[1] += int(cell[5])
            new_routes = [{**stretch, 'km': round(shown_cells[stretch['number']][0] * cell_km, 2), 'tests': shown_cells[stretch['number']][1]}
                          for stretch in new_routes if stretch['number'] in shown_cells]
        # (Each cell as [longitude, latitude, part, new stretch]: the page highlights the stretch chosen in its table.)
        operators.append({**item, 'summary': summary,
                          'cells': [[cell[0], cell[1], int(cell[2]), int(cell[6]) if len(cell) > 6 else 0] for cell in cells],
                          'stretches': stretches[:TOP_STRETCHES], 'new_routes': new_routes})
    return {**route, 'regions': names, 'region_filter': chosen, 'operators': operators}


def compare_positions(first: pd.DataFrame, second: pd.DataFrame, cell_metres: int = CELL_METRES,
                      options: dict[str, Any] | None = None) -> dict[str, Any]:
    """compare_cells of the cells of two sets of positions."""
    return compare_cells(cells_of(first, cell_metres), cells_of(second, cell_metres), cell_metres, options)


def _most_common(values: pd.Series) -> str:
    values = values[values != '']
    return str(values.mode().iloc[0]) if len(values) else ''


def _stretches(cells: pd.DataFrame, cell_km: float) -> list[dict[str, Any]]:
    """The places where the route differs most: the cells driven in one campaign only, by the City of their tests (else the
    Region), with their kilometres, tests and extent."""
    differ = cells.loc[cells['part'] != BOTH].copy()
    if differ.empty:
        return []
    differ['place'] = differ['city'].where(differ['city'] != '', differ['region']).replace('', 'Unknown area')
    stretches = []
    for (place, part), group in differ.groupby(['place', 'part'], sort=False):
        if len(group) < MIN_STRETCH_CELLS:
            continue
        stretches.append({
            'place': str(place), 'region': _most_common(group['region']), 'part': PARTS[int(part)],
            'km': round(len(group) * cell_km, 2), 'tests': int(group['tests_a'].sum() + group['tests_b'].sum()),
            'bounds': [round(float(group['longitude'].min()), 5), round(float(group['latitude'].min()), 5),
                       round(float(group['longitude'].max()), 5), round(float(group['latitude'].max()), 5)],
        })
    stretches.sort(key=lambda item: (-item['km'], item['place']))
    return stretches


# How a queued comparison is calculated (calculate_route), where the application runs it in a worker process (ticket #244).
CALCULATE: Callable[..., dict[str, Any]] | None = None


def calculate_route(repository: Any, prepared: dict[str, Any], report: Callable[[int, str], None] | None = None) -> dict[str, Any]:
    """The comparison of a prepared selection."""
    progress = report or (lambda _value, _message: None)
    selection = prepared['selection']
    cells, counted = {}, {}
    for step, name in enumerate(('a', 'b')):
        # The route is that of every test of the campaign, whatever the service chosen: the calls of one service alone start
        # too far from each other, and from those of the other campaign, to tell a road from another (with Voice alone,
        # hundreds of cells of the same road were new). The service chooses the tests counted on it.
        cells[name] = _read_cells(repository, prepared['runs'][name], selection['nr_mode'], 'all',
                                  int(selection['cell']), lambda message, step=step: progress(10 + 40 * step, message))
        if selection['service'] != 'all':
            counted[name] = _read_cells(repository, prepared['runs'][name], selection['nr_mode'], selection['service'],
                                        int(selection['cell']), lambda _message: None)
    if cells['a'].empty and cells['b'].empty:
        raise ValueError('The tests of these campaigns have no positions to place on a map.')
    progress(90, 'Comparing the routes')
    result = compare_cells(cells['a'], cells['b'], int(selection['cell']), prepared.get('options'),
                           (counted['a'], counted['b']) if counted else None)
    # The colour of each operator in the Operator Maps and whether it is a Focus operator (the chips choose those first).
    from src.modules.mapping.mapping_order import mapping_group
    from src.modules.mapping.operator_roles import FOCUS, names_with_role
    groups = repository.chart_mapping_settings()['operator_mapping_groups']
    focus = {name.casefold() for name in names_with_role(groups, FOCUS)}
    for item in result['operators']:
        group = mapping_group(item['operator'], groups)
        item.update(label=item['operator'], color=str((group or {}).get('color') or ''),
                    focus=item['operator'].casefold() in focus)
    return {'version': ROUTE_VERSION, 'key': prepared['key'], 'selection': selection,
            'options': normalize_route_options(prepared.get('options')),
            'campaigns': {name: {'value': run['campaign'], 'label': run['label'], 'datasets': run['dataset_ids'],
                                 # (The ways its CDRs spell it: the Non-Qualified Calls of the campaign carry one of them.)
                                 'spellings': list(run['filters'].get('Campaign') or [])}
                          for name, run in prepared['runs'].items()},
            **result}


# ---------------------------------------------------------------------------------------------------------------------
# In the background
# ---------------------------------------------------------------------------------------------------------------------

def state_of(repository: Any, key: str) -> dict[str, Any] | None:
    """The state of a comparison by its key: completed with its routes, waiting or being calculated, failed, or None if it
    never ran."""
    with _guard:
        job = _jobs.get(_job_key(repository, key))
        if job is not None and job['status'] in ('queued', 'processing', 'failed'):
            return {'key': key, **{name: job[name] for name in ('status', 'progress', 'message', 'error')}}
    route = scoring_cache.read(repository, CACHE_KIND, key) or (job or {}).get('route')
    return {'key': key, 'status': 'completed', 'progress': 100, 'message': '', 'error': '', 'route': route} if route else None


def read_route(repository: Any, key: str) -> dict[str, Any] | None:
    """A comparison calculated before, by its key."""
    with _guard:
        job = _jobs.get(_job_key(repository, key))
    return scoring_cache.read(repository, CACHE_KIND, key) or (job or {}).get('route')


def queue_route(repository: Any, prepared: dict[str, Any], submit: Callable[..., Any], username: str) -> bool:
    """Queue the calculation of a comparison unless it is on its way; whether it was queued."""
    job_key = _job_key(repository, prepared['key'])
    with _guard:
        job = _jobs.get(job_key)
        if job is not None and job['status'] in ('queued', 'processing'):
            return False
        _jobs[job_key] = {'status': 'queued', 'progress': 0, 'message': 'Waiting for the calculations started before it', 'error': ''}
        for old in list(_jobs)[:-KEPT_JOBS]:
            if _jobs[old]['status'] not in ('queued', 'processing'):
                _jobs.pop(old)
    # (Recorded in PostgreSQL when the application has it: a restart then queues it again, see job_queue.)
    database = str(Path(repository.db_path).resolve())
    job_queue.track(JOB_KIND, _durable_key(repository, prepared['key']),
                    {'db_path': database, 'prepared': prepared, 'username': username}, workspace=database, requested_by=username)
    submit(run_route, repository, prepared, username)
    return True


def details(prepared: dict[str, Any]) -> dict[str, Any]:
    """What App Events records of a comparison."""
    return {'saved_scoring_id': prepared.get('saved_scoring_id'), 'name': prepared.get('saved_scoring_name'),
            **prepared['selection'], 'options': prepared.get('options'), 'datasets_a': prepared['runs']['a']['dataset_ids'],
            'datasets_b': prepared['runs']['b']['dataset_ids']}


def run_route(repository: Any, prepared: dict[str, Any], username: str) -> None:
    """Calculate a comparison and keep it, or its error, with an App Event."""
    job_key = _job_key(repository, prepared['key'])
    durable_key = _durable_key(repository, prepared['key'])

    def update(progress: int, message: str) -> None:
        with _guard:
            job = _jobs.get(job_key)
            if job is not None:
                job.update(status='processing', progress=int(progress), message=message)
        job_queue.progressed(JOB_KIND, durable_key, progress, message)
    job_queue.started(JOB_KIND, durable_key)
    try:
        update(2, 'Starting')
        # (The time until it is kept is what each later answer of the scoring cache saves.)
        scoring_cache.starting(repository, CACHE_KIND, prepared['key'])
        route = (CALCULATE or calculate_route)(repository, prepared, update)
        scoring_cache.write(repository, CACHE_KIND, prepared['key'], route)
    except Exception as exc:  # The section shows why, and the user can try again.
        with _guard:
            _jobs[job_key] = {'status': 'failed', 'progress': 0, 'message': '', 'error': str(exc) or type(exc).__name__}
        job_queue.ended(JOB_KIND, durable_key, str(exc) or type(exc).__name__)
        repository.try_add_log(username, 'scoring_route_comparison_failed', json.dumps({**details(prepared), 'error': str(exc)}, default=str))
        return
    with _guard:
        _jobs[job_key] = {'status': 'completed', 'progress': 100, 'message': '', 'error': '', 'route': route}
    job_queue.ended(JOB_KIND, durable_key)
    repository.try_add_log(username, 'scoring_route_comparison_calculated', json.dumps(
        {**details(prepared), 'operators': [item['operator'] for item in route['operators']]}, default=str))


# ---------------------------------------------------------------------------------------------------------------------
# In the documents
# ---------------------------------------------------------------------------------------------------------------------

PART_COLORS = ('#6B7280', '#2563EB', '#F97316')
# (Previous and Current, not A and B, which would read as the Regions Vendor A and Vendor B.)
PART_LABELS = ('Driven in both', 'Only in the previous campaign (no longer driven)', 'Only in the current campaign (new)')
MAP_WIDTH_PX = 1500


# The new stretches a slide lists and numbers on its map: the longest ones.
SLIDE_NEW_ROUTES = 6


NQ_POINT_COLOR = '#111827'
# The services of the Non-Qualified Calls drawn on the maps, in the order of their number in each point, with the colour
# of each one (a white ring and a dark edge around it: they read over the grey, blue and orange of the route).
NQ_SERVICES = ('voice', 'data', 'speech')
NQ_SERVICE_COLORS = ('#7E22CE', '#06B6D4', '#FACC15')
NQ_SERVICE_LABELS = ('Voice', 'Data', 'Speech')


def render_route_map(cells: list[list[float]], cell_metres: int, width: int = MAP_WIDTH_PX,
                     labels: list[dict[str, Any]] | None = None, points: list[list[float]] | None = None) -> bytes:
    """The cells of one operator over OpenStreetMap in grey, as the web map draws them, as a PNG; ``labels``, the new
    stretches whose number is written on it, and ``points``, the Non-Qualified Calls drawn on it ([longitude, latitude])."""
    from io import BytesIO

    from PIL import Image, ImageDraw, ImageOps

    from src.modules.cdr_analysis.cdr_reporting import _osm_map_background, _osm_world_coordinates
    lons = [cell[0] for cell in cells] or [-8.0, 2.0]
    lats = [cell[1] for cell in cells] or [50.0, 59.0]
    pad_lon = max(.02, (max(lons) - min(lons)) * .05)
    pad_lat = max(.02, (max(lats) - min(lats)) * .05)
    west, east, south, north = min(lons) - pad_lon, max(lons) + pad_lon, min(lats) - pad_lat, max(lats) + pad_lat
    # The height that keeps the proportions of the map (Web Mercator).
    left, top = _osm_world_coordinates(north, west, 10)
    right, bottom = _osm_world_coordinates(south, east, 10)
    height = max(200, min(int(width * 1.4), round(width * (bottom - top) / max(1e-9, right - left))))
    background, project = _osm_map_background(west, east, south, north, width, height)
    image = (ImageOps.grayscale(background).convert('RGB') if background is not None else Image.new('RGB', (width, height), '#EEF1F4'))
    image = Image.blend(image, Image.new('RGB', image.size, '#FFFFFF'), .45)
    draw = ImageDraw.Draw(image, 'RGBA')
    metres_per_pixel = (40_075_016.686 * math.cos(math.radians((south + north) / 2)) / 360) * (east - west) / width
    side = max(3.0, cell_metres / max(1e-9, metres_per_pixel))
    for part in (BOTH, ONLY_A, ONLY_B):
        red, green, blue = (int(PART_COLORS[part][index:index + 2], 16) for index in (1, 3, 5))
        fill = (red, green, blue, 190 if part == BOTH else 230)
        for lon, lat, cell_part, *_rest in cells:
            if cell_part != part:
                continue
            x, y = project(lat, lon)
            draw.rectangle([x - side / 2, y - side / 2, x + side / 2, y + side / 2], fill=fill)
    for lon, lat, *rest in points or []:
        x, y = project(lat, lon)
        color = NQ_SERVICE_COLORS[int(rest[1]) if len(rest) > 1 and 0 <= int(rest[1]) < len(NQ_SERVICE_COLORS) else 0]
        draw.ellipse([x - 9, y - 9, x + 9, y + 9], fill=(17, 24, 39, 255))
        draw.ellipse([x - 8, y - 8, x + 8, y + 8], fill=tuple(int(color[index:index + 2], 16) for index in (1, 3, 5)) + (255,),
                     outline=(255, 255, 255, 255), width=3)
    for label in labels or []:
        x, y = project(label['center'][1], label['center'][0])
        text = f"{int(label['number']):02d}"
        y -= side / 2 + 12
        draw.rounded_rectangle([x - 12, y - 9, x + 12, y + 9], radius=5, fill=(255, 255, 255, 245), outline=(249, 115, 22, 255), width=2)
        draw.text((x, y), text, fill=(154, 52, 18, 255), anchor='mm')
    draw.text((width - 190, height - 18), '© OpenStreetMap contributors', fill=(71, 85, 105, 255))
    output = BytesIO()
    image.save(output, format='PNG', optimize=True)
    return output.getvalue()


def add_route_comparison_slides(presentation: Any, route: dict[str, Any] | None, operators: Callable[[str, str], bool], *,
                                new_slide: Callable, subtitle: str = '', max_slides: int = 6, numbers: bool = False,
                                calls: bool = True) -> None:
    """One slide per operator: its route over OpenStreetMap (both, only A, only B), the kilometres of each part and the
    stretches that differ most."""
    if not route or not route.get('operators'):
        return
    from io import BytesIO

    from PIL import Image
    from pptx.util import Inches, Pt

    from src.modules.scoring.scoring_insight_slides import _FONT, _box, _rgb
    first, second = route['campaigns']['a']['label'], route['campaigns']['b']['label']
    chosen = [item for item in route['operators'] if operators(item['operator'], item.get('label'))]
    for item in chosen[:max_slides]:
        slide = new_slide(presentation, f"Route Comparison — {item.get('label') or item['operator']}",
                          ' · '.join(part for part in (subtitle, f'{first} (previous) vs {second} (current)') if part))
        new_routes = item.get('new_routes') or []
        image = render_route_map(item['cells'], int(route['cell_metres']), labels=new_routes[:SLIDE_NEW_ROUTES] if numbers else None,
                                 points=item.get('nq_points') if calls else None)
        with Image.open(BytesIO(image)) as opened:
            ratio = opened.width / opened.height
        map_width, map_height = 7.4, 5.55
        width = min(map_width, map_height * ratio)
        height = width / ratio
        picture = slide.shapes.add_picture(BytesIO(image), Inches(.45 + (map_width - width) / 2), Inches(1.5), Inches(width), Inches(height))
        picture.name = 'Route Comparison Map'

        def text(left: float, top: float, width: float, height: float, lines: list[tuple[str, int, bool, str]]) -> None:
            box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
            frame = box.text_frame
            frame.word_wrap = True
            for index, (value, size, bold, color) in enumerate(lines):
                paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
                run = paragraph.add_run()
                run.text = value
                run.font.name, run.font.size, run.font.bold = _FONT, Pt(size), bold
                run.font.color.rgb = _rgb(color)
        summary = item['summary']
        cards = [(f'Route of {first} (previous)', f"{summary['km_a']:,.0f} km", f"{summary['tests_a']:,} tests", '#4D7C0F'),
                 (f'Route of {second} (current)', f"{summary['km_b']:,.0f} km", f"{summary['tests_b']:,} tests", '#4D7C0F'),
                 ('In common', f"{summary['common_share']:.1f}%", f"{summary['km_both']:,.0f} km in both", PART_COLORS[BOTH]),
                 (f'Only in {first}', f"{summary['km_only_a']:,.0f} km", f'No longer driven in {second}', PART_COLORS[ONLY_A]),
                 (f'Only in {second}', f"{summary['km_only_b']:,.0f} km", f'New in {second}', PART_COLORS[ONLY_B])]
        # The Non-Qualified Calls of the current campaign on its new routes (when the comparison carries them, ticket #280).
        nq = item.get('nq')
        if nq:
            cards.append(('NQ Calls in new routes', f"{nq['new']:,}",
                          f"{_rate_text(nq.get('rate_new'))} of their tests · in both: {_rate_text(nq.get('rate_common'))}", NQ_POINT_COLOR))
        for index, (title, value, detail, color) in enumerate(cards):
            column, row = index % 2, index // 2
            left, top = 8.15 + column * 2.45, 1.5 + row * .95
            _box(slide, left, top, .07, .8, color)
            text(left + .12, top - .02, 2.25, .85, [(title, 9, False, '#64748B'), (value, 15, True, '#111827'), (detail, 8, False, '#64748B')])
        stretches = item.get('stretches') or []
        lines = []
        if new_routes:
            lines.append((f'New routes of {second}' + (' (NQ Calls, NQ rate)' if nq else ''), 11, True, '#111827'))
            for stretch in new_routes[:SLIDE_NEW_ROUTES]:
                calls = (f" — {int(stretch.get('nq_calls') or 0):,} NQ Calls, "
                         f"{_rate_text(100 * (stretch.get('nq_calls') or 0) / stretch['tests'] if stretch['tests'] else None)}") if nq else ''
                lines.append((f"{stretch['name']}{calls}", 9, False, '#1F2937'))
            if len(new_routes) > SLIDE_NEW_ROUTES:
                rest = new_routes[SLIDE_NEW_ROUTES:]
                calls = f", {sum(int(stretch.get('nq_calls') or 0) for stretch in rest):,} NQ Calls" if nq else ''
                lines.append((f"{len(rest)} shorter stretches: {sum(stretch['km'] for stretch in rest):,.1f} km{calls}", 9, False, '#64748B'))
        lines.append(('Stretches that differ most', 11, True, '#111827'))
        for stretch in stretches[:4 if new_routes else 8]:
            part = PART_LABELS[{'both': BOTH, 'only_a': ONLY_A, 'only_b': ONLY_B}[stretch['part']]].split(' (')[0]
            lines.append((f"{stretch['place']} — {part}: {stretch['km']:,.1f} km", 9, False, '#1F2937'))
        if not stretches:
            lines.append(('Both campaigns drove the same route.', 9, False, '#1F2937'))
        text(8.15, 4.4, 4.9, 2.4, lines)
        legend = ' · '.join(PART_LABELS) + (f' · Dots: the Non-Qualified Calls of {second} (Voice purple, Data cyan, Speech yellow)' if calls and item.get('nq_points') else '')
        chosen = route.get('region_filter') or {}
        regions = (f"; {'every Region but' if chosen.get('exclude') else 'Regions'} {', '.join(chosen['values'])}"
                   if chosen.get('values') else '')
        text(.45, 7.05, 12.4, .3, [(f"{legend}. Cells of {route['cell_metres']} m; the whole country with the filters of the "
                                    f'Saved Scoring{regions}.', 8, False, '#64748B')])


def _rate_text(value: Any) -> str:
    return '—' if value is None else f'{float(value):,.2f}%'


def export_route_powerpoint(route: dict[str, Any], template_path: Any, operators: list[str] | None = None,
                            theme: str | None = None, *, title: str = 'Route Comparison', subtitle: str = '', numbers: bool = False,
                            calls: bool = True) -> bytes:
    """The Route Comparison on its own (CDR Analysis and its section of a Bundle Report Template): a cover, then a slide
    per operator chosen (``operators``, the Focus operators without them, every one without Focus operators), as the
    slides of the Scoring show it."""
    from io import BytesIO
    from pathlib import Path

    from pptx import Presentation

    from src.modules.cdr_analysis.cdr_reporting import _named_slide_layout, _remove_all_slides, _set_structural_slide_text
    from src.modules.reporting import report_structure
    from src.modules.scoring.scoring_exports import _slide, _tag_slides
    from src.modules.scoring.scoring_themes import DEFAULT_THEME, use_theme
    if not route or not route.get('operators'):
        raise ValueError('The tests of these campaigns have no positions to place on a map.')
    if not Path(template_path).is_file():
        raise ValueError('The configured PowerPoint template is missing.')
    items = route['operators']
    names = {str(name).casefold() for name in operators or []}
    chosen = ([item for item in items if item['operator'].casefold() in names] if names else
              [item for item in items if item.get('focus')]) or items
    wanted = {item['operator'] for item in chosen}
    first, second = route['campaigns']['a']['label'], route['campaigns']['b']['label']
    selection = route.get('selection') or {}
    with use_theme(theme or DEFAULT_THEME):
        presentation = Presentation(str(template_path))
        _remove_all_slides(presentation)
        layout = _named_slide_layout(presentation, 'Title Page')
        if layout is not None:
            cover = presentation.slides.add_slide(layout)
            _tag_slides(presentation, len(presentation.slides) - 1, 'cover')
            service = selection.get('service') or 'all'
            chosen_regions = route.get('region_filter') or {}
            lines = [f'{first} (previous) vs {second} (current) · {selection.get("nr_mode") or ""}',
                     f"{'Every service' if service == 'all' else str(service).title()} · cells of {route.get('cell_metres')} m"
                     + (f" · {'every Region but' if chosen_regions.get('exclude') else 'Regions'} {', '.join(chosen_regions['values'])}"
                        if chosen_regions.get('values') else '')]
            _set_structural_slide_text(cover, title, '\n'.join(line for line in [subtitle, *lines] if line))
        add_route_comparison_slides(presentation, route, lambda operator, _label=None: operator in wanted, new_slide=_slide,
                                    max_slides=len(chosen), numbers=numbers, calls=calls)
        report_structure.finish(presentation)
        output = BytesIO()
        presentation.save(output)
    return output.getvalue()


def route_filename(route: dict[str, Any], stamp: Any, extension: str, module: str = 'CDR Analysis') -> str:
    import re
    text = (f"{stamp:%Y%m%d_%H%M%S} - {module} - Route Comparison - {route['campaigns']['a']['label']} vs "
            f"{route['campaigns']['b']['label']}")
    return f"{re.sub(r'[\\/:*?\"<>|]+', '-', text)[:200].rstrip(' .-')}.{extension}"
