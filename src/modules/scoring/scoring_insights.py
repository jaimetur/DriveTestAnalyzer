"""Scoring insights derived from the saved scoring views.

Where each operator stands (standings, position matrices, GAP parts and levers), the location cards and rankings,
the KPI GAP profiles, campaign trends and comparisons and the points lost are built from the per-environment score
tables, and the Points Lost views from the points-lost shares of the result, so the web page and the PowerPoint/Word
exports show the same numbers.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable

from src.modules.cdr.column_names import campaign_sort_key as shared_campaign_sort_key, compact_campaign_value
from src.modules.scoring.scoring_kpi_exclusions import maximum_of

LOCATION_LEVELS = ('City', 'Cluster', 'Region')
MAX_LOCATION_CARDS = 12
# A trend needs two campaigns (or periods) at least.
MIN_TREND_CAMPAIGNS = 2
MIN_COMPARISON_CAMPAIGNS = 2
_CONTEXT_FIELDS = ('vendor', 'region', 'cluster', 'city', 'campaign', 'dataset_type')
_LEVEL_FIELDS = {'Vendor': 'vendor', 'Region': 'region', 'Cluster': 'cluster', 'City': 'city', 'Campaign': 'campaign',
                 'Dataset Type': 'dataset_type'}
COMBINED = 'Combined'


def build_scoring_insights(score_tables: list[dict[str, Any]], configuration: dict[str, Any],
                           levels: list[str], result: dict[str, Any] | None = None, *,
                           location_minimum: int = 2, national_cards: bool = False,
                           places_only: bool = False) -> dict[str, Any]:
    """Insights for every environment of the views; each item names its environment. The location cards need
    ``location_minimum`` locations in a group (one for the Geographical calculation of the separate cities); with
    ``national_cards`` (the National calculation of the Geographical Areas) they are the cards of the whole country;
    ``places_only``: only the location cards and rankings."""
    environments = list(dict.fromkeys(str(table['context'].get('environment')) for table in score_tables))
    scopes = _scopes(score_tables)
    insights: dict[str, list[dict[str, Any]]] = {
        'location_cards': [], 'kpi_gap_profiles': [], 'campaign_trends': [], 'campaign_comparisons': [],
        'standings': [], 'position_matrices': [], 'gap_parts': [], 'levers': [], 'points_at_stake': [],
        'location_rankings': [],
    }
    formulas = {str(metric.get('code')): str((metric.get('calculation') or {}).get('formula') or '')
                for metric in configuration.get('metrics', [])}
    cities = ((((result or {}).get('points_loss') or {}).get('areas') or {}).get('City') or {})
    methodology_names = _methodology_names(result)
    for environment in environments:
        summaries = {scope: _scope_summary(tables, environment) for scope, tables in scopes.items()}
        summaries = {scope: summary for scope, summary in summaries.items() if summary is not None}
        insights['location_cards'].extend(_national_cards(summaries, levels, environment) if national_cards
                                          else _location_cards(summaries, levels, environment, location_minimum))
        if places_only:
            insights['location_rankings'].extend(_location_rankings(summaries, levels, environment, cities))
            continue
        insights['campaign_trends'].extend(_campaign_trends(summaries, levels, environment))
        insights['campaign_comparisons'].extend(_campaign_comparisons(
            scopes, levels, environment, methodology_names,
            environment_order=list(dict.fromkeys([*(((configuration.get('scope') or {}).get('environments')) or {}),
                                                  *environments]))))
        insights['kpi_gap_profiles'].extend(_kpi_gap_profiles(scopes, environment))
        insights['standings'].extend(_standings(scopes, levels, environment))
        insights['position_matrices'].extend(_position_matrices(scopes, levels, environment))
        insights['gap_parts'].extend(_gap_parts(scopes, levels, environment))
        insights['levers'].extend(_levers(scopes, levels, environment))
        insights['points_at_stake'].extend(_points_at_stake(scopes, levels, environment, formulas))
        insights['location_rankings'].extend(_location_rankings(summaries, levels, environment, cities))
    if places_only:
        return {key: insights[key] for key in ('location_cards', 'location_rankings')}
    insights['campaign_scope'] = _campaign_scope(score_tables, configuration, result, environments)
    # What one point of an environment is worth in All Environments, so every Points Lost view and Where to act count
    # in its points, as Where the points go and the points lost per KPI.
    combined_weight = _combined_weight_of(_combined_weights(scopes))
    maps, insights['points_loss_background'] = _points_loss_maps(result, score_tables, combined_weight)
    # The maps of the areas; the Vendors, kinds of site, sites and stretches have their own views.
    insights['points_loss_maps'] = [item for item in maps if item['field'] in {'City', 'Area', 'Region', 'Cluster', 'Postal Code'}]
    # The countries of the tests whose postal codes could not be downloaded.
    insights['postal_missing'] = ((result or {}).get('points_loss') or {}).get('postal_missing') or []
    insights['postal_attribution'] = ((result or {}).get('points_loss') or {}).get('postal_attribution') or ''
    # The map of the Postal Codes each country uses, which the maps say with who to credit for it.
    insights['postal_maps'] = ((result or {}).get('points_loss') or {}).get('postal_maps') or []
    labels = list(dict.fromkeys(item['label'] for item in insights['postal_maps']))
    insights['postal_note'] = ' '.join(([f"Map: {', '.join(labels)}."] if labels else []) + [insights['postal_attribution']]).strip()
    insights.update(_serving_views(maps, result))
    # Where to act: the plan, each performance owner, the places ranked and the route that loses most.
    from src.modules.scoring.scoring_where_to_act import build_where_to_act
    labels = {name: str(scope.get('display_name') or name)
              for name, scope in (configuration.get('scope') or {}).get('environments', {}).items()}
    styles = {name: {**style, 'is_reference': name in {table.get('baseline_operator') for table in score_tables}}
              for name, style in operator_styles(score_tables).items()}
    insights.update(build_where_to_act(insights, maps, result, labels, formulas, styles, combined_weight=combined_weight))
    return insights


def operator_styles(score_tables: list[dict[str, Any]]) -> dict[str, Any]:
    """The label, colour and position of every operator of the score tables.

    Each table lists only its own operators, so an operator present in some
    campaigns or scopes only (such as VF SA) takes its style from those tables.
    """
    styles: dict[str, Any] = {}
    for table in score_tables:
        for operator, style in (table.get('operator_styles') or {}).items():
            styles.setdefault(operator, style)
    return styles


# The points each City, Region or Cluster loses per 1,000 of its tests (Voice calls and Data tests) rank it apart from
# how much it was measured; the places with fewer tests are left out of that ranking.
RATE_TESTS = 1000
MIN_RATE_TESTS = 500
# A postal code holds far fewer tests than a City, so it asks for fewer to rank it.
MIN_POSTAL_RATE_TESTS = 100
# A RAN Vendor or site type of an operator gives its points lost per 1,000 tests from this many tests.
MIN_CLASS_RATE_TESTS = 100
# The Points Lost view of each class of the multivendor analysis (ticket #85).
CLASS_VIEWS = {'RAN Vendor': 'ran_vendor_losses', 'Site Class': 'site_class_losses'}


def _series_tests(document: dict[str, Any], keys: list[str]) -> dict[tuple, dict[str, dict[str, int]]]:
    """The tests of each series and environment (None: all of them) per Vendor, Site Type, City, Region and Cluster."""
    tests: dict[tuple, dict[str, dict[str, int]]] = {}
    for entry in document.get('serving_tests') or []:
        identity = tuple(entry.get(key) for key in keys)
        environment = str(entry.get('environment') or '')
        for target in (tests.setdefault((identity, None), {}), tests.setdefault((identity, environment), {})):
            for field, counts in (entry.get('counts') or {}).items():
                into = target.setdefault(field, {})
                for name, count in counts.items():
                    into[name] = into.get(name, 0) + int(count)
    return tests


def _points_loss_maps(result: dict[str, Any] | None, score_tables: list[dict[str, Any]],
                      combined_weight: Callable[[Any, Any, Any], float] | None = None) -> tuple[list, list]:
    """Points lost per area of each operator series, with the area locations to draw them and, per City, Region and
    Cluster, the tests of each place and the points it loses per 1,000 of them (when the result counted them)."""
    from src.modules.scoring.scoring_points_loss import ENTRY_FIELDS, POSTAL, points_loss_maps
    document = (result or {}).get('points_loss')
    if not isinstance(document, dict) or not document.get('shares'):
        return [], []
    keys = [key for key in document['shares'][0] if key not in ENTRY_FIELDS]
    tests = _series_tests(document, keys)
    styles = operator_styles(score_tables)
    references = {table.get('baseline_operator') for table in score_tables}
    geometry = document.get('areas') or {}
    # The countries without map areas.
    unmapped = (document.get('map_areas') or {}).get('unmapped_countries') or []
    maps = []
    weight = (lambda context, environment, kpi_code: combined_weight(context.get('campaign'), kpi_code, environment)
              ) if combined_weight else None
    for item in points_loss_maps(result, keys, weight):
        context = item['context']
        operator = context.get('operator')
        style = styles.get(operator) or {}
        located = geometry.get(item['field']) or {}
        identity = tuple(context.get(key) for key in keys)
        postal = item['field'] == POSTAL
        counted = ((tests.get((identity, item.get('environment'))) or {}).get(item['field'])
                   if item['field'] in LOCATION_LEVELS or postal else None)
        minimum = MIN_POSTAL_RATE_TESTS if postal else MIN_RATE_TESTS
        areas = []
        for name, points in sorted(item['areas'].items(), key=lambda entry: -entry[1]):
            if postal:
                # Only what the table and the map read: a map holds thousands of postal codes.
                measured = (counted or {}).get(name)
                areas.append({'name': name, 'points': points, 'share': points / item['total'] if item['total'] else 0,
                              **({'tests': measured or 0, 'rate': points / measured * RATE_TESTS
                                  if measured and measured >= minimum else None} if counted else {}),
                              'environments': (item.get('environments') or {}).get(name, [])})
                continue
            place = located.get(name) or {}
            measured = (counted or {}).get(name)
            areas.append({'name': name, 'points': points, 'share': points / item['total'] if item['total'] else 0,
                          # Its tests and the points it loses per 1,000 of them (None for the places with few tests).
                          **({'tests': measured or 0, 'rate': points / measured * RATE_TESTS
                              if measured and measured >= MIN_RATE_TESTS else None} if counted else {}),
                          'latitude': place.get('latitude'), 'longitude': place.get('longitude'),
                          'kind': place.get('kind', 'place'), 'route': place.get('points') or [],
                          # The map areas holding its tests and how many, and the points it loses in each one:
                          # the City (or route) alone on the map.
                          'area_tests': place.get('area_tests') or {},
                          'area_losses': (item.get('area_losses') or {}).get(name) or {},
                          # All environments: the environments where the area loses points, most first.
                          'environments': (item.get('environments') or {}).get(name, []),
                          # A site: its network, ID, Vendor and City; a stretch: its route and Vendor.
                          **{key: place[key] for key in ('network', 'site', 'vendor', 'city', 'route_name', 'region') if place.get(key)}})
        maps.append({
            'environment': item.get('environment') or COMBINED, 'operator': operator, 'label': style.get('label') or operator,
            'color': style.get('color'), 'is_reference': operator in references, 'field': item['field'],
            'context': {field: value for field, value in context.items()
                        if field != 'operator' and value not in (None, '')},
            'areas': areas, 'total': item['total'],
            **({'rate_tests': RATE_TESTS, 'rate_minimum': minimum} if counted else {}),
            **({'unmapped_countries': unmapped} if item['field'] == 'Area' else {}),
            **{key: item[key] for key in ('failures', 'city_losses') if item.get(key)},
        })
    maps.sort(key=lambda item: ((styles.get(item['operator']) or {}).get('position', 99), str(item['operator']),
                                json.dumps(item['context'], sort_keys=True, default=str), item['field']))
    return maps, document.get('background') or []


def _scope_key(context: dict[str, Any]) -> tuple:
    return tuple((field, context.get(field)) for field in _CONTEXT_FIELDS)


def _scopes(score_tables: list[dict[str, Any]]) -> dict[tuple, dict[str, dict[str, Any]]]:
    scopes: dict[tuple, dict[str, dict[str, Any]]] = {}
    for table in score_tables:
        context = table.get('context') or {}
        scopes.setdefault(_scope_key(context), {})[str(context.get('environment'))] = table
    return scopes


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _service(row: dict[str, Any]) -> str:
    return 'Data' if str(row.get('source_kind') or '').casefold() == 'data' else 'Voice'


def _kpi_rows(table: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in table.get('rows', []) if row.get('kpi_code')]


def _environment_points(table: dict[str, Any], operator: str) -> dict[str, Any]:
    """Voice and Data points of one operator in one environment table, with their maxima."""
    totals = {'Voice': 0.0, 'Data': 0.0, 'max_Voice': 0.0, 'max_Data': 0.0, 'measured': False, 'complete': True}
    for row in _kpi_rows(table):
        maximum = maximum_of(row, operator)
        if maximum <= 0:
            continue
        service = _service(row)
        totals[f'max_{service}'] += maximum
        value = (row.get('values') or {}).get(operator) or {}
        points = _number(value.get('points'))
        if points is None:
            totals['complete'] = False
            continue
        totals['measured'] = True
        totals[service] += points
        if value.get('complete') is False:
            totals['complete'] = False
    return totals


def _scope_summary(tables: dict[str, dict[str, Any]], environment: str) -> dict[str, Any] | None:
    """Points per operator of one scope, scaled to the full maximum of the environment.

    All Environments adds the environments measured for that scope and scales them to
    the full maximum, as NetCheck scales per-city rankings to 1,000 points.
    """
    if environment not in tables:
        return None
    table = tables[environment]
    if environment == COMBINED:
        sources = [source for name, source in tables.items()
                   if name != COMBINED and any((_number(row.get('max_points')) or 0) > 0 for row in _kpi_rows(source))]
    else:
        sources = [table]
    if not sources:
        return None
    # All Environments scales to the maximum of the methodology (that of its own table), also when an environment
    # has no measurements in the scope (a city without Connecting Roads, for example).
    totals_from = [table] if environment == COMBINED and any(
        (_number(row.get('max_points')) or 0) > 0 for row in _kpi_rows(table)) else sources
    maximum = max(sum(_number(row.get('max_points')) or 0.0 for source in sources for row in _kpi_rows(source)),
                  sum(_number(row.get('max_points')) or 0.0 for source in totals_from for row in _kpi_rows(source)))
    service_maximum = {service: max(sum(_number(row.get('max_points')) or 0.0 for source in group
                                        for row in _kpi_rows(source) if _service(row) == service)
                                    for group in (sources, totals_from))
                       for service in ('Voice', 'Data')}
    operators = []
    scaled = False
    for operator in table.get('operators', []):
        parts = [_environment_points(source, operator) for source in sources]
        measured = [part for part in parts if part['measured']]
        if not measured:
            continue
        reached = sum(part['max_Voice'] + part['max_Data'] for part in measured)
        factor = maximum / reached if reached > 0 else 1.0
        scaled = scaled or abs(factor - 1) > 1e-9
        voice = sum(part['Voice'] for part in measured) * factor
        data = sum(part['Data'] for part in measured) * factor
        style = (table.get('operator_styles') or {}).get(operator) or {}
        operators.append({
            'operator': operator, 'label': style.get('label') or operator, 'color': style.get('color'),
            'voice': voice, 'data': data, 'total': voice + data,
            'complete': all(part['complete'] for part in measured) and len(measured) == len(parts),
            'is_reference': operator == table.get('baseline_operator'), 'position': style.get('position'),
        })
    if not operators:
        return None
    return {'context': dict(table.get('context') or {}), 'maximum': maximum, 'scaled': scaled,
            'max_voice': service_maximum['Voice'], 'max_data': service_maximum['Data'],
            'operators': operators, 'baseline_operator': table.get('baseline_operator')}


def _display(level: str, value: Any) -> str:
    return compact_campaign_value(value) if level == 'Campaign' else str(value)


def campaign_sort_key(value: Any) -> tuple:
    """Chronological campaign order shared by every module (plain, NSA, then SA in a quarter)."""
    return shared_campaign_sort_key(value)


def _group_label(context: dict[str, Any], levels: list[str], excluded: set[str]) -> str:
    parts = [f'{level}: {_display(level, context.get(field))}' for level, field in _LEVEL_FIELDS.items()
             if level in levels and level not in excluded and context.get(field) not in (None, '')]
    return ' · '.join(parts)


# The level of the card of the whole country among the location cards (Best Network Scoring Nationwide).
NATIONAL_CARDS = 'National'


# The Vendor of the operators that have none (EE, or an operator out of the Multivendor Mappings) in a scoring split
# by Vendor (see scoring_vendors.scoring_vendor_group).
ALL_VENDORS_CARD = 'All'


def _card_context(context: dict[str, Any]) -> dict[str, Any]:
    """The Vendor of a group of location cards, which its title pills name (its areas are the cards themselves)."""
    return {'vendor': context['vendor']} if context.get('vendor') not in (None, '') else {}


def _vendor_card_order(vendor: str) -> tuple:
    """All (the operators without a Vendor) first, then the Vendors by name, the Mixed ones and Unknown last."""
    from src.modules.cdr_analysis.cdr_reporting import VENDOR_UNKNOWN
    name = str(vendor)
    return (0 if name == ALL_VENDORS_CARD else 3 if name == VENDOR_UNKNOWN else 2 if 'Mixed' in name else 1, name.casefold())


def _national_vendor_cards(members: list[dict[str, Any]], levels: list[str], environment: str) -> dict[str, Any]:
    """The scoring of the whole country split by Vendor, as a grid: a column per operator (``operator_columns``, in the
    order of the Operator Maps) and a row per Vendor (``vendor_rows``, every Vendor always on its own row), each with a
    small card per operator measured with it (``cards`` by operator): its Data and Voice points, its position among
    the operators of the Vendor and its distance to the first one. The operators without a Vendor are on the row All."""
    members = sorted(members, key=lambda summary: _vendor_card_order(summary['context'].get('vendor')))
    context = {field: value for field, value in members[0]['context'].items() if field != 'vendor'}
    cards = [{'label': _display('Vendor', summary['context'].get('vendor')), 'operators': summary['operators']}
             for summary in members]
    columns: dict[str, dict[str, Any]] = {}
    vendor_rows = []
    for card in cards:
        ranked = sorted(card['operators'], key=lambda item: -item['total'])
        leader = ranked[0]['total'] if ranked else 0.0
        row = {'label': card['label'], 'cards': {}}
        for item, rank in zip(ranked, _ranks([item['total'] for item in ranked])):
            columns.setdefault(item['operator'], {field: item.get(field)
                                                  for field in ('operator', 'label', 'color', 'is_reference', 'position')})
            row['cards'][item['operator']] = {'label': card['label'],
                                              'operators': [{**item, 'rank': rank, 'behind': item['total'] - leader}]}
        vendor_rows.append(row)
    operator_columns = sorted(columns.values(), key=lambda item: (item['position'] is None, item['position'] or 0,
                                                                 not item['is_reference'], str(item['label']).casefold()))
    return {
        'environment': environment, 'level': NATIONAL_CARDS, 'title': _group_label(context, levels, {'Campaign', 'Vendor'}),
        'maximum': max(summary['maximum'] for summary in members), 'scaled': any(summary['scaled'] for summary in members),
        'max_voice': members[0]['max_voice'], 'max_data': members[0]['max_data'], 'campaign': context.get('campaign'),
        'context': {}, 'by_vendor': True, 'cards': cards, 'operator_columns': operator_columns, 'vendor_rows': vendor_rows,
    }


def _ranks(values: list[float]) -> list[int]:
    """The rank of each value (1 for the highest; equal values share their rank), as the page ranks the cards."""
    return [1 + sum(1 for other in values if other > value + 1e-9) for value in values]


def _national_cards(summaries: dict[tuple, dict[str, Any]], levels: list[str], environment: str) -> list[dict[str, Any]]:
    """The scoring of the whole country, in the form of the location cards: a card per campaign (and combination of the
    other levels), of which the page and the slides show the latest campaign, as they do the cards of the areas. Split
    by Vendor, the Vendors of each campaign are one group (see _national_vendor_cards)."""
    groups = []
    by_vendor: dict[str, list[dict[str, Any]]] = {}
    for summary in summaries.values():
        context = summary['context']
        if any(context.get(field) not in (None, '') for field in ('region', 'cluster', 'city')):
            continue
        if context.get('vendor') not in (None, ''):
            key = json.dumps({field: value for field, value in context.items() if field != 'vendor'}, sort_keys=True, default=str)
            if key not in by_vendor:
                by_vendor[key] = []
                groups.append(by_vendor[key])
            by_vendor[key].append(summary)
            continue
        groups.append({
            'environment': environment, 'level': NATIONAL_CARDS, 'title': _group_label(context, levels, {'Campaign'}),
            'maximum': summary['maximum'], 'scaled': summary['scaled'],
            'max_voice': summary['max_voice'], 'max_data': summary['max_data'], 'campaign': context.get('campaign'),
            'context': {}, 'cards': [{'label': 'National', 'operators': summary['operators']}],
        })
    return [_national_vendor_cards(group, levels, environment) if isinstance(group, list) else group for group in groups]


def _location_cards(summaries: dict[tuple, dict[str, Any]], levels: list[str], environment: str,
                    minimum: int = 2) -> list[dict[str, Any]]:
    selected = [level for level in LOCATION_LEVELS if level in levels]
    for level in selected:
        field = _LEVEL_FIELDS[level]
        groups: dict[tuple, list[dict[str, Any]]] = {}
        for summary in summaries.values():
            context = summary['context']
            if context.get(field) in (None, ''):
                continue
            key = tuple((name, context.get(name)) for name in _CONTEXT_FIELDS if name != field)
            groups.setdefault(key, []).append(summary)
        usable = [cards for cards in groups.values() if minimum <= len(cards) <= MAX_LOCATION_CARDS]
        if not usable:
            continue
        return [{
            'environment': environment, 'level': level,
            'title': _group_label(cards[0]['context'], levels, {level}), 'context': _card_context(cards[0]['context']),
            'maximum': cards[0]['maximum'], 'scaled': any(card['scaled'] for card in cards),
            'max_voice': cards[0]['max_voice'], 'max_data': cards[0]['max_data'],
            'campaign': cards[0]['context'].get('campaign') if level != 'Campaign' else None,
            'cards': [{'label': _display(level, card['context'].get(field)), 'operators': card['operators']}
                      for card in sorted(cards, key=lambda item: str(item['context'].get(field)).casefold())],
        } for cards in usable]
    return []


def _campaign_groups(summaries: dict[tuple, dict[str, Any]]) -> dict[tuple, list[dict[str, Any]]]:
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for summary in summaries.values():
        context = summary['context']
        if context.get('campaign') in (None, ''):
            continue
        key = tuple((name, context.get(name)) for name in _CONTEXT_FIELDS if name != 'campaign')
        groups.setdefault(key, []).append(summary)
    return groups


def _campaign_trends(summaries: dict[tuple, dict[str, Any]], levels: list[str], environment: str) -> list[dict[str, Any]]:
    if 'Campaign' not in levels:
        return []
    trends = []
    for members in _campaign_groups(summaries).values():
        members = sorted(members, key=lambda item: campaign_sort_key(item['context'].get('campaign')))
        if len(members) < MIN_TREND_CAMPAIGNS:
            continue
        operators: dict[str, dict[str, Any]] = {}
        for index, member in enumerate(members):
            for item in member['operators']:
                series = operators.setdefault(item['operator'], {
                    'operator': item['operator'], 'label': item['label'], 'color': item['color'],
                    'is_reference': item['is_reference'], 'points': [None] * len(members),
                })
                series['points'][index] = item['total']
        trends.append({
            'environment': environment, 'title': _group_label(members[0]['context'], levels, {'Campaign'}),
            'maximum': members[0]['maximum'],
            'campaigns': [_display('Campaign', member['context'].get('campaign')) for member in members],
            'series': list(operators.values()),
        })
    return trends


def _methodology_names(result: dict[str, Any] | None) -> dict[str, str]:
    """The methodology each campaign of a result By campaign was scored with, by campaign (as stored and as shown)."""
    names: dict[str, str] = {}
    for group in (result or {}).get('methodology_groups') or []:
        for campaign in group.get('campaigns') or []:
            names[str(campaign)] = names[_display('Campaign', campaign)] = str(group.get('profile_name') or '')
    return names


def _campaign_comparisons(scopes: dict[tuple, dict[str, dict[str, Any]]], levels: list[str],
                          environment: str, methodology_names: dict[str, str] | None = None, *,
                          environment_order: list[str] | None = None) -> list[dict[str, Any]]:
    """Each operator's KPI points in the two latest campaigns of every group, latest minus previous (see
    comparison_rows), plus the KPI values, points and maximum points of every campaign of the group (campaigns and
    kpis) and the methodology of each campaign, so any two of them can be compared.

    All Environments also gives, per KPI and campaign, the value and points of each environment (``environment_values``,
    the points in All Environments points, so the environments add up to the KPI) and the environments in their order
    (``environments``): the comparison can be split by environment (ticket #236)."""
    if 'Campaign' not in levels:
        return []
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for tables in scopes.values():
        table = tables.get(environment)
        if table is None or table['context'].get('campaign') in (None, ''):
            continue
        key = tuple((name, table['context'].get(name)) for name in _CONTEXT_FIELDS if name != 'campaign')
        groups.setdefault(key, []).append((table, tables))
    comparisons = []
    for members in groups.values():
        members = sorted(members, key=lambda member: campaign_sort_key(member[0]['context'].get('campaign')))
        tables = [table for table, _scope in members]
        # All Environments: the KPI rows of each environment of each campaign, by KPI code.
        environment_tables = [{name: {row['kpi_code']: row for row in _kpi_rows(source)}
                               for name, source in scope.items() if name != COMBINED}
                              for _table, scope in members] if environment == COMBINED else []
        # (In the order of the environments of the methodology, as the Environment selector of the page.)
        configured = list(environment_order or [])
        environments = sorted(dict.fromkeys(name for scope in reversed(environment_tables) for name in scope),
                              key=lambda name: configured.index(name) if name in configured else len(configured))
        if len(tables) < MIN_COMPARISON_CAMPAIGNS:
            continue
        previous, latest = tables[-2], tables[-1]
        # Every KPI with points in a campaign of the group, in the order of the latest campaign first.
        campaign_rows = [{row['kpi_code']: row for row in _kpi_rows(table)} for table in tables]
        kpi_codes = list(dict.fromkeys(row['kpi_code'] for table in reversed(tables) for row in _kpi_rows(table)
                                       if (_number(row.get('max_points')) or 0) > 0
                                       or any(maximum_of(row, name) > 0 for name in row.get('values') or {})))
        campaigns = [_display('Campaign', table['context'].get('campaign')) for table in tables]
        methodologies = [(methodology_names or {}).get(str(table['context'].get('campaign'))) or None for table in tables]
        for operator in latest.get('operators', []):
            kpis = []
            for code in kpi_codes:
                row = next(rows_by_code[code] for rows_by_code in reversed(campaign_rows) if code in rows_by_code)
                values = []
                for rows_by_code in campaign_rows:
                    value = (((rows_by_code.get(code) or {}).get('values') or {}).get(operator) or {})
                    points = _number(value.get('points'))
                    values.append({'value': _number(value.get('value')), 'points': points} if points is not None else None)
                # The maximum points of the methodology each campaign was scored with (none where it has no such KPI).
                maxima = [maximum_of(rows_by_code[code], operator) if code in rows_by_code else None for rows_by_code in campaign_rows]
                kpi = {'kpi_code': code, 'kpi': row.get('kpi'), 'category': row.get('category'),
                       'service': _service(row), 'values': values, 'max_points': maxima}
                if environments:
                    kpi['environment_values'] = [
                        _comparison_environment_values(rows_by_code.get(code), sources, code, operator, environments)
                        for rows_by_code, sources in zip(campaign_rows, environment_tables)]
                kpis.append(kpi)
            compared = comparison_rows(kpis, len(tables) - 2, len(tables) - 1)
            if not any(row['delta'] is not None for row in compared['rows']):
                continue
            style = (latest.get('operator_styles') or {}).get(operator) or {}
            comparisons.append({
                'environment': environment, 'operator': operator, 'label': style.get('label') or operator,
                'color': style.get('color'),
                'title': _group_label(latest['context'], levels, {'Campaign'}),
                # The values of the other levels of the group, by field: the GAP between two campaigns of GAP Analysis
                # finds with them the comparison of each of its columns (ticket #278).
                'group_context': {name: latest['context'].get(name) for name in _CONTEXT_FIELDS
                                  if name != 'campaign' and latest['context'].get(name) not in (None, '')},
                'previous_campaign': campaigns[-2], 'latest_campaign': campaigns[-1],
                'previous_methodology': methodologies[-2], 'latest_methodology': methodologies[-1],
                **compared, 'campaigns': campaigns, 'methodologies': methodologies, 'kpis': kpis,
                **({'environments': environments} if environments and any(kpi.get('environment_values') for kpi in kpis)
                   else {}),
            })
    return comparisons


def _comparison_environment_values(row: dict[str, Any] | None, sources: dict[str, dict[str, dict[str, Any]]], code: str,
                                   operator: str, environments: list[str]) -> dict[str, dict[str, Any]] | None:
    """The value and points of each environment of an All Environments KPI row in one campaign: the points as they
    count in All Environments (scaled with it), the value as the environment's own table gives it."""
    contributions = ((((row or {}).get('values') or {}).get(operator) or {}).get('environment_values')) or {}
    values = {}
    for name in environments:
        points = _number((contributions.get(name) or {}).get('points'))
        if points is None:
            continue
        source = (sources.get(name) or {}).get(code)
        values[name] = {'value': _number((((source or {}).get('values') or {}).get(operator) or {}).get('value')),
                        'points': points}
    return values or None


# Maximum points that differ by less than this are the same.
_SAME_MAXIMUM = 1e-6


def comparison_rows(kpis: list[dict[str, Any]], baseline: int, target: int) -> dict[str, Any]:
    """The rows of a Campaign Comparison between two of its campaigns (by position), as the page builds them.

    Each KPI with points in one of them has its value and points in both and its Δ Points (target minus baseline). A
    category whose methodology changed between the two campaigns (a KPI added, removed or with other maximum points)
    is compared as a whole: a category row with the points of all its KPIs in each campaign and their Δ, followed by
    its KPIs without a Δ of their own. The rows go from the largest loss to the largest gain (those without a Δ last),
    and the Scoring Points Gap (total_delta) adds up the Δ shown.

    KPIs of All Environments with the points of each environment (``environment_values``) also give each row its
    points per environment in both campaigns and their Δ (``environments``: {environment: {previous_points,
    latest_points, delta}}) and the Scoring Points Gap of each environment (``environment_deltas``), which add up to
    the Δ and the Scoring Points Gap of All Environments."""
    def cell(kpi: dict[str, Any], index: int) -> dict[str, Any]:
        values = kpi.get('values') or []
        return (values[index] if 0 <= index < len(values) else None) or {}

    def environment_cell(kpi: dict[str, Any], index: int) -> dict[str, Any]:
        values = kpi.get('environment_values') if isinstance(kpi.get('environment_values'), list) else []
        return (values[index] if 0 <= index < len(values) else None) or {}

    names = list(dict.fromkeys(name for kpi in kpis for index in (baseline, target)
                               for name in environment_cell(kpi, index)))

    def split(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, float | None]]:
        parts = {}
        for name in names:
            previous = _number((before.get(name) or {}).get('points'))
            latest = _number((after.get(name) or {}).get('points'))
            parts[name] = {'previous_points': previous, 'latest_points': latest,
                           'delta': latest - previous if None not in (latest, previous) else None}
        return parts

    def maximum(kpi: dict[str, Any], index: int) -> float:
        maxima = kpi.get('max_points') if isinstance(kpi.get('max_points'), list) else []
        return (_number(maxima[index]) if 0 <= index < len(maxima) else None) or 0.0

    def key(kpi: dict[str, Any]) -> tuple[str, str]:
        return str(kpi.get('service') or ''), str(kpi.get('category') or '')

    categories: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for kpi in kpis:
        categories.setdefault(key(kpi), []).append(kpi)
    # (Without the maximum points of each campaign, as saved before, every KPI is compared on its own.)
    changed = {name for name, members in categories.items() if any(
        isinstance(kpi.get('max_points'), list) and abs(maximum(kpi, baseline) - maximum(kpi, target)) > _SAME_MAXIMUM
        for kpi in members)}
    items: list[tuple[float | None, list[dict[str, Any]]]] = []
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {name: [] for name in categories if name in changed}
    for kpi in kpis:
        before, after = cell(kpi, baseline), cell(kpi, target)
        before_points, after_points = _number(before.get('points')), _number(after.get('points'))
        if before_points is None and after_points is None:
            continue
        row = {
            'kind': 'kpi', 'kpi_code': kpi.get('kpi_code'), 'kpi': kpi.get('kpi'), 'category': kpi.get('category'),
            'service': kpi.get('service') or '', 'previous_value': _number(before.get('value')),
            'previous_points': before_points, 'latest_value': _number(after.get('value')), 'latest_points': after_points,
            'delta': after_points - before_points if None not in (after_points, before_points) else None,
        }
        if names:
            row['environments'] = split(environment_cell(kpi, baseline), environment_cell(kpi, target))
        if key(kpi) in grouped:
            grouped[key(kpi)].append({**row, 'delta': None, 'in_category': True})
        else:
            items.append((row['delta'], [row]))

    def category_points(members: list[dict[str, Any]], field: str, index: int, name: tuple[str, str]) -> float | None:
        points = [row[field] for row in members if row[field] is not None]
        if points:
            return sum(points)
        # No points: none to compare when the campaign's methodology scores the category, else none to have.
        return None if sum(maximum(kpi, index) for kpi in categories[name]) > _SAME_MAXIMUM else 0.0

    for name, members in grouped.items():
        if not members:
            continue
        before = category_points(members, 'previous_points', baseline, name)
        after = category_points(members, 'latest_points', target, name)
        delta = after - before if None not in (after, before) else None
        category = {
            'kind': 'category', 'kpi_code': None, 'kpi': name[1], 'category': name[1], 'service': name[0],
            'previous_value': None, 'previous_points': before, 'latest_value': None, 'latest_points': after,
            'delta': delta,
        }
        if names:
            # Each environment as the category: the points of all its KPIs in each campaign.
            category['environments'] = {}
            for environment in names:
                sums = []
                for field in ('previous_points', 'latest_points'):
                    points = [row['environments'][environment][field] for row in members
                              if row['environments'][environment][field] is not None]
                    sums.append(sum(points) if points else None)
                category['environments'][environment] = {
                    'previous_points': sums[0], 'latest_points': sums[1],
                    'delta': sums[1] - sums[0] if None not in sums else None}
        items.append((delta, [category, *members]))
    items.sort(key=lambda item: (item[0] is None, item[0] if item[0] is not None else 0))
    rows = [row for _delta, rows in items for row in rows]
    return {
        'rows': rows,
        'total_delta': sum(delta for delta, _rows in items if delta is not None),
        'changed_categories': [name[1] for name, members in grouped.items() if members],
        **({'environment_deltas': {name: sum(
            row['environments'][name]['delta'] for row in rows
            if not row.get('in_category') and row['delta'] is not None and row['environments'][name]['delta'] is not None)
            for name in names}} if names else {}),
    }


