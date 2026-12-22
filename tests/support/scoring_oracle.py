"""An independent check of the points a Scoring shows.

Every figure is worked out again from the KPI scores and the methodology alone, with an arithmetic of its own (nothing of
the scoring, its views or its area summaries is called to get the expected values), and compared with the one shown.
"""
from __future__ import annotations

from typing import Any, Iterable

BEST, RELIABLE = 'best_network', 'most_reliable'
TOLERANCE = 1e-6
_SERVICES = {'data': 'Data', 'voice': 'Voice', 'speech': 'Voice'}


def _maxima(configuration: dict[str, Any], scoring: str) -> dict[str, dict[str, dict[str, Any]]]:
    """By environment and KPI, the maximum points of a scoring with the category and service of the KPI."""
    found: dict[str, dict[str, dict[str, Any]]] = {}
    for metric in configuration['metrics']:
        if scoring == RELIABLE and str(metric['kpi_type']).casefold() != 'reliable':
            continue
        for environment, context in metric['contexts'].items():
            points = context.get('max_points' if scoring == BEST else 'most_reliable_points') or 0.0
            found.setdefault(environment, {})[metric['code']] = {
                'points': float(points), 'category': metric['category'],
                'service': _SERVICES[metric['source_kind'].casefold()]}
    return found


def _with_exclusions(kpis: dict[str, dict[str, Any]], excluded: set[str]) -> dict[str, float]:
    """The maximum of each KPI once those of ``excluded`` give theirs to their category, else service, else all."""
    points = {code: kpi['points'] for code, kpi in kpis.items()}
    receivers = [code for code in kpis if code not in excluded and points[code] > 0]
    final = {code: (0.0 if code in excluded else points[code]) for code in kpis}
    for code in excluded & set(kpis):
        for same in ('category', 'service', None):
            pool = [other for other in receivers if same is None or kpis[other][same] == kpis[code][same]]
            if pool:
                total = sum(points[other] for other in pool)
                for other in pool:
                    final[other] += points[code] * points[other] / total
                break
    return final


def expected_maxima(configuration: dict[str, Any], scoring: str) -> dict[str, float]:
    """The maximum points of each environment and of All Environments: those of the methodology, whatever is excluded."""
    found = {environment: sum(kpi['points'] for kpi in kpis.values()) for environment, kpis in _maxima(configuration, scoring).items()}
    return {**found, 'Combined': sum(found.values())}


def expected_points(rows: Iterable[dict[str, Any]], configuration: dict[str, Any], scoring: str) -> dict[str, dict[str, float]]:
    """``{environment: {operator: points}}`` (All Environments as Combined, scaled to the full maximum) of the KPI rows
    of one area and campaign."""
    maxima = _maxima(configuration, scoring)
    by_operator: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
    for row in rows:
        by_operator.setdefault(row['operator'], {}).setdefault(row['environment'], {})[row['kpi_code']] = row
    full = sum(kpi['points'] for kpis in maxima.values() for kpi in kpis.values())
    found: dict[str, dict[str, float]] = {}
    for operator, environments in by_operator.items():
        points = reached = 0.0
        for environment, measured in environments.items():
            kpis = maxima.get(environment) or {}
            final = _with_exclusions(kpis, {code for code, row in measured.items() if row.get('kpi_excluded')})
            scores = {code: row['score'] for code, row in measured.items() if row.get('score') is not None and final.get(code, 0) > 0}
            if not scores:
                continue
            own = sum(score * final[code] for code, score in scores.items())
            found.setdefault(environment, {})[operator] = own
            points += own
            reached += sum(final.values())
        if reached > 0:
            found.setdefault('Combined', {})[operator] = points * full / reached
    return found


