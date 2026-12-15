"""Expand only the slide repetitions declared by a Bundle Report."""
import json
from collections import defaultdict
from dataclasses import replace

import pandas as pd

from src.modules.cdr.column_names import campaign_sort_key
from src.modules.cdr_analysis.cdr_reporting import parse_catalog_filters, _apply_catalog_filters
from src.modules.ppt_designer.design_slides import row_format
from src.modules.reporting.report_template_modes import entry_for_nr_mode
from src.modules.reporting.report_layouts import grid_layout_name


def required_fields(plan, entries):
    fields = {c.column for c in parse_catalog_filters(plan['filters'])}
    for rule in plan['rules']:
        fields.update(rule['fields'])
        if rule['requires']:
            fields.add(rule['requires'])
        if rule['campaigns'] != 'all':
            fields.add('Campaign')
    for entry in entries:
        fields.update(c.column for c in parse_catalog_filters(entry.filters))
    return fields


def batches(values, size):
    group = []
    for value in values:
        if any(c in value for c in ';\r\n'):
            raise ValueError('A repetition value contains a filter separator.')
        single = any(c in value for c in ',()')
        if group and (single or len(group) >= size):
            yield group
            group = []
        if single:
            yield [value]
        else:
            group.append(value)
    if group:
        yield group


def combinations(frame, fields, size):
    if not fields:
        yield [], frame
        return
    field = fields[0]
    if field not in frame:
        raise ValueError(f'Unknown repetition field: {field}')
    values = frame[field].dropna().astype(str).str.strip()
    for group in batches(sorted(set(values) - {''}), size if len(fields) == 1 else 1):
        clause = f'{field} = {group[0]}' if len(group) == 1 else f'{field} IN ({", ".join(group)})'
        for rest, subset in combinations(frame.loc[values.index[values.isin(group)]], fields[1:], size):
            yield [clause, *rest], subset


def windows(frame, policy):
    if policy == 'all':
        yield frame, [], False
        return
    if 'Campaign' not in frame:
        raise ValueError('Campaign is required for the selected comparison.')
    labels = sorted(set(frame.Campaign.dropna().astype(str)) - {''}, key=campaign_sort_key)
    for count in ([1, 2] if policy == 'both' else [2 if policy == 'compare' else 1]):
        if len(labels) >= count:
            selected = labels[-count:]
            if any(set(value).intersection(',();\r\n') for value in selected):
                raise ValueError('Unsupported separator in campaign name.')
            yield frame.loc[frame.Campaign.astype(str).isin(selected)], [f'Campaign IN ({", ".join(selected)})'], count == 2


def available_rules(rules, frames):
    return any(not rule['requires'] or any(rule['requires'] in frame for frame in frames.values()) for rule in rules)


def grid_pages(columns):
    """Align the same mode across columns and leave missing combinations empty."""
    for start in range(0, len(columns), 4):
        chunk = columns[start:start + 4]
        modes = [m for m in ('NSA', 'SA', 'NSA vs SA', '') if any(m in cells for cells in chunk)]
        # Avoid stretching a single operator across a very short full-width strip.
        transpose = len(chunk) < len(modes)
        layout = grid_layout_name(len(chunk), len(modes)) if transpose else grid_layout_name(len(modes), len(chunk))
        page = []
        for y, mode in enumerate(modes):
            for x, cells in enumerate(chunk):
                if mode not in cells:
                    continue
                row, title, caption = cells[mode]
                meta = row_format(row)
                place = x * len(modes) + y if transpose else y * len(chunk) + x
                meta.update(id=f"{meta.get('id', 'chart')}-cell-{place}", place=place)
                for key in ('rect', 'slide_options', 'repeat'):
                    meta.pop(key, None)
                page.append(replace(row, layout=layout, chart_title=title, slide_subtitle=caption,
                                    format=json.dumps(meta, ensure_ascii=False)))
        yield page


