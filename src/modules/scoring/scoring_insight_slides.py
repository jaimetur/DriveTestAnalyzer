"""Insight slides of the Scoring & GAP Analysis exports.

Location cards, KPI GAP profiles, scoring trends, campaign comparisons, the National & Geographical Areas and the points-lost maps
use the insights of the scoring views (see ``scoring_insights``), in the palette of the web page: Data in teal and Voice
in amber, losses and GAPs behind the reference in red and gains in green.
"""
from __future__ import annotations

from math import ceil, floor
from typing import Any, Callable

from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.chart import XL_CHART_TYPE, XL_DATA_LABEL_POSITION, XL_TICK_MARK
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from src.modules.scoring.scoring_insights import comparison_note
from src.modules.scoring.scoring_themes import active_theme, themed
from src.modules.scoring.scoring_vendors import scoring_vendor_name

VOICE_COLOR = '#F2A900'
DATA_COLOR = '#0E6B66'
TITLE_BLUE = '#1450A8'
TEXT_COLOR = '#17232D'
CARD_COLOR = '#F2F3F5'
LOSS_COLOR = '#E8414F'
WIN_COLOR = '#4CA65A'
# The total row that closes a table, in the total colour of the theme; a GAP in the text colour of its sign.
TOTAL_FILL = '#D7E0E5'
LOSS_TEXT, GAIN_TEXT = '#C62835', '#2E8540'
# KPI GAP profiles for every location the location cards show (one per City, Cluster or Region).
MAX_PROFILE_SCOPES = 12
PROFILE_TABLE_BOTTOM = 6.68
MAX_GROUP_SLIDES = 6
MAX_COMPARISONS = 8
_FONT = 'Arial'
FALLBACK_COLORS = ('#E60000', '#0B6E8F', '#7A3DB8', '#00A3AD', '#F2A900', '#4CA65A', '#8C564B', '#5B6770')


def _rgb(color: str) -> RGBColor:
    """The colour in the active theme (see scoring_themes.themed)."""
    return RGBColor.from_string(themed(color).lstrip('#'))


def _points(value: float | None, digits: int = 0) -> str:
    return 'N/A' if value is None else f'{value:,.{digits}f}'


def _box(slide, left, top, width, height, color, *, shape=MSO_SHAPE.RECTANGLE):
    box = slide.shapes.add_shape(shape, Inches(left), Inches(top), Inches(width), Inches(height))
    box.fill.solid()
    box.fill.fore_color.rgb = _rgb(color)
    box.line.fill.background()
    box.shadow.inherit = False
    return box


def _unsigned_axis_ids(chart) -> None:
    """Axis identifiers are unsigned integers in DrawingML; the bar chart templates of python-pptx use negative ones."""
    references = chart._chartSpace.xpath('.//c:axId | .//c:crossAx')
    numbers = {value: str(index + 1) for index, value in enumerate(dict.fromkeys(reference.get('val') for reference in references))}
    for reference in references:
        reference.set('val', numbers[reference.get('val')])


def _lighten(color: str, amount: float) -> RGBColor:
    red, green, blue = (int(themed(color).lstrip('#')[index:index + 2], 16) for index in (0, 2, 4))
    return RGBColor(*(round(value + (255 - value) * amount) for value in (red, green, blue)))


def _gradient_bar(slide, left, top, width, height, color: str, *, reverse: bool = False):
    """A data bar like the Excel ones: the colour fading to white (towards the left when ``reverse``), with a border of
    the same colour."""
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height))
    bar.fill.gradient()
    bar.fill.gradient_angle = 180 if reverse else 0
    stops = bar.fill.gradient_stops
    stops[0].position, stops[1].position = 0, 1
    stops[0].color.rgb = _rgb(color)
    stops[1].color.rgb = _lighten(color, .88)
    bar.line.color.rgb = _rgb(color)
    bar.line.width = Pt(.5)
    bar.shadow.inherit = False
    return bar


def _write(frame, paragraphs: list[tuple[str, float, bool, str]], *, align=PP_ALIGN.LEFT) -> None:
    """Fill a text frame with (text, size, bold, color) paragraphs."""
    frame.word_wrap = True
    frame.margin_left = frame.margin_right = Inches(.08)
    frame.margin_top = frame.margin_bottom = Inches(.04)
    frame.clear()
    for index, (text, size, bold, color) in enumerate(paragraphs):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.alignment = align
        run = paragraph.add_run()
        run.text = text
        run.font.name = _FONT
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = _rgb(color)


def _write_runs(frame, runs: list[tuple[str, bool, str | None]], *, size: float, color: str) -> None:
    """One paragraph of (text, bold, color) runs; a run without a colour uses ``color``."""
    frame.word_wrap = True
    frame.margin_left = frame.margin_right = 0
    frame.margin_top = frame.margin_bottom = 0
    frame.clear()
    paragraph = frame.paragraphs[0]
    for text, bold, run_color in runs:
        run = paragraph.add_run()
        run.text = text
        run.font.name = _FONT
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = _rgb(run_color or color)


def _legend_key(slide, left: float, top: float, items: list[tuple[str, str]]) -> None:
    for label, color in items:
        _box(slide, left, top + .03, .16, .16, color)
        box = slide.shapes.add_textbox(Inches(left + .22), Inches(top), Inches(1.1), Inches(.24))
        _write(box.text_frame, [(label, 9, False, '#4A5B65')])
        box.text_frame.margin_left = 0
        left += 1.35


