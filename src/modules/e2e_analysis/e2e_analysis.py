"""E2E Analysis: what the external sources add to the CDR tests, one sub-module per source.

- **Smart Orchestrator:** the seconds of the capacity tests (Smart Orchestrator Logs): coverage of the CDR tests, KPIs
  by operator and direction, the throughput of each carrier, and every second of one test.
- **TMA Logs:** the core network matched with the CDR tests (their ``TMA_`` fields): the coverage of each source of TMA;
  PCG (match rate and time differences, the PCG nodes, the initial RTT and retransmissions); AMF mobility and SMF sessions
  (events per test, failure rates and their most frequent causes, the cell of the core against that of the CDR); every
  event of the SIM of one test; and the Diameter routing of the DRA nodes.
- **ETNA KPIs** and **TWAMP:** prepared, not available yet.

Every view reads the CDRs of the active workspace with the selection of the page (Campaign and Operator); the fields of a
test (Campaign, Operator…) are those of its CDR.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Iterable

import duckdb
import pandas as pd
from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from src.modules.cdr import cdr_store, tma_logs
from src.modules.cdr.column_names import campaign_sort_key, format_campaign, resolve_column_name
from src.modules.mapping.campaign_maps import load_campaign_map
from src.modules.mapping.value_maps import ValueMapper
from src.modules.mapping.operator_roles import drop_excluded_operators, excluded_operators, out_of_scope_operators
from src.modules.cdr.nr_mode import dataset_nr_mode
from src.modules.cdr.cdr_stage import dataset_cdr_stage
from src.modules.cdr.cdr_auto_selection import (
    CAMPAIGN_PRESET_LABELS, LATEST_CAMPAIGN, NO_PREVIOUS_CAMPAIGN, campaign_presets, is_flex_campaign, preset_campaign_groups,
)
from src.modules.ppt_designer import so_source

TABS = (
    ('smart-orchestrator', 'Smart Orchestrator', 'available'),
    ('tma-logs', 'TMA Logs', 'available'),
    ('etna-kpis', 'ETNA KPIs', 'soon'),
    ('twamp', 'TWAMP', 'soon'),
)
# The sub-modules by the part of the network they look at, as the Test Enrichment tab of Workspace groups their datasets.
TAB_DOMAINS = (
    ('Radio', ('smart-orchestrator',)),
    ('Core Network', ('tma-logs', 'etna-kpis')),
    ('Transport', ('twamp',)),
)
CDR_KINDS = ('data', 'voice', 'speech')
TEST_FIELDS = ('JOIN_ID', 'Operator', 'Campaign')
TIME_BUCKETS = ((0, 10, '0–10 s'), (10, 30, '10–30 s'), (30, 60, '30–60 s'), (60, 120, '1–2 min'), (120, 300, '2–5 min'),
                (300, math.inf, 'Over 5 min'))
MAX_TESTS_LISTED = 200


def _quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def ready_cdrs(repository: Any, kinds: Iterable[str] = CDR_KINDS) -> list[dict[str, Any]]:
    wanted = set(kinds)
    return [{'id': int(row['id']), 'kind': str(row['dataset_kind']), 'file_name': str(row['file_name'] or ''),
             'stage': dataset_cdr_stage(row['dataset_kind'], row['cdr_stage'], row['file_name']),
             'nr_mode': dataset_nr_mode(row['dataset_kind'], row['nr_mode'], row['file_name'])}
            for row in repository.list_datasets()
            if str(row['dataset_kind'] or '') in wanted and str(row['status'] or '') == 'ready']


def cdr_fields(repository: Any, cdr: dict[str, Any], fields: Iterable[str], *, filters=None, sparse=False) -> pd.DataFrame:
    """Some fields of the tests of a CDR (those it has), read where its rows are: its copy, or its table."""
    root = cdr_store.store_root(repository.db_path)
    manifest = cdr_store.read_manifest(cdr_store.manifest_file(root, cdr['kind'], cdr['id'])) or {}
    columns = [str(item[0]) for item in manifest.get('columns') or []]
    in_copy = bool(columns)
    if not in_copy:
        columns = list(repository.list_dataset_row_columns(cdr['id']))
    resolved = {field: resolve_column_name(columns, field) for field in fields}
    present = {field: column for field, column in resolved.items() if column}
    if not present:
        return pd.DataFrame(columns=list(fields))
    physical = list(dict.fromkeys(present.values()))
    result = None
    if in_copy and filters:
        terms, params, names = [], [], []
        for field, values in filters.items():
            if field in present and values:
                names.append(present[field])
                terms.append(f'{_quote(present[field])} IN ({", ".join("?" for _ in values)})')
                params.extend(values)
        if terms:
            result = cdr_store.query_cdr(repository.db_path, cdr['kind'], cdr['id'], list(present.items()),
                                         ' AND '.join(terms), params, names)
    if result is None:
        frame = (cdr_store.read_cdr(repository.db_path, cdr['kind'], cdr['id'], physical) if in_copy
                 else repository.load_dataset_rows(cdr['id'], physical, {}))
        result = pd.DataFrame({field: frame[column] for field, column in present.items()})
    if not sparse:
        result = result.reindex(columns=list(fields))
    result['CDR'] = cdr['file_name']
    result['_stage'] = cdr.get('stage') or 'final'
    if 'Operator' in result:
        groups = repository.list_operator_mapping_groups()
        excluded = [*excluded_operators(groups), *out_of_scope_operators(groups, cdr.get('nr_mode'))]
        result = drop_excluded_operators(result, excluded, ['Operator'])
    return result


def campaign_choice(raw, stage, config):
    label = format_campaign(raw, {**config, 'modes_in_label': []})
    label = re.sub(r'(?i)[ _·/-]+(?:NSA|SA)$', '', label).strip() or label
    family = 'Flex' if is_flex_campaign(raw) or is_flex_campaign(label) else 'Standard'
    stage = stage or 'final'
    if family == 'Flex' and 'flex' not in label.casefold():
        label += ' · Flex'
    if stage != 'final':
        label += ' · ' + stage.title()
    return family + ' · ' + stage.title(), label


def campaign_labels(frame, config):
    """Map distinct values once per stage, not once per test."""
    labels = frame.Campaign.astype(object).copy()
    for stage, group in frame.groupby('_stage', sort=False):
        mapping = {v: campaign_choice(v, stage, config)[1] for v in group.Campaign.dropna().unique()}
        labels.loc[group.index] = group.Campaign.map(mapping)
    return labels


def mapped_fields(repository, frame):
    """Apply the workspace labels before grouping, keeping nulls distinct from text."""
    mapper = ValueMapper.from_repository(repository)
    config = load_campaign_map(repository)
    if frame.empty:
        return frame
    result = frame.copy(deep=False)
    result['Campaign'] = campaign_labels(frame, config)
    labels = {v: mapper.map('operator', v) for v in result.Operator.dropna().unique()}
    result['Operator'] = result.Operator.map(labels)
    return result


def selection_options(repository: Any) -> dict[str, Any]:
    """The campaigns and operators of the Data CDRs, for the selection of the page."""
    campaigns: set[tuple[str, str]] = set()
    modes = {}
    operators: set[str] = set()
    for cdr in ready_cdrs(repository, ('data',)):
        pairs = cdr_store.distinct_combinations(repository.db_path, 'data', cdr['id'], ['Campaign', 'Operator'])
        if pairs is None:
            frame = cdr_fields(repository, cdr, ('Campaign', 'Operator'))
        else:
            frame = pd.DataFrame(pairs, columns=['Campaign', 'Operator'])
            groups = repository.list_operator_mapping_groups()
            frame = drop_excluded_operators(frame, [*excluded_operators(groups),
                                                    *out_of_scope_operators(groups, cdr['nr_mode'])], ['Operator'])
        for value in frame['Campaign'].dropna().unique():
            if str(value).strip():
                pair = (str(value), cdr['stage'])
                campaigns.add(pair)
                modes.setdefault(pair, set()).add(cdr['nr_mode'] or 'NSA')
        operators.update(str(value) for value in frame['Operator'].dropna().unique() if str(value).strip())
    config = load_campaign_map(repository)
    mapper = ValueMapper.from_repository(repository)
    aliases = {'Campaign': {}, 'Operator': {}}
    label_modes = {}
    grouped = {family + ' · ' + stage: [] for family in ('Standard', 'Flex')
               for stage in ('Final', 'Weekly', 'Daily')}
    for raw, stage in sorted(campaigns, key=lambda pair: (campaign_sort_key(pair[0], config),
                                                          -('final', 'weekly', 'daily').index(pair[1])), reverse=True):
        group, label = campaign_choice(raw, stage, config)
        label_modes.setdefault(label, set()).update(modes[raw, stage])
        if label not in grouped[group]:
            grouped[group].append(label)
        aliases['Campaign'].setdefault(label, []).append(raw)
    sections = [{'name': key, 'labels': values} for key, values in grouped.items() if values]
    for raw in sorted(operators):
        label = mapper.map('operator', raw)
        if not mapper.excludes_operator(raw, label):
            aliases['Operator'].setdefault(label, []).append(raw)
    return {'modes': {label: sorted(values) for label, values in label_modes.items()},
            'groups': sections, 'campaigns': [v for section in sections for v in section['labels']], 'operators': mapper.values('operator', sorted(operators)),
            'aliases': aliases, 'colors': {g['canonical']: g.get('color') for g in mapper.operator_groups}}


def mapped_selection(options, field, values):
    groups = options['aliases'][field]
    labels = {}
    for label, names in groups.items():
        for raw in names:
            labels.setdefault(raw, label)
    return list(dict.fromkeys(value if value in groups else labels.get(value, value) for value in values))


def resolved_campaigns(options, values, modes=()):
    """Count each mapped final campaign once, across the selected network modes."""
    presets = campaign_presets(values)
    if not presets:
        return mapped_selection(options, 'Campaign', values)
    selected = [value for value in values if value not in presets]
    final = next((group['labels'] for group in options['groups'] if group['name'] == 'Standard · Final'), [])
    groups = [[label] for label in final if not modes or set(modes).intersection(options['modes'][label])]
    selected.extend(group[0] for group in preset_campaign_groups(groups, presets))
    return list(dict.fromkeys(selected)) or [NO_PREVIOUS_CAMPAIGN]


def _selected(frame: pd.DataFrame, campaigns: list[str], operators: list[str]) -> pd.DataFrame:
    if campaigns:
        frame = frame[frame['Campaign'].astype('string').isin(campaigns)]
    if operators:
        frame = frame[frame['Operator'].astype('string').isin(operators)]
    return frame


def _number(value: Any, digits: int = 1) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else round(number, digits)


# -- Smart Orchestrator ---------------------------------------------------------------------------------------------

def _so_columns(repository: Any) -> list[str]:
    return so_source.columns(repository)


def _so_frame(repository: Any, wanted: Iterable[str], join_id: str = '', selected_keys=None) -> pd.DataFrame:
    """The seconds of the Smart Orchestrator Logs of the workspace (the newest dataset of each test), with the fields
    wanted that they have."""
    available = set(_so_columns(repository))
    fields = [name for name in dict.fromkeys(wanted) if name in available]
    sources = so_source.sources(repository)
    if not sources:
        return pd.DataFrame(columns=['JOIN_ID', *fields])
    # (The join of so_source with every JOIN_ID: the seconds of the newest dataset of each test.)
    branches = []
    for dataset_id, path in sources:
        present = {name: physical for name, _kind, physical in so_source._schema(path)}
        if 'JOIN_ID' not in present:
            continue
        projection = ', '.join(f'{_quote(present[name])} AS {_quote(name)}' if name in present else f'NULL AS {_quote(name)}'
                               for name in fields)
        branches.append(f'SELECT "JOIN_ID", {int(dataset_id)} AS __dataset' + (f', {projection}' if projection else '')
                        + f" FROM read_parquet('{str(path).replace(chr(39), chr(39) * 2)}')")
    if not branches:
        return pd.DataFrame(columns=['JOIN_ID', *fields])
    where = 'WHERE lower(trim("JOIN_ID")) = ? ' if join_id else ''
    with duckdb.connect() as duck:
        if selected_keys is not None:
            duck.register('selected_tests', selected_keys)
            where = 'WHERE lower(trim("JOIN_ID")) IN (SELECT __key FROM selected_tests) '
        return duck.execute(
            f'SELECT * EXCLUDE (__dataset) FROM ({" UNION ALL BY NAME ".join(branches)}) '
            f'{where}QUALIFY __dataset = max(__dataset) OVER (PARTITION BY "JOIN_ID")',
            [join_id.strip().lower()] if join_id else []).df()


def _carrier_columns(columns: Iterable[str], technology: str, measure: str) -> list[str]:
    pattern = re.compile(rf'^SO_{technology}_{measure}_(\d\d)$')
    return sorted(name for name in columns if pattern.match(name))


def smart_orchestrator_view(repository: Any, campaigns: list[str], operators: list[str], test: str = '', modes=()) -> dict[str, Any]:
    columns = _so_columns(repository)
    datasets = so_source.sources(repository)
    if not datasets:
        return {'available': False}
    dl = {tech: _carrier_columns(columns, tech, 'NetPDSCHThroughputKbps') for tech in ('LTE', 'NR')}
    ul = {tech: _carrier_columns(columns, tech, 'NetPUSCHThroughputKbps') for tech in ('LTE', 'NR')}
    radio = ['SO_LTE_RSRP_01', 'SO_LTE_SINR_01', 'SO_NR_RSRP_01', 'SO_NR_SINR_01']
    cdrs = [cdr for cdr in ready_cdrs(repository, ('data',)) if not modes or cdr['nr_mode'] in modes]
    tests = pd.concat([cdr_fields(repository, cdr, TEST_FIELDS) for cdr in cdrs], ignore_index=True) if cdrs else \
        pd.DataFrame(columns=[*TEST_FIELDS, 'CDR', '_stage'])
    tests['__key'] = tests['JOIN_ID'].astype('string').str.strip().str.lower()
    tests = _selected(mapped_fields(repository, tests), campaigns, operators).drop_duplicates('__key')
    location = ['SO_Latitude', 'SO_Longitude'] if test else []
    seconds = _so_frame(repository, ['SO_Direction', 'SO_Time', *location, *radio,
                                     *dl['LTE'], *dl['NR'], *ul['LTE'], *ul['NR']],
                        selected_keys=tests[['__key']] if campaigns or operators else None)
    seconds['__key'] = seconds['JOIN_ID'].astype('string').str.strip().str.lower()
    seconds = seconds.merge(tests[['__key', 'Operator', 'Campaign']], on='__key', how='inner')
    for name in (*dl['LTE'], *dl['NR'], *ul['LTE'], *ul['NR'], *radio):
        if name in seconds:
            seconds[name] = pd.to_numeric(seconds[name], errors='coerce')
    total = lambda frame, names: frame[names].sum(axis=1, min_count=1) / 1000 if names else pd.Series(float('nan'), index=frame.index)  # noqa: E731
    seconds['__dl'] = total(seconds, [*dl['LTE'], *dl['NR']])
    seconds['__ul'] = total(seconds, [*ul['LTE'], *ul['NR']])
    seconds['__carriers'] = (seconds[[*dl['LTE'], *dl['NR']]] > 0).sum(axis=1) if dl['LTE'] or dl['NR'] else 0
    seconds['__nr'] = (seconds[dl['NR']] > 0).any(axis=1) if dl['NR'] else False
    # Coverage: the CDR tests (of the selection) and those with seconds of Smart Orchestrator, by campaign and operator.
    enriched = set(seconds['__key'])
    seconds_per_group = seconds.groupby(['Campaign', 'Operator']).size().to_dict()
    coverage = []
    for (campaign, operator), group in tests.groupby(['Campaign', 'Operator'], dropna=False):
        with_seconds = int(group['__key'].isin(enriched).sum())
        coverage.append({'campaign': str(campaign or '—'), 'operator': str(operator or '—'), 'tests': int(len(group)),
                         'enriched': with_seconds, 'share': _number(100 * with_seconds / len(group)) if len(group) else None,
                         'seconds': int(seconds_per_group.get((campaign, operator), 0))})
    kpis = []
    for (operator, direction), group in seconds.groupby(['Operator', 'SO_Direction'], dropna=False):
        throughput = group['__dl'] if str(direction) == 'DL' else group['__ul']
        kpis.append({
            'operator': str(operator or '—'), 'direction': str(direction or '—'), 'seconds': int(len(group)),
            'tests': int(group['__key'].nunique()), 'throughput': _number(throughput.mean()),
            'throughput_p10': _number(throughput.quantile(.1)), 'throughput_p90': _number(throughput.quantile(.9)),
            'carriers': _number(group['__carriers'].mean(), 2), 'nr_share': _number(100 * group['__nr'].mean()),
            'lte_rsrp': _number(group['SO_LTE_RSRP_01'].mean()) if 'SO_LTE_RSRP_01' in group else None,
            'lte_sinr': _number(group['SO_LTE_SINR_01'].mean()) if 'SO_LTE_SINR_01' in group else None,
            'nr_rsrp': _number(group['SO_NR_RSRP_01'].mean()) if 'SO_NR_RSRP_01' in group else None,
            'nr_sinr': _number(group['SO_NR_SINR_01'].mean()) if 'SO_NR_SINR_01' in group else None,
        })
    # The DL throughput each carrier gives, by operator (mean over the seconds of the DL tests, Mbps).
    carriers = []
    downlink = seconds[seconds['SO_Direction'] == 'DL']
    slots = [*(('LTE', name) for name in dl['LTE']), *(('NR', name) for name in dl['NR'])]
    for operator, group in downlink.groupby('Operator', dropna=False):
        values = [{'carrier': f'{tech} {"PCC" if name.endswith("_01") else "SCC" + str(int(name[-2:]) - 1)}',
                   'mbps': _number(group[name].fillna(0).mean() / 1000)} for tech, name in slots]
        carriers.append({'operator': str(operator or '—'), 'values': values})
    scale = max([value['mbps'] or 0 for row in carriers for value in row['values']] or [0]) or 1
    for row in carriers:
        for value in row['values']:
            value['width'] = round(100 * (value['mbps'] or 0) / scale, 1)
    listed = (seconds.groupby('__key', dropna=False)
              .agg(JOIN_ID=('JOIN_ID', 'first'), operator=('Operator', 'first'), campaign=('Campaign', 'first'),
                   direction=('SO_Direction', 'first'), seconds=('__key', 'size'), dl=('__dl', 'mean'), ul=('__ul', 'mean'))
              .reset_index(drop=True).sort_values('seconds', ascending=False).head(MAX_TESTS_LISTED))
    test_rows = [{'join_id': str(row.JOIN_ID), 'operator': str(row.operator), 'campaign': str(row.campaign),
                  'direction': str(row.direction), 'seconds': int(row.seconds),
                  'throughput': _number(row.dl if row.direction == 'DL' else row.ul)} for row in listed.itertuples()]
    detail = test_detail(seconds, test, dl, ul) if test else None
    return {'available': True, 'datasets': len(datasets), 'seconds': int(len(seconds)), 'tests': int(len(tests)),
            'enriched': int(len(enriched & set(tests['__key']))), 'coverage': coverage, 'kpis': kpis,
            'carriers': carriers, 'test_rows': test_rows, 'detail': detail}


def _path(values: list[float | None], width: float, height: float, low: float, high: float) -> str:
    points = []
    span = (high - low) or 1
    step = width / max(1, len(values) - 1)
    for index, value in enumerate(values):
        if value is None or (isinstance(value, float) and math.isnan(value)):
            continue
        x = index * step
        y = height - (value - low) / span * height
        points.append(f'{"M" if not points else "L"}{x:.1f},{y:.1f}')
    return ' '.join(points)


def test_detail(seconds: pd.DataFrame, join_id: str, dl: dict[str, list[str]], ul: dict[str, list[str]]) -> dict[str, Any] | None:
    """Every second of one test: the throughput of LTE and NR and the PCC RSRP, as SVG paths, and its route."""
    rows = seconds[seconds['__key'] == str(join_id).strip().lower()].sort_values('SO_Time')
    if rows.empty:
        return None
    direction = str(rows['SO_Direction'].iloc[0])
    columns = dl if direction == 'DL' else ul
    lte = (rows[columns['LTE']].sum(axis=1, min_count=1) / 1000).tolist() if columns['LTE'] else []
    nr = (rows[columns['NR']].sum(axis=1, min_count=1) / 1000).tolist() if columns['NR'] else []
    total = [sum(value for value in pair if value == value and value is not None) if any(value == value for value in pair) else None
             for pair in zip(lte or [None] * len(rows), nr or [None] * len(rows))]
    high = max([value for value in total if value is not None] or [1])
    rsrp = rows['SO_LTE_RSRP_01'].tolist() if 'SO_LTE_RSRP_01' in rows else []
    width, height = 900.0, 220.0
    return {
        'join_id': str(rows['JOIN_ID'].iloc[0]), 'operator': str(rows['Operator'].iloc[0]),
        'campaign': str(rows['Campaign'].iloc[0]), 'direction': direction, 'seconds': int(len(rows)),
        'start': str(rows['SO_Time'].iloc[0])[:19], 'end': str(rows['SO_Time'].iloc[-1])[:19],
        'width': width, 'height': height, 'max_mbps': _number(high),
        'paths': {'total': _path(total, width, height, 0, high), 'lte': _path(lte, width, height, 0, high),
                  'nr': _path(nr, width, height, 0, high),
                  'rsrp': _path(rsrp, width, height, -140, -44) if rsrp else ''},
        'mean_mbps': _number(pd.Series(total, dtype='float').mean()),
        'route': [[_number(lat, 6), _number(lon, 6)] for lat, lon in zip(rows['SO_Latitude'], rows['SO_Longitude'])
                  if _number(lat, 6) is not None and _number(lon, 6) is not None][:2000],
    }


# -- TMA Logs --------------------------------------------------------------------------------------------------------

PCG_VIEW_FIELDS = ('TMA_PCG_ME', 'TMA_PCG_ECI', 'TMA_PCG_RAT', 'TMA_PCG_Time_Difference_s', 'TMA_PCG_IRTT_Server',
                   'TMA_PCG_IRTT_User', 'TMA_PCG_DL_TCP_Segments', 'TMA_PCG_RTX_DL_TCP_Segments', 'TMA_PCG_UL_TCP_Segments',
                   'TMA_PCG_RTX_UL_TCP_Segments')
AMF_VIEW_FIELDS = ('TMA_AMF_Events', 'TMA_AMF_Failed_Events', 'TMA_AMF_Handovers', 'TMA_AMF_Failed_Handovers',
                   'TMA_AMF_Service_Requests', 'TMA_AMF_Failed_Service_Requests', 'TMA_AMF_Tracking_Area_Updates',
                   'TMA_AMF_Pagings', 'TMA_AMF_Failures', 'TMA_AMF_Node', 'TMA_AMF_RAT', 'TMA_AMF_ECI')
SMF_VIEW_FIELDS = ('TMA_SMF_Events', 'TMA_SMF_Failed_Events', 'TMA_SMF_Session_Creations', 'TMA_SMF_Failed_Session_Creations',
                   'TMA_SMF_Session_Updates', 'TMA_SMF_Failed_Session_Updates', 'TMA_SMF_DL_Data_Notifications',
                   'TMA_SMF_Failed_DL_Data_Notifications', 'TMA_SMF_Failures', 'TMA_SMF_Node', 'TMA_SMF_RAT', 'TMA_SMF_APN',
                   'TMA_SMF_ECI', 'TMA_SMF_NCI')
TMA_VIEW_FIELDS = ('JOIN_ID', 'Operator', 'Campaign', 'Cell_ID', 'IMSI', 'Test_Start_Time', 'Test_End_Time',
                   *PCG_VIEW_FIELDS, *AMF_VIEW_FIELDS, *SMF_VIEW_FIELDS)
TMA_TEXT_FIELDS = {'JOIN_ID', 'Operator', 'Campaign', 'Cell_ID', 'IMSI', 'Test_Start_Time', 'Test_End_Time', 'TMA_PCG_ME',
                   'TMA_PCG_ECI', 'TMA_PCG_RAT', 'TMA_AMF_Failures', 'TMA_AMF_Node', 'TMA_AMF_RAT', 'TMA_AMF_ECI',
                   'TMA_SMF_Failures', 'TMA_SMF_Node', 'TMA_SMF_RAT', 'TMA_SMF_APN', 'TMA_SMF_ECI', 'TMA_SMF_NCI'}
FAILURES_SHOWN = 15
DRA_PEERS_SHOWN = 400


def _cell_ids(value: Any) -> set[str]:
    return set(re.findall(r'\d+', '' if _text(value) == '—' else str(value)))


def _text(value: Any) -> str:
    """A value of a test as text, — when it has none."""
    return '—' if value is None or value is pd.NA or (isinstance(value, float) and math.isnan(value)) or not str(value).strip() else str(value)


def _has(frame: pd.DataFrame, column: str) -> pd.Series:
    return frame[column].notna() & frame[column].astype('string').str.strip().ne('')


def _share(part: float, whole: float, digits: int = 1) -> float | None:
    return _number(100 * part / whole, digits) if whole else None


def _same_cell(frame: pd.DataFrame, column: str) -> dict[str, Any]:
    """How many tests have, as the cell of the core, one of the cells of the test in the CDR."""
    rows = frame[_has(frame, column) & _has(frame, 'Cell_ID')]
    same = int(sum(str(cell).split('.')[0] in _cell_ids(cells) for cell, cells in zip(rows[column], rows['Cell_ID'])))
    return {'compared': int(len(rows)), 'same': same, 'share': _share(same, len(rows))}


def _failures(values: pd.Series) -> list[dict[str, Any]]:
    """The failures of the tests (their Failures field, one or more ``EVENT RESULT: cause`` apart by |), most frequent
    first: how many tests had each."""
    counts: dict[str, int] = {}
    for text in values.dropna().astype(str):
        for failure in {item.strip() for item in text.split(' | ') if item.strip()}:
            counts[failure] = counts.get(failure, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:FAILURES_SHOWN]
    peak = ranked[0][1] if ranked else 1
    rows = []
    for failure, tests in ranked:
        event, _, cause = failure.partition(': ')
        rows.append({'event': event, 'cause': cause or '—', 'tests': tests, 'width': round(100 * tests / peak, 1)})
    return rows


def _amf_rows(frame: pd.DataFrame) -> list[dict[str, Any]]:
    rows = []
    for (campaign, operator), group in frame.groupby(['Campaign', 'Operator'], dropna=False):
        handovers = group['TMA_AMF_Handovers'].sum()
        requests = group['TMA_AMF_Service_Requests'].sum()
        rows.append({
            'campaign': _text(campaign), 'operator': _text(operator), 'tests': int(len(group)),
            'with_events': int((group['TMA_AMF_Events'] > 0).sum()),
            'handovers': _number(group['TMA_AMF_Handovers'].mean(), 2),
            'failed_handovers': _share(group['TMA_AMF_Failed_Handovers'].sum(), handovers, 2),
            'service_requests': _number(group['TMA_AMF_Service_Requests'].mean(), 2),
            'failed_service_requests': _share(group['TMA_AMF_Failed_Service_Requests'].sum(), requests, 2),
            'tracking_area_updates': _number(group['TMA_AMF_Tracking_Area_Updates'].mean(), 2),
            'pagings': _number(group['TMA_AMF_Pagings'].mean(), 2),
            'with_failure': _share((group['TMA_AMF_Failed_Events'] > 0).sum(), len(group)),
            'rat': ', '.join(f'{name} {count}' for name, count in group['TMA_AMF_RAT'].value_counts().head(3).items()),
        })
    return rows


def _smf_rows(frame: pd.DataFrame) -> list[dict[str, Any]]:
    rows = []
    for (campaign, operator), group in frame.groupby(['Campaign', 'Operator'], dropna=False):
        creations = group['TMA_SMF_Session_Creations'].sum()
        updates = group['TMA_SMF_Session_Updates'].sum()
        notifications = group['TMA_SMF_DL_Data_Notifications'].sum()
        rows.append({
            'campaign': _text(campaign), 'operator': _text(operator), 'tests': int(len(group)),
            'with_events': int((group['TMA_SMF_Events'] > 0).sum()),
            'events': _number(group['TMA_SMF_Events'].mean(), 1),
            'creations': int(creations), 'failed_creations': _share(group['TMA_SMF_Failed_Session_Creations'].sum(), creations, 2),
            'updates': int(updates), 'failed_updates': _share(group['TMA_SMF_Failed_Session_Updates'].sum(), updates, 2),
            'notifications': int(notifications),
            'failed_notifications': _share(group['TMA_SMF_Failed_DL_Data_Notifications'].sum(), notifications, 2),
            'with_failure': _share((group['TMA_SMF_Failed_Events'] > 0).sum(), len(group)),
            'rat': ', '.join(f'{name} {count}' for name, count in group['TMA_SMF_RAT'].value_counts().head(3).items()),
        })
    return rows


def _pcg_view(tests: pd.DataFrame, matched: pd.DataFrame, datasets: list[dict[str, Any]]) -> dict[str, Any]:
    by_cdr = []
    for name, group in tests[_has(tests, 'IMSI')].groupby('CDR', dropna=False):
        reported = int(_has(group, 'TMA_PCG_ME').sum())
        if reported:
            by_cdr.append({'file_name': _text(name), 'tests': int(len(group)), 'matched': reported,
                           'share': _share(reported, len(group))})
    dates = [(item.get('sources') or {}).get('PCG') or {} for item in datasets]
    first = min((str(item['first']) for item in dates if item.get('first')), default='')
    last = max((str(item['last']) for item in dates if item.get('last')), default='')
    differences = matched['TMA_PCG_Time_Difference_s']
    buckets = []
    for low, high, label in TIME_BUCKETS:
        buckets.append({'label': label, 'tests': int(((differences >= low) & (differences < high)).sum())})
    peak = max([bucket['tests'] for bucket in buckets] or [0]) or 1
    for bucket in buckets:
        bucket['width'] = round(100 * bucket['tests'] / peak, 1)
    nodes = []
    for node, group in matched.groupby('TMA_PCG_ME', dropna=True):
        nodes.append({'node': str(node), 'tests': int(len(group)), 'irtt_server': _number(group['TMA_PCG_IRTT_Server'].mean()),
                      'irtt_user': _number(group['TMA_PCG_IRTT_User'].mean())})
    nodes.sort(key=lambda item: -item['tests'])
    operators_rows = []
    for (campaign, operator), group in matched.groupby(['Campaign', 'Operator'], dropna=False):
        segments_dl = group['TMA_PCG_DL_TCP_Segments'].sum()
        segments_ul = group['TMA_PCG_UL_TCP_Segments'].sum()
        operators_rows.append({
            'campaign': _text(campaign), 'operator': _text(operator), 'tests': int(len(group)),
            'irtt_server': _number(group['TMA_PCG_IRTT_Server'].mean()), 'irtt_user': _number(group['TMA_PCG_IRTT_User'].mean()),
            'rtx_dl': _share(group['TMA_PCG_RTX_DL_TCP_Segments'].sum(), segments_dl, 2),
            'rtx_ul': _share(group['TMA_PCG_RTX_UL_TCP_Segments'].sum(), segments_ul, 2),
            'rat': ', '.join(f'{name} {count}' for name, count in group['TMA_PCG_RAT'].value_counts().head(3).items()),
        })
    return {'tests': int(len(matched)), 'by_cdr': by_cdr, 'buckets': buckets, 'nodes': nodes, 'operators': operators_rows,
            'cells': _same_cell(matched, 'TMA_PCG_ECI'), 'first': first[:10], 'last': last[:10]}


def tma_test_detail(datasets: list[dict[str, Any]], tests: pd.DataFrame, join_id: str) -> dict[str, Any] | None:
    """Every event and PCG report of the SIM of one test, from a minute before it to a minute after it."""
    key = str(join_id or '').strip().lower()
    rows = tests[tests['JOIN_ID'].astype('string').str.strip().str.lower() == key]
    if rows.empty:
        return None
    test = rows.iloc[0]
    end = tma_logs._end_times(pd.Series([test['Test_End_Time']])).iloc[0]
    start = tma_logs._end_times(pd.Series([test['Test_Start_Time']])).iloc[0]
    if pd.isna(end) or _text(test['IMSI']) == '—':
        return None
    start = end if pd.isna(start) else start
    events = tma_logs.test_events(datasets, tma_logs._imsi(test['IMSI']), start, end)
    return {
        'join_id': str(test['JOIN_ID']), 'operator': _text(test['Operator']), 'campaign': _text(test['Campaign']),
        'start': str(start)[:23], 'end': str(end)[:23], 'cells': _text(test['Cell_ID']),
        'events': [{key: ('' if value is None or (isinstance(value, float) and math.isnan(value)) or value is pd.NA else value)
                    for key, value in record.items()} for record in events.to_dict('records')],
        'in_test': int(events['in_test'].sum()) if len(events) else 0,
        'failed': int((events['failed'] & events['in_test']).sum()) if len(events) else 0,
    }


def _dra_view(datasets: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The Diameter routing of the DRA nodes, of the newest TMA Logs with their configuration."""
    item = next((dataset for dataset in datasets if 'DRA' in (dataset.get('files') or {})), None)
    if item is None:
        return None
    peers = tma_logs.dra_peers(item['files']['DRA'])
    realms: dict[tuple[str, str], dict[str, Any]] = {}
    for peer in peers:
        realm = realms.setdefault((peer['node'], peer['realm']), {'node': peer['node'], 'realm': peer['realm'] or '—',
                                                                   'peers': 0, 'locked': 0, 'profiles': {}})
        realm['peers'] += 1
        realm['locked'] += int(str(peer['state']).upper() == 'LOCKED')
        if peer['profile']:
            realm['profiles'][peer['profile']] = realm['profiles'].get(peer['profile'], 0) + 1
    realm_rows = sorted(realms.values(), key=lambda row: (row['node'], -row['peers']))
    for row in realm_rows:
        row['profiles'] = ', '.join(f'{name} {count}' for name, count in sorted(row['profiles'].items(), key=lambda x: -x[1])[:5])
    return {'dataset': item['file_name'], 'nodes': sorted({peer['node'] for peer in peers}), 'peers': len(peers),
            'realms': realm_rows, 'peer_rows': peers[:DRA_PEERS_SHOWN]}