def comparison_note(comparison: dict[str, Any]) -> str:
    """What a Campaign Comparison says under its table when categories changed methodology between its campaigns."""
    names = [str(name) for name in comparison.get('changed_categories') or [] if name]
    if not names:
        return ''

    def campaign(field: str) -> str:
        methodology = comparison.get(f'{field}_methodology')
        return f"{comparison.get(f'{field}_campaign')}{f' ({methodology})' if methodology else ''}"
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    subject = 'the category is' if len(names) == 1 else 'each category is'
    return (f"{listed}: the methodology changed between {campaign('previous')} and {campaign('latest')}, so {subject} "
            'compared as a whole and its KPIs have no Δ of their own.')


def _kpi_gap_profiles(scopes: dict[tuple, dict[str, dict[str, Any]]], environment: str) -> list[dict[str, Any]]:
    """Per compared operator: the points lost against the maximum and the GAP to the reference, per KPI."""
    profiles = []
    for tables in scopes.values():
        table = tables.get(environment)
        if table is None:
            continue
        if environment == COMBINED:
            columns = [name for name, source in tables.items() if name != COMBINED
                       and any((_number(row.get('max_points')) or 0) > 0 for row in _kpi_rows(source))]
        else:
            columns = [environment]
        if not columns:
            continue
        reference = table.get('baseline_operator')
        for operator in table.get('operators', []):
            rows = []
            for row in _kpi_rows(table):
                to_maximum: dict[str, float | None] = {}
                to_reference: dict[str, float | None] = {}
                for name in columns:
                    source = next((item for item in _kpi_rows(tables[name]) if item['kpi_code'] == row['kpi_code']), None)
                    maximum = maximum_of(source, operator)
                    points = _number((((source or {}).get('values') or {}).get(operator) or {}).get('points'))
                    # All Environments counts in its own points, as Where the points go: when an environment without
                    # results in any series is scaled out of it, the others weigh up to the full maximum of the KPI.
                    factor = _combined_weight(row, operator, name, maximum) if environment == COMBINED else 1.0
                    to_maximum[name] = (maximum - points) * factor if points is not None and maximum > 0 else None
                    gap = _number(((source or {}).get('gaps') or {}).get(operator))
                    to_reference[name] = gap * factor if gap is not None and operator != reference else None
                if all(value is None for value in to_maximum.values()):
                    continue
                rows.append({
                    'kpi_code': row['kpi_code'], 'kpi': row.get('kpi'), 'category': row.get('category'),
                    'service': _service(row), 'kpi_type': row.get('kpi_type'),
                    'gap_to_maximum': to_maximum,
                    'total_gap_to_maximum': sum(value for value in to_maximum.values() if value is not None),
                    'gap_to_reference': to_reference,
                    'total_gap_to_reference': (sum(value for value in to_reference.values() if value is not None)
                                               if any(value is not None for value in to_reference.values()) else None),
                })
            if not rows:
                continue
            style = (table.get('operator_styles') or {}).get(operator) or {}
            profiles.append({
                'environment': environment, 'operator': operator, 'label': style.get('label') or operator,
                'color': style.get('color'), 'reference': reference, 'reference_label': ((table.get('operator_styles') or {}).get(reference) or {}).get('label') or reference,
                'context': {field: table['context'].get(field) for field in _CONTEXT_FIELDS if table['context'].get(field) not in (None, '')},
                'columns': columns,
                'to_maximum': sorted(rows, key=lambda item: -item['total_gap_to_maximum']),
                'to_reference': sorted(
                    (item for item in rows if item['total_gap_to_reference'] is not None),
                    key=lambda item: item['total_gap_to_reference']),
            })
    return profiles


