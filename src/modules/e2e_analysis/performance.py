"""Test-level E2E performance and editable PPT Designer chart definitions."""
from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path
from threading import Lock
from typing import Literal

import numpy as np
import pandas as pd
from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse, Response, JSONResponse
from pydantic import BaseModel, Field

from src.modules.cdr.column_names import campaign_sort_key
from src.modules.mapping.campaign_maps import load_campaign_map
from src.modules.mapping.operator_roles import excluded_operators, out_of_scope_operators
from src.modules.mapping.value_maps import ValueMapper
from src.modules.e2e_analysis import reader
from src.modules.e2e_analysis.e2e_analysis import (
    campaign_choice, cdr_fields, kept_view, mapped_fields, mapped_selection, resolved_campaigns, selection_options, ready_cdrs, data_fingerprint,
)
from src.modules.reporting.report_layouts import grid_layout_name

TESTS = ('FDFS HTTP DL ST', 'FDTT http DL MT', 'FDFS HTTP UL ST')
DIMENSIONS = {
    'Campaign': 'Campaign', 'Operator': 'Operator', 'NR Mode': 'NR mode', 'region': 'Region', 'city': 'City',
    'G_Level_1': 'Environment (G Level 1)', 'G_Level_2': 'Area type (G Level 2)',
    'G_Level_3': 'Area class (G Level 3)', 'G_Level_4': 'Location (G Level 4)',
    'Cluster': 'Cluster', 'Map_Area': 'Map area', 'Test_Name': 'Test', 'Type_of_Test': 'Test type', 'Direction': 'Direction',
    'Thread_Info': 'Threads', 'Test_Result': 'Result / Qualification', 'RAT': 'RAT', 'Vendor': 'RAN vendor',
    'LTE_Carriers': 'LTE carriers', 'NR_Carriers': 'NR carriers',
    'Serving_Network': 'Serving network', 'Serving_Host_Network': 'Host network',
    'Serving_eMOCN_Scenario': 'MOCN', 'TMA_PCG_ME': 'PCG', 'TMA_SMF_PGW_IP': 'PGW IP',
    'TMA_AMF_Node': 'AMF / MME', 'TMA_SMF_Node': 'SMF', 'TMA_SMF_APN': 'APN', 'Core_Route': 'Core route',
}
RATE, TIME = 'Mean_Data_Rate', 'Transfer_Duration'
GAP, RTT, FLIGHT = 'ETNA_Max_Gap_Time_ms', 'ETNA_RTT_P50_ms', 'ETNA_Flight_Size_P50_KB'
KPI = {
    RATE: 'Throughput (Mbps)', TIME: 'Transfer duration (s)', 'TCP_RTT_Service_Access_Delay': 'TCP access delay',
    'DNS_Service_Access_Delay': 'DNS access delay', 'LTE_PCell_RSRP_Avg': 'LTE RSRP (dBm)',
    'NR_PCell_RSRP_Avg': 'NR RSRP (dBm)', 'LTE_PCell_SINR_Avg': 'LTE SINR (dB)',
    'NR_PCell_SINR_Avg': 'NR SINR (dB)', 'LTE_UL_Retransmission_Rate': 'LTE UL retransmission rate',
    'NR_UL_Retransmission_Rate': 'NR UL retransmission rate',
    'Transfer_Access_Duration': 'Transfer access time (s)',
    'IP_Service_Access_Delay': 'IP service access delay',
    'DNS_Avg_Resolution_Time': 'Mean DNS resolution time',
    'DNS_Resolution_Success_Ratio': 'DNS resolution success ratio',
    'TCP_Throughput': 'TCP throughput (CDR)',
    'packet_loss_pct': 'Packet loss (%)', 'jitter_ms': 'Jitter (ms)',
    'TMA_PCG_TCP_IRTT_User': 'Initial TCP RTT · user (ms)', 'TMA_PCG_TCP_IRTT_Server': 'Initial TCP RTT · server (ms)',
    'TMA_PCG_IRTT_User': 'Initial RTT · user (ms)', 'TMA_PCG_IRTT_Server': 'Initial RTT · server (ms)',
    'TMA_PCG_Max_DL_Throughput': 'PCG peak DL (source units)', 'TMA_PCG_Max_UL_Throughput': 'PCG peak UL (source units)',
    'TMA_AMF_Handovers': 'Handovers', 'TMA_AMF_Failed_Events': 'Failed mobility events',
    'TMA_SMF_Session_Creations': 'Session creations', 'TMA_SMF_Failed_Events': 'Failed session events',
    'TMA_DL_Segment_Ratio': 'DL retransmitted segments (%)', 'TMA_UL_Segment_Ratio': 'UL retransmitted segments (%)',
    FLIGHT: 'Flight size P50 (KB)', 'ETNA_Retransmitted_Bytes_Ratio': 'Retransmitted bytes (%)',
    'ETNA_RTT_Latency_ms': 'Baseline RTT (ms)', RTT: 'RTT P50 (ms)',
    'ETNA_One_Way_Delay_P50_ms': 'One-way delay P50 (ms)', GAP: 'Maximum gap (ms)',
    'ETNA_Throughput_Mbps': 'TCP throughput (Mbps)', 'ETNA_Peak_Throughput_Mbps': 'Peak throughput (Mbps)',
    'ETNA_Transfer_Duration_s': 'TCP transfer duration (s)', 'ETNA_Time_To_First_MB_s': 'Time to first MB (s)',
    'ETNA_Max_RX_Window_KB': 'Receive window (KB)', 'ETNA_RTT_P90_ms': 'RTT P90 (ms)',
    'ETNA_One_Way_Latency_ms': 'Baseline one-way latency (ms)', 'ETNA_One_Way_Delay_P90_ms': 'One-way delay P90 (ms)',
    'ETNA_Flight_Size_P95_KB': 'Flight size P95 (KB)', 'TWAMP_RTT_P50_ms': 'Probe RTT P50 (ms)',
    'TWAMP_Loss_pct': 'Probe loss (%)', 'TWAMP_Jitter_ms': 'Probe jitter (ms)',
    'TWAMP_Availability_pct': 'Probe availability (%)',
}
SOURCES = ('TMA', 'ETNA', 'TWAMP')
DETAIL = ['JOIN_ID', 'Test_Start_Time', 'Test_Start_Latitude', 'Test_Start_Longitude']
PERCENTILES = [5, 10, 25, 50, 75, 90, 95]


