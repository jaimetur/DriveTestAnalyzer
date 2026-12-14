"""GAP by core node: the tests of an operator scored apart by the node of its core network that served them.

The CDR tests of the SIMs of a core network with TMA Logs (Vodafone) have, as TMA fields, the PCG node of their session
report (``TMA_PCG_ME``), the MME or AMF of their mobility (``TMA_AMF_Node``) and the SMF or PGW of their sessions
(``TMA_SMF_Node``; see tma_logs). For each of those sources and campaign, the tests of each node are scored on their own
with the methodology of the Saved Scoring, against the reference operator, and against the operator as a whole:

- **Its score:** the points of the node in the categories its tests are in, over their maximum.
- **Its GAP to the reference:** those points minus the reference's in the same categories (and environment).
- **Where it loses points:** its KPIs, the furthest below the operator first, with the GAP of each to the reference.
- **Its signalling:** the share of failed AMF and SMF events of its tests (handovers, service requests, sessions…)
  against the other nodes, and their most frequent failures.
- **Flags:** a node clearly below the operator, a KPI far below the operator, or signalling failing far more than in
  the other nodes is flagged with the reason, so a problem of a node is seen at once.

Each node is scored with every other operator's tests beside it (its rows repeated for each node), as the national
scoring is: the KPIs whose top score follows the best operator (Dynamic Ultra) give each node the same top as the
operator has.
"""
from __future__ import annotations

import inspect
import json
from contextvars import ContextVar
from typing import Any, Callable, Iterable

import pandas as pd

from src.modules.scoring.scoring import SPREAD_VALUE

KEY = 'core_nodes'
# 2: each node scored on the KPIs it measured (ticket #244); a result of another version is calculated again.
VERSION = 6
PCG_REASON = 'TMA_PCG_Unmatched_Reason'
# The sources of TMA whose node splits the tests: key, CDR field and label.
SOURCES = (
    ('PCG', 'TMA_PCG_ME', 'PCG / User Plane'),
    ('AMF', 'TMA_AMF_Node', 'AMF / Mobility'),
    ('SMF', 'TMA_SMF_Node', 'SMF / Session Management'),
)
# The engine level that carries the node (its groups are compared with the same level of the reference).
LEVEL = 'Vendor'
ALL = 'All'
NOT_IDENTIFIED = 'Not identified'
# A node with fewer tests (of the operator, in the campaign) is not scored on its own.
MIN_TESTS = 30
# An operator is a core operator of a source when at least this share of its rows has a node.
MIN_COVERAGE = 0.05
# The KPIs listed per node, and the flags.
KPIS_LISTED = 10
SCORE_FLAG_POINTS = 2.0
KPI_FLAG_POINTS = 15.0
KPI_FLAG_SAMPLES = 30
SIGNALLING_FLAG_RATIO = 1.5
SIGNALLING_FLAG_POINTS = 0.5
SIGNALLING_FLAG_EVENTS = 30
# The signalling rates of a node: label, failed field, total field.
SIGNALLING = (
    ('AMF events failed', 'TMA_AMF_Failed_Events', 'TMA_AMF_Events'),
    ('Handovers failed', 'TMA_AMF_Failed_Handovers', 'TMA_AMF_Handovers'),
    ('Service requests failed', 'TMA_AMF_Failed_Service_Requests', 'TMA_AMF_Service_Requests'),
    ('SMF events failed', 'TMA_SMF_Failed_Events', 'TMA_SMF_Events'),
    ('Sessions created failed', 'TMA_SMF_Failed_Session_Creations', 'TMA_SMF_Session_Creations'),
    ('Session updates failed', 'TMA_SMF_Failed_Session_Updates', 'TMA_SMF_Session_Updates'),
    ('DL data notifications failed', 'TMA_SMF_Failed_DL_Data_Notifications', 'TMA_SMF_DL_Data_Notifications'),
)
FAILURE_FIELDS = ('TMA_AMF_Failures', 'TMA_SMF_Failures')

# The GAP by Core Node is an optional step of a scoring (off by default): its request, in the area summary of a Saved
# Scoring under KEY, holds its settings (the defaults when it is switched on). It is calculated in the background once
# the scoring is ready and is not part of the identity of the scoring (see scoring_area_summary.OPTIONAL_PAGES).
SETTINGS = {
    # The sources whose node splits the tests (keys of SOURCES).
    'sources': [key for key, _field, _label in SOURCES],
    'min_tests': MIN_TESTS,
    'score_flag_points': SCORE_FLAG_POINTS,
    'kpi_flag_points': KPI_FLAG_POINTS,
    'signalling_flag_ratio': SIGNALLING_FLAG_RATIO,
}
# The range of each number setting.
SETTING_LIMITS = {
    'min_tests': (1, 100000),
    'score_flag_points': (0.0, 100.0),
    'kpi_flag_points': (0.0, 100.0),
    'signalling_flag_ratio': (1.0, 100.0),
}