def tma_view(repository: Any, campaigns: list[str], operators: list[str], test: str = '', modes=()) -> dict[str, Any]:
    summary = tma_logs.matched_summary(repository)
    datasets = tma_logs.ready_datasets(repository)
    if not datasets:
        return {'available': False, 'summary': summary}
    sources = {name for dataset in datasets for name in (dataset.get('files') or {})}
    frames = [cdr_fields(repository, cdr, TMA_VIEW_FIELDS) for cdr in ready_cdrs(repository)
              if not modes or cdr['nr_mode'] in modes]
    tests = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=[*TMA_VIEW_FIELDS, 'CDR', '_stage'])
    tests = _selected(mapped_fields(repository, tests), campaigns, operators)
    for name in TMA_VIEW_FIELDS:
        if name not in TMA_TEXT_FIELDS:
            tests[name] = pd.to_numeric(tests[name], errors='coerce')
    pcg = tests[_has(tests, 'TMA_PCG_ME')].copy()
    amf = tests[tests['TMA_AMF_Events'].notna()].copy()
    smf = tests[tests['TMA_SMF_Events'].notna()].copy()
    with_imsi = int(_has(tests, 'IMSI').sum())
    coverage = []
    for (campaign, operator), group in tests.groupby(['Campaign', 'Operator'], dropna=False):
        coverage.append({
            'campaign': _text(campaign), 'operator': _text(operator), 'tests': int(len(group)),
            'pcg': int(_has(group, 'TMA_PCG_ME').sum()), 'amf': int(group['TMA_AMF_Events'].notna().sum()),
            'amf_events': int((group['TMA_AMF_Events'] > 0).sum()), 'smf': int(group['TMA_SMF_Events'].notna().sum()),
            'smf_events': int((group['TMA_SMF_Events'] > 0).sum()),
        })
    coverage = [row for row in coverage if row['pcg'] or row['amf'] or row['smf']] or coverage
    # The tests with events, the most failed first, to open one.
    listed = tests[(tests['TMA_AMF_Events'] > 0) | (tests['TMA_SMF_Events'] > 0)].copy()
    listed['failed_total'] = listed['TMA_AMF_Failed_Events'].fillna(0) + listed['TMA_SMF_Failed_Events'].fillna(0)
    listed['events_total'] = listed['TMA_AMF_Events'].fillna(0) + listed['TMA_SMF_Events'].fillna(0)
    listed = listed.sort_values(['failed_total', 'events_total'], ascending=False).head(MAX_TESTS_LISTED)
    test_rows = [{'join_id': str(row['JOIN_ID']), 'operator': _text(row['Operator']), 'campaign': _text(row['Campaign']),
                  'end': _text(row['Test_End_Time'])[:23], 'amf': int(0 if pd.isna(row['TMA_AMF_Events']) else row['TMA_AMF_Events']),
                  'smf': int(0 if pd.isna(row['TMA_SMF_Events']) else row['TMA_SMF_Events']), 'failed': int(row['failed_total'])}
                 for _index, row in listed.iterrows()]
    return {
        'available': True, 'datasets': len(datasets), 'summary': summary, 'sources': [name for name in tma_logs.SOURCES if name in sources],
        'tests': int(len(tests)), 'with_imsi': with_imsi, 'matched': int(len(pcg)), 'coverage': coverage,
        'pcg': _pcg_view(tests, pcg, datasets) if 'PCG' in sources else None,
        'amf': {'tests': int(len(amf)), 'with_events': int((amf['TMA_AMF_Events'] > 0).sum()), 'rows': _amf_rows(amf),
                'failures': _failures(amf['TMA_AMF_Failures']), 'cells': _same_cell(amf, 'TMA_AMF_ECI')} if 'AMF' in sources else None,
        'smf': {'tests': int(len(smf)), 'with_events': int((smf['TMA_SMF_Events'] > 0).sum()), 'rows': _smf_rows(smf),
                'failures': _failures(smf['TMA_SMF_Failures']), 'cells': _same_cell(smf, 'TMA_SMF_ECI')} if 'SMF' in sources else None,
        'test_rows': test_rows, 'detail': tma_test_detail(datasets, tests, test) if test else None,
        'dra': _dra_view(datasets) if 'DRA' in sources else None,
    }