def source(field):
    prefix = field.split('_')[0]
    return prefix if prefix in SOURCES else 'CDR'


def metrics(origin):
    return [key for key in KPI if source(key) == origin]


def axes(chart):
    return list(chart) if isinstance(chart, tuple) else [chart]


OVERVIEW = [RATE, TIME, *metrics('ETNA')[:6]]
TCP = [*metrics('ETNA'), (GAP, RATE), (GAP, RTT), (FLIGHT, RATE), (RTT, RATE),
       ('ETNA_Retransmitted_Bytes_Ratio', RATE), ('ETNA_Max_RX_Window_KB', RATE), ('ETNA_RTT_Latency_ms', TIME)]
ACCESS = ['Transfer_Access_Duration', 'IP_Service_Access_Delay', 'TCP_RTT_Service_Access_Delay',
          'DNS_Service_Access_Delay', 'DNS_Avg_Resolution_Time', 'DNS_Resolution_Success_Ratio', 'TCP_Throughput']
CORE = [*metrics('TMA'), RATE, TIME, *ACCESS, (TIME, RATE),
        ('Transfer_Access_Duration', RATE), ('TCP_RTT_Service_Access_Delay', RATE),
        ('TMA_PCG_TCP_IRTT_Server', RATE), ('TMA_PCG_TCP_IRTT_User', RATE),
        ('TMA_AMF_Handovers', RATE), ('TMA_DL_Segment_Ratio', RATE)]
RADIO = [(key, RATE) for key in metrics('CDR')[4:8]] + [('TMA_AMF_Handovers', GAP),
         ('NR_UL_Retransmission_Rate', 'TMA_UL_Segment_Ratio'), ('LTE_UL_Retransmission_Rate', 'TMA_UL_Segment_Ratio'),
         ('NR_PCell_SINR_Avg', 'TMA_PCG_TCP_IRTT_User'), ('NR_PCell_SINR_Avg', FLIGHT)]
# Report sections retain their reference charts. Dashboard distributions have one owner.
TRANSPORT = [RTT, 'ETNA_One_Way_Delay_P50_ms', 'ETNA_One_Way_Delay_P90_ms',
             'ETNA_One_Way_Latency_ms', 'ETNA_RTT_P90_ms', *metrics('TWAMP'), 'packet_loss_pct', 'jitter_ms']
VIEWS = {
    'E2E Overview': [*KPI, (TIME, RATE), ('Transfer_Access_Duration', RATE), ('TCP_RTT_Service_Access_Delay', RATE)],
    'CDR Performance': [k for k in metrics('CDR') if k not in TRANSPORT],
    'TCP Performance': [k for k in TCP if k not in TRANSPORT],
    'Core Network': [chart for chart in CORE if any(source(k) == 'TMA' for k in axes(chart))],
    'Transport': TRANSPORT,
    'Radio & Core Correlation': RADIO,
    'Campaign Comparison': OVERVIEW + metrics('TMA')[:2],
    'Test Explorer': [],
}


def chart_kind(view, keys):
    if len(keys) == 2:
        return 'scatter'
    return {'E2E Overview': 'median', 'Campaign Comparison': 'percentiles'}.get(view, 'cdf')


REPORTS = {
    'Executive Summary': [('Operator', [RATE, TIME, *metrics('TMA')[:2], RTT, GAP])],
    'City Performance': [('Operator', OVERVIEW)], 'SA vs NSA': [('NR Mode', OVERVIEW)],
    'Campaign Evolution': [('Campaign', OVERVIEW)], 'Core Network Split': [(k, CORE) for k in ('TMA_PCG_ME', 'TMA_SMF_PGW_IP', 'Core_Route', 'TMA_SMF_APN')],
    'RAT & Vendor Split': [(k, OVERVIEW) for k in ('RAT', 'Vendor', 'Serving_eMOCN_Scenario')],
    'TCP Deep Dive': [('Operator', TCP)], 'CDR Performance': [('Operator', metrics('CDR'))],
    'Radio & Core Correlation': [('Operator', RADIO)], 'Transport': [('Operator', [RTT, GAP, 'ETNA_One_Way_Delay_P50_ms', *metrics('TWAMP'), 'packet_loss_pct', 'jitter_ms'])],
}
FULL = 'Full Quarterly Report'
CURRENT = 'Current Dashboard'


class Selection(BaseModel):
    filters: dict[str, list[str]] = Field(default_factory=dict)
    view: str = 'E2E Overview'
    split: str = 'Operator'
    by_operator: bool = False
    population: str = 'All'
    start: date | None = None
    end: date | None = None
    handovers: int | None = Field(None, ge=0)
    sample_chart: int | None = Field(None, ge=0)
    sinr: float | None = Field(None, allow_inf_nan=False)
    order: Literal['source', 'slow', 'fast', 'long', 'recent'] = 'source'
    page: int = Field(0, ge=0)
    search: str = Field('', max_length=150)
    charts: list[int] | None = None
    dashboards: list[str] | None = Field(None, max_length=7)
    report: str = CURRENT
    fingerprint: str = ''
    series: str = Field('', max_length=1024)
    visible: bool | None = None
    name: str = Field('E2E', min_length=1, max_length=120)


def available(series):
    return series.notna() & series.ne('')


# The filters of the tests of every Data CDR, opened once per process (see reader). Never send test rows to the browser.
_index_lock = Lock()
_index_key = None
_index_blocks = ()
INDEXED = [k for k in DIMENSIONS if k != 'NR Mode']