def _combined_weight(row: dict[str, Any], operator: str, environment: str, maximum: float) -> float:
    """How many All Environments points one point of ``environment`` is worth in a KPI row of the Combined table: more
    than one when environments without results in any series are scaled out of the Combined scores."""
    values = ((row.get('values') or {}).get(operator) or {}).get('environment_values') or {}
    scaled = _number((values.get(environment) or {}).get('max_points'))
    return scaled / maximum if scaled and maximum > 0 else 1.0


def _environment_identity(name: Any) -> str:
    return re.sub(r'[^a-z0-9]+', '', str(name or '').casefold())


def _combined_weights(scopes: dict[tuple, dict[str, dict[str, Any]]]) -> dict[tuple, float]:
    """The weight of each environment in All Environments (see _combined_weight) per campaign and KPI, where it is
    not one."""
    weights: dict[tuple, float] = {}
    for tables in scopes.values():
        combined = tables.get(COMBINED)
        if combined is None:
            continue
        campaign = (combined.get('context') or {}).get('campaign')
        for name, source in tables.items():
            if name == COMBINED:
                continue
            sources = {row['kpi_code']: row for row in _kpi_rows(source)}
            for row in _kpi_rows(combined):
                operator = next((operator for operator in combined.get('operators', [])
                                 if name in ((((row.get('values') or {}).get(operator) or {}).get('environment_values')) or {})
                                 and maximum_of(sources.get(row['kpi_code']), operator) > 0), None)
                weight = _combined_weight(row, operator, name, maximum_of(sources.get(row['kpi_code']), operator)) if operator else 1.0
                if abs(weight - 1) > 1e-9:
                    weights[(campaign, row['kpi_code'], _environment_identity(name))] = weight
    return weights


