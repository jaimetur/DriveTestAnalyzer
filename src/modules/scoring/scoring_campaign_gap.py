"""The GAP of each operator between two campaigns (ticket #278): GAP Analysis against another campaign.

Each operator is compared with itself: its points in the compared campaign minus its points in the baseline campaign,
KPI by KPI, as the Campaign Comparison of the Scoring Tables gives them (scoring_insights.comparison_rows), for every
operator and group of the other Break down by levels side by side, in the shape of a hierarchy GAP table.
"""
from __future__ import annotations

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
    }