def paginate(entries, frames, plan):
    slides = defaultdict(list)
    for entry in entries:
        slides[entry.slide].append(entry)
    result = []
    number = 0
    for rows in slides.values():
        first = rows[0]
        slide_id = row_format(first).get('slide') or str(first.slide)
        rules = [r for r in plan['rules'] if not r['slides'] or slide_id in r['slides']]
        if not first.structural_type and rules and not available_rules(rules, frames.get(first.source_kind, {})):
            continue
        if first.structural_type or not rules:
            if first.structural_type or not plan['only']:
                number += 1
                for row in rows:
                    filters = row.filters if row.structural_type else join(row.filters, plan['filters'])
                    result.append(replace(row, slide=number, filters=filters))
            continue
        sources = {row.source_kind for row in rows if row.source_kind}
        if len(sources) != 1 or first.source_kind not in frames:
            raise ValueError(f'Repetition requires a single CDR source on slide {slide_id}.')
        available = frames[first.source_kind]
        if not available:
            continue
        modes = available.items() if plan['separate'] else [('', pd.concat(available.values(), ignore_index=True))]
        # Match the same campaign window and field batch across modes before emitting a comparison.
        windows_by_rule = defaultdict(dict)
        for mode, frame in modes:
            if frame.empty or not available_rules(rules, {mode: frame}):
                continue
            conditions = {join(row.filters, plan['filters']) for row in rows if row.source_kind}
            indices = set()
            for filters in conditions:
                indices.update(_apply_catalog_filters(frame, replace(first, filters=filters), False, None).index)
            block = frame.loc[sorted(indices)]
            if block.empty:
                continue
            for index, rule in enumerate(rules):
                required = rule['requires']
                for sample, window, compare in windows(block, rule['campaigns']):
                    if required:
                        if required not in sample:
                            continue
                        sample = sample.loc[sample[required].notna() & sample[required].astype(str).str.strip().ne('')]
                        if sample.empty:
                            continue
                    windows_by_rule[index, compare][mode] = (sample, window)
        for (index, compare), parts in sorted(windows_by_rule.items()):
            rule = rules[index]
            selected = rows
            if rule.get('charts'):
                if not all(n.isdigit() and 1 <= int(n) <= len(rows) for n in rule['charts']):
                    raise ValueError(f'Check chart numbers for slide {slide_id}.')
                selected = [rows[int(n)-1] for n in rule['charts']]
            grid = rule.get('grid')
            panels = defaultdict(dict)
            combined = pd.concat([frame.assign(__mode=mode) for mode, (frame, _) in parts.items()], ignore_index=True)
            for group_index, (group, subset) in enumerate(combinations(combined, rule['fields'], rule['size'])):
                present = set(subset['__mode'])
                order = [m for m in ('NSA', 'SA', '') if m in present]
                if plan.get('compare_modes') and present == {'NSA', 'SA'}:
                    order.append('NSA vs SA')
                for mode in order:
                    if not grid:
                        number += 1
                    together = mode == 'NSA vs SA'
                    if together:
                        scope = []
                        labels = list(dict.fromkeys(value for _, window in parts.values()
                                                   for c in parse_catalog_filters(join(*window)) for value in c.values))
                        window = [f'Campaign IN ({", ".join(labels)})'] if labels else []
                    else:
                        scope = [f'NR Mode IN ({mode})'] if mode else []
                        window = parts[mode][1]
                    added = join(plan['filters'], *scope, *window, *group)
                    caption = ' · '.join(filter(None, [rule['label'], mode, *window, *group]))
                    for chart_index, row in enumerate(selected):
                        split = row.columns_split
                        legend = row.legend
                        if row.chart_type == 'CDF Line':
                            for dimension, enabled in [('NR Mode', together), ('Campaign', compare)]:
                                if enabled and dimension not in split.split(' × ') and dimension not in row.rows_split.split(' × '):
                                    split = ' × '.join(filter(None, [split, dimension]))
                                    legend = ', '.join(filter(None, [legend, dimension]))
                        item = replace(row, slide=number, filters=join(row.filters, added),
                                       slide_subtitle=caption or row.slide_subtitle,
                                       columns_split=split, legend=legend)
                        if together:
                            item = entry_for_nr_mode(item, 'NSA+SA')
                        if not grid:
                            result.append(item)
                            continue
                        label = ' · '.join(condition.split(' = ', 1)[-1] for condition in group)
                        title = ' · '.join(filter(None, [label, mode, '' if group else row.chart_title]))
                        key = chart_index if group else 0
                        column = group_index if group else chart_index
                        panels[key].setdefault(column, {})[mode] = (item, title, row.chart_title if group else '')
            for columns in panels.values():
                campaigns = list(dict.fromkeys(value for _, window in parts.values()
                                               for c in parse_catalog_filters(join(*window)) for value in c.values))
                for page in grid_pages(list(columns.values())):
                    number += 1
                    heading = ' · '.join(filter(None, [rule['label'], page[0].slide_subtitle, ', '.join(campaigns)]))
                    result.extend(replace(row, slide=number, slide_subtitle=heading or first.slide_subtitle)
                                  for row in page)
    return result