def _combined_weight_of(weights: dict[tuple, float]) -> Callable[[Any, Any, Any], float] | None:
    """``weight(campaign, KPI code, environment)`` of _combined_weights, None when every weight is one."""
    if not weights:
        return None
    return lambda campaign, kpi_code, environment: weights.get((campaign, kpi_code, _environment_identity(environment)), 1.0)


# ---------------------------------------------------------------------------------------------------------------------
# Summary, Geographical Areas and Points Lost: where each operator stands, how it ranks in each environment and service, which
# parts of the scoring hold its GAP, the KPIs that would close it, the points it can still win back, every location
# ranked, and who serves the tests where it loses its points.
MAX_GAP_CAMPAIGNS = 6
MAX_LEVERS = 8
MAX_SITES = 25
MAX_STRETCH_ROUTES = 6
MAX_ROUTE_STRETCHES = 8
# A site is High priority with this many points lost and losses in an earlier campaign too, Medium with one of them.
SITE_PRIORITY_POINTS = 1.0
# How a KPI loses its points (see loss_kind), from the most to the least severe.
LOSS_KINDS = ('not_completed', 'below_minimum', 'below_par', 'quality')
LOSS_KIND_LABELS = {'not_completed': 'Not completed (NQ)', 'below_minimum': 'Below the minimum',
                    'below_par': 'Below the threshold', 'quality': 'Quality shortfall'}
LOSS_KIND_DESCRIPTIONS = {
    'not_completed': 'Calls and tests whose result is not Completed (failed, dropped…): the Non-Qualified Calls of the NQ '
                     'module, and the Multi RAB data transfers that did not succeed.',
    'below_minimum': 'Completed, but under the minimum quality of the Reliable KPIs (such as POLQA of 1.6 or less, downloads '
                     'of 2 Mbit/s or less, uploads of 1 Mbit/s or less). Not Non-Qualified Calls.',
    'below_par': 'Completed above that minimum, but under the threshold of a KPI (such as setup over 10 s, disturbed and '
                 'impaired calls, 5, 20 or 100 Mbit/s or less, slow or irritating video). Not Non-Qualified Calls.',
    'quality': 'What the averages, medians, 90th percentiles and the packet error ratio miss of their best score (times, '
               'POLQA, P90 throughput, round trip). Not counted per test.',
}
# The kinds that miss the Reliable KPIs: the failed calls and tests of Where to act and of the sites to review.
FAILED_KINDS = ('not_completed', 'below_minimum')
# A success ratio counts the calls or tests whose result is Completed (or Successful): those that miss it did not complete.
_RESULT_FIELDS = r'(?:Call_Status|Test_Result|Test_Status|Session_Status|Result)'
_RESULTS = r'"(?:Completed|Successful|Success)"'
_SUCCESS_RATIO = re.compile(
    rf'(?:100 \* )?(?:SUM|COUNT)\(\s*(?:{_RESULT_FIELDS}\s*==\s*{_RESULTS}|CONTAINS\(\s*{_RESULT_FIELDS}\s*,\s*{_RESULTS}\s*\))\s*\)'
    r' / (?:SUM|COUNT)\(\w+\)', re.IGNORECASE)
