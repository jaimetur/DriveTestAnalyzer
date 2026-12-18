"""The GAP of each operator between two campaigns (ticket #278): GAP Analysis against another campaign.

Each operator is compared with itself: its points in the compared campaign minus its points in the baseline campaign,
KPI by KPI, as the Campaign Comparison of the Scoring Tables gives them (scoring_insights.comparison_rows), for every
operator and group of the other Break down by levels side by side, in the shape of a hierarchy GAP table.
"""
from __future__ import annotations

import re
from typing import Any

from src.modules.scoring.scoring_insights import comparison_note, comparison_rows

CAMPAIGN_LEVEL = 'Campaign'
# What follows the name of a category compared as a whole because its methodology changed between the two campaigns.
METHODOLOGY_CHANGED = 'methodology changed'
_CONTEXT_SKIPPED = {'environment', 'campaign'}


def _text(value: Any) -> str:
    return '' if value is None else str(value)


def _group_key(column: dict[str, Any]) -> tuple:
    return tuple((str(entry.get('level')), _text(entry.get('value'))) for entry in column.get('path') or []
                 if entry.get('level') != CAMPAIGN_LEVEL)


def _comparison_of(column: dict[str, Any], comparisons: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The Campaign Comparison of the operator and group of a column (the values of its other levels)."""
    context = {name: _text(value) for name, value in (column.get('context') or {}).items() if name not in _CONTEXT_SKIPPED}
    for item in comparisons:
        if not isinstance(item.get('group_context'), dict):
            continue
        if _text(item.get('label') or item.get('operator')) != _text(column.get('operator')):
            continue
        group = item['group_context']
        if all(_text(group.get(name)) == value for name, value in context.items()):
            return item
    return None


def campaign_gap_campaigns(comparisons: list[dict[str, Any]]) -> list[str]:
    """The campaigns that can be compared, in their order: those of the comparisons, the longest list first."""
    lists = sorted((list(item.get('campaigns') or []) for item in comparisons if isinstance(item.get('group_context'), dict)),
                   key=len, reverse=True)
    campaigns = list(dict.fromkeys(name for names in lists for name in names))
    if not lists:
        return []
    order = {name: index for index, name in enumerate(lists[0])}
    return sorted(campaigns, key=lambda name: order.get(name, len(order)))


def campaign_gap_matrix(gap_matrix: dict[str, Any], comparisons: list[dict[str, Any]], *,
                        baseline: str | None = None, compared: str | None = None,
                        gap_color: Any = None) -> dict[str, Any] | None:
    """A hierarchy GAP table whose GAP is each operator against itself in another campaign.

    ``gap_matrix``: the hierarchy GAP table of an environment (its columns, levels and KPI rows); ``comparisons``: the
    Campaign Comparisons of that environment. ``compared`` and ``baseline``: the campaigns, the latest and the one
    before it by default. One column per operator and group of the other levels (the reference operator included),
    without the Campaign level; a KPI measured in only one of the campaigns has no GAP; a category whose methodology
    changed between them is one row with the points of all its KPIs, which keep no GAP of their own. None when the table
    has no Campaign level or fewer than two campaigns to compare."""
    levels = [str(level) for level in gap_matrix.get('hierarchy_levels') or []]
    campaigns = campaign_gap_campaigns(comparisons)
    if CAMPAIGN_LEVEL not in levels or len(campaigns) < 2:
        return None
    compared = compared if compared in campaigns else campaigns[-1]
    if baseline not in campaigns or baseline == compared:
        position = campaigns.index(compared)
        baseline = campaigns[position - 1] if position else campaigns[1]
    if gap_color is None:
        from src.modules.scoring.scoring_views import gap_color

    columns: list[dict[str, Any]] = []
    deltas: dict[str, dict[str, dict[str, Any]]] = {}
    categories: dict[str, dict[str, dict[str, Any]]] = {}
    notes: list[str] = []
    seen: set[tuple] = set()
    for source in gap_matrix.get('hierarchy_columns') or []:
        key = _group_key(source)
        if key in seen:
            continue
        seen.add(key)
        column_id = ' | '.join(f'{level}={value}' for level, value in key)
        path = [dict(entry) for entry in source.get('path') or [] if entry.get('level') != CAMPAIGN_LEVEL]
        columns.append({
            **{name: value for name, value in source.items() if name not in {'path', 'id', 'label', 'context', 'is_reference'}},
            'id': column_id, 'path': path, 'is_reference': False,
            'label': ' · '.join(f"{entry['level']}: {entry.get('value')}" for entry in path),
            'context': {name: value for name, value in (source.get('context') or {}).items() if name != 'campaign'},
        })
        item = _comparison_of(source, comparisons)
        names = list(item.get('campaigns') or []) if item else []
        if not item or baseline not in names or compared not in names:
            continue
        outcome = comparison_rows(item.get('kpis') or [], names.index(baseline), names.index(compared))
        deltas[column_id] = {str(row.get('kpi_code')): row for row in outcome['rows'] if row.get('kind') == 'kpi'}
        for row in outcome['rows']:
            if row.get('kind') == 'category':
                categories.setdefault(str(row.get('category') or ''), {})[column_id] = row
        note = comparison_note({**outcome, 'previous_campaign': baseline, 'latest_campaign': compared,
                                'previous_methodology': (item.get('methodologies') or [None] * len(names))[names.index(baseline)],
                                'latest_methodology': (item.get('methodologies') or [None] * len(names))[names.index(compared)]})
        if note and note not in notes:
            notes.append(note)
    column_ids = [column['id'] for column in columns]

    def cell(row: dict[str, Any] | None) -> tuple[float | None, dict[str, Any] | None]:
        if row is None:
            return None, None
        gap = None if row.get('in_category') else row.get('delta')
        return gap, {name: row.get(name) for name in ('previous_points', 'latest_points', 'previous_value', 'latest_value')}

    rows: list[dict[str, Any]] = []
    added: set[str] = set()
    for source in gap_matrix.get('rows') or []:
        if source.get('row_type') == 'category':
            continue
        code, category = str(source.get('kpi_code')), str(source.get('category') or '')
        if not any(code in deltas.get(column_id, {}) for column_id in column_ids):
            continue
        if category in categories and category not in added:
            added.add(category)
            cells = {column_id: cell(categories[category].get(column_id)) for column_id in column_ids}
            rows.append({'category': source.get('category'), 'kpi': f'{category} · {METHODOLOGY_CHANGED}', 'kpi_code': '',
                         'kpi_type': '', 'methodology_changed': True,
                         'gaps': {column_id: value[0] for column_id, value in cells.items()},
                         'campaign_points': {column_id: value[1] for column_id, value in cells.items()}})
        cells = {column_id: cell(deltas.get(column_id, {}).get(code)) for column_id in column_ids}
        rows.append({
            **{name: source[name] for name in ('category', 'kpi', 'kpi_code', 'kpi_type') if name in source},
            'gaps': {column_id: value[0] for column_id, value in cells.items()},
            'campaign_points': {column_id: value[1] for column_id, value in cells.items()},
            # (A KPI of a category compared as a whole has no GAP of its own: its total does not miss it.)
            **({'in_changed_category': True} if category in categories else {}),
        })
    scale_max = max((abs(value) for row in rows for value in row['gaps'].values() if value is not None), default=0.0)
    for row in rows:
        row['gap_colors'] = {column_id: gap_color(row['gaps'][column_id], scale_max) for column_id in column_ids}
        row['gap_partial'] = {column_id: False for column_id in column_ids}
        row['gap_environments'] = {column_id: [] for column_id in column_ids}
    styles = gap_matrix.get('operator_styles') or {}
    source_style = {_group_key(source): styles.get(source.get('id')) or {} for source in reversed(gap_matrix.get('hierarchy_columns') or [])}
    totals = {}
    for column_id in column_ids:
        values = [row['gaps'][column_id] for row in rows if row['gaps'][column_id] is not None]
        totals[column_id] = sum(values) if values else None
    return {
        'context': dict(gap_matrix.get('context') or {}),
        'title': f'GAP Analysis — {compared} vs {baseline}',
        'operators': column_ids,
        'baseline_operator': baseline,
        'baseline_campaign': baseline, 'compared_campaign': compared, 'campaigns': campaigns,
        'gap_against': 'campaign',
        'operator_styles': {column['id']: {
            **source_style.get(tuple((str(entry.get('level')), _text(entry.get('value'))) for entry in column['path']), {}),
            'label': column['label'], 'fullpath': column['label'], 'operator': column.get('operator'),
            'color': column.get('color'), 'position': index, 'is_reference': False,
        } for index, column in enumerate(columns)},
        'hierarchy_columns': columns,
        'hierarchy_levels': [level for level in levels if level != CAMPAIGN_LEVEL],
        'rows': rows,
        'total': {'gaps': totals, 'gap_partial': {column_id: False for column_id in column_ids},
                  'gap_environments': {column_id: [] for column_id in column_ids}},
        'gap_scale_max': scale_max,
        'gap_scale_colors': dict(gap_matrix.get('gap_scale_colors') or {}),
        'gap_scale_labels': [f'worse than {baseline}', f'better than {baseline}'],
        'gap_header_label': f'{compared} − {baseline}',
        'note': ' '.join(filter(None, [
            f'Each operator in {compared} minus the same operator in {baseline}, at the same context. Positive values are '
            'green (it improved); negative values are red. A KPI measured in only one of the campaigns is N/A.', *notes])),
        'gap_direction': 'compared_campaign_minus_baseline_campaign',
        # (What the campaigns with different methodologies say, on its own.)
        'methodology_notes': notes,
    }


# GAP Analysis NSA vs SA (ticket #282): each operator in SA against itself in NSA in the same quarter, with the points of
# both NR Modes beside their GAP.
NR_MODE_LEVEL = 'NR Mode'
NR_MODE_SIDES = (('nsa', 'NSA'), ('sa', 'SA'), ('gap', 'GAP'))
_NR_MODE_IN_LABEL = re.compile(r'(^|[_\- ])(NSA|SA)(?=$|[_\- ])', re.IGNORECASE)


def nr_mode_quarter(campaign: Any) -> str:
    """The quarter (or period) of a campaign of an NSA vs SA scoring, without its NR Mode: 26-Q3 of 26-Q3-SA."""
    return _NR_MODE_IN_LABEL.sub('', _text(campaign)).strip('_- ')


def nr_mode_pairs(comparisons: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The quarters (or periods) with an NSA and an SA campaign, in the order of the campaigns: their name and both
    campaigns."""
    from src.modules.cdr.nr_mode import campaign_nr_mode
    quarters: dict[str, dict[str, str]] = {}
    for campaign in campaign_gap_campaigns(comparisons):
        quarters.setdefault(nr_mode_quarter(campaign).casefold(), {'quarter': nr_mode_quarter(campaign)})[
            campaign_nr_mode(campaign).lower()] = campaign
    return [pair for pair in quarters.values() if 'nsa' in pair and 'sa' in pair]


def nr_mode_gap_matrix(gap_matrix: dict[str, Any], comparisons: list[dict[str, Any]], *,
                       quarter: str | None = None, gap_color: Any = None) -> dict[str, Any] | None:
    """A hierarchy GAP table of NSA vs SA: per operator and group of the other levels, its points in the NSA campaign of
    a quarter, in the SA campaign, and their GAP (SA minus NSA), KPI by KPI.

    Built on campaign_gap_matrix with the NSA campaign as baseline and the SA one as compared, so its figures are those
    of the Campaign Comparison. Each operator has three columns under a last level NR Mode (``nr_side`` nsa, sa or gap);
    ``gaps`` holds the points of the NSA and SA columns and the GAP of the third, ``kpi_values`` the KPI value of the NSA
    and SA columns. ``quarter``: the latest with both NR Modes by default. The operators without both NR Modes in the
    quarter are left out and named (``without_pair`` and the note). None without a quarter with both NR Modes."""
    pairs = nr_mode_pairs(comparisons)
    if not pairs:
        return None
    pair = next((item for item in pairs if item['quarter'].casefold() == _text(quarter).casefold()), pairs[-1])
    base = campaign_gap_matrix(gap_matrix, comparisons, baseline=pair['nsa'], compared=pair['sa'], gap_color=gap_color)
    if base is None:
        return None
    measured = [column for column in base['hierarchy_columns']
                if any((row.get('campaign_points') or {}).get(column['id']) for row in base['rows'])]
    without_pair = list(dict.fromkeys(_text(column.get('operator')) for column in base['hierarchy_columns']
                                      if column not in measured))
    without_pair = [operator for operator in without_pair
                    if operator not in {_text(column.get('operator')) for column in measured}]
    columns: list[dict[str, Any]] = []
    styles: dict[str, dict[str, Any]] = {}
    for column in measured:
        for side, label in NR_MODE_SIDES:
            leaf_id = f"{column['id']} | {NR_MODE_LEVEL}={label}"
            columns.append({**column, 'id': leaf_id, 'source_id': column['id'], 'nr_side': side,
                            'path': [*column['path'], {'level': NR_MODE_LEVEL, 'value': label}],
                            'label': f"{column['label']} · {label}"})
            styles[leaf_id] = {**(base['operator_styles'].get(column['id']) or {}), 'position': len(columns) - 1,
                               'label': f"{column['label']} · {label}", 'fullpath': f"{column['label']} · {label}"}
    leaf_ids = [column['id'] for column in columns]
    rows = []
    for source in base['rows']:
        values: dict[str, Any] = {}
        kpi_values: dict[str, Any] = {}
        colors: dict[str, str] = {}
        for column in columns:
            points = (source.get('campaign_points') or {}).get(column['source_id']) or {}
            if column['nr_side'] == 'gap':
                values[column['id']] = source['gaps'].get(column['source_id'])
                colors[column['id']] = source['gap_colors'].get(column['source_id'])
                continue
            name = 'previous' if column['nr_side'] == 'nsa' else 'latest'
            # (A category compared as a whole keeps the points of its KPIs in their own rows: the totals count them once.)
            values[column['id']] = None if source.get('methodology_changed') else points.get(f'{name}_points')
            kpi_values[column['id']] = points.get(f'{name}_value')
            colors[column['id']] = '#FFFFFF'
        rows.append({**{name: value for name, value in source.items() if name != 'campaign_points'},
                     'gaps': values, 'kpi_values': kpi_values, 'gap_colors': colors,
                     'gap_partial': {leaf_id: False for leaf_id in leaf_ids},
                     'gap_environments': {leaf_id: [] for leaf_id in leaf_ids}})
    totals = {}
    for leaf_id in leaf_ids:
        valid = [row['gaps'][leaf_id] for row in rows if row['gaps'][leaf_id] is not None]
        totals[leaf_id] = sum(valid) if valid else None
    notes = [
        f"Each operator in SA ({pair['sa']}) beside itself in NSA ({pair['nsa']}), at the same context: the points of each "
        'KPI in both NR Modes and their GAP, SA minus NSA. Positive values are green (SA scores higher); negative values '
        'are red. A KPI measured in only one NR Mode has no GAP.',
        *([f"Without both NR Modes in {pair['quarter']}: {', '.join(without_pair)}."] if without_pair else []),
        *base['methodology_notes'],
    ]
    return {
        **{name: value for name, value in base.items() if name != 'note'},
        'title': f"GAP Analysis — NSA vs SA · {pair['quarter']}",
        'gap_against': 'nr_mode', 'quarter': pair['quarter'], 'quarters': [item['quarter'] for item in pairs],
        'nsa_campaign': pair['nsa'], 'sa_campaign': pair['sa'], 'without_pair': without_pair,
        'operators': leaf_ids, 'operator_styles': styles, 'hierarchy_columns': columns,
        'hierarchy_levels': [*base['hierarchy_levels'], NR_MODE_LEVEL],
        'rows': rows,
        'total': {'gaps': totals, 'gap_partial': {leaf_id: False for leaf_id in leaf_ids},
                  'gap_environments': {leaf_id: [] for leaf_id in leaf_ids}},
        'gap_scale_labels': ['SA below NSA', 'SA above NSA'],
        'total_label': 'Total points · KPI GAP',
        'gap_header_label': pair['quarter'],
        'note': ' '.join(notes),
        'gap_direction': 'sa_minus_nsa',
    }


def nr_mode_headline(matrix: dict[str, Any], operator: str) -> str:
    """What NSA vs SA says of an operator in a sentence: how far its SA score is from its NSA one and the KPIs where SA
    loses most (those of every group of the other levels added). Empty without a GAP."""
    leaves = [column['id'] for column in matrix['hierarchy_columns']
              if column.get('nr_side') == 'gap' and _text(column.get('operator')) == _text(operator)]
    totals = [matrix['total']['gaps'].get(leaf_id) for leaf_id in leaves]
    totals = [value for value in totals if value is not None]
    if not totals:
        return ''
    total = sum(totals)
    losses = []
    for row in matrix['rows']:
        values = [row['gaps'].get(leaf_id) for leaf_id in leaves]
        values = [value for value in values if value is not None]
        if values and sum(values) < -.005:
            losses.append((sum(values), _text(row.get('kpi') or row.get('kpi_code'))))
    worst = ', '.join(f'{name} ({value:.2f})' for value, name in sorted(losses)[:3])
    position = 'level with' if abs(total) < .005 else f"{abs(total):.2f} points {'above' if total > 0 else 'below'}"
    return f'{operator}: SA {position} NSA' + (f'; largest losses in {worst}.' if worst else '.')
