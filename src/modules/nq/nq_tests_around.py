"""The tests around each NQ call, for the DT Analyzer RCA (see nq_dta_rca, its ``Tests around`` inputs).

Two views of the place of the failure, read from the located tests of the CDRs (the files the maps of an area read,
nq_call_map._area_tests_file), only of the CDRs that hold the latest version of their calls:

- **The same moment**: the tests of the other operators in the same campaign, NR Mode and CDR type that started within
  PEER_SECONDS of the call and PEER_KM of it (the same car): how many operators were tested there and how many failed.
  When at least half of them failed too, the failure is shared: a coverage hole every operator has, not a problem of the
  operator alone.
- **The place at other times**: the tests of the same operator within AREA_KM of the call, any campaign, except those of
  its own campaign around the moment of the call: the median of their LTE RSRP and SINR tells whether the place is always
  weak or interfered, or whether the failure was a moment.
"""
from __future__ import annotations

import logging
from typing import Any

import pandas as pd

LOGGER = logging.getLogger(__name__)

PEER_SECONDS = 120
PEER_KM = 0.5
AREA_KM = 0.3
# The share of the other operators tested at the same moment that failed for the failure to be shared.
SHARED_SHARE = 0.5
# The size of the cells of the grid the tests are joined by (km): the tests of a call are in its cell or the next ones.
_GRID_KM = 0.5
_KM_PER_DEGREE = 111.32


def _text(value: Any) -> str:
    return '' if value is None else str(value).strip()


def latest_datasets(repository: Any) -> list[int]:
    """The CDRs that hold the latest version of their calls."""
    from src.modules.nq import non_qualified_calls as nq

    with repository.connection() as connection:
        return [int(row[0]) for row in connection.execute(
            f"SELECT DISTINCT dataset_id FROM {nq.NQ_CALL_POPULATION_TABLE} WHERE is_latest = 1 "
            "AND service IN ('voice', 'speech', 'data') ORDER BY dataset_id")]


def note(values: dict[str, Any]) -> str:
    """The line of the evidence that tells what the tests around show."""
    from src.modules.nq.nq_dta_rca import _shown

    parts = []
    operators = values.get('around_operators')
    if operators:
        failed = int(values.get('around_failed') or 0)
        shared = ' (shared failure)' if values.get('shared_failure') == 'Yes' else ''
        parts.append(f'{failed} of {int(operators)} other operators failed too within {PEER_SECONDS // 60} min and '
                     f'{int(PEER_KM * 1000)} m{shared}')
    if values.get('area_tests'):
        radio = [f'{name} median {_shown(values[key])} {unit}' for name, key, unit in (('LTE RSRP', 'area_lte_rsrp', 'dBm'),
                                                                                ('LTE SINR', 'area_lte_sinr', 'dB'))
                 if values.get(key) is not None]
        parts.append(f"{int(values['area_tests'])} tests of the operator within {int(AREA_KM * 1000)} m at other times"
                     + (f": {', '.join(radio)}" if radio else ''))
    return 'Tests around: ' + ' · '.join(parts) if parts else ''