_UNIT = re.compile(r'\s*\[[^\]]*\]?\s*$')
SERVICE_ORDER = ('Data', 'Voice')
SERVICES = ('Voice', 'Data', 'Overall')
_AGGREGATE_FORMULA = re.compile(r'(AVG|MEDIAN|PCT90)\(\w+\)')
_COMPASS = ('north', 'north-east', 'east', 'south-east', 'south', 'south-west', 'west', 'north-west')


def ordinal(number: int) -> str:
    suffix = 'th' if 10 <= number % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')
    return f'{number}{suffix}'


def _signed(value: float | None, digits: int = 1) -> str:
    return '—' if value is None else f'{value:+,.{digits}f}'.replace('-', '−')


def _clean_context(context: dict[str, Any], *, campaign: bool = True) -> dict[str, Any]:
    return {field: context.get(field) for field in _CONTEXT_FIELDS
            if context.get(field) not in (None, '') and (campaign or field != 'campaign')}


def _scope_groups(scopes: dict[tuple, dict[str, dict[str, Any]]], environment: str) -> list[list[dict[str, Any]]]:
    """The scopes with the same context but the campaign, each list in chronological order, with an ``environment``
    table in every member."""
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for tables in scopes.values():
        table = tables.get(environment)
        if table is None:
            continue
        context = table.get('context') or {}
        key = tuple((field, context.get(field)) for field in _CONTEXT_FIELDS if field != 'campaign')
        groups.setdefault(key, []).append(tables)
    return [sorted(members, key=lambda tables: campaign_sort_key(tables[environment]['context'].get('campaign')))
            for members in groups.values()]


def _styles(table: dict[str, Any], operator: str) -> dict[str, Any]:
    style = (table.get('operator_styles') or {}).get(operator) or {}
    return {'operator': operator, 'label': style.get('label') or operator, 'color': style.get('color'),
            'is_reference': operator == table.get('baseline_operator')}


def _by_reliability(table: dict[str, Any]) -> bool:
    """Whether the KPIs of a table are typed Reliable or not (the NetCheck methodologies): their parts are then the
    reliability and the quality of each service; otherwise the categories."""
    return any(str(row.get('kpi_type') or '').casefold() == 'reliable' for row in _kpi_rows(table))


def _part_of(row: dict[str, Any], by_reliability: bool) -> str:
    if by_reliability:
        kind = 'reliability' if str(row.get('kpi_type') or '').casefold() == 'reliable' else 'quality'
        return f'{_service(row)} {kind}'
    return str(row.get('category') or 'Other')


def _part_order(parts: list[str], by_reliability: bool) -> list[str]:
    if not by_reliability:
        return parts
    order = [f'{service} {kind}' for service in SERVICE_ORDER for kind in ('reliability', 'quality')]
    return sorted(parts, key=lambda part: order.index(part) if part in order else len(order))


def _part_gaps(table: dict[str, Any], by_reliability: bool) -> dict[str, dict[str, float]]:
    """Each operator's GAP to the reference in every part of the scoring (the sum of the GAPs of its KPIs)."""
    gaps: dict[str, dict[str, float]] = {}
    for row in _kpi_rows(table):
        reference = table.get('baseline_operator')
        values = row.get('values') or {}
        if not any(maximum_of(row, operator) > 0 for operator in values):
            continue
        part = _part_of(row, by_reliability)
        for operator, gap in (row.get('gaps') or {}).items():
            value = _number(gap)
            own, other = values.get(operator) or {}, values.get(reference) or {}
            if value is None and bool(own.get('excluded')) != bool(other.get('excluded')):
                # (Excluded for one of them only, which has its points in the other KPIs of the part.)
                points = [0.0 if cell.get('excluded') else _number(cell.get('points')) for cell in (own, other)]
                value = points[0] - points[1] if None not in points else None
            if value is not None and operator != table.get('baseline_operator'):
                gaps.setdefault(operator, {})[part] = gaps.get(operator, {}).get(part, 0.0) + value
    return gaps


def _standing_takeaway(row: dict[str, Any], leader: dict[str, Any], below: dict[str, Any] | None,
                       reference_label: str, maximum: float, previous_campaign: str | None) -> str:
    text = f"{row['label']} is {ordinal(row['rank'])} of {row['of']} with {row['total']:,.1f} of {maximum:,.0f}"
    if row['rank'] == 1:
        text += f", {row['lead_over_below']:,.1f} ahead of {below['label']}" if below else ''
    else:
        text += f", {abs(row['gap_to_leader']):,.1f} behind {leader['label']}"
        if below:
            text += f" and {row['lead_over_below']:,.1f} ahead of {below['label']}"
    gap = row.get('gap_to_reference')
    # The GAP to the reference, unless the sentence already measured the operator against it.
    named = {leader['label']} if row['rank'] > 1 else set()
    named |= {below['label']} if below else set()
    if gap is not None and reference_label not in named:
        text += f"; {_signed(gap)} vs {reference_label}"
    parts = sorted(((name, value) for name, value in (row.get('parts') or {}).items() if value < -0.05),
                   key=lambda item: item[1])
    if parts and gap is not None and gap < 0:
        text += f"; {parts[0][0]} holds most of its GAP ({_signed(parts[0][1])})"
    if row.get('delta') is not None and previous_campaign:
        text += f"; {_signed(row['delta'])} since {previous_campaign}"
    return text + '.'


def _standings(scopes, levels: list[str], environment: str) -> list[dict[str, Any]]:
    """Per scope (its latest campaign): each operator's score and position, its distance to the leader, to the
    reference and to the operators around it, its change since the previous campaign and a sentence that says it."""
    items = []
    for members in _scope_groups(scopes, environment):
        latest = members[-1]
        summary = _scope_summary(latest, environment)
        if summary is None:
            continue
        previous = _scope_summary(members[-2], environment) if len(members) > 1 else None
        previous_totals = {item['operator']: item['total'] for item in (previous or {}).get('operators', [])}
        table = latest[environment]
        reference = table.get('baseline_operator')
        by_reliability = _by_reliability(table)
        parts = _part_gaps(table, by_reliability)
        operators = sorted(summary['operators'], key=lambda item: -item['total'])
        reference_item = next((item for item in operators if item['operator'] == reference), None)
        reference_label = (reference_item or {}).get('label') or reference
        context = table.get('context') or {}
        previous_campaign = _display('Campaign', members[-2][environment]['context'].get('campaign')) if previous else None
        rows = []
        for index, item in enumerate(operators):
            above = operators[index - 1] if index else None
            below = operators[index + 1] if index + 1 < len(operators) else None
            row = {
                **{key: item[key] for key in ('operator', 'label', 'color', 'voice', 'data', 'total', 'complete',
                                              'is_reference')},
                'reference': reference,
                'rank': 1 + sum(1 for other in operators if other['total'] > item['total'] + 1e-9),
                'of': len(operators),
                'gap_to_leader': item['total'] - operators[0]['total'],
                'gap_to_above': item['total'] - above['total'] if above else None,
                'above_label': above['label'] if above else None,
                'lead_over_below': item['total'] - below['total'] if below else None,
                'below_label': below['label'] if below else None,
                'gap_to_reference': (item['total'] - reference_item['total']
                                     if reference_item and item['operator'] != reference else None),
                'voice_gap': (item['voice'] - reference_item['voice']
                              if reference_item and item['operator'] != reference else None),
                'data_gap': (item['data'] - reference_item['data']
                             if reference_item and item['operator'] != reference else None),
                'previous': previous_totals.get(item['operator']),
                'parts': {part: parts[item['operator']][part]
                          for part in _part_order(list(parts.get(item['operator'], {})), by_reliability)},
            }
            row['delta'] = row['total'] - row['previous'] if row['previous'] is not None else None
            row['takeaway'] = _standing_takeaway(row, operators[0], below, reference_label, summary['maximum'],
                                                 previous_campaign)
            rows.append(row)
        items.append({
            'environment': environment, 'context': _clean_context(context),
            'title': _group_label(context, levels, {'Campaign'}),
            'campaign': _display('Campaign', context.get('campaign')) if context.get('campaign') else None,
            'previous_campaign': previous_campaign, 'maximum': summary['maximum'],
            'max_voice': summary['max_voice'], 'max_data': summary['max_data'], 'scaled': summary['scaled'],
            'reference': reference, 'reference_label': reference_label, 'by_reliability': by_reliability,
            'operators': rows,
        })
    return items


def _rank(values: dict[str, float | None]) -> dict[str, int]:
    known = {name: value for name, value in values.items() if value is not None}
    return {name: 1 + sum(1 for other in known.values() if other > value + 1e-9) for name, value in known.items()}


def _position_matrices(scopes, levels: list[str], environment: str) -> list[dict[str, Any]]:
    """Per scope (its latest campaign): each operator's position and share of the points available in Voice, Data and
    overall, in every environment and in all of them, with the points it missed there."""
    items = []
    for members in _scope_groups(scopes, environment):
        latest = members[-1]
        table = latest[environment]
        names = ([name for name, source in latest.items() if name != COMBINED
                  and any((_number(row.get('max_points')) or 0) > 0 for row in _kpi_rows(source))]
                 if environment == COMBINED else [environment])
        operators = list(table.get('operators', []))
        rows = []
        for name in [*names, *([COMBINED] if environment == COMBINED else [])]:
            if name == COMBINED:
                summary = _scope_summary(latest, COMBINED)
                if summary is None:
                    continue
                points = {item['operator']: {'Voice': item['voice'], 'Data': item['data']} for item in summary['operators']}
                maxima = {'Voice': summary['max_voice'], 'Data': summary['max_data']}
            else:
                parts = {operator: _environment_points(latest[name], operator) for operator in operators}
                points = {operator: {'Voice': part['Voice'], 'Data': part['Data']}
                          for operator, part in parts.items() if part['measured']}
                first = next(iter(parts.values()), None)
                maxima = {'Voice': first['max_Voice'] if first else 0.0, 'Data': first['max_Data'] if first else 0.0}
            if not points:
                continue
            maxima['Overall'] = maxima['Voice'] + maxima['Data']
            cells: dict[str, dict[str, Any]] = {}
            for service in SERVICES:
                maximum = maxima[service]
                if maximum <= 0:
                    continue
                scored = {operator: (values['Voice'] + values['Data'] if service == 'Overall' else values[service])
                          for operator, values in points.items()}
                ranks = _rank(scored)
                cells[service] = {operator: {'points': value, 'maximum': maximum, 'percent': value / maximum * 100,
                                             'missed': maximum - value, 'rank': ranks.get(operator), 'of': len(ranks)}
                                  for operator, value in scored.items()}
            rows.append({'environment': name, 'cells': cells})
        if not rows:
            continue
        context = table.get('context') or {}
        items.append({
            'environment': environment, 'context': _clean_context(context),
            'title': _group_label(context, levels, {'Campaign'}),
            'campaign': _display('Campaign', context.get('campaign')) if context.get('campaign') else None,
            'operators': [_styles(table, operator) for operator in operators], 'rows': rows,
        })
    return items