def _configurations(owner: dict[str, Any], default: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    return ({group['profile_id']: group['configuration'] for group in owner.get('methodology_groups') or []},
            owner.get('configuration') or default)


def _expected_areas(result: dict[str, Any], passes: list[dict[str, Any]], owner: dict[str, Any], default: dict[str, Any],
                    scoring: str) -> dict[tuple, float]:
    """``{(kind of area, area, campaign, environment, operator): points}`` of the calculations of a summary."""
    own = any(owner.get(key) for key in ('campaigns', 'configuration', 'methodology_groups'))
    groups, single = _configurations(owner if own else result, default)
    known = _configurations(result, default)[0] | groups
    summary_passes = (result.get('area_summary') or {}).get('passes') or []
    found: dict[tuple, float] = {}
    for item in passes:
        source = item.get('result') or {}
        if item.get('reuses_job'):
            source = result
        elif item.get('reuses_summary'):
            source = next(other['result'] for other in summary_passes
                          if other['kind'] == item['kind'] and (other.get('cities') or []) == (item.get('cities') or [])
                          and set(other['levels']) == set(item['levels']) and not other.get('region_groups') and other.get('result'))
        field = item.get('field')
        scopes: dict[tuple, list[dict[str, Any]]] = {}
        for row in source.get('scoring') or []:
            if field and row.get(field) in (None, ''):
                continue
            scopes.setdefault((row.get(field) if field else 'National', row.get('campaign'), row.get('methodology')), []).append(row)
        kind = 'Region group' if item.get('region_groups') else item['kind']
        for (area, campaign, methodology), rows in scopes.items():
            for environment, operators in expected_points(rows, known.get(methodology) or single, scoring).items():
                for operator, points in operators.items():
                    found[(kind, str(area), campaign, environment, operator)] = points
    return found


def check_result(job: dict[str, Any], result: dict[str, Any], operator_groups: list | None = None,
                 vendor_groups: list | None = None) -> tuple[dict[str, int], list[str]]:
    """How many figures of each view were compared, and those that differ from the expected ones: the Scoring Trends per
    area, Country Areas, the score tables, their GAP, points lost and maxima, and the totals of Best Network and Most Reliable Network."""
    from src.modules.cdr.column_names import campaign_sort_key, compact_campaign_value
    from src.modules.scoring.scoring import most_reliable_result
    from src.modules.scoring.scoring_area_summary import build_area_summary
    from src.modules.scoring.scoring_insights import _losses
    from src.modules.scoring.scoring_kpi_exclusions import maximum_of
    from src.modules.scoring.scoring_views import build_scoring_views

    default = result.get('configuration') or job.get('configuration')
    counts: dict[str, int] = {}
    wrong: list[str] = []

    def compare(view: str, key: tuple, shown: Any, expected: Any) -> None:
        counts[view] = counts.get(view, 0) + 1
        if (shown is None) != (expected is None) or (shown is not None and abs(shown - expected) > TOLERANCE):
            wrong.append(f'{view} {key}: shown {shown}, expected {expected}')

    for scoring in (BEST, RELIABLE):
        shown_result, shown_job = result, job
        if scoring == RELIABLE:
            shown_result = most_reliable_result(result, str(job.get('baseline_operator') or 'EE'), job.get('configuration'))
            if shown_result is None:
                continue
            shown_job = {**job, 'configuration': shown_result['configuration']}
        # The score tables: the points of each environment (what is measured, without scaling).
        views = build_scoring_views(shown_job, shown_result, operator_groups, vendor_mapping_groups=vendor_groups)
        groups, single = _configurations(result, default)
        fields = ('campaign', 'region', 'cluster', 'city', 'vendor')
        scopes: dict[tuple, list[dict[str, Any]]] = {}
        for row in result['scoring']:
            scopes.setdefault(tuple(row.get(field) for field in fields), []).append(row)
        alone = [index for index, _field in enumerate(fields) if len({key[index] for key in scopes}) <= 1]
        by_scope = {tuple(None if index in alone else value for index, value in enumerate(key)): rows for key, rows in scopes.items()}
        for table in views['score_tables']:
            context = table['context']
            rows = by_scope.get(tuple(context.get(field) for field in fields))
            if rows is None or context.get('dataset_type') or context['environment'] == 'Combined':
                continue
            expected = expected_points(rows, groups.get(rows[0].get('methodology')) or single, scoring).get(context['environment'], {})
            maximum = expected_maxima(groups.get(rows[0].get('methodology')) or single, scoring)[context['environment']]
            compare(f'{scoring} maxima', (tuple(context.get(field) for field in fields), context['environment']),
                    table['total']['max_points'], maximum)
            for operator in expected:
                # Every point of the maximum is either won or lost (of the KPIs measured).
                losses = _losses(table, operator, {})[0]
                missing = sum(maximum_of(row, operator) for row in table['rows']
                              if (row['values'].get(operator) or {}).get('points') is None)
                compare(f'{scoring} points lost', (tuple(context.get(field) for field in fields), context['environment'], operator),
                        sum(losses.values()) + expected[operator] + missing, maximum)
                gap = table['total']['gaps'].get(operator)
                if gap is not None and table['baseline_operator'] in expected:
                    compare(f'{scoring} GAP', (tuple(context.get(field) for field in fields), context['environment'], operator),
                            gap, expected[operator] - expected[table['baseline_operator']])
            for operator, cell in table['total']['values'].items():
                if operator in expected:
                    compare(f'{scoring} score tables', (tuple(context.get(field) for field in fields), context['environment'], operator),
                            cell['points'], expected[operator])
        # The totals of the result (those of the documents, the NNS Break-down and the AI Assistant).
        for total in shown_result['totals']:
            key = tuple(total.get(field) for field in fields)
            if total['category'] != 'Overall' or total['environment'] == 'Combined' or key not in scopes or total.get('dataset_type'):
                continue
            configuration = groups.get(scopes[key][0].get('methodology')) or single
            points = expected_points(scopes[key], configuration, scoring).get(total['environment'], {}).get(total['operator'])
            if points is not None:
                compare(f'{scoring} totals', (key, total['environment'], total['operator']), total['weighted_points'], points)
                compare(f'{scoring} maxima', (key, total['environment'], total['operator']), total['max_points'],
                        expected_maxima(configuration, scoring)[total['environment']])
        # The Scoring Trends per area, in every campaign.
        summary = result.get('area_summary')
        if isinstance(summary, dict) and summary.get('passes'):
            expected = _expected_areas(result, summary['passes'], summary, default, scoring)
            campaigns = sorted({key[2] for key in expected if key[2]}, key=campaign_sort_key)
            owner = summary if any(summary.get(key) for key in ('campaigns', 'configuration', 'methodology_groups')) else result
            used = list(_configurations(owner, default)[0].values()) or [_configurations(owner, default)[1]]
            for item in build_area_summary(shown_job, shown_result, operator_groups, vendor_mapping_groups=vendor_groups):
                compare(f'{scoring} maxima', ('trends', item['environment']), item['maximum'],
                        max(expected_maxima(configuration, scoring)[item['environment']] for configuration in used))
                for area in item['areas']:
                    for row in area['rows']:
                        for index, points in enumerate(row['trend'] or [row['points']]):
                            campaign = campaigns[index] if campaigns else None
                            same = [value for (kind, label, found, environment, operator), value in expected.items()
                                    if label == area['label'] and found == campaign and environment == item['environment']
                                    and operator == row['operator'] and kind in (area['kind'], 'Region group')]
                            if len(same) > 1 and points is not None:
                                same = [min(same, key=lambda value: abs(value - points))]
                            compare(f'{scoring} trends', (area['label'], campaign, item['environment'], row['operator']),
                                    points, same[0] if same else None)
        # Country Areas: the cards of each area and campaign.
        geographical = result.get('geographical')
        if isinstance(geographical, dict) and geographical.get('passes') and all(
                set(item['levels']) <= {'Operator', 'Campaign', 'Region', 'Cluster', 'City'} for item in geographical['passes']):
            expected = _expected_areas(result, geographical['passes'], geographical, default, scoring)
            named = {(kind, area, compact_campaign_value(campaign) if campaign else None, environment, operator): value
                     for (kind, area, campaign, environment, operator), value in expected.items()}
            campaigns = {key[2] for key in named}
            for group in views['insights']['location_cards']:
                campaign = compact_campaign_value(group['campaign']) if group.get('campaign') else None
                if campaign is None and len(campaigns) == 1:
                    campaign = next(iter(campaigns))
                for card in group['cards']:
                    label = 'National' if group['level'] == 'National' else card['label']
                    for operator in card['operators']:
                        key = (group['level'], label, campaign, group['environment'], operator['operator'])
                        compare(f'{scoring} Country Areas', key, operator['total'], named.get(key))
    return counts, wrong