class Block:
    """The tests of a CDR with their filters: its index, the campaigns and operators by the names of the workspace, and
    the tests left out (those of an operator the workspace excludes)."""

    def __init__(self, repository, cdr, config, mapper, groups):
        self.cdr, self.tests = cdr, reader.CdrTests(repository, cdr)
        self.index = reader.index(self.tests, INDEXED)
        names = self.index.names
        self.labels = {}
        if 'Campaign' in names:
            self.labels['Campaign'] = np.asarray([campaign_choice(v, cdr['stage'], config)[1] for v in names['Campaign']], dtype=object)
        if 'Operator' in names:
            self.labels['Operator'] = np.asarray([mapper.map('operator', v) for v in names['Operator']], dtype=object)
        self.kept = None
        if 'Operator' in names:
            excluded = {str(name).strip().casefold() for name in (*excluded_operators(groups), *out_of_scope_operators(groups, cdr['nr_mode']))
                        if str(name or '').strip()}
            left_out = [name for name in names['Operator'] if name.strip().casefold() in excluded]
            if left_out:
                self.kept = ~self.index.has('Operator', left_out)

    def valid(self, selection):
        """The tests within the dates and the radio limits of a selection."""
        mask = np.ones(self.index.size, dtype=bool) if self.kept is None else self.kept.copy()
        for key, threshold in [('NR_PCell_SINR_Avg', selection.sinr), ('TMA_AMF_Handovers', selection.handovers)]:
            if threshold is not None:
                mask &= self.index.limits.get(key, np.nan) >= threshold
        if selection.start:
            mask &= self.index.limits.get('date', np.datetime64('NaT', 'D')) >= np.datetime64(selection.start)
        if selection.end:
            mask &= self.index.limits.get('date', np.datetime64('NaT', 'D')) <= np.datetime64(selection.end)
        return mask


def filter_index(repository, fingerprint):
    global _index_key, _index_blocks
    key = (str(repository.db_path), fingerprint)
    with _index_lock:
        if _index_key == key:
            return _index_blocks
        config, mapper = load_campaign_map(repository), ValueMapper.from_repository(repository)
        groups = repository.list_operator_mapping_groups()
        blocks = reader.several(lambda cdr: Block(repository, cdr, config, mapper, groups), ready_cdrs(repository, ('data',)))
        _index_key, _index_blocks = key, tuple(blocks)
        return _index_blocks