def _gap_parts(scopes, levels: list[str], environment: str) -> list[dict[str, Any]]:
    """Per scope and compared operator: its GAP to the reference in every part of the scoring (Voice and Data, their
    reliability and quality with the NetCheck KPI types, else each category) in the latest campaigns."""
    items = []
    for members in _scope_groups(scopes, environment):
        members = members[-MAX_GAP_CAMPAIGNS:]
        latest = members[-1][environment]
        reference = latest.get('baseline_operator')
        by_reliability = _by_reliability(latest)
        campaigns = [_display('Campaign', tables[environment]['context'].get('campaign'))
                     if tables[environment]['context'].get('campaign') else '' for tables in members]
        gaps = [_part_gaps(tables[environment], by_reliability) for tables in members]
        for operator in latest.get('operators', []):
            if operator == reference:
                continue
            names = _part_order(list(dict.fromkeys(part for gap in gaps for part in gap.get(operator, {}))), by_reliability)
            if not names:
                continue
            totals = [_number(((tables[environment].get('total') or {}).get('gaps') or {}).get(operator))
                      for tables in members]
            context = latest.get('context') or {}
            items.append({
                'environment': environment, **_styles(latest, operator), 'reference': reference,
                'reference_label': _styles(latest, reference)['label'] if reference else None,
                'context': _clean_context(context, campaign=False), 'title': _group_label(context, levels, {'Campaign'}),
                'campaigns': campaigns, 'by_reliability': by_reliability,
                'parts': [{'label': name, 'values': [gap.get(operator, {}).get(name) for gap in gaps]} for name in names],
                'totals': totals,
            })
    return items


def _levers(scopes, levels: list[str], environment: str) -> list[dict[str, Any]]:
    """Per scope (its latest campaign) and compared operator: the KPIs where matching the reference wins most points."""
    items = []
    for members in _scope_groups(scopes, environment):
        table = members[-1][environment]
        reference = table.get('baseline_operator')
        context = table.get('context') or {}
        for operator in table.get('operators', []):
            if operator == reference:
                continue
            rows = []
            for row in _kpi_rows(table):
                gap = _number((row.get('gaps') or {}).get(operator))
                if gap is None or gap >= -0.005:
                    continue
                values = row.get('values') or {}
                rows.append({'kpi_code': row['kpi_code'], 'kpi': row.get('kpi'), 'category': row.get('category'),
                             'service': _service(row), 'kpi_type': row.get('kpi_type'), 'unit': row.get('unit'),
                             'value': _number((values.get(operator) or {}).get('value')),
                             'reference_value': _number((values.get(reference) or {}).get('value')),
                             'gap': gap, 'max_points': maximum_of(row, operator)})
            if not rows:
                continue
            rows.sort(key=lambda item: item['gap'])
            items.append({
                'environment': environment, **_styles(table, operator), 'reference': reference,
                'reference_label': _styles(table, reference)['label'] if reference else None,
                'context': _clean_context(context), 'title': _group_label(context, levels, {'Campaign'}),
                'campaign': _display('Campaign', context.get('campaign')) if context.get('campaign') else None,
                'levers': rows[:MAX_LEVERS], 'total_behind': sum(item['gap'] for item in rows), 'count': len(rows),
            })
    return items


def loss_kind(row: dict[str, Any], formulas: dict[str, str]) -> str:
    """How a KPI loses its points: on calls and tests that did not complete (the success ratios: the Non-Qualified
    Calls), on completed ones below the minimum of the other Reliable KPIs (POLQA 1.6 or less, the lowest throughputs),
    on completed ones below the threshold of the other ratios, or as a quality shortfall (averages, medians,
    percentiles and packet loss)."""
    formula = (formulas.get(str(row.get('kpi_code'))) or '').strip()
    if _SUCCESS_RATIO.fullmatch(formula) or (not formula and 'SUCCESS' in str(row.get('kpi') or '').upper()):
        return 'not_completed'
    if str(row.get('kpi_type') or '').casefold() == 'reliable':
        return 'below_minimum'
    if not formula or _AGGREGATE_FORMULA.fullmatch(formula) or 'totalpacketlost' in formula:
        return 'quality'
    return 'below_par'


def loss_kinds(table: dict[str, Any], formulas: dict[str, str]) -> list[dict[str, Any]]:
    """Each kind of loss with what it counts and the KPIs of the table (the scored ones) it holds."""
    names: dict[str, dict[str, None]] = {kind: {} for kind in LOSS_KINDS}
    for row in _kpi_rows(table):
        if (_number(row.get('max_points')) or 0) > 0:
            names[loss_kind(row, formulas)].setdefault(_UNIT.sub('', str(row.get('kpi') or row['kpi_code'])), None)
    return [{'key': kind, 'label': LOSS_KIND_LABELS[kind], 'description': LOSS_KIND_DESCRIPTIONS[kind],
             'kpis': list(names[kind])} for kind in LOSS_KINDS]


def _losses(table: dict[str, Any], operator: str, formulas: dict[str, str]) -> tuple[dict[str, float], dict[str, list]]:
    parts = dict.fromkeys(LOSS_KINDS, 0.0)
    kpis: dict[str, list] = {kind: [] for kind in LOSS_KINDS}
    for row in _kpi_rows(table):
        maximum = maximum_of(row, operator)
        points = _number(((row.get('values') or {}).get(operator) or {}).get('points'))
        if maximum <= 0 or points is None:
            continue
        lost = max(0.0, maximum - points)
        kind = loss_kind(row, formulas)
        parts[kind] += lost
        if lost > 0:
            kpis[kind].append({'kpi': row.get('kpi'), 'service': _service(row), 'lost': lost})
    return parts, {kind: sorted(rows, key=lambda item: -item['lost'])[:3] for kind, rows in kpis.items()}


def _service_losses(table: dict[str, Any], operator: str, formulas: dict[str, str]) -> dict[str, dict[str, Any]]:
    """The points lost on Voice and on Data by kind, with the KPIs that lose most: every kind of Voice (``kpis``), the
    failed Data tests, not completed or below the minimum (``failed_kpis``), and the Data below the thresholds or short of
    quality (``below_kpis``)."""
    services: dict[str, dict[str, Any]] = {}
    for row in _kpi_rows(table):
        maximum = maximum_of(row, operator)
        points = _number(((row.get('values') or {}).get(operator) or {}).get('points'))
        if maximum <= 0 or points is None or maximum - points <= 0:
            continue
        lost, kind, service = maximum - points, loss_kind(row, formulas), _service(row)
        entry = services.setdefault(service, {**dict.fromkeys(LOSS_KINDS, 0.0), 'kpis': [], 'failed_kpis': [], 'below_kpis': []})
        entry[kind] += lost
        kpi = {'kpi': row.get('kpi'), 'lost': lost, 'kind': kind}
        entry['kpis'].append(kpi)
        entry['failed_kpis' if kind in FAILED_KINDS else 'below_kpis'].append(kpi)
    for entry in services.values():
        for key in ('kpis', 'failed_kpis', 'below_kpis'):
            entry[key] = sorted(entry[key], key=lambda item: -item['lost'])[:3]
    return services


def _points_at_stake(scopes, levels: list[str], environment: str, formulas: dict[str, str]) -> list[dict[str, Any]]:
    """Per scope (its latest campaign): the points each operator lost on calls and tests not completed, below the
    minimum of the Reliable KPIs, below the KPI thresholds and as a quality shortfall, in all environments and in each
    one, with what each kind counts and its KPIs."""
    items = []
    for members in _scope_groups(scopes, environment):
        latest = members[-1]
        table = latest[environment]
        names = ([name for name in latest if name != COMBINED] if environment == COMBINED else [])
        operators = []
        for operator in table.get('operators', []):
            parts, kpis = _losses(table, operator, formulas)
            total = (_number((((table.get('total') or {}).get('values') or {}).get(operator) or {}).get('points')))
            if total is None:
                continue
            by_environment = {name: _losses(latest[name], operator, formulas)[0] for name in names
                              if any((_number(row.get('max_points')) or 0) > 0 for row in _kpi_rows(latest[name]))}
            operators.append({**_styles(table, operator), 'points': total, 'lost': sum(parts.values()),
                              'parts': parts, 'environments': by_environment, 'kpis': kpis,
                              'services': _service_losses(table, operator, formulas)})
        if not operators:
            continue
        context = table.get('context') or {}
        items.append({
            'environment': environment, 'context': _clean_context(context),
            'title': _group_label(context, levels, {'Campaign'}),
            'campaign': _display('Campaign', context.get('campaign')) if context.get('campaign') else None,
            'maximum': _number((table.get('total') or {}).get('max_points')), 'operators': operators,
            'kinds': loss_kinds(table, formulas),
        })
    return items


