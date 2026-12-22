"""National & Geographical Areas Trends: the National scoring next to the scoring of chosen cities and areas.

A scoring job can ask for an area summary, also with Region, Cluster or City filters: the summary is always scored
on the whole country (the job's other filters apply). The same job, from the CDR rows it already loaded (those of the
whole country, read apart when the job has area filters, or, when the summary has campaigns of its own, from the CDRs
of those campaigns), then calculates up to three scorings with different Split by levels:

* National: Operator, split by the summary's time split;
* the chosen cities (for example London), each scored with its own tests only;
* the breakdown: one scoring per Region, Cluster or City.

The time split of the summary aggregates every selected CDR into one value (All), splits by
Campaign, or splits by the Daily, Weekly, Monthly, Quarterly or Yearly period of the start time
of each test. Each area is scored with its own measurements: KPI values (rates, medians,
P90...) are not additive and the points come from non-linear thresholds, so they cannot be
derived from the National scoring. A calculation equal to the job's own reuses the job's result.

The Geographical views of a job split by no Region, Cluster or City are calculated the same way, from the job's own
rows and filters: one scoring per Region and one of the separate cities of its National & Geographical Areas Trends,
or of London when they have none (see ``geographical_passes``).
"""
from __future__ import annotations

from functools import partial
from typing import Any, Callable

import pandas as pd

from src.modules.cdr.cdr_auto_selection import campaign_presets
from src.modules.cdr.column_names import campaign_sort_key, column_identity, resolve_column_name
from src.modules.scoring.scoring import START_TIME_COLUMNS, normalize_time_split

AREA_SUMMARY_BREAKDOWNS = ('Region', 'Cluster', 'City')
GEOGRAPHIC_FILTER_FIELDS = ('Region', 'Cluster', 'City')
# All aggregates every selected CDR; Campaign splits by campaign; the periods split by the tests' start time.
# The maps of the Postal Codes a Saved Scoring can choose instead of the full postcodes (see postal_areas).
OTHER_POSTAL_MAPS = ('place', 'own')
AREA_SUMMARY_TIME_SPLITS = ('All', 'Campaign', 'Daily', 'Weekly', 'Monthly', 'Quarterly', 'Yearly')
NATIONAL = 'National'
# The parts of the Country Areas & Scoring Trends of a job that can be switched off.
AREA_SUMMARY_PARTS = ('country_areas', 'trends')
# The optional steps calculated apart from the scoring, each in its own tab (off by default): switching one on or off never
# calculates the scoring again (they are not part of its identity nor of its result).
# (The Route Comparison was one of them; now in CDR Analysis, its key is still left out of the identity of a scoring saved with it.)
# The GAP by Core Node holds its settings (see scoring_core_nodes.normalize_request), calculated in the background once the
# scoring is ready.
OPTIONAL_PAGES = ('methodology_impact', 'route_comparison', 'core_nodes')
# The Areas and Cities on their own of the National & Country Areas Trends, when they are not those of Country Areas.
TREND_AREA_KEYS = ('trend_breakdown', 'trend_cities', 'trend_main_cities', 'trend_region_groups')
# The prefix of the warnings of the summary (summaries calculated before name it National & Areas Trends or National
# & Area Summary).
WARNING_PREFIXES = ('National & Country Areas Trends:', 'National & Geographical Areas Trends:', 'National & Areas Trends:',
                    'National & Area Summary:')
_CITY_COLUMNS = ('City', 'G_Level_4')
_REGION_COLUMNS = ('Region',)
# Groups of Regions of Country Areas, each scored as one area with the tests of its Regions (for example VMO2 = VMO2 North
# + VMO2 South): [{'name': ..., 'regions': [...]}].
REGION_GROUPS_KEY = 'region_groups'
# The level of the cards and rankings of the groups of Regions (their rows are scored by Region, named after the group).
REGION_GROUP_LEVEL = 'Region group'
# The campaigns of Country Areas when it has campaigns of its own (an automatic choice such as Latest campaign included).
COUNTRY_CAMPAIGNS_KEY = 'country_campaigns'
# The areas shown in Country Areas and in the trends of Scoring Trends (each of the Areas, Cities on their own and groups of
# Regions, to include or exclude): only what is shown, never what is calculated, so not part of the identity of a scoring.
SHOWN_AREAS_KEY, TREND_SHOWN_AREAS_KEY = 'shown_areas', 'trend_shown_areas'
# The options of the Route Comparison (step 7), calculated apart from the scoring (see scoring_route_comparison).
ROUTE_OPTIONS_KEY = 'route_options'
VIEW_OPTIONS = (SHOWN_AREAS_KEY, TREND_SHOWN_AREAS_KEY, ROUTE_OPTIONS_KEY)
# The Geographical Areas & Scoring Trends of a job that chooses neither a Breakdown nor Separate cities (one saved when
# they could be left out): each Region and London.
DEFAULT_GEOGRAPHICAL_AREAS = {'breakdown': 'Region', 'cities': ['London']}
GEOGRAPHICAL_CITIES = tuple(DEFAULT_GEOGRAPHICAL_AREAS['cities'])
# Among the Separate cities of a request, the Main Cities of the workspace when it is calculated.
MAIN_CITIES_TOKEN = '@main-cities'
_AREA_IDENTITIES = {column_identity(field) for field in GEOGRAPHIC_FILTER_FIELDS}
# Saved per calculation: what the views of the summary read. The points-lost shares stay with the job's own result.
_PASS_RESULT_KEYS = ('scoring', 'totals', 'global_kpis', 'environment_scaling', 'aggregation_levels',
                     'aggregation_contract_version', 'campaigns', 'warnings', 'notices', 'baseline_aliases')


def normalize_trend_campaigns(values: Any) -> list[str]:
    """The campaigns of the summary: campaign names, or one automatic choice (Latest 2 campaigns…) alone."""
    names: dict[str, str] = {}
    for value in values if isinstance(values, (list, tuple, set)) else [values] if values else []:
        text = str(value or '').strip()[:200]
        if text:
            names.setdefault(text.casefold(), text)
    presets = campaign_presets(names.values())
    return presets[:1] if presets else list(names.values())


def normalize_shown_areas(value: Any) -> dict[str, Any] | None:
    """The areas a tab shows: ``{'values': [...], 'exclude': bool}`` (Include shows only those areas, Exclude every area but
    them), or None to show them all."""
    if not isinstance(value, dict):
        return None
    values = list(dict.fromkeys(str(item).strip() for item in value.get('values') or [] if str(item).strip()))
    return {'values': values, 'exclude': bool(value.get('exclude'))} if values else None


def area_shown(label: Any, shown: dict[str, Any] | None) -> bool:
    """Whether an area (by its label) is shown with ``shown`` (see normalize_shown_areas); National always is."""
    if not shown or str(label) == NATIONAL:
        return True
    return (str(label).casefold() in {value.casefold() for value in shown['values']}) != shown['exclude']


def shown_areas_of(area_summary: Any, *, trends: bool = False) -> dict[str, Any] | None:
    """The areas shown in Country Areas, or in the trends (their own, else those of Country Areas)."""
    if not isinstance(area_summary, dict):
        return None
    if trends and TREND_SHOWN_AREAS_KEY in area_summary:
        return normalize_shown_areas(area_summary.get(TREND_SHOWN_AREAS_KEY))
    return normalize_shown_areas(area_summary.get(SHOWN_AREAS_KEY))


