"""Re-score a fixed campaign population with and without a workspace node list."""
from collections import Counter, defaultdict
import csv
import io
import json
import re
import zipfile

import pandas as pd

from src.modules.scoring import scoring_core_nodes as core

STATE = 'scoring_node_lists'
FIELDS = {'RAN': 'RAN_Node', **{key: field for key, field, _ in core.SOURCES}}
RAN_COLUMNS = ('RAN_Node', 'RAN_Node_ID', 'Cell_ID', 'Cell_ID_A', 'Cell_IDs_A', 'Global_Cell_ID_A',
               'Global_Cell_ID', 'Global CI', 'GCID', 'GCI', 'CGI', 'ECI', 'NCI', 'Serving_Cell_ID',
               'LAC_CID_xARFCN_A', 'LAC_CID_xARFCN', 'Playing_eNodeBId', 'Recording_eNodeBId',
               'eNodeB_ID', 'gNodeB_ID', 'CA_eNodeB_ID', 'CA_gNodeB_ID')
SCENARIOS = ('All nodes', 'Selected only', 'Excluding selected')


def ran_nodes(frame, kind):
    """Assign one serving node per test, using the last cell as in Root Cause Analysis."""
    from src.modules.cdr.column_names import resolve_column_name
    from src.modules.cdr_analysis.cdr_reporting import _split_global_cells
    from src.modules.network_insights.network_insights import parse_cell_trace
    from src.modules.nq.non_qualified_calls import serving_node

    def node_id(value):
        return re.sub(r'^(?:L|N|ENB|GNB|ENODEB|GNODEB)\s*[: -]?\s*(\d+)$', r'\1',
                      re.sub(r'^(\d+)\.0+$', r'\1', value.upper()))

    def from_cell(value):
        cells = _split_global_cells(value)
        if not cells or not cells[-1].isdigit() or len(cells[-1]) > 11:
            return ''
        node = serving_node(cells[-1])
        return str(node[1]) if node and node[0] != 'Cell' else ''

    def from_trace(value):
        trace = parse_cell_trace(value)
        return from_cell(trace[-1]['cell']) if trace else ''

    preferred = {'data': 'Cell_ID', 'voice': 'Cell_ID_A', 'speech': 'Cell_IDs_A'}.get(kind, 'Cell_ID')
    result = pd.Series('', index=frame.index, dtype=object)
    visited = set()
    for field in ('RAN_Node', 'RAN_Node_ID', preferred, *RAN_COLUMNS):
        column = resolve_column_name(frame.columns, field)
        if column is None or column in visited:
            continue
        visited.add(column)
        missing = result.eq('')
        if not missing.any():
            break
        values = core._text(frame.loc[missing, column])
        parse = from_trace if field.startswith('LAC_') else node_id if 'node' in field.lower() else from_cell
        result.loc[missing] = values.map({v: parse(v) for v in values.unique()})
    return result


def normalize(raw, *, draft=False):
    if not isinstance(raw, dict) or raw.get('source') not in FIELDS or not isinstance(raw.get('nodes'), list):
        raise ValueError('Choose a node type and enter a node list.')
    nodes = list(dict.fromkeys(str(n).strip().upper() for n in raw['nodes'] if isinstance(n, str) and n.strip()))
    name = str(raw.get('name') or '').strip()
    operator = str(raw.get('operator') or '').strip()
    if draft and not (name or operator or nodes):
        raise ValueError('Enter a list name, operator or at least one node to save a draft.')
    if (not draft and (not operator or not name)) or max(len(operator), len(name)) > 100:
        raise ValueError('Enter an operator and a list name (up to 100 characters each).')
    if (not draft and not nodes) or len(nodes) > 10000 or any(len(n) > 200 or '\n' in n for n in nodes):
        raise ValueError('Enter 1 to 10,000 unique nodes, up to 200 characters each.')
    return dict(name=name, operator=operator, source=raw['source'], nodes=nodes,
                identified_only=bool(raw.get('identified_only')))