def tests_around(repository: Any, rows: list[Any]) -> dict[tuple[int, int], dict[str, Any]]:
    """The inputs of the tests around each row (call, test or Speech sample) with a position and a start time, by
    (dataset_id, source_row_id): ``around_operators``, ``around_failed``, ``shared_failure`` (Yes, No), ``area_tests``,
    ``area_lte_rsrp`` and ``area_lte_sinr``, with the ``around_note`` of the evidence. Rows without tests around have none."""
    import duckdb

    from src.modules.nq import nq_call_map

    calls = []
    for row in rows:
        try:
            latitude, longitude = float(row['latitude']), float(row['longitude'])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        start = _text(row['start_time']).replace('T', ' ')[:19]
        if not start or not (-90 <= latitude <= 90 and -180 <= longitude <= 180) or (abs(latitude) < 1e-6 and abs(longitude) < 1e-6):
            continue
        calls.append((int(row['dataset_id']), int(row['source_row_id']), _text(row['service']), _text(row['operator']),
                      start, latitude, longitude))
    if not calls:
        return {}
    latest = latest_datasets(repository)
    files = []
    for dataset_id in latest:
        try:
            path = nq_call_map._area_tests_file(repository, dataset_id)
        except Exception:  # noqa: BLE001 - a CDR whose tests cannot be read leaves only its own tests out.
            LOGGER.warning('The tests of CDR %s could not be read for the DT Analyzer RCA', dataset_id, exc_info=True)
            continue
        if path:
            files.append(str(path))
    if not files:
        return {}
    with repository.connection() as connection:
        profiles = nq_call_map._cdr_profiles(connection, str(repository.db_path),
                                             sorted({*latest, *(call[0] for call in calls)}))
    cdrs = pd.DataFrame([(dataset_id, _text(profile.get('campaign')).casefold(), _text(profile.get('nr_mode')))
                         for dataset_id, profile in profiles.items()], columns=['dataset_id', 'campaign', 'nr_mode'])
    frame = pd.DataFrame(calls, columns=['dataset_id', 'source_row_id', 'kind', 'operator', 'start', 'lat', 'lon'])
    source = f"read_parquet([{', '.join(chr(39) + file.replace(chr(39), chr(39) * 2) + chr(39) for file in files)}], union_by_name = true)"
    grid = f'{_GRID_KM / _KM_PER_DEGREE!r}'
    # The cell of the grid of a position (its longitude scaled to km at its latitude) and the distance of two (km).
    cell = f'CAST(floor({{a}}.lat / {grid}) AS BIGINT) AS gy, CAST(floor({{a}}.lon * cos(radians({{a}}.lat)) / {grid}) AS BIGINT) AS gx'
    distance = (f'{_KM_PER_DEGREE} * sqrt(pow(t.lat - c.lat, 2) + pow((t.lon - c.lon) * cos(radians(c.lat)), 2))')
    with duckdb.connect() as duck:
        duck.register('call_rows', frame)
        duck.register('cdrs', cdrs)
        duck.execute(f"""CREATE TEMP TABLE t AS
            SELECT r.lat, r.lon, r.operator, r.kind, r.failed, r.lte_rsrp, r.lte_sinr, try_cast(r.start AS TIMESTAMP) AS ts,
                   d.campaign, d.nr_mode, {cell.format(a='r')}
            FROM {source} r JOIN cdrs d USING (dataset_id)
            WHERE try_cast(r.start AS TIMESTAMP) IS NOT NULL""")
        duck.execute(f"""CREATE TEMP TABLE c AS
            SELECT c.dataset_id, c.source_row_id, c.kind, c.operator, c.lat, c.lon, try_cast(c.start AS TIMESTAMP) AS ts,
                   d.campaign, d.nr_mode, {cell.format(a='c')}
            FROM call_rows c JOIN cdrs d USING (dataset_id)
            WHERE try_cast(c.start AS TIMESTAMP) IS NOT NULL""")
        duck.execute('CREATE TEMP TABLE cx AS SELECT c.*, c.gy + dy AS ny, c.gx + dx AS nx FROM c, '
                     'range(-1, 2) y(dy), range(-1, 2) x(dx)')
        moment = f'abs(epoch(t.ts) - epoch(c.ts)) <= {PEER_SECONDS}'
        peers = duck.execute(f"""
            SELECT c.dataset_id, c.source_row_id, COUNT(DISTINCT t.operator) AS operators,
                   COUNT(DISTINCT t.operator) FILTER (WHERE t.failed) AS failed
            FROM cx c JOIN t ON t.gy = c.ny AND t.gx = c.nx AND t.campaign = c.campaign AND t.nr_mode = c.nr_mode
                             AND t.kind = c.kind AND t.operator <> c.operator
            WHERE {moment} AND {distance} <= {PEER_KM}
            GROUP BY 1, 2""").fetchall()
        area = duck.execute(f"""
            SELECT c.dataset_id, c.source_row_id, COUNT(*) AS tests, median(t.lte_rsrp) AS rsrp, median(t.lte_sinr) AS sinr
            FROM cx c JOIN t ON t.gy = c.ny AND t.gx = c.nx AND t.operator = c.operator
            WHERE {distance} <= {AREA_KM} AND NOT (t.campaign = c.campaign AND {moment})
            GROUP BY 1, 2""").fetchall()
    found: dict[tuple[int, int], dict[str, Any]] = {}
    for dataset_id, source_row_id, operators, failed in peers:
        found[(int(dataset_id), int(source_row_id))] = {
            'around_operators': int(operators), 'around_failed': int(failed),
            'shared_failure': 'Yes' if operators and failed / operators >= SHARED_SHARE else 'No'}
    for dataset_id, source_row_id, tests, rsrp, sinr in area:
        values = found.setdefault((int(dataset_id), int(source_row_id)), {})
        values['area_tests'] = int(tests)
        if rsrp is not None:
            values['area_lte_rsrp'] = round(float(rsrp), 1)
        if sinr is not None:
            values['area_lte_sinr'] = round(float(sinr), 1)
    for values in found.values():
        values['around_note'] = note(values)
    return found
