"""Paginate the quarterly example by observed series, keeping the KPI grid intact."""
from collections import defaultdict
from dataclasses import replace

from src.modules.cdr.column_names import campaign_sort_key
from src.modules.cdr_analysis.cdr_reporting import parse_catalog_filters

TEMPLATE = 'E2E - NetCheck BMP Report'
TEMPLATES = (TEMPLATE, 'NetCheck E2E BMP Report', 'NetCheck E2E Quarterly')
BREAKDOWNS = {'RAT', 'Vendor', 'TMA_PCG_ME', 'TMA_SMF_PGW_IP', 'Serving_eMOCN_Scenario'}


def breakdown(entry):
    field = entry.columns_split.split(' × ')[0]
    if field in BREAKDOWNS and entry.rows_split == 'Operator' and entry.chart_type == 'CDF Line':
        return field
    return ''


def batches(groups, compact=False):
    """The bundle can combine categories because it marks them with distinct line styles."""
    page, seen = [], set()
    for value, operators in sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        full = (len(page) >= 4 or sum(len(groups[k]) for k in page) + len(operators) > 8) if compact else (
            bool(seen.intersection(operators)) or len(seen | operators) > 6)
        if page and (full or any(c in value for c in ',()')):
            yield page
            page, seen = [], set()
        page.append(value)
        seen.update(operators)
        if any(c in value for c in ',()'):
            yield page
            page, seen = [], set()
    if page:
        yield page


def report_rows(rows, frames, profile):
    """Choose benchmark chapters using the measurements available for this city and HTTP test."""
    first = rows[0]
    if first.structural_type:
        return rows
    field = breakdown(first)
    if profile == 'qbm2' and (field in {'RAT', 'TMA_PCG_ME'} or first.columns_split == 'NR Mode'):
        return []
    if profile == 'qbm3' and field in {'Vendor', 'Serving_eMOCN_Scenario', 'TMA_SMF_PGW_IP'}:
        return []
    filters = {c.column: c.values[0] for c in parse_catalog_filters(first.filters) if c.operator == '='}
    blocks = {}
    for mode, frame in frames.items():
        for key in ('Test_Name', 'Test_Result'):
            if key in filters and key in frame:
                frame = frame.loc[frame[key] == filters[key]]
        if not frame.empty:
            blocks[mode] = frame
    if not blocks or (first.columns_split == 'NR Mode' and len(blocks) < 2):
        return []
    if any('ETNA_' in row.kpi for row in rows):
        metric = 'ETNA_Max_Gap_Time_ms' if first.kpi.startswith('ETNA_') else 'ETNA_Flight_Size_P50_KB'
        if not any(metric in block and block[metric].notna().any() for block in blocks.values()):
            return []
    if first.columns_split == 'Campaign':
        mode = 'NSA' if 'NSA' in blocks else 'SA'
        if 'Campaign' not in blocks[mode] or blocks[mode].Campaign.nunique() < 2:
            return []
        return [replace(row, filters=f'{row.filters}; NR Mode IN ({mode})',
                        slide_subtitle=f'{mode} · Campaign evolution') for row in rows]
    if not field and first.columns_split != 'NR Mode' and first.chart_type == 'CDF Line' and len(blocks) > 1:
        # The QBM3 baseline is SA only. The adjacent mode comparison already includes both.
        blocks = {'SA': blocks['SA']}
        rows = [replace(row, filters=f'{row.filters}; NR Mode IN (SA)', columns_split='', legend='Operator',
                        slide_title=row.slide_title.replace('Transfer performance', 'SA transfer').replace('TCP performance', 'SA TCP'))
                for row in rows]
    # Keep one most recent campaign per mode outside the evolution charts.
    latest = []
    for block in blocks.values():
        if 'Campaign' in block:
            labels = [str(x) for x in block.Campaign.dropna().unique() if str(x).strip()]
            if labels:
                latest.append(max(labels, key=campaign_sort_key))
    if latest and all(not set(label).intersection(',();\r\n') for label in latest):
        condition = f'Campaign IN ({", ".join(dict.fromkeys(latest))})'
        return [replace(row, filters=f'{row.filters}; {condition}', slide_subtitle=' · '.join(dict.fromkeys(latest))) for row in rows]
    return rows


SPLIT_NAMES = {'Vendor': 'RAN vendor split', 'TMA_PCG_ME': 'PCG split', 'TMA_SMF_PGW_IP': 'PGW split',
               'Serving_eMOCN_Scenario': 'MOCN split', 'RAT': 'RAT'}