def normalize_region_groups(value: Any) -> list[dict[str, Any]]:
    """The groups of Regions of a request: each with a name and its Regions, the first of each name, without empty ones."""
    groups: list[dict[str, Any]] = []
    names: set[str] = set()
    for item in value if isinstance(value, (list, tuple)) else []:
        if not isinstance(item, dict):
            continue
        regions = list(dict.fromkeys(str(region).strip() for region in item.get('regions') or [] if str(region).strip()))
        name = str(item.get('name') or '').strip() or ' + '.join(regions)
        if not regions or name.casefold() in names:
            continue
        names.add(name.casefold())
        groups.append({'name': name, 'regions': regions})
    return groups


# The groups of Regions each user has made in a workspace, offered in step 4 of every scoring (workspace state).
REGION_GROUPS_STATE_KEY = 'scoring-region-groups'


def load_region_groups(repository: Any, username: str) -> list[dict[str, Any]]:
    """The groups of Regions ``username`` has made in the workspace (none the first time)."""
    import json
    try:
        stored = json.loads(repository.get_workspace_state(REGION_GROUPS_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        return []
    users = stored.get('users') if isinstance(stored, dict) else None
    return normalize_region_groups((users or {}).get(str(username)) if isinstance(users, dict) else None)


def save_region_groups(repository: Any, username: str, value: Any) -> list[dict[str, Any]]:
    """Keep the groups of Regions of ``username`` in the workspace (the whole list); returns them as kept."""
    import json
    groups = normalize_region_groups(value)
    try:
        stored = json.loads(repository.get_workspace_state(REGION_GROUPS_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    users = stored.get('users') if isinstance(stored, dict) and isinstance(stored.get('users'), dict) else {}
    users[str(username)] = groups
    repository.set_workspace_state(REGION_GROUPS_STATE_KEY, json.dumps({'users': users}, sort_keys=True))
    return groups


def normalize_area_summary_request(area_summary: Any, context_filters: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """The Geographical Areas & Scoring Trends of a job, always included: the breakdown level and the separate cities
    of the Geographical Areas and of the National & Geographical Areas Trends, the time split of the trends and their
    campaigns (without campaigns of their own, the trends score the campaigns of the job). One without a breakdown or
    separate cities (none, or one saved when the trends could be left out) takes each Region and London.

    The summary is scored on the whole country, whatever Region, Cluster or City filters the job has
    (see ``whole_country_filters``).
    """
    area_summary = area_summary if isinstance(area_summary, dict) else {}
    breakdown, cities, main_cities = _normalized_areas(area_summary.get('breakdown'), area_summary.get('cities'),
                                                       area_summary.get('main_cities'))
    split = str(area_summary.get('time_split') or '').strip().casefold()
    time_split = next((name for name in AREA_SUMMARY_TIME_SPLITS if name.casefold() == split), 'Campaign')
    normalized = {'breakdown': breakdown, 'cities': cities, 'time_split': time_split}
    if main_cities:
        normalized['main_cities'] = True
    # The groups of Regions of Country Areas (only said when there are some, so a request of before keeps its identity).
    region_groups = normalize_region_groups(area_summary.get(REGION_GROUPS_KEY))
    if region_groups:
        normalized[REGION_GROUPS_KEY] = region_groups
    # (Only when asked: every other request keeps the form, and the identity, it had.)
    if area_summary.get('postal_codes'):
        normalized['postal_codes'] = True
        # (The default map, the full postcodes, is not said: Saved Scorings of before keep their form.)
        if area_summary.get('postal_map') in OTHER_POSTAL_MAPS:
            normalized['postal_map'] = area_summary['postal_map']
    campaigns = normalize_trend_campaigns(area_summary.get('campaigns'))
    # (Without campaigns of its own, the request keeps the form of the summaries saved before they had any.)
    if campaigns:
        normalized['campaigns'] = campaigns
    # The campaigns of Country Areas, when it has its own (else those of the job).
    country_campaigns = normalize_trend_campaigns(area_summary.get(COUNTRY_CAMPAIGNS_KEY))
    if country_campaigns:
        normalized[COUNTRY_CAMPAIGNS_KEY] = country_campaigns
    # The areas shown (only said when some are chosen).
    for key in (SHOWN_AREAS_KEY, TREND_SHOWN_AREAS_KEY):
        if shown := normalize_shown_areas(area_summary.get(key)):
            normalized[key] = shown
    # The Areas and Cities on their own of the National & Country Areas Trends: those of Country Areas unless the request
    # gives its own (only kept when they differ, so a request of before keeps its identity).
    if any(key in area_summary for key in TREND_AREA_KEYS):
        trend = _normalized_areas(area_summary.get('trend_breakdown'), area_summary.get('trend_cities'),
                                  area_summary.get('trend_main_cities'))
        # (Their groups of Regions too: those of Country Areas unless they have their own.)
        trend_groups = normalize_region_groups(area_summary.get('trend_region_groups'))
        if trend != (breakdown, cities, main_cities) or trend_groups != region_groups:
            normalized['trend_breakdown'], normalized['trend_cities'] = trend[0] or 'None', trend[1]
            if trend[2]:
                normalized['trend_main_cities'] = True
            if trend_groups:
                normalized['trend_region_groups'] = trend_groups
    # Country Areas and Scoring Trends can be switched off: they are then not calculated and their tabs hide. (Only
    # said when off: every other request keeps the form, and the identity, it had.)
    for part in AREA_SUMMARY_PARTS:
        if area_summary.get(part) is False:
            normalized[part] = False
    # The NNS Break-down, with its own configuration, is only said when it is switched on (see scoring_nns_breakdown).
    from src.modules.scoring.scoring_nns_breakdown import KEY as NNS_KEY, normalize_request as normalize_nns_request
    nns = normalize_nns_request(area_summary.get(NNS_KEY))
    if nns:
        normalized[NNS_KEY] = nns
    # Methodology Impact: only said when switched on. (The Route Comparison, once a step of the scoring, is in CDR
    # Analysis: a request of before that has it keeps nothing of it.)
    for page in OPTIONAL_PAGES:
        if area_summary.get(page) is True and page not in ('route_comparison', 'core_nodes'):
            normalized[page] = True
    # The GAP by Core Node, with its settings, only when switched on.
    from src.modules.scoring.scoring_core_nodes import normalize_request as normalize_core_nodes_request
    core_nodes = normalize_core_nodes_request(area_summary.get('core_nodes'))
    if area_summary.get('node_impact'):
        from src.modules.scoring.node_impact import normalize
        normalized['node_impact'] = normalize(area_summary['node_impact'])
    if core_nodes:
        normalized['core_nodes'] = core_nodes
    return normalized


def _normalized_areas(breakdown: Any, cities: Any, main_cities: Any) -> tuple[str | None, list[str], bool]:
    """A Breakdown (Areas) and its Cities on their own as a request keeps them: Main Cities (the flag, or its token among
    the cities) stand for the Main Cities of the workspace when it is calculated."""
    cities = list(cities) if isinstance(cities, (list, tuple)) else []
    main = bool(main_cities) or any(str(city).strip() == MAIN_CITIES_TOKEN for city in cities)
    explicit = {'breakdown': breakdown, 'cities': [city for city in cities if str(city).strip() != MAIN_CITIES_TOKEN]}
    if main:
        # (They are Separate cities: no breakdown is then a choice, not one saved without areas.)
        chosen = geographical_areas({**explicit, 'cities': ['-']})[0]
        listed = geographical_areas({'breakdown': 'Region', 'cities': explicit['cities']})[1] if explicit['cities'] else []
        return chosen, listed, True
    chosen, listed = geographical_areas(explicit)
    return chosen, listed, False


def country_area_summary(area_summary: Any) -> Any:
    """The Areas and Cities on their own of the Country Areas tab (the request without those of the trends)."""
    if not isinstance(area_summary, dict):
        return area_summary
    return {key: value for key, value in area_summary.items() if key not in TREND_AREA_KEYS}


def trend_area_summary(area_summary: Any) -> Any:
    """The request as the National & Country Areas Trends score it: with their own Areas and Cities on their own when
    they have some, else those of Country Areas."""
    if not isinstance(area_summary, dict) or 'trend_cities' not in area_summary:
        return country_area_summary(area_summary)
    trend = country_area_summary(area_summary)
    breakdown = area_summary.get('trend_breakdown')
    trend['breakdown'] = None if breakdown in (None, 'None') else breakdown
    trend['cities'] = list(area_summary.get('trend_cities') or [])
    trend.pop('main_cities', None)
    if area_summary.get('trend_main_cities'):
        trend['main_cities'] = True
    # Their own groups of Regions (none when they have none).
    trend.pop(REGION_GROUPS_KEY, None)
    if area_summary.get('trend_region_groups'):
        trend[REGION_GROUPS_KEY] = area_summary['trend_region_groups']
    return trend


def optional_page_enabled(area_summary: Any, page: str) -> bool:
    """Whether an optional step (Methodology Impact, Route Comparison, GAP by Core Node) of a Saved Scoring is switched on."""
    return isinstance(area_summary, dict) and (area_summary.get(page) is True or (
        page == 'core_nodes' and isinstance(area_summary.get(page), dict)))


def without_optional_pages(area_summary: Any) -> Any:
    """A request without its optional steps (see OPTIONAL_PAGES): what the identity and the result of a scoring read."""
    if not isinstance(area_summary, dict):
        return area_summary
    return {key: value for key, value in area_summary.items() if key not in OPTIONAL_PAGES and key not in VIEW_OPTIONS}


def area_summary_part_enabled(area_summary: Any, part: str) -> bool:
    """Whether the Country Areas (``country_areas``) or the Scoring Trends (``trends``) of a job are calculated."""
    return not (isinstance(area_summary, dict) and area_summary.get(part) is False)


def resolve_main_cities(area_summary: Any, main_cities: list[str]) -> Any:
    """The Geographical Areas & Scoring Trends of a job with its Main Cities as the Main Cities of the workspace now (after
    its other Separate cities), as they are calculated."""
    if not isinstance(area_summary, dict) or not area_summary.get('main_cities'):
        return area_summary
    cities: dict[str, str] = {}
    for city in [*(area_summary.get('cities') or []), *(main_cities or [])]:
        if str(city).strip():
            cities.setdefault(str(city).strip().casefold(), str(city).strip())
    resolved = {key: value for key, value in area_summary.items() if key != 'main_cities'}
    return {**resolved, 'cities': list(cities.values())}


def with_breakdown_cities(area_summary: Any, context_filters: dict[str, Any] | None) -> Any:
    """The Geographical Areas & Scoring Trends of a job as they are calculated: with a City breakdown and a City filter,
    the breakdown scores the cities of the filter and the Separate cities only (``breakdown_cities``), not every city."""
    if not isinstance(area_summary, dict) or str(area_summary.get('breakdown') or '') != 'City':
        return area_summary
    values = (context_filters or {}).get('City') or []
    chosen: dict[str, str] = {}
    for city in values if isinstance(values, (list, tuple, set)) else [values]:
        text = str(city or '').strip()
        if text and not text.startswith('@'):
            chosen.setdefault(text.casefold(), text)
    return {**area_summary, 'breakdown_cities': list(chosen.values())} if chosen else area_summary


def _breakdown_pass(breakdown: str, base: list[str], areas: dict[str, Any], cities: list[str]) -> dict[str, Any]:
    """The calculation of a breakdown: with ``breakdown_cities`` (see with_breakdown_cities), a City breakdown scores the
    Separate cities and those of the City filter only."""
    item = {'kind': breakdown, 'field': breakdown.lower(), 'levels': [*base, breakdown]}
    if breakdown == 'City' and areas.get('breakdown_cities'):
        chosen: dict[str, str] = {}
        for city in [*cities, *areas['breakdown_cities']]:
            chosen.setdefault(str(city).strip().casefold(), str(city).strip())
        item['cities'] = list(chosen.values())
    return item


def has_area_filters(context_filters: dict[str, list[str]] | None) -> bool:
    """Whether a job leaves out part of the country with Region, Cluster or City filters."""
    return any((context_filters or {}).get(field) for field in GEOGRAPHIC_FILTER_FIELDS)


def whole_country_filters(context_filters: dict[str, list[str]] | None) -> dict[str, list[str]]:
    """The filters of a job without its Region, Cluster and City filters: those of its area summary."""
    return {field: values for field, values in (context_filters or {}).items() if field not in GEOGRAPHIC_FILTER_FIELDS}


def area_summary_levels(levels: list[str], area_summary: dict[str, Any] | None) -> list[str]:
    """The columns the job reads for its area summary, besides its own levels: the breakdown, City
    and, to split by period, the start time of the tests."""
    if not area_summary:
        return []
    extra = [area_summary['breakdown']] if area_summary.get('breakdown') else []
    if area_summary.get('cities') and 'City' not in extra:
        extra.append('City')
    if area_summary.get(REGION_GROUPS_KEY) and 'Region' not in extra:
        extra.append('Region')
    if normalize_time_split(area_summary.get('time_split')):
        extra.extend(START_TIME_COLUMNS)
    identities = {column_identity(level) for level in levels}
    return [level for level in extra if column_identity(level) not in identities]


def _passes(levels: list[str], area_summary: dict[str, Any], job_filtered: bool = False) -> list[dict[str, Any]]:
    time_split = area_summary.get('time_split') or 'Campaign'
    base = ['Operator'] if time_split == 'All' else ['Operator', 'Campaign']
    breakdown = area_summary.get('breakdown')
    passes = [{'kind': NATIONAL, 'field': None, 'levels': base}]
    # A City breakdown already scores the chosen cities: they are listed first among its rows.
    if area_summary.get('cities') and breakdown != 'City':
        passes.append({'kind': 'City', 'field': 'city', 'levels': [*base, 'City'], 'cities': area_summary['cities']})
    if breakdown:
        passes.append(_breakdown_pass(breakdown, base, area_summary, list(area_summary.get('cities') or [])))
    # The groups of Regions (those of Country Areas), each one more area of the trends.
    groups = normalize_region_groups(area_summary.get(REGION_GROUPS_KEY))
    if groups:
        passes.append({'kind': 'Region', 'field': 'region', 'levels': [*base, 'Region'], REGION_GROUPS_KEY: groups})
    identities = {column_identity(level) for level in levels}
    # A calculation split by period is never the job's own, which splits Campaign by campaign; nor is one of a job
    # with area filters, which scores part of the country.
    for item in passes:
        item['reuses_job'] = (not job_filtered and not normalize_time_split(time_split) and 'cities' not in item
                              and REGION_GROUPS_KEY not in item and {column_identity(level) for level in item['levels']} == identities)
    return passes


def _city_frames(frames: dict[str, pd.DataFrame], cities: list[str]) -> dict[str, pd.DataFrame]:
    wanted = {city.casefold() for city in cities}
    selected = {}
    for kind, frame in frames.items():
        column = next((resolved for alias in _CITY_COLUMNS
                       if (resolved := resolve_column_name(frame.columns, alias)) is not None), None)
        if column is None:
            continue
        mask = frame[column].astype('string').str.strip().str.casefold().isin(wanted).fillna(False)
        if mask.any():
            selected[kind] = frame[mask.to_numpy(dtype=bool)].reset_index(drop=True)
    return selected


def _region_group_frames(frames: dict[str, pd.DataFrame], groups: list[dict[str, Any]]) -> dict[str, pd.DataFrame]:
    """The rows of each group of Regions, its Region named after the group (a row of a Region in several groups is in each):
    scored by Region, each group is one area."""
    selected = {}
    for kind, frame in frames.items():
        column = next((resolved for alias in _REGION_COLUMNS
                       if (resolved := resolve_column_name(frame.columns, alias)) is not None), None)
        if column is None:
            continue
        regions = frame[column].astype('string').str.strip().str.casefold()
        parts = []
        for group in groups:
            mask = regions.isin({region.casefold() for region in group['regions']}).fillna(False).to_numpy(dtype=bool)
            if mask.any():
                part = frame[mask].copy()
                part[column] = group['name']
                parts.append(part)
        if parts:
            selected[kind] = pd.concat(parts, ignore_index=True)
    return selected


def calculate_area_summary(calculate: Callable[..., dict], frames: dict[str, pd.DataFrame], levels: list[str],
                           area_summary: dict[str, Any], call_kwargs: dict[str, Any],
                           progress: Callable[[int, str], None] | None = None, *, job_filtered: bool = False) -> dict[str, Any]:
    """Score the National, chosen-city and breakdown calculations of an area summary from the loaded rows (those of
    the whole country: with ``job_filtered``, the job's own rows have area filters and are never reused)."""
    passes = []
    warnings = []
    period = normalize_time_split(area_summary.get('time_split'))
    kwargs = {**call_kwargs, 'time_split': period} if period else call_kwargs
    for index, item in enumerate(_passes(levels, area_summary, job_filtered)):
        saved = {key: item[key] for key in ('kind', 'field', 'levels', 'reuses_job', REGION_GROUPS_KEY) if key in item}
        if 'cities' in item:
            saved['cities'] = item['cities']
        if not item['reuses_job']:
            if progress is not None:
                progress(88 + index * 2, f"Calculating the {item['kind']} scoring of the area summary")
            source = (_city_frames(frames, item['cities']) if 'cities' in item
                      else _region_group_frames(frames, item[REGION_GROUPS_KEY]) if REGION_GROUPS_KEY in item else frames)
            result = calculate(source, item['levels'], **kwargs) if source else {}
            rows = result.get('scoring') if isinstance(result, dict) else None
            if not rows or (item['field'] and not any(row.get(item['field']) not in (None, '') for row in rows)):
                what = (', '.join(item['cities']) if 'cities' in item
                        else ', '.join(group['name'] for group in item[REGION_GROUPS_KEY]) if REGION_GROUPS_KEY in item else item['kind'])
                warnings.append(f'National & Country Areas Trends: the selected CDRs have no {what} measurements.')
                continue
            saved['result'] = {key: result[key] for key in _PASS_RESULT_KEYS if key in result}
        passes.append(saved)
    return {'breakdown': area_summary.get('breakdown'), 'cities': list(area_summary.get('cities') or []),
            'time_split': area_summary.get('time_split') or 'Campaign', 'passes': passes, 'warnings': warnings}


def history_calculations(levels: list[str], area_summary: dict[str, Any] | None, areas: dict[str, Any] | None,
                         geographical: bool, job_filtered: bool) -> list[tuple[list[str], dict[str, Any]]]:
    """The calculations of the areas of a job that calculate_area_summary_from_history and, without an area summary,
    calculate_geographical_from_history ask for: ``(levels, options)`` of each."""
    if area_summary:
        period = normalize_time_split(area_summary.get('time_split'))
        return [(item['levels'], {'time_split': period, 'cities': None if REGION_GROUPS_KEY in item else item.get('cities'),
                                  'region_groups': item.get(REGION_GROUPS_KEY)})
                for item in _passes(levels, area_summary, job_filtered) if not item['reuses_job']]
    if not geographical:
        return []
    identities = {column_identity(level) for level in levels}
    return [(item['levels'], {'cities': None if REGION_GROUPS_KEY in item else item.get('cities'),
                              'region_groups': item.get(REGION_GROUPS_KEY)})
            for item in geographical_passes(levels, areas)
            if job_filtered or 'cities' in item or REGION_GROUPS_KEY in item
            or {column_identity(level) for level in item['levels']} != identities]


def calculate_area_summary_from_history(calculate: Callable[..., dict], levels: list[str], area_summary: dict[str, Any],
                                        progress: Callable[[int, str], None] | None = None, *,
                                        job_filtered: bool = False) -> dict[str, Any]:
    """The National, chosen-city and breakdown calculations of an area summary from the Scoring History.

    ``calculate(levels, time_split=..., cities=...)`` scores the job's CDRs and filters (without its area filters)
    from the history.
    """
    passes = []
    warnings = []
    period = normalize_time_split(area_summary.get('time_split'))
    for index, item in enumerate(_passes(levels, area_summary, job_filtered)):
        saved = {key: item[key] for key in ('kind', 'field', 'levels', 'reuses_job', REGION_GROUPS_KEY) if key in item}
        if 'cities' in item:
            saved['cities'] = item['cities']
        if not item['reuses_job']:
            if progress is not None:
                progress(88 + index * 2, f"Calculating the {item['kind']} scoring of the area summary")
            result = (calculate(item['levels'], time_split=period, cities=None, region_groups=item[REGION_GROUPS_KEY])
                      if REGION_GROUPS_KEY in item else calculate(item['levels'], time_split=period, cities=item.get('cities')))
            rows = result.get('scoring') if isinstance(result, dict) else None
            if not rows or (item['field'] and not any(row.get(item['field']) not in (None, '') for row in rows)):
                what = (', '.join(item['cities']) if 'cities' in item
                        else ', '.join(group['name'] for group in item[REGION_GROUPS_KEY]) if REGION_GROUPS_KEY in item else item['kind'])
                warnings.append(f'National & Country Areas Trends: the selected CDRs have no {what} measurements.')
                continue
            saved['result'] = {key: result[key] for key in _PASS_RESULT_KEYS if key in result}
        passes.append(saved)
    return {'breakdown': area_summary.get('breakdown'), 'cities': list(area_summary.get('cities') or []),
            'time_split': area_summary.get('time_split') or 'Campaign', 'passes': passes, 'warnings': warnings}


def geographical_areas(areas: Any) -> tuple[str | None, list[str]]:
    """The Breakdown and Separate cities of the Geographical Areas & Scoring Trends of a job (Region and London without
    any)."""
    areas = areas if isinstance(areas, dict) else {}
    breakdown = next((name for name in AREA_SUMMARY_BREAKDOWNS
                      if name.casefold() == str(areas.get('breakdown') or '').strip().casefold()), None)
    chosen: dict[str, str] = {}
    for city in areas.get('cities') or []:
        if str(city).strip():
            chosen.setdefault(str(city).strip().casefold(), str(city).strip())
    cities = list(chosen.values())
    if breakdown is None and not cities:
        return DEFAULT_GEOGRAPHICAL_AREAS['breakdown'], list(DEFAULT_GEOGRAPHICAL_AREAS['cities'])
    return breakdown, cities


def geographical_passes(levels: list[str], areas: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The calculations of the Geographical views of a job, whatever its Split by: its levels without Region, Cluster
    and City, first on their own (the scoring Nationwide), then split by the Breakdown of its Geographical Areas & Scoring
    Trends (``areas``), and by City for its Separate cities alone (not with a City breakdown, which scores them too)."""
    breakdown, cities = geographical_areas(areas)
    base = [level for level in levels if column_identity(level) not in _AREA_IDENTITIES]
    passes = [{'kind': NATIONAL, 'field': None, 'levels': list(base)}]
    if breakdown:
        passes.append(_breakdown_pass(breakdown, base, areas if isinstance(areas, dict) else {}, cities))
    if cities and breakdown != 'City':
        passes.append({'kind': 'City', 'field': 'city', 'levels': [*base, 'City'], 'cities': cities})
    # The groups of Regions, scored by Region with the rows of each group named after it.
    groups = normalize_region_groups((areas or {}).get(REGION_GROUPS_KEY) if isinstance(areas, dict) else None)
    if groups:
        passes.append({'kind': 'Region', 'field': 'region', 'levels': [*base, 'Region'], REGION_GROUPS_KEY: groups})
    return passes


def geographical_levels(levels: list[str], areas: dict[str, Any] | None = None) -> list[str]:
    """The columns the job reads for its Geographical views, besides its own levels."""
    identities = {column_identity(level) for level in levels}
    extra = [item['levels'][-1] for item in geographical_passes(levels, areas) if item['field']]
    return [level for level in dict.fromkeys(extra) if column_identity(level) not in identities]


def _summary_result(item: dict[str, Any], summary: dict[str, Any] | None) -> dict[str, Any] | None:
    """The result of the calculation of an area summary equal to a Geographical one (the same split, cities and filters,
    without a split by period), which is then not calculated again."""
    if not isinstance(summary, dict) or normalize_time_split(summary.get('time_split')) or item.get(REGION_GROUPS_KEY):
        return None
    identities = {column_identity(level) for level in item['levels']}
    cities = [city.casefold() for city in item.get('cities') or []]
    for saved in summary.get('passes') or []:
        if (isinstance(saved, dict) and saved.get('kind') == item['kind'] and isinstance(saved.get('result'), dict)
                and not saved.get(REGION_GROUPS_KEY)
                and [city.casefold() for city in saved.get('cities') or []] == cities
                and {column_identity(level) for level in saved.get('levels') or []} == identities):
            return saved['result']
    return None


def _summary_reuses_job(item: dict[str, Any], summary: dict[str, Any] | None) -> bool:
    """Whether the area summary has the same calculation as ``item`` and took it from the job's own."""
    if (not isinstance(summary, dict) or normalize_time_split(summary.get('time_split')) or 'cities' in item
            or REGION_GROUPS_KEY in item):
        return False
    identities = {column_identity(level) for level in item['levels']}
    return any(isinstance(saved, dict) and saved.get('kind') == item['kind'] and saved.get('reuses_job')
               and not saved.get(REGION_GROUPS_KEY)
               and {column_identity(level) for level in saved.get('levels') or []} == identities
               for saved in summary.get('passes') or [])


def _geographical(score: Callable[[dict[str, Any]], dict | None], levels: list[str],
                  progress: Callable[[int, str], None] | None, summary: dict[str, Any] | None = None,
                  areas: dict[str, Any] | None = None, reuse_job: bool = False) -> dict[str, Any] | None:
    passes = []
    identities = {column_identity(level) for level in levels}
    for item in geographical_passes(levels, areas):
        if reuse_job and 'cities' not in item and REGION_GROUPS_KEY not in item and {column_identity(level) for level in item['levels']} == identities:
            # The job's own calculation (of the whole country, split by the same levels): its result is read from it.
            passes.append({**item, 'reuses_job': True})
            continue
        if _summary_result(item, summary) is not None:
            # The same calculation as one of the area summary: its result is read from there.
            passes.append({**item, 'reuses_job': False, 'reuses_summary': True})
            continue
        if _summary_reuses_job(item, summary):
            # (The National calculation of a summary that is the job's own: the job's.)
            passes.append({**item, 'reuses_job': True})
            continue
        if progress is not None:
            progress(86, f"Calculating the Geographical views per {item['kind']}")
        try:
            result = score(item)
        except ValueError:  # Filters that leave none of its measurements (no tests in its cities).
            result = None
        rows = result.get('scoring') if isinstance(result, dict) else None
        # A calculation without measurements of its areas is left out, without a warning: the views are optional.
        if rows and (item['field'] is None or any(row.get(item['field']) not in (None, '') for row in rows)):
            passes.append({**item, 'reuses_job': False, 'result': {key: result[key] for key in _PASS_RESULT_KEYS if key in result}})
    return {'passes': passes} if passes else None


def calculate_geographical(calculate: Callable[..., dict], frames: dict[str, pd.DataFrame], levels: list[str],
                           call_kwargs: dict[str, Any], progress: Callable[[int, str], None] | None = None,
                           summary: dict[str, Any] | None = None, areas: dict[str, Any] | None = None,
                           reuse_job: bool = False) -> dict[str, Any] | None:
    """The Geographical calculations of a job from the rows of the whole country (``frames``: those of the job without
    its Region, Cluster and City filters): ``{'passes': [...]}`` in the form of an area summary, or None; ``areas`` are
    its Breakdown and Separate cities (see geographical_passes). Those equal to the job's own calculation
    (``reuse_job``: a job without area filters) or to a calculation of ``summary`` (an area summary of the same rows and
    filters) take its result."""
    def score(item: dict[str, Any]) -> dict | None:
        source = (_city_frames(frames, item['cities']) if 'cities' in item
                  else _region_group_frames(frames, item[REGION_GROUPS_KEY]) if REGION_GROUPS_KEY in item else frames)
        return calculate(source, item['levels'], **call_kwargs) if source else None
    return _geographical(score, levels, progress, summary, areas, reuse_job)


def calculate_geographical_from_history(calculate: Callable[..., dict], levels: list[str],
                                        progress: Callable[[int, str], None] | None = None,
                                        summary: dict[str, Any] | None = None,
                                        areas: dict[str, Any] | None = None, reuse_job: bool = False) -> dict[str, Any] | None:
    """The Geographical calculations of a job from the Scoring History; ``calculate(levels, cities=...)`` scores the
    job's CDRs and filters without its Region, Cluster and City filters (``region_groups=...`` for the groups of Regions)."""
    def score(item: dict[str, Any]) -> dict | None:
        if REGION_GROUPS_KEY in item:
            return calculate(item['levels'], cities=None, region_groups=item[REGION_GROUPS_KEY])
        return calculate(item['levels'], cities=item.get('cities'))
    return _geographical(score, levels, progress, summary, areas, reuse_job)


def geographical_insights(job: dict[str, Any], result: dict[str, Any], operator_mapping_groups: list[dict] | None = None,
                          *, vendor_mapping_groups: list[dict] | None = None) -> dict[str, list[dict[str, Any]]]:
    """The location cards and rankings of the Geographical calculations of a job split by no area: the Regions, and
    each of its separate cities (else London) on its own card."""
    from src.modules.scoring.scoring_views import build_scoring_views

    insights: dict[str, list[dict[str, Any]]] = {'location_cards': [], 'location_rankings': []}
    geographical = result.get('geographical') if isinstance(result, dict) else None
    if not isinstance(geographical, dict):
        return insights
    from src.modules.scoring.scoring_methodologies import has_own_methodology
    # Country Areas with campaigns of its own was scored with their methodologies.
    configuration = geographical.get('configuration') or result.get('configuration') or job.get('configuration')
    methodology_groups = geographical.get('methodology_groups') or (
        None if has_own_methodology(geographical) else result.get('methodology_groups'))
    passes = [item for item in geographical.get('passes') or [] if isinstance(item, dict)]
    if not any(item.get('kind') == NATIONAL for item in passes):
        # Results calculated before the scoring Nationwide was one of them: the job's own calculation when it is of the
        # whole country with the same levels, else the National calculation of its area summary.
        levels = list(job.get('levels') or job.get('aggregation_levels') or [])
        base = [level for level in levels if column_identity(level) not in _AREA_IDENTITIES]
        national = {'kind': NATIONAL, 'field': None, 'levels': base}
        if base and len(base) == len(levels) and not has_area_filters(job.get('context_filters')):
            passes.insert(0, {**national, 'reuses_job': True})
        elif base and _summary_result(national, result.get('area_summary')) is not None:
            passes.insert(0, {**national, 'reuses_job': False, 'reuses_summary': True})
    for item in passes:
        if item.get('reuses_job'):
            source = {key: result[key] for key in _PASS_RESULT_KEYS if key in result}
        elif item.get('reuses_summary'):
            source = _summary_result(item, result.get('area_summary'))
        else:
            source = item.get('result')
        if not isinstance(source, dict) or not source.get('scoring'):
            continue
        source_job = {'levels': list(item['levels']), 'aggregation_levels': list(item['levels']),
                      'aggregation_contract_version': job.get('aggregation_contract_version') or 2,
                      'baseline_operator': job.get('baseline_operator') or 'EE',
                      'baseline_aliases': job.get('baseline_aliases') or source.get('baseline_aliases'),
                      'configuration': configuration, 'keep_levels': [item['kind']], 'location_minimum': 1,
                      # The scoring Nationwide: a card of the whole country before the cards of the areas.
                      'national_cards': item['kind'] == NATIONAL}
        payload = {**source, 'configuration': source.get('configuration') or configuration}
        # By campaign, the rows of each methodology are scored with it.
        if methodology_groups and not source.get('methodology_groups'):
            payload['methodology_groups'] = methodology_groups
        views = build_scoring_views(source_job, payload, operator_mapping_groups, vendor_mapping_groups=vendor_mapping_groups,
                                    only='places')
        for key in insights:
            found = (views.get('insights') or {}).get(key) or []
            # The groups of Regions: cards and rankings of their own level.
            if item.get(REGION_GROUPS_KEY):
                found = [{**entry, 'level': REGION_GROUP_LEVEL} if isinstance(entry, dict) else entry for entry in found]
            insights[key].extend(found)
    # The areas shown in Country Areas (the scoring Nationwide always).
    shown = shown_areas_of(job.get('area_summary') or job.get('geographical_areas'))
    if shown:
        insights['location_cards'] = [
            {**group, 'cards': [card for card in group.get('cards') or [] if area_shown(card.get('label'), shown)]}
            for group in insights['location_cards'] if group.get('level') == NATIONAL
            or any(area_shown(card.get('label'), shown) for card in group.get('cards') or [])]
        insights['location_rankings'] = [
            {**item, 'rows': kept} for item in insights['location_rankings']
            if (kept := [row for row in item.get('rows') or [] if area_shown(row.get('location'), shown)])]
    return insights


def detach_geographical(result: dict[str, Any]) -> dict[str, Any] | None:
    """The Geographical calculations of a result with those that reuse it holding a copy of it instead: those of Country
    Areas with campaigns of its own are scored apart from the job, which they then join."""
    geographical = result.get('geographical') if isinstance(result, dict) else None
    if not isinstance(geographical, dict):
        return None
    own = {key: result[key] for key in _PASS_RESULT_KEYS if key in result}
    passes = [{**item, 'reuses_job': False, 'result': own} if isinstance(item, dict) and item.get('reuses_job') else item
              for item in geographical.get('passes') or []]
    return {**geographical, 'passes': passes}


def detach_area_summary(result: dict[str, Any]) -> dict[str, Any]:
    """The result with the calculations of its area summary that reuse it holding a copy of it instead: the summary
    of National & Geographical Areas Trends with campaigns of their own is scored apart from the job, which it then joins."""
    summary = result.get('area_summary') if isinstance(result, dict) else None
    if not isinstance(summary, dict):
        return result
    own = {key: result[key] for key in _PASS_RESULT_KEYS if key in result}
    passes = [{**item, 'reuses_job': False, 'result': own} if isinstance(item, dict) and item.get('reuses_job') else item
              for item in summary.get('passes') or []]
    return {**result, 'area_summary': {**summary, 'passes': passes}}


def most_reliable_area_summary(summary: Any, transform: Callable[[dict], dict | None],
                               baseline_aliases: list[str] | None = None) -> Any:
    """The area summary of the Most Reliable scoring: each calculation transformed like the job's own result, with its
    own split: without it, the points of different areas would be put together. (Results By campaign saved before v0.12.12
    lack the split and the aliases of the reference, which are read from the calculation and from the job.)"""
    if not isinstance(summary, dict) or not isinstance(summary.get('passes'), list):
        return summary
    # The calculations of a summary with campaigns of its own follow their methodology.
    own = {key: summary[key] for key in ('configuration', 'methodology_groups') if summary.get(key)}
    passes = []
    for item in summary['passes']:
        # (A calculation that reuses the job's or the summary's reads their transformed rows.)
        if isinstance(item, dict) and isinstance(item.get('result'), dict) and not (item.get('reuses_job') or item.get('reuses_summary')):
            source = item['result']
            reliable = transform({**source, **own, 'aggregation_levels': list(item.get('levels') or source.get('aggregation_levels') or []),
                                  'baseline_aliases': list(source.get('baseline_aliases') or baseline_aliases or [])})
            if reliable is None:
                continue
            item = {**item, 'result': reliable}
        passes.append(item)
    return {**summary, 'passes': passes}


def _single_value(rows: list[dict[str, Any]], field: str) -> Any:
    values = {row.get(field) for row in rows if row.get(field) not in (None, '')}
    return next(iter(values)) if len(values) == 1 else None


# How many parts the calculations of the areas are split into when they are worked out at the same time (more than the
# processors they get, so none waits long for the largest), and the rows of the smallest part worth it.
AREA_PARTS = 12
AREA_PART_ROWS = 400
# The rows of a result split by area (what the score tables are built from).
_AREA_ROWS = ('scoring', 'score_rows', 'totals', 'charts', 'global_kpis')


def _summary_areas(job: dict[str, Any], result: dict[str, Any], summary: dict[str, Any],
                   operator_mapping_groups: list[dict] | None, vendor_mapping_groups: list[dict] | None,
                   kinds: set[str] | None = None,
                   run: Callable[[list[Callable[[], Any]]], list[Any]] | None = None) -> list[dict[str, Any]]:
    """The areas of a summary in order (National, the areas of the breakdown, then the cities), each with the points of
    every campaign or period by environment (see _scope_summary); ``kinds`` keeps only the calculations of those kinds.
    ``run`` works out their parts at the same time (one after the other when it is not given)."""
    from src.modules.scoring.scoring_methodologies import has_own_methodology
    from src.modules.scoring.scoring_views import single_value_levels

    # A summary with campaigns of its own was scored with their methodology (By campaign, each campaign's).
    default_configuration = summary.get('configuration') or job.get('configuration') or result.get('configuration')
    chosen = [city.casefold() for city in summary.get('cities') or []]
    passes: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any], Any, Any]] = []
    for item in summary['passes']:
        # (Results of v0.12.5 kept a calculation of the trend campaigns with the area filters, 'Filtered areas': never an
        # area of the summary; they are calculated again.)
        if (kinds is not None and item.get('kind') not in kinds) or item.get('kind') == 'Filtered areas':
            continue
        if item.get('reuses_job'):
            source, source_job = result, job
            configuration = job.get('configuration') or result.get('configuration')
            payload = {**source, 'configuration': configuration}
        else:
            source = item.get('result')
            if not isinstance(source, dict):
                continue
            configuration = source.get('configuration') or default_configuration
            source_job = {'levels': list(item['levels']), 'aggregation_levels': list(item['levels']),
                          'aggregation_contract_version': job.get('aggregation_contract_version') or 2,
                          'baseline_operator': job.get('baseline_operator') or 'EE',
                          'baseline_aliases': job.get('baseline_aliases') or source.get('baseline_aliases'),
                          'configuration': configuration}
            payload = {**source, 'configuration': configuration}
            # Each campaign with the methodology it was scored with: those of the summary, else those of the result.
            groups = summary.get('methodology_groups') or (None if has_own_methodology(summary) else result.get('methodology_groups'))
            if groups and not source.get('methodology_groups'):
                payload['methodology_groups'] = groups
        field = item.get('field')
        single = _single_value(source.get('scoring') or [], field) if field else None
        # An area measured in a single campaign has no campaign in its scope: it is that campaign.
        single_campaign = _single_value(source.get('scoring') or [], 'campaign') if 'Campaign' in item['levels'] else None
        passes.append((item, source_job, payload, single, single_campaign))

    parts: list[tuple[int, Callable[[], dict[str, dict[str, Any]]]]] = []
    part_rows = max(AREA_PART_ROWS, sum(_area_row_count(payload) for _item, _job, payload, _one, _campaign in passes) // AREA_PARTS)
    for index, (item, source_job, payload, single, single_campaign) in enumerate(passes):
        payloads = _split_by_area(payload, item.get('field'), part_rows) if run is not None else [payload]
        if len(payloads) > 1:
            # (A level with a single value in the whole calculation splits nothing; one with a single value in a part only
            # still does.)
            levels = source_job.get('levels') or source_job.get('aggregation_levels') or []
            levels = [levels] if isinstance(levels, str) else list(levels)
            alone = single_value_levels(levels, payload)
            source_job = {**source_job, 'keep_levels': [*(source_job.get('keep_levels') or []),
                                                        *(level for level in levels if level not in alone)]}
        parts.extend((index, partial(_areas_of_pass, item, source_job, part, single, single_campaign, operator_mapping_groups,
                                     vendor_mapping_groups)) for part in payloads)
    pieces = [piece for _index, piece in parts]
    built = run(pieces) if run is not None and len(pieces) > 1 else [piece() for piece in pieces]
    areas: list[dict[str, Any]] = []
    for index, (item, *_rest) in enumerate(passes):
        found = [area for (owner, _piece), by_label in zip(parts, built) if owner == index for area in by_label.values()]
        if item['kind'] == 'City' or (item.get('field') == 'city' and chosen):
            # The chosen cities first, in the order they were chosen.
            order = {city: position for position, city in enumerate(chosen)}
            found.sort(key=lambda area: (order.get(area['label'].casefold(), len(order)), area['label'].casefold()))
        elif item.get('field') is not None:
            found.sort(key=lambda area: area['label'].casefold())
        areas.extend(found)
    # National first, then the Regions or Clusters of the breakdown, then the cities (the separate ones first).
    areas.sort(key=area_category)
    return areas


def _area_row_count(payload: dict[str, Any]) -> int:
    return len(payload.get('scoring') or payload.get('score_rows') or [])


def _split_by_area(payload: dict[str, Any], field: str | None, part_rows: int) -> list[dict[str, Any]]:
    """A calculation split by an area in parts of about ``part_rows`` rows, each with every row of its areas (the tables
    of an area use nothing of the others); whole when it is small or not split by one."""
    lists = {name: payload[name] for name in _AREA_ROWS if isinstance(payload.get(name), list)}
    rows = payload.get('scoring') or payload.get('score_rows') or []
    count = len(rows) // part_rows + 1
    if not field or count < 2 or any(not isinstance(row, dict) or field not in row for name in lists for row in lists[name]):
        return [payload]

    def area(row: dict[str, Any]) -> str:
        return '' if row[field] is None else str(row[field]).casefold()
    sizes: dict[str, int] = {}
    for row in rows:
        sizes[area(row)] = sizes.get(area(row), 0) + 1
    count = min(count, len(sizes))
    if count < 2:
        return [payload]
    # (The largest areas first, each to the part with the fewest rows.)
    filled = [0] * count
    part_of: dict[str, int] = {}
    for name in sorted(sizes, key=lambda name: (-sizes[name], name)):
        part_of[name] = part = filled.index(min(filled))
        filled[part] += sizes[name]
    split: list[dict[str, Any]] = [{**payload, **{name: [] for name in lists}} for _part in range(count)]
    for name, values in lists.items():
        for row in values:
            split[part_of.get(area(row), 0)][name].append(row)
    return split


def _areas_of_pass(item: dict[str, Any], job: dict[str, Any], payload: dict[str, Any], single: Any, single_campaign: Any,
                   operator_mapping_groups: list[dict] | None,
                   vendor_mapping_groups: list[dict] | None) -> dict[str, dict[str, Any]]:
    """The areas of a calculation (or of a part of it) by their label."""
    from src.modules.scoring.scoring_insights import _scope_summary, _scopes
    from src.modules.scoring.scoring_views import build_scoring_views

    views = build_scoring_views(job, payload, operator_mapping_groups, vendor_mapping_groups=vendor_mapping_groups, only='tables')
    field = item.get('field')
    by_label: dict[str, dict[str, Any]] = {}
    for scope, tables in _scopes(views.get('score_tables', [])).items():
        context = dict(scope)
        label = NATIONAL if field is None else context.get(field) or single
        if label in (None, ''):
            continue
        area = by_label.setdefault(str(label), {'label': str(label), 'kind': item['kind'], 'campaigns': {}})
        area['campaigns'][context.get('campaign') or single_campaign] = {
            environment: _scope_summary(tables, environment) for environment in tables}
    return by_label


def area_category(area: dict[str, Any]) -> int:
    """The place of an area in a summary: National, the Regions or Clusters, then the cities."""
    return 0 if area.get('kind') == NATIONAL else 2 if area.get('kind') == 'City' else 1


def build_area_summary(job: dict[str, Any], result: dict[str, Any], operator_mapping_groups: list[dict] | None = None,
                       *, vendor_mapping_groups: list[dict] | None = None,
                       include_operator: Callable[[str, str], bool] | None = None,
                       run: Callable[[list[Callable[[], Any]]], list[Any]] | None = None) -> list[dict[str, Any]]:
    """One summary per environment: the areas in order (National, the breakdown, the cities) and,
    for each operator, its points in the latest campaign, the GAP to the reference and the change
    from the previous campaign, with its points in every campaign for the trend charts. ``run`` works out their parts at
    the same time.
    """
    summary = result.get('area_summary') if isinstance(result, dict) else None
    if not isinstance(summary, dict) or not summary.get('passes'):
        return []
    areas = _summary_areas(job, result, summary, operator_mapping_groups, vendor_mapping_groups, run=run)
    # The areas shown in the trends (the National trend always).
    shown = shown_areas_of(job.get('area_summary'), trends=True)
    areas = [area for area in areas if area_shown(area.get('label'), shown)]
    if not areas:
        return []
    environments = list(dict.fromkeys(
        environment for area in areas for tables in area['campaigns'].values() for environment in tables
    ))
    summaries = [summary_item for environment in environments
                 if (summary_item := _environment_summary(areas, environment, include_operator)) is not None]
    for summary_item in summaries:
        summary_item['time_split'] = summary.get('time_split') or 'Campaign'
    return summaries


def build_national_trends(job: dict[str, Any], result: dict[str, Any], operator_mapping_groups: list[dict] | None = None,
                          *, vendor_mapping_groups: list[dict] | None = None) -> list[dict[str, Any]] | None:
    """The scoring trend of each environment from the National calculation of National & Geographical Areas Trends with campaigns
    of their own (every campaign or period of the summary, from two on), in the form of the job's campaign trends; None
    when the summary has no campaigns of its own (the trends then come from the job's campaigns)."""
    from src.modules.scoring.scoring_insights import MIN_TREND_CAMPAIGNS, _display

    summary = result.get('area_summary') if isinstance(result, dict) else None
    if not isinstance(summary, dict) or not summary.get('campaigns'):
        return None
    if not summary.get('passes'):
        return []
    national = next(iter(_summary_areas(job, result, summary, operator_mapping_groups, vendor_mapping_groups,
                                        kinds={NATIONAL})), None)
    if national is None:
        return []
    campaigns = sorted((campaign for campaign in national['campaigns'] if campaign not in (None, '')), key=campaign_sort_key)
    if len(campaigns) < MIN_TREND_CAMPAIGNS:
        return []
    environments = list(dict.fromkeys(environment for tables in national['campaigns'].values() for environment in tables))
    trends = []
    for environment in environments:
        operators: dict[str, dict[str, Any]] = {}
        maximum = None
        for index, campaign in enumerate(campaigns):
            scope = national['campaigns'][campaign].get(environment)
            if scope is None:
                continue
            maximum = scope['maximum'] if maximum is None else max(maximum, scope['maximum'])
            for item in scope['operators']:
                series = operators.setdefault(item['operator'], {
                    'operator': item['operator'], 'label': item['label'], 'color': item['color'],
                    'is_reference': item['is_reference'], 'points': [None] * len(campaigns),
                })
                series['points'][index] = item['total']
        if operators:
            # (Of the whole country, whatever the Region, Cluster and City filters of the job.)
            trends.append({'environment': environment, 'title': '', 'maximum': maximum, 'national': True,
                           'campaigns': [_display('Campaign', campaign) for campaign in campaigns],
                           'series': list(operators.values())})
    return trends


def _environment_summary(areas: list[dict[str, Any]], environment: str,
                         include_operator: Callable[[str, str], bool] | None) -> dict[str, Any] | None:
    campaigns = sorted({campaign for area in areas for campaign in area['campaigns'] if campaign not in (None, '')},
                       key=campaign_sort_key)
    latest = campaigns[-1] if campaigns else None
    previous = campaigns[-2] if len(campaigns) > 1 else None
    styles: dict[str, dict[str, Any]] = {}
    rows_by_area = []
    maximum = None
    scaled = False
    for area in areas:
        points: dict[Any, dict[str, dict[str, Any]]] = {}
        for campaign, tables in area['campaigns'].items():
            summary = tables.get(environment)
            if summary is None:
                continue
            maximum = summary['maximum'] if maximum is None else max(maximum, summary['maximum'])
            scaled = scaled or summary['scaled']
            points[campaign] = {item['operator']: item for item in summary['operators']}
        current = points.get(latest) if latest is not None else points.get(None)
        # An area without measurements in the latest campaign (one still being measured, for example) keeps its
        # operators and trend, without a score: those of the latest campaign it was measured in.
        measured = bool(current)
        if not measured:
            current = next((points[campaign] for campaign in reversed(campaigns) if points.get(campaign)), None)
            if not current:
                continue
        before = points.get(previous) if previous is not None and measured else None
        # Each operator is compared with the best of the area (the highest score of its operators shown).
        shown = [item for operator, item in current.items()
                 if include_operator is None or item['is_reference'] or include_operator(operator, item['label'])]
        best = max(shown, key=lambda item: item['total'], default=None)
        rows = []
        for operator, item in current.items():
            if include_operator is not None and not item['is_reference'] and not include_operator(operator, item['label']):
                continue
            styles.setdefault(operator, {'label': item['label'], 'color': item['color'],
                                         'is_reference': item['is_reference']})
            prior = (before or {}).get(operator)
            rows.append({
                'operator': operator, 'label': item['label'], 'color': item['color'],
                'is_reference': item['is_reference'], 'points': item['total'] if measured else None,
                'complete': item['complete'] or not measured, 'order': item['total'],
                'gap': None if best is None or not measured else item['total'] - best['total'],
                'is_best': measured and item is best,
                'delta': None if prior is None else item['total'] - prior['total'],
                'trend': [((points.get(campaign) or {}).get(operator) or {}).get('total') for campaign in campaigns],
            })
        if not rows:
            continue
        # From the highest score (the best first).
        rows.sort(key=lambda row: (not row['is_best'], -row.pop('order')))
        rows_by_area.append({'label': area['label'], 'kind': area['kind'], 'measured': measured, 'rows': rows})
    # National alone summarises nothing.
    if len(rows_by_area) < 2:
        return None
    reference = next((style['label'] for style in styles.values() if style['is_reference']), None)
    return {
        'environment': environment, 'maximum': maximum, 'scaled': scaled,
        'campaigns': campaigns, 'latest_campaign': latest, 'previous_campaign': previous,
        # (The GAP of each operator is to the best of its area.)
        'reference_label': reference, 'gap_to': 'best', 'operators': styles, 'areas': rows_by_area,
    }
