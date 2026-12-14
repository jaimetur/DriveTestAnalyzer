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


def paginate(entries, frames, profile=None):
    slides = defaultdict(list)
    for entry in entries:
        slides[entry.slide].append(entry)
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
    field = breakdown(entry)
    if not field:
        return
    categories = next((c.values for c in reversed(parse_catalog_filters(entry.filters))
                       if c.column == field and c.operator == 'IN'), ())
    if len(categories) < 2:
        return
    styles = dict(zip(categories, CDF_COMPARISON_LINE_DASHES))
    by_label = {}
    for series in payload.get('series', []):
        key = series.get('key') or []
        if key and key[-1] in styles:
            series['dash'] = list(styles[key[-1]])
            by_label[series['legend_name']] = series['dash']
    for item in payload.get('legend', {}).get('items', []):
        if item.get('label') in by_label:
            item['dash'] = by_label[item['label']]