def benchmark_pages(slides, frames, profile):
    """Build independent city/test chapters. Rank campaigns before filtering on optional measurements."""
    result = []
    number = 0

    def emit(rows, title, subtitle, condition, split):
        nonlocal number
        if not rows:
            return
        number += 1
        columns = (len(rows) + 1) // 2
        layout = f'Title + 2 rows + {columns} columns + comments down'
        for row in rows:
            result.append(replace(row, slide=number, slide_title=title, slide_subtitle=subtitle,
                                  filters=f'{row.filters}; {condition}', layout=layout,
                                  rows_split='Operator', columns_split=split,
                                  legend='Operator' + (', ' + split.replace(' × ', ', ') if split else '')))

    tests = defaultdict(list)
    for rows in slides.values():
        first = rows[0]
        if first.structural_type:
            number += 1
            result.extend(replace(row, slide=number) for row in rows)
            continue
        if first.chart_type != 'CDF Line':
            continue
        test = next((c.values[0] for c in parse_catalog_filters(first.filters) if c.column == 'Test_Name'), '')
        if test:
            tests[test].append(rows)
    for mode in ('NSA', 'SA'):
        if mode not in frames or profile not in ('combined', mode.lower()):
            continue
        for test, groups in tests.items():
            block = frames[mode]
            for field, value in [('Test_Name', test), ('Test_Result', 'Completed')]:
                if field in block:
                    block = block.loc[block[field] == value]
            if block.empty:
                continue
            labels = sorted({str(v) for v in block.Campaign.dropna() if str(v).strip()},
                            key=campaign_sort_key)[-2:] if 'Campaign' in block else []
            if any(set(name).intersection(',();\r\n') for name in labels):
                raise ValueError('Unsupported separator in benchmark campaign name.')
            base = next((g for g in groups if 'Transfer performance' in g[0].slide_title), [])
            tcp = next((g for g in groups if 'TCP performance' in g[0].slide_title), [])
            city = groups[0][0].slide_title.rsplit(' · ', 1)[-1]
            prefix = f'{city} – {test} · {mode}'

            def scope(comparison):
                selected = labels[-comparison:]
                sample = block.loc[block.Campaign.astype(str).isin(selected)] if selected else block
                condition = f'NR Mode IN ({mode})'
                if selected:
                    condition += f'; Campaign IN ({", ".join(selected)})'
                subtitle = ' vs '.join(reversed(selected)) or mode
                split = 'Campaign' if comparison == 2 else ''
                chapter = 'Campaign evolution' if split else 'Latest campaign'
                return sample, condition, subtitle, split, chapter

            for comparison in ([1, 2] if len(labels) == 2 else [1]):
                sample, condition, subtitle, split, chapter = scope(comparison)
                metrics = list(base[:2])
                for row in tcp[2:]:
                    if row.kpi == 'ETNA_One_Way_Delay_P50_ms' and 'ETNA_Time_To_First_MB_s' in sample:
                        row = replace(row, kpi='ETNA_Time_To_First_MB_s', chart_title='Time to first MB (s)')
                    if row.kpi in sample and sample[row.kpi].notna().any():
                        metrics.append(row)
                metrics.extend(base[2:][:8 - len(metrics)])
                available = sum(row.kpi.startswith('ETNA_') for row in metrics)
                if available < 6:
                    subtitle += f' · ETNA coverage {available}/6 KPIs'
                emit(metrics, f'{prefix} · {chapter}', subtitle, condition, split)
            for comparison in ([1, 2] if len(labels) == 2 else [1]):
                sample, condition, subtitle, split, chapter = scope(comparison)
                for group in groups:
                    field = breakdown(group[0])
                    if not field or field not in sample or 'Operator' not in sample or len(group) > 4:
                        continue
                    panels = []
                    for operator, subset in sample.groupby('Operator', observed=True):
                        values = subset[field].dropna().astype(str).str.strip()
                        categories = sorted(set(values) - {'', '(blank)'})
                        for batch in batches({v: {operator} for v in categories}, compact=True):
                            if any(set(v).intersection(';\r\n') for v in [str(operator), *batch]):
                                raise ValueError(f'Unsupported separator in {field} filter.')
                            match = f'{field} = {batch[0]}' if len(batch) == 1 else f'{field} IN ({", ".join(batch)})'
                            panels.append((operator, match))
                    for start in range(0, len(panels), 2):
                        pair = panels[start:start + 2]
                        rows = [replace(row, chart_title=f'{operator} · {row.chart_title}',
                                        filters=f'{row.filters}; Operator = {operator}; {match}')
                                for row in group[:2] for operator, match in pair]
                        page = f' · {start//2+1}/{(len(panels)+1)//2}' if len(panels) > 2 else ''
                        title = f'{prefix} · {SPLIT_NAMES[field]} · {chapter}{page}'
                        emit(rows, title, subtitle, condition, field + (' × Campaign' if split else ''))
    return result