def normalize_request(raw: Any) -> dict[str, Any] | None:
    """The settings of the GAP by Core Node of a request (None when it is switched off): ``True`` or a dict of settings,
    each outside its range or missing taken from SETTINGS."""
    if raw is True:
        raw = {}
    if not isinstance(raw, dict) or raw.get('enabled') is False:
        return None
    known = [key for key, _field, _label in SOURCES]
    chosen = raw.get('sources')
    sources = ([key for key in known if key in {str(value).strip().upper() for value in chosen}]
               if isinstance(chosen, (list, tuple)) else list(SETTINGS['sources']))
    settings: dict[str, Any] = {'sources': sources or list(SETTINGS['sources'])}
    for name, (low, high) in SETTING_LIMITS.items():
        try:
            value = float(raw.get(name, SETTINGS[name]))
        except (TypeError, ValueError):
            value = float(SETTINGS[name])
        if value != value or not low <= value <= high:
            value = float(SETTINGS[name])
        settings[name] = int(value) if isinstance(SETTINGS[name], int) else round(value, 2)
    return settings


def fields() -> list[str]:
    """The CDR fields read for the GAP by core node."""
    return list(dict.fromkeys([*(field for _key, field, _label in SOURCES),
                               *(name for _label, failed, total in SIGNALLING for name in (failed, total)),
                               *FAILURE_FIELDS, PCG_REASON]))


# The text columns of the frames of one calculation (see build), each made once: (id of the frame, column) -> values.
_TEXTS: ContextVar[dict[tuple[int, str], pd.Series] | None] = ContextVar('core_node_texts', default=None)


def _frame_text(frame: pd.DataFrame, column: str) -> pd.Series:
    """The values of ``column`` of ``frame`` as text (see _text), made once per frame while build runs."""
    texts = _TEXTS.get()
    if texts is None:
        return _text(frame[column])
    key = (id(frame), column)
    found = texts.get(key)
    if found is None:
        found = texts[key] = _text(frame[column])
    return found


def _text(series: pd.Series) -> pd.Series:
    """The values as trimmed text, '' for empty ones (and 'nan'): worked out once per distinct value."""
    import numpy as np

    codes, uniques = pd.factorize(series, use_na_sentinel=True)
    texts = [str(value).strip() for value in uniques]
    texts = np.array([('' if text == 'nan' else text) for text in texts] + [''], dtype=object)
    return pd.Series(texts[codes], index=series.index, dtype=object)


def _column(frame: pd.DataFrame, name: str) -> str | None:
    wanted = name.casefold()
    return next((column for column in frame.columns if str(column).casefold() == wanted), None)


def has_nodes(frames: dict[str, pd.DataFrame]) -> bool:
    return any(_column(frame, field) is not None for frame in frames.values() for _key, field, _label in SOURCES)


def core_operators(frames: dict[str, pd.DataFrame], field: str) -> list[str]:
    """The operators with a node in ``field`` (the SIMs of the core network of TMA)."""
    counts: dict[str, list[int]] = {}
    for frame in frames.values():
        column, operator_column = _column(frame, field), _column(frame, 'Operator')
        if column is None or operator_column is None:
            continue
        operators = _frame_text(frame, operator_column)
        with_node = _frame_text(frame, column).ne('')
        for operator, group in with_node.groupby(operators):
            entry = counts.setdefault(str(operator), [0, 0])
            entry[0] += int(group.sum())
            entry[1] += int(len(group))
    return sorted(operator for operator, (nodes, rows) in counts.items() if operator and rows and nodes / rows >= MIN_COVERAGE)


def _campaigns_with_nodes(frames: dict[str, pd.DataFrame], field: str, operators: list[str]) -> list[str]:
    found: set[str] = set()
    for frame in frames.values():
        column, operator_column, campaign_column = _column(frame, field), _column(frame, 'Operator'), _column(frame, 'Campaign')
        if column is None or operator_column is None or campaign_column is None:
            continue
        mask = _frame_text(frame, column).ne('') & _frame_text(frame, operator_column).isin(operators)
        found.update(value for value in _frame_text(frame, campaign_column)[mask].unique() if value)
    return sorted(found)