def read_nodes(content, filename):
    if len(content) > 2_000_000:
        raise ValueError('Upload a file up to 2 MB.')
    if filename.lower().endswith('.xlsx'):
        from openpyxl import load_workbook
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 20000000:
                raise ValueError('The expanded workbook exceeds 20 MB.')
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        try:
            rows = list(book.worksheets[0].iter_rows(max_row=10002, max_col=32, values_only=True))
        finally:
            book.close()
    else:
        text = content.decode('utf-8-sig')
        delimiter = next((d for d in ('\t', ';', ',') if d in text.partition('\n')[0]), ',')
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not rows:
        raise ValueError('The list is empty.')
    header = [str(x).strip().lower() for x in rows[0]]
    index = header.index('node') if 'node' in header else 0
    data = rows[1:] if 'node' in header else rows
    if len(data) > 10000:
        raise ValueError('Upload up to 10,000 rows.')
    return normalize(dict(name='Import', operator='Import', source='PCG',
                          nodes=[str(row[index]) for row in data if len(row) > index and row[index] is not None]))['nodes']


def lists(repository):
    return json.loads(repository.get_workspace_state(STATE) or '{}')


def merge(repository, entries):
    current = lists(repository)
    for entry in entries:
        item = normalize(entry)
        current[item['name']] = item
    repository.set_workspace_state(STATE, json.dumps(current))


def build(frames, calculate, kwargs, settings, *, preview=False):
    """Keep other operators and inapplicable services intact. Freeze reference points at the full run."""
    field = FIELDS[settings['source']]
    aliases = {k.strip().casefold(): v.strip() for k, v in kwargs.get('operator_mappings', {}).items()}

    def mapped(value):
        return aliases.get(value.casefold(), value)

    operator = mapped(settings['operator']).casefold()
    scenarios = [{}, {}, {}]
    coverage = defaultdict(Counter)
    environments = kwargs['configuration']['scope']['environments']
    for kind, frame in frames.items():
        if frame is None or frame.empty:
            continue
        if settings['source'] == 'PCG' and kind != 'data':
            for scenario in scenarios:
                scenario[kind] = frame
            continue

        def values(name):
            column = core._column(frame, name)
            return core._text(frame[column]) if column else pd.Series('', index=frame.index)

        own = values('Operator').str.casefold().replace(aliases).str.casefold().eq(operator)
        nodes = ran_nodes(frame, kind) if settings['source'] == 'RAN' else values(field).str.upper()
        selected = nodes.isin(settings['nodes'])
        eligible = nodes.ne('') if settings['identified_only'] else own
        if not preview:
            for scenario, mask in zip(scenarios, (eligible, selected, eligible & ~selected)):
                scenario[kind] = frame[~own | mask]
        area = pd.Series('', index=frame.index)
        for name, context in environments.items():
            mask = own.copy()
            for column, value in context['source_filters'].items():
                mask &= values(column).eq(value)
            area.loc[mask] = name
        for (campaign, env, node), count in nodes[area.ne('')].groupby(
                [values('Campaign'), area, nodes], observed=True).size().items():
            for key in (env, 'Combined'):
                coverage[campaign, key][node] += int(count)

    if preview:
        return [dict(hits=[n for n in settings['nodes'] if counts[n]],
                     selected=sum(counts[n] for n in settings['nodes']), unidentified=counts[''],
                     total=sum(counts.values()) - (counts[''] if settings['identified_only'] else 0))
                for (_, env), counts in coverage.items() if env == 'Combined']
    if not coverage:
        return []
    results = [calculate(data, ['Operator', 'Campaign'], **kwargs) if any(len(f) for f in data.values()) else {}
               for data in scenarios]
    reference = core._reference_in(results[0], kwargs['baseline_operator'], mapped)
    items = []
    for (campaign, env), counts in coverage.items():
        hits = {n: counts[n] for n in settings['nodes'] if counts[n]}
        total = sum(counts.values()) - (counts[''] if settings['identified_only'] else 0)
        size = sum(hits.values())

        def matches(row, who):
            return str(row['operator']).casefold() == who.casefold() and str(row['campaign']) == campaign

        def metrics(result, who):
            return {r['category']: r['weighted_points'] if r.get('available_points') else None for r in result.get('totals', [])
                    if matches(r, who) and r['environment'] == env}

        scores = [metrics(r, operator) if count else {} for r, count in zip(results, (total, size, total-size))]
        baseline = metrics(results[0], reference)
        categories = [dict(label=c, values=[s.get(c) for s in scores], reference=baseline.get(c))
                      for c in scores[0]]
        kpis = {}
        for i, result in enumerate(results):
            if not scores[i]:
                continue
            for row in result.get('scoring', []):
                if not matches(row, operator) or (env != 'Combined' and row['environment'] != env):
                    continue
                entry = kpis.setdefault(row['kpi_code'], dict(label=row['kpi'], category=row['category'],
                                                              values=[None]*3, samples=[0]*3))
                if row.get('weighted_points') is not None:
                    entry['values'][i] = (entry['values'][i] or 0) + row['weighted_points']
                    entry['samples'][i] += int(row.get('sample_count') or 0)
        for i, result in enumerate(results):
            if env != 'Combined':
                continue
            factor = next((r.get('scale_factor', 1) for r in result.get('totals', [])
                           if matches(r, operator) and r['environment'] == env and r['category'] == 'Overall'), 1)
            for entry in kpis.values():
                if entry['values'][i] is not None:
                    entry['values'][i] *= factor
        items.append(dict(campaign=campaign, environment=env, total=total, selected=size, unidentified=counts[''],
                          hits=hits, reference=reference, categories=categories, kpis=list(kpis.values())))
    for item in items:
        item['tables'] = tables(item, settings)
    return items