def _block_profiles(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the GAP profiles of at most a few contexts: the latest campaign first."""
    contexts = list(dict.fromkeys(tuple(sorted(item['context'].items())) for item in items))
    if len(contexts) > MAX_PROFILE_SCOPES:
        from src.modules.scoring.scoring_insights import campaign_sort_key
        campaigns = sorted({item['context'].get('campaign') for item in items if item['context'].get('campaign')},
                           key=campaign_sort_key)
        if campaigns:
            items = [item for item in items if item['context'].get('campaign') == campaigns[-1]]
            contexts = list(dict.fromkeys(tuple(sorted(item['context'].items())) for item in items))
    if len(contexts) > MAX_PROFILE_SCOPES:
        return []
    return items


# The levels that name the area of a chart or table, the most specific first.
AREA_LEVELS = (('City', 'Cities'), ('Cluster', 'Clusters'), ('Region', 'Regions'))
# What a chart or table without area, operator or vendor filters shows.
SCOPE_FALLBACKS = ('National', 'All Operators', 'All Vendors')
# The area, operators and vendors to name on a slide, for the context of the slide (see scoring_scope_labels).
ScopeLabels = Callable[[dict[str, Any] | None], list[str]]


def _level_values(source: Any, level: str) -> list[str]:
    """The values of a level (City, Region, Operator…) in a context or in filters (a mapping, or column filters)."""
    if isinstance(source, dict):
        value = next((item for key, item in source.items() if str(key).casefold() == level.casefold()), None)
        if isinstance(value, set):
            values = sorted(value, key=str)
        else:
            values = list(value) if isinstance(value, (list, tuple)) else [value]
    elif isinstance(source, list):
        values = []
        for item in source:
            if isinstance(item, dict) and str(item.get('column') or item.get('field') or '').casefold() == level.casefold():
                value = item.get('value', item.get('values'))
                values.extend(value if isinstance(value, (list, tuple)) else [value])
    else:
        values = []
    return list(dict.fromkeys(str(value).strip() for value in values if value is not None and str(value).strip()))


def _scope_values(context: dict[str, Any] | None, filters: Any, level: str, operators: Any = ()) -> list[str]:
    """The values of a level in the context of a chart or table, else in the filters (vendors without operator)."""
    for source in (context, filters):
        values = _level_values(source, level)
        if values and level == 'Vendor':
            return list(dict.fromkeys(scoring_vendor_name(value, operators) for value in values))
        if values:
            return values
    return []


def _scope_label(values: list[str], level: str, plural: str) -> str:
    shown = [*values[:2], f'{len(values) - 2} more'] if len(values) > 3 else values
    names = f"{', '.join(shown[:-1])} & {shown[-1]}" if len(shown) > 1 else shown[0]
    return f'{plural if len(values) > 1 else level}: {names}'


def scoring_area_label(context: dict[str, Any] | None, filters: Any) -> str:
    """The area a chart or table shows, as the web titles name it (for example City: London): the City, Cluster or
    Region of its context, else the City, Cluster or Region filters of the scoring, else National. A long list keeps
    its first two names and counts the others."""
    for level, plural in AREA_LEVELS:
        values = _scope_values(context, filters, level)
        if values:
            return _scope_label(values, level, plural)
    return 'National'


def scoring_scope_labels(context: dict[str, Any] | None, filters: Any, operators: Any = (), *,
                         omit_context: bool = False) -> list[str]:
    """The area, operators and vendors a chart or table shows, as the pills of the web titles: each from its context,
    else from the filters, else National, All Operators or All Vendors. ``operators`` take the operator out of
    Operator_Vendor values. With ``omit_context`` the values the slide already names from its context are left out."""
    operator_values = _scope_values(context, filters, 'Operator')
    vendor_values = _scope_values(context, filters, 'Vendor', operators)
    labels = [
        scoring_area_label(context, filters),
        _scope_label(operator_values, 'Operator', 'Operators') if operator_values else 'All Operators',
        _scope_label(vendor_values, 'Vendor', 'Vendors') if vendor_values else 'All Vendors',
    ]
    if omit_context and context:
        told = set(scoring_scope_labels(context, None, operators))
        labels = [label for label in labels if label in SCOPE_FALLBACKS or label not in told]
    return labels


def _with_scope(subtitle: str, scope: ScopeLabels | None, context: dict[str, Any] | None = None) -> str:
    """A slide subtitle followed by the area, operators and vendors that ``scope`` gives for the slide's context."""
    return ' · '.join(part for part in (subtitle, *(scope(context) if scope else ())) if part)


def _context_text(context: dict[str, Any]) -> str:
    from src.modules.scoring.scoring_insights import _display
    names = {'vendor': 'Vendor', 'region': 'Region', 'cluster': 'Cluster', 'city': 'City', 'campaign': 'Campaign'}
    return ' · '.join(f'{label}: {_display(label, context[field])}' for field, label in names.items() if field in context)


def _latest_campaign_groups(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from src.modules.scoring.scoring_insights import campaign_sort_key
    campaigns = [group.get('campaign') for group in groups if group.get('campaign')]
    if len(set(campaigns)) <= 1:
        return groups
    latest = max(campaigns, key=campaign_sort_key)
    return [group for group in groups if group.get('campaign') in (None, latest)]


def add_location_card_slides(presentation, groups: list[dict[str, Any]], *, scoring_label: str, subtitle: str,
                             new_slide: Callable, scope: ScopeLabels | None = None) -> None:
    """One slide per group: a card per City, Cluster or Region with each operator's Data and Voice points as a bar,
    from the highest score; the scoring Nationwide (level National) comes first, with the card of the whole country
    (split by Vendor, a column per operator and a row per Vendor, see _add_vendor_card_grid). The subtitle names the
    Vendor of each group split by Vendor.

    With several campaigns only the latest one gets cards; the scoring trend shows the others.
    """
    groups = _latest_campaign_groups(groups)
    for group in groups[:MAX_GROUP_SLIDES]:
        level = group['level']
        national = level == 'National'
        by_vendor = bool(group.get('by_vendor') and group.get('vendor_rows') and group.get('operator_columns'))
        plural = {'City': 'cities', 'Cluster': 'clusters', 'Region': 'regions'}.get(level, 'areas')
        slide = new_slide(presentation, f'{scoring_label} Scoring Nationwide' if national else f'{scoring_label} Scoring per {level}',
                          ' · '.join(part for part in (_with_scope(subtitle, scope, group.get('context') or None),
                                                       group['title']) if part))
        cards = group['cards']
        maximum = group['maximum']
        voice_max, data_max = group.get('max_voice') or 0, group.get('max_data') or 0
        note = slide.shapes.add_textbox(Inches(.45), Inches(1.45), Inches(12.4), Inches(.3))
        note.name = 'Scoring Location Cards Note'
        _write_runs(note.text_frame, [
            (f'The {scoring_label} scoring of the whole country per Vendor (each Vendor scored on its own tests), from its highest score: '
             if by_vendor else f'The {scoring_label} scoring of the whole country, from its highest score: ' if national
             else f'The {scoring_label} scoring of the selected {plural}, each from its highest score: ', False, None),
            (f'{_points(maximum)} points', True, None),
            (f' at most (Voice {_points(voice_max)} · Data {_points(data_max)})', False, None),
            (', the environments measured in each one scaled to them.' if group['scaled'] else '.', False, None)],
            size=9.5, color='#4A5B65')
        if by_vendor:
            _add_vendor_card_grid(slide, group['operator_columns'], group['vendor_rows'], maximum)
            _legend_key(slide, 4.2, 6.98, [('Data', DATA_COLOR), ('Voice', VOICE_COLOR)])
            key = slide.shapes.add_textbox(Inches(6.95), Inches(6.98), Inches(5.6), Inches(.24))
            _write(key.text_frame, [('1: position among the operators of the Vendor (−: points behind the first)', 9, False, '#4A5B65')])
            key.text_frame.margin_left = 0
            continue
        count = len(cards)
        columns = count if count <= 3 else 4 if count <= 8 else ceil(count / 3)
        rows = ceil(count / columns)
        gap = .14
        area_left, area_top, area_width, area_height = .45, 1.85, 12.45, 4.95
        width = (area_width - gap * (columns - 1)) / columns
        height = (area_height - gap * (rows - 1)) / rows
        # The card of the whole country fills the slide, its labels larger.
        label_size = 12 if national else 8 if rows <= 2 else 7
        for index, card in enumerate(cards):
            left = area_left + (index % columns) * (width + gap)
            top = area_top + (index // columns) * (height + gap)
            background = _box(slide, left, top, width, height, CARD_COLOR)
            background.name = f'Scoring Location Card {card["label"]}'
            heading = slide.shapes.add_textbox(Inches(left + .08), Inches(top + .04), Inches(width - .16), Inches(.3))
            _write(heading.text_frame, [(str(card['label']), 15 if national else 11 if rows <= 2 else 9.5, True, TITLE_BLUE)])
            operators = sorted(card['operators'], key=lambda item: item['total'])
            data = CategoryChartData()
            data.categories = [str(item['label']) for item in operators]
            data.add_series('Data', [item['data'] for item in operators])
            data.add_series('Voice', [item['voice'] for item in operators])
            # An empty segment after each bar carries its total.
            data.add_series('Total', [max(1, maximum) * .2 for _item in operators])
            chart_shape = slide.shapes.add_chart(
                XL_CHART_TYPE.BAR_STACKED, Inches(left + .03), Inches(top + .34),
                Inches(width - .06), Inches(height - .38), data,
            )
            chart_shape.name = f'Scoring Location Chart {card["label"]}'
            _format_card_chart(chart_shape.chart, maximum, label_size, operators)
        _legend_key(slide, 5.6, 6.98, [('Data', DATA_COLOR), ('Voice', VOICE_COLOR)])


def _add_vendor_card_grid(slide, columns: list[dict[str, Any]], rows: list[dict[str, Any]], maximum: float) -> None:
    """The scoring Nationwide split by Vendor, as the page draws it: a column per operator (its name in its colour over a
    rule of its colour) and a row per Vendor, each Vendor always on its own row, with a small card where the operator
    was measured with it: its Data and Voice points as a bar, its position among the operators of the Vendor and its
    distance to the first one."""
    gap, name_width, header_height = .08, 1.75, .32
    area_left, area_top, area_width, area_height = .45, 1.85, 12.45, 4.95
    width = (area_width - name_width - gap * (len(columns) - 1)) / max(1, len(columns))
    height = min(.62, (area_height - header_height - gap * (len(rows) - 1)) / max(1, len(rows)))
    colors = {column['operator']: column.get('color') or FALLBACK_COLORS[index % len(FALLBACK_COLORS)]
              for index, column in enumerate(columns)}
    for index, column in enumerate(columns):
        left = area_left + name_width + index * (width + gap)
        name = slide.shapes.add_textbox(Inches(left), Inches(area_top), Inches(width), Inches(header_height - .06))
        name.name = f"Scoring Vendor Cards Operator {column.get('label') or column['operator']}"
        _write(name.text_frame, [(str(column.get('label') or column['operator']), 12, True, colors[column['operator']])],
               align=PP_ALIGN.CENTER)
        _box(slide, left, area_top + header_height - .06, width, .04, colors[column['operator']])
    for row_index, row in enumerate(rows):
        top = area_top + header_height + row_index * (height + gap)
        label = slide.shapes.add_textbox(Inches(area_left), Inches(top), Inches(name_width - .08), Inches(height))
        label.name = f"Scoring Vendor Cards Vendor {row['label']}"
        _write(label.text_frame, [(str(row['label']), 10, True, TITLE_BLUE)])
        label.text_frame.margin_left = 0
        label.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        for index, column in enumerate(columns):
            card = (row.get('cards') or {}).get(column['operator'])
            if not card or not card.get('operators'):
                continue
            item, color = card['operators'][0], colors[column['operator']]
            left = area_left + name_width + index * (width + gap)
            background = _box(slide, left, top, width, height, CARD_COLOR)
            background.name = f"Scoring Vendor Card {column.get('label') or column['operator']} {row['label']}"
            bar_top = top + (height - .2) / 2
            rank = item.get('rank') or 1
            badge = _box(slide, left + .07, bar_top - .01, .22, .22, color if rank == 1 else '#FFFFFF', shape=MSO_SHAPE.OVAL)
            badge.line.color.rgb = _rgb(color)
            badge.line.width = Pt(1)
            frame = badge.text_frame
            frame.vertical_anchor = MSO_ANCHOR.MIDDLE
            _write(frame, [(str(rank), 7.5, True, '#FFFFFF' if rank == 1 else color)], align=PP_ALIGN.CENTER)
            frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
            bar_left, value_width = left + .36, .8
            scale = max(0.0, width - .36 - value_width - .04) / max(1.0, maximum)
            data_width, voice_width = max(0.0, item['data']) * scale, max(0.0, item['voice']) * scale
            if data_width > 0:
                _box(slide, bar_left, bar_top, data_width, .2, DATA_COLOR)
            if voice_width > 0:
                _box(slide, bar_left + data_width, bar_top, voice_width, .2, VOICE_COLOR)
            value = slide.shapes.add_textbox(Inches(bar_left + data_width + voice_width + .03), Inches(bar_top - .02),
                                             Inches(value_width), Inches(.24))
            behind = item.get('behind') or 0.0
            _write_runs(value.text_frame, [(f"{item['total']:,.0f}{'' if item.get('complete', True) else '*'}", True, TEXT_COLOR),
                                           *([(f" −{abs(behind):.1f}", False, '#7A8A96')] if abs(behind) >= .05 else [])],
                        size=9, color=TEXT_COLOR)
            value.text_frame.word_wrap = False


def _format_card_chart(chart, maximum: float, label_size: float, operators: list[dict[str, Any]]) -> None:
    from src.modules.scoring.scoring_exports import _fill_series
    _unsigned_axis_ids(chart)
    chart.has_legend = False
    chart.font.name = _FONT
    chart.font.size = Pt(label_size)
    chart.value_axis.minimum_scale = 0
    chart.value_axis.maximum_scale = max(1, maximum) * 1.2
    chart.value_axis.visible = False
    chart.value_axis.has_major_gridlines = False
    chart.category_axis.tick_labels.font.size = Pt(label_size + .5)
    chart.category_axis.tick_labels.font.bold = True
    chart.category_axis.major_tick_mark = XL_TICK_MARK.NONE
    chart.category_axis.format.line.color.rgb = _rgb('#D5DBE2')
    plot = chart.plots[0]
    plot.gap_width = 55
    _fill_series(chart.series[0], DATA_COLOR)
    _fill_series(chart.series[1], VOICE_COLOR)
    # The total at the start of the empty segment after each bar.
    total = chart.series[2]
    total.format.fill.background()
    total.format.line.fill.background()
    for index, item in enumerate(operators):
        label = total.points[index].data_label
        label.position = XL_DATA_LABEL_POSITION.INSIDE_BASE
        label.text_frame.text = f"{item['total']:,.0f}{'' if item.get('complete', True) else '*'}"
        for paragraph in label.text_frame.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(label_size + .5)
                run.font.bold = True
                run.font.color.rgb = _rgb(TEXT_COLOR)


def _table(slide, rows: int, columns: int, left: float, top: float, width: float, row_height: float, widths: list[float]):
    shape = slide.shapes.add_table(rows, columns, Inches(left), Inches(top), Inches(width), Inches(row_height * rows))
    table = shape.table
    for index, column_width in enumerate(widths):
        table.columns[index].width = Inches(column_width)
    for row in table.rows:
        row.height = Inches(row_height)
    tbl_pr = shape._element.graphic.graphicData.tbl.tblPr
    tbl_pr.set('firstRow', '0')
    tbl_pr.set('bandRow', '0')
    return shape, table


def _cell(cell, text: str, *, size: float, bold: bool = False, color: str = '#263746', fill: str | None = '#FFFFFF',
          align=PP_ALIGN.LEFT, kpi_type: str = '') -> None:
    cell.margin_left = cell.margin_right = Inches(.04)
    cell.margin_top = cell.margin_bottom = Inches(0)
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    if fill is None:
        cell.fill.background()
    else:
        cell.fill.solid()
        cell.fill.fore_color.rgb = _rgb(fill)
    frame = cell.text_frame
    frame.word_wrap = False
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    # A KPI starts with the R or D of its type in the colour the GAP tables give it.
    badge = {'reliable': 'R', 'diff': 'D'}.get(str(kpi_type or '').strip().lower())
    if badge:
        from src.modules.scoring.scoring_pptx_scorecard import style
        run = paragraph.add_run()
        run.text = f'{badge}  '
        run.font.name = _FONT
        run.font.size = Pt(size)
        run.font.bold = True
        run.font.color.rgb = _rgb(style()[str(kpi_type).strip().lower()])
    run = paragraph.add_run()
    run.text = text
    run.font.name = _FONT
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = _rgb(color)


def _total_row(table, row: int, cells: list[str | tuple[str, str]], *, size: float, labels: int = 1) -> None:
    """The total that closes a table, in bold on the total colour: its first ``labels`` cells (its label) left-aligned
    and its figures right-aligned, each a text or a (text, colour) pair."""
    for column, content in enumerate(cells):
        text, color = content if isinstance(content, tuple) else (content, '#263746')
        _cell(table.cell(row, column), text, size=size, bold=True, color=color, fill=TOTAL_FILL,
              align=PP_ALIGN.LEFT if column < labels else PP_ALIGN.RIGHT)


def _signed_total(value: float, digits: int = 2) -> tuple[str, str]:
    """A total GAP with its sign, in the text colour of its sign."""
    return f'{value:+,.{digits}f}', LOSS_TEXT if value < 0 else GAIN_TEXT if value > 0 else '#263746'


def _environment_label(name: str, labels: dict[str, str]) -> str:
    return labels.get(name) or name


def _profile_rows(profile: dict[str, Any], kind: str, kpi_order: str = 'category') -> list[tuple[str, dict[str, Any]]]:
    """The rows of a profile table: each category (the ones that lose most first) and then its KPIs; for the GAP to the
    reference across all categories (``kpi_order`` ``all``), every KPI in one list, lowest GAP first."""
    rows = profile['to_maximum'] if kind == 'maximum' else profile['to_reference']
    total_key = 'total_gap_to_maximum' if kind == 'maximum' else 'total_gap_to_reference'
    if kind != 'maximum' and kpi_order == 'all':
        return [('kpi', row) for row in sorted(rows, key=lambda row: row[total_key] or 0)]
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault((row['service'], row.get('category') or ''), []).append(row)
    ordered = sorted(groups.items(), key=lambda item: sum(row[total_key] or 0 for row in item[1]) * (-1 if kind == 'maximum' else 1))
    result: list[tuple[str, dict[str, Any]]] = []
    for (service, category), members in ordered:
        result.append(('group', {'service': service, 'category': category, 'rows': members}))
        result.extend(('kpi', row) for row in members)
    return result


def _profile_table(slide, profile: dict[str, Any], *, kind: str, left: float, width: float,
                   environment_labels: dict[str, str], header_color: str, kpi_order: str = 'category') -> None:
    lines = _profile_rows(profile, kind, kpi_order)
    # Listed out of their categories, the KPIs carry their category.
    across = kind != 'maximum' and kpi_order == 'all'
    columns = profile['columns']
    title = (f"{profile['label']} · points lost per KPI" if kind == 'maximum'
             else f"{profile['label']} · GAP to {profile['reference_label']} per KPI")
    # The KPI rows and the total row that closes the table.
    count = len(lines) + 1
    top = 1.62
    # The banner and the column headers have explicit heights, so the bars drawn under the values line up with their
    # rows whatever the KPI count.
    banner_height, header_height = .3, .3
    row_height = min(.22, (PROFILE_TABLE_BOTTOM - top - banner_height - header_height) / count)
    size = 7 if row_height >= .17 else 6
    environment_width = .7
    total_width = 1.0
    kpi_width = width - environment_width * len(columns) - total_width
    widths = [kpi_width, *([environment_width] * len(columns)), total_width]
    gap_key = 'gap_to_maximum' if kind == 'maximum' else 'gap_to_reference'
    total_key = 'total_gap_to_maximum' if kind == 'maximum' else 'total_gap_to_reference'
    # Data bars in every value column of the KPI rows, each column with its own scale; the values are written over
    # them, right-aligned, but a GAP beside the zero line on the side its bar leaves free.
    kpis = [row for line, row in lines if line == 'kpi']
    bar_columns = [[row[gap_key].get(name) for row in kpis] for name in columns]
    bar_columns.append([row[total_key] for row in kpis])
    for offset, values in enumerate(bar_columns):
        column = 1 + offset
        scale = max((abs(value) for value in values if value is not None), default=0) or 1
        bar_left = left + sum(widths[:column]) + .03
        bar_width = widths[column] - .06
        line_index = 0
        for index, (line, row) in enumerate(lines):
            if line != 'kpi':
                continue
            value = values[line_index]
            line_index += 1
            if value is None or value == 0:
                continue
            color = LOSS_COLOR if kind == 'maximum' or value < 0 else WIN_COLOR
            bar_top = top + banner_height + header_height + index * row_height + .02
            if kind == 'maximum':
                bar = _gradient_bar(slide, bar_left, bar_top, max(.02, bar_width * abs(value) / scale), row_height - .04, color)
            else:
                # A GAP grows from the middle of its cell: to the left when behind the reference, to the right when ahead.
                length = max(.02, bar_width / 2 * abs(value) / scale)
                middle = bar_left + bar_width / 2
                bar = _gradient_bar(slide, middle - length if value < 0 else middle, bar_top, length, row_height - .04,
                                    color, reverse=value < 0)
            bar.name = 'Scoring GAP Bar'
    shape, table = _table(slide, len(lines) + 3, len(widths), left, top, width, row_height, widths)
    table.rows[0].height = Inches(banner_height)
    table.rows[1].height = Inches(header_height)
    shape.name = f"Scoring KPI GAP {'Maximum' if kind == 'maximum' else 'Reference'} Table"
    table.cell(0, 0).merge(table.cell(0, len(widths) - 1))
    _cell(table.cell(0, 0), title, size=size + 3, bold=True, color='#FFFFFF', fill=header_color, align=PP_ALIGN.RIGHT)
    headers = ['KPI', *[_environment_label(name, environment_labels) for name in columns], 'Total']
    for column, text in enumerate(headers):
        # Headers aligned like the values of their column, so each column visibly ends where its header does.
        _cell(table.cell(1, column), text, size=size, bold=True, fill='#E9ECEF',
              align=PP_ALIGN.LEFT if column < 1 else PP_ALIGN.RIGHT)
        table.cell(1, column).text_frame.word_wrap = True
    gap_cells: list[tuple[Any, bool]] = []
    for row_index, (line, row) in enumerate(lines, start=2):
        if line == 'group':
            fill = '#F1F4F7'
            _cell(table.cell(row_index, 0), f"{row['category']} · {row['service']}", size=size, bold=True, fill=fill)
            for offset, name in enumerate(columns):
                _cell(table.cell(row_index, 1 + offset), _points(sum(item[gap_key].get(name) or 0 for item in row['rows']), 2),
                      size=size, bold=True, fill=fill, align=PP_ALIGN.RIGHT)
            _cell(table.cell(row_index, len(widths) - 1), _points(sum(item[total_key] or 0 for item in row['rows']), 2), size=size,
                  bold=True, fill=fill, align=PP_ALIGN.RIGHT)
            continue
        kpi_text = row.get('kpi') or ''
        if across and row.get('category'):
            kpi_text = f"{row['category']} · {kpi_text}"
        _cell(table.cell(row_index, 0), kpi_text, size=size, fill='#FFFFFF', kpi_type=row.get('kpi_type') or '')
        table.cell(row_index, 0).margin_left = Inches(.14)
        for column, value in [*((1 + offset, row[gap_key].get(name)) for offset, name in enumerate(columns)),
                              (len(widths) - 1, row[total_key])]:
            cell = table.cell(row_index, column)
            signed = kind != 'maximum' and bool(value)
            _cell(cell, _points(value, 2), size=size, bold=column == len(widths) - 1, fill=None,
                  align=PP_ALIGN.LEFT if signed and value < 0 else PP_ALIGN.RIGHT)
            if signed:
                gap_cells.append((cell, value > 0))
    # The total of every column: the points lost, or the GAP to the reference, in each environment and in all.
    totals = [sum(row[gap_key].get(name) or 0 for row in kpis) for name in columns] + [sum(row[total_key] or 0 for row in kpis)]
    _total_row(table, len(lines) + 2, ['Total points lost' if kind == 'maximum' else 'Total KPI GAP',
                                        *(_points(value, 2) if kind == 'maximum' else _signed_total(value) for value in totals)],
               size=size)
    from src.modules.scoring.scoring_pptx_scorecard import figures_beside_the_axis
    figures_beside_the_axis(table, gap_cells)


def _profile_pairs(profiles: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The profiles two by two, never mixing two locations or campaigns on a slide."""
    by_context: dict[tuple, list[dict[str, Any]]] = {}
    for profile in profiles:
        by_context.setdefault(tuple(sorted(profile['context'].items())), []).append(profile)
    return [members[start:start + 2] for members in by_context.values() for start in range(0, len(members), 2)]


def _profile_note(slide, runs: list[tuple[str, bool, str | None]]) -> None:
    note = slide.shapes.add_textbox(Inches(.35), Inches(PROFILE_TABLE_BOTTOM + .14), Inches(12.6), Inches(.36))
    note.name = 'Scoring KPI GAP Profile Note'
    _write_runs(note.text_frame, runs, size=8.5, color='#4A5B65')


def add_kpi_gap_profile_slides(presentation, profiles: list[dict[str, Any]], *, scoring_label: str, subtitle: str,
                               environment_labels: dict[str, str], new_slide: Callable,
                               operator_colors: dict[str, str], scope: ScopeLabels | None = None,
                               kpi_order: str = 'category') -> None:
    """The GAP of each compared operator to the reference per KPI, grouped by category (or in one list across all
    categories, ``kpi_order`` ``all``), two operators per slide (the points they lose against the maximum are in the
    Points Lost slides, see add_points_per_kpi_slides)."""
    compared = [profile for profile in _block_profiles(profiles) if profile['operator'] != profile['reference']]
    for pair in _profile_pairs(compared):
        first = pair[0]
        context = _context_text(first['context'])
        names = ' & '.join(profile['label'] for profile in pair)
        slide = new_slide(presentation, f"KPI GAP Profile — {names} vs {first['reference_label']}", ' · '.join(
            part for part in (_with_scope(subtitle, scope, first['context']), context) if part))
        runs: list[tuple[str, bool, str | None]] = []
        for index, profile in enumerate(pair):
            header = profile.get('color') or operator_colors.get(profile['operator']) or '#C8102E'
            _profile_table(slide, profile, kind='reference', left=.35 + index * 6.43, width=6.2 if len(pair) == 2 else 12.6,
                           environment_labels=environment_labels, header_color=header, kpi_order=kpi_order)
            gap = sum(row['total_gap_to_reference'] for row in profile['to_reference'])
            runs += [('; ' if index else '', False, None), (profile['label'], True, header), (' is ', False, None),
                     (f'{gap:+,.2f} points', True, None), (f" against {profile['reference_label']}", False, None)]
        runs.append(('. The GAP of a KPI is the points of the operator minus those of the reference; the KPIs of every '
                     'category in one list, the furthest behind first.' if kpi_order == 'all' else
                     '. The GAP of a KPI is the points of the operator minus those of the reference; each category sums its '
                     'KPIs, the categories furthest behind first.', False, None))
        _profile_note(slide, runs)


def add_points_per_kpi_slides(presentation, profiles: list[dict[str, Any]], *, scoring_label: str, subtitle: str,
                              environment_labels: dict[str, str], new_slide: Callable,
                              operator_colors: dict[str, str], scope: ScopeLabels | None = None) -> None:
    """The points each operator (the reference included) loses against the maximum of every KPI, grouped by category,
    two operators per slide."""
    for pair in _profile_pairs(_block_profiles(profiles)):
        first = pair[0]
        context = _context_text(first['context'])
        slide = new_slide(presentation, f"Points lost per KPI — {' & '.join(profile['label'] for profile in pair)}",
                          ' · '.join(part for part in (_with_scope(subtitle, scope, first['context']), context) if part))
        runs: list[tuple[str, bool, str | None]] = []
        for index, profile in enumerate(pair):
            header = profile.get('color') or operator_colors.get(profile['operator']) or '#C8102E'
            _profile_table(slide, profile, kind='maximum', left=.35 + index * 6.43, width=6.2 if len(pair) == 2 else 12.6,
                           environment_labels=environment_labels, header_color=header)
            lost = sum(row['total_gap_to_maximum'] for row in profile['to_maximum'])
            runs += [('; ' if index else '', False, None), (profile['label'], True, header), (' loses ', False, None),
                     (f'{lost:,.2f} {scoring_label} points', True, None)]
        runs.append(('. The points lost of a KPI are its maximum minus the points scored; each category sums its KPIs, the '
                     'categories that lose most first.', False, None))
        _profile_note(slide, runs)


# Where the plot of a trend chart stands in it: left, top, width and height as shares of the chart.
TREND_PLOT = (.06, .05, .8, .84)
# The height of a label (10 pt bold) and the gap kept between two labels, in points.
LABEL_HEIGHT_PT = 13
# Where the plot of a chart of an area stands in it, and the height of its labels (7 pt bold), in points.
AREA_PLOT = (.12, .06, .74, .8)
AREA_LABEL_HEIGHT_PT = 9


def _plot_layout(chart, plot: tuple[float, float, float, float]) -> None:
    """Place the plot area of ``chart`` at ``plot`` (shares of the chart) instead of where the renderer puts it."""
    from pptx.oxml.ns import qn

    plot_area = chart._chartSpace.chart.plotArea
    layout = plot_area.find(qn('c:layout'))
    if layout is None:
        layout = plot_area.makeelement(qn('c:layout'), {})
        plot_area.insert(0, layout)
    for child in list(layout):
        layout.remove(child)
    manual = layout.makeelement(qn('c:manualLayout'), {})
    layout.append(manual)
    for name, value in (('layoutTarget', 'inner'), ('xMode', 'edge'), ('yMode', 'edge'), ('x', plot[0]), ('y', plot[1]),
                        ('w', plot[2]), ('h', plot[3])):
        manual.append(manual.makeelement(qn(f'c:{name}'), {'val': str(value)}))


def _spread_labels(labels: list[tuple[int, float, Any]], minimum: float, maximum: float, plot: tuple[float, float, float, float],
                   *, chart_height: float, label_height: float = LABEL_HEIGHT_PT) -> None:
    """Move apart the labels of the same category closer than a line of text: each keeps its order and moves the
    least, up or down, by a manual offset of its data label."""
    from pptx.oxml.ns import qn

    span = (maximum - minimum) or 1
    step = label_height / (chart_height * 72)
    by_category: dict[int, list[tuple[float, Any]]] = {}
    for category, value, label in labels:
        # Where the label stands: a share of the chart height from its top.
        by_category.setdefault(category, []).append((plot[1] + plot[3] * (1 - (value - minimum) / span), label))
    for members in by_category.values():
        members.sort(key=lambda member: member[0])
        # Labels too close form a group, centred where its labels would stand, one line of text apart; groups that then
        # touch join.
        groups = [[member] for member in members]

        def start(group: list[tuple[float, Any]]) -> float:
            return sum(position for position, _label in group) / len(group) - (len(group) - 1) * step / 2

        joined = True
        while joined:
            joined = False
            for index in range(1, len(groups)):
                if start(groups[index]) < start(groups[index - 1]) + len(groups[index - 1]) * step:
                    groups[index - 1:index + 1] = [groups[index - 1] + groups[index]]
                    joined = True
                    break
        placed = [start(group) + offset * step for group in groups for offset in range(len(group))]
        for (position, label), target in zip(members, placed):
            offset = target - position
            if abs(offset) < 1e-4:
                continue
            element = label._get_or_add_dLbl()
            layout = element.find(qn('c:layout'))
            if layout is None:
                layout = element.makeelement(qn('c:layout'), {})
                element.find(qn('c:idx')).addnext(layout)
            for child in list(layout):
                layout.remove(child)
            manual = layout.makeelement(qn('c:manualLayout'), {})
            layout.append(manual)
            manual.append(manual.makeelement(qn('c:x'), {'val': '0'}))
            manual.append(manual.makeelement(qn('c:y'), {'val': f'{offset:.4f}'}))


def _label_side(series: list[dict[str, Any]], index: int, last: int, *, label_span: float):
    """Where the label of a line that ends at campaign ``last`` stands clearest of the other lines: on its right
    (between that campaign and the next), above or below its point (``label_span``: the height of a label in points
    of the axis)."""
    value = series[index]['points'][last]

    def at(points: list[float | None], position: int) -> float | None:
        return points[position] if 0 <= position < len(points) else None

    def clearance(level: float, positions: list[int]) -> float:
        others = []
        for other_index, other in enumerate(series):
            if other_index == index:
                continue
            known = [at(other['points'], position) for position in positions]
            known = [item for item in known if item is not None]
            if known:
                others.append(sum(known) / len(known))
        return min((abs(level - other) for other in others), default=float('inf'))

    sides = [(clearance(value, [last, last + 1]), 2, XL_DATA_LABEL_POSITION.RIGHT),
             (clearance(value + label_span, [last]), 1, XL_DATA_LABEL_POSITION.ABOVE),
             (clearance(value - label_span, [last]), 0, XL_DATA_LABEL_POSITION.BELOW)]
    return max(sides, key=lambda side: (side[0], side[1]))[2]


def add_trend_slides(presentation, trends: list[dict[str, Any]], *, scoring_label: str, subtitle: str,
                     new_slide: Callable, scope: ScopeLabels | None = None) -> None:
    """A line chart of each operator's scoring across the campaigns of every group, with the score of every point, each
    line ending in the name and latest score of its operator."""
    for trend in trends[:MAX_GROUP_SLIDES]:
        # With campaigns of its own it is of the whole country, whatever the Region, Cluster and City filters.
        national = bool(trend.get('national'))
        scope_labels = (scope(None, whole_country=True) if national else scope(None)) if scope else ()
        slide = new_slide(presentation, f"{scoring_label} Scoring Trend{' Nationwide' if national else ''}",
                          ' · '.join(part for part in (subtitle, *scope_labels, trend['title']) if part))
        data = CategoryChartData()
        data.categories = trend['campaigns']
        for series in trend['series']:
            data.add_series(series['label'], series['points'])
        chart_shape = slide.shapes.add_chart(XL_CHART_TYPE.LINE_MARKERS, Inches(.55), Inches(1.6), Inches(12.2),
                                             Inches(5.3), data)
        chart_shape.name = 'Scoring Trend Chart'
        chart = chart_shape.chart
        chart.font.name = _FONT
        chart.font.size = Pt(10)
        chart.has_legend = False
        values = [value for series in trend['series'] for value in series['points'] if value is not None]
        low = min(values, default=0)
        chart.value_axis.minimum_scale = max(0, floor((low - 25) / 50) * 50)
        chart.value_axis.maximum_scale = trend['maximum']
        chart.value_axis.major_gridlines.format.line.color.rgb = _rgb('#E6EAEE')
        chart.value_axis.major_gridlines.format.line.dash_style = 4
        chart.value_axis.format.line.fill.background()
        chart.category_axis.major_tick_mark = XL_TICK_MARK.NONE
        chart.category_axis.format.line.color.rgb = _rgb('#C3CCD5')
        # The plot keeps a fixed place in the chart (room on the right for the names), so the labels can be kept apart.
        _plot_layout(chart, TREND_PLOT)
        labels: list[tuple[int, float, Any]] = []
        label_span = (trend['maximum'] - chart.value_axis.minimum_scale) * LABEL_HEIGHT_PT / (5.3 * 72 * TREND_PLOT[3])
        sides = _point_label_sides(trend['series'], label_span)
        for index, (plot_series, series) in enumerate(zip(chart.series, trend['series'])):
            color = series.get('color') or FALLBACK_COLORS[index % len(FALLBACK_COLORS)]
            plot_series.format.line.color.rgb = _rgb(color)
            plot_series.format.line.width = Pt(3 if series.get('is_reference') else 2.25)
            # (NSA vs SA with NSA & SA in the same chart: the SA line of each operator is dashed.)
            if series.get('dashed'):
                plot_series.format.line.dash_style = MSO_LINE_DASH_STYLE.DASH
            plot_series.smooth = False
            plot_series.marker.size = 6
            plot_series.marker.format.fill.solid()
            plot_series.marker.format.fill.fore_color.rgb = _rgb('#FFFFFF')
            plot_series.marker.format.line.color.rgb = _rgb(color)
            last = max((position for position, value in enumerate(series['points']) if value is not None), default=None)
            if last is None:
                continue
            # The score of every other point, above it or, too close to the score above it, below it.
            for position, value in enumerate(series['points'][:last]):
                if value is None:
                    continue
                value_label = plot_series.points[position].data_label
                value_label.position = sides[(index, position)]
                value_label.text_frame.text = f'{value:,.0f}'
                for paragraph in value_label.text_frame.paragraphs:
                    for run in paragraph.runs:
                        run.font.size = Pt(9)
                        run.font.bold = True
                        run.font.color.rgb = _rgb(color)
            point = plot_series.points[last]
            point.marker.size = 9
            point.marker.format.fill.solid()
            point.marker.format.fill.fore_color.rgb = _rgb(color)
            label = point.data_label
            final = last == len(trend['campaigns']) - 1
            # A line that ends before the latest campaign is named where the other lines leave it most room.
            label.position = XL_DATA_LABEL_POSITION.RIGHT if final else _label_side(
                trend['series'], index, last, label_span=label_span)
            label.text_frame.text = f"{series['label']} {series['points'][last]:,.0f}"
            for paragraph in label.text_frame.paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(10)
                    run.font.bold = True
                    run.font.color.rgb = _rgb(color)
            if final:
                labels.append((last, series['points'][last], label))
        _spread_labels(labels, chart.value_axis.minimum_scale, trend['maximum'], TREND_PLOT, chart_height=5.3)


def _point_label_sides(series: list[dict[str, Any]], label_span: float) -> dict[tuple[int, int], Any]:
    """Where the score of each point stands, per (line, campaign): above its point, or below it when the score of a
    higher point of the same campaign would overlap it (``label_span``: the height of a label in points of the axis)."""
    sides: dict[tuple[int, int], Any] = {}
    campaigns = max((len(item['points']) for item in series), default=0)
    for position in range(campaigns):
        values = sorted(((item['points'][position], index) for index, item in enumerate(series)
                         if position < len(item['points']) and item['points'][position] is not None), reverse=True)
        bottom = float('inf')
        for value, index in values:
            if value + label_span <= bottom:
                sides[(index, position)] = XL_DATA_LABEL_POSITION.ABOVE
                bottom = value
            else:
                sides[(index, position)] = XL_DATA_LABEL_POSITION.BELOW
                bottom = value - label_span
    return sides


def _delta_color(value: float | None, scale: float) -> str:
    if value is None or scale <= 0 or value == 0:
        return '#FFFFFF'
    ratio = min(1.0, abs(value) / scale)
    start = (255, 255, 255)
    color = active_theme()['loss' if value < 0 else 'gain']
    end = tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))
    return '#{:02X}{:02X}{:02X}'.format(*(round(a + (b - a) * ratio) for a, b in zip(start, end)))


def _comparison_environments(comparison: dict[str, Any]) -> list[str]:
    """The environments an All Environments Campaign Comparison can be split by (none when it has one or none)."""
    deltas = comparison.get('environment_deltas') or {}
    names = [name for name in comparison.get('environments') or [] if name in deltas]
    return names if len(names) > 1 else []


def _comparison_split_table(slide, comparison: dict[str, Any], environments: list[str], labels: dict[str, str], *,
                            left: float, width: float) -> None:
    """The Campaign Comparison split by environment (ticket #236): per KPI, the Δ Points of each environment (as they
    count in All Environments, so they add up) and the total Δ; the total row gives the Scoring Points Gap of each."""
    rows = comparison['rows']
    note = comparison_note(comparison)
    top = 2.2
    row_height = min(.2, (7.05 - top) / (len(rows) + 2.6 + (1.6 if note else 0)))
    size = 7 if row_height >= .17 else 6
    delta_width = .62
    widths = [.58, .8, width - .58 - .8 - (len(environments) + 1) * delta_width] + [delta_width] * (len(environments) + 1)
    heading = slide.shapes.add_textbox(Inches(left), Inches(1.84), Inches(width), Inches(.3))
    color = comparison.get('color') if str(comparison.get('color') or '').startswith('#') else '#17232D'
    runs = [(comparison['label'], True, color)] + ([(f" · {comparison['title']}", False, '#17232D')] if comparison['title'] else [])
    _write_runs(heading.text_frame, runs, size=12, color='#17232D')
    heading.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
    rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left), Inches(2.14), Inches(width), Inches(.045))
    rule.fill.solid()
    rule.fill.fore_color.rgb = _rgb(color)
    rule.line.fill.background()
    rule.name = 'Scoring Campaign Comparison Rule'
    shape, table = _table(slide, len(rows) + 2 + bool(note), len(widths), left, top, width, row_height, widths)
    shape.name = 'Scoring Campaign Comparison Table'
    headers = ['Service', 'Category', 'KPI', *(f'Δ {_environment_label(name, labels)}' for name in environments), 'Δ Points']
    table.rows[0].height = Inches(row_height * 1.6)
    for column, text in enumerate(headers):
        _cell(table.cell(0, column), text, size=size, bold=True, fill='#E9ECEF',
              align=PP_ALIGN.LEFT if column < 3 else PP_ALIGN.RIGHT)
        table.cell(0, column).text_frame.word_wrap = True
    scale = max((abs(value) for row in rows for value in [row['delta'], *(
        ((row.get('environments') or {}).get(name) or {}).get('delta') for name in environments)] if value is not None),
        default=0)
    for index, row in enumerate(rows, start=1):
        category = row.get('kind') == 'category'
        fill = '#F1F4F7' if category else '#FFFFFF'
        _cell(table.cell(index, 0), row['service'].upper(), size=size, bold=category, fill=fill)
        _cell(table.cell(index, 1), str(row.get('category') or ' '), size=size, bold=category, fill=fill)
        kpi = f"{row.get('kpi') or ''} · methodology changed" if category else str(row.get('kpi') or '')
        _cell(table.cell(index, 2), kpi, size=size, bold=category, fill=fill)
        if row.get('in_category'):
            table.cell(index, 2).margin_left = Inches(.14)
        values = [((row.get('environments') or {}).get(name) or {}).get('delta') for name in environments] + [row['delta']]
        for column, value in enumerate(values, start=3):
            if row.get('in_category'):
                _cell(table.cell(index, column), '—', size=size, color='#7A8A96', fill=fill, align=PP_ALIGN.RIGHT)
            else:
                _cell(table.cell(index, column), _points(value, 2), size=size, bold=column == len(values) + 2,
                      fill=_delta_color(value, scale), align=PP_ALIGN.RIGHT)
    last = len(rows) + 1
    table.cell(last, 0).merge(table.cell(last, 2))
    _cell(table.cell(last, 0), 'Scoring Points Gap:', size=size + 2, bold=True, fill='#FFFFFF', align=PP_ALIGN.RIGHT)
    totals = [(comparison.get('environment_deltas') or {}).get(name) or 0.0 for name in environments] + [comparison['total_delta']]
    for column, total in enumerate(totals, start=3):
        _cell(table.cell(last, column), f'{total:+,.2f}', size=size + (2 if column == len(totals) + 2 else 0), bold=True,
              color=LOSS_COLOR if total < 0 else WIN_COLOR, fill='#FFFFFF', align=PP_ALIGN.RIGHT)
    if note:
        table.cell(last + 1, 0).merge(table.cell(last + 1, len(widths) - 1))
        table.rows[last + 1].height = Inches(row_height * 1.6)
        _cell(table.cell(last + 1, 0), note, size=size, color='#4A5B65', fill='#FFFFFF')
        table.cell(last + 1, 0).text_frame.word_wrap = True


def _comparison_table(slide, comparison: dict[str, Any], *, left: float, width: float) -> None:
    rows = comparison['rows']
    # Under the total, what the comparison says when categories changed methodology between its campaigns.
    note = comparison_note(comparison)
    top = 2.2
    row_height = min(.2, (7.05 - top) / (len(rows) + 2.6 + (1.6 if note else 0)))
    size = 7 if row_height >= .17 else 6
    widths = [.58, .8, width - .58 - .8 - 4 * .55 - .62, .55, .55, .55, .55, .62]
    heading = slide.shapes.add_textbox(Inches(left), Inches(1.84), Inches(width), Inches(.3))
    # The operator in its colour, with a rule of its colour under it.
    color = comparison.get('color') if str(comparison.get('color') or '').startswith('#') else '#17232D'
    runs = [(comparison['label'], True, color)] + ([(f" · {comparison['title']}", False, '#17232D')] if comparison['title'] else [])
    _write_runs(heading.text_frame, runs, size=12, color='#17232D')
    heading.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
    rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left), Inches(2.14), Inches(width), Inches(.045))
    rule.fill.solid()
    rule.fill.fore_color.rgb = _rgb(color)
    rule.line.fill.background()
    rule.name = 'Scoring Campaign Comparison Rule'
    shape, table = _table(slide, len(rows) + 2 + bool(note), len(widths), left, top, width, row_height, widths)
    shape.name = 'Scoring Campaign Comparison Table'
    previous, latest = comparison['previous_campaign'], comparison['latest_campaign']
    headers = ['Service', 'Category', 'KPI', f'{previous}\nKPI value', f'{previous}\nPoints', f'{latest}\nKPI value',
               f'{latest}\nPoints', 'Δ Points']
    table.rows[0].height = Inches(row_height * 1.6)
    for column, text in enumerate(headers):
        _cell(table.cell(0, column), text, size=size, bold=True, fill='#E9ECEF',
              align=PP_ALIGN.LEFT if column < 3 else PP_ALIGN.RIGHT)
        table.cell(0, column).text_frame.word_wrap = True
    scale = max((abs(row['delta']) for row in rows if row['delta'] is not None), default=0)
    for index, row in enumerate(rows, start=1):
        # A category whose methodology changed is one row with the points of all its KPIs, which follow it without a Δ.
        category = row.get('kind') == 'category'
        fill = '#F1F4F7' if category else '#FFFFFF'
        _cell(table.cell(index, 0), row['service'].upper(), size=size, bold=category, fill=fill)
        _cell(table.cell(index, 1), str(row.get('category') or ' '), size=size, bold=category, fill=fill)
        kpi = f"{row.get('kpi') or ''} · methodology changed" if category else str(row.get('kpi') or '')
        _cell(table.cell(index, 2), kpi, size=size, bold=category, fill=fill)
        if row.get('in_category'):
            table.cell(index, 2).margin_left = Inches(.14)
        for column, key, digits in ((3, 'previous_value', 2), (4, 'previous_points', 2),
                                    (5, 'latest_value', 2), (6, 'latest_points', 2)):
            # (A category has no KPI value: a space, since LibreOffice draws an empty cell as tall as its default text.)
            text = ' ' if category and key.endswith('_value') else _points(row[key], digits)
            _cell(table.cell(index, column), text, size=size, bold=category, fill=fill, align=PP_ALIGN.RIGHT)
        if row.get('in_category'):
            _cell(table.cell(index, 7), '—', size=size, color='#7A8A96', fill=fill, align=PP_ALIGN.RIGHT)
        else:
            _cell(table.cell(index, 7), _points(row['delta'], 2), size=size, bold=True,
                  fill=_delta_color(row['delta'], scale), align=PP_ALIGN.RIGHT)
    last = len(rows) + 1
    table.cell(last, 0).merge(table.cell(last, 6))
    _cell(table.cell(last, 0), 'Scoring Points Gap:', size=size + 2, bold=True, fill='#FFFFFF', align=PP_ALIGN.RIGHT)
    total = comparison['total_delta']
    _cell(table.cell(last, 7), f'{total:+,.2f}', size=size + 2, bold=True,
          color=LOSS_COLOR if total < 0 else WIN_COLOR, fill='#FFFFFF', align=PP_ALIGN.RIGHT)
    if note:
        table.cell(last + 1, 0).merge(table.cell(last + 1, 7))
        table.rows[last + 1].height = Inches(row_height * 1.6)
        _cell(table.cell(last + 1, 0), note, size=size, color='#4A5B65', fill='#FFFFFF')
        table.cell(last + 1, 0).text_frame.word_wrap = True


def add_campaign_comparison_slides(presentation, comparisons: list[dict[str, Any]], *, scoring_label: str,
                                   subtitle: str, new_slide: Callable, scope: ScopeLabels | None = None,
                                   split_by_environment: bool = False,
                                   environment_labels: dict[str, str] | None = None) -> None:
    """Each operator's KPI points in the two latest campaigns, two comparisons per slide; ``split_by_environment``:
    those of All Environments with the Δ Points of each environment instead of the values and points (ticket #236)."""
    selected = comparisons[:MAX_COMPARISONS]
    for start in range(0, len(selected), 2):
        pair = selected[start:start + 2]
        first = pair[0]
        slide = new_slide(presentation, f'{scoring_label} Campaign Comparison',
                          f"{_with_scope(subtitle, scope)} · {first['previous_campaign']} → {first['latest_campaign']}")
        split = split_by_environment and any(_comparison_environments(comparison) for comparison in pair)
        intro = slide.shapes.add_textbox(Inches(.45), Inches(1.52), Inches(12.4), Inches(.3))
        _write(intro.text_frame, [(
            'Δ Points of each environment and in total (latest minus previous campaign, the environments adding up to '
            'All Environments), from the largest loss to the largest gain.' if split else
            'KPI values and scoring points of the two latest campaigns; Δ Points is the latest minus the previous '
            'campaign, from the largest loss to the largest gain.', 9, False, '#4A5B65')])
        intro.text_frame.margin_left = 0
        width = 6.15 if len(pair) == 2 else 8.0
        lefts = [.45, 6.78] if len(pair) == 2 else [2.65]
        for comparison, left in zip(pair, lefts):
            environments = _comparison_environments(comparison) if split_by_environment else []
            if environments:
                _comparison_split_table(slide, comparison, environments, environment_labels or {}, left=left, width=width)
            else:
                _comparison_table(slide, comparison, left=left, width=width)


MAX_SUMMARY_AREAS = 6
MAX_SUMMARY_SLIDES = 4
NATIONAL_FILL = '#FFF4D6'
AREA_FILLS = ('#FFFFFF', '#F2F3F5')


def _summary_number(value: float | None, *, signed: bool = False) -> str:
    if value is None:
        return '—'
    return f'{value:+,.1f}' if signed else f'{value:,.1f}'


def _signed_color(value: float | None) -> str:
    if value is None or round(value, 1) == 0:
        return '#4A5B65'
    return WIN_COLOR if value > 0 else LOSS_COLOR


# National, the Regions or Clusters of the breakdown and the cities, as on the page.
AREA_CATEGORY_COLORS = {0: '#B07400', 1: '#1450A8', 2: '#8E3FB5'}


def _area_summary_table(slide, summary: dict[str, Any], areas: list[dict[str, Any]], *, left: float,
                        width: float) -> bool:
    """The score of each operator per area, with its GAP to the best of the area (results of before: to the reference)
    and its change from the previous campaign."""
    from src.modules.scoring.scoring_area_summary import area_category
    from src.modules.scoring.scoring_insights import _display
    from src.modules.scoring.scoring_pptx_scorecard import border
    latest, previous = summary['latest_campaign'], summary['previous_campaign']
    to_best = summary.get('gap_to') == 'best'
    reference = 'best' if to_best else summary.get('reference_label') or 'reference'
    leader = 'is_best' if to_best else 'is_reference'
    headers = ['Area', 'Operator', f"Score\n{_display('Campaign', latest)}" if latest else 'Score']
    if previous:
        headers.append(f"Δ vs\n{_display('Campaign', previous)}")
    headers.append(f'Δ vs\n{reference}')
    fixed = [1.0] * (len(headers) - 2)
    names = (width - sum(fixed)) / 2
    widths = [names, names, *fixed]
    count = sum(len(area['rows']) for area in areas)
    top, header_height = 1.95, .46
    row_height = min(.3, (6.8 - top - header_height) / max(1, count))
    size = 10 if row_height >= .3 else 9 if row_height >= .26 else 8
    shape, table = _table(slide, count + 1, len(headers), left, top, width, row_height, widths)
    shape.name = 'Scoring Area Summary Table'
    table.rows[0].height = Inches(header_height)
    for column, text in enumerate(headers):
        _cell(table.cell(0, column), text, size=size, bold=True, fill='#E9ECEF',
              align=PP_ALIGN.LEFT if column < 2 else PP_ALIGN.CENTER)
        table.cell(0, column).text_frame.word_wrap = True
    incomplete = False
    row = 1
    previous_category = None
    for index, area in enumerate(areas):
        fill = NATIONAL_FILL if area['kind'] == 'National' else AREA_FILLS[index % 2]
        first = row
        # National, the Regions or Clusters, then the cities, each in its colour with a thick rule between them.
        category = area_category(area)
        new_category = previous_category is not None and category != previous_category
        previous_category = category
        for item in area['rows']:
            color = item.get('color') or '#263746'
            marker = '' if item['complete'] else '*'
            incomplete = incomplete or not item['complete']
            _cell(table.cell(row, 1), item['label'], size=size, bold=bool(item.get(leader)), color=color, fill=fill)
            _cell(table.cell(row, 2), _summary_number(item['points']) + marker, size=size, bold=True, color=color,
                  fill=fill, align=PP_ALIGN.CENTER)
            values = ([item['delta']] if previous else []) + [None if item.get(leader) else item['gap']]
            for offset, value in enumerate(values, start=3):
                last = offset == len(headers) - 1
                if last and item.get(leader) and to_best:
                    _cell(table.cell(row, offset), 'BEST', size=size, bold=True, color='#1F7A3D', fill=fill, align=PP_ALIGN.CENTER)
                    continue
                _cell(table.cell(row, offset), '' if item.get(leader) and last
                      else _summary_number(value, signed=True), size=size, color=_signed_color(value), fill=fill,
                      align=PP_ALIGN.CENTER)
            row += 1
        if row - 1 > first:
            table.cell(first, 0).merge(table.cell(row - 1, 0))
        _cell(table.cell(first, 0), area['label'], size=size + 1, bold=True, fill=fill, color=AREA_CATEGORY_COLORS[category])
        if new_category:
            for column in range(len(headers)):
                border(table.cell(first, column), 'lnT', '#5B6B78', 2.5)
        table.cell(first, 0).vertical_anchor = MSO_ANCHOR.TOP
        table.cell(first, 0).margin_top = Inches(.04)
    return incomplete


def _area_summary_chart(slide, area: dict[str, Any], campaigns: list[str], *, left: float, top: float,
                        width: float, height: float, low: float, high: float, unit: float) -> None:
    """The points of each operator of one area in every campaign."""
    from src.modules.scoring.scoring_insights import _display
    heading = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(.26))
    _write(heading.text_frame, [(area['label'], 10, True, TITLE_BLUE)])
    data = CategoryChartData()
    data.categories = [_display('Campaign', campaign) for campaign in campaigns]
    for item in area['rows']:
        data.add_series(item['label'], item['trend'])
    chart_shape = slide.shapes.add_chart(XL_CHART_TYPE.LINE_MARKERS, Inches(left), Inches(top + .22), Inches(width),
                                         Inches(height - .22), data)
    chart_shape.name = f'Scoring Area Summary Chart {area["label"]}'
    chart = chart_shape.chart
    chart.has_legend = False
    chart.font.name = _FONT
    chart.font.size = Pt(7)
    chart.value_axis.minimum_scale = low
    chart.value_axis.maximum_scale = high
    chart.value_axis.major_unit = unit
    chart.value_axis.tick_labels.number_format = '0'
    chart.value_axis.tick_labels.number_format_is_linked = False
    chart.value_axis.major_gridlines.format.line.color.rgb = _rgb('#E3E6E9')
    chart.value_axis.format.line.fill.background()
    chart.category_axis.major_tick_mark = XL_TICK_MARK.NONE
    chart.category_axis.format.line.color.rgb = _rgb('#BFC6CC')
    # The plot keeps a fixed place in the chart (room on the right for the scores), so the labels can be kept apart.
    _plot_layout(chart, AREA_PLOT)
    chart_height = height - .22
    label_span = (high - low) * AREA_LABEL_HEIGHT_PT / (chart_height * 72 * AREA_PLOT[3])
    sides = _point_label_sides([{'points': item['trend']} for item in area['rows']], label_span)
    ends: list[tuple[int, float, Any]] = []
    for index, (plot_series, item) in enumerate(zip(chart.series, area['rows'])):
        color = item.get('color') or FALLBACK_COLORS[index % len(FALLBACK_COLORS)]
        plot_series.smooth = False
        plot_series.format.line.color.rgb = _rgb(color)
        plot_series.format.line.width = Pt(1.75)
        if item.get('dashed'):
            plot_series.format.line.dash_style = MSO_LINE_DASH_STYLE.DASH
        plot_series.marker.size = 4
        plot_series.marker.format.fill.solid()
        plot_series.marker.format.fill.fore_color.rgb = _rgb('#FFFFFF' if item.get('dashed') else color)
        plot_series.marker.format.line.color.rgb = _rgb(color)
        # The latest points labelled at the end of each line, as the Crowd charts do, and every other point with its score.
        last = max((position for position, value in enumerate(item['trend']) if value is not None), default=None)
        if last is None:
            continue
        for position, value in enumerate(item['trend'][:last]):
            if value is None:
                continue
            point_label = plot_series.points[position].data_label
            point_label.position = sides[(index, position)]
            point_label.text_frame.text = f'{value:,.0f}'
            for paragraph in point_label.text_frame.paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(6)
                    run.font.bold = True
                    run.font.color.rgb = _rgb(color)
        label = plot_series.points[last].data_label
        label.position = XL_DATA_LABEL_POSITION.RIGHT
        label.text_frame.text = f"{item['trend'][last]:,.0f}"
        for paragraph in label.text_frame.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(7)
                run.font.bold = True
                run.font.color.rgb = _rgb(color)
        ends.append((last, item['trend'][last], label))
    # The scores at the end of the lines (of the same campaign) moved apart so they never overlap.
    _spread_labels(ends, low, high, AREA_PLOT, chart_height=chart_height, label_height=AREA_LABEL_HEIGHT_PT)


def add_area_summary_slides(presentation, summaries: list[dict[str, Any]], *, scoring_label: str, subtitle: str,
                            new_slide: Callable) -> None:
    """The National scoring next to the chosen cities and each area: a table with each operator's score,
    its change from the previous campaign and its GAP to the reference, and with several campaigns a
    trend chart per area, up to six areas per slide.
    """
    for summary in summaries:
        areas = summary['areas']
        pages = [areas[start:start + MAX_SUMMARY_AREAS]
                 for start in range(0, len(areas), MAX_SUMMARY_AREAS)][:MAX_SUMMARY_SLIDES]
        campaigns = summary['campaigns']
        trend = len(campaigns) >= 2
        values = [value for area in areas for item in area['rows'] for value in item['trend'] if value is not None]
        # The same scale in every chart, in round steps.
        lowest, highest = min(values, default=0), max(values, default=1)
        padding = max(1.0, (highest - lowest) * .15)
        unit = next((step for step in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500)
                     if step * 5 >= highest - lowest + 2 * padding), 1000)
        low = floor((lowest - padding) / unit) * unit
        high = ceil((highest + padding) / unit) * unit
        for number, page in enumerate(pages, start=1):
            suffix = f' · {number}/{len(pages)}' if len(pages) > 1 else ''
            slide = new_slide(presentation, f'{scoring_label} Trends — National & Country Areas', subtitle + suffix)
            width = 6.3 if trend else 8.4
            incomplete = _area_summary_table(slide, summary, page, left=.45 if trend else 2.45, width=width)
            split = summary.get('time_split') or 'Campaign'
            period = ('every selected CDR aggregated' if split == 'All'
                      else 'per campaign' if split == 'Campaign' else f'{split.lower()} periods of the test start time')
            notes = ['Each area is scored with its own measurements, as the National scoring is: the area scores are '
                     'not shares of the National points',
                     f'time split: {period}',
                     f"maximum scoring: {_points(summary['maximum'])} points"
                     + (' (environments without measurements in an area are scaled)' if summary['scaled'] else '')]
            if incomplete:
                notes.append('* incomplete KPI coverage')
            intro = slide.shapes.add_textbox(Inches(.45), Inches(1.5), Inches(12.4), Inches(.36))
            details = ' · '.join(notes[1:])
            _write(intro.text_frame, [(f'{notes[0]}. {details[:1].upper()}{details[1:]}.', 9, False, '#4A5B65')])
            intro.text_frame.margin_left = 0
            if trend:
                columns = 2
                rows = ceil(len(page) / columns)
                gap = .12
                chart_left, chart_top, chart_width, chart_height = 6.95, 1.95, 5.95, 4.9
                cell_width = (chart_width - gap) / columns
                cell_height = (chart_height - gap * (rows - 1)) / rows
                for index, area in enumerate(page):
                    _area_summary_chart(slide, area, campaigns,
                                        left=chart_left + (index % columns) * (cell_width + gap),
                                        top=chart_top + (index // columns) * (cell_height + gap),
                                        width=cell_width, height=cell_height, low=low, high=high, unit=unit)
                legend = list(summary['operators'].values())
                step = min(1.35, chart_width / max(1, len(legend)))
                for index, style in enumerate(legend):
                    key_left = chart_left + index * step
                    _box(slide, key_left, 6.98, .14, .14, style.get('color') or FALLBACK_COLORS[index % len(FALLBACK_COLORS)])
                    key = slide.shapes.add_textbox(Inches(key_left + .18), Inches(6.94), Inches(step - .2), Inches(.24))
                    _write(key.text_frame, [(style['label'], 8, False, '#4A5B65')])
                    key.text_frame.margin_left = 0


MAX_LOSS_BARS = 30
MAX_LOSS_MAPS = 8


def _loss_ramp() -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """The scale of the points lost of the active theme (yellow to red in NetCheck)."""
    low, high = active_theme().get('loss_ramp') or ('#F9D65C', '#C8102E')
    return tuple(int(low[index:index + 2], 16) for index in (1, 3, 5)), tuple(int(high[index:index + 2], 16) for index in (1, 3, 5))


def _loss_color(ratio: float) -> tuple[int, int, int]:
    ratio = max(0.0, min(1.0, ratio))
    low_color, high_color = _loss_ramp()
    return tuple(round(low + (high - low) * ratio) for low, high in zip(low_color, high_color))


def render_points_loss_map(areas: list[dict[str, Any]], background: list[list[float]], *,
                           width: int = 1500, height: int = 1300, labels: int = 12) -> bytes:
    """PNG map: the test locations in grey, each place as a bubble and each route as dots, coloured by points lost."""
    from io import BytesIO
    from math import cos, radians, sqrt
    from PIL import Image, ImageDraw, ImageFont

    coordinates = [(lat, lon) for lat, lon in background]
    for area in areas:
        if area.get('latitude') is not None:
            coordinates.append((area['latitude'], area['longitude']))
        coordinates.extend((lat, lon) for lat, lon in area.get('route') or [])
    image = Image.new('RGB', (width, height), (255, 255, 255))
    if not coordinates:
        output = BytesIO()
        image.save(output, format='PNG')
        return output.getvalue()
    latitudes = [lat for lat, _lon in coordinates]
    longitudes = [lon for _lat, lon in coordinates]
    scale_x = cos(radians(sum(latitudes) / len(latitudes)))
    min_x, max_x = min(longitudes) * scale_x, max(longitudes) * scale_x
    min_y, max_y = min(latitudes), max(latitudes)
    margin = 60
    span = max(max_x - min_x, 1e-6) / (width - 2 * margin), max(max_y - min_y, 1e-6) / (height - 2 * margin)
    unit = max(span)
    offset_x = (width - (max_x - min_x) / unit) / 2
    offset_y = (height - (max_y - min_y) / unit) / 2

    def project(lat: float, lon: float) -> tuple[float, float]:
        return offset_x + (lon * scale_x - min_x) / unit, height - offset_y - (lat - min_y) / unit

    draw = ImageDraw.Draw(image)
    for lat, lon in background:
        x, y = project(lat, lon)
        draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(214, 220, 226))
    peak = max((area['points'] for area in areas), default=0) or 1
    for area in sorted(areas, key=lambda item: item['points']):
        color = _loss_color(area['points'] / peak)
        if area.get('kind') == 'route' and area.get('route'):
            for lat, lon in area['route']:
                x, y = project(lat, lon)
                draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill=color)
        elif area.get('latitude') is not None:
            x, y = project(area['latitude'], area['longitude'])
            radius = 8 + 34 * sqrt(area['points'] / peak)
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color, outline=(255, 255, 255), width=3)
    try:
        font = ImageFont.truetype('Arial.ttf', 26)
    except OSError:
        font = ImageFont.load_default()
    places = [area for area in areas if area.get('kind') != 'route' and area.get('latitude') is not None]
    for area in places[:labels]:
        x, y = project(area['latitude'], area['longitude'])
        radius = 8 + 34 * sqrt(area['points'] / peak)
        draw.text((x + radius + 6, y - 14), area['name'], fill=(23, 35, 45), font=font,
                  stroke_width=3, stroke_fill=(255, 255, 255))
    output = BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def _ring_centroid(ring: list[list[float]]) -> tuple[float, float, float]:
    """Area and centroid (longitude, latitude) of one ring (shoelace formula)."""
    area = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        cross = x1 * y2 - x2 * y1
        area += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    if abs(area) < 1e-12:
        return 0.0, ring[0][0], ring[0][1]
    return abs(area) / 2, cx / (3 * area), cy / (3 * area)


def render_points_loss_choropleth(boundaries: dict[str, list[list[list[float]]]], values: dict[str, float], *,
                                  height: int = 1300, labels: int = 8, label_room: int = 420,
                                  places: list[tuple[str, str]] | None = None,
                                  outlines: list[list[list[float]]] | None = None) -> bytes:
    """PNG map: every polygon of the layer, those with losses coloured by the points lost.

    The areas that lose most are labelled, or ``places`` (a label and the area it is drawn on).
    """
    from io import BytesIO
    from math import cos, radians
    from PIL import Image, ImageDraw, ImageFont

    rings = [(name, ring) for name, polygons in boundaries.items() for ring in polygons if len(ring) > 2]
    longitudes = [x for _name, ring in rings for x, _y in ring]
    latitudes = [y for _name, ring in rings for _x, y in ring]
    if not rings:
        image = Image.new('RGB', (height, height), (255, 255, 255))
        output = BytesIO()
        image.save(output, format='PNG')
        return output.getvalue()
    west, east, south, north = min(longitudes), max(longitudes), min(latitudes), max(latitudes)
    scale_x = cos(radians((south + north) / 2))
    margin = 30
    unit = (north - south) / (height - 2 * margin) or 1e-6
    # Room on the right for the labels of the areas near the east coast.
    width = max(int((east - west) * scale_x / unit) + 2 * margin + label_room, height // 3)
    image = Image.new('RGB', (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)

    def project(x: float, y: float) -> tuple[float, float]:
        return margin + (x - west) * scale_x / unit, height - margin - (y - south) / unit

    # The outlines of the countries, in grey under their areas.
    for ring in outlines or []:
        if len(ring) > 2:
            draw.polygon([project(x, y) for x, y in ring], fill=(241, 243, 245), outline=(225, 228, 232))
    peak = max(values.values(), default=0) or 1
    floor_value = min((value for value in values.values() if value > 0), default=0)
    span = (peak - floor_value) or 1
    for name, ring in rings:
        value = values.get(name, 0)
        # When every area loses the same points, they all lose most: the strongest colour.
        fill = _loss_color((value - floor_value) / span if peak > floor_value else 1) if value > 0 else (234, 236, 239)
        draw.polygon([project(x, y) for x, y in ring], fill=fill, outline=(255, 255, 255))
    try:
        font = ImageFont.truetype('Arial.ttf', 30)
    except OSError:
        font = ImageFont.load_default()
    named = places if places is not None else [
        (name, name) for name, value in sorted(values.items(), key=lambda item: -item[1]) if value > 0]
    for label, name in named[:labels]:
        polygons = boundaries.get(name) or []
        if not polygons:
            continue
        _area, x, y = max((_ring_centroid(ring) for ring in polygons), key=lambda item: item[0])
        px, py = project(x, y)
        draw.ellipse((px - 5, py - 5, px + 5, py + 5), fill=(23, 35, 45))
        draw.text((px + 10, py - 16), label, fill=(23, 35, 45), font=font, stroke_width=3, stroke_fill=(255, 255, 255))
    output = BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def _loss_scale(slide, left: float, top: float, width: float, low: float, high: float, *, digits: int = 1) -> None:
    """Colour scale under the map, from the smallest to the largest loss of an area."""
    scale = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left + .55), Inches(top), Inches(width - 1.1), Inches(.13))
    scale.name = 'Scoring Points Lost Scale'
    scale.fill.gradient()
    scale.fill.gradient_angle = 0
    stops = scale.fill.gradient_stops
    stops[0].position, stops[1].position = 0, 1
    stops[0].color.rgb, stops[1].color.rgb = (RGBColor(*color) for color in _loss_ramp())
    scale.line.fill.background()
    scale.shadow.inherit = False
    for text, position, align in ((_points(low, digits), left, PP_ALIGN.RIGHT), (_points(high, digits), left + width - .5, PP_ALIGN.LEFT)):
        label = slide.shapes.add_textbox(Inches(position), Inches(top - .06), Inches(.5), Inches(.25))
        label.text_frame.margin_left = label.text_frame.margin_right = 0
        _write(label.text_frame, [(text, 8, False, '#6B7A85')], align=align)


def _loss_bars(slide, bars: list[dict[str, Any]], *, left: float, top: float, width: float, height: float,
               digits: int = 1) -> None:
    from pptx.chart.data import CategoryChartData

    data = CategoryChartData()
    data.categories = [area['name'] for area in reversed(bars)]
    data.add_series('Points lost', [round(area['points'], 2) for area in reversed(bars)])
    chart_shape = slide.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, Inches(left), Inches(top),
                                         Inches(width), Inches(height), data)
    chart_shape.name = 'Scoring Points Lost Bars'
    chart = chart_shape.chart
    chart.has_title = False
    chart.has_legend = False
    chart.font.name = _FONT
    chart.font.size = Pt(7 if len(bars) > 20 else 8)
    chart.value_axis.has_major_gridlines = True
    chart.value_axis.major_gridlines.format.line.color.rgb = _rgb('#E3E6E9')
    chart.value_axis.tick_labels.font.size = Pt(8)
    chart.category_axis.major_tick_mark = XL_TICK_MARK.NONE
    plot = chart.plots[0]
    plot.gap_width = 35
    plot.has_data_labels = True
    plot.data_labels.number_format = '0.' + '0' * digits if digits else '0'
    plot.data_labels.number_format_is_linked = False
    plot.data_labels.font.size = Pt(7)
    plot.data_labels.position = XL_DATA_LABEL_POSITION.OUTSIDE_END
    peak = max((area['points'] for area in bars), default=0) or 1
    low = min((area['points'] for area in bars), default=0)
    series = plot.series[0]
    for index, area in enumerate(reversed(bars)):
        point = series.points[index]
        point.format.fill.solid()
        point.format.fill.fore_color.rgb = RGBColor(*_loss_color((area['points'] - low) / ((peak - low) or 1)))