def node_frames(frames: dict[str, pd.DataFrame], field: str, operator: str, campaigns: list[str],
                reference: str, spread: str | None = None,
                min_tests: int = MIN_TESTS) -> tuple[dict[str, pd.DataFrame], list[str], dict[str, int]]:
    """The rows scored for the nodes of ``operator`` in ``field``: its rows by node (``Not identified`` without one) and
    all of them as ``All``; the rows of every other operator repeated for each of them, so each node is scored beside
    them, or once with ``spread`` as their node when the engine gives their groups to every node (see
    scoring.calculate_scoring). Nodes with fewer than MIN_TESTS rows are left out. Returns the frames, the nodes and the
    rows of each."""
    wanted = {value.casefold() for value in campaigns}
    labelled: dict[str, tuple[pd.DataFrame, pd.DataFrame]] = {}
    sizes: dict[str, int] = {}
    for kind, frame in frames.items():
        if field == 'TMA_PCG_ME' and kind != 'data':
            continue
        column, operator_column, campaign_column = _column(frame, field), _column(frame, 'Operator'), _column(frame, 'Campaign')
        if column is None or operator_column is None or campaign_column is None:
            continue
        chosen = _frame_text(frame, campaign_column).str.casefold().isin(wanted).to_numpy(dtype=bool)
        own_mask = chosen & _frame_text(frame, operator_column).eq(operator).to_numpy(dtype=bool)
        own, others = frame[own_mask].copy(), frame[chosen & ~own_mask]
        nodes = _frame_text(frame, column)[own_mask].replace('', NOT_IDENTIFIED)
        own['__node'] = nodes.to_numpy()
        for node, count in nodes.value_counts().items():
            sizes[str(node)] = sizes.get(str(node), 0) + int(count)
        labelled[kind] = (own, others)
    kept = sorted(node for node, count in sizes.items() if count >= min_tests and node != NOT_IDENTIFIED)
    if sizes.get(NOT_IDENTIFIED, 0) >= min_tests:
        kept.append(NOT_IDENTIFIED)
    result: dict[str, pd.DataFrame] = {}
    for kind, (own, others) in labelled.items():
        parts = []
        for label in [*kept, ALL]:
            mine = own if label == ALL else own[own['__node'].eq(label).to_numpy(dtype=bool)]
            if mine.empty:
                continue
            parts.append(mine.drop(columns='__node').assign(**{LEVEL: label}))
            # (Every other operator beside each node; the reference is its operator as a whole when it is the operator.)
            if len(others) and not spread:
                parts.append(others.assign(**{LEVEL: label}))
        if parts and len(others) and spread:
            # (Once, given by the engine to each node: the same groups, calculated once.)
            parts.append(others.assign(**{LEVEL: spread}))
        if parts:
            result[kind] = pd.concat(parts, ignore_index=True)
    return result, kept, sizes


def _signalling(frames: dict[str, pd.DataFrame], field: str, operator: str, campaign: str) -> dict[str, dict[str, Any]]:
    """The failed and total AMF and SMF events of the tests of each node of ``operator`` in ``campaign``, and their most
    frequent failures."""
    totals: dict[str, dict[str, Any]] = {}
    for frame in frames.values():
        column, operator_column, campaign_column = _column(frame, field), _column(frame, 'Operator'), _column(frame, 'Campaign')
        if column is None or operator_column is None or campaign_column is None:
            continue
        mask = (_frame_text(frame, operator_column).eq(operator) & _frame_text(frame, campaign_column).eq(campaign)
                & _frame_text(frame, column).ne('')).to_numpy(dtype=bool)
        rows = frame[mask]
        if rows.empty:
            continue
        nodes = _frame_text(frame, column)[mask]
        for _label, failed, total in SIGNALLING:
            failed_column, total_column = _column(rows, failed), _column(rows, total)
            if failed_column is None or total_column is None:
                continue
            for node, values in pd.DataFrame({
                    'failed': pd.to_numeric(rows[failed_column], errors='coerce'),
                    'total': pd.to_numeric(rows[total_column], errors='coerce')}).groupby(nodes.to_numpy()):
                entry = totals.setdefault(str(node), {'counts': {}, 'failures': {}})
                counts = entry['counts'].setdefault(total, [0.0, 0.0])
                counts[0] += float(values['failed'].sum())
                counts[1] += float(values['total'].sum())
        for name in FAILURE_FIELDS:
            failure_column = _column(rows, name)
            if failure_column is None:
                continue
            for node, texts in _frame_text(frame, failure_column)[mask].groupby(nodes.to_numpy()):
                entry = totals.setdefault(str(node), {'counts': {}, 'failures': {}})
                for text in texts:
                    for failure in {item.strip() for item in text.split(' | ') if item.strip()}:
                        entry['failures'][failure] = entry['failures'].get(failure, 0) + 1
    return totals


TIME_COLUMNS = ('Event_Start_Time', 'Call_Start_Time', 'Test_Start_Time')