def paginate(entries, frames, profile=None):
    slides = defaultdict(list)
    for entry in entries:
        slides[entry.slide].append(entry)
    if profile in ('combined', 'nsa', 'sa'):
        return benchmark_pages(slides, frames, profile)
    result = []
    offset = 0
    for number, rows in slides.items():
        if profile:
            rows = report_rows(rows, frames, profile)
            if not rows:
                offset -= 1
                continue
        first = rows[0]
        field = breakdown(first)
        pages = []
        if field and all(breakdown(row) == field and row.filters == first.filters for row in rows):
            filters = {c.column: c.values[0] for c in parse_catalog_filters(first.filters) if c.operator == '='}
            for mode, frame in frames.items():
                if field not in frame or 'Operator' not in frame:
                    continue
                block = frame
                for key in ('Test_Name', 'Test_Result'):
                    if key in filters and key in block:
                        block = block.loc[block[key] == filters[key]]
                if profile:
                    for condition in parse_catalog_filters(first.filters):
                        if condition.column == 'Campaign' and 'Campaign' in block:
                            block = block.loc[block.Campaign.astype(str).isin(condition.values)]
                    block = block.loc[block[field].notna()]
                values = block[field].fillna('').astype(str).str.strip().replace('', '(blank)')
                counts = block.groupby(values, observed=True).Operator.agg(set).to_dict()
                if '!= (blank)' in first.filters:
                    counts.pop('(blank)', None)
                for batch in batches(counts, compact=bool(profile)):
                    pages.append((mode, batch))
        if not pages:
            if profile and field:
                offset -= 1
                continue
            result.extend(replace(row, slide=number + offset) for row in rows)
            continue
        for index, (mode, batch) in enumerate(pages):
            if any(set(value) & set(';\r\n') for value in batch):
                raise ValueError(f'Unsupported separator in {field} filter.')
            condition = f'{field} = {batch[0]}' if len(batch) == 1 else f'{field} IN ({", ".join(batch)})'
            subtitle = first.slide_subtitle.split(" · ")[0]
            if profile and 'Campaign' in frames[mode]:
                labels = set(frames[mode].Campaign.dropna().astype(str))
                subtitle = ', '.join(label for label in first.slide_subtitle.split(' · ') if label in labels) or mode
            caption = ', '.join(batch)
            if len(caption) > 40:
                caption = caption[:39] + '…'
            for row in rows:
                result.append(replace(row, slide=number + offset + index,
                                      slide_title=row.slide_title.replace('Radio technology', 'RAT').replace('FDFS HTTP ', 'FDFS ').replace('FDTT http ', 'FDTT '),
                                      slide_subtitle=f'{mode} · {caption} · {index + 1}/{len(pages)} · {subtitle}',
                                      filters=f'{row.filters}; NR Mode IN ({mode}); {condition}',
                                      columns_split=field, legend=f'Operator, {field}'))
        offset += len(pages) - 1
    return result


def distinguish_categories(payload, entry):
    """Use the same category stroke across KPIs, including when a KPI lacks a series."""
    from src.modules.cdr_analysis.cdr_reporting import CDF_COMPARISON_LINE_DASHES
    if entry.chart_type != 'CDF Line':
        return
    field = breakdown(entry)
    curves = payload.get('series', [])
    history = 'Campaign' in entry.columns_split
    categories = list(dict.fromkeys(s['key'][1] for s in curves if field and len(s['key']) > 1))
    campaigns = sorted({s['key'][-1] for s in curves if history and s['key']}, key=campaign_sort_key)
    styles = dict(zip(categories, CDF_COMPARISON_LINE_DASHES))
    palette = ['#1765AB', '#D84336', '#00876C', '#814DB5']
    by_label = {}
    for series in curves:
        key = series.get('key') or []
        if history and key:
            previous = key[-1] != campaigns[-1]
            series['width'] = 2 if previous else 5
            series['dash'] = [10, 6] if previous else []
            if field and len(key) > 1:
                series['colour'] = palette[categories.index(key[1]) % len(palette)]
        elif field and len(key) > 1:
            if any(c.column == 'Operator' for c in parse_catalog_filters(entry.filters)):
                series['dash'] = []
                series['colour'] = palette[categories.index(key[1]) % len(palette)]
            else:
                series['dash'] = list(styles.get(key[1], ()))
        elif entry.columns_split != 'NR Mode' or len({s['key'][-1] for s in curves if s['key']}) == 1:
            series['dash'] = []
        by_label[series['legend_name']] = series
    for item in payload.get('legend', {}).get('items', []):
        curve = by_label.get(item.get('label'))
        if curve:
            item.update({k: curve[k] for k in ('width', 'dash', 'colour')})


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