# -- the views kept --------------------------------------------------------------------------------------------------
# A view reads the fields of every test of the CDRs and every second of the enriched logs (half a minute for the UK
# workspace), so each one is kept by what it is made of: the CDRs, their side files, the files of the Smart Orchestrator
# and TMA Logs, the Campaign Map and the selection. Kept in this process and in Redis (every process of the server, also
# after a restart), it is worked out again only when one of them changes.
VIEWS_KEPT = 32
VIEWS_REDIS_SECONDS = 7 * 24 * 3600
_views: 'OrderedDict[str, Any]' = OrderedDict()
_views_guard = Lock()
_build_locks = [Lock() for _ in range(64)]


def _stat(path: Any) -> list[Any]:
    try:
        found = Path(path).stat()
    except (OSError, TypeError):
        return [str(path), None]
    return [str(path), found.st_mtime_ns, found.st_size]


def data_fingerprint(repository: Any) -> str:
    """What the views of the page are made of, as a short text that changes whenever any of it changes."""
    root = cdr_store.store_root(repository.db_path)
    parts: list[Any] = ['campaign-stages-v2']
    for row in repository.list_datasets():
        kind, status = str(row['dataset_kind'] or ''), str(row['status'] or '')
        parts.append([int(row['id']), kind, status, row['cdr_stage'], row['nr_mode'], str(row['processed_at'] or ''), str(row['stored_path'] or '')])
        if status == 'ready' and kind in CDR_KINDS:
            parts.append(_stat(cdr_store.manifest_file(root, kind, int(row['id']))))
            side = cdr_store.side_folder(root, kind, int(row['id']))
            if side.is_dir():
                parts.extend(_stat(path) for path in sorted(side.iterdir()))
    parts.extend(_stat(path) for _dataset_id, path in so_source.sources(repository))
    for dataset in tma_logs.ready_datasets(repository):
        parts.append(_stat(dataset.get('records_path')))
        parts.extend(_stat(path) for _name, path in sorted((dataset.get('events_paths') or {}).items()))
    parts.extend([load_campaign_map(repository), repository.list_operator_mapping_groups()])
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode('utf-8')).hexdigest()


