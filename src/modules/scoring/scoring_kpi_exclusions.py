"""Excluded KPIs of a scoring methodology (ticket #228).

A methodology can leave the tests of some of its KPIs out of the scoring between two dates (the first and last day
included, either of them open), such as the TikTok video tests NetCheck does not score before a given day. The rules
are part of the methodology (``kpi_exclusions``): they are edited, saved, exported and transferred with it, and a
Saved Scoring scored with it is calculated again when they change.

The tests of an excluded KPI made on those days are left out of its value. A KPI left without any test in a group of
the scoring (a campaign, operator, area and environment) that has tests on its excluded days does not score there (also
when the CDRs have none of its tests on those days, such as wrong measurements left out of a final CDR): its points go
to the other KPIs of its category, by their own points; when it is the only KPI of its category with points, to the
other KPIs of its service (Data, or Voice and Speech); and when none of them has points, to every other KPI of the
group. The maximum of the scoring stays the same.
"""
from __future__ import annotations

import uuid
from typing import Any, Iterable

import numpy as np
import pandas as pd

KEY = 'kpi_exclusions'
MAX_RULES = 50
MAX_REASON_LENGTH = 300
# The version of how the rules change the scores (part of the hash of a methodology with rules switched on).
RULES_VERSION = 4
# The service of each CDR type: the points of a category left without KPIs go to the other KPIs of its service.
SERVICES = {'data': 'Data', 'voice': 'Voice', 'speech': 'Voice'}
# Flags of the KPI rows of a result: excluded (no test left by an exclusion) and the tests an exclusion left out.
EXCLUDED_FLAG = 'kpi_excluded'
EXCLUDED_TESTS = 'excluded_tests'


def _date(value: Any, label: str) -> str:
    text = str(value or '').strip()[:10]
    if not text:
        return ''
    try:
        return pd.Timestamp(text).strftime('%Y-%m-%d')
    except (ValueError, TypeError) as error:
        raise ValueError(f'Excluded KPIs: {label} date {text} is not a date (YYYY-MM-DD).') from error


