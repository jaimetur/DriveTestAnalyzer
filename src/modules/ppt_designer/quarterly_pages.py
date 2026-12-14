"""Paginate the quarterly example by observed series, keeping the KPI grid intact."""
from collections import defaultdict
from dataclasses import replace

from src.modules.cdr_analysis.cdr_reporting import parse_catalog_filters

TEMPLATE = 'NetCheck E2E Quarterly'
BREAKDOWNS = {'RAT', 'Vendor', 'TMA_PCG_ME', 'TMA_SMF_PGW_IP', 'Serving_eMOCN_Scenario'}


def breakdown(entry):
    field = entry.columns_split.split(' × ')[0]
    if field in BREAKDOWNS and entry.rows_split == 'Operator' and entry.chart_type == 'CDF Line':
        return field
    return ''


def batches(groups):
    """Keep each category together and reserve at most six legend keys per page."""
    page, count = [], 0
    for value, n in sorted(groups.items(), key=lambda pair: (-pair[1], pair[0])):
        if page and (count + n > 6 or any(c in value for c in ',()')):
            yield page
            page, count = [], 0
        page.append(value)
        count += n
        if any(c in value for c in ',()'):
            yield page
            page, count = [], 0
    if page:
        yield page


def paginate(entries, frames):
    slides = defaultdict(list)
    for entry in entries:
        slides[entry.slide].append(entry)
    result = []
    offset = 0
    for number, rows in slides.items():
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
                values = block[field].fillna('').astype(str).str.strip().replace('', '(blank)')
                counts = block.groupby(values, observed=True).Operator.nunique(dropna=False).to_dict()
                if '!= (blank)' in first.filters:
                    counts.pop('(blank)', None)
                for batch in batches(counts):
                    pages.append((mode, batch))
        if not pages:
            result.extend(replace(row, slide=number + offset) for row in rows)
            continue
        for index, (mode, batch) in enumerate(pages):
            if any(set(value) & set(';\r\n') for value in batch):
                raise ValueError(f'Unsupported separator in {field} filter.')
            condition = f'{field} = {batch[0]}' if len(batch) == 1 else f'{field} IN ({", ".join(batch)})'
            for row in rows:
                result.append(replace(row, slide=number + offset + index,
                                      slide_title=f'{row.slide_title} · {mode} · {index + 1}/{len(pages)}',
                                      filters=f'{row.filters}; NR Mode IN ({mode}); {condition}',
                                      columns_split=field, legend=f'Operator, {field}'))
        offset += len(pages) - 1
    return result