def kept_view(repository: Any, name: str, selection: Any, build: Callable[[], Any], fingerprint: str | None = None) -> Any:
    """The view ``name`` for ``selection``: kept while what it is made of stays the same, else built now and kept."""
    from src.modules.core import cache_stats, shared_cache
    # (e2e-view3: the view and the time it took to build, counted as saved each time it is given again, cache_stats.)
    key = 'e2e-view3:' + hashlib.sha1(json.dumps([str(Path(str(repository.db_path)).resolve()), name, selection,
                                                  fingerprint or data_fingerprint(repository)], sort_keys=True,
                                                 default=str).encode('utf-8')).hexdigest()
    kind = f'e2e:{name}'
    with _views_guard:
        if key in _views:
            _views.move_to_end(key)
            view, milliseconds = _views[key]
            cache_stats.record(kind, 'memory', milliseconds)
            return copy.deepcopy(view)
    # A click during the idle warm-up reuses the result instead of starting another full read.
    with _build_locks[int(key[-4:], 16) % len(_build_locks)]:
        with _views_guard:
            existing = _views.get(key)
        if existing is not None:
            cache_stats.record(kind, 'memory', existing[1])
            return copy.deepcopy(existing[0])
        kept = shared_cache.get_json(key)
        if isinstance(kept, dict) and 'view' in kept:
            view, milliseconds = kept['view'], float(kept.get('ms') or 0.0)
            cache_stats.record(kind, 'redis', milliseconds)
        else:
            with cache_stats.Timer() as timer:
                view = build()
            milliseconds = timer.milliseconds
            cache_stats.record(kind, 'worked_out', milliseconds)
            # (In Redis only a view that comes back as it went: one with values JSON cannot hold stays in this process.)
            try:
                text = json.dumps(view, allow_nan=False)
            except (TypeError, ValueError):
                text = None
            if text is not None and json.loads(text) == view:
                shared_cache.set_json(key, {'view': view, 'ms': round(milliseconds, 1)}, VIEWS_REDIS_SECONDS)
        with _views_guard:
            _views[key] = (view, milliseconds)
            while len(_views) > VIEWS_KEPT:
                _views.popitem(last=False)
        return copy.deepcopy(view)