def _weeks(frames: dict[str, pd.DataFrame], field: str, operator: str, campaign: str, nodes: list[str]) -> list[dict[str, Any]]:
    """How the tests of ``operator`` in ``campaign`` are spread among its nodes week by week (Monday first), with the
    share of failed AMF and SMF events of each node in each week: when a node carried the tests and when it failed."""
    from src.modules.cdr.tma_logs import _end_times

    counts: dict[tuple[str, str], list[float]] = {}
    for frame in frames.values():
        column, operator_column, campaign_column = _column(frame, field), _column(frame, 'Operator'), _column(frame, 'Campaign')
        time_column = next((found for name in TIME_COLUMNS if (found := _column(frame, name)) is not None), None)
        if column is None or operator_column is None or campaign_column is None or time_column is None:
            continue
        mask = (_frame_text(frame, operator_column).eq(operator)
                & _frame_text(frame, campaign_column).eq(campaign)).to_numpy(dtype=bool)
        rows = frame[mask]
        if rows.empty:
            continue
        times = _end_times(rows[time_column])
        weeks = (times - pd.to_timedelta(times.dt.day_of_week, unit='D')).dt.strftime('%Y-%m-%d')
        node = _frame_text(frame, column)[mask].replace('', NOT_IDENTIFIED)
        node = node.where(node.isin(nodes), NOT_IDENTIFIED if NOT_IDENTIFIED in nodes else '')
        failed = pd.Series(0.0, index=rows.index)
        events = pd.Series(0.0, index=rows.index)
        for name in ('TMA_AMF_Failed_Events', 'TMA_SMF_Failed_Events'):
            if (found := _column(rows, name)) is not None:
                failed = failed + pd.to_numeric(rows[found], errors='coerce').fillna(0)
        for name in ('TMA_AMF_Events', 'TMA_SMF_Events'):
            if (found := _column(rows, name)) is not None:
                events = events + pd.to_numeric(rows[found], errors='coerce').fillna(0)
        table = pd.DataFrame({'week': weeks.to_numpy(), 'node': node.to_numpy(), 'failed': failed.to_numpy(),
                              'events': events.to_numpy()})
        table = table[table['week'].notna() & table['node'].ne('')]
        for (week, name), group in table.groupby(['week', 'node']):
            entry = counts.setdefault((str(week), str(name)), [0.0, 0.0, 0.0])
            entry[0] += len(group)
            entry[1] += float(group['failed'].sum())
            entry[2] += float(group['events'].sum())
    output = []
    for week in sorted({week for week, _node in counts}):
        total = sum(values[0] for (other, _node), values in counts.items() if other == week)
        output.append({'week': week, 'tests': int(total), 'nodes': {
            name: {'tests': int(values[0]), 'share': round(100 * values[0] / total, 1) if total else None,
                   'failed_rate': round(100 * values[1] / values[2], 2) if values[2] else None}
            for (other, name), values in counts.items() if other == week}})
    return output


def _signalling_rows(stats: dict[str, dict[str, Any]], node: str,
                     ratio: float = SIGNALLING_FLAG_RATIO) -> tuple[list[dict[str, Any]], list[str]]:
    """The signalling rates of a node against its other nodes, and the flags they raise."""
    rows, flags = [], []
    own = stats.get(node) or {'counts': {}}
    for label, _failed, total in SIGNALLING:
        failed_count, events = (own['counts'].get(total) or [0.0, 0.0])
        if not events:
            continue
        other_failed = sum((item['counts'].get(total) or [0.0, 0.0])[0] for key, item in stats.items() if key != node)
        other_events = sum((item['counts'].get(total) or [0.0, 0.0])[1] for key, item in stats.items() if key != node)
        rate = 100 * failed_count / events
        others = 100 * other_failed / other_events if other_events else None
        flagged = bool(others is not None and events >= SIGNALLING_FLAG_EVENTS and rate - others >= SIGNALLING_FLAG_POINTS
                       and rate >= others * ratio)
        rows.append({'label': label, 'failed': int(failed_count), 'events': int(events), 'rate': round(rate, 2),
                     'others': round(others, 2) if others is not None else None, 'flagged': flagged})
        if flagged:
            flags.append(f'{label} {rate:.1f}% vs {others:.1f}% in the other nodes')
    failures = sorted((own.get('failures') or {}).items(), key=lambda item: (-item[1], item[0]))[:5]
    if flags and failures:
        flags[-1] += f' (most: {failures[0][0]})'
    return rows, flags