def tables(item, settings):
    """Use the same comparison and missing-value rules on screen and in both documents."""
    def fmt(number):
        return 'N/A' if number is None else f'{number:,.2f}'

    def delta(a, b):
        return None if a is None or b is None else a - b

    def comparison(row):
        a, b, c = row['values']
        return [row['label'], fmt(a), fmt(b), fmt(c), fmt(delta(c, a))]

    overall = next((r for r in item['categories'] if r['label'] == 'Overall'),
                   dict(values=[None]*3, reference=None))
    a, b, c = overall['values']
    ref = overall['reference']
    impact = delta(c, a)
    share = 100 * item['selected'] / item['total'] if item['total'] else None
    reduction = 100 * impact / (ref-a) if impact is not None and ref is not None and ref > a else None
    hits = item['hits']
    header = [*SCENARIOS, 'Impact (pts)']
    return {
        'overview': [['Measure', 'Value'],
                     ['Matched nodes', f"{len(hits)} / {len(settings['nodes'])}"],
                     ['Selected / applicable tests', f"{item['selected']} / {item['total']} ({fmt(share)}%)"],
                     ['Unidentified tests', str(item['unidentified'])],
                     ['Exclusion impact (pts)', fmt(impact)], ['GAP reduction (%)', fmt(reduction)]],
        'scores': [['Category', *header], *map(comparison, item['categories'])],
        'gaps': [['Scenario', 'Points', item['reference'], 'GAP', 'Change'],
                 *[[label, fmt(value), fmt(ref), fmt(delta(value, ref)), fmt(delta(value, a)) if ref is not None else 'N/A']
                   for label, value in zip(SCENARIOS, (a, b, c))]],
        'contributions': [['KPI', *header], *map(comparison, item['kpis'])],
        'details': [['Node', 'Status', 'Tests', 'Share (%)'],
                    *[[n, 'Matched' if n in hits else 'Not found', str(hits.get(n, 0)),
                       fmt(100 * hits.get(n, 0) / item['total'] if item['total'] else None)] for n in settings['nodes']]],
    }