# -- the page --------------------------------------------------------------------------------------------------------

# The views the page opens with are worked out while nobody uses the application for this long, so the first visit after a
# change of the data does not wait for them.
WARM_IDLE_SECONDS = 120


def install_e2e_analysis_routes(core: Any) -> None:
    """Register the E2E Analysis page."""
    app = core.app

    def warm_views_when_idle() -> None:
        if not core.active_workspace or not core.STARTUP_READY.is_set():
            return
        repository = core.Repository(Path(core.repository.db_path), core.repository.global_db_path)
        fingerprint = data_fingerprint(repository)
        nothing = [[], [], '', []]
        kept_view(repository, 'options', None, lambda: selection_options(repository), fingerprint)
        kept_view(repository, 'performance-options-v2', None, lambda: performance.load(repository, performance.Selection(), True), fingerprint)
        kept_view(repository, 'smart-orchestrator', nothing, lambda: smart_orchestrator_view(repository, [], [], ''), fingerprint)
        kept_view(repository, 'tma-logs', nothing, lambda: tma_view(repository, [], [], ''), fingerprint)

    core.register_idle_task(warm_views_when_idle, WARM_IDLE_SECONDS)

    def e2e_user(user=Depends(core.current_user)):
        if not core.active_workspace:
            raise HTTPException(400, 'Open a workspace before using E2E Analysis.')
        if user.role != 'super-admin' and not core.repository.user_has_workspace_access(user.username, core.active_workspace.id):
            raise HTTPException(403, 'You do not have access to the active workspace.')
        return user

    from src.modules.e2e_analysis import performance
    performance.install(core, e2e_user)

    @app.get('/e2e-analysis', response_class=HTMLResponse)
    def e2e_analysis_page(request: Request, tab: str = 'performance', campaign: list[str] = Query(default=[]),
                          operator: list[str] = Query(default=[]), nr_mode: list[str] = Query(default=[]),
                          test: str = '', panels: bool = False, user=Depends(e2e_user)):
        task_repository = core.Repository(Path(core.repository.db_path), core.repository.global_db_path)
        tab = tab if tab in {key for key, _label, _state in TABS} | {'performance'} else 'smart-orchestrator'
        modes = [value for value in nr_mode if value in ('NSA', 'SA')]
        campaigns = [value for value in campaign if value] if campaign else [LATEST_CAMPAIGN]
        operators = [value for value in operator if value]
        if tab in ('etna-kpis', 'twamp'):
            task_repository.try_add_log(user.username, 'e2e_navigation', json.dumps({'tab': tab}))
            return core.render_template(request, 'e2e_analysis.html', {
                'user': user, 'tabs': TABS, 'tab_domains': TAB_DOMAINS, 'tab': tab,
                'modes': modes, 'campaigns': campaigns, 'operators': operators, 'defer_source': tab in ('smart-orchestrator', 'tma-logs'),
            })
        # (Each part kept while what it is made of stays the same: see kept_view.)
        fingerprint = data_fingerprint(task_repository)
        context = {
            'user': user, 'tabs': TABS, 'tab_domains': TAB_DOMAINS, 'tab': tab,
            'presets': CAMPAIGN_PRESET_LABELS,
            'options': kept_view(task_repository, 'options', None, lambda: selection_options(task_repository), fingerprint),
            'modes': modes, 'campaigns': campaigns, 'operators': operators, 'test': test,
        }
        campaigns = context['campaigns'] = mapped_selection(context['options'], 'Campaign', campaigns)
        operators = context['operators'] = mapped_selection(context['options'], 'Operator', operators)
        task_repository.try_add_log(user.username, 'e2e_open', json.dumps(dict(tab=tab, campaign=campaigns, nr_mode=modes,
                                                                               operator=operators, test=test)))
        if tab != 'performance' and not panels and not test:
            return core.render_template(request, 'e2e_analysis.html', dict(context, defer_source=True))
        if tab != 'performance':
            campaigns = resolved_campaigns(context['options'], campaigns, modes)
        selection = [sorted(campaigns), sorted(operators), test, sorted(modes)]
        if tab == 'performance':
            scope = hashlib.sha256(f'{user.username}:{task_repository.db_path}'.encode()).hexdigest()
            context['performance'] = dict(scope=scope, dimensions=performance.DIMENSIONS, labels=performance.KPI,
                                          presets=CAMPAIGN_PRESET_LABELS, preset_order=list(CAMPAIGN_PRESET_LABELS), groups=context['options']['groups'], cities=task_repository.list_main_cities(), colors=context['options']['colors'],
                                          campaigns=campaigns, operators=operators, modes=modes,
                                          views=list(performance.VIEWS), tests=performance.TESTS,
                                          reports=[performance.CURRENT, *performance.REPORTS, performance.FULL])
        elif tab == 'smart-orchestrator':
            context['so'] = kept_view(task_repository, 'smart-orchestrator', selection,
                                      lambda: smart_orchestrator_view(task_repository, campaigns, operators, test, modes), fingerprint)
        elif tab == 'tma-logs':
            context['tma'] = kept_view(task_repository, 'tma-logs', selection,
                                       lambda: tma_view(task_repository, campaigns, operators, test, modes), fingerprint)
        if panels and tab in ('smart-orchestrator', 'tma-logs'):
            return HTMLResponse(core.templates.env.get_template('e2e_source_panels.html').render(**context),
                                headers={'Cache-Control': 'private, no-store'})
        return core.render_template(request, 'e2e_analysis.html', context)