def validate_exclusions(value: Any, metrics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Excluded KPIs rules of a methodology, checked: each with its KPIs (codes of the methodology), the first and
    last day of the tests left out (``from`` and ``to``, either one empty), a reason and whether it is on. KPIs the
    methodology no longer has are dropped, and a rule left without KPIs with them."""
    if value in (None, ''):
        return []
    if not isinstance(value, list):
        raise ValueError('Excluded KPIs must be a list of rules.')
    if len(value) > MAX_RULES:
        raise ValueError(f'A methodology can have at most {MAX_RULES} Excluded KPIs rules.')
    codes = {str(metric['code']).casefold(): str(metric['code']) for metric in metrics}
    rules: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, supplied in enumerate(value, start=1):
        if not isinstance(supplied, dict):
            raise ValueError('Each Excluded KPIs rule must be an object.')
        kpis = supplied.get('kpis')
        if isinstance(kpis, str):
            kpis = [kpis]
        if not isinstance(kpis, list):
            raise ValueError(f'Excluded KPIs rule {index}: choose the KPIs it leaves out.')
        kept = list(dict.fromkeys(codes[str(code).strip().casefold()] for code in kpis
                                  if str(code).strip().casefold() in codes))
        if not kept:
            if kpis:
                continue
            raise ValueError(f'Excluded KPIs rule {index}: choose the KPIs it leaves out.')
        first, last = _date(supplied.get('from'), 'From'), _date(supplied.get('to'), 'To')
        if first and last and first > last:
            raise ValueError(f'Excluded KPIs rule {index}: the From date must not be after the To date.')
        reason = supplied.get('reason', '')
        if not isinstance(reason, str) or len(reason.strip()) > MAX_REASON_LENGTH:
            raise ValueError(f'Excluded KPIs rule {index}: the reason must be text of at most {MAX_REASON_LENGTH} characters.')
        identifier = str(supplied.get('id') or '').strip()[:40] or uuid.uuid4().hex[:12]
        while identifier in seen:
            identifier = uuid.uuid4().hex[:12]
        seen.add(identifier)
        rules.append({'id': identifier, 'kpis': kept, 'from': first, 'to': last, 'reason': reason.strip(),
                      'enabled': supplied.get('enabled', True) is not False})
    return rules


def hash_projection(configuration: dict[str, Any]) -> None:
    """Keep in the hash of a methodology only what changes its scores: the KPIs and days of the rules switched on."""
    rules = configuration.pop(KEY, None)
    active = [{'kpis': sorted(rule.get('kpis') or []), 'from': rule.get('from') or '', 'to': rule.get('to') or ''}
              for rule in rules or [] if isinstance(rule, dict) and rule.get('enabled', True) is not False]
    if active:
        configuration[KEY] = sorted(active, key=lambda rule: (rule['kpis'], rule['from'], rule['to']))
        # How the rules are applied: bumped when it changes, so the results scored with rules are calculated again (2: a
        # KPI without tests on its excluded days also gives its points to the others; 3 and 4: the notice of the
        # Excluded KPIs).
        configuration[f'{KEY}_version'] = RULES_VERSION


def exclusion_windows(configuration: dict[str, Any] | None) -> dict[str, list[tuple[str, str]]]:
    """The days whose tests each KPI leaves out: its (first, last) days, '' when open, by KPI code."""
    windows: dict[str, list[tuple[str, str]]] = {}
    codes = {metric['code'] for metric in (configuration or {}).get('metrics') or []}
    for rule in (configuration or {}).get(KEY) or []:
        if not isinstance(rule, dict) or rule.get('enabled', True) is False:
            continue
        for code in rule.get('kpis') or []:
            if code in codes:
                windows.setdefault(code, []).append((rule.get('from') or '', rule.get('to') or ''))
    return windows


def day_excluded(day: Any, windows: Iterable[tuple[str, str]]) -> bool:
    """Whether the tests of a day (YYYY-MM-DD) are left out; tests without a day never are."""
    text = str(day or '')[:10]
    if not text:
        return False
    return any((not first or text >= first) and (not last or text <= last) for first, last in windows)


def days_mask(days: pd.Series, windows: Iterable[tuple[str, str]]) -> np.ndarray:
    """``day_excluded`` of every row at once."""
    values = days.astype(object).where(days.notna(), '').astype(str).str.slice(0, 10)
    present = values != ''
    mask = np.zeros(len(values), dtype=bool)
    for first, last in windows:
        inside = present.copy()
        if first:
            inside &= values >= first
        if last:
            inside &= values <= last
        mask |= inside.to_numpy(dtype=bool)
    return mask


def _window_text(first: str, last: str) -> str:
    if first and last:
        return f'from {first} to {last}' if first != last else f'on {first}'
    if first:
        return f'from {first}'
    if last:
        return f'until {last}'
    return 'on every day'


def redistribute(members: list[dict[str, Any]]) -> dict[str, set[str]]:
    """Give the points of the KPIs of a group left without tests (flagged ``kpi_excluded``) to its other KPIs, as the
    module explains; returns where the points of each KPI went."""
    destinations: dict[str, set[str]] = {}
    excluded = [row for row in members if row.get(EXCLUDED_FLAG)]
    if not excluded:
        return destinations
    for row in excluded:
        row['excluded_points'] = float(row.get('max_points') or 0.0)
        row.update(max_points=0.0, value=None, score=None, weighted_points=None)
    receivers = [row for row in members if not row.get(EXCLUDED_FLAG) and float(row.get('max_points') or 0.0) > 0]
    base = {id(row): float(row['max_points']) for row in receivers}
    for row in excluded:
        points = row['excluded_points']
        if points <= 0:
            continue
        service = SERVICES.get(str(row.get('dataset_type') or '').casefold())
        pools = (
            (f"the other KPIs of {row.get('category')}",
             [other for other in receivers if other.get('category') == row.get('category')]),
            (f'the other {service} KPIs',
             [other for other in receivers if SERVICES.get(str(other.get('dataset_type') or '').casefold()) == service]),
            ('the other KPIs', receivers),
        )
        label, pool = next(((label, pool) for label, pool in pools if pool), ('', []))
        total = sum(base[id(other)] for other in pool)
        if total <= 0:
            destinations.setdefault(str(row.get('kpi_code')), set()).add('no other KPI (its points are lost)')
            continue
        for other in pool:
            share = points * base[id(other)] / total
            other['max_points'] = float(other['max_points']) + share
            other['redistributed_points'] = float(other.get('redistributed_points') or 0.0) + share
        destinations.setdefault(str(row.get('kpi_code')), set()).add(label)
    return destinations


def maximum_of(row: dict[str, Any] | None, operator: str) -> float:
    """The maximum points of an operator in a KPI row of a score table: its own when the Excluded KPIs moved the points of
    some operator of the row (one can have tests left where another has none), else those of the row."""
    value = ((row or {}).get('values') or {}).get(operator) or {}
    maximum = value.get('max_points', (row or {}).get('max_points'))
    return float(maximum) if isinstance(maximum, (int, float)) and not isinstance(maximum, bool) else 0.0


def environment_points(metrics: list[dict[str, Any]], environment: str, excluded: set[str],
                       dataset_type: str | None = None) -> dict[str, float]:
    """The maximum points of each KPI in an environment without results, when the KPIs ``excluded`` are left without
    tests in the environments with results: the points those give to the others there."""
    members = [{'kpi_code': metric['code'], 'category': metric['category'], 'dataset_type': metric['source_kind'].title(),
                'max_points': float(metric['contexts'][environment]['max_points']),
                **({EXCLUDED_FLAG: True} if metric['code'] in excluded else {})}
               for metric in metrics if environment in metric['contexts']
               and (dataset_type is None or metric['source_kind'].title() == dataset_type)]
    redistribute(members)
    return {row['kpi_code']: row['max_points'] for row in members}


def reweight(rows: list[dict[str, Any]], keys: list[str], configuration: dict[str, Any]) -> list[dict[str, Any]]:
    """Give the points of the KPIs an exclusion left without tests (rows flagged ``kpi_excluded``) to the other KPIs of
    their group, as the module explains, before the rows are scored. Returns what was left out (see ``notices``): the
    KPIs left out on the same days of the same campaigns, whose points went to the same KPIs, together."""
    windows = exclusion_windows(configuration)
    if not windows:
        return []
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(tuple(row.get(key) for key in keys), []).append(row)
    destinations: dict[str, set[str]] = {}
    for members in groups.values():
        for code, labels in redistribute(members).items():
            destinations.setdefault(code, set()).update(labels)
    from src.modules.cdr.column_names import campaign_sort_key, format_campaign
    names = {metric['code']: metric['kpi'] for metric in configuration.get('metrics') or []}
    # The campaigns where each KPI lost tests or was left without them: only those are named.
    campaigns: dict[str, set[str]] = {}
    # The KPIs that kept some tests in a group where the exclusion left some out (they keep their points there).
    kept: set[str] = set()
    for row in rows:
        if row.get(EXCLUDED_FLAG) or row.get(EXCLUDED_TESTS):
            campaigns.setdefault(str(row.get('kpi_code')), set()).add(str(row.get('campaign') or ''))
        if row.get(EXCLUDED_TESTS) and not row.get(EXCLUDED_FLAG):
            kept.add(str(row.get('kpi_code')))
    grouped: dict[tuple, list[str]] = {}
    for code, code_windows in windows.items():
        if code not in campaigns:
            continue
        key = (tuple(sorted(campaigns[code] - {''}, key=lambda value: (campaign_sort_key(value), value))),
               ', '.join(_window_text(first, last) for first, last in code_windows),
               ' / '.join(sorted(destinations.get(code) or ())), code in kept)
        grouped.setdefault(key, []).append(code)
    return [{'kpis': [[code, names.get(code, code)] for code in codes],
             'campaigns': [format_campaign(value) or value for value in campaign_values],
             'days': days, 'destination': destination, 'partly_kept': partly_kept}
            for (campaign_values, days, destination, partly_kept), codes in grouped.items()]


def _listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def notices(entries: list[dict[str, Any]]) -> list[str]:
    """The notice of the Excluded KPIs of a scoring: one for every rule, KPI and methodology (an entry of ``reweight``,
    with the ``methodology`` it concerns when the scoring has several). The same KPIs left out on the same days, whose
    points went to the same KPIs, are told once with the campaigns of every methodology."""
    clauses: dict[tuple, list[dict[str, Any]]] = {}
    for entry in entries or []:
        key = (tuple(tuple(kpi) for kpi in entry.get('kpis') or []), entry.get('days') or '',
               entry.get('destination') or '', bool(entry.get('partly_kept')))
        clauses.setdefault(key, []).append(entry)
    texts = []
    for (kpis, days, destination, partly_kept), group in clauses.items():
        places = []
        for entry in group:
            campaigns = _listed(list(entry.get('campaigns') or [])) if entry.get('campaigns') else ''
            methodology = f"Methodology: {entry['methodology']}" if entry.get('methodology') else ''
            if campaigns and methodology:
                places.append(f'{campaigns} ({methodology})')
            elif campaigns or methodology:
                places.append(campaigns or f'({methodology})')
        where = f" in {_listed(places)}" if places else ''
        text = (f"the tests of {_listed([f'{name} ({code})' for code, name in kpis])} {days}{where} are excluded from "
                'the scoring')
        # Their points move where no test of theirs remains (a city measured only on those days, for instance).
        if destination:
            text += f"{'; where no test remains,' if partly_kept else ', and'} {'its' if len(kpis) == 1 else 'their'} " \
                    f"points go to {destination}"
        texts.append(text)
    return [f"Excluded KPIs: {'; '.join(texts)}."] if texts else []