LOSS_FIELD_TITLES = {'Area': 'Map Area', 'City': 'City', 'Cluster': 'Cluster', 'Region': 'Region', 'Postal Code': 'Postal Code'}


def _short_environment(label: str) -> str:
    """The short name of an environment: the last word after its last " - " (Drive - Connecting Roads reads Roads)."""
    words = str(label).split(' - ')[-1].split()
    return words[-1] if words else str(label)


def add_points_loss_slides(presentation, maps: list[dict[str, Any]], background: list[list[float]], *,
                           scoring_label: str, subtitle: str, new_slide: Callable,
                           boundaries: Callable[[str], dict] | None = None,
                           environment_labels: dict[str, str] | None = None,
                           outlines: Callable[[str], list] | None = None, scope: ScopeLabels | None = None,
                           postal_only: bool = False, postal_note: str = '') -> None:
    """Points lost per area, like the NetCheck points-loss slides: a map and the areas that lose most.

    The main slide colours the map areas (the ITL3 areas in the UK, the workspace's Map Areas
    elsewhere) by the points of the city or Connecting Roads route that loses most among those
    measured in each one, as the web map does by default, and ranks the cities and routes; without
    map areas the cities are bubbles on the test locations. Clusters and Regions with polygons get
    their own slide. ``postal_only``: the slides of the Postal Codes instead (of the Saved Scorings that ask for them), with
    ``postal_note`` crediting their source.
    """
    boundaries = boundaries or (lambda _field: {})
    outlines = outlines or (lambda _field: [])
    by_series: dict[tuple, dict[str, dict[str, Any]]] = {}
    for item in maps:
        series = (item['operator'], tuple(sorted((key, str(value)) for key, value in item['context'].items())))
        by_series.setdefault(series, {})[item['field']] = item
    slides = []
    for fields in by_series.values():
        if postal_only:
            if fields.get('Postal Code') is not None and boundaries('Postal Code'):
                slides.append((fields['Postal Code'], 'Postal Code', fields['Postal Code']))
            continue
        city = fields.get('City')
        if city is not None:
            layer = fields.get('Area')
            slides.append((city, 'City', layer if layer is not None and boundaries('Area') else None))
        for field in ('Cluster', 'Region'):
            if fields.get(field) is not None and boundaries(field):
                slides.append((fields[field], field, fields[field]))
    for ranking, field, layer in slides[:MAX_LOSS_MAPS]:
        # Every place by its National points lost and, when the result counted the tests of each place and some have
        # enough of them, by the points it loses per 1,000 of its tests (the places with few tests left out).
        rated = any(area.get('rate') is not None for area in ranking['areas'] if area['name'] != 'Not specified')
        for per_tests in ((False, True) if rated else (False,)):
            _points_loss_slide(presentation, ranking, field, layer, per_tests, background,
                               scoring_label=scoring_label, subtitle=subtitle, new_slide=new_slide, boundaries=boundaries,
                               environment_labels=environment_labels, outlines=outlines, scope=scope, postal_note=postal_note)