def filter_choices(repository, selection, fingerprint, *, initial=False):
    """Match every other filter so a multi-select can always add another compatible value."""
    choices = {k: set() for k in DIMENSIONS}
    names = {}
    selected = {k: values for k, values in selection.filters.items() if values}
    for block in filter_index(repository, fingerprint):
        index, mode = block.index, block.cdr['nr_mode']
        if not index.size:
            continue
        valid = block.valid(selection)
        failures = {}
        misses = np.zeros(index.size, dtype=np.uint8)
        for field, values in selected.items():
            if field == 'NR Mode':
                failed = np.full(index.size, mode not in values)
            else:
                failed = ~index.has(field, values, block.labels.get(field)) if field in index.names else np.ones(index.size, dtype=bool)
            failures[field] = failed
            misses += failed
        eligible = valid & (misses == 0)
        if initial and 'Type_of_Test' in index.names and 'Test_Name' in index.names:
            kinds, tests = index.names['Type_of_Test'], index.names['Test_Name']
            kind, test = index.codes['Type_of_Test'].astype('int64'), index.codes['Test_Name'].astype('int64')
            both = (kind >= 0) & (test >= 0) & valid
            for pair in np.flatnonzero(np.bincount(kind[both] * len(tests) + test[both])) if both.any() else ():
                names.setdefault(kinds[pair // len(tests)], set()).add(tests[pair % len(tests)])
        for key in ('NR Mode', *index.names):
            mask = valid & (misses == failures[key]) if key in failures else eligible
            if key == 'NR Mode':
                if mask.any():
                    choices[key].add(mode)
                continue
            shown = block.labels.get(key, index.names[key])
            choices[key].update(value for value in shown[index.present(key, mask)] if value.strip())
    result = {k: sorted(values) for k, values in choices.items()}
    if initial:
        result['tests_by_type'] = {kind: sorted(values) for kind, values in names.items()}
    return result


# The fields of a test that are read as text only when they are shown, and those each gateway comparison needs.
SEGMENTS = [f'TMA_PCG_{prefix}{d}_TCP_Segments' for prefix in ('', 'RTX_') for d in ('DL', 'UL')]
NODES = ['TMA_PCG_ME', 'TMA_AMF_Node', 'TMA_SMF_Node']
GATEWAY = ['Test_Name', 'city', 'RAT', 'LTE_Carriers', 'NR_Carriers']
DESIGN = ['Test_Name', 'city', 'TMA_SMF_PGW_IP', 'Core_Route', 'TMA_SMF_APN', 'RAT', 'Vendor', 'Serving_eMOCN_Scenario']
EVERY_FIELD = [*INDEXED, *DETAIL]


def chosen_tests(block, s, campaign_choices):
    """The positions in a CDR of the tests of a selection, None when it has none."""
    index = block.index
    if not index.size or any(values and field != 'NR Mode' and field not in index.names for field, values in s.filters.items()):
        return None
    mask = block.valid(s.model_copy(update={'handovers': None}))
    for field, values in s.filters.items():
        if values and field != 'NR Mode':
            mask &= index.has(field, values)
    if campaign_choices and 'Campaign' in index.names:
        mask &= index.has('Campaign', campaign_choices, block.labels['Campaign'])
    return np.flatnonzero(mask) if mask.any() else None


def fields_of(block, positions, fields, numeric=None):
    """Some fields of the tests at ``positions`` of a CDR, as a frame."""
    index, numeric = block.index, [*KPI, *SEGMENTS] if numeric is None else numeric
    everything = len(positions) == index.size
    # (The text of a filter field is already in the index.)
    known = {field for field in fields if field in index.names and block.tests.types.get(block.tests.resolve(field)) == 'VARCHAR'}
    values = block.tests.read([field for field in fields if field not in known], numeric,
                              None if everything else np.asarray(index.rowids[positions]), None if everything else positions)
    for field in known:
        codes = index.codes[field] if everything else index.codes[field][positions]
        values[field] = np.append(index.names[field], None)[codes]
    return pd.DataFrame({field: values[field] for field in fields if field in values}, index=range(len(positions)))


def selected_tests(repository, cdrs, fields, campaigns, operators, numeric=()):
    """The tests of some CDRs (of any type) with the campaigns and operators of a selection, by the names of the workspace
    (every one without them): only their rows are read, with ``fields`` (those in ``numeric`` as numbers)."""
    config, mapper = load_campaign_map(repository), ValueMapper.from_repository(repository)
    groups, fields = repository.list_operator_mapping_groups(), list(fields)

    def read(cdr):
        block = Block(repository, cdr, config, mapper, groups)
        index = block.index
        mask = np.ones(index.size, dtype=bool) if block.kept is None else block.kept.copy()
        for field, values in (('Campaign', campaigns), ('Operator', operators)):
            if values:
                mask &= index.has(field, values, block.labels[field]) if field in index.names else False
        if not mask.any():
            return None
        positions = np.flatnonzero(mask)
        frame = fields_of(block, positions, fields, numeric)
        for field, labels in block.labels.items():
            if field in frame:
                frame[field] = np.append(labels, None)[index.codes[field][positions]]
        return frame.reindex(columns=fields).assign(CDR=cdr['file_name'], _stage=cdr['stage'] or 'final')

    frames = [frame for frame in reader.several(read, list(cdrs)) if frame is not None]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=[*fields, 'CDR', '_stage'])


def complete(repository, frame, kpis=False):
    """Every field of some tests of a frame of ``load``, in its order: those shown or downloaded one by one (with
    ``kpis`` read again, when the frame has only some)."""
    blocks = {block.cdr['id']: block for block in filter_index(repository, data_fingerprint(repository))}
    parts = []
    for dataset, rows_of in frame.groupby('_dataset', sort=False):
        order = rows_of.sort_values('_position')
        part = fields_of(blocks[dataset], order['_position'].to_numpy(dtype='int64'), [*EVERY_FIELD, *([*KPI, *SEGMENTS] if kpis else [])])
        parts.append(part.set_index(order.index))
    found = pd.concat(parts).reindex(index=frame.index) if parts else pd.DataFrame(index=frame.index)
    result = (measured(found) if kpis else found).reindex(columns=[*EVERY_FIELD, *KPI])
    # The calculated and labelled fields are those of the frame.
    for key in ('NR Mode', 'CDR', '_dataset', '_position', '_stage', *([] if kpis else KPI), 'Campaign', 'Operator'):
        result[key] = frame[key]
    return result


def measured(data):
    """The KPIs of some tests as numbers, with those calculated from others."""
    data = data.reindex(columns=list(dict.fromkeys([*data.columns, *KPI, *SEGMENTS])))
    for key in KPI:
        data[key] = pd.to_numeric(data[key], errors='coerce').replace([np.inf, -np.inf], np.nan)
    for d in ('DL', 'UL'):
        data[f'TMA_{d}_Segment_Ratio'] = segment_ratio(data, d)
    return data


def load(repository, selection, options=False, campaign_choices=(), extra=(), kpis=None):
    """The tests of a selection with their KPIs and the fields a dashboard needs (and the ``extra`` ones): see complete for
    the others. Only some ``kpis`` are read when the tests themselves are what is asked for."""
    s = selection
    if (s.view not in VIEWS or s.split not in DIMENSIONS or set(s.filters) - DIMENSIONS.keys()
            or s.population not in ('All', *SOURCES, 'TMA & ETNA', 'Common')
            or s.report not in (CURRENT, FULL, *REPORTS) or (s.start and s.end and s.start > s.end)):
        raise HTTPException(422, 'Invalid dashboard selection or date range.')
    fingerprint = data_fingerprint(repository)
    if options:
        return filter_choices(repository, s, fingerprint, initial=True)
    fields = list(dict.fromkeys(['Campaign', 'Operator', *([] if s.split == 'NR Mode' else [s.split]), *NODES, *extra, *(KPI if kpis is None else kpis), *SEGMENTS,
                                 *(['TMA_AMF_Handovers'] if s.handovers is not None else []),
                                 *(['JOIN_ID'] if s.search else []), *(['Test_Start_Time'] if s.order == 'recent' else [])]))
    modes = s.filters.get('NR Mode')
    chosen = [(block, positions) for block in filter_index(repository, fingerprint)
              if (not modes or block.cdr['nr_mode'] in modes) and (positions := chosen_tests(block, s, campaign_choices)) is not None]

    def read(item):
        block, positions = item
        frame = fields_of(block, positions, fields)
        return frame.assign(**{'NR Mode': block.cdr['nr_mode'], 'CDR': block.cdr['file_name'], '_dataset': block.cdr['id'],
                               '_stage': block.cdr['stage'] or 'final', '_position': positions})

    frames = [frame.dropna(axis=1, how='all') for frame in reader.several(read, chosen)]
    data = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    frames.clear()
    data = data.reindex(columns=[*fields, 'NR Mode', 'CDR', '_dataset', '_stage', '_position'])
    data = measured(data)
    if s.handovers is not None:
        data = data.loc[data.TMA_AMF_Handovers >= s.handovers]
    coverage = {key: int(data[key].notna().sum()) for key in KPI}
    masks = {origin: data[metrics(origin)].notna().any(axis=1) for origin in SOURCES}
    masks['TMA'] |= available(data.TMA_PCG_ME) | available(data.TMA_AMF_Node) | available(data.TMA_SMF_Node)
    counts = {'CDR': len(data), **{k: int(v.sum()) for k, v in masks.items()}, 'PCG': int(available(data.TMA_PCG_ME).sum())}
    if s.population == 'Common':
        keys = {k for chart in VIEWS[s.view] for k in axes(chart) if coverage[k]}
        data = data.dropna(subset=list(keys))
    elif s.population != 'All':
        for origin in s.population.split(' & '):
            data = data.loc[masks[origin].loc[data.index]]
    if s.search:
        data = data.loc[data.JOIN_ID.astype('string').str.contains(s.search, case=False, regex=False, na=False)]
    if s.view == 'Test Explorer' and s.order != 'source':
        field = {'slow': RATE, 'fast': RATE, 'long': TIME, 'recent': 'Test_Start_Time'}[s.order]
        key = (lambda values: pd.to_datetime(values, errors='coerce')) if s.order == 'recent' else None
        data = data.sort_values(field, ascending=s.order == 'slow', kind='stable', key=key)
    return data.reset_index(drop=True), counts, coverage


def designer_inputs(field):
    if field in ('TMA_DL_Segment_Ratio', 'TMA_UL_Segment_Ratio'):
        d = field.split('_')[1]
        return [f'TMA_PCG_{d}_TCP_Segments', f'TMA_PCG_RTX_{d}_TCP_Segments']
    if field.startswith('E2E_Has_') and field[8:] in SOURCES:
        return metrics(field[8:]) + (['TMA_PCG_ME', 'TMA_AMF_Node', 'TMA_SMF_Node'] if field[8:] == 'TMA' else [])
    return []


def designer_value(frame, field):
    inputs = designer_inputs(field)
    if not inputs:
        return None
    if field.startswith('E2E_Has_'):
        present = pd.Series(False, index=frame.index)
        for key in inputs:
            if key in frame:
                present |= available(frame[key])
            elif designer_inputs(key):
                present |= designer_value(frame, key).notna()
        return present.astype(int)
    return segment_ratio(frame.reindex(columns=inputs), field.split('_')[1])


def segment_ratio(frame, direction):
    total = pd.to_numeric(frame[f'TMA_PCG_{direction}_TCP_Segments'], errors='coerce')
    retransmitted = pd.to_numeric(frame[f'TMA_PCG_RTX_{direction}_TCP_Segments'], errors='coerce')
    return (100 * retransmitted / total.where(total > 0)).replace([np.inf, -np.inf], np.nan)


def rows(data):
    return json.loads(data[['CDR', *DETAIL, *DIMENSIONS, *KPI]].dropna(axis=1, how='all').to_json(orient='records'))


def scale_cdf(chart, limit):
    """Apply the Designer viewport before sampling, retaining the original denominator."""
    from src.modules.cdr_analysis.cdr_reporting import _cdf_terminal_x_maximum, _cdf_visible_points

    curves = [line.pop('_values') for line in chart['series']]
    low = min(values[0] for values in curves)
    observed = max(values[-1] for values in curves)
    high = _cdf_terminal_x_maximum(curves, low, observed)
    if high <= low:
        high = low + 1
    chart['domain'] = [low, high]
    chart['trimmed'] = high < observed
    for line, values in zip(chart['series'], curves, strict=True):
        points = _cdf_visible_points(values, low, high)
        line['sampled'] = len(points) > limit
        if line['sampled']:
            points = [points[i] for i in np.linspace(0, len(points) - 1, limit, dtype=int)]
        line['points'] = points


def catalogue(data):
    result = []
    for key, name in KPI.items():
        direction = 'Higher' if any(word in key for word in ('Throughput', 'Data_Rate', 'SINR', 'RSRP', 'Success', 'Availability')) else (
            'Context' if any(word in key for word in ('Flight_Size', 'Window', 'Handovers', 'Creations')) else 'Lower')
        formula = key
        if key in ('TMA_DL_Segment_Ratio', 'TMA_UL_Segment_Ratio'):
            side = key.split('_')[1]
            formula = f'100 × TMA_PCG_RTX_{side}_TCP_Segments / TMA_PCG_{side}_TCP_Segments (total > 0)'
        result.append([name, source(key), direction, formula, int(data[key].count())])
    return result


def gateway_summary(data, selected):
    """Compare identified gateways only. Keep the operator and test separate in every stratum."""
    keys = ['Operator', 'Test_Name', 'TMA_PCG_ME']
    frame = data.loc[available(data.Operator) & available(data.TMA_PCG_ME)].copy(deep=False)
    if selected:
        frame = frame.loc[frame.Operator.isin(frame.loc[frame.TMA_PCG_ME.isin(selected), 'Operator'])].copy()
    if frame.empty:
        return {}
    signal = frame.NR_PCell_SINR_Avg
    frame['strong'] = frame[RATE].where(signal > 20)
    frame['rtt'] = frame.TMA_PCG_TCP_IRTT_User.where(signal > 20)
    frame['band'] = np.floor(signal / 5) * 5

    def summary(block, fields):
        grouped = block.groupby(fields, observed=True, dropna=False)
        stats = grouped.agg(tests=(RATE, 'size'), rates=(RATE, 'count'), mbps=(RATE, 'median'),
                            good=('strong', 'count'), good_mbps=('strong', 'median'),
                            delays=('rtt', 'count'), good_rtt=('rtt', 'median')).reset_index()
        return json.loads(stats.round(3).to_json(orient='values'))

    result = {'gateways': summary(frame, keys), 'cities': summary(frame, [*keys, 'city'])}
    if selected:
        frame['cohort'] = np.where(frame.TMA_PCG_ME.isin(selected), 'Selected', 'Other PCGs')
        result['peers'] = summary(frame, [*keys[:2], 'cohort'])
    else:
        frame['cohort'] = frame.TMA_PCG_ME
    strata = [*keys[:2], 'Campaign', 'city', 'RAT', 'NR Mode', 'band', 'LTE_Carriers', 'NR_Carriers']
    matched = frame.dropna(subset=['band', RATE, 'city', 'RAT', 'Campaign', 'NR Mode'])
    matched = matched.loc[available(matched.city) & available(matched.RAT)]
    if matched.empty:
        result['matched'] = []
        return result
    comparable = matched.groupby(strata, observed=True, dropna=False).cohort.transform('nunique') > 1
    result['matched'] = summary(matched.loc[comparable], [*strata, 'cohort'])
    return result


def dashboard(data, s, counts, coverage, campaign_order=None, shown=lambda frame: frame):
    charts = []
    if data[s.split].nunique(dropna=False) > 60 and VIEWS[s.view]:
        raise HTTPException(422, 'More than 60 series. Narrow the selection or change the comparison.')
    measures = {key for chart in VIEWS[s.view] for key in axes(chart) if coverage[key]}
    labels = data[s.split].astype('string').replace('', pd.NA).fillna('Unmatched')
    if s.by_operator and s.split != 'Operator':
        labels = data.Operator.astype('string').fillna('Unmatched') + ' · ' + labels
        if labels.nunique() > 60:
            raise HTTPException(422, 'More than 60 series. Narrow the selection or turn off operator grouping.')
    groups = list(data[list(measures)].groupby(labels, observed=True)) if measures else []
    # Keep identity separate from display labels, which may themselves contain separators.
    identities = {}
    for label, group in groups:
        operators = (data.loc[group.index, 'Operator'].astype('string').fillna('Unmatched').unique()
                     if s.by_operator or s.split in ('Campaign', 'Operator') else [])
        operator = str(operators[0]) if len(operators) == 1 else ''
        campaign = str(data.at[group.index[0], 'Campaign']) if s.split == 'Campaign' else ''
        identities[label] = (operator, campaign)
    scatter_groups = None
    for index, chart in enumerate(VIEWS[s.view]):
        keys = axes(chart)
        item = {'index': index, 'keys': keys, 'kind': chart_kind(s.view, keys), 'series': []}
        charts.append(item)
        if any(not coverage[key] for key in keys):
            continue
        if len(keys) == 2 and scatter_groups is None:
            operators = data.Operator.astype('string').replace('', pd.NA).fillna('Unmatched')
            grouped = data[list(measures)].groupby([operators, labels], observed=True)
            if grouped.ngroups > 60:
                raise HTTPException(422, 'More than 60 scatter series. Select fewer operators or groups.')
            scatter_groups = list(grouped)
        active = scatter_groups if len(keys) == 2 else groups
        budget = max(100, 8000 // max(len(active), 1))
        for label, group in active:
            if len(keys) == 2:
                operator, label = label
                if s.split != 'Operator' and not s.by_operator:
                    label = f'{operator} · {label}'
            values = group[keys].dropna()
            if values.empty:
                continue
            series = {'label': str(label) if pd.notna(label) and str(label) else 'Unmatched', 'n': len(values)}
            if len(keys) == 1:
                series['operator'], series['campaign'] = identities[label]
                series['period'] = (campaign_order or {}).get(series['campaign'], -1)
                x = values.iloc[:, 0]
                if item['kind'] == 'cdf':
                    series['_values'] = x.sort_values().tolist()
                if keys[0] == 'NR_PCell_SINR_Avg':
                    series['above20'] = round(float((x > 20).mean()) * 100, 2)
                series['percentiles'] = x.quantile(np.array(PERCENTILES) / 100).round(5).tolist()
            else:
                series['operator'] = str(operator)
                ranks = values.rank()
                rho = ranks.iloc[:, 0].corr(ranks.iloc[:, 1]) if (ranks.nunique() > 1).all() else None
                series['rho'] = round(rho, 3) if rho is not None and math.isfinite(rho) else None
                limit = min(1000, budget)
                sample = values.sample(limit, random_state=0) if len(values) > limit else values
                series['points'] = [[x, y, int(i)] for i, x, y in sample.itertuples(name=None)]
            item['series'].append(series)
        if item['kind'] == 'cdf' and item['series']:
            scale_cdf(item, min(500, budget))
        if s.split == 'Campaign' and item['kind'] == 'cdf':
            families = {}
            for line in item['series']:
                family = line['operator'] if s.by_operator else ''
                families.setdefault(family, []).append(line)
            for lines in families.values():
                lines.sort(key=lambda line: (campaign_order or {}).get(line['campaign'], -1), reverse=True)
                for rank, line in enumerate(lines):
                    line['width'] = 1 if rank and len(lines) == 2 else max(1, 4 - rank)
    tma_count = int(data[metrics('TMA')].notna().any(axis=1).sum()) if s.view == 'Core Network' else None
    owners = {key: view for view, items in VIEWS.items() for key in items if isinstance(key, str)
              and chart_kind(view, [key]) == 'cdf'}
    return dict(reference={key: owners.get(key) for key in OVERVIEW}, catalogue=catalogue(data) if s.view != 'Test Explorer' else [],
                operators=int(data.Operator.nunique()), charts=charts, split=s.split, count=len(data), tma_count=tma_count, counts=counts, coverage=coverage, page=s.page,
                rows=rows(shown(data.iloc[s.page * 50:s.page * 50 + 50])) if s.view == 'Test Explorer' else [])


def csv_response(data):
    export = data[['CDR', *DETAIL, *DIMENSIONS, *KPI]].copy()
    for key in export.select_dtypes(exclude='number'):
        unsafe = export[key].astype('string').str.match(r'^\s*[=+@-]', na=False)
        if unsafe.any():
            export.loc[unsafe, key] = "'" + export.loc[unsafe, key].astype(str)
    return Response(export.to_csv(index=False).encode('utf-8-sig'), media_type='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="E2E-tests.csv"'})


def core_split(data):
    for field in ('TMA_PCG_ME', 'TMA_SMF_PGW_IP', 'TMA_SMF_Node', 'TMA_AMF_Node'):
        if available(data[field]).any() and data[field].nunique() <= 60:
            return field
    return 'Operator'


def design(data, s, coverage, sections=None):
    """Expand the selected tests and cities into ordinary editable Designer slides."""
    from src.modules.cdr_analysis.cdr_reporting import CatalogEntry, cover_catalog_entries
    from src.modules.ppt_designer.design_slides import BLANK_PPT_TEMPLATE, slides_from_entries
    from src.modules.core.runtime_config import ignore_event_time_filtering

    if (s.start or s.end) and ignore_event_time_filtering():
        raise HTTPException(422, 'Date filtering is disabled in Designer. Clear the dates before export.')
    if data.empty:
        raise HTTPException(422, 'No tests to export.')
    if s.search:
        raise HTTPException(422, 'Clear the JOIN_ID search before export.')
    entries = cover_catalog_entries(s.name)
    clauses = []
    if s.sinr is not None:
        clauses.append(f'NR_PCell_SINR_Avg >= {s.sinr}')
    if s.handovers is not None:
        clauses.append(f'TMA_AMF_Handovers >= {s.handovers}')
    if s.population == 'Common':
        required = sorted({k for chart in VIEWS[s.view] for k in axes(chart) if coverage[k]})
        clauses.extend(f'{key} != (blank)' for key in required)
    elif s.population != 'All':
        clauses.extend(f'E2E_Has_{key} = 1' for key in s.population.split(' & '))

    def condition(key, value):
        if any(c in str(value) for c in ';\r\n') or not str(value).strip():
            raise HTTPException(422, 'The city or test cannot be represented in a Designer filter.')
        return f'{key} = {value}'

    number = 1

    def append(block, title, comparison, charts, extra, single_operator=False, by_operator=False):
        nonlocal number
        if not single_operator:
            scatter = [chart for chart in charts if len(axes(chart)) == 2]
            if scatter:
                for operator, subset in block.groupby('Operator', observed=True, dropna=False):
                    name = str(operator) if pd.notna(operator) and str(operator) else '(blank)'
                    append(subset, f'{title} · {name}', comparison, scatter,
                           [*extra, condition('Operator', name)], single_operator=True, by_operator=by_operator)
                charts = [chart for chart in charts if len(axes(chart)) == 1]
                if not charts:
                    return
        paired = (by_operator or s.report != CURRENT) and comparison != 'Operator'
        legend = 'Operator, ' + comparison if paired else comparison
        group = 'Operator' if paired else comparison
        period = comparison if paired else ''
        if not available(block[comparison]).any():
            return
        if comparison.startswith('TMA_') and s.report != CURRENT:
            block = block.loc[available(block[comparison])]
            extra = [*extra, comparison + ' != (blank)']
        selected = [chart for chart in charts if block[axes(chart)].notna().all(axis=1).any()]
        for start in range(0, len(selected), 8):
            number += 1
            if number > 500:
                raise HTTPException(422, 'More than 500 slides. Select fewer cities or tests.')
            page = selected[start:start + 8]
            height = 2 if len(page) > 3 else 1
            layout = grid_layout_name(height, math.ceil(len(page) / height), 'down')
            for chart in page:
                keys = axes(chart)
                label = ' vs '.join(KPI[k] for k in reversed(keys))
                entries.append(CatalogEntry(number, title, DIMENSIONS[comparison], layout, label, 'CDR-Data',
                                            ' vs '.join(reversed(keys)), 'Scatter' if len(keys) > 1 else 'CDF Line',
                                            legend, '; '.join(clauses + extra), group, period, 'bottom'))

    if s.report == CURRENT:
        views = [s.view] if s.dashboards is None else list(dict.fromkeys(s.dashboards))
        if not views or any(not VIEWS.get(view) for view in views):
            raise HTTPException(422, 'Select one or more chart dashboards.')
        for view in views:
            active = view == s.view
            comparison = s.split if active else (
                'Campaign' if view == 'Campaign Comparison' else core_split(data) if view == 'Core Network' else 'Operator')
            charts = [chart for i, chart in enumerate(VIEWS[view]) if not active or s.charts is None or i in s.charts]
            if not available(data[comparison]).any():
                comparison = 'Operator'
            start = len(entries)
            append(data, view, comparison, charts, [], by_operator=s.by_operator if active else view == 'Campaign Comparison')
            if sections is not None:
                sections.append(dict(view=view, charts=len(entries) - start, comparison=DIMENSIONS[comparison]))
    else:
        reports = list(REPORTS) if s.report == FULL else [s.report]
        for test, tests in data.groupby('Test_Name', observed=True):
            test_filter = [condition('Test_Name', test)]
            if 'Executive Summary' in reports:
                append(tests, f'{test} · All selected cities', *REPORTS['Executive Summary'][0], test_filter)
            for city, block in tests.groupby('city', observed=True):
                if not str(city).strip():
                    continue
                extra = test_filter + [condition('city', city)]
                for report in reports:
                    if report != 'Executive Summary':
                        for split, charts in REPORTS[report]:
                            append(block, f'{city} · {test} · {report} · {DIMENSIONS[split]}', split, charts, extra)
    if number == 1:
        raise HTTPException(422, 'No charts with measurements for this report and selection.')
    filters = {k: v for k, v in s.filters.items() if v and k != 'NR Mode'}
    modes = s.filters.get('NR Mode') or []
    return dict(name=s.name, template=BLANK_PPT_TEMPLATE, own_slides=slides_from_entries(entries),
                nr_mode=modes[0] if len(modes) == 1 else 'NSA+SA', auto_cdrs=True,
                filters=filters, custom_fields=[k for k in filters if k not in ('Campaign', 'Operator')],
                date_from=s.start or 'Oldest', date_to=s.end or 'Newest')


def inspect_test(repository, data, index):
    from src.modules.e2e_analysis import e2e_analysis as e2e
    row = rows(complete(repository, data.iloc[[index]], kpis=True))[0]
    key = str(row.get('JOIN_ID') or '').strip()
    if not key:
        return row
    columns = e2e._so_columns(repository)
    if columns:
        dl = {tech: e2e._carrier_columns(columns, tech, 'NetPDSCHThroughputKbps') for tech in ('LTE', 'NR')}
        ul = {tech: e2e._carrier_columns(columns, tech, 'NetPUSCHThroughputKbps') for tech in ('LTE', 'NR')}
        seconds = e2e._so_frame(repository, ['SO_Direction', 'SO_Time', 'SO_Latitude', 'SO_Longitude',
                                            'SO_LTE_RSRP_01', *dl['LTE'], *dl['NR'], *ul['LTE'], *ul['NR']], key)
        if not seconds.empty:
            seconds['__key'] = key.lower()
            for field in ('Operator', 'Campaign'):
                seconds[field] = row.get(field)
            row['radio'] = e2e.test_detail(seconds, key, dl, ul)
    datasets = e2e.tma_logs.ready_datasets(repository)
    if datasets:
        for cdr in e2e.ready_cdrs(repository, ('data',)):
            if cdr['id'] != data.iloc[index]['_dataset']:
                continue
            fields = (*e2e.TEST_FIELDS, 'Test_Start_Time', 'Test_End_Time', 'IMSI', 'Cell_ID')
            tests = cdr_fields(repository, cdr, fields, filters={'JOIN_ID': [key]})
            tests = tests.loc[tests.JOIN_ID.astype(str) == key]
            if len(tests) == 1:
                row['core'] = e2e.tma_test_detail(datasets, tests, key)
    return row


def install(core, dependency):
    def bound():
        return core.Repository(Path(core.repository.db_path), core.repository.global_db_path)

    @core.app.get('/api/e2e-analysis/options')
    def options(user=Depends(dependency)):
        repository = bound()
        choices = kept_view(repository, 'performance-options-v2', None, lambda: load(repository, Selection(), True))
        labels = kept_view(repository, 'options', None, lambda: selection_options(repository))
        choices.update(Campaign=labels['campaigns'], Operator=labels['operators'])
        return choices

    @core.app.get('/api/e2e-analysis/exports/{job_id}')
    def export_status(job_id: int, download: bool = False, user=Depends(dependency)):
        repository = bound()
        jobs = core.design_reporting
        row = jobs.job(repository, job_id)
        if (row is None or row['created_by'] != user.username
                or not str(row['design_id']).startswith(jobs.e2e_prefix)):
            raise HTTPException(404, 'E2E export not found.')
        if not download:
            result = dict(status=row['status'], progress=row['progress'], error=row['last_error'])
            if row['status'] == 'ready':
                manifest = Path(row['output_path']).parent / 'design-charts' / 'manifest.json'
                if manifest.is_file():
                    charts = json.loads(manifest.read_text(encoding='utf-8'))['charts']
                    result['missing'] = [item['title'] for item in charts if item.get('empty') or item.get('error')]
                    result['rendered'] = len(charts) - len(result['missing'])
            return result
        path = Path(row['output_path'])
        if row['status'] != 'ready' or not path.is_file():
            raise HTTPException(404, 'PowerPoint is not available.')
        repository.try_add_log(user.username, 'e2e_download', json.dumps({'job_id': job_id, 'file': path.name}))
        return FileResponse(path, filename=path.name,
                            media_type='application/vnd.openxmlformats-officedocument.presentationml.presentation')

    def performance(action, selection, user):
        repository = bound()
        repository.try_add_log(user.username, 'e2e_' + action, selection.model_dump_json())
        if action in ('chart', 'expand', 'series'):
            return {'ok': True}
        fingerprint = data_fingerprint(repository)
        if selection.fingerprint and selection.fingerprint != fingerprint:
            raise HTTPException(409, 'Workspace data changed. Apply the filters again.')
        labels = kept_view(repository, 'options', None, lambda: selection_options(repository), fingerprint)
        filters = dict(selection.filters)
        campaigns = resolved_campaigns(labels, filters.get('Campaign', []), filters.get('NR Mode'))
        if action == 'facets':
            if filters.keys() - DIMENSIONS.keys():
                raise HTTPException(422, 'Invalid dashboard filter.')
            filters['Campaign'] = campaigns
            filters['Operator'] = mapped_selection(labels, 'Operator', filters.get('Operator', []))
            query = selection.model_copy(update={'filters': filters})
            key = query.model_dump(mode='json', include={'filters', 'start', 'end', 'sinr', 'handovers'})
            return kept_view(repository, 'filter-choices', key, lambda: filter_choices(repository, query, fingerprint), fingerprint)
        if selection.by_operator and selection.split == 'Operator':
            selection = selection.model_copy(update={'by_operator': False})
        filters['Campaign'] = campaigns
        for field, groups in labels['aliases'].items():
            values = mapped_selection(labels, field, filters.get(field, []))
            if values:
                filters[field] = [raw for label in values for raw in groups.get(label, [label])]
        selection = selection.model_copy(update={'filters': filters})
        def calculate():
            extra = {'preview': DESIGN, 'export': DESIGN}.get(action, GATEWAY + ['TMA_SMF_PGW_IP'] if selection.view in (
                'Core Network', 'Radio & Core Correlation') else [])
            # One test, or those of a chart: only the measures that tell which they are.
            kpis = None
            if action in ('samples', 'detail') and selection.population == 'All':
                chart = selection.sample_chart
                kpis = [*(axes(VIEWS[selection.view][chart]) if chart is not None and chart < len(VIEWS[selection.view]) else []),
                        *({'slow': [RATE], 'fast': [RATE], 'long': [TIME]}.get(selection.order, []) if selection.view == 'Test Explorer' else [])]
            data, counts, coverage = load(repository, selection, campaign_choices=campaigns, extra=extra, kpis=kpis)
            if action == 'samples' or selection.sample_chart is not None:
                index = selection.sample_chart
                if action not in ('samples', 'detail', 'csv') or index is None or index >= len(VIEWS[selection.view]):
                    raise HTTPException(422, 'Invalid sample chart.')
                data = data.dropna(subset=axes(VIEWS[selection.view][index]))
                if action == 'samples':
                    start = 50 * selection.page
                    return dict(count=len(data), rows=rows(mapped_fields(repository, complete(repository, data.iloc[start:start + 50], kpis=True))))
            result = respond(data, counts, coverage, selection)
            if action == 'view' and selection.view in ('Core Network', 'Radio & Core Correlation'):
                selected = selection.filters.get('TMA_PCG_ME', [])
                if selected and len(data):
                    peers = selection.model_copy(update={'filters': {**selection.filters, 'TMA_PCG_ME': []}})
                    data, _, _ = load(repository, peers, campaign_choices=campaigns, extra=extra)
                result['pcg'] = gateway_summary(mapped_fields(repository, data), selected)
            return result

        def respond(data, counts, coverage, selection):
            if selection.view == 'Core Network' and selection.split == 'TMA_PCG_ME' and not available(data.TMA_PCG_ME).any():
                # Never present a single Unmatched series as a comparison of gateways.
                fallback = core_split(data)
                selection = selection.model_copy(update={'split': fallback})
            if action == 'csv':
                return csv_response(complete(repository, data))
            if action in ('preview', 'export'):
                sections = []
                definition = design(data, selection, coverage, sections)
                if action == 'preview':
                    return {'sections': sections, 'slides': [{'title': slide['title'], 'charts': len(slide['elements']),
                                                             'titles': [element.get('chart_title', '') for element in slide['elements']]}
                                       for slide in definition['own_slides']['slides']]}
                job_id = core.design_reporting.queue_e2e(user, definition)
                return JSONResponse({'job_id': job_id}, status_code=202)
            data = mapped_fields(repository, data).reset_index(drop=True)
            if action == 'detail':
                if selection.page >= len(data):
                    raise HTTPException(404, 'Test unavailable. Refresh the dashboard.')
                return inspect_test(repository, data, selection.page)
            order = {}
            if selection.split == 'Campaign':
                config = load_campaign_map(repository)
                aliases = labels['aliases']['Campaign']
                ordered = sorted(aliases, key=lambda name: max(campaign_sort_key(raw, config) for raw in aliases[name]))
                order = {name: index for index, name in enumerate(ordered)}
            return dict(dashboard(data, selection, counts, coverage, order, lambda frame: complete(repository, frame)), fingerprint=fingerprint)

        if action == 'view' and selection.view != 'Test Explorer' and not selection.search:
            key = [selection.model_dump(mode='json', exclude={'fingerprint', 'charts', 'name', 'report'}), campaigns]
            return kept_view(repository, 'dashboard', key, calculate, fingerprint)
        return calculate()

    def route(action):
        def run(selection: Selection, user=Depends(dependency)):
            return performance(action, selection, user)
        return run

    # (An address each: the alarms of the response times tell a calculation from a click, request_metrics.category.)
    for action in ('view', 'facets', 'csv', 'preview', 'export', 'detail', 'samples', 'chart', 'expand', 'series'):
        core.app.post(f'/api/e2e-analysis/performance/{action}', name=f'e2e_performance_{action}')(route(action))