def _location_rankings(summaries: dict[tuple, dict[str, Any]], levels: list[str], environment: str,
                       cities: dict[str, Any]) -> list[dict[str, Any]]:
    """Every City, Cluster or Region of the latest campaign ranked by its share of the points, per operator: its Voice
    and Data shares, its change since the previous campaign, the points it lost, its GAP to the reference and, for
    cities and routes, the vendors of the cells that served their tests."""
    items = []
    for level in [level for level in LOCATION_LEVELS if level in levels]:
        field = _LEVEL_FIELDS[level]
        groups: dict[tuple, list[dict[str, Any]]] = {}
        for summary in summaries.values():
            context = summary['context']
            if context.get(field) in (None, ''):
                continue
            key = tuple((name, context.get(name)) for name in _CONTEXT_FIELDS if name not in (field, 'campaign'))
            groups.setdefault(key, []).append(summary)
        for members in groups.values():
            campaigns = sorted({member['context'].get('campaign') for member in members
                                if member['context'].get('campaign')}, key=campaign_sort_key)
            latest = campaigns[-1] if campaigns else None
            previous = campaigns[-2] if len(campaigns) > 1 else None
            current = [member for member in members if member['context'].get('campaign') == latest]
            if len(current) < 2:
                continue
            before = {member['context'][field]: member for member in members
                      if previous and member['context'].get('campaign') == previous}
            styles: dict[str, dict[str, Any]] = {}
            for member in current:
                for item in member['operators']:
                    styles.setdefault(item['operator'], item)
            reference = current[0].get('baseline_operator')
            for operator, style in styles.items():
                rows = []
                for member in current:
                    item = next((entry for entry in member['operators'] if entry['operator'] == operator), None)
                    if item is None:
                        continue
                    shares = _location_shares(member, item)
                    earlier = before.get(member['context'][field])
                    old = next((entry for entry in (earlier or {}).get('operators', []) if entry['operator'] == operator), None)
                    base = next((entry for entry in member['operators'] if entry['operator'] == reference), None)
                    base_shares = _location_shares(member, base) if base and operator != reference else None
                    name = _display(level, member['context'][field])
                    place = cities.get(name) or {} if level == 'City' else {}
                    vendors = place.get('vendor_tests') or {}
                    total_tests = sum(vendors.values())
                    rows.append({
                        'location': name, 'kind': place.get('kind', 'place') if level == 'City' else level.lower(),
                        'points': item['total'], 'maximum': member['maximum'], **shares,
                        'lost': member['maximum'] - item['total'], 'complete': item['complete'],
                        'delta': (shares['percent'] - _location_shares(earlier, old)['percent']) if old else None,
                        'reference_percent': base_shares['percent'] if base_shares else None,
                        'gap': shares['percent'] - base_shares['percent'] if base_shares else None,
                        'voice_gap': (shares['voice_percent'] - base_shares['voice_percent']
                                      if base_shares and None not in (shares['voice_percent'], base_shares['voice_percent']) else None),
                        'data_gap': (shares['data_percent'] - base_shares['data_percent']
                                     if base_shares and None not in (shares['data_percent'], base_shares['data_percent']) else None),
                        'vendors': [{'name': vendor, 'share': count / total_tests * 100}
                                    for vendor, count in sorted(vendors.items(), key=lambda pair: -pair[1])[:2]
                                    if total_tests and count / total_tests >= .1],
                    })
                if not rows:
                    continue
                rows.sort(key=lambda row: (-row['percent'], row['location']))
                context = current[0]['context']
                items.append({
                    'environment': environment, 'level': level, **{key: style[key] for key in ('operator', 'label', 'color')},
                    'is_reference': operator == reference, 'reference': reference,
                    'reference_label': (styles.get(reference) or {}).get('label') or reference,
                    'title': _group_label(context, levels, {level, 'Campaign'}),
                    'context': _clean_context({**context, field: None}),
                    'campaign': _display('Campaign', latest) if latest else None,
                    'previous_campaign': _display('Campaign', previous) if previous else None,
                    'rows': rows,
                })
    return items


def _location_shares(summary: dict[str, Any], item: dict[str, Any]) -> dict[str, float | None]:
    return {'percent': item['total'] / summary['maximum'] * 100 if summary['maximum'] else 0.0,
            'voice_percent': item['voice'] / summary['max_voice'] * 100 if summary['max_voice'] else None,
            'data_percent': item['data'] / summary['max_data'] * 100 if summary['max_data'] else None}


def _campaign_scope(score_tables: list[dict[str, Any]], configuration: dict[str, Any], result: dict[str, Any] | None,
                    environments: list[str]) -> list[dict[str, Any]]:
    """How the measurements ran: the campaigns and dates, the environments and their points, the cities and routes and
    the tests of each operator in each environment (the latest campaign)."""
    campaigns = sorted({table['context'].get('campaign') for table in score_tables if table['context'].get('campaign')},
                       key=campaign_sort_key)
    # Split by Campaign, the tests are those of the latest campaign; otherwise those of every campaign scored.
    latest = campaigns[-1] if campaigns else None
    if not campaigns:
        # Without Campaign in the Split by, the campaigns of the CDRs scored (those of the Campaign filter).
        campaigns = sorted({str(campaign).strip() for campaign in (result or {}).get('campaigns') or []
                            if str(campaign or '').strip()}, key=campaign_sort_key)
    tests: dict[str, dict[str, dict[str, int]]] = {}
    counts = (result or {}).get('test_counts')
    if isinstance(counts, list):
        # The tests of each group of the calculation, per operator, CDR type and environment.
        for entry in counts:
            if latest and entry.get('campaign') != latest or not entry.get('environment'):
                continue
            target = tests.setdefault(str(entry.get('operator')), {}).setdefault(str(entry.get('kind')), {})
            target[str(entry['environment'])] = target.get(str(entry['environment']), 0) + int(entry.get('tests') or 0)
    else:
        # Results saved before: the samples of the most measured KPI of each CDR type.
        for table in score_tables:
            context = table['context']
            name = str(context.get('environment'))
            if name == COMBINED or (latest and context.get('campaign') != latest):
                continue
            for operator in table.get('operators', []):
                largest: dict[str, int] = {}
                for row in _kpi_rows(table):
                    kind = str(row.get('source_kind') or '').casefold() or 'data'
                    count = ((row.get('values') or {}).get(operator) or {}).get('sample_count') or 0
                    largest[kind] = max(largest.get(kind, 0), int(count))
                target = tests.setdefault(operator, {})
                for kind, count in largest.items():
                    if count:
                        target.setdefault(kind, {})[name] = target.get(kind, {}).get(name, 0) + count
    styles = operator_styles(score_tables)
    scope = configuration.get('scope', {}).get('environments', {})
    maxima: dict[str, float] = {}
    for metric in configuration.get('metrics', []):
        for name, context in (metric.get('contexts') or {}).items():
            maxima[name] = maxima.get(name, 0.0) + (_number(context.get('max_points')) or 0.0)
    places = (((result or {}).get('points_loss') or {}).get('areas') or {}).get('City') or {}
    item = {
        'campaigns': [_display('Campaign', campaign) for campaign in campaigns],
        'latest_campaign': _display('Campaign', campaigns[-1]) if campaigns else None,
        # The campaign whose tests are counted (None for those of several campaigns together).
        'tests_campaign': _display('Campaign', latest or campaigns[0]) if latest or len(campaigns) == 1 else None,
        'window': (result or {}).get('test_window'),
        'environments': [{'name': name, 'label': str((scope.get(name) or {}).get('display_name') or name),
                          'max_points': maxima.get(name, 0.0)} for name in scope],
        'operators': [{'operator': operator, 'label': style.get('label') or operator, 'color': style.get('color')}
                      for operator, style in sorted(styles.items(), key=lambda pair: (pair[1].get('position', 99), pair[0]))],
        'tests': tests,
        'places': {'cities': sum(1 for entry in places.values() if entry.get('kind') != 'route'),
                   'routes': sum(1 for entry in places.values() if entry.get('kind') == 'route')} if places else None,
    }
    return [{**item, 'environment': environment} for environment in environments]


def _bearing_label(latitude: float, longitude: float, places: dict[str, Any]) -> str:
    """Where a point is, from the nearest city of the measurements: near Leeds, or 14 km north-east of Leeds."""
    from math import atan2, cos, degrees, radians, sqrt
    best = None
    for name, place in places.items():
        if place.get('kind') == 'route' or place.get('latitude') is None or name == 'Not specified':
            continue
        dy = (latitude - place['latitude']) * 111.2
        dx = (longitude - place['longitude']) * 111.2 * cos(radians(latitude))
        distance = sqrt(dx * dx + dy * dy)
        if best is None or distance < best[0]:
            best = (distance, name, dx, dy)
    if best is None:
        return f'{latitude:.2f}, {longitude:.2f}'
    distance, name, dx, dy = best
    if distance < 8:
        return f'near {name}'
    direction = _COMPASS[round((degrees(atan2(dx, dy)) % 360) / 45) % 8]
    return f'{distance:,.0f} km {direction} of {name}'


VENDORS_TOTAL_LABEL = 'All vendors (weighted by tests)'


def _vendor_series_together(series: list[tuple[dict[str, Any], int, dict[str, dict[str, float]]]]) -> list[dict[str, Any]]:
    """The Points lost per Vendor of each series; with the scoring split by Vendor, the Vendor series of each operator
    together in one table (``by_vendor``).

    Split by Vendor, each Vendor is scored on its own tests, so its table would hold that Vendor alone: a row per Vendor
    gives instead the points it costs the operator (the points its own scoring loses in proportion to its share of the
    tests, ``points``, with their share), the points its own scoring loses (``own_points``, all on the same scale, so
    they compare directly), its share of the tests of the operator and the cities and routes that lose most (weighted
    the same way). Unknown and the Mixed Vendors are muted. The rows add up to the total, the average of the Vendors
    weighted by their tests (by the Vendors alone without tests counted).
    """
    from src.modules.cdr_analysis.cdr_reporting import VENDOR_UNKNOWN
    from src.modules.scoring.scoring_points_loss import NOT_SPECIFIED
    items: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}
    for item, tests, city_losses in series:
        vendor = item['context'].get('vendor')
        if vendor in (None, ''):
            items.append(item)
            continue
        context = {field: value for field, value in item['context'].items() if field != 'vendor'}
        key = json.dumps([item['environment'], item['operator'], context], sort_keys=True, default=str)
        if key not in groups:
            groups[key] = {**{field: item[field] for field in ('environment', 'operator', 'label', 'color', 'is_reference')},
                           'context': context, 'rows': [], 'by_vendor': True, 'total_label': VENDORS_TOTAL_LABEL}
            items.append(groups[key])
        cities: dict[str, float] = {}
        for losses in city_losses.values():
            for city, points in losses.items():
                if city != NOT_SPECIFIED:
                    cities[city] = cities.get(city, 0.0) + points
        name = str(vendor)
        groups[key]['rows'].append({
            'name': name, 'identified': name != VENDOR_UNKNOWN and 'Mixed' not in name,
            'points': item['total'], 'share': None, 'tests': tests,
            'environments': list(dict.fromkeys(environment for row in item['rows'] for environment in row['environments'])),
            'cities': [{'name': city, 'points': points} for city, points in sorted(cities.items(), key=lambda pair: -pair[1])[:3]],
        })
    for group in groups.values():
        rows = group['rows']
        counted = sum(row['tests'] for row in rows)
        # Ticket #115: each Vendor costs the operator its own points lost in proportion to its share of the tests, so
        # the rows add up to the total; its own scoring stays beside it to compare the Vendors on the same scale.
        for row in rows:
            tests = row.pop('tests')
            row['tests_share'] = tests / counted * 100 if counted else None
            weight = tests / counted if counted else 1 / len(rows)
            row['own_points'] = row['points']
            row['points'] = row['own_points'] * weight
            row['cities'] = [{'name': city['name'], 'points': city['points'] * weight} for city in row['cities']]
        total = sum(row['points'] for row in rows)
        for row in rows:
            row['share'] = row['points'] / total * 100 if total else 0.0
        group['rows'] = sorted(rows, key=lambda row: -row['points'])
        group['has_tests'] = bool(counted)
        group['total'] = total
    return items