def join(*conditions):
    return '; '.join(c for c in conditions if c)


def distinguish_categories(payload, entry, styles=None):
    if entry.chart_type != 'CDF Line':
        return
    curves = payload.get('series', [])
    # CDF keys include both row and column dimensions, after hierarchy resolution.
    dimensions = payload.get('dimensions') or [[name] for axis in (getattr(entry, 'rows_split', ''), entry.columns_split)
                                              for name in axis.split(' × ') if name]
    names = [tuple(level) if isinstance(level, list) else (level,) for level in dimensions]
    labels = [level[0] if len(level) == 1 else '' for level in names]
    history = bool(labels and labels[-1] == 'Campaign' and 'NR Mode' not in labels)
    campaigns = sorted({s['key'][-1] for s in curves if s.get('key')}, key=campaign_sort_key) if history else []
    from colorsys import hls_to_rgb
    if styles is None:
        styles = {}
    for curve in curves:
        key = curve.get('key') or []
        if campaigns and key:
            previous = key[-1] != campaigns[-1]
            curve.update(width=2 if previous else 5, dash=[10, 6] if previous else [])
        category = tuple((names[i] if i < len(names) else (i,), value) for i, value in enumerate(key)
                         if i >= len(labels) or labels[i] not in ('Campaign', 'NR Mode'))
        if not category or not curve.get('colour'):
            continue
        scope = tuple(field for field, _ in category)
        palette = styles.setdefault(scope, {})
        if category not in palette:
            colour = curve['colour']
            used = set(palette.values())
            index = len(used)
            while colour in used:
                rgb = hls_to_rgb((.58 + (index - 1) * .618034) % 1, .41, .72)
                colour = '#%02X%02X%02X' % tuple(round(c * 255) for c in rgb)
                index += 1
            palette[category] = colour
        curve['colour'] = palette[category]
    legend = payload.get('legend', {}).get('items', [])
    by_label = {curve.get('legend_name'): curve for curve in curves}
    for index, item in enumerate(legend):
        curve = by_label.get(item.get('label'))
        if curve is None and len(legend) == len(curves):
            curve = curves[index]
        if curve:
            item.update({k: curve[k] for k in ('width', 'dash', 'colour') if k in curve})


def benchmark_summary(charts, models):
    """Show measured medians and sample counts without inferring a cause."""
    lines = []
    for index, entry in charts:
        if entry.kpi != 'Mean_Data_Rate':
            continue
        for curve in (models.get(index) or {}).get('series', []):
            stats = curve.get('stats') or {}
            if stats.get('p50') is None or not stats.get('n'):
                continue
            lines.append(f"{curve['legend_name']}   {stats['p50']:.1f} Mbps  (n={stats['n']:,})")
    return ['Median throughput', *lines] if lines else []


def benchmark_layout(slide, presentation, placements):
    """Reserve a left-hand commentary column beside the KPI grid."""
    from pptx.dml.color import RGBColor
    from pptx.util import Pt
    from pptx.enum.text import MSO_AUTO_SIZE

    note = next((s for s in slide.placeholders if s.placeholder_format.idx == 10 and s.has_text_frame), None)
    if note is None or not note.text.strip() or not placements:
        return placements
    width, height = presentation.slide_width, presentation.slide_height
    note.left, note.top = int(width * .02), int(height * .21)
    note.width, note.height = int(width * .29), int(height * .59)
    note.fill.solid()
    note.fill.fore_color.rgb = RGBColor.from_string('007EAC')
    note.text_frame.word_wrap = True
    note.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    for paragraph in note.text_frame.paragraphs:
        for run in paragraph.runs:
            run.font.color.rgb = RGBColor.from_string('FFFFFF')
            run.font.size = Pt(12 if len(note.text_frame.paragraphs) > 8 else 15)
    x0 = min(x for x, y, w, h in placements)
    y0 = min(y for x, y, w, h in placements)
    sx = width * .65 / (max(x+w for x, y, w, h in placements) - x0)
    sy = height * .74 / (max(y+h for x, y, w, h in placements) - y0)
    return [(int(width*.33 + (x-x0)*sx), int(height*.18 + (y-y0)*sy), int(w*sx), int(h*sy))
            for x, y, w, h in placements]