def _by_key(rows: Iterable[dict[str, Any]], keys: tuple[str, ...]) -> dict[tuple, list[dict[str, Any]]]:
    grouped: dict[tuple, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(tuple(str(row.get(key) or '') for key in keys), []).append(row)
    return grouped


def _kpi_points(scoring: list[dict[str, Any]], campaign: str, who: str, level: str,
                environment: str) -> dict[str, dict[str, Any]]:
    """The points, maximum and samples of each KPI of ``who`` at ``level`` (a node, or All) in an environment (Combined:
    all of them together), counting only the KPIs with a value: one without a sample neither gives nor loses points."""
    found: dict[str, dict[str, Any]] = {}
    for row in scoring:
        if (str(row.get('campaign')) != campaign or str(row.get('operator')) != who or str(row.get('vendor')) != level
                or (environment != 'Combined' and str(row.get('environment')) != environment)):
            continue
        entry = found.setdefault(str(row['kpi_code']), {'kpi': row.get('kpi'), 'category': row.get('category'),
                                                        'points': 0.0, 'max': 0.0, 'samples': 0, 'by_env': {}})
        if row.get('value') is None:
            continue
        points = float(row.get('weighted_points') or 0)
        maximum = float(row.get('max_points') or 0)
        if maximum <= 0:
            continue
        entry['points'] += points
        entry['max'] += maximum
        part = entry['by_env'].setdefault(row.get('environment'), {'points': 0.0, 'max': 0.0})
        part['points'] += points
        part['max'] += maximum
        entry['samples'] += int(row.get('sample_count') or 0)
    return found


def _comparable(mine: dict, other: dict) -> dict:
    """Pair measurements before combining environments, using the node's point allocation for both."""
    result = {}
    for code, entry in mine.items():
        peer = other.get(code, {}).get('by_env', {})
        for environment, own in entry['by_env'].items():
            if environment not in peer:
                continue
            match = peer[environment]
            totals = result.setdefault(code, {'points': 0.0, 'max': 0.0, 'own': 0.0})
            totals['own'] += own['points']
            totals['max'] += own['max']
            totals['points'] += match['points'] / match['max'] * own['max']
    return result


def _measured_totals(entries: dict[str, dict[str, Any]], codes: Iterable[str]) -> tuple[float, float, set[str]]:
    """The points and maximum of the KPIs given that ``entries`` measured, and which they are."""
    measured = {code for code in codes if (entries.get(code) or {}).get('max')}
    return (sum(entries[code]['points'] for code in measured), sum(entries[code]['max'] for code in measured), measured)


def _kpis(mine: dict, whole: dict, theirs: dict, operator: str, node: str,
          flag_points: float = KPI_FLAG_POINTS) -> tuple[list[dict[str, Any]], list[str]]:
    """Use the same paired points for individual GAPs and the node totals."""
    rows, flags = [], []
    for code, entry in mine.items():
        if not entry['max']:
            continue
        score = 100 * entry['points'] / entry['max']
        operator_entry, reference_entry = whole.get(code) or {}, theirs.get(code) or {}
        operator_score = 100 * operator_entry['points'] / operator_entry['max'] if operator_entry.get('max') else None
        reference_score = 100 * reference_entry['points'] / reference_entry['max'] if reference_entry.get('max') else None
        row = {'code': code, 'kpi': entry['kpi'], 'category': entry['category'], 'samples': entry['samples'],
               'score': round(score, 1), 'operator_score': round(operator_score, 1) if operator_score is not None else None,
               'reference_score': round(reference_score, 1) if reference_score is not None else None,
               'max_points': entry['max'], 'points': entry['points'],
               'reference_max': reference_entry.get('max'), 'operator_max': operator_entry.get('max'),
               'raw_gap': reference_entry['own'] - reference_entry['points'] if reference_entry else None,
               'raw_gap_operator': operator_entry['own'] - operator_entry['points'] if operator_entry else None,
               'lost': round(entry['max'] - entry['points'], 2),
               'gap_operator': round(operator_entry['own'] - operator_entry['points'], 2) if operator_entry else None,
               'gap': round(reference_entry['own'] - reference_entry['points'], 2) if reference_entry.get('max') else None}
        row['flagged'] = bool(node != NOT_IDENTIFIED and operator_score is not None and entry['samples'] >= KPI_FLAG_SAMPLES
                              and operator_score - 100 * operator_entry['own'] / operator_entry['max'] >= flag_points)
        rows.append(row)
    rows.sort(key=lambda row: (row['operator_score'] is None,
                               row['score'] - row['operator_score'] if row['operator_score'] is not None else 0,
                               -row['lost'], row['code']))
    for row in rows:
        if row['flagged'] and len(flags) < 2:
            flags.append(f"{row['kpi']}: score {row['score']:.0f}% of its points vs {row['operator_score']:.0f}% in {operator}")
    return rows, flags


def _pcg_coverage(frames, operator, campaign, environments):
    """Count eligible tests before the node display threshold, using the scoring environment precedence."""
    from collections import Counter

    totals = {}
    for kind, frame in frames.items():
        if frame is None or frame.empty:
            continue

        def values(name):
            column = _column(frame, name)
            return _frame_text(frame, column) if column else pd.Series('', index=frame.index)

        own = values('Operator').eq(operator) & values('Campaign').str.casefold().eq(campaign.casefold())
        selected = pd.Series('', index=frame.index)
        for name, context in environments.items():
            filters = context['source_filters']
            mask = own & values('G_Level_1').eq(filters['G_Level_1'])
            if 'G_Level_2' in filters:
                mask &= values('G_Level_2').eq(filters['G_Level_2'])
            selected.loc[mask] = name
        for name in [*environments, 'Combined']:
            mask = selected.ne('') if name == 'Combined' else selected.eq(name)
            counts = totals.setdefault(name, Counter())
            if kind != 'data':
                counts['excluded'] += int(mask.sum())
                continue
            missing = mask & values('TMA_PCG_ME').eq('')
            counts['identified'] += int(mask.sum() - missing.sum())
            counts.update(values(PCG_REASON)[missing].replace('', 'Missing key, time or TMA data').value_counts().to_dict())
    return {name: {'identified': counts['identified'], 'not_applicable': counts['excluded'],
                   'reasons': {k: int(v) for k, v in counts.items() if k not in ('identified', 'excluded')}}
            for name, counts in totals.items()}


def _node_inventory(source, operator, campaign, sizes, settings, configuration):
    """Keep campaign counts even if no node passes the minimum or has a score in this environment."""
    key, field, label = source
    return {'campaign': campaign, 'source': key, 'label': label, 'field': field, 'operator': operator,
            'min_tests': int(settings['min_tests']), 'environments': {}, 'weeks': [],
            'methodology_max': (configuration or {}).get('scope', {}).get('total_max_points'),
            'node_tests': {name: int(count) for name, count in sorted(sizes.items()) if name != NOT_IDENTIFIED}}


def summarize(result: dict[str, Any], frames: dict[str, pd.DataFrame], source: tuple[str, str, str], operator: str,
              reference: str, campaign: str, nodes: list[str], *, scored_operator: str | None = None,
              scored_reference: str | None = None, scope=None, settings: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The nodes of ``operator`` in ``campaign`` of one source: per environment their tests, score, GAP to the reference
    and to the operator, KPIs, signalling and flags."""
    key, field, label = source
    settings = {**SETTINGS, **(settings or {})}
    totals = _by_key((row for row in result.get('totals') or [] if str(row.get('campaign')) == campaign
                      and str(row.get('category')) != 'Overall'), ('operator', 'vendor', 'environment'))
    scoring_rows = [row for row in result.get('scoring') or [] if str(row.get('campaign')) == campaign]
    tests: dict[tuple, int] = {}
    for row in result.get('test_counts') or []:
        if str(row.get('campaign')) != campaign:
            continue
        for environment in (str(row.get('environment') or ''), 'Combined'):
            group = (str(row.get('operator') or ''), str(row.get('vendor') or ''), environment)
            tests[group] = tests.get(group, 0) + int(row.get('tests') or 0)
    # The rows of the CDRs carry the operator's own name; those of the result, that of the Operator Maps.
    source_operator, operator = operator, scored_operator or operator
    reference = scored_reference or reference
    # The reference beside each node; the operator as a whole when the reference is the operator itself.
    own_reference = reference.casefold() == operator.casefold()
    coverage = _pcg_coverage(frames, source_operator, campaign, scope) if key == 'PCG' and scope else {}
    if key == 'PCG':
        frames = {kind: frame for kind, frame in frames.items() if kind == 'data'}
    stats = _signalling(frames, field, source_operator, campaign)
    environments = sorted({group[2] for group in totals if group[0] == operator and group[1] == ALL},
                          key=lambda value: (value == 'Combined', value))
    output: dict[str, Any] = {}
    for environment in environments:
        whole_tests = tests.get((operator, ALL, environment), 0)
        rows = []
        for node in nodes:
            # Scored on the KPIs the node measured, and so the operator as a whole and the reference beside it: a node
            # with few tests no longer loses the points of the KPIs it has no sample of (63% instead of about 90% for a
            # node of 56 tests on the AWS server), and its score, GAP and KPIs add up (ticket #244).
            mine = _kpi_points(scoring_rows, campaign, operator, node, environment)
            points, maximum, measured = _measured_totals(mine, mine)
            if not maximum:
                continue
            categories = {str(mine[code]['category']) for code in measured}
            whole = _comparable(mine, _kpi_points(scoring_rows, campaign, operator, ALL, environment))
            reference_entries = _comparable(mine, _kpi_points(
                scoring_rows, campaign, operator if own_reference else reference, ALL if own_reference else node, environment))
            whole_points, whole_maximum, in_whole = _measured_totals(whole, measured)
            reference_points, reference_maximum, in_reference = _measured_totals(reference_entries, measured)
            node_vs_whole = sum(whole[code]['own'] for code in in_whole)
            node_vs_reference = sum(reference_entries[code]['own'] for code in in_reference)
            score = 100 * points / maximum
            whole_score = 100 * whole_points / whole_maximum if whole_maximum else None
            node_tests = tests.get((operator, node, environment), 0)
            kpis, kpi_flags = _kpis(mine, whole, reference_entries, operator, node, settings['kpi_flag_points'])
            signalling, signalling_flags = (_signalling_rows(stats, node, settings['signalling_flag_ratio'])
                                            if node != NOT_IDENTIFIED else ([], []))
            flags = []
            paired_score = 100 * node_vs_whole / whole_maximum if whole_maximum else None
            if whole_score is not None and node != NOT_IDENTIFIED and whole_score - paired_score >= settings['score_flag_points']:
                flags.append(f'Score {whole_score - paired_score:.1f} pp below {operator} as a whole')
            flags.extend(kpi_flags)
            flags.extend(signalling_flags)
            rows.append({
                'node': node, 'tests': node_tests, 'share': round(100 * node_tests / whole_tests, 1) if whole_tests else None,
                'score': round(score, 2), 'points': round(points, 2), 'max_points': round(maximum, 2),
                'raw_points': points, 'raw_max': maximum,
                'reference_max': reference_maximum or None, 'operator_max': whole_maximum or None,
                'reference_points': reference_points if reference_maximum else None,
                'operator_points': whole_points if whole_maximum else None,
                'node_vs_reference': node_vs_reference if reference_maximum else None,
                'node_vs_operator': node_vs_whole if whole_maximum else None,
                'operator_score': round(whole_score, 2) if whole_score is not None else None,
                'gap_operator': round(node_vs_whole - whole_points, 2) if whole_maximum else None,
                'reference_score': round(100 * reference_points / reference_maximum, 2) if reference_maximum else None,
                'gap': round(node_vs_reference - reference_points, 2) if reference_maximum else None,
                'lost': round(maximum - points, 2), 'categories': sorted(categories), 'kpis_measured': len(measured),
                'kpis': kpis, 'signalling': signalling, 'flags': flags,
                'failures': [{'failure': name, 'tests': count} for name, count in sorted(
                    ((stats.get(node) or {}).get('failures') or {}).items(), key=lambda item: (-item[1], item[0]))[:5]],
            })
        if not rows:
            continue
        lost_total = sum(row['lost'] * row['tests'] for row in rows if row['node'] != NOT_IDENTIFIED) or 0
        for row in rows:
            row['lost_share'] = (round(100 * row['lost'] * row['tests'] / lost_total, 1)
                                 if lost_total and row['node'] != NOT_IDENTIFIED else None)
        rows.sort(key=lambda row: (row['node'] == NOT_IDENTIFIED, row['gap'] if row['gap'] is not None else row['score']))
        output[environment] = {'tests': whole_tests, 'nodes': rows}
        if environment in coverage and whole_tests:
            counts = coverage[environment]
            counts['unidentified'] = sum(counts['reasons'].values())
            if counts['identified'] + counts['unidentified'] == whole_tests:
                counts['percent'] = round(100 * counts['identified'] / whole_tests, 1)
                output[environment]['coverage'] = counts
    if not output:
        return None
    return {'campaign': campaign, 'source': key, 'label': label, 'field': field, 'operator': operator,
            'weeks': _weeks(frames, field, source_operator, campaign, nodes),
            'reference': operator if own_reference else reference, 'reference_is_operator': own_reference,
            'environments': output}


def _reference_in(result: dict[str, Any], reference: str, mapped: Callable[[str], str]) -> str:
    """The name the reference operator has in a result (that of the Operator Maps, or one of its aliases)."""
    names = {str(row.get('operator')) for row in result.get('totals') or []}
    for candidate in (mapped(reference), reference, *(str(row.get('baseline_actual_operator') or '')
                                                      for row in (result.get('gap_totals') or [])[:1])):
        if candidate in names:
            return candidate
    return mapped(reference)


def build(frames: dict[str, pd.DataFrame], calculate: Callable[..., dict[str, Any]], kwargs: dict[str, Any],
          reference: str, progress: Callable[[int, str], None] = lambda _value, _message: None,
          settings: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The GAP by core node of the CDR rows of a Saved Scoring (None without TMA nodes), with the settings of its step
    (SETTINGS by default). The text columns of the frames are made once for the whole calculation (see _frame_text)."""
    token = _TEXTS.set({})
    try:
        return _build(frames, calculate, kwargs, reference, progress, settings)
    finally:
        _TEXTS.reset(token)


def _build(frames: dict[str, pd.DataFrame], calculate: Callable[..., dict[str, Any]], kwargs: dict[str, Any],
           reference: str, progress: Callable[[int, str], None], settings: dict[str, Any] | None) -> dict[str, Any] | None:
    settings = {**SETTINGS, **(settings or {})}
    if not has_nodes(frames):
        return None
    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    mappings = {str(alias).strip().casefold(): str(canonical).strip()
                for alias, canonical in (kwargs.get('operator_mappings') or {}).items() if str(alias).strip() and str(canonical).strip()}

    def mapped(name: str) -> str:
        return mappings.get(str(name).strip().casefold(), str(name).strip())
    # The other operators are calculated once, not for each node, when the engine gives their groups to every node.
    try:
        takes_spread = 'spread_level' in inspect.signature(calculate).parameters
    except (TypeError, ValueError):
        takes_spread = False
    spread = SPREAD_VALUE if takes_spread and kwargs.get('with_points_loss') is False else None
    for index, source in enumerate(SOURCES):
        key, field, label = source
        if key not in settings['sources']:
            continue
        operators = core_operators(frames, field)
        for operator in operators:
            for campaign in _campaigns_with_nodes(frames, field, [operator]):
                progress(index, f'GAP by core node: {label} of {operator} in {campaign}')
                scored, nodes, sizes = node_frames(frames, field, operator, [campaign], reference, spread,
                                                    int(settings['min_tests']))
                inventory = _node_inventory(source, mapped(operator), campaign, sizes, settings, kwargs.get('configuration'))
                if not scored or not nodes:
                    items.append(inventory)
                    continue
                result = calculate(scored, ['Operator', LEVEL, 'Campaign'], **kwargs,
                                   **({'spread_level': LEVEL} if spread else {}))
                # (The operators of the result carry the names of the Operator Maps, such as VF.)
                item = summarize(result, frames, source, operator, reference, campaign, nodes,
                                 scope=(kwargs.get('configuration') or {}).get('scope', {}).get('environments'),
                                 scored_operator=mapped(operator), scored_reference=_reference_in(result, reference, mapped),
                                 settings=settings)
                items.append({**inventory, **(item or {})})
    if not items:
        return None
    return {'version': VERSION, 'reference': reference, 'items': items, 'warnings': warnings}


def build_grouped(repository: Any, frames: dict[str, pd.DataFrame], kwargs: dict[str, Any], reference: str,
                  progress: Callable[[int, str], None] = lambda _value, _message: None,
                  settings: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """build, as the Scoring History scores (ticket #241): the rows of each CDR type are grouped once with their nodes
    (frame_groups), and each ranking (a source, an operator and a campaign) adds those groups up again by node, with the
    other operators beside every node and the operator as a whole (ALL): seconds instead of scoring the rows again for
    each ranking. The nodes scored, Not identified and the flags are those of build; medians and 90th percentiles are
    those of the sketches, as in every scoring from the history."""
    from src.modules.scoring.scoring_config import validate_scoring_configuration
    from src.modules.scoring.scoring_history import _RecordsView, calculate_scoring_from_groups, frame_groups
    from src.modules.scoring.scoring_kpi_exclusions import exclusion_windows

    token = _TEXTS.set({})
    try:
        settings = {**SETTINGS, **(settings or {})}
        if not has_nodes(frames):
            return None
        configuration = validate_scoring_configuration(kwargs.get('configuration'))
        options = {key: value for key, value in kwargs.items() if key not in {'configuration', 'with_points_loss',
                                                                             'with_global_kpis', 'map_areas'}}
        mappings = {str(alias).strip().casefold(): str(canonical).strip()
                    for alias, canonical in (kwargs.get('operator_mappings') or {}).items()
                    if str(alias).strip() and str(canonical).strip()}

        def mapped(name: str) -> str:
            return mappings.get(str(name).strip().casefold(), str(name).strip())
        node_fields = [field for _key, field, _label in SOURCES]
        # Every CDR type grouped once, with the node of each source in the values of its groups.
        grouped = {}
        for kind, frame in frames.items():
            if frame is None or frame.empty:
                continue
            renamed = frame.rename(columns={column: field for field in node_fields
                                            if (column := _column(frame, field)) is not None and column != field})
            found, records = frame_groups(kind, renamed, configuration, ['Operator', 'Campaign'],
                                          with_days=bool(exclusion_windows(configuration)), extra_columns=node_fields)
            # (The level of the nodes is the vendor dimension of the groups: their node gives its value.)
            present = set(json.loads(found['columns_json'])) | {'vendor'}
            grouped[kind] = ({**found, 'columns_json': json.dumps(sorted(present))}, records)
        items: list[dict[str, Any]] = []
        for index, source in enumerate(SOURCES):
            key, field, label = source
            if key not in settings['sources']:
                continue
            for operator in core_operators(frames, field):
                for campaign in _campaigns_with_nodes(frames, field, [operator]):
                    progress(index, f'GAP by core node: {label} of {operator} in {campaign}')
                    wanted = campaign.casefold()
                    # The tests of each node of the operator in the campaign (Not identified without one).
                    sizes: dict[str, int] = {}
                    chosen: dict[str, list[tuple[int, bool, str]]] = {}
                    for kind, (_found, records) in grouped.items():
                        if key == 'PCG' and kind != 'data':
                            continue
                        rows = chosen.setdefault(kind, [])
                        for position, values in enumerate(records.values):
                            if str(values.get('campaign') or '').strip().casefold() != wanted:
                                continue
                            own = str(values.get('operator') or '').strip() == operator
                            node = (str(values.get(field) or '').strip() or NOT_IDENTIFIED) if own else ''
                            if own:
                                sizes[node] = sizes.get(node, 0) + int(records.rows[position])
                            rows.append((position, own, node))
                    nodes = sorted(node for node, count in sizes.items()
                                   if count >= int(settings['min_tests']) and node != NOT_IDENTIFIED)
                    if sizes.get(NOT_IDENTIFIED, 0) >= int(settings['min_tests']):
                        nodes.append(NOT_IDENTIFIED)
                    inventory = _node_inventory(source, mapped(operator), campaign, sizes, settings, configuration)
                    if not nodes:
                        items.append(inventory)
                        continue
                    labels = [*nodes, ALL]
                    given = {}
                    for position_kind, (kind, (found, records)) in enumerate(grouped.items()):
                        positions, values = [], []
                        mine = [row for row in chosen.get(kind, []) if row[1]]
                        if not mine:
                            continue
                        for position, own, node in chosen[kind]:
                            # Each node's own groups and the operator as a whole; every other operator beside each.
                            targets = ([node, ALL] if node in nodes else [ALL]) if own else labels
                            for target in targets:
                                positions.append(position)
                                values.append({**records.values[position], 'vendor': target})
                        given[-1 - position_kind] = (found, _RecordsView(records, positions, values))
                    if not given:
                        continue
                    result = calculate_scoring_from_groups(repository, given, ['Operator', LEVEL, 'Campaign'],
                                                           configuration=configuration, **options)
                    item = summarize(result, frames, source, operator, reference, campaign, nodes,
                                     scored_operator=mapped(operator), scope=configuration['scope']['environments'],
                                     scored_reference=_reference_in(result, reference, mapped), settings=settings)
                    items.append({**inventory, **(item or {})})
        if not items:
            return None
        return {'version': VERSION, 'reference': reference, 'items': items, 'warnings': []}
    finally:
        _TEXTS.reset(token)