def _class_series_together(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Points lost per RAN Vendor of each operator; with the scoring split by Vendor, its Vendor series in one table
    (``vendors_together``), so every RAN Vendor of the operator is in it.

    Split by Vendor, each Vendor is scored on its own tests: its points lost count in proportion to its share of the
    tests of the operator (as the total of the Points lost per Vendor, the average of the Vendors weighted by their
    tests), so the rows of every Vendor add up to that total; a RAN Vendor in several series (MIX) adds them up.
    """
    from src.modules.scoring.scoring_points_loss import NOT_SPECIFIED
    items: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if entry['context'].get('vendor') in (None, ''):
            items.append(entry)
            continue
        context = {field: value for field, value in entry['context'].items() if field != 'vendor'}
        key = json.dumps([entry['environment'], entry['operator'], context], sort_keys=True, default=str)
        if key not in groups:
            groups[key] = {**{field: entry[field] for field in ('environment', 'operator', 'label', 'color', 'is_reference')},
                           'context': context, 'series': []}
            items.append(groups[key])
        groups[key]['series'].append(entry)
    for group in groups.values():
        series = group.pop('series')
        counted = sum(entry.get('tests') or 0 for entry in series)
        rows: dict[str, dict[str, Any]] = {}
        for entry in series:
            weight = (entry.get('tests') or 0) / counted if counted else 1 / len(series)
            for row in entry['rows']:
                target = rows.setdefault(row['name'], {'name': row['name'], 'identified': row['identified'], 'points': 0.0,
                                                       'tests': 0, 'environments': [], 'cities': {}})
                target['points'] += row['points'] * weight
                target['tests'] += row.get('tests') or 0
                target['environments'] = list(dict.fromkeys([*target['environments'], *(row.get('environments') or [])]))
                for city in row.get('cities') or []:
                    target['cities'][city['name']] = target['cities'].get(city['name'], 0.0) + city['points'] * weight
        total = sum(row['points'] for row in rows.values())
        group['rows'] = [{
            **row, 'share': row['points'] / total * 100 if total else 0.0,
            'tests_share': row['tests'] / counted * 100 if counted else None,
            'rate': row['points'] / row['tests'] * RATE_TESTS if row['tests'] >= MIN_CLASS_RATE_TESTS else None,
            'cities': [{'name': city, 'points': points} for city, points in sorted(row['cities'].items(), key=lambda pair: -pair[1])[:3]
                       if city != NOT_SPECIFIED],
        } for row in sorted(rows.values(), key=lambda row: -row['points'])]
        group.update({'total': total, 'has_tests': bool(counted), 'has_counts': True, 'tests': counted,
                      'rate_tests': RATE_TESTS, 'rate_minimum': MIN_CLASS_RATE_TESTS,
                      'rate': total / counted * RATE_TESTS if counted >= MIN_CLASS_RATE_TESTS else None,
                      'vendors_together': True, 'total_label': VENDORS_TOTAL_LABEL})
    return items


def _serving_views(maps: list[dict[str, Any]], result: dict[str, Any] | None) -> dict[str, list[dict[str, Any]]]:
    """The Points Lost of each operator per Vendor, Site Type, site and route stretch, from its points-lost maps: each
    with its share of the points lost and, for vendors and kinds of site, its share of the tests; and per RAN Vendor
    and site type (Legacy, eMOCN, NNS) with their tests too and the points they lose per 1,000 of them."""
    from src.modules.scoring.scoring_points_loss import CLASS_FIELDS, NOT_SPECIFIED, OTHER, SITE, SITE_TYPE, STRETCH, VENDOR
    document = (result or {}).get('points_loss') or {}
    places = (document.get('areas') or {}).get('City') or {}
    keys = [key for key in (document.get('shares') or [{}])[0]
            if key not in {'environment', 'kpi_code', 'areas', 'weight', 'tests'}]
    tests = _series_tests(document, keys)
    # sites_unidentified: the operators none of whose serving cells is in the cell inventories, so no site of theirs can
    # be reviewed.
    views: dict[str, list[dict[str, Any]]] = {'vendor_losses': [], 'site_type_losses': [], 'sites_to_review': [],
                                              'sites_unidentified': [], 'route_stretches': [],
                                              **{view: [] for view in CLASS_VIEWS.values()}}
    sites_by_series: dict[tuple, dict[str, dict[str, Any]]] = {}
    # The Vendor table of each series, with its tests and the points each City loses per Vendor.
    vendor_series: list[tuple[dict[str, Any], int, dict[str, dict[str, float]]]] = []
    for item in maps:
        field = item['field']
        if field not in (VENDOR, SITE_TYPE, SITE, STRETCH, *CLASS_FIELDS):
            continue
        context = {**item['context'], 'operator': item['operator']}
        identity = tuple(context.get(key) if key != 'operator' else item['operator'] for key in keys)
        environment_key = None if item['environment'] == COMBINED else item['environment']
        base = {key: item[key] for key in ('environment', 'operator', 'label', 'color', 'is_reference', 'context', 'total')}
        if field in (VENDOR, SITE_TYPE, *CLASS_FIELDS):
            counts = (tests.get((identity, environment_key)) or {}).get(field) or {}
            counted = sum(counts.values())
            rows = []
            for area in item['areas']:
                name = area['name']
                rows.append({
                    'name': 'Not identified' if name == NOT_SPECIFIED else name, 'identified': name != NOT_SPECIFIED,
                    'points': area['points'], 'share': area['share'] * 100,
                    'tests_share': counts.get(name, 0) / counted * 100 if counted else None,
                    'environments': area.get('environments') or [],
                    'cities': [{'name': city, 'points': points} for city, points in sorted(
                        ((item.get('city_losses') or {}).get(name) or {}).items(), key=lambda pair: -pair[1])[:3]
                        if city != NOT_SPECIFIED],
                    # A RAN Vendor or site type: its tests and the points it loses per 1,000 of them.
                    **({'tests': counts.get(name, 0),
                        'rate': area['points'] / counts[name] * RATE_TESTS if counts.get(name, 0) >= MIN_CLASS_RATE_TESTS else None}
                       if field in CLASS_FIELDS else {}),
                })
            entry = {**base, 'rows': rows, 'has_tests': bool(counted)}
            if field in CLASS_FIELDS:
                entry.update({'has_counts': True, 'tests': counted, 'rate_tests': RATE_TESTS, 'rate_minimum': MIN_CLASS_RATE_TESTS,
                              'rate': item['total'] / counted * RATE_TESTS if counted >= MIN_CLASS_RATE_TESTS else None})
                views[CLASS_VIEWS[field]].append(entry)
            elif field == VENDOR:
                vendor_series.append((entry, counted, item.get('city_losses') or {}))
            else:
                views['site_type_losses'].append(entry)
        elif field == SITE:
            failures = item.get('failures') or {}
            sites = {}
            for area in item['areas']:
                if area['name'] in (NOT_SPECIFIED, OTHER):
                    continue
                sites[area['name']] = {'key': area['name'], 'site': area.get('site') or area['name'],
                                       'network': area.get('network'), 'vendor': area.get('vendor'),
                                       'city': area.get('city'), 'region': area.get('region'), 'latitude': area.get('latitude'),
                                       'longitude': area.get('longitude'), 'points': area['points'],
                                       'failures': failures.get(area['name'])}
            series = tuple((key, value) for key, value in sorted(item['context'].items()) if key != 'campaign')
            sites_by_series.setdefault((item['operator'], item['environment'], series), {})[
                item['context'].get('campaign') or ''] = {'base': base, 'sites': sites,
                                                          'unidentified': sum(area['points'] for area in item['areas']
                                                                              if area['name'] == NOT_SPECIFIED)}
        else:
            routes: dict[str, list[dict[str, Any]]] = {}
            for area in item['areas']:
                if area['name'] in (NOT_SPECIFIED, OTHER) or area.get('latitude') is None:
                    continue
                route = area.get('route_name') or area['name'].split('\x1e')[0]
                routes.setdefault(route, []).append({
                    'points': area['points'], 'latitude': area['latitude'], 'longitude': area['longitude'], 'vendor': area.get('vendor'),
                    'region': area.get('region')})
            ordered = sorted(routes.items(), key=lambda pair: -sum(row['points'] for row in pair[1]))[:MAX_STRETCH_ROUTES]
            if ordered:
                from src.modules.scoring.scoring_where_to_act import _landmarks
                stretch_routes = [{
                    'route': route, 'points': sum(row['points'] for row in stretches),
                    'path': (places.get(route) or {}).get('points') or [],
                    'stretches': [{'label': _bearing_label(row['latitude'], row['longitude'], places), **row}
                                  for row in sorted(stretches, key=lambda row: -row['points'])[:MAX_ROUTE_STRETCHES]],
                    # [latitude, longitude, points, performance owner (Region)] of every stretch.
                    'all_stretches': [[row['latitude'], row['longitude'], round(row['points'], 3), row.get('region') or '']
                                      for row in stretches],
                } for route, stretches in ordered]
                # The measured cities around each route, to name its map.
                for stretch_route in stretch_routes:
                    stretch_route['landmarks'] = _landmarks(stretch_route, places)
                views['route_stretches'].append({**base, 'routes': stretch_routes})
    views['vendor_losses'] = _vendor_series_together(vendor_series)
    views['ran_vendor_losses'] = _class_series_together(views['ran_vendor_losses'])
    for (operator, environment, _series), by_campaign in sites_by_series.items():
        campaigns = sorted(by_campaign, key=campaign_sort_key)
        latest = by_campaign[campaigns[-1]]
        earlier = campaigns[:-1][-2:]
        rows = []
        for site in sorted(latest['sites'].values(), key=lambda row: -row['points'])[:MAX_SITES]:
            history = [{'campaign': _display('Campaign', campaign) if campaign else '',
                        'points': (by_campaign[campaign]['sites'].get(site['key']) or {}).get('points'),
                        'failures': (by_campaign[campaign]['sites'].get(site['key']) or {}).get('failures')}
                       for campaign in earlier]
            recurring = any((entry['points'] or 0) > 0 for entry in history)
            heavy = site['points'] >= SITE_PRIORITY_POINTS
            rows.append({**site, 'history': history,
                         'priority': 'High' if heavy and recurring else 'Medium' if heavy or recurring else 'Low'})
        if rows:
            views['sites_to_review'].append({
                **latest['base'], 'campaign': _display('Campaign', campaigns[-1]) if campaigns[-1] else None,
                'earlier_campaigns': [_display('Campaign', campaign) for campaign in earlier if campaign],
                'rows': rows, 'listed_points': sum(row['points'] for row in rows),
                'unidentified': latest['unidentified'], 'priority_points': SITE_PRIORITY_POINTS,
            })
        elif latest['unidentified'] > 0:
            views['sites_unidentified'].append({
                **latest['base'], 'campaign': _display('Campaign', campaigns[-1]) if campaigns[-1] else None,
                'unidentified': latest['unidentified'],
            })
    return views