def _points_loss_slide(presentation, ranking: dict[str, Any], field: str, layer: dict[str, Any] | None, per_tests: bool,
                       background: list[list[float]], *, scoring_label: str, subtitle: str, new_slide: Callable,
                       boundaries: Callable[[str], dict], environment_labels: dict[str, str] | None,
                       outlines: Callable[[str], list], scope: ScopeLabels | None, postal_note: str = '') -> None:
    """One slide of :func:`add_points_loss_slides`; ``per_tests`` ranks the places by the points they lose per 1,000
    of their tests instead of their National points lost."""
    from io import BytesIO

    if per_tests:
        # ``points`` holds the rate, so the map and the bars follow it; ``national`` the National points lost.
        ranking = {**ranking, 'areas': sorted(({**area, 'points': area['rate'], 'national': area['points']}
                                               for area in ranking['areas']
                                               if area.get('rate') is not None and area['name'] != 'Not specified'),
                                              key=lambda area: -area['points'])}
    context = _context_text(ranking['context'])
    level = LOSS_FIELD_TITLES.get(field, field)
    slide = new_slide(presentation, f"Points Lost per {level}{', per 1,000 tests' if per_tests else ''} — {ranking['label']}",
                      ' · '.join(part for part in (_with_scope(subtitle, scope, ranking['context']), context) if part))
    bars = [area for area in ranking['areas'] if area['name'] != 'Not specified'][:MAX_LOSS_BARS]
    # All environments: each city or route names the environments where it loses points (not per Region or Cluster).
    labels = environment_labels or {}
    bars = [{**area, 'name': f"{area['name']} ({', '.join(_short_environment(labels.get(name, name)) for name in area['environments'])})"}
            if area.get('environments') and field == 'City' else area for area in bars]
    share = sum(area.get('national', area['points']) for area in bars) / ranking['total'] if ranking['total'] else 0
    plural = {'City': 'cities and routes', 'Cluster': 'clusters', 'Region': 'regions', 'Postal Code': 'postal codes'}.get(field, 'areas')
    by_rows = layer is not None and layer['field'] == 'Area' and field == 'City'
    area_label = LOSS_FIELD_TITLES.get((layer or {}).get('field'), 'area').lower()
    map_text = f"The map colours each {area_label} by the National points " if layer is not None else 'The map shows where '
    # The operator, large and in its colour, above the map and the ranking.
    heading = slide.shapes.add_textbox(Inches(.45), Inches(1.35), Inches(12.4), Inches(.5))
    heading.name = 'Scoring Points Lost Operator'
    _write(heading.text_frame, [(str(ranking['label']), 24, True, ranking.get('color') or '#17232D')])
    intro = slide.shapes.add_textbox(Inches(.45), Inches(1.85), Inches(12.4), Inches(.5))
    intro.text_frame.word_wrap = True
    _write_runs(intro.text_frame, [
        (map_text, False, None), (ranking['label'], True, ranking.get('color') or None),
        (' loses per 1,000 tests in the city or route that loses most per 1,000 tests among those measured in it. ' if by_rows
         else ' loses per 1,000 of its tests. ' if layer is not None else ' loses most National points per 1,000 tests. ', False, None),
        (f'The {len(bars)} {plural} listed', True, None),
        (f" ({ranking.get('rate_minimum') or 0:,} tests or more) hold ", False, None), (f'{share * 100:.0f}%', True, None),
        (' of its ', False, None), (f"{_points(ranking['total'], 1)} {scoring_label} points", True, None), (' lost.', False, None),
    ] if per_tests else [
        (map_text, False, None), (ranking['label'], True, ranking.get('color') or None),
        # The points lost and the share of the listed rows are bold, as on the web page.
        *([(' loses in the city or route that loses most among those measured in it (', False, None),
           (f"{_points(ranking['total'], 1)} {scoring_label} points", True, None),
           (' of its National score lost in total). ', False, None)]
          if by_rows else
          [(' loses in it (', False, None), (f"{_points(ranking['total'], 1)} {scoring_label} points", True, None),
           (' of its National score lost in total). ', False, None)] if layer is not None
          else [(f' loses its National {scoring_label} points (', False, None), (_points(ranking['total'], 1), True, None),
                (' in total). ', False, None)]),
        (f'The {len(bars)} {plural} listed', True, None),
        (' account for ', False, None), (f'{share * 100:.0f}%', True, None), (' of them.', False, None),
    ], size=11, color='#17232D')
    # The points of the operator's National score lost in the tests of each place (they add up to its National loss),
    # not the score of each place on its own tests, which the National & Geographical Areas Trends show.
    national = slide.shapes.add_textbox(Inches(6.55), Inches(6.98), Inches(6.35), Inches(.4))
    national.name = 'Scoring Points Lost National Note'
    national.text_frame.word_wrap = True
    _write_runs(national.text_frame, [
        ('Per 1,000 tests', True, None),
        (": the National points lost in the tests of each place per 1,000 of its Voice calls and Data tests, so a place "
         "does not rank high only because it was measured more.", False, None),
    ] if per_tests else [
        ('National points', True, None),
        (f": the part of {ranking['label']}'s National loss in the tests of each place (they add up to it), not the "
         "place's own score, which the National & Country Areas Trends show.", False, None),
        *([(f' Approximate areas, not official borders. {postal_note}', False, None)] if field == 'Postal Code' else []),
    ], size=8.5, color='#4A5B65')
    map_top, map_height, map_width = 2.35, 4.5, 6.0
    if layer is not None:
        # As the web map does by default: the points of the city or route that loses most among those
        # measured in each area.
        from src.modules.scoring.scoring_points_loss import row_area_links, row_area_values
        values = (row_area_values(ranking['areas']) if by_rows else
                  {area['name']: area['points'] for area in (ranking if layer['field'] == field else layer)['areas']
                   if area['name'] != 'Not specified'})
        # The cities and routes that lose most are labelled once, on their main area.
        if by_rows:
            links = row_area_links(ranking['areas'])
            places = [(area['name'], links[area['name']][0]) for area in ranking['areas'] if links.get(area['name'])]
        else:
            places = None
        image = render_points_loss_choropleth(boundaries(layer['field']), values, places=places,
                                              outlines=outlines(layer['field']))
    else:
        image = render_points_loss_map(ranking['areas'], background)
    from PIL import Image
    with Image.open(BytesIO(image)) as opened:
        ratio = opened.width / opened.height
    width = min(map_width, map_height * ratio)
    height = width / ratio
    picture = slide.shapes.add_picture(BytesIO(image), Inches(.45 + (map_width - width) / 2), Inches(map_top),
                                       Inches(width), Inches(height))
    picture.name = 'Scoring Points Lost Map'
    # The rates take the decimals their size needs (small rates two).
    peak = max((area['points'] for area in bars), default=0)
    digits = (2 if peak < 10 else 1 if peak < 100 else 0) if per_tests else 1
    _loss_bars(slide, bars, left=6.55, top=2.4, width=6.35, height=4.55, digits=digits)
    if layer is not None and values:
        positive = [value for value in values.values() if value > 0]
        _loss_scale(slide, .45, 6.95, map_width, min(positive), max(positive), digits=digits)
    else:
        legend = slide.shapes.add_textbox(Inches(.45), Inches(6.9), Inches(6.0), Inches(.3))
        legend.text_frame.margin_left = 0
        _write(legend.text_frame, [('Bubbles are cities and dots the Connecting Roads routes; colour and size grow '
                                    'with the points lost. Grey: test locations.', 8, False, '#6B7A85')])
