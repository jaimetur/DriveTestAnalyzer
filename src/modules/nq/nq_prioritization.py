"""NQ Prioritization: which Non-Qualified Calls the teams analyse first.

Every Non-Qualified Call (the latest version of each call, as the calls table lists it) gets three values:

- **Scoring Impact**: the points of the scoring its failure loses. For every KPI of the methodology of its campaign that
  counts tests (the ratios: call success, transfer success, POLQA below 1.6, throughput above a threshold...), the
  points the operator loses in that KPI in the environment of the call (Drive - City, Drive - Connecting Roads...) are
  shared equally among the tests that miss it, as the Points Lost Map shares them (see ``scoring_points_loss``); a call
  holds the share of every KPI it misses. The scoring of each campaign and NR Mode is calculated from the Scoring
  History over the CDRs the combined CDR tables include, with the methodology that applies to the campaign. The level is
  a Pareto within the campaign, operator and service of the call, the calls in scope compared only with each other: the
  calls that hold the first share of the points lost (50 % by default) are High, those up to the second share (80 %)
  Medium and the others Low.
- **Repetition**: how many Non-Qualified Calls of the same operator failed within the Cluster distance (250 m by default)
  of the call or at its site in its campaign and the campaigns before it (one by default), whatever their service and NR
  Mode. The place is the site of the cell
  where the call ended (the site ID and host network of its eNB or gNB in the inventory cells of the workspace, in the
  networks that serve its operator and within their distance of the call), else the site that served its start
  (serving-cell Vendor Mapping), else the eNB or gNB of its last cell, else a spot of about 250 m around where it
  started.
- **Prioritization**: the strategy of the workspace (admins choose it) gives every call its step, its queue and its
  Priority:

  - **Dual Queue (Cities first)** (the default) and **Dual Queue (Roads first)** order the calls of the operators of their
    SA and NSA steps (the Focus operators by name by default, the SA steps those that use SA; the calls of the regions
    out of scope and of the NR Modes the Operator Maps leave out, such as SA · Three, stay out) with two lists, their
    steps giving the Priority from P1 to P8. During a
    campaign, list 1 takes each call by what it says about itself, which never changes: P1 SA Voice in Cities (on
    Connecting Roads with Roads first), P2 SA Data (the failures of a hotspot), P3 SA Voice on
    Connecting Roads (in Cities), P4 SA WhatsApp, P5 NSA Voice, P6 NSA Data, P7 NSA WhatsApp and P8 the tracked calls.
    Once the Final CDR of the campaign is scored, list 2 orders its calls by their real impact (the same in every
    strategy). Admins change every field of the steps, their conditions joined by AND or OR. Voice and WhatsApp calls go
    to the Voice queue, Data calls to the Data queue; inside a step the calls with the highest Expected Gain go first
    (from the Final CDR of the latest campaign), then the oldest.
  - **Dual Queue (Scoring Based)** (Points Lost Based before, the Custom rules of the first version, whose rules become
    its steps): every call by its impact level, list 2 as its only list.
  - **Vodafone Proposal**: SA before NSA and Voice before Data, every Voice and WhatsApp call, the Data calls of a cluster
    and then every other call with P5, in one Unique queue (the Ping tests and Excluded Calls tracked with P8), list 1
    alone.
  - Strategies of the admins: steps like the others, created as a copy of one of them.

  Admins can rename every strategy. The Priority of the open calls is filled with the priority of their step while
  nobody has chosen another one by hand, and never changes once the analysis of the call has started.

The values are calculated in the background when the server is idle, after the indexing of the calls and the Scoring
History, whenever what they depend on changes; the strategy and its steps apply again as soon as they are saved.

This module reads the NQ tables of ``non_qualified_calls`` (imported where it is needed, as that module imports this one).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections import Counter
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Iterable, Iterator

from src.modules.core.kept_reads import PAGES_IGNORE, kept
from src.modules.core.repository import schema_in_place
from src.modules.nq import nq_catalog
from src.modules.nq.nq_catalog import IMPACT_HIGH, NO_RULE, PRIORITIZED, TRACK_ONLY

PRIORITY_TABLE = 'nq_call_priority'
PRIORITY_CAMPAIGNS_TABLE = 'nq_priority_campaigns'
# Database Management titles of the tables.
TABLE_TITLES = {PRIORITY_TABLE: 'NQ Call Priority', PRIORITY_CAMPAIGNS_TABLE: 'NQ Priority Campaigns'}
SETTINGS_STATE_KEY = 'nq_prioritization_settings'
# What the last calculation depended on, and that of a calculation that failed (tried again when it changes).
FINGERPRINT_STATE_KEY = 'nq_prioritization_fingerprint'
FAILED_STATE_KEY = 'nq_prioritization_failed'
SUMMARY_STATE_KEY = 'nq_prioritization_summary'
# Bumped when the calculation changes: every value is calculated again (22: clusters bounded to the Cluster distance,
# hotspots of their clusters and time windows).
IMPACT_VERSION = 22
# The scoring of every campaign is split by campaign and operator, as the points of the scoring are national.
LEVELS = ('Campaign', 'Operator')
SERVICES = ('voice', 'speech', 'data')
NR_MODES = ('NSA', 'SA')
CRITERIA = {
    'all': 'Every call', 'repeated_or_high': 'Repeated or high impact', 'repeated_and_high': 'Repeated and high impact',
    'repeated': 'Repeated issues only', 'high': 'High impact only', 'track': 'Track only',
}
MAX_RULES = 30
MAX_RULE_VALUES = 60
# The states of the scoring impact of a call and of a campaign.
SCORED, EXCLUDED, PENDING, NOT_SCORED = 'scored', 'excluded', 'pending', 'not_scored'
LEVEL_OF_STATE = {EXCLUDED: nq_catalog.IMPACT_EXCLUDED, PENDING: nq_catalog.IMPACT_NOT_SCORED,
                  NOT_SCORED: nq_catalog.IMPACT_NOT_SCORED}
PRIORITY_FIELD = 'priority'
# The priority a call keeps once someone changed or cleared the one the rules gave it.
BY_HAND = '@by-hand'
SYSTEM_USER = 'system'
MAX_KPIS_TEXT = 3
METERS_PER_DEGREE = 111_320.0
# The strategies that give every call its step, queue and Priority.
CITIES_FIRST, ROADS_FIRST, CUSTOM, VODAFONE_PROPOSAL = 'cities_first', 'roads_first', 'custom', 'vodafone_proposal'
STRATEGIES = {CITIES_FIRST: 'Dual Queue (Cities first)', ROADS_FIRST: 'Dual Queue (Roads first)', CUSTOM: 'Dual Queue (Scoring Based)',
              VODAFONE_PROPOSAL: 'Vodafone Proposal'}
# The strategies of the application that use list 1 alone by default (every call, also once its Final CDR is scored).
LIST_1_ONLY = (CUSTOM, VODAFONE_PROPOSAL)
# The strategies admins create beside them (steps like the Dual Queue strategies), and the steps they add to any strategy.
USER_STRATEGY = re.compile(r'^strategy-[a-z0-9]{3,24}$')
ADDED_STEP = re.compile(r'^(campaign|final)-s[0-9]{1,6}$')
MAX_STRATEGIES = 20
MAX_LIST_STEPS = 20
DEFAULT_STRATEGY = CITIES_FIRST
# The Voice and Data queues of the teams, or the Unique queue of a strategy of one queue (Vodafone Proposal).
VOICE_QUEUE, DATA_QUEUE, UNIQUE_QUEUE = 'Voice', 'Data', 'Unique'
QUEUE_ORDER = (VOICE_QUEUE, DATA_QUEUE, UNIQUE_QUEUE)
# The queues listed by hotspots instead of by calls (ticket #123), and the failures of a queue a hotspot needs to be listed.
DEFAULT_HOTSPOT_QUEUES = (DATA_QUEUE,)
DEFAULT_MIN_HOTSPOT_CALLS = 3
# List 1 orders the calls of a campaign until its Final CDR is scored; list 2 orders them after.
CAMPAIGN_LIST, FINAL_LIST = 'campaign', 'final'
LIST_LABELS = {CAMPAIGN_LIST: 'Campaign', FINAL_LIST: 'Final'}
# The time of the consecutive failures and the distance of the clusters by default: a cluster holds the failures of the
# same operator and NR Mode (Voice, WhatsApp and Data together) that fit in a circle whose radius is half the inter-site
# distance (ISD) of the sites nearest to them by default, and a hotspot what its clusters and time windows make together.
# Without an ISD (no Network Inventory, or no site near) the clusters take 250 m in cities and 1 km on connecting roads
# (see ``reach``).
CLUSTER_MINUTES = 6
CLUSTER_ISD = 0.5
CLUSTER_METERS = 250.0
CLUSTER_ROAD_METERS = 1000
# How the clusters and time windows make a hotspot: where they meet (AND: the same cluster and time window), or together
# (OR: their envelope, the default).
HOTSPOT_JOINS = {'and': 'AND', 'or': 'OR'}
DEFAULT_HOTSPOT_JOIN = 'or'
# The settings of the clusters, the hotspots and the consecutive failures, applied at once when they change (the places,
# repetitions, hotspots and consecutive failures of the calls are calculated again from their stored values, without
# the scoring impact).
PLACE_SETTINGS = ('min_calls', 'previous_quarters', 'cluster_isd', 'spot_meters', 'cluster_road_meters', 'consecutive_minutes',
                  'consecutive_isd', 'consecutive_city_meters', 'consecutive_road_meters', 'hotspot_join')
# The farthest two consecutive failures of a drive can be from each other: this many times the inter-site distance (ISD)
# of the sites nearest to them (the larger one), as a road site serves farther than an urban one; without an ISD (no
# Network Inventory, or no site near), these distances by the area of the calls (Connecting Roads when either is on one).
CONSECUTIVE_ISD = 0.8
CONSECUTIVE_CITY_METERS, CONSECUTIVE_ROAD_METERS = 500, 2000
# The levels shared by every strategy (the card of the Prioritization Rules), and the defaults of those that changed when
# the recommended configuration of the NQ team became the default one (see ``migrate_recommended_levels``).
LEVEL_SETTINGS = ('high_share', 'medium_share', *PLACE_SETTINGS, 'capacity')
FORMER_DEFAULT_LEVELS = {'previous_quarters': 1, 'consecutive_minutes': 15, 'consecutive_isd': 2.0, 'consecutive_city_meters': 1000,
                         'consecutive_road_meters': 5000}
# The drive of a call, so that the failures of the cars that measure at the same time elsewhere never follow one another:
# the measurement system of its CDR (the car: a data CDR, else the A side of a voice CDR), else the file of its CDR (the
# device).
DRIVE_COLUMNS, FILE_COLUMNS = ('Measurement_System', 'System_A'), ('File_ID', 'File_ID_A')
# The kinds of call the strategies tell apart.
VOICE, WHATSAPP, DATA, PING = 'voice', 'whatsapp', 'data', 'ping'
KIND_LABELS = {VOICE: 'Voice', WHATSAPP: 'WhatsApp', DATA: 'Data', PING: 'Ping'}
# The Priority of the calls the strategies only track (the steps give P1 to P7).
TRACKED_PRIORITY = 'P8'
STRATEGY_PRIORITY_NAMES = tuple(f'P{number}' for number in range(1, 9))
# The fields of a step of a strategy, which admins change: the NR Mode, the type and the area of the calls it
# takes (where they failed: Connecting Roads and highways, else Cities, from their environment), the condition they meet (during the campaign, list 1, only what a call says about itself; once the Final CDR of the
# campaign is scored, list 2, also its impact and repetitions) and its queue (none: the step only tracks its calls).
STEP_NR_MODES = {'SA': 'SA', 'NSA': 'NSA', 'any': 'Any'}
CALL_TYPES = {'voice': 'Voice', 'whatsapp': 'WhatsApp', 'data': 'Data', 'any': 'Any'}
CALL_TYPE_TAKES = {'voice': 'Voice calls', 'whatsapp': 'WhatsApp calls', 'data': 'Data tests', 'any': 'calls'}
STEP_AREAS = {'city': 'Cities', 'roads': 'Connecting Roads', 'any': 'Any'}
AREA_TAKES = {'city': ' in cities', 'roads': ' on connecting roads and highways', 'any': ''}
# The Call Types of the first version of the steps, which also gave the area.
LEGACY_CALL_TYPES = {'voice_cities': ('voice', 'city'), 'voice_roads': ('voice', 'roads')}
# The conditions of a step, chosen one by one, each joined to the one before by AND or OR, AND first: "Time-Window
# Issues AND Hotspots OR High impact" takes the time-window issues of a hotspot and the calls with a High impact
# (Every call alone takes every call). AND ( and OR ( start a group, one level of parentheses: "(High impact OR Medium
# impact) AND Repeated". Time-Window Issues: another failure of the same drive within the Time window.
EVERY_CALL = 'all'
JOINS = {'and': 'AND', 'or': 'OR', 'and_group': 'AND (', 'or_group': 'OR ('}
GROUP_JOINS = {'and_group': 'and', 'or_group': 'or'}
JOIN_WORDS = {'and': 'and', 'or': 'or'}
MAX_CONDITIONS = 6
CONDITION_LABELS = {EVERY_CALL: 'Every call', 'consecutive': 'Time-Window Issues', 'cluster': 'Hotspots', 'drop': 'Drops', 'setup': 'Setup failures', 'high': 'High impact', 'medium': 'Medium impact', 'low': 'Low impact',
                    'repeated': 'Cluster'}
# Every call type and both lists take every condition (the impact levels by the Expected Gain of the call, see
# ``expected_levels``: during the campaign from the latest Final CDR of its NR Mode, never a Flex one, then its own points).
CONDITIONS = {key: CONDITION_LABELS[key] for key in (EVERY_CALL, 'consecutive', 'repeated', 'cluster', 'high', 'medium', 'low',
                                                     'drop', 'setup')}
# The conditions of the first versions, and those that stand for them (Biggest impact was the High impact of the Expected
# Gain, as the impact levels are now).
FORMER_CONDITIONS = {'biggest': 'high'}
CAMPAIGN_CONDITIONS = FINAL_CONDITIONS = CONDITIONS
CONDITION_TAKES = {
    EVERY_CALL: 'every one', 'consecutive': 'the time-window issues (another failure of the same drive minutes before or after, close to it)',
    'cluster': 'the failures of a hotspot (its clusters and time windows together)',
    'drop': 'the drops (calls dropped and data tests cut off once established)',
    'setup': 'the setup failures (calls and data tests that failed before being established)',
    'high': 'those with a High impact (by Expected Gain)',
    'medium': 'those with a Medium impact (by Expected Gain)', 'low': 'those with a Low impact (or none, by Expected Gain)',
    'repeated': 'those of a cluster (a Repeated Issue: the operator failed close to them in several calls, within one circle)',
}
# What each condition is based on, as a tag beside it: the scoring (unstable during the campaign), the place, the place
# and the time, the time, or the result of the call itself.
CONDITION_KINDS = {
    'consecutive': ('Time-based', 'time'), 'cluster': ('Position & time', 'position'), 'repeated': ('Position-based', 'position'),
    'high': ('Scoring-based', 'scoring'), 'medium': ('Scoring-based', 'scoring'),
    'low': ('Scoring-based', 'scoring'), 'drop': ('Result-based', 'result'), 'setup': ('Result-based', 'result'),
}
# What each condition means, as the Prioritization Rules dialog explains it.
CONDITION_HELP = {
    EVERY_CALL: 'Every call of the step.',
    'consecutive': 'Another failure of the same operator, NR Mode, campaign and drive (the car) started within the '
                   'Time window before or after it and the Time-window distance (in ISDs of the nearest sites, else by '
                   'area), whatever its call type.',
    'cluster': 'Two or more failures of the same operator, NR Mode and campaign, whatever their call type, that its clusters '
               'and time windows make together: with the OR join every failure of a cluster or a time window that shares a '
               'failure with it, with AND the failures of the same cluster and the same time window.',
    'repeated': 'It is in a cluster: at least Cluster size calls of the operator of its campaign and the Cluster period '
                '(campaigns) before it that fit in a circle whose radius is the Cluster distance (in ISDs of the nearest sites, '
                'else by area), the nearest joined first, whatever the time.',
    'high': 'Within the first High share of the Expected Gain of the calls in scope of its campaign, operator and service: during '
            'the campaign what its failure lost in the latest Final CDR of its NR Mode (never that of a Flex campaign), then its '
            'own points.',
    'medium': 'The next calls by Expected Gain, up to the Medium share.',
    'low': 'The rest by Expected Gain, or no Expected Gain.',
    'drop': 'The call dropped, or the data test was cut off, once established.',
    'setup': 'The call or the data test failed before being established.',
}
STEP_QUEUES = {VOICE_QUEUE: 'Voice', DATA_QUEUE: 'Data', UNIQUE_QUEUE: 'Unique', '': 'Tracked'}
MAX_STEP_NUMBER = 20
# The operators of a step that stand for the Focus operators of the Operator Maps (alone). By default the steps take the
# Focus operators by name: the SA steps those that use SA, the others those with calls. An operator uses SA when at least
# SA_SHARE of its Non-Qualified Calls of the SA campaigns ran on NR SA (an operator without SA, such as Three, drives them
# on LTE and EN-DC).
FOCUSED_OPERATORS = '@focused'
FOCUSED_LABEL = 'Focused Operators'
# The calls the strategies leave out of the queues: those of the regions out of the scope of the team (chosen by the
# admins), of the operators that are not Focus operators and of the NR Mode and operator pairs out of scope in every
# module (the NR Modes of the Operator Maps, such as SA · Three: the SA campaigns of an operator without SA, whose calls
# there are NSA calls its NSA campaigns already have).
OUT_OF_SCOPE = 'Out of scope'
OUT_OF_SCOPE_KIND = 'out_of_scope'
# The regions out of scope until the admins choose others: Vendor B, the region of the other vendor, which is not the
# responsibility of the team.
DEFAULT_EXCLUDED_REGIONS = ('Vendor B',)
SA_TECHNOLOGY = re.compile(r'(?<![A-Z])SA(?![A-Z])|NE-DC', re.IGNORECASE)
SA_SHARE = 0.10

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {PRIORITY_TABLE} (
    call_key TEXT PRIMARY KEY,
    campaign_key TEXT NOT NULL DEFAULT '',
    impact_state TEXT NOT NULL DEFAULT '',
    impact_points REAL,
    impact_level TEXT NOT NULL DEFAULT '',
    impact_kpis TEXT NOT NULL DEFAULT '',
    impact_json TEXT NOT NULL DEFAULT '[]',
    place_key TEXT NOT NULL DEFAULT '',
    place_label TEXT NOT NULL DEFAULT '',
    repetitions INTEGER,
    repeated_campaigns INTEGER,
    repeated TEXT NOT NULL DEFAULT '',
    prioritization TEXT NOT NULL DEFAULT '',
    priority_rule TEXT NOT NULL DEFAULT '',
    suggested_priority TEXT NOT NULL DEFAULT '',
    priority_filled TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    cluster_key TEXT NOT NULL DEFAULT '',
    cluster_size INTEGER,
    consecutive TEXT NOT NULL DEFAULT '',
    final_list INTEGER NOT NULL DEFAULT 0,
    expected_points REAL,
    expected_campaign TEXT NOT NULL DEFAULT '',
    queue TEXT NOT NULL DEFAULT '',
    queue_step INTEGER,
    queue_list TEXT NOT NULL DEFAULT '',
    consecutive_key TEXT NOT NULL DEFAULT '',
    consecutive_size INTEGER,
    repeat_key TEXT NOT NULL DEFAULT '',
    repeat_size INTEGER,
    repeat_all_key TEXT NOT NULL DEFAULT '',
    repeat_all_size INTEGER,
    drive TEXT NOT NULL DEFAULT '',
    isd_km REAL
);
CREATE TABLE IF NOT EXISTS {PRIORITY_CAMPAIGNS_TABLE} (
    campaign_key TEXT PRIMARY KEY,
    nr_mode TEXT NOT NULL DEFAULT '',
    campaign TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    methodology TEXT NOT NULL DEFAULT '',
    calls INTEGER NOT NULL DEFAULT 0,
    points REAL NOT NULL DEFAULT 0,
    calculated_at TEXT NOT NULL DEFAULT ''
);
"""
# The columns of the strategies, added to the tables written before them.
STRATEGY_COLUMNS = (('cluster_key', "TEXT NOT NULL DEFAULT ''"), ('cluster_size', 'INTEGER'), ('consecutive', "TEXT NOT NULL DEFAULT ''"),
                    ('final_list', 'INTEGER NOT NULL DEFAULT 0'), ('expected_points', 'REAL'),
                    ('expected_campaign', "TEXT NOT NULL DEFAULT ''"), ('queue', "TEXT NOT NULL DEFAULT ''"),
                    ('queue_step', 'INTEGER'), ('queue_list', "TEXT NOT NULL DEFAULT ''"),
                    ('consecutive_key', "TEXT NOT NULL DEFAULT ''"), ('consecutive_size', 'INTEGER'),
                    ('repeat_key', "TEXT NOT NULL DEFAULT ''"), ('repeat_size', 'INTEGER'),
                    ('repeat_all_key', "TEXT NOT NULL DEFAULT ''"), ('repeat_all_size', 'INTEGER'), ('drive', "TEXT NOT NULL DEFAULT ''"),
                    ('isd_km', 'REAL'))


def ensure_columns(connection: Any) -> None:
    """The tables of the NQ Prioritization with the columns of this version."""
    # Reading the NQ Prioritization takes no write lock once its tables exist.
    if not schema_in_place(connection, SCHEMA):
        connection.executescript(SCHEMA)
    present = {str(row[1]) for row in connection.execute(f'PRAGMA table_info({PRIORITY_TABLE})')}
    for column, definition in STRATEGY_COLUMNS:
        if column not in present:
            connection.execute(f'ALTER TABLE {PRIORITY_TABLE} ADD COLUMN {column} {definition}')


# ---------------------------------------------------------------------------
# Settings: the levels of the impact, the repetitions and the rules
# ---------------------------------------------------------------------------
def default_rules() -> list[dict[str, Any]]:
    """SA before NSA and Voice before Data, as the BNP prioritization asks: every Voice call, and the Data calls with a
    repeated issue or a high impact on the scoring (the others are tracked)."""
    def rule(name: str, services: list[str], nr_mode: str, criterion: str, priority: str) -> dict[str, Any]:
        return {'name': name, 'services': services, 'nr_modes': [nr_mode], 'operators': [], 'regions': [], 'cities': [],
                'criterion': criterion, 'priority': priority, 'track_priority': 'P5'}
    return [rule('SA Voice', ['voice', 'speech'], 'SA', 'all', 'P1'),
            rule('SA Data', ['data'], 'SA', 'repeated_or_high', 'P2'),
            rule('NSA Voice', ['voice', 'speech'], 'NSA', 'all', 'P3'),
            rule('NSA Data', ['data'], 'NSA', 'repeated_or_high', 'P4')]


def default_settings(operators: dict[str, list[str]] | None = None, modes: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """The default settings; ``operators`` gives the operators of the steps by NR Mode (``default_step_operators``) and
    ``modes`` the NR Mode and operator pairs out of scope (``default_excluded_modes``)."""
    return {'strategy': DEFAULT_STRATEGY, 'steps': default_steps(operators), 'high_share': 50,
            'medium_share': 80, 'min_calls': 2, 'previous_quarters': 0, 'cluster_isd': CLUSTER_ISD, 'spot_meters': int(CLUSTER_METERS),
            'cluster_road_meters': CLUSTER_ROAD_METERS,
            'consecutive_minutes': CLUSTER_MINUTES, 'consecutive_isd': CONSECUTIVE_ISD, 'consecutive_city_meters': CONSECUTIVE_CITY_METERS,
            'consecutive_road_meters': CONSECUTIVE_ROAD_METERS, 'hotspot_join': DEFAULT_HOTSPOT_JOIN, 'capacity': 20,
            'hotspot_queues': list(DEFAULT_HOTSPOT_QUEUES), 'min_hotspot_calls': DEFAULT_MIN_HOTSPOT_CALLS, 'queue_teams': {},
            'fill_priority': True, 'excluded_regions': list(DEFAULT_EXCLUDED_REGIONS),
            'excluded_modes': [dict(item) for item in modes or []], 'strategies': [], 'strategy_names': {},
            'final_lists': {key: key not in LIST_1_ONLY for key in STRATEGIES}}


def _whole(value: Any, default: int, low: int, high: int, label: str, strict: bool) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        if strict and value not in (None, ''):
            raise ValueError(f'{label} is a number.') from None
        return default
    if not math.isfinite(number) or not low <= number <= high:
        if strict:
            raise ValueError(f'{label} goes from {low} to {high}.')
        return min(high, max(low, int(number))) if math.isfinite(number) else default
    return int(round(number))


def _decimal(value: Any, default: float, low: float, high: float, label: str, strict: bool) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        if strict and value not in (None, ''):
            raise ValueError(f'{label} is a number.') from None
        return default
    if not math.isfinite(number) or not low <= number <= high:
        if strict:
            raise ValueError(f'{label} goes from {low:g} to {high:g}.')
        return min(high, max(low, number)) if math.isfinite(number) else default
    return round(number, 2)


def _hotspot_join(value: Any, strict: bool) -> str:
    """How the clusters and time windows make a hotspot: and (where they meet) or or (together)."""
    key = str(value or '').strip().casefold()
    if key in HOTSPOT_JOINS:
        return key
    if strict:
        raise ValueError('The Hotspot join is AND or OR.')
    return DEFAULT_HOTSPOT_JOIN


def _values(items: Any, allowed: Iterable[str] | None = None) -> list[str]:
    """The values of a condition of a rule, trimmed and once each (in their spelling of ``allowed`` when given)."""
    items = items if isinstance(items, list) else []
    known = {value.casefold(): value for value in allowed} if allowed is not None else None
    values: dict[str, str] = {}
    for item in items:
        text = re.sub(r'\s+', ' ', str(item if item is not None else '')).strip()[:80]
        if not text:
            continue
        if known is not None:
            if text.casefold() not in known:
                continue
            text = known[text.casefold()]
        values.setdefault(text.casefold(), text)
    return list(values.values())[:MAX_RULE_VALUES]


def normalize_settings(value: Any, *, strict: bool = False, operators: dict[str, list[str]] | None = None,
                       modes: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """Valid settings (the defaults for what is missing, the operators of the steps from ``operators``, the NR Mode and
    operator pairs out of scope from ``modes`` until they are chosen); ``strict`` refuses invalid values instead of fixing
    them."""
    value = value if isinstance(value, dict) else {}
    defaults = default_settings(operators, modes)
    high = _whole(value.get('high_share', defaults['high_share']), defaults['high_share'], 5, 95, 'The High share', strict)
    medium = _whole(value.get('medium_share', defaults['medium_share']), defaults['medium_share'], 5, 100,
                    'The Medium share', strict)
    if medium <= high:
        if strict:
            raise ValueError('The Medium share must be above the High share.')
        medium = min(100, high + 1)
    # The rules of Points Lost Based of the first version become its steps, unless it has steps already.
    legacy = legacy_rules(value['rules']) if isinstance(value.get('rules'), list) else None
    given_steps = value.get('steps') if isinstance(value.get('steps'), dict) else {}
    final_lists = value.get('final_lists') if isinstance(value.get('final_lists'), dict) else {}
    if legacy is not None and legacy != default_rules() and CUSTOM not in given_steps:
        given_steps = {**given_steps, CUSTOM: steps_from_rules(legacy, operators)}
        final_lists = {**final_lists, CUSTOM: False}
    names = normalize_strategy_names(value.get('strategy_names'), strict)
    own = normalize_strategies(value.get('strategies'), strict, {**STRATEGIES, **names}.values())
    labels = strategy_labels({'strategies': own, 'strategy_names': names})
    strategy = value.get('strategy')
    if strategy is None:
        # Settings saved before the strategies: rules of their own stay in use (as the steps of Points Lost Based), the
        # default ones give way to the default strategy.
        strategy = CUSTOM if value and legacy is not None and legacy != default_rules() else DEFAULT_STRATEGY
    elif strategy not in labels:
        if strict:
            raise ValueError('Choose the strategy of the NQ Prioritization.')
        strategy = DEFAULT_STRATEGY
    return {
        'strategy': strategy, 'strategies': own, 'strategy_names': names,
        'steps': normalize_steps(given_steps, strict, operators, labels),
        'high_share': high, 'medium_share': medium,
        'min_calls': _whole(value.get('min_calls', defaults['min_calls']), defaults['min_calls'], 2, 50,
                            'The Cluster size', strict),
        'previous_quarters': _whole(value.get('previous_quarters', defaults['previous_quarters']), defaults['previous_quarters'],
                                    0, 8, 'The Cluster period', strict),
        'cluster_isd': _decimal(value.get('cluster_isd', defaults['cluster_isd']), defaults['cluster_isd'], 0.1, 10,
                                'The Cluster distance (ISD)', strict),
        'spot_meters': _whole(value.get('spot_meters', defaults['spot_meters']), defaults['spot_meters'], 25, 2000,
                              'The Cluster distance in cities', strict),
        'cluster_road_meters': _whole(value.get('cluster_road_meters', defaults['cluster_road_meters']),
                                      defaults['cluster_road_meters'], 100, 20000, 'The Cluster distance on roads', strict),
        'consecutive_minutes': _whole(value.get('consecutive_minutes', defaults['consecutive_minutes']),
                                      defaults['consecutive_minutes'], 1, 240, 'The Time window', strict),
        'consecutive_isd': _decimal(value.get('consecutive_isd', defaults['consecutive_isd']), defaults['consecutive_isd'], 0.1, 10,
                                    'The Time-window distance (ISD)', strict),
        'consecutive_city_meters': _whole(value.get('consecutive_city_meters', defaults['consecutive_city_meters']),
                                          defaults['consecutive_city_meters'], 100, 20000, 'The Time-window distance in cities', strict),
        'consecutive_road_meters': _whole(value.get('consecutive_road_meters', defaults['consecutive_road_meters']),
                                          defaults['consecutive_road_meters'], 100, 50000, 'The Time-window distance on roads', strict),
        'hotspot_join': _hotspot_join(value.get('hotspot_join', defaults['hotspot_join']), strict),
        'capacity': _whole(value.get('capacity', defaults['capacity']), defaults['capacity'], 1, 500,
                           'The calls to analyse next', strict),
        'hotspot_queues': _hotspot_queues(value.get('hotspot_queues', defaults['hotspot_queues']), strict),
        'min_hotspot_calls': _whole(value.get('min_hotspot_calls', defaults['min_hotspot_calls']), defaults['min_hotspot_calls'],
                                    2, 50, 'The Minimum hotspot size', strict),
        'queue_teams': _queue_teams(value.get('queue_teams', defaults['queue_teams']), strict),
        'fill_priority': bool(value.get('fill_priority', defaults['fill_priority'])),
        'excluded_regions': _values(value['excluded_regions']) if isinstance(value.get('excluded_regions'), list) else list(DEFAULT_EXCLUDED_REGIONS),
        'excluded_modes': (normalize_modes(value['excluded_modes'], strict) if isinstance(value.get('excluded_modes'), list)
                           else defaults['excluded_modes']),
        # Whether each strategy applies its list 2 once the Final CDR of a campaign is scored (else list 1 goes on): all but
        # Dual Queue (Scoring Based) and Vodafone Proposal by default.
        'final_lists': {key: bool(final_lists.get(key, key not in LIST_1_ONLY)) for key in labels},
    }


def _hotspot_queues(value: Any, strict: bool) -> list[str]:
    """The queues listed by hotspots, in the order of the queues."""
    if not isinstance(value, list):
        if strict:
            raise ValueError('Choose the queues listed by hotspots.')
        return list(DEFAULT_HOTSPOT_QUEUES)
    names = {str(item).casefold() for item in value}
    unknown = names - {name.casefold() for name in QUEUE_ORDER}
    if unknown and strict:
        raise ValueError('The queues listed by hotspots are Voice, Data or Unique.')
    return [name for name in QUEUE_ORDER if name.casefold() in names]


def _queue_teams(value: Any, strict: bool) -> dict[str, str]:
    """The team of each queue (ticket #122): its calls without a team of their own wait for its members (My team) until
    one of them takes them. None by default."""
    if not isinstance(value, dict):
        if strict and value is not None:
            raise ValueError('Choose the team of each queue.')
        return {}
    names = {name.casefold(): name for name in QUEUE_ORDER}
    chosen: dict[str, str] = {}
    for key, team in value.items():
        name = names.get(str(key).casefold())
        if name is None:
            if strict:
                raise ValueError('The queues with a team are Voice, Data or Unique.')
            continue
        if str(team or '').strip():
            chosen[name] = str(team).strip()
    return {name: chosen[name] for name in QUEUE_ORDER if name in chosen}


def normalize_modes(value: list[Any], strict: bool = False) -> list[dict[str, str]]:
    """The NR Mode (SA or NSA) and operator pairs out of scope, once each."""
    modes: list[dict[str, str]] = []
    for item in value[:MAX_RULE_VALUES]:
        mode = str((item or {}).get('nr_mode') or '').upper() if isinstance(item, dict) else ''
        operator = re.sub(r'\s+', ' ', str((item or {}).get('operator') or '') if isinstance(item, dict) else '').strip()[:80]
        if mode not in NR_MODES or not operator:
            if strict:
                raise ValueError('Choose the NR Mode and the operator of every pair out of scope.')
            continue
        if not any(known['nr_mode'] == mode and known['operator'].casefold() == operator.casefold() for known in modes):
            modes.append({'nr_mode': mode, 'operator': operator})
    return modes


# Set once the steps saved with Time-Window Issues and Cluster took Hotspots (``hotspot_steps``).
HOTSPOT_STEPS_STATE_KEY = 'nq_prioritization_hotspot_steps'


def hotspot_steps(stored: dict[str, Any]) -> list[str]:
    """The steps of every strategy saved with the conditions Time-Window Issues and Cluster alone (joined by AND or OR)
    take Hotspots instead, which joins both (in place): the strategy and step of each one."""
    changed = []
    for strategy, steps in (stored.get('steps') or {}).items():
        for key, step in (steps.items() if isinstance(steps, dict) else ()):
            if isinstance(step, dict) and not step.get('deleted') and sorted(step.get('conditions') or []) == ['consecutive', 'repeated']:
                step['conditions'], step['joins'] = ['cluster'], []
                changed.append(f'{strategy} · {key}')
    return changed


def load_settings(repository: Any) -> dict[str, Any]:
    try:
        stored = json.loads(repository.get_workspace_state(SETTINGS_STATE_KEY) or 'null')
    except (TypeError, ValueError):
        stored = None
    # Once: the steps saved with Time-Window Issues and Cluster take Hotspots, in every strategy (App Events records it).
    if isinstance(stored, dict) and not repository.get_workspace_state(HOTSPOT_STEPS_STATE_KEY):
        changed = hotspot_steps(stored)
        if changed:
            repository.set_workspace_state(SETTINGS_STATE_KEY, json.dumps(stored, ensure_ascii=False))
            if hasattr(repository, 'try_add_log'):
                repository.try_add_log(SYSTEM_USER, 'nq_prioritization_settings', json.dumps(
                    {'steps_changed': [f'{name} · Time-Window Issues and Cluster → Hotspots' for name in changed]}, ensure_ascii=False))
        repository.set_workspace_state(HOTSPOT_STEPS_STATE_KEY, '1')
    operators = default_step_operators(repository)
    settings = normalize_settings(stored, operators=operators) if isinstance(stored, dict) else default_settings(operators)
    # The NR Mode · operator pairs out of scope are the NR Modes of the Operator Maps, shared by every module (those saved
    # here before became them, see migrate_excluded_modes).
    settings['excluded_modes'] = map_excluded_modes(repository)
    return settings


def priority_options(repository: Any) -> list[str]:
    """The values of the Priority field the rules fill ([] when the workspace has no such list)."""
    from src.modules.nq import non_qualified_calls as nq

    field = next((item for item in nq.list_fields(repository) if item['key'] == PRIORITY_FIELD), None)
    if field is None or field['source'] != 'user' or field['type'] != 'list':
        return []
    return [option['name'] for option in field['options']]


def rule_names(repository: Any) -> list[str]:
    """The values of the Prioritization Rule field: the steps of the strategy."""
    settings = load_settings(repository)
    return [step['rule'] for step in strategy_steps(settings['strategy'], settings['steps'].get(settings['strategy']))]


def save_settings(repository: Any, payload: Any, username: str) -> dict[str, Any]:
    """Save the settings and apply the rules again at once; the impact and the repetitions are calculated again in the
    background when their settings change."""
    settings = normalize_settings(payload, strict=True, operators=default_step_operators(repository))
    from src.modules.nq import non_qualified_calls as nq
    teams = {item['name'].casefold(): item['name'] for item in nq.list_options(repository)['teams']}
    unknown = [team for team in settings['queue_teams'].values() if team.casefold() not in teams]
    if unknown:
        raise ValueError(f'{unknown[0]} is not a team of Non-Qualified Calls.')
    settings['queue_teams'] = {name: teams[team.casefold()] for name, team in settings['queue_teams'].items()}
    # The NR Mode · operator pairs out of scope are those of the Operator Maps, whatever the payload gives.
    settings['excluded_modes'] = map_excluded_modes(repository)
    before = load_settings(repository)
    repository.set_workspace_state(SETTINGS_STATE_KEY, json.dumps(settings, ensure_ascii=False))
    # The groups leave the calls out of scope out: a change of the scope makes them again too.
    if any(settings[name] != before[name] for name in (*PLACE_SETTINGS, 'excluded_regions', 'excluded_modes')):
        refresh_places(repository, settings)
    # The levels compare the calls in scope with each other: the shares and the scope change them at once.
    if any(settings[name] != before[name] for name in ('high_share', 'medium_share', 'excluded_regions', 'excluded_modes')):
        refresh_levels(repository, settings)
    applied = apply_rules(repository, username, settings)
    if hasattr(repository, 'try_add_log'):
        labels, before_labels = strategy_labels(settings), strategy_labels(before)
        if settings['strategy'] != before['strategy']:
            repository.try_add_log(username, 'nq_prioritization_strategy', json.dumps({
                'from': before_labels.get(before['strategy'], before['strategy']), 'to': labels[settings['strategy']], **applied},
                ensure_ascii=False))
        repository.try_add_log(username, 'nq_prioritization_settings', json.dumps({
            'strategy': labels[settings['strategy']], 'steps_changed': steps_changed(before, settings),
            'strategies_added': [labels[key] for key in labels if key not in before_labels],
            'strategies_deleted': [before_labels[key] for key in before_labels if key not in labels],
            'strategies_renamed': [f'{before_labels[key]} → {labels[key]}' for key in labels
                                   if key in before_labels and before_labels[key] != labels[key]],
            'excluded_regions': settings['excluded_regions'],
            'excluded_modes': [f"{item['nr_mode']} · {item['operator']}" for item in settings['excluded_modes']],
            'changed': sorted(key for key in settings if settings[key] != before.get(key)), **applied}, ensure_ascii=False))
    return settings


def steps_changed(before: dict[str, Any], settings: dict[str, Any]) -> list[str]:
    """The steps whose fields changed between two settings, as "Dual Queue (Cities first) · Campaign 1 · SA Voice · Cities:
    Priority P1 → P3; Operators Focused Operators → VF", and those added or deleted (in the strategies both have)."""
    labels, before_labels = strategy_labels(settings), strategy_labels(before)
    changed = []
    for strategy, label in labels.items():
        if strategy not in before_labels:
            continue
        old_steps = {step['id']: step for step in strategy_steps(strategy, before['steps'].get(strategy))}
        new_steps = {step['id']: step for step in strategy_steps(strategy, settings['steps'].get(strategy))}
        for key, step in new_steps.items():
            previous = old_steps.get(key)
            if previous is None:
                changed.append(f"{label} · Added step {step['rule']}")
                continue
            changes = [f'{name} {step_field_text(previous, field)} → {step_field_text(step, field)}'
                       for field, name in STEP_FIELD_LABELS.items() if step_field_value(step, field) != step_field_value(previous, field)]
            if changes:
                changed.append(f"{label} · {previous['rule']}: {'; '.join(changes)}")
        changed += [f"{label} · Deleted step {step['rule']}" for key, step in old_steps.items() if key not in new_steps]
    return changed


# The settings of the levels, the clusters and the hotspots, and Fill the Priority, as the Prioritization Rules name them.
SETTING_LABELS = {'high_share': 'High impact (%)', 'medium_share': 'Medium impact (%)', 'min_calls': 'Cluster size',
                  'previous_quarters': 'Cluster period (campaigns)', 'cluster_isd': 'Cluster distance (ISD)',
                  'spot_meters': 'Cluster distance without ISD · Cities (m)',
                  'cluster_road_meters': 'Cluster distance without ISD · Connecting Roads (m)',
                  'consecutive_minutes': 'Time window (min)', 'consecutive_isd': 'Time-window distance (ISD)',
                  'consecutive_city_meters': 'Time-window distance without ISD · Cities (m)',
                  'consecutive_road_meters': 'Time-window distance without ISD · Connecting Roads (m)', 'hotspot_join': 'Hotspot join',
                  'capacity': 'Next to analyse', 'min_hotspot_calls': 'Minimum hotspot size (calls)',
                  'fill_priority': 'Fill the Priority'}


def settings_changes(before: Any, settings: Any) -> list[str]:
    """What changed between two settings of the NQ Prioritization (as an import of a package tells it), a line each: the
    strategy, the strategies added, deleted and renamed, their steps, List 2 of each strategy, the Regions and the
    operators out of scope, and the levels."""
    from src.modules.core.import_changes import list_change

    before, settings = normalize_settings(before), normalize_settings(settings)
    labels, before_labels = strategy_labels(settings), strategy_labels(before)
    lines = []
    if settings['strategy'] != before['strategy']:
        lines.append(f"Strategy: {before_labels.get(before['strategy'], before['strategy'])} → {labels.get(settings['strategy'], settings['strategy'])}")
    lines += [f'Strategy added: {labels[key]}' for key in labels if key not in before_labels]
    lines += [f'Strategy deleted: {before_labels[key]}' for key in before_labels if key not in labels]
    lines += [f'Strategy renamed: {before_labels[key]} → {labels[key]}' for key in labels if key in before_labels and before_labels[key] != labels[key]]
    lines += steps_changed(before, settings)
    lines += [f"{label} · List 2: {'On' if settings['final_lists'].get(key) else 'Off'}" for key, label in labels.items()
              if key in before_labels and bool(settings['final_lists'].get(key)) != bool(before['final_lists'].get(key))]
    if settings['excluded_regions'] != before['excluded_regions']:
        lines.append(list_change('Regions out of scope', before['excluded_regions'], settings['excluded_regions']))
    pairs = lambda items: [f"{item['nr_mode']} · {item['operator']}" for item in items]  # noqa: E731
    if pairs(settings['excluded_modes']) != pairs(before['excluded_modes']):
        lines.append(list_change('Operators out of scope', pairs(before['excluded_modes']), pairs(settings['excluded_modes'])))
    if settings['hotspot_queues'] != before['hotspot_queues']:
        lines.append(list_change('Queues by hotspots', before['hotspot_queues'], settings['hotspot_queues']))
    for name in QUEUE_ORDER:
        old, new = before.get('queue_teams', {}).get(name, ''), settings['queue_teams'].get(name, '')
        if old != new:
            lines.append(f"{name} queue team: {old or 'None'} → {new or 'None'}")
    text = lambda value: ('Yes' if value else 'No') if isinstance(value, bool) else HOTSPOT_JOINS.get(value, str(value))  # noqa: E731
    lines += [f'{label}: {text(before.get(key))} → {text(settings.get(key))}' for key, label in SETTING_LABELS.items()
              if settings.get(key) != before.get(key)]
    return lines


# ---------------------------------------------------------------------------
# Rules of the first version (Points Lost Based before it had steps)
# ---------------------------------------------------------------------------
def legacy_rules(rules: list[Any]) -> list[dict[str, Any]]:
    """The valid rules of Points Lost Based of the first version (named once each), as saved before it had steps."""
    normalized: list[dict[str, Any]] = []
    names: set[str] = set()
    for rule in rules[:MAX_RULES]:
        if not isinstance(rule, dict):
            continue
        name = re.sub(r'\s+', ' ', str(rule.get('name') or '')).strip()[:60]
        if not name or name.casefold() in names:
            continue
        names.add(name.casefold())
        normalized.append({
            'name': name, 'services': _values(rule.get('services'), SERVICES), 'nr_modes': _values(rule.get('nr_modes'), NR_MODES),
            'operators': _values(rule.get('operators')), 'regions': _values(rule.get('regions')), 'cities': _values(rule.get('cities')),
            'criterion': str(rule.get('criterion') or 'all') if rule.get('criterion') in CRITERIA else 'all',
            'priority': str(rule.get('priority') or '').strip()[:40], 'track_priority': str(rule.get('track_priority') or '').strip()[:40],
        })
    return normalized


# The conditions of a step that stand for the criterion of a rule of the first version.
CRITERION_CONDITIONS = {'all': ([EVERY_CALL], []), 'repeated_or_high': (['repeated', 'high'], ['or']),
                        'repeated_and_high': (['repeated', 'high'], ['and']), 'repeated': (['repeated'], []), 'high': (['high'], []),
                        'track': ([EVERY_CALL], [])}


def steps_from_rules(rules: list[dict[str, Any]], operators: dict[str, list[str]] | None = None) -> dict[str, dict[str, Any]]:
    """The steps of list 1 of Points Lost Based from the rules of the first version (of ``legacy_rules``), in their order:
    one per rule and Call Type (Voice and WhatsApp for the Voice and Speech services, Data, or Any), with its NR Mode, its
    operators (by name; the default ones of the NR Mode when it took every operator or patterns), its criterion as
    conditions, the Priority of its prioritized calls and the queue of its calls (Tracked for Track only); a last tracked
    step takes the calls they leave, with the Priority the rules gave their tracked calls. The default steps are deleted;
    a Region or City of a rule has no step field (the Regions out of scope stand for them)."""
    known = {name.casefold(): name for name in STRATEGY_PRIORITY_NAMES}
    steps: dict[str, dict[str, Any]] = {step['id']: {'deleted': True} for step in strategy_steps(CUSTOM) if step['list'] == CAMPAIGN_LIST}
    rows = []
    for rule in rules:
        services = set(rule['services'])
        voice, data = bool(services & {'voice', 'speech'}), 'data' in services
        kinds = ['voice', WHATSAPP] if voice and not data else ['data'] if data and not voice else ['any']
        nr_mode = rule['nr_modes'][0] if len(rule['nr_modes']) == 1 else 'any'
        names = [value for value in rule['operators'] if not value.startswith('-') and not re.search(r'[*?]', value)]
        conditions, joins = CRITERION_CONDITIONS[rule['criterion']]
        queue = '' if rule['criterion'] == 'track' else DATA_QUEUE if kinds == ['data'] else VOICE_QUEUE
        priority = known.get(rule['priority'].casefold(), TRACKED_PRIORITY)
        rows += [(priority, nr_mode, kind, list(conditions), list(joins), queue,
                  names or list((operators or {}).get(nr_mode) or [FOCUSED_OPERATORS])) for kind in kinds]
    tracked = [known[rule['track_priority'].casefold()] for rule in rules if rule['track_priority'].casefold() in known]
    rows.append((max(set(tracked), key=tracked.count) if tracked else TRACKED_PRIORITY, 'any', 'any', [EVERY_CALL], [], '',
                 list((operators or {}).get('any') or [FOCUSED_OPERATORS])))
    for index, (priority, nr_mode, kind, conditions, joins, queue, names) in enumerate(rows[:MAX_LIST_STEPS], start=1):
        steps[f'{CAMPAIGN_LIST}-s{index}'] = {'number': index, 'priority': priority, 'nr_mode': nr_mode, 'call_type': kind, 'area': 'any',
                                              'conditions': conditions, 'joins': joins, 'queue': queue, 'operators': names}
    return steps


# ---------------------------------------------------------------------------
# Strategies: Dual Queue (Cities first), Dual Queue (Roads first), Dual Queue (Scoring Based) and Vodafone Proposal
# ---------------------------------------------------------------------------
def _default_rows(strategy: str) -> dict[str, list[tuple[Any, ...]]]:
    """The steps of the two lists of a strategy by default, in order: (Priority, NR Mode, call type, area, conditions, queue)
    and the operators between the conditions when they are not OR. List 1 of the Dual Queue strategies differs only in the
    place of SA Voice: in Cities first (P1, Connecting Roads P3) with Cities first, on Connecting Roads first with Roads
    first; their data steps take the failures of a hotspot (Hotspots: the consecutive and the clustered issues with the OR
    join), and NSA Voice (P5) goes before NSA Data (P6), as in list 2. List 2 is the
    same in every strategy of the application, by the impact levels: SA Voice High P1, SA Data High P2, SA WhatsApp High
    P3, SA Voice and WhatsApp Medium then every other one P4, NSA Voice P5, NSA Data High P6, NSA WhatsApp P7 and the
    tracked calls P8. Dual Queue (Scoring Based) uses it as its list 1 (alone). Vodafone Proposal (list 1 alone, in its
    Unique queue) puts SA before NSA and Voice before Data: every Voice and WhatsApp call, the Data calls of a cluster, then
    every other call with P5; the Ping tests and the Excluded Calls, which no queue takes, are tracked with P8."""
    every = (EVERY_CALL,)
    final = [('P1', 'SA', 'voice', 'any', ('high',), VOICE_QUEUE), ('P2', 'SA', 'data', 'any', ('high',), DATA_QUEUE),
             ('P3', 'SA', 'whatsapp', 'any', ('high',), VOICE_QUEUE), ('P4', 'SA', 'voice', 'any', ('medium',), VOICE_QUEUE),
             ('P4', 'SA', 'whatsapp', 'any', ('medium',), VOICE_QUEUE), ('P4', 'SA', 'voice', 'any', every, VOICE_QUEUE),
             ('P4', 'SA', 'whatsapp', 'any', every, VOICE_QUEUE), ('P5', 'NSA', 'voice', 'any', every, VOICE_QUEUE),
             ('P6', 'NSA', 'data', 'any', ('high',), DATA_QUEUE), ('P7', 'NSA', 'whatsapp', 'any', every, VOICE_QUEUE),
             (TRACKED_PRIORITY, 'any', 'any', 'any', every, '')]
    if strategy == CUSTOM:
        return {CAMPAIGN_LIST: list(final), FINAL_LIST: final}
    if strategy == VODAFONE_PROPOSAL:
        cluster = ('repeated',)
        return {CAMPAIGN_LIST: [('P1', 'SA', 'voice', 'any', every, UNIQUE_QUEUE), ('P1', 'SA', 'whatsapp', 'any', every, UNIQUE_QUEUE),
                                ('P2', 'SA', 'data', 'any', cluster, UNIQUE_QUEUE), ('P3', 'NSA', 'voice', 'any', every, UNIQUE_QUEUE),
                                ('P3', 'NSA', 'whatsapp', 'any', every, UNIQUE_QUEUE), ('P4', 'NSA', 'data', 'any', cluster, UNIQUE_QUEUE),
                                ('P5', 'any', 'any', 'any', every, UNIQUE_QUEUE), (TRACKED_PRIORITY, 'any', 'any', 'any', every, '')],
                FINAL_LIST: final}
    if strategy not in (CITIES_FIRST, ROADS_FIRST):
        # A strategy of the admins has only the steps they gave it.
        return {CAMPAIGN_LIST: [], FINAL_LIST: []}
    first, third = ('city', 'roads') if strategy == CITIES_FIRST else ('roads', 'city')
    data = ('cluster',)
    return {
        CAMPAIGN_LIST: [('P1', 'SA', 'voice', first, every, VOICE_QUEUE), ('P2', 'SA', 'data', 'any', data, DATA_QUEUE),
                        ('P3', 'SA', 'voice', third, every, VOICE_QUEUE), ('P4', 'SA', 'whatsapp', 'any', every, VOICE_QUEUE),
                        ('P5', 'NSA', 'voice', 'any', every, VOICE_QUEUE), ('P6', 'NSA', 'data', 'any', data, DATA_QUEUE),
                        ('P7', 'NSA', 'whatsapp', 'any', every, VOICE_QUEUE), (TRACKED_PRIORITY, 'any', 'any', 'any', every, '')],
        FINAL_LIST: final,
    }


def _former_rows(strategy: str, list_name: str) -> list[list[tuple[Any, ...]]]:
    """The default steps of a list of a strategy of the application before the current ones (a list saved exactly as one of
    them takes the current defaults, see ``normalize_steps``). List 1 of the Dual Queue strategies: its Data steps
    Time-Window Issues AND Cluster; before, NSA Data (P5) before NSA Voice (P6), its Data steps Time-Window Issues AND
    Cluster, before Time-Window Issues AND Hotspots, and before Time-Window Issues OR Hotspots (Cities first) or Hotspots
    (Roads first). List 1 of Vodafone Proposal: the other calls tracked with P5 (no P8 step), in the Unique queue or before in the
    Voice and Data queues. List 1 of Dual Queue (Scoring
    Based), then Points Lost Based: the former list 2, and before SA before NSA and Voice before Data, its Data steps
    Cluster OR / AND High impact. List 2: eleven steps with SA Voice Medium and Low P3, SA WhatsApp High, Medium and Low P4,
    NSA Data High P5, NSA Voice P6; before them ten, one for SA WhatsApp High OR Medium impact, and before them the Data
    steps of the Dual Queue strategies took High impact OR Cluster; Points Lost Based copied its list 1 (Cluster OR / AND
    High impact)."""
    every = (EVERY_CALL,)
    if strategy not in STRATEGIES:
        return []
    eleven = [('P1', 'SA', 'voice', 'any', ('high',), VOICE_QUEUE), ('P2', 'SA', 'data', 'any', ('high',), DATA_QUEUE),
              ('P3', 'SA', 'voice', 'any', ('medium',), VOICE_QUEUE), ('P3', 'SA', 'voice', 'any', ('low',), VOICE_QUEUE),
              ('P4', 'SA', 'whatsapp', 'any', ('high',), VOICE_QUEUE), ('P4', 'SA', 'whatsapp', 'any', ('medium',), VOICE_QUEUE),
              ('P4', 'SA', 'whatsapp', 'any', ('low',), VOICE_QUEUE), ('P5', 'NSA', 'data', 'any', ('high',), DATA_QUEUE),
              ('P6', 'NSA', 'voice', 'any', every, VOICE_QUEUE), ('P7', 'NSA', 'whatsapp', 'any', every, VOICE_QUEUE),
              (TRACKED_PRIORITY, 'any', 'any', 'any', every, '')]
    points_lost = [('P1', 'SA', 'voice', 'any', every, VOICE_QUEUE), ('P1', 'SA', 'whatsapp', 'any', every, VOICE_QUEUE),
                   ('P2', 'SA', 'data', 'any', ('repeated', 'high'), DATA_QUEUE), ('P3', 'NSA', 'voice', 'any', every, VOICE_QUEUE),
                   ('P3', 'NSA', 'whatsapp', 'any', every, VOICE_QUEUE), ('P4', 'NSA', 'data', 'any', ('repeated', 'high'), DATA_QUEUE),
                   ('P5', 'any', 'any', 'any', every, '')]
    points_lost_and = [(*row, ('and',)) if row[4] == ('repeated', 'high') else row for row in points_lost]
    if list_name == CAMPAIGN_LIST:
        if strategy == CUSTOM:
            return [eleven, points_lost, points_lost_and]
        if strategy == VODAFONE_PROPOSAL:
            unique = [('P1', 'SA', 'voice', 'any', every, UNIQUE_QUEUE), ('P1', 'SA', 'whatsapp', 'any', every, UNIQUE_QUEUE),
                      ('P2', 'SA', 'data', 'any', ('repeated',), UNIQUE_QUEUE), ('P3', 'NSA', 'voice', 'any', every, UNIQUE_QUEUE),
                      ('P3', 'NSA', 'whatsapp', 'any', every, UNIQUE_QUEUE), ('P4', 'NSA', 'data', 'any', ('repeated',), UNIQUE_QUEUE),
                      ('P5', 'any', 'any', 'any', every, '')]
            # The same steps with the Voice and Data queues.
            return [unique, [(*row[:5], (DATA_QUEUE if row[2] == 'data' else VOICE_QUEUE) if row[5] else '') for row in unique]]
        # NSA Data (P5) before NSA Voice (P6), with the Data conditions of each former version.
        current = _default_rows(strategy)[CAMPAIGN_LIST]
        nsa_data, nsa_voice = current[5], current[4]
        swapped = [*current[:4], ('P5', *nsa_data[1:]), ('P6', *nsa_voice[1:]), *current[6:]]
        variants = [(('consecutive', 'repeated'), ('and',)), (('consecutive', 'cluster'), ('and',)), (('consecutive', 'cluster'), None),
                    (('cluster',), None)]
        return [[(*row[:4], ('consecutive', 'repeated'), row[5], ('and',)) if row[2] == 'data' else row for row in current],
                *([(*row[:4], data, row[5], *([joins] if joins else [])) if row[2] == 'data' else row for row in swapped]
                  for data, joins in variants)]

    def ten(data: tuple[str, ...]) -> list[tuple[Any, ...]]:
        return [('P1', 'SA', 'voice', 'any', ('high',), VOICE_QUEUE), ('P2', 'SA', 'data', 'any', data, DATA_QUEUE),
                ('P3', 'SA', 'voice', 'any', ('medium',), VOICE_QUEUE), ('P3', 'SA', 'voice', 'any', ('low',), VOICE_QUEUE),
                ('P4', 'SA', 'whatsapp', 'any', ('high', 'medium'), VOICE_QUEUE), ('P4', 'SA', 'whatsapp', 'any', ('low',), VOICE_QUEUE),
                ('P5', 'NSA', 'data', 'any', data, DATA_QUEUE), ('P6', 'NSA', 'voice', 'any', every, VOICE_QUEUE),
                ('P7', 'NSA', 'whatsapp', 'any', every, VOICE_QUEUE), (TRACKED_PRIORITY, 'any', 'any', 'any', every, '')]
    former = [eleven, ten(('high',))]
    if strategy in (CITIES_FIRST, ROADS_FIRST):
        return [*former, ten(('high', 'repeated'))]
    if strategy == VODAFONE_PROPOSAL:
        return former
    return [*former, points_lost, points_lost_and]


def _saved_as_former(given: dict[str, Any], strategy: str, list_name: str) -> bool:
    """Whether the steps of a list of a strategy were saved exactly as its former defaults (``_former_rows``), no step
    deleted or added: every Save keeps every step of every strategy, so only those still follow the defaults."""
    saved = {key: step for key, step in given.items() if str(key).startswith(f'{list_name}-')}
    for rows in _former_rows(strategy, list_name):
        keys = {step_id(list_name, index, len(rows)): row for index, row in enumerate(rows, start=1)}
        if set(saved) != set(keys):
            continue
        if all(isinstance(saved[key], dict) and not saved[key].get('deleted')
               and (saved[key].get('priority'), saved[key].get('nr_mode'), saved[key].get('call_type'), saved[key].get('area'),
                    list(saved[key].get('conditions') or []), list(saved[key].get('joins') or []), saved[key].get('queue') or '')
               == (row[0], row[1], row[2], row[3], list(row[4]), joins_of(list(row[4]), list(row[6]) if len(row) > 6 else None), row[5])
               for key, row in keys.items()):
            return True
    return False


# The fields of a step the admins add, before they change them: tracked, every call.
NEW_STEP = (TRACKED_PRIORITY, 'any', 'any', 'any', (EVERY_CALL,), '')


def step_id(list_name: str, index: int, count: int) -> str:
    """The key of a step in the settings: campaign-1, final-9, and campaign-tracked / final-tracked for the last one."""
    return f'{list_name}-{"tracked" if index == count else index}'


def conditions_of(list_name: str) -> dict[str, str]:
    return CAMPAIGN_CONDITIONS if list_name == CAMPAIGN_LIST else FINAL_CONDITIONS


def joins_of(conditions: list[str], joins: Any = None) -> list[str]:
    """The operator before each condition of a step after the first: the one given (and, or), else or (the steps saved
    before the operators could be chosen took the calls that met any of their conditions)."""
    given = [str(value).lower() for value in joins] if isinstance(joins, list) else []
    return [given[index] if index < len(given) and given[index] in JOINS else 'or' for index in range(max(len(conditions) - 1, 0))]


def condition_groups(conditions: list[str], joins: Any = None) -> tuple[list[tuple[list[str], list[str]]], list[str]]:
    """The groups of the conditions of a step, each started by AND ( or OR (, with the operators (and, or) inside each
    group, and the operators between the groups."""
    groups: list[tuple[list[str], list[str]]] = [([conditions[0]], [])] if conditions else []
    between: list[str] = []
    for join, key in zip(joins_of(conditions, joins), conditions[1:]):
        if join in GROUP_JOINS:
            between.append(GROUP_JOINS[join])
            groups.append(([key], []))
        else:
            groups[-1][0].append(key)
            groups[-1][1].append(join)
    return groups, between


def _expression(conditions: list[str], joins: Any, words: dict[str, str], join_words: dict[str, str]) -> str:
    """The conditions of a step written with ``words`` and ``join_words``, the groups of several in parentheses when
    there are more groups."""
    groups, between = condition_groups(conditions, joins)
    parts = [words[keys[0]] + ''.join(f' {join_words[join]} {words[key]}' for join, key in zip(inner, keys[1:])) for keys, inner in groups]
    if len(parts) > 1:
        parts = [f'({part})' if len(keys) > 1 else part for part, (keys, _) in zip(parts, groups)]
    return parts[0] + ''.join(f' {join_words[join]} {part}' for join, part in zip(between, parts[1:]))


def step_conditions_text(conditions: list[str], joins: Any = None) -> str:
    """The conditions of a step in words: Every call, or each joined to the one before by its operator, the groups in
    parentheses ((High impact OR Medium impact) AND Repeated)."""
    if not conditions or EVERY_CALL in conditions:
        return CONDITION_LABELS[EVERY_CALL]
    return _expression(conditions, joins, CONDITION_LABELS, JOINS)


def clean_conditions(values: Any, allowed: dict[str, str], joins: Any = None) -> tuple[list[str], list[str]] | None:
    """The conditions of a step of a list in the order chosen, with the operator before each one after the first (Every
    call alone takes every call); None when one is not a condition of the list, an operator is not AND or OR, or there
    are more than MAX_CONDITIONS."""
    chosen = [str(value) for value in values or []]
    joins = list(joins) if isinstance(joins, list) else joins
    # A condition of the first versions takes the one that stands for it, once (with the operator before it).
    for index in range(len(chosen) - 1, -1, -1):
        current = FORMER_CONDITIONS.get(chosen[index], chosen[index])
        if current != chosen[index] and current in chosen:
            del chosen[index]
            if isinstance(joins, list) and joins:
                del joins[max(index - 1, 0)]
        else:
            chosen[index] = current
    if any(value not in allowed for value in chosen) or len(chosen) > MAX_CONDITIONS:
        return None
    if not chosen or EVERY_CALL in chosen:
        return [EVERY_CALL], []
    if isinstance(joins, list) and any(str(value).lower() not in JOINS for value in joins):
        return None
    return chosen, joins_of(chosen, joins)


def _step_rule(list_name: str, number: int | None, label: str) -> str:
    """The value of the Prioritization Rule field of a step: Campaign 1 · SA Voice · Cities, Final 10 · Tracked."""
    return f'{LIST_LABELS[list_name]} {number} · {label}' if number else f'{LIST_LABELS[list_name]} · {label}'


def step_label(step: dict[str, Any]) -> str:
    """What a step takes, in short: SA Voice · Cities, SA Data · Time-Window Issues OR Hotspots, Tracked."""
    parts = [STEP_NR_MODES[step['nr_mode']] if step['nr_mode'] != 'any' else '',
             CALL_TYPES[step['call_type']] if step['call_type'] != 'any' else '']
    base = ' '.join(part for part in parts if part) or 'Every call'
    if step['area'] != 'any':
        base = f"{base} · {STEP_AREAS[step['area']]}"
    label = base if step['conditions'] == [EVERY_CALL] else f"{base} · {step_conditions_text(step['conditions'], step['joins'])}"
    if not step['queue']:
        return 'Tracked' if label == 'Every call' else f'Tracked · {label}'
    return label


def _current_step(chosen: dict[str, Any]) -> dict[str, Any]:
    """The fields of a step saved with a Call Type of the first version (Voice · Cities), with its type and area apart."""
    if chosen.get('call_type') not in LEGACY_CALL_TYPES:
        return chosen
    call_type, area = LEGACY_CALL_TYPES[chosen['call_type']]
    return {**chosen, 'call_type': call_type, 'area': chosen.get('area') or area}


def strategy_steps(strategy: str, configured: dict[str, Any] | None = None,
                   operators: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    """The steps of the two lists of a strategy, in the order of their rows: key, list, number, Priority, NR Mode, call
    type, area, condition, queue and operators, as the admins chose them in ``configured`` (the steps of that strategy in the
    settings), else by default (Focused Operators), with their label, the value of the Prioritization Rule field and what
    they take."""
    configured = configured if isinstance(configured, dict) else {}
    steps = []
    for list_name, rows in _default_rows(strategy).items():
        # The default steps, then those the admins added (keys campaign-s1, final-s2...), at the end of the list.
        keyed = [(step_id(list_name, index, len(rows)), index, row) for index, row in enumerate(rows, start=1)]
        added = sorted((key for key in configured if ADDED_STEP.match(key) and key.startswith(f'{list_name}-')),
                       key=lambda key: int(key.rsplit('-s', 1)[1]))
        keyed += [(key, len(rows) + offset, NEW_STEP) for offset, key in enumerate(added, start=1)]
        for key, index, (priority, nr_mode, call_type, area, conditions, queue, *joins) in keyed:
            chosen = _current_step(configured[key]) if isinstance(configured.get(key), dict) else {}
            if chosen.get('deleted'):
                continue
            step = {'id': key, 'list': list_name, 'number': index, 'priority': priority, 'nr_mode': nr_mode, 'call_type': call_type,
                    'area': area, 'conditions': list(conditions), 'joins': joins_of(list(conditions), list(joins[0]) if joins else None),
                    'queue': queue, 'operators': list((operators or {}).get(nr_mode) or [FOCUSED_OPERATORS])}
            step['default'] = {name: step[name] for name in ('number', 'priority', 'nr_mode', 'call_type', 'area', 'conditions', 'joins',
                                                             'queue')}
            step['added'] = bool(ADDED_STEP.match(key))
            for name, allowed in (('priority', STRATEGY_PRIORITY_NAMES), ('nr_mode', STEP_NR_MODES), ('call_type', CALL_TYPES),
                                  ('area', STEP_AREAS), ('queue', STEP_QUEUES)):
                if chosen.get(name) in allowed:
                    step[name] = chosen[name]
            if isinstance(chosen.get('conditions'), list):
                cleaned = clean_conditions(chosen['conditions'], conditions_of(list_name), chosen.get('joins'))
                if cleaned:
                    step['conditions'], step['joins'] = cleaned
            if isinstance(chosen.get('number'), int) and 1 <= chosen['number'] <= MAX_STEP_NUMBER:
                step['number'] = chosen['number']
            if isinstance(chosen.get('operators'), list):
                step['operators'] = list(chosen['operators'])
            step['label'] = step_label(step)
            step['rule'] = _step_rule(list_name, step['number'], step['label'])
            mode = '' if step['nr_mode'] == 'any' else f"{step['nr_mode']} "
            if not step['queue'] and (step['nr_mode'], step['call_type'], step['area'], step['conditions']) == (
                    'any', 'any', 'any', [EVERY_CALL]):
                step['takes'] = 'The calls no step takes: the other data failures, the Ping tests and the Excluded Calls'
            else:
                step['takes'] = (f"{mode}{CALL_TYPE_TAKES[step['call_type']]}{AREA_TAKES[step['area']]}: "
                                 + _expression(step['conditions'], step['joins'], CONDITION_TAKES, JOIN_WORDS)
                                 + ('' if step['queue'] else ', only tracked'))
            steps.append(step)
    # A default step that a list saved before it was a default does not have (added to the defaults later) is left out when
    # the list already has the same step under another key, so that it never shows twice.
    def fields(step: dict[str, Any]) -> tuple[Any, ...]:
        return (step['list'], step['priority'], step['nr_mode'], step['call_type'], step['area'], tuple(step['conditions']),
                tuple(step['joins']), step['queue'])
    saved = {fields(step) for step in steps if step['id'] in configured}
    return [step for step in steps if step['id'] in configured or not configured or fields(step) not in saved]


STEP_FIELD_LABELS = {'priority': 'Priority', 'number': 'Step', 'nr_mode': 'NR Mode', 'call_type': 'Call Type', 'area': 'Area',
                     'conditions': 'Condition', 'operators': 'Operators', 'queue': 'Queue'}


def step_field_value(step: dict[str, Any], key: str) -> Any:
    """A field of a step as compared to tell a change: the Condition with the operators between its conditions."""
    return (step['conditions'], step['joins']) if key == 'conditions' else step[key]


def step_field_text(step: dict[str, Any], key: str) -> str:
    """A field of a step in words, as the dialog shows it."""
    value = step[key]
    return {'nr_mode': lambda: STEP_NR_MODES[value], 'call_type': lambda: CALL_TYPES[value], 'area': lambda: STEP_AREAS[value],
            'conditions': lambda: step_conditions_text(value, step['joins']), 'operators': lambda: operators_text(value),
            'queue': lambda: STEP_QUEUES[value]}.get(key, lambda: str(value))()


STEP_FIELDS = ('number', 'priority', 'nr_mode', 'call_type', 'area', 'conditions', 'joins', 'queue', 'operators')


def default_steps(operators: dict[str, list[str]] | None = None) -> dict[str, dict[str, dict[str, Any]]]:
    """Every field of every step of the strategies of the application by default (the operators by NR Mode from
    ``operators``, else Focused Operators)."""
    return {strategy: {step['id']: {name: step[name] for name in STEP_FIELDS} for step in strategy_steps(strategy, None, operators)}
            for strategy in STRATEGIES}


def _valid_step(step: dict[str, Any], chosen: dict[str, Any], list_name: str, strict: bool, label: str) -> dict[str, Any]:
    """The fields of a step from those chosen, valid (the given ``step`` keeps the others); ``strict`` refuses an invalid
    value."""
    step = dict(step)
    if 'priority' in chosen and str(chosen['priority'] or '').strip().upper() in STRATEGY_PRIORITY_NAMES:
        chosen = {**chosen, 'priority': str(chosen['priority']).strip().upper()}
    for name, allowed, message in (
            ('priority', STRATEGY_PRIORITY_NAMES, 'The priority of a step goes from P1 to P8'),
            ('nr_mode', STEP_NR_MODES, 'Choose the NR Mode of each step'),
            ('call_type', CALL_TYPES, 'Choose the Call Type of each step'),
            ('area', STEP_AREAS, 'Choose the Area of each step'),
            ('queue', STEP_QUEUES, 'Choose the queue of each step')):
        if name not in chosen or chosen[name] is None:
            continue
        if chosen[name] in allowed:
            step[name] = chosen[name]
        elif strict:
            raise ValueError(f'{message} ({label}).')
    if isinstance(chosen.get('conditions'), list):
        cleaned = clean_conditions(chosen['conditions'], conditions_of(list_name), chosen.get('joins'))
        if cleaned is not None:
            step['conditions'], step['joins'] = cleaned
        elif strict:
            raise ValueError(f'Choose the conditions of each step, joined by AND or OR ({label}).')
    if 'number' in chosen:
        try:
            number = int(chosen['number'])
        except (TypeError, ValueError):
            number = 0
        if 1 <= number <= MAX_STEP_NUMBER:
            step['number'] = number
        elif strict:
            raise ValueError(f'The step of a row goes from 1 to {MAX_STEP_NUMBER} ({label}).')
    if isinstance(chosen.get('operators'), list):
        values = _values(chosen['operators'])
        # Focused Operators stands alone: the other operators chosen with it are left out.
        step['operators'] = [FOCUSED_OPERATORS] if FOCUSED_OPERATORS in values else values
    return step


def normalize_steps(value: Any, strict: bool = False, operators: dict[str, list[str]] | None = None,
                    strategies: dict[str, str] | None = None) -> dict[str, dict[str, dict[str, Any]]]:
    """Every field of every step of the strategies (those of the application and those of the admins, with their labels in
    ``strategies``): its number (1 to 20), Priority (P1 to P8), NR Mode, call type, area, condition (of its list),
    queue and operators (operator names, or Focused Operators alone). A default step the admins deleted stays as deleted;
    the steps they added (campaign-s1, final-s2...) follow, at most MAX_LIST_STEPS per list. ``strict`` refuses an invalid
    value instead of keeping the default one."""
    value = value if isinstance(value, dict) else {}
    strategies = strategies or dict(STRATEGIES)
    steps: dict[str, dict[str, dict[str, Any]]] = {}
    for strategy, label in strategies.items():
        given = value.get(strategy) if isinstance(value.get(strategy), dict) else {}
        # A list saved exactly as its former defaults takes the current ones.
        for list_name in (CAMPAIGN_LIST, FINAL_LIST):
            if _saved_as_former(given, strategy, list_name):
                given = {key: step for key, step in given.items() if not str(key).startswith(f'{list_name}-')}
        defaults = {step['id']: {name: step[name] for name in STEP_FIELDS} for step in strategy_steps(strategy, None, operators)}
        result: dict[str, dict[str, Any]] = {}
        for key, step in defaults.items():
            chosen = _current_step(given[key]) if isinstance(given.get(key), dict) else {}
            result[key] = {'deleted': True} if chosen.get('deleted') else _valid_step(step, chosen, key.split('-')[0], strict, label)
        base = dict(zip(('priority', 'nr_mode', 'call_type', 'area', 'conditions', 'queue'), NEW_STEP))
        base.update(number=1, conditions=[EVERY_CALL], joins=[], operators=list((operators or {}).get('any') or [FOCUSED_OPERATORS]))
        for key, chosen in given.items():
            if key in defaults or not ADDED_STEP.match(str(key)) or not isinstance(chosen, dict) or chosen.get('deleted'):
                continue
            result[key] = _valid_step(base, _current_step(chosen), key.split('-')[0], strict, label)
        # A step added to the defaults after a list was saved (its key is not in the saved list) is kept as deleted when the
        # list already has the same step under another key, so that it does not come back with every load and Save.
        def fields(key: str) -> tuple[Any, ...]:
            step = result[key]
            return (step['priority'], step['nr_mode'], step['call_type'], step['area'], tuple(step['conditions']), tuple(step['joins']),
                    step['queue'])
        for list_name in (CAMPAIGN_LIST, FINAL_LIST):
            own = [key for key in result if key.startswith(f'{list_name}-') and key in given and not result[key].get('deleted')]
            if not own:
                continue
            saved = {fields(key) for key in own}
            for key in defaults:
                if key.startswith(f'{list_name}-') and key not in given and not result[key].get('deleted') and fields(key) in saved:
                    result[key] = {'deleted': True}
        for list_name in (CAMPAIGN_LIST, FINAL_LIST):
            live = [key for key, step in result.items() if key.startswith(f'{list_name}-') and not step.get('deleted')]
            if len(live) > MAX_LIST_STEPS:
                if strict:
                    raise ValueError(f'A list has at most {MAX_LIST_STEPS} steps ({label}).')
                for key in live[MAX_LIST_STEPS:]:
                    result.pop(key)
        steps[strategy] = result
    return steps


def normalize_strategy_names(value: Any, strict: bool = False) -> dict[str, str]:
    """The names the admins gave the strategies of the application, those that differ from the default one, each strategy
    with a name of its own."""
    items = value if isinstance(value, dict) else {}
    chosen = {key: re.sub(r'\s+', ' ', str(items.get(key) or '')).strip()[:60] or default for key, default in STRATEGIES.items()}
    while True:
        seen: dict[str, str] = {}
        clash = next((key for key, name in chosen.items() if seen.setdefault(name.casefold(), key) != key), None)
        if clash is None:
            break
        if strict:
            raise ValueError(f'Give every strategy a name of its own ({chosen[clash]}).')
        # Of two strategies with one name, the renamed one takes its default name back.
        renamed = clash if chosen[clash] != STRATEGIES[clash] else seen[chosen[clash].casefold()]
        chosen[renamed] = STRATEGIES[renamed]
    return {key: name for key, name in chosen.items() if name != STRATEGIES[key]}


def normalize_strategies(value: Any, strict: bool = False, reserved: Iterable[str] = STRATEGIES.values()) -> list[dict[str, str]]:
    """The strategies the admins created: key (strategy-...) and name, once each and none with a name of ``reserved`` (the
    names of the strategies of the application), at most MAX_STRATEGIES."""
    items = value if isinstance(value, list) else []
    names = {label.casefold() for label in reserved}
    strategies: list[dict[str, str]] = []
    for item in items:
        key = str((item or {}).get('key') or '') if isinstance(item, dict) else ''
        name = re.sub(r'\s+', ' ', str((item or {}).get('name') or '') if isinstance(item, dict) else '').strip()[:60]
        if not USER_STRATEGY.match(key) or any(strategy['key'] == key for strategy in strategies):
            continue
        if not name or name.casefold() in names:
            if strict:
                raise ValueError(f'Give every strategy a name of its own ({name or "no name"}).')
            continue
        names.add(name.casefold())
        strategies.append({'key': key, 'name': name})
    if len(strategies) > MAX_STRATEGIES:
        if strict:
            raise ValueError(f'At most {MAX_STRATEGIES} strategies of your own.')
        strategies = strategies[:MAX_STRATEGIES]
    return strategies


def strategy_labels(settings: dict[str, Any]) -> dict[str, str]:
    """The name of every strategy: the three of the application (as the admins renamed them), then those of the admins."""
    return {**STRATEGIES, **(settings.get('strategy_names') or {}), **{item['key']: item['name'] for item in settings.get('strategies') or []}}


def call_kind(service: Any, test_name: Any = '', session_type: Any = '') -> str:
    """Voice, WhatsApp, Data or Ping: Speech samples are Voice calls."""
    text = f'{test_name or ""} {session_type or ""}'.casefold()
    if str(service or '').casefold() == 'data':
        return PING if 'ping' in text else DATA
    return WHATSAPP if 'whatsapp' in text else VOICE


def call_area(environment: Any) -> str:
    """Connecting Roads (roads and highways) or Cities, from the environment of the call."""
    text = str(environment or '').casefold()
    return 'roads' if 'road' in text or 'highway' in text else 'city'


def type_matches(step: dict[str, Any], call: dict[str, Any]) -> bool:
    """Whether a call is of the Call Type (Any takes the Ping tests too) and the area of a step."""
    return step['call_type'] in {'any', call['kind']} and step['area'] in {'any', call.get('area')}


def _joined(values: list[bool], joins: list[str]) -> bool:
    """Values joined by and / or, AND first: true when every value of one of the runs between the ORs is."""
    held, run = False, values[0]
    for join, value in zip(joins, values[1:]):
        if join == 'and':
            run = run and value
        else:
            held, run = held or run, value
    return held or run


def condition_holds(conditions: list[str], call: dict[str, Any], joins: Any = None) -> bool:
    """Whether a call meets the conditions of a step joined by their operators (or when not given), AND first, inside
    each group (in parentheses) and between the groups (Every call: every call). A failure is consecutive when another
    failure of its drive started within the Time window (unknown without a date or a drive)."""
    if not conditions:
        return False
    level = call.get('level')
    high, medium = level == IMPACT_HIGH, level == nq_catalog.IMPACT_MEDIUM
    result = str(call.get('result') or '').casefold()
    met = {EVERY_CALL: True, 'consecutive': call.get('consecutive') == 'Yes', 'cluster': (call.get('cluster_size') or 0) >= 2,
           'drop': 'drop' in result or 'cutoff' in result, 'setup': result == 'failed',
           'high': high, 'medium': medium, 'low': not (high or medium), 'repeated': bool(call.get('repeated'))}
    groups, between = condition_groups(conditions, joins)
    return _joined([_joined([met.get(key, False) for key in keys], inner) for keys, inner in groups], between)


def strategy_decision(strategy: str, call: dict[str, Any], steps: list[dict[str, Any]] | None = None,
                      takes: Callable[[list[str], str], bool] | None = None,
                      final_list: bool = True) -> tuple[str, str, str, str, int | None, str]:
    """(prioritization, Prioritization Rule, Priority, queue, step, list) of a call with a strategy whose ``steps`` (of
    ``strategy_steps``, the defaults when not given) have their fields; ``takes(operators, operator)`` tells whether the
    operators of a step take the operator of the call (every operator when not given). The call gives ``operator``,
    ``nr_mode`` (of its campaign), ``kind``, ``area``, ``excluded``, ``final`` (its campaign has its Final CDR scored),
    ``level`` (by its Expected Gain, see ``expected_levels``), ``repeated``, ``cluster_size``, ``consecutive`` (Yes, No or ''
    when unknown) and ``result`` (Failed, Dropped, Cutoff).

    A call out of scope (``scope``, its reason) is out of the queues. A call takes list 2 once the Final CDR of its campaign
    is scored when the strategy applies it (``final_list``), else list 1. The steps of its list are tried by Priority and
    step number. A call of an SA campaign takes the steps of SA (or Any)
    whose Call Type, Area and operators take it; when none takes its operator (an operator without SA, such as Three), those of
    NSA. The first of them whose condition the call meets decides; a call none decides, a Ping test or an Excluded Call is
    tracked by the first tracked step (without queue) that takes it, and is out of the queues otherwise."""
    if call.get('scope'):
        return NO_RULE, call['scope'], '', '', None, ''
    steps = steps or strategy_steps(strategy)
    takes = takes or (lambda operators, operator: True)
    operator = str(call.get('operator') or '')
    list_name = FINAL_LIST if call['final'] and final_list else CAMPAIGN_LIST
    rank = {name: index for index, name in enumerate(STRATEGY_PRIORITY_NAMES)}
    ordered = sorted((step for step in steps if step['list'] == list_name),
                     key=lambda step: (rank.get(step['priority'], len(rank)), step['number']))
    modes = ['SA', 'NSA'] if str(call.get('nr_mode') or '').upper() == 'SA' else ['NSA']
    if not (call['excluded'] or call['kind'] == PING):
        for mode in modes:
            candidates = [step for step in ordered if step['queue'] and step['nr_mode'] in {mode, 'any'}
                          and type_matches(step, call) and takes(step['operators'], operator)]
            if not candidates:
                continue
            for step in candidates:
                if condition_holds(step['conditions'], call, step['joins']):
                    return PRIORITIZED, step['rule'], step['priority'], step['queue'], step['number'], list_name
            modes = [mode]
            break
    for step in ordered:
        if (not step['queue'] and (step['nr_mode'] == 'any' or step['nr_mode'] in modes) and type_matches(step, call)
                and takes(step['operators'], operator) and condition_holds(step['conditions'], call, step['joins'])):
            return TRACK_ONLY, step['rule'], step['priority'], '', step['number'], list_name
    return NO_RULE, '', '', '', None, ''


# The state of a call waiting in a queue (ticket #122): nobody has it yet, a team has it, or an analyst has it.
QUEUE_UNASSIGNED, QUEUE_TEAM, QUEUE_ANALYST = 'unassigned', 'team', 'analyst'


def queue_state(row: Any) -> str:
    """Who has a call of a queue: its analyst, else its team, else nobody."""
    return QUEUE_ANALYST if row['analyst'] else QUEUE_TEAM if row['team'] else QUEUE_UNASSIGNED


# The views of the queues: every waiting call, those nobody has (no team, no analyst), those waiting for an analyst of
# the teams of the user (their team, or the team of their queue when they have none) and those of the user.
VIEW_ALL, VIEW_UNASSIGNED, VIEW_TEAM, VIEW_MINE = 'all', 'unassigned', 'team', 'mine'
QUEUE_VIEWS = (VIEW_ALL, VIEW_UNASSIGNED, VIEW_TEAM, VIEW_MINE)


def queue_team(row: Any, queue_teams: dict[str, str]) -> str:
    """The team a waiting call goes to: its own, else the team of its queue."""
    queue = str(row['queue'] or '') if 'queue' in row.keys() else ''
    return str(row['team'] or '') or queue_teams.get(queue, '')


def in_view(view: str, row: Any, username: str, user_teams: set[str], queue_teams: dict[str, str]) -> bool:
    if view == VIEW_UNASSIGNED:
        return not row['analyst'] and not row['team']
    if view == VIEW_TEAM:
        return not row['analyst'] and queue_team(row, queue_teams).casefold() in user_teams
    if view == VIEW_MINE:
        return str(row['analyst'] or '').casefold() == username.casefold()
    return True


def queue_context(repository: Any, username: str, settings: dict[str, Any] | None = None) -> tuple[dict[str, str], set[str]]:
    """The team of each queue (only teams that still exist, by their current name) and the teams of the user."""
    from src.modules.nq import non_qualified_calls as nq
    teams = nq.list_options(repository)['teams']
    names = {item['name'].casefold(): item['name'] for item in teams}
    settings = settings or load_settings(repository)
    queue_teams = {name: names[team.casefold()] for name, team in settings['queue_teams'].items() if team.casefold() in names}
    user_teams = {item['name'].casefold() for item in teams
                  if username.casefold() in {str(member).casefold() for member in item.get('members') or []}}
    return queue_teams, user_teams


def take_calls(repository: Any, call_keys: list[str], username: str, users: set[str], team: str | None = None) -> dict[str, Any]:
    """The user becomes the analyst of the waiting calls nobody has taken (ticket #122), and the calls take the team of
    the analyst (ticket #123): ``team``, one of the teams the user is a member of (chosen when they are several), else
    their only team; a user of no team leaves each call its team. A call another analyst took first (even a moment
    before) is left as it is and reported with its analyst."""
    from src.modules.nq import non_qualified_calls as nq
    teams = nq.list_options(repository)['teams']
    own = [item['name'] for item in teams if username.casefold() in {str(member).casefold() for member in item.get('members') or []}]
    if team:
        chosen = next((name for name in own if name.casefold() == str(team).casefold()), None)
        if chosen is None:
            raise ValueError(f'You are not a member of the team {team}.')
        team = chosen
    else:
        team = own[0] if len(own) == 1 else None
        if len(own) > 1:
            raise ValueError('Choose which of your teams takes the calls.')
    default = nq.untracked_status(repository)
    taken: list[str] = []
    skipped: list[dict[str, str]] = []

    def current(key: str) -> Any:
        with repository.connection() as connection:
            return nq._call_row(connection, key, default, repository)

    for key in dict.fromkeys(str(key) for key in call_keys if str(key)):
        row = current(key)
        if row is None:
            skipped.append({'call_key': key, 'join_id': '', 'reason': 'The call is no longer available.'})
            continue
        analyst = str(row['analyst'] or '')
        if analyst.casefold() == username.casefold():
            taken.append(key)
            continue
        if analyst:
            skipped.append({'call_key': key, 'join_id': str(row['join_id'] or ''), 'reason': f'Already taken by {analyst}.'})
            continue
        changes = {'analyst': username, **({'team': team} if team else {})}
        try:
            nq.update_tracking(repository, [key], changes, username, users, expected_version=int(row['version']))
        except nq.TrackingConflict:
            again = current(key)
            skipped.append({'call_key': key, 'join_id': str(row['join_id'] or ''),
                            'reason': f"Already taken by {again['analyst']}." if again is not None and again['analyst']
                            else 'Somebody changed the call meanwhile: try again.'})
            continue
        except ValueError as exc:
            skipped.append({'call_key': key, 'join_id': str(row['join_id'] or ''), 'reason': str(exc)})
            continue
        taken.append(key)
    return {'taken': taken, 'skipped': skipped, 'team': team or ''}


def assign_calls(repository: Any, call_keys: list[str], changes: dict[str, Any], username: str, users: set[str]) -> dict[str, Any]:
    """Give the calls a team and / or an analyst (admins, ticket #122): each call on its own, so one the rules of its
    team refuse does not stop the others; an empty value takes the team or analyst away."""
    from src.modules.nq import non_qualified_calls as nq
    chosen = {key: str(value or '').strip() for key, value in (changes or {}).items() if key in ('team', 'analyst')}
    if not chosen:
        raise ValueError('Choose a team or an analyst.')
    changed: list[str] = []
    skipped: list[dict[str, str]] = []
    for key in dict.fromkeys(str(key) for key in call_keys if str(key)):
        try:
            changed += nq.update_tracking(repository, [key], dict(chosen), username, users)
        except (LookupError, ValueError) as exc:
            skipped.append({'call_key': key, 'reason': str(exc)})
    return {'changed': changed, 'skipped': skipped, 'changes': chosen}


def order_queue(rows: list[dict[str, Any]], priorities: list[str]) -> list[dict[str, Any]]:
    """The calls of a queue in the order the analysts take them: Priority, the newest campaign first, the step of its
    list, the highest Expected Gain first, then the oldest call (``priority`` of each row is its Priority)."""
    from src.modules.cdr.column_names import campaign_sort_key

    rank = {name.casefold(): index for index, name in enumerate(priorities)}
    ordered = sorted(rows, key=lambda row: str(row.get('start_time') or ''))
    ordered.sort(key=lambda row: -float(row['expected_points']) if row.get('expected_points') is not None else math.inf)
    ordered.sort(key=lambda row: row.get('queue_step') or 0)
    # (The key of each campaign once: a queue has thousands of calls of a few campaigns.)
    keys: dict[str, Any] = {}
    for row in rows:
        campaign = str(row.get('campaign') or '')
        if campaign not in keys:
            keys[campaign] = campaign_sort_key(campaign)
    ordered.sort(key=lambda row: keys[str(row.get('campaign') or '')], reverse=True)
    ordered.sort(key=lambda row: rank.get(str(row.get('priority') or '').casefold(), len(rank)))
    return ordered


# ---------------------------------------------------------------------------
# Scoring impact
# ---------------------------------------------------------------------------
def impact_levels(points: dict[str, float], high_share: float, medium_share: float) -> dict[str, str]:
    """High, Medium or Low for the calls of one campaign, operator and service: a Pareto of their points (calls with the
    same points share their level); No impact for the calls that lose no points."""
    total = sum(value for value in points.values() if value > 0)
    levels: dict[str, str] = {}
    before = 0.0
    by_value: dict[float, list[str]] = {}
    for key, value in points.items():
        by_value.setdefault(round(value, 6), []).append(key)
    for value in sorted(by_value, reverse=True):
        keys = by_value[value]
        if value <= 0 or total <= 0:
            level = nq_catalog.IMPACT_NONE
        else:
            share = before / total * 100
            level = IMPACT_HIGH if share < high_share else nq_catalog.IMPACT_MEDIUM if share < medium_share else nq_catalog.IMPACT_LOW
        levels.update({key: level for key in keys})
        before += max(0.0, value) * len(keys)
    return levels


def level_group(row: Any, out_of_scope: Callable[[Any], bool] | None = None) -> tuple[str, str, str, bool]:
    """The calls whose points the level of a call compares it with: those of its campaign, operator and service, the calls
    within the scope of the team apart from those out of it (which never change the levels of the calls in scope)."""
    return (str(row['campaign_key'] or ''), str(row['operator'] or '').casefold(), str(row['service'] or ''),
            bool(out_of_scope(row)) if out_of_scope else False)


def scope_test(repository: Any, settings: dict[str, Any]) -> Callable[[Any], bool]:
    """Whether a call (its region, NR Mode and operator) is out of scope, to keep it apart in the levels."""
    reason = scope_of(repository, settings)
    return lambda row: bool(reason(row['region'], row['nr_mode'], row['operator'])[0])


def scored_levels(rows: Iterable[dict[str, Any]], high_share: float, medium_share: float,
                  out_of_scope: Callable[[Any], bool] | None = None) -> dict[str, str]:
    """The Scoring Impact level of every scored call of ``rows`` (call_key, campaign_key, operator, service, region, nr_mode,
    impact_state and impact_points, as stored): ``impact_levels`` within its ``level_group``. It needs no new calculation
    of the scoring, so a change of the High or Medium share or of the scope applies at once."""
    pareto: dict[tuple[str, str, str, bool], dict[str, float]] = {}
    for row in rows:
        if row['impact_state'] == SCORED and row['impact_points'] is not None:
            pareto.setdefault(level_group(row, out_of_scope), {})[row['call_key']] = float(row['impact_points'])
    levels: dict[str, str] = {}
    for points in pareto.values():
        levels.update(impact_levels(points, high_share, medium_share))
    return levels


def refresh_levels(repository: Any, settings: dict[str, Any]) -> int:
    """Write the Scoring Impact levels of ``scored_levels`` (the High and Medium shares of ``settings``) into the calculated
    calls (how many changed)."""
    from src.modules.nq import non_qualified_calls as nq

    with repository.connection() as connection:
        rows = [dict(row) for row in connection.execute(
            f'SELECT p.call_key, p.campaign_key, p.impact_state, p.impact_points, p.impact_level, l.operator, l.service, '
            f'l.region, l.nr_mode FROM {PRIORITY_TABLE} p JOIN {nq.NQ_CALL_LATEST_TABLE} l ON l.call_key = p.call_key')]
        levels = scored_levels(rows, settings['high_share'], settings['medium_share'], scope_test(repository, settings))
        changes = [(levels[row['call_key']], row['call_key']) for row in rows
                   if row['call_key'] in levels and levels[row['call_key']] != row['impact_level']]
        connection.executemany(f'UPDATE {PRIORITY_TABLE} SET impact_level = ? WHERE call_key = ?', changes)
    return len(changes)


def bad_tests(metric: dict[str, Any], value: float, count: int) -> int:
    """How many tests of a ratio KPI miss it, from its value and the tests it counts: those that fail its condition when
    higher is better (call success), those that meet it when lower is better (POLQA below 1.6)."""
    formula = str(metric['calculation']['formula'])
    scale = 100.0 if formula.startswith('100 * ') else 1.0
    share = max(0.0, min(1.0, float(value) / scale))
    missed = count * (1 - share) if metric['direction'] == 'higher_is_better' else count * share
    return int(round(missed))


def _text(value: Any) -> str:
    return '' if value is None or (isinstance(value, float) and math.isnan(value)) else str(value).strip()


def _rows_of_ids(repository: Any, dataset_id: int, columns: list[str], row_ids: list[int]) -> list[tuple[Any, ...]]:
    """The row ID and ``columns`` of the rows ``row_ids`` of a CDR, as SQLite gives them for each 500 of them (each one once,
    in row ID order): from the columnar copy of the CDR when it is up to date (see cdr_store), else from its table."""
    from src.modules.cdr import cdr_store

    copy = cdr_store.fresh_rows_by_rowid(repository.db_path, dataset_id, columns, row_ids)
    rows: list[tuple[Any, ...]] = []
    if copy is not None:
        for start in range(0, len(row_ids), 500):
            rows.extend((row_id, *copy[row_id]) for row_id in sorted({int(item) for item in row_ids[start:start + 500]})
                        if row_id in copy)
        return rows
    table = repository.dataset_rows_table_name(dataset_id)
    selected = ', '.join(['rowid', *('"' + column.replace('"', '""') + '"' for column in columns)])
    with repository.connection() as connection:
        for start in range(0, len(row_ids), 500):
            chunk = row_ids[start:start + 500]
            rows.extend(tuple(row) for row in connection.execute(
                f'SELECT {selected} FROM "{table}" WHERE rowid IN ({", ".join("?" for _ in chunk)})', chunk))
    return rows


def _nq_frame(repository: Any, dataset_id: int, kind: str, row_ids: list[int]):
    """The rows of some Non-Qualified Calls of a CDR with the scoring columns of its type under their canonical names
    (``__row`` is the row ID of the CDR)."""
    import pandas as pd

    from src.modules.cdr.column_names import resolve_column_name
    from src.modules.scoring.scoring import required_input_columns

    available = repository.list_dataset_row_columns(dataset_id)
    fields = required_input_columns(kind)
    resolved = {field: resolve_column_name(available, field) for field in fields}
    selected = list(dict.fromkeys(column for column in resolved.values() if column))
    rows = _rows_of_ids(repository, dataset_id, selected, row_ids)
    source = pd.DataFrame([tuple(row) for row in rows], columns=['__row', *selected])
    frame = pd.DataFrame({'__row': source['__row']} if len(source) else {'__row': []})
    for field in fields:
        column = resolved[field]
        frame[field] = source[column] if column is not None else pd.Series(float('nan'), index=source.index)
    for field in ('Operator', 'Campaign', 'G_Level_1', 'G_Level_2'):
        frame[field] = frame[field].map(_text) if field in frame else ''
    return frame


def _environments(frame, configuration: dict[str, Any]) -> list[str | None]:
    """The environment of each row, as the scoring matches it (the last one whose selectors it meets)."""
    environments = configuration['scope']['environments']
    found = []
    for level_1, level_2 in zip(frame['G_Level_1'], frame['G_Level_2']):
        matched = [name for name, context in environments.items()
                   if level_1 == context['source_filters']['G_Level_1']
                   and ('G_Level_2' not in context['source_filters'] or level_2 == context['source_filters']['G_Level_2'])]
        found.append(matched[-1] if matched else None)
    return found


def _losses(result: dict[str, Any], configuration: dict[str, Any], campaign: str) -> dict[tuple[str, str, str], dict[str, Any]]:
    """For every operator, environment and KPI that counts tests of a campaign: the points it loses and the points each
    test that misses it holds."""
    from src.modules.cdr.cdr_auto_selection import campaign_identity
    from src.modules.scoring.scoring_points_loss import counts_tests

    identity = campaign_identity(campaign)
    metrics = {metric['code']: metric for metric in configuration['metrics']}
    losses = {}
    for row in result.get('scoring') or []:
        metric = metrics.get(row.get('kpi_code'))
        if metric is None or not counts_tests(metric) or campaign_identity(row.get('campaign')) != identity:
            continue
        if row.get('value') is None or row.get('weighted_points') is None or row.get('max_points') is None:
            continue
        lost = max(0.0, float(row['max_points']) - float(row['weighted_points']))
        missed = bad_tests(metric, row['value'], int(row.get('sample_count') or 0))
        if lost <= 0 or missed <= 0:
            continue
        losses[(str(row['operator'] or '').casefold(), str(row['environment']), metric['code'])] = {
            'lost': lost, 'tests': missed, 'each': lost / missed, 'kpi': str(row.get('kpi') or metric['kpi']),
            'category': str(row.get('category') or metric.get('category') or '')}
    return losses


def campaign_losses(repository: Any, nr_mode: str, campaign: str, profiles: dict[str, Any] | None,
                    operator_mappings: dict[str, str]) -> dict[str, Any]:
    """The scoring of one campaign and NR Mode: its state and, once scored, its methodology, configuration and the points
    each test that misses a KPI holds (see ``_losses``)."""
    from src.modules.cdr.cdr_auto_selection import resolve_cdr_ids
    from src.modules.scoring.scoring_config import validate_scoring_configuration
    from src.modules.scoring.scoring_history import HistoryUnavailable, calculate_scoring_from_history, history_gap
    from src.modules.scoring.scoring_methodologies import methodology_for

    def outcome(state: str, detail: str, methodology: str = '', configuration: dict[str, Any] | None = None,
                losses: dict[tuple[str, str, str], dict[str, Any]] | None = None) -> dict[str, Any]:
        return {'state': state, 'detail': detail, 'methodology': methodology, 'configuration': configuration,
                'losses': losses or {}, 'calls': {}}

    if not campaign:
        return outcome(NOT_SCORED, 'The calls have no campaign.')
    if not profiles:
        return outcome(NOT_SCORED, 'The workspace has no Scoring & GAP Analysis Methodology.')
    dataset_ids = resolve_cdr_ids(repository, nr_mode, [campaign])
    if not dataset_ids:
        return outcome(NOT_SCORED, 'No CDR of the campaign is in the combined CDR tables.')
    try:
        profile = methodology_for(profiles, campaign)
        configuration = validate_scoring_configuration(profile['configuration'])
    except (StopIteration, KeyError, ValueError) as error:
        return outcome(NOT_SCORED, f'The methodology of the campaign cannot be used: {error}')
    gap = history_gap(repository, dataset_ids, LEVELS, configuration, {})
    if gap:
        return outcome(PENDING, f'Waiting for the Scoring History: {gap}.', profile['name'])
    try:
        result = calculate_scoring_from_history(repository, dataset_ids, LEVELS, configuration=configuration,
                                                operator_mappings=operator_mappings)
    except (HistoryUnavailable, ValueError) as error:
        return outcome(PENDING, f'Waiting for the Scoring History: {error}', profile['name'])
    return outcome(SCORED, '', profile['name'], configuration, _losses(result, configuration, campaign))


def attribute_losses(repository: Any, rows: list[dict[str, Any]], configuration: dict[str, Any],
                     losses: dict[tuple[str, str, str], dict[str, Any]], operator_mappings: dict[str, str],
                     excluded: Callable[[int, str], bool], kinds: dict[int, str]) -> dict[str, dict[str, Any]]:
    """Per call of the Non-Qualified rows (``call_key``, ``dataset_id``, ``source_row_id``, ``join_id``): the points it
    holds of the losses of a scoring (in every KPI that counts tests it misses, in the environment of the call) and those
    KPIs; Excluded when it is in a list of Scoring Excluded Calls."""
    from src.modules.scoring import scoring
    from src.modules.scoring.scoring_points_loss import counts_tests, test_weights

    mappings = {str(alias).strip().casefold(): str(name).strip() for alias, name in (operator_mappings or {}).items()
                if str(alias).strip() and str(name).strip()}
    calls: dict[str, dict[str, Any]] = {}
    by_dataset: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        calls.setdefault(row['call_key'], {'state': SCORED, 'points': 0.0, 'kpis': {}})
        if excluded(int(row['dataset_id']), row['join_id']):
            calls[row['call_key']]['state'] = EXCLUDED
            continue
        by_dataset.setdefault(int(row['dataset_id']), []).append(row)
    for dataset_id, items in by_dataset.items():
        kind = kinds.get(dataset_id, '')
        metrics = [metric for metric in configuration['metrics'] if metric['source_kind'] == kind and counts_tests(metric)]
        if not metrics:
            continue
        frame = _nq_frame(repository, dataset_id, kind, [int(item['source_row_id']) for item in items])
        if frame.empty:
            continue
        keys = {int(item['source_row_id']): item['call_key'] for item in items}
        environments = _environments(frame, configuration)
        operators = [mappings.get(name.casefold(), name).casefold() for name in frame['Operator']]
        for metric in metrics:
            try:
                weights = test_weights(frame, metric, {}, scoring._condition, scoring._filter)
            except (KeyError, ValueError, TypeError):
                continue
            for position in [index for index, weight in enumerate(weights.tolist()) if weight > 0]:
                loss = losses.get((operators[position], str(environments[position]), metric['code']))
                key = keys.get(int(frame['__row'].iat[position]))
                if loss is None or key is None or calls[key]['state'] == EXCLUDED:
                    continue
                entry = calls[key]['kpis'].setdefault((metric['code'], str(environments[position])), {
                    'code': metric['code'], 'kpi': loss['kpi'], 'category': loss['category'],
                    'environment': str(environments[position]), 'points': 0.0})
                entry['points'] += loss['each']
                calls[key]['points'] += loss['each']
    for call in calls.values():
        call['kpis'] = sorted(({**item, 'points': round(item['points'], 4)} for item in call['kpis'].values()),
                              key=lambda item: (-item['points'], item['code']))
        call['points'] = round(call['points'], 4)
    return calls


def campaign_impact(repository: Any, nr_mode: str, campaign: str, rows: list[dict[str, Any]], profiles: dict[str, Any] | None,
                    operator_mappings: dict[str, str], excluded: Callable[[int, str], bool], kinds: dict[int, str]) -> dict[str, Any]:
    """The scoring impact of the Non-Qualified rows of one campaign and NR Mode: the state of the campaign (with its
    configuration and losses) and, per call, its points and the KPIs it loses them in."""
    outcome = campaign_losses(repository, nr_mode, campaign, profiles, operator_mappings)
    if outcome['state'] == SCORED:
        outcome['calls'] = attribute_losses(repository, rows, outcome['configuration'], outcome['losses'], operator_mappings,
                                            excluded, kinds)
    return outcome


def kpi_label(item: dict[str, Any]) -> str:
    """A KPI with its category, as KPIs of several categories share a name (CALL SUCCESS RATIO [%] (WHATSAPP CALLS))."""
    return f"{item['kpi']} ({item['category']})" if item.get('category') else str(item['kpi'])


def kpis_text(kpis: list[dict[str, Any]]) -> str:
    """The KPIs a call loses its points in, the most first (CALL SUCCESS RATIO [%] (CLASSIC CALLS) · Drive - City 0.27)."""
    parts = [f"{kpi_label(item)} · {item['environment']} {item['points']:.2f}" for item in kpis[:MAX_KPIS_TEXT]]
    if len(kpis) > MAX_KPIS_TEXT:
        parts.append(f'+{len(kpis) - MAX_KPIS_TEXT} more')
    return '; '.join(parts)


# ---------------------------------------------------------------------------
# Repetition
# ---------------------------------------------------------------------------
def quarter_of(start_time: Any, campaign: Any = '') -> int | None:
    """The quarter of a call (year × 4 + quarter): that of its campaign (UK_Q3_2026 is 2026 Q3, whenever the call ran),
    else, when the campaign does not name it, that of its start time."""
    from src.modules.cdr.column_names import campaign_sort_key

    year, quarter, *_rest = campaign_sort_key(str(campaign or ''))
    if year > 0 and 1 <= quarter <= 4:
        return year * 4 + quarter - 1
    match = re.match(r'\s*(\d{4})-(\d{2})', str(start_time or ''))
    return int(match.group(1)) * 4 + (int(match.group(2)) - 1) // 3 if match and 1 <= int(match.group(2)) <= 12 else None


def spot_of(latitude: Any, longitude: Any, meters: float) -> tuple[str, str] | None:
    """The spot of about ``meters`` around a position: its key and label (the centre of the spot)."""
    try:
        latitude, longitude = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(latitude) and math.isfinite(longitude)) or (latitude == 0 and longitude == 0):
        return None
    step = meters / METERS_PER_DEGREE
    row = round(latitude / step)
    centre = row * step
    step_east = meters / (METERS_PER_DEGREE * max(0.01, math.cos(math.radians(centre))))
    column = round(longitude / step_east)
    return f'spot:{meters:g}:{row}:{column}', f'Spot {centre:.4f}, {column * step_east:.4f}'


def place_of(call: dict[str, Any], node_details: Callable[[dict[str, Any], tuple[str, int]], dict[str, str] | None],
             spot_meters: float) -> tuple[str, str]:
    """Where a call failed, to compare it with the others (key and label): the site of the cell where it ended (the site ID
    and host network of its eNB or gNB, ``node_details``), else the site that served its start, else the eNB or gNB of its
    last cell, else the spot where it started. A site is the same place whichever of the two gives it."""
    from src.modules.nq.non_qualified_calls import serving_node

    node = serving_node(call.get('cell_id'))
    details = node_details(call, node) if node else None
    site, host = ((details['site'], details.get('host')) if details and details.get('site')
                  else (call.get('site_id'), call.get('host_network')))
    site, host = str(site or '').strip(), str(host or '').strip()
    if site:
        return f'site:{host.casefold()}|{site.casefold()}', f'Site {site}' + (f' ({host})' if host else '')
    if node:
        return f'node:{node[0]} {node[1]}', f'{node[0]} {node[1]}'
    spot = spot_of(call.get('latitude'), call.get('longitude'), spot_meters)
    return spot if spot else ('', '')


# A distance between two failures: fixed meters, or the meters of each pair (see ``reach``).
Distance = float | Callable[[dict[str, Any], dict[str, Any]], float]


class Reach:
    """The farthest two failures (``isd_km``, ``environment``) can be from each other to be linked: ``isd_times`` the
    inter-site distance (ISD, see ``call_isds``) of the sites nearest to where they started (the larger one, as a road site
    serves farther than an urban one), else ``road_meters`` when either is on a connecting road and ``city_meters`` in a
    city."""

    def __init__(self, isd_times: float, city_meters: float, road_meters: float) -> None:
        self.isd_times, self.city_meters, self.road_meters = isd_times, city_meters, road_meters

    def __call__(self, first: dict[str, Any], second: dict[str, Any]) -> float:
        isd = max(float(first.get('isd_km') or 0), float(second.get('isd_km') or 0))
        if isd:
            return isd * 1000 * self.isd_times
        return (self.road_meters if 'roads' in {call_area(first.get('environment')), call_area(second.get('environment'))}
                else self.city_meters)


def reach(isd_times: float, city_meters: float, road_meters: float) -> Reach:
    """The distance of two failures by the ISD of their sites or their area (see ``Reach``)."""
    return Reach(isd_times, city_meters, road_meters)


def _limit(meters: Distance, first: dict[str, Any], second: dict[str, Any]) -> float:
    return meters(first, second) if callable(meters) else meters


def _near_pairs(calls: list[dict[str, Any]], meters: Distance) -> Iterator[tuple[int, int]]:
    """The pairs of calls (their indexes, the first lower) that started at most ``meters`` apart (of each pair, see
    ``reach``), found in a grid: each call is compared with the calls of the squares within its own reach (that of the pair
    is never longer than the longer of its two calls)."""
    points: dict[int, tuple[float, float]] = {}
    positions: dict[int, tuple[float, float]] = {}
    for index, call in enumerate(calls):
        try:
            latitude, longitude = float(call.get('latitude')), float(call.get('longitude'))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(latitude) and math.isfinite(longitude)) or (latitude == 0 and longitude == 0):
            continue
        points[index] = (latitude * METERS_PER_DEGREE, longitude * METERS_PER_DEGREE * math.cos(math.radians(latitude)))
        positions[index] = (latitude, longitude)
    own = {index: _limit(meters, calls[index], calls[index]) for index in points}
    reaches = sorted(value for value in own.values() if value > 0)
    if not reaches:
        return
    size = reaches[len(reaches) // 2]
    squares = {index: (math.floor(y / size), math.floor(x / size), max(1, math.ceil(own[index] / size)))
               for index, (y, x) in points.items()}
    if callable(meters) and not isinstance(meters, Reach):
        yield from _near_pairs_each(calls, squares, meters)
    else:
        yield from _near_pairs_together(calls, squares, positions, meters)


def _near_pairs_each(calls: list[dict[str, Any]], squares: dict[int, tuple[int, int, int]], meters: Distance) -> Iterator[tuple[int, int]]:
    """``_near_pairs`` call by call: each with the calls of the squares within its reach (``squares``: the row, column and
    reach in squares of each call)."""
    grid: dict[tuple[int, int], list[int]] = {}
    for index, (row, column, _steps) in squares.items():
        grid.setdefault((row, column), []).append(index)
    found: set[tuple[int, int]] = set()
    for index, (row, column, steps) in squares.items():
        for other_row in range(row - steps, row + steps + 1):
            for other_column in range(column - steps, column + steps + 1):
                for other in grid.get((other_row, other_column), ()):
                    pair = (min(index, other), max(index, other))
                    if other != index and pair not in found and _meters(calls[index], calls[other]) <= _limit(meters, calls[index], calls[other]):
                        found.add(pair)
                        yield pair


# The calls compared at once with those of the rows of squares within their reach.
_PAIR_BLOCK = 512


def _near_pairs_together(calls: list[dict[str, Any]], squares: dict[int, tuple[int, int, int]],
                         positions: dict[int, tuple[float, float]], meters: Distance) -> Iterator[tuple[int, int]]:
    """``_near_pairs`` of a fixed distance or a ``Reach`` with arrays: the calls in the order of their row of squares, a
    block at a time against the calls of the rows within their reach, measured as ``_meters`` and ``_limit`` do (a distance
    within a rounding of the limit is measured again as ``_meters`` does)."""
    import numpy as np

    order = sorted(squares, key=lambda index: squares[index][0])
    indexes = np.asarray(order, dtype=np.int64)
    rows = np.asarray([squares[index][0] for index in order], dtype=np.int64)
    columns = np.asarray([squares[index][1] for index in order], dtype=np.int64)
    steps = np.asarray([squares[index][2] for index in order], dtype=np.int64)
    latitudes = np.asarray([positions[index][0] for index in order], dtype=float)
    longitudes = np.asarray([positions[index][1] for index in order], dtype=float)
    cosines = np.asarray([math.cos(math.radians(positions[index][0])) for index in order], dtype=float)
    if isinstance(meters, Reach):
        isds = np.asarray([float(calls[index].get('isd_km') or 0) for index in order], dtype=float)
        roads = np.asarray([call_area(calls[index].get('environment')) == 'roads' for index in order], dtype=bool)
    found: set[tuple[int, int]] = set()
    for start in range(0, len(order), _PAIR_BLOCK):
        block = slice(start, min(len(order), start + _PAIR_BLOCK))
        widest = int(steps[block].max())
        low = int(np.searchsorted(rows, rows[block].min() - widest, 'left'))
        high = int(np.searchsorted(rows, rows[block].max() + widest, 'right'))
        reach_of = steps[block][:, None]
        inside = ((np.abs(rows[low:high][None, :] - rows[block][:, None]) <= reach_of)
                  & (np.abs(columns[low:high][None, :] - columns[block][:, None]) <= reach_of))
        first, second = np.nonzero(inside)
        first, second = first + start, second + low
        kept = first != second
        first, second = first[kept], second[kept]
        if not len(first):
            continue
        # As _meters measures from the first call of the pair.
        distances = np.hypot((longitudes[second] - longitudes[first]) * METERS_PER_DEGREE * cosines[first],
                             (latitudes[second] - latitudes[first]) * METERS_PER_DEGREE)
        if isinstance(meters, Reach):
            isd = np.maximum(isds[first], isds[second])
            limits = np.where(isd != 0, isd * 1000 * meters.isd_times,
                              np.where(roads[first] | roads[second], meters.road_meters, meters.city_meters))
        else:
            limits = np.full(len(first), float(meters))
        near = distances <= limits
        close = np.flatnonzero(np.abs(distances - limits) <= 1e-9 * np.maximum(np.abs(limits), 1.0))
        for position in close.tolist():
            one, other = int(indexes[first[position]]), int(indexes[second[position]])
            near[position] = _meters(calls[one], calls[other]) <= _limit(meters, calls[one], calls[other])
        for one, other in zip(indexes[first[near]].tolist(), indexes[second[near]].tolist(), strict=True):
            found.add((min(one, other), max(one, other)))
    yield from sorted(found)


def _site_key(call: dict[str, Any]) -> str:
    """The site of the place of a call (or its eNB / gNB), '' when only its spot places it."""
    place = str(call.get('place_key') or '')
    return '' if not place or place.startswith('spot:') else place


def repetitions(calls: list[dict[str, Any]], previous_quarters: int, meters: Distance = CLUSTER_METERS,
                by_mode: bool = True) -> dict[str, tuple[int, int]]:
    """For every call with a place (``place_key``): the Non-Qualified Calls of its operator (and of its NR Mode, ``by_mode``,
    as the rules count them, else of every NR Mode together) that started within ``meters`` (of the pair, see ``reach``)
    of it or at the same site (its place, when a site or an eNB / gNB gives it) in its campaign and the
    ``previous_quarters`` campaigns before it (itself included), and their campaigns. A campaign is that of a quarter (see
    ``quarter_of``; SA and NSA together), and the quarters without a campaign among the calls are skipped. Calls without a
    quarter count in every window near them, and count every call near them."""
    # The campaigns in their order: the quarters of the calls, one after the other.
    ranks = {quarter: rank for rank, quarter in enumerate(sorted({call['quarter'] for call in calls if call.get('quarter') is not None}))}
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for call in calls:
        if call.get('place_key'):
            groups.setdefault((str(call.get('operator') or '').casefold(), str(call.get('nr_mode') or '').upper() if by_mode else ''),
                              []).append(call)
    found: dict[str, tuple[int, int]] = {}
    for members in groups.values():
        near: list[set[int]] = [{index} for index in range(len(members))]
        sites: dict[str, list[int]] = {}
        for index, call in enumerate(members):
            if site := _site_key(call):
                sites.setdefault(site, []).append(index)
        for indexes in sites.values():
            for index in indexes:
                near[index].update(indexes)
        for first, second in _near_pairs(members, meters):
            near[first].add(second)
            near[second].add(first)
        for index, call in enumerate(members):
            rank = ranks.get(call.get('quarter'))
            window = [members[other] for other in near[index]
                      if rank is None or members[other].get('quarter') is None
                      or rank - previous_quarters <= ranks[members[other]['quarter']] <= rank]
            found[call['call_key']] = (len(window), len({item.get('campaign_label') or '' for item in window}))
    return found


def cluster_groups(calls: list[dict[str, Any]], min_calls: int, previous_quarters: int, meters: Distance = CLUSTER_METERS,
                   by_mode: bool = True, prefix: str = 'group:') -> dict[str, tuple[str, int]]:
    """For every call of a cluster: its cluster and how many calls it holds (``min_calls`` at least). The calls of the same
    operator (and NR Mode, ``by_mode``) within ``meters`` of each other (of the pair, see ``reach``), in a campaign and the
    ``previous_quarters`` campaigns before it, are joined the nearest first, then the next nearest, and so on; a join is
    made only while the calls joined still fit in a circle of that radius (the largest of their own), so a cluster never
    chains along a road and two clusters meet at the widest gap between their calls. Calls at the same site join only
    within that distance too."""
    ranks = {quarter: rank for rank, quarter in enumerate(sorted({call['quarter'] for call in calls if call.get('quarter') is not None}))}
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for call in sorted(calls, key=lambda item: (str(item.get('start_time') or '~'), item['call_key'])):
        if call.get('place_key'):
            groups.setdefault((str(call.get('operator') or '').casefold(), str(call.get('nr_mode') or '').upper() if by_mode else ''),
                              []).append(call)
    found: dict[str, tuple[str, int]] = {}
    for members in groups.values():
        rank = [ranks.get(call.get('quarter')) for call in members]

        def counted(call: int, other: int) -> bool:
            """Whether the window of a call (its campaign and those before it) takes the other one."""
            return rank[call] is None or rank[other] is None or rank[call] - previous_quarters <= rank[other] <= rank[call]
        reach_of = [_limit(meters, call, call) for call in members]
        pairs = sorted((_meters(members[first], members[second]), first, second) for first, second in _near_pairs(members, meters)
                       if counted(first, second) or counted(second, first))
        parents = list(range(len(members)))
        joined: dict[int, list[int]] = {index: [index] for index in range(len(members))}
        refused: set[tuple[int, int]] = set()
        for _distance, first, second in pairs:
            one, other = _root(parents, first), _root(parents, second)
            if one == other or (min(one, other), max(one, other)) in refused:
                continue
            together = joined[one] + joined[other]
            if _fits(members, together, max(reach_of[index] for index in together)):
                parents[other] = one
                joined[one] = together
                del joined[other]
            else:
                refused.add((min(one, other), max(one, other)))
        for indexes in joined.values():
            if len(indexes) < max(2, min_calls):
                continue
            indexes.sort()
            key = f"{prefix}{members[indexes[0]]['call_key']}"
            found.update({members[index]['call_key']: (key, len(indexes)) for index in indexes})
    return found


def _fits(members: list[dict[str, Any]], indexes: list[int], radius: float) -> bool:
    """Whether the calls fit in a circle of ``radius`` metres (their smallest enclosing circle, see nq_call_map)."""
    from src.modules.nq.nq_call_map import enclosing_circle

    origin = members[indexes[0]]
    latitude, longitude = float(origin['latitude']), float(origin['longitude'])
    points = [((float(members[index]['longitude']) - longitude) * METERS_PER_DEGREE * math.cos(math.radians(latitude)),
               (float(members[index]['latitude']) - latitude) * METERS_PER_DEGREE) for index in indexes]
    return enclosing_circle(points)[2] <= radius


# ---------------------------------------------------------------------------
# Data clusters, consecutive failures, Final CDRs and the Expected Gain
# ---------------------------------------------------------------------------
def _moment(value: Any) -> Any:
    from datetime import datetime

    text = str(value or '').strip().replace('T', ' ')[:19]
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _meters(first: dict[str, Any], second: dict[str, Any]) -> float:
    try:
        lat1, lon1, lat2, lon2 = (float(first['latitude']), float(first['longitude']), float(second['latitude']),
                                  float(second['longitude']))
    except (TypeError, ValueError):
        return math.inf
    if not all(math.isfinite(value) for value in (lat1, lon1, lat2, lon2)):
        return math.inf
    return math.hypot((lon2 - lon1) * METERS_PER_DEGREE * math.cos(math.radians(lat1)), (lat2 - lat1) * METERS_PER_DEGREE)


def _root(parents: list[int], index: int) -> int:
    while parents[index] != index:
        parents[index] = parents[parents[index]]
        index = parents[index]
    return index


def _campaign_groups(calls: list[dict[str, Any]], *fields: str) -> list[list[dict[str, Any]]]:
    """The calls by operator, NR Mode and campaign (and the ``fields`` given)."""
    from src.modules.cdr.cdr_auto_selection import campaign_identity

    groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for call in calls:
        groups.setdefault((str(call.get('operator') or '').casefold(), str(call.get('nr_mode') or '').upper(),
                           campaign_identity(call.get('campaign')), *(str(call.get(field) or '') for field in fields)),
                          []).append(call)
    return list(groups.values())


# How far two consecutive failures can be by default (see ``reach``).
CONSECUTIVE_REACH = reach(CONSECUTIVE_ISD, CONSECUTIVE_CITY_METERS, CONSECUTIVE_ROAD_METERS)


def _follows(first: dict[str, Any], second: dict[str, Any], meters: Distance) -> bool:
    """Whether two failures of a drive are close enough to follow one another (a failure without a position is)."""
    distance = _meters(first, second)
    return not math.isfinite(distance) or distance <= _limit(meters, first, second)


def hotspots(calls: list[dict[str, Any]], clusters: dict[str, tuple[str, int]], runs: dict[str, tuple[str, int]],
             join: str = DEFAULT_HOTSPOT_JOIN) -> dict[str, tuple[str, int]]:
    """For every failure (``call_key``, ``operator``, ``nr_mode``, ``campaign``, ``start_time``), whatever its call type: its
    hotspot and how many failures it has. A hotspot is what the clusters (``clusters``) and the time windows (``runs``) of
    a campaign make together: with the ``or`` join every failure of a cluster or a time window that shares a failure with
    it (their envelope), with ``and`` the failures of the same cluster and the same time window (where they meet). A
    failure in neither stays alone."""
    found: dict[str, tuple[str, int]] = {}
    for members in _campaign_groups(calls):
        parents = list(range(len(members)))
        first_of: dict[Any, int] = {}
        for index, call in enumerate(members):
            cluster, run = clusters.get(call['call_key']), runs.get(call['call_key'])
            cluster = cluster[0] if cluster and cluster[1] >= 2 else ''
            run = run[0] if run and run[1] >= 2 else ''
            keys = ([('cluster', cluster)] if cluster else []) + ([('run', run)] if run else []) if join == 'or' else (
                [(cluster, run)] if cluster and run else [])
            for key in keys:
                parents[_root(parents, index)] = _root(parents, first_of.setdefault(key, index))
        moments = [_moment(call.get('start_time')) for call in members]
        spots: dict[int, list[int]] = {}
        for index in [*sorted((index for index, moment in enumerate(moments) if moment is not None),
                              key=lambda index: (moments[index], members[index]['call_key'])),
                      *(index for index, moment in enumerate(moments) if moment is None)]:
            spots.setdefault(_root(parents, index), []).append(index)
        for indexes in spots.values():
            key = f"cluster:{members[indexes[0]]['call_key']}"
            found.update({members[index]['call_key']: (key, len(indexes)) for index in indexes})
    return found


def consecutive_runs(calls: list[dict[str, Any]], minutes: float = CLUSTER_MINUTES,
                     meters: Distance = CONSECUTIVE_REACH) -> dict[str, tuple[str, int]]:
    """For every failure with a date and a drive (``call_key``, ``operator``, ``nr_mode``, ``campaign``, ``start_time``,
    ``drive``, ``latitude``, ``longitude``, ``isd_km``, ``environment``), whatever its call type: its run of consecutive
    failures and how many failures it has. The failures of the same operator, NR Mode, campaign and drive follow one another
    in a run while each started at most ``minutes`` after the one before and ``meters`` from it (see ``reach``; a failure
    with none so close stays alone, and a failure without a position follows the one before)."""
    found: dict[str, tuple[str, int]] = {}
    for members in _campaign_groups([call for call in calls if call.get('drive')], 'drive'):
        timed = sorted(((moment, call['call_key'], call) for call in members if (moment := _moment(call.get('start_time'))) is not None),
                       key=lambda item: (item[0], item[1]))
        runs: list[list[str]] = []
        for position, (moment, key, call) in enumerate(timed):
            if not position or (moment - timed[position - 1][0]).total_seconds() > minutes * 60 or not _follows(timed[position - 1][2], call, meters):
                runs.append([])
            runs[-1].append(key)
        found.update({key: (f'run:{run[0]}', len(run)) for run in runs for key in run})
    return found


def consecutive_of(run: tuple[str, int] | None) -> str:
    """Whether a failure is consecutive by its run (``consecutive_runs``): Yes in a run of 2 or more, No alone, '' without a
    date or a drive."""
    return '' if run is None else 'Yes' if run[1] >= 2 else 'No'


def consecutive_failures(calls: list[dict[str, Any]], minutes: float = CLUSTER_MINUTES,
                         meters: Distance = CONSECUTIVE_REACH) -> dict[str, str]:
    """For every failure: Yes when another failure of the same operator, NR Mode, campaign and drive started at most
    ``minutes`` before or after it, wherever it was, No when none did, '' without a date or a drive (see
    ``consecutive_runs``)."""
    runs = consecutive_runs(calls, minutes, meters)
    return {call['call_key']: consecutive_of(runs.get(call['call_key'])) for call in calls}


def drives_of(repository: Any, calls: list[dict[str, Any]]) -> dict[str, str]:
    """The drive of every call (``dataset_id``, ``source_row_id``) whose CDR tells it: its measurement system (the car,
    ``DRIVE_COLUMNS``), else its file in the CDR (the device, ``FILE_COLUMNS``)."""
    from src.modules.cdr.column_names import resolve_column_name

    found: dict[str, str] = {}
    by_dataset: dict[int, list[dict[str, Any]]] = {}
    for call in calls:
        by_dataset.setdefault(int(call['dataset_id']), []).append(call)
    for dataset_id, items in by_dataset.items():
        try:
            available = repository.list_dataset_row_columns(dataset_id)
        except Exception:  # noqa: BLE001 - a CDR that cannot be read gives no drive.
            continue
        system = next((name for name in (resolve_column_name(available, column) for column in DRIVE_COLUMNS) if name), None)
        column = system or next((name for name in (resolve_column_name(available, column) for column in FILE_COLUMNS) if name), None)
        if not column:
            continue
        keys = {int(item['source_row_id']): item['call_key'] for item in items}
        for row in _rows_of_ids(repository, dataset_id, [column], list(keys)):
            value = str(row[1] or '').strip()
            if value and int(row[0]) in keys:
                found[keys[int(row[0])]] = f'system:{value}' if system else f'file:{dataset_id}:{value}'
    return found


def call_isds(repository: Any, calls: list[dict[str, Any]]) -> dict[str, float]:
    """The inter-site distance (km) of the site in service nearest to where each call started (``latitude``,
    ``longitude``) among the networks serving its operator (``operator``), from the newest Network Inventory snapshot of
    each one (ran_context, as the Map of the call measures it); calls without a position or a site near have none."""
    from src.modules.nq import nq_call_map, ran_context
    from src.modules.network.serving_cells import load_serving_networks, serving_families

    config = load_serving_networks(repository)
    families = {operator: tuple(serving_families(operator, config)) for operator in {str(call.get('operator') or '') for call in calls}}
    try:
        cells, _snapshots = nq_call_map.inventory_cells(repository, tuple(dict.fromkeys(item for value in families.values() for item in value)))
    except Exception:  # noqa: BLE001 - without a Network Inventory the consecutive failures take the distances of the areas.
        return {}
    if cells.empty:
        return {}
    index = ran_context.ran_index(cells)
    # The calls with a position, by the networks of their operator (searched together).
    placed: dict[tuple[str, ...], list[tuple[str, tuple[float, float]]]] = {}
    for call in calls:
        try:
            point = (float(call['latitude']), float(call['longitude']))
        except (TypeError, ValueError, KeyError):
            continue
        if not all(math.isfinite(value) for value in point) or point == (0.0, 0.0):
            continue
        placed.setdefault(families[str(call.get('operator') or '')], []).append((call['call_key'], point))
    found: dict[str, float] = {}
    for networks, items in placed.items():
        for (key, _point), site in zip(items, index.nearest_each([point for _key, point in items], networks), strict=True):
            isd = index.isd(site['key']) if site else None
            if isd:
                found[key] = isd
    return found


def linked_values(calls: list[dict[str, Any]], settings: dict[str, Any], out_of_scope: Callable[[Any], bool] | None = None
                  ) -> dict[str, dict[str, Any]]:
    """The groups of the calls with the settings given: ``repetitions`` (``repetitions``, of the NR Mode of each call as the
    rules take them) and ``clusters`` (``cluster_groups``), ``hotspots`` (``hotspots``, of the Time window and the
    Cluster distance) and ``runs`` of consecutive failures (``consecutive_runs``), all within one NR Mode: a group never
    mixes the calls of two NR Modes, whose causes differ and which are analysed apart. The Ping tests and the calls out of
    scope (``out_of_scope``, see ``scope_test``) are left out of all of them: they are in no group and make none."""
    linked = [call for call in calls if call_kind(call['service'], call.get('test_name'), call.get('session_type')) != PING
              and not (out_of_scope and out_of_scope(call))]
    period, size = settings['previous_quarters'], settings['min_calls']
    meters = reach(settings['cluster_isd'], settings['spot_meters'], settings['cluster_road_meters'])
    run_meters = reach(settings['consecutive_isd'], settings['consecutive_city_meters'], settings['consecutive_road_meters'])
    clusters = cluster_groups(linked, size, period, meters)
    runs = consecutive_runs(linked, settings['consecutive_minutes'], run_meters)
    return {'repetitions': repetitions(linked, period, meters), 'clusters': clusters,
            'hotspots': hotspots(linked, clusters, runs, settings['hotspot_join']), 'runs': runs}


_places_cache: dict[str, tuple[Any, dict[str, dict[str, Any]]]] = {}


def place_values(repository: Any, settings: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The place, repetitions, cluster, hotspot and consecutive failure of every calculated call (its clusters count the
    calls of its NR Mode, as the rules take them) with the settings of the clusters,
    the hotspots and the consecutive failures given, from the stored values: the stored place of a call with a site or an
    eNB / gNB, else its spot of the Cluster distance (``spot_meters``); the calls of its operator within the Cluster
    distance or at its site in its campaign and the ``previous_quarters`` campaigns before it (a cluster, Repeated
    Issue, from ``min_calls``); its hotspot of ``hotspot_join``; whether another failure is within ``consecutive_minutes`` (see
    ``linked_values``). The latest result is kept for each workspace until the settings or the calculation change."""
    from src.modules.nq import non_qualified_calls as nq

    ensure_tables(repository)
    key = (tuple(settings[name] for name in PLACE_SETTINGS), json.dumps([settings['excluded_regions'], map_excluded_modes(repository)]),
           repository.get_workspace_state(SUMMARY_STATE_KEY), repository.get_workspace_state(nq.LATEST_STATE_KEY))
    workspace = _workspace_key(repository.db_path)
    cached = _places_cache.get(workspace)
    if cached and cached[0] == key:
        return cached[1]
    with repository.connection() as connection:
        calls = [dict(row) for row in connection.execute(
            f'SELECT l.call_key, l.service, l.nr_mode, l.campaign, l.operator, l.region, l.site_id, l.latitude, l.longitude, '
            f'l.start_time, l.test_name, l.session_type, l.environment, p.place_key, p.place_label, p.drive, p.isd_km FROM {PRIORITY_TABLE} p '
            f'JOIN {nq.NQ_CALL_LATEST_TABLE} l ON l.call_key = p.call_key')]
    for call in calls:
        # Only the place of a call without a site or a node depends on the settings.
        if not call['place_key'] or str(call['place_key']).startswith('spot:'):
            call['place_key'], call['place_label'] = spot_of(call['latitude'], call['longitude'], settings['spot_meters']) or ('', '')
        call['quarter'] = quarter_of(call['start_time'], call['campaign'])
        call['campaign_label'] = f"{call['campaign']}|{call['nr_mode']}"
    linked = linked_values(calls, settings, scope_test(repository, settings))
    values = {call['call_key']: {'place_key': call['place_key'], 'place_label': call['place_label'],
                                 **group_values(linked, call['call_key'], settings['min_calls'])} for call in calls}
    _places_cache[workspace] = (key, values)
    return values


def group_id(letter: str, key: str, length: int = 6) -> str:
    """The short ID of a group: H (hotspot), T (time-window issue) or C (cluster), and the start of the key
    of its first call (the NQ Hotspots, Clustered & Time-Window Issues panel takes more of it where two groups of a table would
    share it)."""
    return f"{letter}-{key.split(':', 1)[-1].upper()[:length]}"


def group_id_sql(letter: str, key: str, size: str) -> str:
    """``group_id`` in SQL, from the columns of the key and size of a group: '' for a group of less than 2 calls."""
    return (f"(CASE WHEN COALESCE({size}, 0) >= 2 AND COALESCE({key}, '') <> '' "
            f"THEN '{letter}-' || upper(substr({key}, instr({key}, ':') + 1, 6)) ELSE '' END)")


def group_ids_sql(alias: str) -> str:
    """The Hotspot ID, Time-Window ID and Cluster ID of a call (the NQ Prioritization of ``alias``), as ``call_groups`` gives
    them: one each, its cluster that of its NR Mode, as the rules take it."""
    return (f"{group_id_sql('H', f'{alias}.cluster_key', f'{alias}.cluster_size')} AS hotspot_id, "
            f"{group_id_sql('T', f'{alias}.consecutive_key', f'{alias}.consecutive_size')} AS consecutive_id, "
            f"{group_id_sql('C', f'{alias}.repeat_key', f'{alias}.repeat_size')} AS cluster_id")


# The groups a call can be in: their ID prefix, the columns of their key and size (one of each at most) and the filter of
# the list of calls that shows the calls of each.
CALL_GROUPS = (('hotspot', 'H', 'cluster_key', 'cluster_size', 'hotspot'), ('cluster', 'C', 'repeat_key', 'repeat_size', 'clustered_issue'),
               ('run', 'T', 'consecutive_key', 'consecutive_size', 'consecutive_issue'))


def call_groups(call: dict[str, Any], connection: Any = None) -> list[dict[str, Any]]:
    """The groups of a call of 2 calls or more, from its stored keys and sizes (``GROUP_FIELDS``), by the IDs of the
    NQ Hotspots, Clustered & Time-Window Issues panel: its hotspot, its cluster and its run of consecutive failures, all of
    its NR Mode; a call is in one of each at most. Each with its key and the filter of the list of calls by it,
    and with a ``connection`` what it holds too: its sites (the places of its calls, the most calls first, with how many),
    when its first and last call started and, for a hotspot and a cluster, how far its calls reach (``metres``, as the map
    of a call draws the circle around them)."""
    from src.modules.nq import non_qualified_calls as nq
    from src.modules.nq.nq_call_map import group_reach

    found = []
    for kind, letter, key, size, filter_name in CALL_GROUPS:
        value, calls = str(call.get(key) or ''), int(call.get(size) or 0)
        if value and calls >= 2:
            found.append({'kind': kind, 'id': group_id(letter, value), 'calls': calls, 'key': value, 'filter': filter_name, 'column': key})
    if connection is not None and found:
        rows = connection.execute(
            f"SELECT {', '.join(f'p.{item[2]}' for item in CALL_GROUPS)}, p.place_label, l.start_time, l.latitude, l.longitude FROM {PRIORITY_TABLE} p "
            f"JOIN {nq.NQ_CALL_LATEST_TABLE} l ON l.call_key = p.call_key WHERE "
            + ' OR '.join(f'p.{item["column"]} = ?' for item in found), [item['key'] for item in found]).fetchall()
        for item in found:
            members = [row for row in rows if row[item['column']] == item['key']]
            places = Counter(str(row['place_label'] or '') for row in members if row['place_label'])
            times = sorted(str(row['start_time']) for row in members if row['start_time'])
            item['sites'] = [{'label': label, 'calls': count} for label, count in sorted(places.items(), key=lambda pair: (-pair[1], pair[0]))]
            item['first'], item['last'] = (times[0], times[-1]) if times else ('', '')
            if item['kind'] != 'run':
                item['metres'] = group_reach([(row['latitude'], row['longitude']) for row in members])
    for item in found:
        del item['column']
    return found


# The values of every call that its groups give, as the table of the NQ Prioritization keeps them.
GROUP_FIELDS = ('repetitions', 'repeated_campaigns', 'repeated', 'cluster_key', 'cluster_size', 'consecutive', 'consecutive_key',
                'consecutive_size', 'repeat_key', 'repeat_size', 'repeat_all_key', 'repeat_all_size')


def group_values(linked: dict[str, dict[str, Any]], key: str, min_calls: int) -> dict[str, Any]:
    """The values of a call (``GROUP_FIELDS``) by its groups (``linked_values``): its repetitions and whether it is a
    Repeated Issue, its cluster, hotspot and run of consecutive failures, all of its NR Mode (the columns of the cluster of
    every NR Mode together of before stay empty)."""
    count, campaigns_count = linked['repetitions'].get(key, (None, None))
    hotspot = linked['hotspots'].get(key, ('', None))
    run = linked['runs'].get(key)
    cluster = linked['clusters'].get(key, ('', None))
    return {'repetitions': count, 'repeated_campaigns': campaigns_count,
            # A Repeated Issue is a call of a cluster (its repetitions, the calls near it, may be more).
            'repeated': 'Yes' if (cluster[1] or 0) >= max(2, min_calls) else 'No', 'cluster_key': hotspot[0], 'cluster_size': hotspot[1],
            'consecutive': consecutive_of(run), 'consecutive_key': run[0] if run else '', 'consecutive_size': run[1] if run else None,
            'repeat_key': cluster[0], 'repeat_size': cluster[1], 'repeat_all_key': '', 'repeat_all_size': None}


def refresh_places(repository: Any, settings: dict[str, Any]) -> int:
    """Write the places, repetitions, hotspots and consecutive failures of ``place_values`` into the calculated calls (how
    many changed)."""
    values = place_values(repository, settings)
    fields = ('place_key', 'place_label', *GROUP_FIELDS)
    with repository.connection() as connection:
        stored = {row['call_key']: tuple(row[name] for name in fields) for row in connection.execute(
            f"SELECT call_key, {', '.join(fields)} FROM {PRIORITY_TABLE}")}
        changes = [(*(value[name] for name in fields), key) for key, value in values.items()
                   if key in stored and stored[key] != tuple(value[name] for name in fields)]
        connection.executemany(f"UPDATE {PRIORITY_TABLE} SET {', '.join(f'{name} = ?' for name in fields)} WHERE call_key = ?", changes)
    return len(changes)


def final_campaigns(repository: Any) -> dict[tuple[str, str], set[str]]:
    """The campaigns with their Final CDR in the combined CDR tables, by (NR Mode, campaign identity): the CDR types
    (data, voice, speech) whose Final CDR is there ('' NR Mode when the CDR does not tell it)."""
    from src.modules.cdr.cdr_auto_selection import campaign_identity
    from src.modules.cdr.cdr_stage import combined_inclusion

    found: dict[tuple[str, str], set[str]] = {}
    for item in combined_inclusion(repository).values():
        if item.get('stage') == 'final' and item.get('included'):
            for campaign in item.get('campaigns') or []:
                found.setdefault((str(item.get('nr_mode') or '').upper(), campaign_identity(campaign)), set()).add(str(item['kind']))
    return found


def has_final(finals: dict[tuple[str, str], set[str]], nr_mode: str, identity: str, kind: str | None = None) -> bool:
    """Whether a campaign of an NR Mode has its Final CDR (of a CDR type, or of any)."""
    kinds = finals.get((nr_mode, identity), set()) | finals.get(('', identity), set())
    return bool(kinds) if kind is None else kind in kinds


def previous_final_campaign(finals: dict[tuple[str, str], set[str]], labels: dict[tuple[str, str], str], nr_mode: str,
                            campaign: str) -> str:
    """The latest campaign of an NR Mode before ``campaign`` with its Final CDR ('' when there is none), never a Flex
    campaign: one localised in one region, cluster or city is no reference for the others."""
    from src.modules.cdr.cdr_auto_selection import campaign_identity, is_flex_campaign
    from src.modules.cdr.column_names import campaign_sort_key

    order = campaign_sort_key(campaign)
    if order[0] <= 0:
        return ''
    candidates = [label for mode, identity in finals
                  if mode in {nr_mode, ''} and identity != campaign_identity(campaign)
                  and not is_flex_campaign(label := labels.get((mode, identity), identity))]
    earlier = [label for label in candidates if campaign_sort_key(label)[0] > 0 and campaign_sort_key(label)[:2] < order[:2]]
    return max(earlier, key=campaign_sort_key) if earlier else ''


# ---------------------------------------------------------------------------
# The calculation
# ---------------------------------------------------------------------------
def ensure_tables(repository: Any) -> None:
    with repository.connection() as connection:
        ensure_columns(connection)


def fingerprint(repository: Any) -> str:
    """What the impact and the repetitions depend on: the calls and CDRs indexed, the Scoring History, the methodologies,
    the Operator Maps, the Excluded Calls, the cell mappings and inventory cells with the Serving Networks (the levels of
    the impact and the settings of the clusters and the hotspots apply at once, see ``refresh_levels`` and
    ``refresh_places``)."""
    from src.modules.nq import non_qualified_calls as nq
    from src.modules.core.repository import SCORING_CONFIGURATION_STATE_KEY
    from src.modules.network.serving_cells import SERVING_NETWORKS_STATE_KEY

    with repository.connection() as connection:
        tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

        def rows(sql: str, table: str) -> list[tuple[Any, ...]]:
            return [tuple(row) for row in connection.execute(sql)] if table in tables else []

        history = rows('SELECT source_key, indexed_at FROM scoring_history_sources ORDER BY source_key', 'scoring_history_sources')
        lists = rows('SELECT id, enabled, content_hash, cdrs_json FROM scoring_exclusion_lists ORDER BY id', 'scoring_exclusion_lists')
        matches = rows('SELECT list_id, dataset_id, revision, keys_hash FROM scoring_exclusion_matches ORDER BY list_id, dataset_id',
                       'scoring_exclusion_matches')
        # The sites of the eNB and gNB come from the inventory cells, in the networks that serve each operator.
        inventories = rows('SELECT dataset_id, version, revision FROM inventory_snapshots ORDER BY dataset_id', 'inventory_snapshots')
    def field(row: Any, key: str) -> str:
        try:
            return str(row[key] or '')
        except (KeyError, IndexError):
            return ''
    # The stage of each CDR and whether the combined CDR tables include it decide when a campaign has its Final CDR.
    datasets = sorted((int(row['id']), str(row['dataset_kind'] or ''), str(row['status'] or ''), str(row['nr_mode'] or ''),
                       str(row['processed_at'] or ''), str(row['updated_at'] or ''), field(row, 'cdr_stage'),
                       field(row, 'in_combined')) for row in repository.list_datasets())
    payload = [IMPACT_VERSION, repository.get_workspace_state(nq.LATEST_STATE_KEY), history, lists, matches, datasets,
               repository.get_workspace_state(SCORING_CONFIGURATION_STATE_KEY), repository.list_operator_mappings(),
               inventories, repository.get_workspace_state(SERVING_NETWORKS_STATE_KEY)]
    # The NR Modes of the Operator Maps leave tests out of the Scoring History the impact is calculated from (only a
    # workspace with some NR Mode out of scope adds them, so the others keep their values).
    if modes := map_excluded_modes(repository):
        payload.append(modes)
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _latest_calls(repository: Any) -> list[dict[str, Any]]:
    from src.modules.nq import non_qualified_calls as nq

    with repository.connection() as connection:
        return [dict(row) for row in connection.execute(
            f'SELECT call_key, dataset_id, source_row_id, service, nr_mode, campaign, operator, region, city, site_id, '
            f'host_network, cell_id, latitude, longitude, start_time, join_id, test_name, session_type, environment '
            f"FROM {nq.NQ_CALL_LATEST_TABLE} WHERE version_state NOT IN {nq.UNLISTED_VERSION_STATES}")]


def _call_rows(repository: Any) -> list[dict[str, Any]]:
    """Every Non-Qualified row of the latest version of the calls (each Speech sample of its CDR)."""
    from src.modules.nq import non_qualified_calls as nq

    with repository.connection() as connection:
        return [dict(row) for row in connection.execute(
            f'SELECT n.call_key, n.dataset_id, n.source_row_id, n.join_id FROM {nq.NQ_CALLS_TABLE} n '
            f'JOIN {nq.NQ_CALL_LATEST_TABLE} l ON l.call_key = n.call_key AND l.dataset_id = n.dataset_id '
            f"WHERE l.version_state NOT IN {nq.UNLISTED_VERSION_STATES}")]


def _exclusions(repository: Any) -> Callable[[int, str], bool]:
    """Whether the JOIN_ID of a call of a CDR is in a list of Scoring Excluded Calls that applies to it."""
    from src.modules.scoring import scoring_exclusions

    scoring_exclusions.ensure_tables(repository)
    scope = scoring_exclusions.load_scope(repository)
    cache: dict[tuple[int, ...], set[str]] = {}

    def excluded(dataset_id: int, join_id: str) -> bool:
        if not scope or not join_id:
            return False
        ids = tuple(scope.list_ids_for(dataset_id))
        if not ids:
            return False
        if ids not in cache:
            with repository.connection() as connection:
                cache[ids] = {str(row[0]) for row in connection.execute(
                    f"SELECT join_key FROM {scoring_exclusions.CALLS_TABLE} WHERE list_id IN ({', '.join('?' for _ in ids)})", ids)}
        return scoring_exclusions.join_key(join_id) in cache[ids]
    return excluded


def _node_lookup(repository: Any) -> Callable[[dict[str, Any], tuple[str, int]], dict[str, str] | None]:
    """The site, host network and vendor of the eNB or gNB of a call, from the inventory cells of the workspace: in the
    networks allowed to serve its operator, within the maximum serving distance of the call."""
    from src.modules.nq import non_qualified_calls as nq

    return nq.node_site_lookup(repository)


# The calls written in each transaction of the calculation.
WRITE_ROWS = 1000


def calculate(repository: Any, progress: Callable[[int, int, str], None] | None = None, *,
              username: str = SYSTEM_USER) -> dict[str, Any]:
    """Calculate the scoring impact and the repetitions of every Non-Qualified Call, then apply the rules."""
    from src.modules.nq import non_qualified_calls as nq
    from src.modules.cdr.cdr_auto_selection import campaign_identity

    started = time.monotonic()
    nq.ensure_nq_tables(repository)
    nq.refresh_latest_calls(repository)
    settings = load_settings(repository)
    stamp = fingerprint(repository)
    # The operators excluded in the Operator Maps are left out of every count: their calls get no values.
    excluded_operators = excluded_names(repository)
    calls = [call for call in _latest_calls(repository) if str(call['operator'] or '').strip().casefold() not in excluded_operators]
    kept = {call['call_key'] for call in calls}
    rows = [row for row in _call_rows(repository) if row['call_key'] in kept]
    try:
        profiles = repository.get_scoring_profiles()
    except ValueError:
        profiles = None
    mappings = repository.list_operator_mappings()
    kinds = {int(row['id']): str(row['dataset_kind'] or '').casefold() for row in repository.list_datasets()}
    excluded = _exclusions(repository)
    # The calls of each campaign and NR Mode, scored together.
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for call in calls:
        key = (str(call['nr_mode'] or '').upper(), campaign_identity(call['campaign']))
        group = groups.setdefault(key, {'campaign': str(call['campaign'] or ''), 'keys': set()})
        group['keys'].add(call['call_key'])
    rows_by_key: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_key.setdefault(row['call_key'], []).append(row)
    impacts: dict[str, dict[str, Any]] = {}
    outcomes: dict[tuple[str, str], dict[str, Any]] = {}
    campaigns = []
    now = nq.now_iso()
    for index, ((nr_mode, identity), group) in enumerate(sorted(groups.items(), key=lambda item: item[0]), start=1):
        if progress:
            progress(index - 1, len(groups), f"the scoring impact of {group['campaign'] or 'the calls without campaign'} {nr_mode}".rstrip())
        group_rows = [row for key in group['keys'] for row in rows_by_key.get(key, [])]
        outcome = campaign_impact(repository, nr_mode, group['campaign'], group_rows, profiles, mappings, excluded, kinds)
        outcomes[(nr_mode, identity)] = outcome
        campaign_key = f'{nr_mode}|{identity}'
        for key in group['keys']:
            impacts[key] = {**outcome['calls'].get(key, {'state': outcome['state'], 'points': 0.0, 'kpis': []}),
                            'campaign_key': campaign_key}
            if outcome['state'] != SCORED:
                impacts[key]['state'] = outcome['state']
        scored = [impacts[key] for key in group['keys'] if impacts[key]['state'] == SCORED]
        campaigns.append((campaign_key, nr_mode, group['campaign'], outcome['state'], outcome['detail'], outcome['methodology'],
                          len(group['keys']), round(sum(item['points'] for item in scored), 4), now))
    # The level of each call within its campaign, operator and service, the calls in scope apart from those out of it.
    by_call = {call['call_key']: call for call in calls}
    levels = scored_levels(({'call_key': key, 'campaign_key': impact['campaign_key'], 'impact_state': impact['state'],
                             'impact_points': impact['points'], **{name: by_call[key][name] for name in ('operator', 'service', 'region', 'nr_mode')}}
                            for key, impact in impacts.items()), settings['high_share'], settings['medium_share'],
                           scope_test(repository, settings))
    # Where each call failed.
    if progress:
        progress(len(groups), len(groups) + 1, 'the repetitions of the calls')
    lookup = _node_lookup(repository)
    for call in calls:
        call['place_key'], call['place_label'] = place_of(call, lookup, settings['spot_meters'])
        call['quarter'] = quarter_of(call['start_time'], call['campaign'])
        call['campaign_label'] = f"{call['campaign']}|{call['nr_mode']}"
    # The calls near each one (clusters), the hotspots and the failures with another one minutes apart.
    if progress:
        progress(len(groups), len(groups) + 1, 'the hotspots and the expected gain of the calls')
    drives, isds = drives_of(repository, calls), call_isds(repository, calls)
    for call in calls:
        call['drive'], call['isd_km'] = drives.get(call['call_key'], ''), isds.get(call['call_key'])
    linked = linked_values(calls, settings, scope_test(repository, settings))
    # Whether the Final CDR of the campaign of each call is scored (list 2 then orders it), and its Expected Gain: its
    # own points then, else what its failure lost in the latest campaign of its NR Mode with a Final CDR.
    finals = final_campaigns(repository)
    labels = {key: group['campaign'] for key, group in groups.items()}
    previous_outcomes: dict[str, dict[str, Any]] = {}
    final_list: dict[str, int] = {}
    expected: dict[str, tuple[float | None, str]] = {}
    for (nr_mode, identity), group in groups.items():
        outcome = outcomes[(nr_mode, identity)]
        estimates: dict[str, dict[str, Any]] = {}
        source = ''
        waiting = [key for key in group['keys']
                   if not (outcome['state'] == SCORED and has_final(finals, nr_mode, identity, kinds.get(int(by_call[key]['dataset_id']))))]
        previous = previous_final_campaign(finals, labels, nr_mode, group['campaign']) if waiting else ''
        if previous:
            if previous not in previous_outcomes:
                known = outcomes.get((nr_mode, campaign_identity(previous)))
                previous_outcomes[previous] = known if known is not None else campaign_losses(repository, nr_mode, previous, profiles, mappings)
            before = previous_outcomes[previous]
            if before['state'] == SCORED:
                source = previous
                estimates = attribute_losses(repository, [row for key in waiting for row in rows_by_key.get(key, [])],
                                             before['configuration'], before['losses'], mappings, excluded, kinds)
        waiting_keys = set(waiting)
        for key in group['keys']:
            impact = impacts[key]
            if key not in waiting_keys:
                final_list[key] = 1
                expected[key] = (impact['points'], group['campaign'])
            elif key in estimates and estimates[key]['state'] == SCORED:
                expected[key] = (estimates[key]['points'], source)
    values = []
    for call in calls:
        impact = impacts.get(call['call_key'], {'state': NOT_SCORED, 'points': 0.0, 'kpis': [], 'campaign_key': ''})
        state = impact['state']
        grouped = group_values(linked, call['call_key'], settings['min_calls'])
        gain, gain_campaign = expected.get(call['call_key'], (None, ''))
        values.append((
            call['call_key'], impact['campaign_key'], state, impact['points'] if state in {SCORED, EXCLUDED} else None,
            levels.get(call['call_key'], nq_catalog.IMPACT_NONE) if state == SCORED else LEVEL_OF_STATE[state],
            kpis_text(impact['kpis']) if state == SCORED else '', json.dumps(impact['kpis'] if state == SCORED else [], ensure_ascii=False),
            call['place_key'], call['place_label'], now, final_list.get(call['call_key'], 0),
            None if gain is None else round(float(gain), 4), gain_campaign, call['drive'], call['isd_km'], *(grouped[name] for name in GROUP_FIELDS),
        ))
    ensure_tables(repository)
    columns = ('call_key', 'campaign_key', 'impact_state', 'impact_points', 'impact_level', 'impact_kpis', 'impact_json', 'place_key',
               'place_label', 'updated_at', 'final_list', 'expected_points', 'expected_campaign', 'drive', 'isd_km', *GROUP_FIELDS)
    # Only the calls whose values changed are written, a few at a time: every write of the workspace (saving a call, the
    # filters of a user) waits while one is going on, and writing them all took over a minute.
    compared = [index for index, name in enumerate(columns) if name != 'updated_at']
    with repository.connection() as connection:
        stored = {row['call_key']: tuple(row[columns[index]] for index in compared) for row in connection.execute(
            f"SELECT {', '.join(columns)} FROM {PRIORITY_TABLE}")}
    changes = [value for value in values if stored.get(value[0]) != tuple(value[index] for index in compared)]
    for begin in range(0, len(changes), WRITE_ROWS):
        with repository.connection() as connection:
            connection.executemany(
                f"INSERT INTO {PRIORITY_TABLE} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)}) ON CONFLICT(call_key) DO UPDATE SET "
                + ', '.join(f'{name} = excluded.{name}' for name in columns[1:]), changes[begin:begin + WRITE_ROWS])
    with repository.connection() as connection:
        connection.execute(f'DELETE FROM {PRIORITY_TABLE} WHERE call_key NOT IN (SELECT value FROM json_each(?))',
                           (json.dumps([call['call_key'] for call in calls]),))
        connection.execute(f'DELETE FROM {PRIORITY_CAMPAIGNS_TABLE}')
        connection.executemany(
            f'INSERT INTO {PRIORITY_CAMPAIGNS_TABLE} (campaign_key, nr_mode, campaign, state, detail, methodology, calls, points, '
            'calculated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', campaigns)
    applied = apply_rules(repository, username, settings)
    summary = {
        'calculated_at': now, 'seconds': round(time.monotonic() - started, 1), 'calls': len(calls), 'written': len(changes), 'version': IMPACT_VERSION,
        'campaigns': len(campaigns), 'scored': sum(1 for item in impacts.values() if item['state'] == SCORED),
        'pending': sum(1 for item in impacts.values() if item['state'] == PENDING),
        'repeated': sum(1 for value in values if value[len(columns) - len(GROUP_FIELDS) + GROUP_FIELDS.index('repeated')] == 'Yes'), **applied,
    }
    repository.set_workspace_state(FINGERPRINT_STATE_KEY, stamp)
    repository.set_workspace_state(SUMMARY_STATE_KEY, json.dumps(summary))
    if hasattr(repository, 'try_add_log'):
        repository.try_add_log(username, 'nq_prioritization_calculated', json.dumps(summary))
    return summary


def _operator_aliases(repository: Any) -> dict[str, set[str]]:
    """Every name (casefolded) of the Operator Maps with every name of its label."""
    try:
        groups = repository.list_operator_mapping_groups()
    except Exception:  # noqa: BLE001 - without Operator Maps, a label only stands for itself.
        groups = []
    aliases: dict[str, set[str]] = {}
    for group in groups or []:
        names = {str(name or '').strip().casefold() for name in [group.get('canonical'), *(group.get('aliases') or [])]}
        names.discard('')
        for name in names:
            aliases.setdefault(name, set()).update(names)
    return aliases


def operators_with_sa(rows: Iterable[tuple[Any, ...]], aliases: dict[str, set[str]] | None = None,
                      share: float = SA_SHARE) -> set[str] | None:
    """The names (casefolded, with every name of their label) of the operators that use SA, from the (operator,
    technology[, calls]) of the Non-Qualified Calls of the SA campaigns: at least ``share`` of the calls of the label ran on
    NR SA (NR SA, NE-DC). None when no call gives its technology (every operator then counts)."""
    aliases = aliases or {}
    counts: dict[frozenset[str], list[int]] = {}
    known = False
    for operator, technology, *calls in rows:
        name = str(operator or '').strip().casefold()
        if not name:
            continue
        text = str(technology or '').strip()
        known = known or bool(text)
        weight = int(calls[0]) if calls else 1
        item = counts.setdefault(frozenset(aliases.get(name, {name})), [0, 0])
        item[0] += weight
        item[1] += weight if SA_TECHNOLOGY.search(text) else 0
    if not known:
        return None
    return {name for names, (total, sa) in counts.items() if sa >= share * total for name in names}


def _operator_counts(repository: Any) -> list[tuple[Any, ...]]:
    """(operator, technology, NR Mode, calls) of the Non-Qualified Calls, but those of the operators excluded in the
    Operator Maps."""
    from src.modules.nq import non_qualified_calls as nq

    def read() -> list[tuple[Any, ...]]:
        excluded = excluded_names(repository)
        with repository.connection() as connection:
            rows = [tuple(row) for row in connection.execute(f'SELECT operator, technology, nr_mode, COUNT(*) FROM {nq.NQ_CALL_LATEST_TABLE} '
                                                             'GROUP BY operator, technology, nr_mode')]
        return [row for row in rows if str(row[0] or '').strip().casefold() not in excluded]

    try:
        # Asked for several times by every query of the module: counted once while the workspace stays as it is.
        return list(kept(repository, 'nq_operator_counts', None, read, copied=False, ignores=PAGES_IGNORE))
    except Exception:  # noqa: BLE001 - before the calls are indexed.
        return []


def operators_using_sa(repository: Any, rows: list[tuple[Any, ...]] | None = None) -> set[str] | None:
    """The names (casefolded) of the operators that use SA (``operators_with_sa`` on the calls of the SA campaigns of the
    workspace); None when the calls do not give their technology."""
    rows = _operator_counts(repository) if rows is None else rows
    return operators_with_sa([(row[0], row[1], row[3]) for row in rows if str(row[2] or '').upper() == 'SA'], _operator_aliases(repository))


def operator_label(repository: Any) -> Callable[[Any], str]:
    """The label of the Operator Maps that a name of the CDRs stands for (the name itself when it has none)."""
    try:
        groups = repository.list_operator_mapping_groups()
    except Exception:  # noqa: BLE001 - without Operator Maps, a name stands for itself.
        groups = []
    labels: dict[str, str] = {}
    for group in groups or []:
        canonical = str(group.get('canonical') or '').strip()
        for name in [canonical, *(group.get('aliases') or [])] if canonical else []:
            if str(name or '').strip():
                labels.setdefault(str(name).strip().casefold(), canonical)
    return lambda name: labels.get(str(name or '').strip().casefold(), str(name or '').strip())


def excluded_names(repository: Any) -> set[str]:
    """Every name (casefolded) of the operators excluded in the Operator Maps (left out everywhere)."""
    from src.modules.mapping.operator_roles import EXCLUDE, names_with_role

    return {name.casefold() for name in names_with_role(repository, EXCLUDE)}


def focus_names(repository: Any) -> set[str] | None:
    """Every name (casefolded) of the Focus operators of the Operator Maps; None when the workspace has none."""
    from src.modules.mapping.operator_roles import FOCUS, names_with_role

    return {name.casefold() for name in names_with_role(repository, FOCUS)} or None


# Why the pairs of an operator that is not a Focus operator are out of scope, as the dialog tells it.
NOT_FOCUS_REASON = 'Not a Focus operator of the Operator Maps: its calls of both NR Modes are always out of scope'


def fixed_excluded_modes(repository: Any) -> list[dict[str, str]]:
    """The NR Mode and operator pairs always out of scope, in every strategy: SA and NSA with every operator that is not a
    Focus operator of the Operator Maps (by its label, or its name in the CDRs when it has none); none when the workspace
    has no Focus operator; the operators excluded in the Operator Maps are left out."""
    focus = focus_names(repository)
    if focus is None:
        return []
    label = operator_label(repository)
    excluded = excluded_names(repository)
    names: dict[str, str] = {}
    for name in [*operator_choices(repository), *(row[0] for row in _operator_counts(repository))]:
        text = str(name or '').strip()
        if text and text.casefold() not in excluded and text.casefold() not in focus:
            names.setdefault(label(text).casefold(), label(text))
    return [{'nr_mode': mode, 'operator': name} for name in sorted(names.values(), key=str.casefold) for mode in ('SA', 'NSA')]


def default_excluded_modes(repository: Any) -> list[dict[str, str]]:
    """The NR Mode and operator pairs the NQ Calls left out of scope while no pair was saved, before the NR Modes of the
    Operator Maps (see ``migrate_excluded_modes``): SA with each Focus operator of the SA campaigns that does not use SA
    (Three: its calls there are NSA calls, which its NSA campaigns already have), by its label in the Operator Maps (the
    other operators are always out of scope, see ``fixed_excluded_modes``, and those excluded in the Operator Maps are
    left out)."""
    rows = _operator_counts(repository)
    with_sa = operators_using_sa(repository, rows)
    if with_sa is None:
        return []
    focus = focus_names(repository)
    label = operator_label(repository)
    excluded = excluded_names(repository)
    found: dict[str, str] = {}
    for operator, _technology, nr_mode, _calls in rows:
        name = str(operator or '').strip()
        if (str(nr_mode or '').upper() != 'SA' or not name or name.casefold() in with_sa or name.casefold() in excluded
                or (focus is not None and name.casefold() not in focus)):
            continue
        found.setdefault(label(name).casefold(), label(name))
    return [{'nr_mode': 'SA', 'operator': name} for name in sorted(found.values(), key=str.casefold)]


def nr_mode_suggestions(repository: Any) -> dict[str, str]:
    """The NR Modes the Operator Maps suggest for the labels, never applied on their own, by label (casefolded): NSA for
    each operator of the SA campaigns that does not use SA (under ``SA_SHARE`` of its Non-Qualified Calls there ran on NR
    SA, see ``operators_using_sa``); none before the calls are indexed or when they give no technology."""
    try:
        rows = _operator_counts(repository)
        with_sa = operators_using_sa(repository, rows)
    except Exception:  # noqa: BLE001 - a suggestion never prevents the page from opening.
        return {}
    if with_sa is None:
        return {}
    label = operator_label(repository)
    return {label(operator).casefold(): 'NSA' for operator, _technology, nr_mode, _calls in rows
            if str(nr_mode or '').upper() == 'SA' and str(operator or '').strip()
            and str(operator).strip().casefold() not in with_sa}


# Set once the NR Mode · operator pairs out of scope of the NQ settings became NR Modes of the Operator Maps.
MODES_MOVED_STATE_KEY = 'nq_prioritization_modes_moved'


def move_excluded_modes(repository: Any, pairs: Iterable[dict[str, str]], username: str = SYSTEM_USER) -> dict[str, list[str]]:
    """Give the Operator labels of NR Mode · operator pairs out of scope (SA · Three) the other NR Mode alone, so every
    module leaves out their calls of that NR Mode: the pairs of the NQ settings saved before the NR Modes of the Operator
    Maps, or of a package exported then. A label with both NR Modes out keeps them (only the Role Exclude leaves an
    operator out everywhere), as does a name without a label; App Events records the labels changed and those kept."""
    from src.modules.mapping.operator_roles import normalize_nr_modes

    groups = {str(group.get('canonical') or '').strip().casefold(): group for group in repository.list_operator_mapping_groups()}
    label = operator_label(repository)
    out: dict[str, set[str]] = {}
    names: dict[str, str] = {}
    for pair in normalize_modes(list(pairs)):
        name = label(pair['operator'])
        out.setdefault(name.casefold(), set()).add(pair['nr_mode'])
        names.setdefault(name.casefold(), name)
    result: dict[str, list[str]] = {'changed': [], 'kept': []}
    for key, modes in out.items():
        group = groups.get(key)
        kept = [mode for mode in (normalize_nr_modes(group.get('nr_modes')) or NR_MODES) if mode not in modes] if group else []
        if group is None or not kept:
            result['kept'].append(' · '.join([*sorted(modes, key=NR_MODES.index), names[key]]))
            continue
        if kept == normalize_nr_modes(group.get('nr_modes')):
            continue
        repository.replace_operator_mapping_group(group['canonical'], group['canonical'], group.get('aliases') or [],
                                                  group.get('color'), None, kept)
        result['changed'].append(f"{group['canonical']}: {' and '.join(kept)} only")
    if (result['changed'] or result['kept']) and hasattr(repository, 'try_add_log'):
        repository.try_add_log(username, 'operator_nr_modes_from_nq_scope', json.dumps(result, ensure_ascii=False))
    return result


def migrate_excluded_modes(repository: Any) -> dict[str, list[str]]:
    """Once per workspace: the NR Mode · operator pairs the NQ Calls left out of scope (those saved, or the default ones
    while none were) become NR Modes of the Operator Maps (``move_excluded_modes``), so every module leaves them out."""
    if repository.get_workspace_state(MODES_MOVED_STATE_KEY):
        return {'changed': [], 'kept': []}
    try:
        stored = json.loads(repository.get_workspace_state(SETTINGS_STATE_KEY) or 'null')
    except (TypeError, ValueError):
        stored = None
    pairs = (stored['excluded_modes'] if isinstance(stored, dict) and isinstance(stored.get('excluded_modes'), list)
             else default_excluded_modes(repository))
    result = move_excluded_modes(repository, pairs)
    repository.set_workspace_state(MODES_MOVED_STATE_KEY, '1')
    return result


# Set once the levels shared by every strategy took the recommended configuration.
RECOMMENDED_LEVELS_STATE_KEY = 'nq_prioritization_recommended_levels'


def migrate_recommended_levels(repository: Any) -> list[str]:
    """Once per workspace: the levels shared by every strategy (Scoring Impact, Clusters, Time-Window Issues and Hotspots)
    take the configuration the NQ team recommends, the defaults since then, whatever they were (saved, or the former
    defaults while none were saved). When one changes, the calls already calculated take it at once, as Save does (their
    places and groups, their levels when a share changes, and the rules), and App Events records each change, such as
    "Time window (min): 15 → 6"."""
    if repository.get_workspace_state(RECOMMENDED_LEVELS_STATE_KEY):
        return []
    try:
        stored = json.loads(repository.get_workspace_state(SETTINGS_STATE_KEY) or 'null')
    except (TypeError, ValueError):
        stored = None
    stored = stored if isinstance(stored, dict) else None
    # A workspace that neither saved its levels nor calculated its calls (a new one) has the recommended ones already.
    calculated = bool(repository.get_workspace_state(SUMMARY_STATE_KEY))
    recommended = {name: value for name, value in default_settings().items() if name in LEVEL_SETTINGS}
    before = {**FORMER_DEFAULT_LEVELS, **(stored or {})}
    changed = ([name for name in LEVEL_SETTINGS if normalize_settings(before)[name] != recommended[name]]
               if stored is not None or calculated else [])
    if changed:
        if stored is not None:
            repository.set_workspace_state(SETTINGS_STATE_KEY, json.dumps({**stored, **recommended}, ensure_ascii=False))
        applied: dict[str, int] = {}
        # A workspace whose calls were never calculated takes the levels with its first calculation.
        if calculated:
            settings = load_settings(repository)
            refresh_places(repository, settings)
            if {'high_share', 'medium_share'} & set(changed):
                refresh_levels(repository, settings)
            applied = apply_rules(repository, SYSTEM_USER, settings)
        if hasattr(repository, 'try_add_log'):
            repository.try_add_log(SYSTEM_USER, 'nq_prioritization_settings', json.dumps({
                'reason': 'Recommended levels shared by every strategy', 'changed': changed,
                'levels_changed': settings_changes(before, {**before, **recommended}), **applied}, ensure_ascii=False))
    repository.set_workspace_state(RECOMMENDED_LEVELS_STATE_KEY, '1')
    return changed


def map_excluded_modes(repository: Any) -> list[dict[str, str]]:
    """The NR Mode and operator pairs out of scope in every module, NQ Calls included: each NR Mode an Operator label of
    the Operator Maps has no network in (SA · Three, see ``operator_roles.out_of_scope_pairs``)."""
    from src.modules.mapping.operator_roles import out_of_scope_pairs

    try:
        return out_of_scope_pairs(repository.list_operator_mapping_groups())
    except Exception:  # noqa: BLE001 - without Operator Maps, no NR Mode is out of scope.
        return []


# Why the pairs of the NR Modes of the Operator Maps are out of scope, as the dialog tells it.
MAP_MODES_REASON = 'No network in this NR Mode (NR Modes of its label in the Operator Maps): its calls of it are out of scope in every module'


def excluded_modes_of(repository: Any) -> dict[tuple[str, str], str]:
    """The NR Mode and operator pairs out of scope (``map_excluded_modes``), by NR Mode and every name of the operator in
    the Operator Maps (casefolded): their label (SA · Three)."""
    aliases = _operator_aliases(repository)
    return {(item['nr_mode'], name): f"{item['nr_mode']} · {item['operator']}" for item in map_excluded_modes(repository)
            for name in aliases.get(item['operator'].casefold(), {item['operator'].casefold()})}


# The calls without a Region, out of scope in a workspace whose calls have Regions: nothing tells that they are in a
# region of the team (ticket #160).
NO_REGION = 'No Region'


def regions_mapped(repository: Any) -> bool:
    """Whether any Non-Qualified Call of the workspace has a Region (its CDRs are mapped to Regions)."""
    from src.modules.nq import non_qualified_calls as nq

    with repository.connection() as connection:
        try:
            return connection.execute(f"SELECT 1 FROM {nq.NQ_CALL_LATEST_TABLE} WHERE region <> '' LIMIT 1").fetchone() is not None
        except Exception:  # noqa: BLE001 - before the calls are indexed.
            return False


def scope_of(repository: Any, settings: dict[str, Any]) -> Callable[[Any, Any, Any], tuple[str, str]]:
    """Why a call (region, NR Mode, operator) is out of the queues of every strategy, and its kind (('', '') when it is in
    scope): its region (Vendor B, or none when the calls of the workspace have Regions, 'region'), its operator, not a
    Focus operator of the Operator Maps (both NR Modes, always, 'operator'), or its NR Mode, which its label in the
    Operator Maps has no network in (SA · Three, 'mode')."""
    regions = {name.casefold() for name in settings['excluded_regions']}
    without_region = regions_mapped(repository)
    chosen = excluded_modes_of(repository)
    focus = focus_names(repository)
    label = operator_label(repository)

    def reason(region: Any, nr_mode: Any, operator: Any) -> tuple[str, str]:
        if str(region or '').strip().casefold() in regions:
            return f'{OUT_OF_SCOPE} · {str(region).strip()}', 'region'
        if without_region and not str(region or '').strip():
            return f'{OUT_OF_SCOPE} · {NO_REGION}', 'region'
        mode, name = str(nr_mode or '').upper(), str(operator or '').strip()
        if focus is not None and name.casefold() not in focus:
            return ' · '.join(part for part in (OUT_OF_SCOPE, mode, label(name)) if part), 'operator'
        found = chosen.get((mode, name.casefold()))
        return (f'{OUT_OF_SCOPE} · {found}', 'mode') if found else ('', '')
    return reason


def scope_sql(repository: Any, settings: dict[str, Any] | None = None) -> tuple[str, list[Any]]:
    """The calls in scope as an SQL condition on their region, nr_mode and operator columns, as ``scope_of`` tells them
    apart (NQ Calls in Scope Only): not of a region out of scope nor without a Region (when the calls of the workspace
    have Regions), of a Focus operator of the Operator Maps (when the workspace has any), and not of an NR Mode · operator
    pair out of scope."""
    settings = settings or load_settings(repository)
    operator = "lower(trim(COALESCE(operator, '')))"
    clauses: list[str] = []
    params: list[Any] = []
    regions = sorted({name.casefold() for name in settings['excluded_regions']})
    if regions:
        clauses.append(f"lower(trim(COALESCE(region, ''))) NOT IN ({', '.join('?' for _ in regions)})")
        params.extend(regions)
    if regions_mapped(repository):
        clauses.append("trim(COALESCE(region, '')) <> ''")
    focus = focus_names(repository)
    if focus is not None:
        clauses.append(f"{operator} IN ({', '.join('?' for _ in focus)})")
        params.extend(sorted(focus))
    for mode, name in sorted(excluded_modes_of(repository)):
        clauses.append(f"NOT (upper(COALESCE(nr_mode, '')) = ? AND {operator} = ?)")
        params.extend([mode, name])
    return ('(' + ' AND '.join(clauses) + ')' if clauses else '1', params)


def region_choices(repository: Any) -> list[str]:
    """The regions of the Non-Qualified Calls (but those of the operators excluded in the Operator Maps), for the regions
    out of scope."""
    from src.modules.nq import non_qualified_calls as nq

    excluded = excluded_names(repository)
    with repository.connection() as connection:
        try:
            rows = connection.execute(f"SELECT DISTINCT region, operator FROM {nq.NQ_CALL_LATEST_TABLE} WHERE region <> ''").fetchall()
        except Exception:  # noqa: BLE001 - before the calls are indexed.
            return []
    regions = {str(row[0]) for row in rows if str(row[1] or '').strip().casefold() not in excluded}
    return sorted(regions, key=str.casefold)


def default_step_operators(repository: Any) -> dict[str, list[str]]:
    """The operators each step takes by default, by its NR Mode, by name: the NSA and tracked steps the Focus operators of
    the Operator Maps with Non-Qualified Calls (VF & Three), the SA steps those of them that use SA (VF). Focused Operators
    when the workspace has no Focus operator."""
    from src.modules.mapping.operator_roles import FOCUS, labels_with_role

    labels = labels_with_role(repository, FOCUS)
    if not labels:
        return {mode: [FOCUSED_OPERATORS] for mode in STEP_NR_MODES}
    aliases = _operator_aliases(repository)
    rows = _operator_counts(repository)

    def names(label: str) -> set[str]:
        return aliases.get(label.casefold(), {label.casefold()})
    present = {str(row[0] or '').strip().casefold() for row in rows}
    called = [label for label in labels if names(label) & present] or labels
    with_sa = operators_using_sa(repository, rows)
    sa = called if with_sa is None else [label for label in called if names(label) & with_sa]
    return {'SA': sa, 'NSA': called, 'any': called}


def operator_takes(repository: Any) -> Callable[[list[str], str], bool]:
    """Whether the operators of a step take an operator: the operators chosen (with every name of the CDRs each label of
    the Operator Maps stands for) and, with Focused Operators, the Focus operators of the Operator Maps (every operator
    when the workspace has none)."""
    from src.modules.mapping.operator_roles import FOCUS, names_with_role

    focus = {name.casefold() for name in names_with_role(repository, FOCUS)}
    aliases = _operator_aliases(repository)
    cache: dict[tuple[str, ...], set[str] | None] = {}

    def takes(operators: list[str], operator: str) -> bool:
        key = tuple(operators)
        if key not in cache:
            chosen: set[str] = set()
            every = False
            for value in operators:
                if value == FOCUSED_OPERATORS:
                    every = every or not focus
                    chosen |= focus
                else:
                    name = str(value).strip().casefold()
                    chosen |= aliases.get(name, {name})
            cache[key] = None if every else chosen
        names = cache[key]
        return names is None or operator.strip().casefold() in names
    return takes


def operators_text(operators: list[str]) -> str:
    """The operators of a step in words, as the dialog shows them: Focused Operators, or VF & Three."""
    return ' & '.join(FOCUSED_LABEL if value == FOCUSED_OPERATORS else value for value in operators) or 'No operator'


def operator_choices(repository: Any) -> list[str]:
    """The operators a step can take: the labels of the Operator Maps but the excluded ones, else the operators of the
    Non-Qualified Calls."""
    from src.modules.nq import non_qualified_calls as nq
    from src.modules.mapping.operator_roles import EXCLUDE, labels_with_role

    excluded = {name.casefold() for name in labels_with_role(repository, EXCLUDE)}
    try:
        groups = repository.list_operator_mapping_groups()
    except Exception:  # noqa: BLE001 - without Operator Maps, the operators of the calls.
        groups = []
    labels = [str(group.get('canonical') or '').strip() for group in groups or []]
    labels = [label for label in labels if label and label.casefold() not in excluded]
    if labels:
        return labels
    with repository.connection() as connection:
        try:
            return [str(row[0]) for row in connection.execute(
                f"SELECT DISTINCT operator FROM {nq.NQ_CALL_LATEST_TABLE} WHERE operator <> '' ORDER BY operator COLLATE NOCASE")]
        except Exception:  # noqa: BLE001 - before the calls are indexed.
            return []


def expected_levels(rows: Iterable[Any], high_share: float, medium_share: float,
                    out_of_scope: Callable[[Any], bool] | None = None) -> dict[str, str]:
    """The impact level the conditions of the strategies read for every call of ``rows`` (call_key, campaign_key, operator,
    service, region, nr_mode, impact_state and expected_points): ``impact_levels`` of the Expected Gain of the calls of its
    ``level_group``. During a campaign the Expected Gain is what the failure lost in the latest Final CDR of its NR Mode
    (never that of a Flex campaign);
    once the Final CDR of its campaign is scored, its own points. The Excluded Calls and the calls without Expected Gain
    have no level."""
    pareto: dict[tuple[str, str, str, bool], dict[str, float]] = {}
    for row in rows:
        value = row['expected_points']
        if value is not None and row['impact_state'] != EXCLUDED:
            pareto.setdefault(level_group(row, out_of_scope), {})[str(row['call_key'])] = float(value)
    levels: dict[str, str] = {}
    for points in pareto.values():
        levels.update(impact_levels(points, high_share, medium_share))
    return levels


def apply_rules(repository: Any, username: str, settings: dict[str, Any] | None = None) -> dict[str, int]:
    """Apply the strategy (its steps) to every calculated call and fill the Priority of the open calls with the priority of
    their step while it is empty or still the one they gave (a priority chosen by hand stays, and they stop changing it);
    the Priority of a call whose analysis started never changes."""
    from src.modules.nq import non_qualified_calls as nq

    settings = settings or load_settings(repository)
    ensure_tables(repository)
    options = nq.list_options(repository)
    closed = {item['name'].casefold() for item in options['statuses'] if item['closed']}
    default = nq.untracked_status(repository, options)
    priorities = {name.casefold(): name for name in priority_options(repository)}
    fill = bool(settings['fill_priority'] and priorities)
    strategy = settings['strategy']
    takes = operator_takes(repository)
    steps = strategy_steps(strategy, settings['steps'].get(strategy))
    final_list = settings['final_lists'].get(strategy, True)
    scope_reason = scope_of(repository, settings)
    when = nq.now_iso()
    counts = {'prioritized': 0, 'tracked': 0, 'no_rule': 0, 'out_of_scope': 0, 'priorities_set': 0}
    changed_keys = []
    with repository.connection() as connection:
        rows = connection.execute(
            f"SELECT p.call_key, p.impact_level, p.impact_state, p.repeated, p.prioritization, p.priority_rule, "
            f"p.suggested_priority, p.priority_filled, p.cluster_size, p.consecutive, p.final_list, p.queue, p.queue_step, "
            f"p.queue_list, p.campaign_key, p.impact_points, p.expected_points, l.service, l.nr_mode, l.operator, l.region, l.city, "
            f"l.environment, l.test_name, l.session_type, l.result, "
            f"COALESCE(NULLIF(t.status, ''), ?) AS status, COALESCE(f.value, '') AS priority "
            f'FROM {PRIORITY_TABLE} p JOIN {nq.NQ_CALL_LATEST_TABLE} l ON l.call_key = p.call_key '
            f'LEFT JOIN {nq.NQ_CALL_TRACKING_TABLE} t ON t.call_key = p.call_key '
            f'LEFT JOIN {nq.NQ_FIELD_VALUES_TABLE} f ON f.call_key = p.call_key AND f.field_key = ?',
            (default, PRIORITY_FIELD)).fetchall()
        updates = []
        # The calls of the operators excluded in the Operator Maps count nowhere (the calculation gives them no values).
        excluded_operators = excluded_names(repository)
        rows = [row for row in rows if str(row['operator'] or '').strip().casefold() not in excluded_operators]
        # The levels of the calls in scope compare them with each other only, as the #Calls of the rules.
        levels = expected_levels(rows, settings['high_share'], settings['medium_share'],
                                 lambda row: bool(scope_reason(row['region'], row['nr_mode'], row['operator'])[0]))
        for row in rows:
            # The calls out of scope stay out of the queues whatever the strategy.
            scope = scope_reason(row['region'], row['nr_mode'], row['operator'])[0]
            counts['out_of_scope'] += bool(scope)
            if scope:
                decision, rule, suggestion, queue, step, list_name = NO_RULE, scope, '', '', None, ''
            else:
                decision, rule, suggestion, queue, step, list_name = strategy_decision(strategy, {
                    'scope': scope, 'operator': str(row['operator'] or ''), 'nr_mode': str(row['nr_mode'] or ''),
                    'kind': call_kind(row['service'], row['test_name'], row['session_type']), 'area': call_area(row['environment']),
                    'excluded': row['impact_state'] == EXCLUDED, 'final': bool(row['final_list']), 'level': levels.get(row['call_key'], ''),
                    'repeated': row['repeated'] == 'Yes', 'cluster_size': row['cluster_size'], 'consecutive': row['consecutive'] or '',
                    'result': row['result'] or ''},
                    steps, takes, final_list)
            counts[{PRIORITIZED: 'prioritized', TRACK_ONLY: 'tracked'}.get(decision, 'no_rule')] += 1
            suggestion = priorities.get(suggestion.casefold(), '') if suggestion else ''
            filled = str(row['priority_filled'] or '')
            current = str(row['priority'] or '')
            started = str(row['status']).casefold() != default.casefold()
            if fill and filled != BY_HAND and str(row['status']).casefold() not in closed:
                if filled and current != filled:
                    # Changed (or cleared) by hand: the rules no longer change it.
                    filled = BY_HAND
                elif (filled or not current) and suggestion != current and not (started and current):
                    if suggestion:
                        connection.execute(
                            f'INSERT INTO {nq.NQ_FIELD_VALUES_TABLE} (call_key, field_key, value, updated_by, updated_at) '
                            'VALUES (?, ?, ?, ?, ?) ON CONFLICT(call_key, field_key) DO UPDATE SET value = excluded.value, '
                            'updated_by = excluded.updated_by, updated_at = excluded.updated_at',
                            (row['call_key'], PRIORITY_FIELD, suggestion, username, when))
                    else:
                        connection.execute(f'DELETE FROM {nq.NQ_FIELD_VALUES_TABLE} WHERE call_key = ? AND field_key = ?',
                                           (row['call_key'], PRIORITY_FIELD))
                    nq._record_history(connection, row['call_key'], f'field:{PRIORITY_FIELD}', current, suggestion, username, when)
                    counts['priorities_set'] += 1
                    changed_keys.append(row['call_key'])
                    filled = suggestion
            if (decision, rule, suggestion, filled, queue, step, list_name) != (
                    row['prioritization'], row['priority_rule'], row['suggested_priority'], str(row['priority_filled'] or ''),
                    row['queue'] or '', row['queue_step'], row['queue_list'] or ''):
                updates.append((decision, rule, suggestion, filled, queue, step, list_name, row['call_key']))
        connection.executemany(
            f'UPDATE {PRIORITY_TABLE} SET prioritization = ?, priority_rule = ?, suggested_priority = ?, priority_filled = ?, '
            'queue = ?, queue_step = ?, queue_list = ? WHERE call_key = ?', updates)
    # A status rule that reads the Priority follows it.
    if changed_keys and any(condition.get('field') == PRIORITY_FIELD for rule in nq.status_rules(repository)
                            for condition in rule['conditions']):
        nq.recompute_statuses(repository, username, changed_keys)
    return counts


# ---------------------------------------------------------------------------
# Calculating in the background
# ---------------------------------------------------------------------------
_jobs: dict[str, dict[str, Any]] = {}
_jobs_guard = Lock()


def step_counts(repository: Any, settings: dict[str, Any]) -> dict[str, Any]:
    """How many calls each step of the strategy of ``settings`` takes in the latest campaign with its Final CDR scored of
    each NR Mode (never a Flex campaign): list 1 as during the campaign, list 2 (when the strategy applies it) as once its
    Final CDR is scored. The calls outside the queues count apart, as [name, calls] pairs, the most calls first: those out of scope (``scope``: by
    region, by NR Mode and operator not Focus, SA · EE, and by NR Mode and operator chosen, SA · Three) and, in each list
    (``lists``), the tracked ones
    (by kind, and by operator and NR Mode) and those no step takes (by operator and NR Mode)."""
    from src.modules.nq import non_qualified_calls as nq
    from src.modules.cdr.cdr_auto_selection import is_flex_campaign
    from src.modules.cdr.column_names import campaign_sort_key, compact_campaign_value

    def pairs(counts: dict[str, int]) -> list[list[Any]]:
        return [[name, calls] for name, calls in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]

    strategy = settings['strategy']
    result: dict[str, Any] = {'counts': {}, 'campaigns': [], 'out_of_scope': 0, 'calls': 0,
                              'scope': {'regions': [], 'operators': [], 'modes': []},
                              'lists': {}}
    ensure_tables(repository)
    with repository.connection() as connection:
        rows = [dict(row) for row in connection.execute(
            f"SELECT p.call_key, p.campaign_key, p.impact_level, p.impact_state, p.impact_points, p.expected_points, p.repeated, "
            f"p.cluster_size, p.consecutive, l.service, l.nr_mode, l.campaign, l.operator, l.region, l.environment, l.test_name, "
            f"l.session_type, l.result FROM {PRIORITY_TABLE} p JOIN {nq.NQ_CALL_LATEST_TABLE} l ON l.call_key = p.call_key "
            "WHERE p.final_list = 1")]
    # The latest campaign with its Final CDR of each NR Mode (a Flex campaign, localised in one area, never is).
    latest: dict[str, str] = {}
    for row in rows:
        mode, campaign = str(row['nr_mode'] or '').upper(), str(row['campaign'] or '')
        if is_flex_campaign(campaign):
            continue
        if mode not in latest or campaign_sort_key(campaign) > campaign_sort_key(latest[mode]):
            latest[mode] = campaign
    rows = [row for row in rows if latest.get(str(row['nr_mode'] or '').upper()) == str(row['campaign'] or '')]
    # The calls of the operators excluded in the Operator Maps count nowhere.
    excluded_operators = excluded_names(repository)
    rows = [row for row in rows if str(row['operator'] or '').strip().casefold() not in excluded_operators]
    # The campaigns as the Campaign Maps name them (2026-Q3-SA).
    result['campaigns'] = [compact_campaign_value(name) or name for name in sorted(set(latest.values()), key=campaign_sort_key)]
    scope_reason = scope_of(repository, settings)
    label = operator_label(repository)
    takes = operator_takes(repository)
    steps = strategy_steps(strategy, settings['steps'].get(strategy))
    lists = [CAMPAIGN_LIST] + ([FINAL_LIST] if settings['final_lists'].get(strategy, True) else [])
    # The clusters, hotspots and consecutive failures of the settings being edited, at once (the impact levels follow
    # them in each list).
    places = place_values(repository, settings)
    for row in rows:
        place = places.get(row['call_key'])
        if place:
            row['repeated'], row['cluster_size'], row['consecutive'] = place['repeated'], place['cluster_size'], place['consecutive']
    in_scope = []
    found: dict[str, dict[str, int]] = {'region': {}, 'operator': {}, 'mode': {}}
    for row in rows:
        reason, kind = scope_reason(row['region'], row['nr_mode'], row['operator'])
        if not reason:
            in_scope.append(row)
            continue
        result['out_of_scope'] += 1
        # The region (Vendor B), the operator that is not a Focus operator (SA · EE) or the pair chosen (SA · Three).
        name = reason.split(' · ', 1)[1]
        found[kind][name] = found[kind].get(name, 0) + 1
    result['calls'] = len(in_scope)
    result['scope'] = {'regions': pairs(found['region']), 'operators': pairs(found['operator']), 'modes': pairs(found['mode'])}
    for list_name in lists:
        final = list_name == FINAL_LIST
        by_rule = {step['rule']: step['id'] for step in steps if step['list'] == list_name}
        result['counts'].update({step_id_: 0 for step_id_ in by_rule.values()})
        # The impact levels by the Expected Gain: the calls of a campaign with its Final CDR have their own points, in both
        # lists (during a campaign, its calls take the estimate from the Final CDR before it).
        levels = expected_levels(in_scope, settings['high_share'], settings['medium_share'])
        tracked_kinds: dict[str, int] = {}
        tracked_operators: dict[str, int] = {}
        untaken: dict[str, int] = {}
        for row in in_scope:
            call = {'operator': str(row['operator'] or ''), 'nr_mode': str(row['nr_mode'] or ''),
                    'kind': call_kind(row['service'], row['test_name'], row['session_type']), 'area': call_area(row['environment']),
                    'excluded': row['impact_state'] == EXCLUDED, 'final': final, 'level': levels.get(row['call_key'], ''),
                    'repeated': row['repeated'] == 'Yes', 'cluster_size': row['cluster_size'], 'consecutive': row['consecutive'] or '',
                    'result': row['result'] or ''}
            decision = strategy_decision(strategy, call, steps, takes, True)
            if decision[1] in by_rule:
                result['counts'][by_rule[decision[1]]] += 1
            # The operator with the NR Mode of its campaign (Three NSA), so that no SA call of an operator without SA seems taken.
            operator = f"{label(call['operator']) or 'No operator'} {call['nr_mode'].upper()}".strip()
            if decision[0] == TRACK_ONLY:
                # The Excluded Calls and the Ping tests never enter a queue; the others met no step of a queue.
                call_type = CALL_TYPES[call['kind']] if call['kind'] in CALL_TYPES else ''
                kind = ('Excluded Calls' if call['excluded'] else 'Ping tests' if call['kind'] == PING
                        else f'{call_type} calls no {call_type} step takes')
                tracked_kinds[kind] = tracked_kinds.get(kind, 0) + 1
                tracked_operators[operator] = tracked_operators.get(operator, 0) + 1
            elif decision[0] == NO_RULE:
                untaken[operator] = untaken.get(operator, 0) + 1
        result['lists'][list_name] = {'tracked': pairs(tracked_kinds), 'tracked_operators': pairs(tracked_operators),
                                      'untaken': pairs(untaken)}
    return result


def _workspace_key(path: Any) -> str:
    return str(Path(str(path)).resolve())


def job(database_path: Any) -> dict[str, Any] | None:
    with _jobs_guard:
        current = _jobs.get(_workspace_key(database_path))
        return dict(current) if current else None


def outdated(repository: Any) -> bool:
    """Whether the values were never calculated, or by an earlier version of the calculation (their panel then
    calculates them at once instead of waiting for the server to be idle)."""
    try:
        summary = json.loads(repository.get_workspace_state(SUMMARY_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        summary = {}
    return not isinstance(summary, dict) or summary.get('version') != IMPACT_VERSION


def needs_calculation(repository: Any) -> bool:
    """Whether what the values depend on changed since they were calculated (a calculation that failed is tried again
    once it changes)."""
    stamp = fingerprint(repository)
    return stamp not in {repository.get_workspace_state(FINGERPRINT_STATE_KEY), repository.get_workspace_state(FAILED_STATE_KEY)}


def start(repository: Any, submit: Callable[..., Any], *, username: str = SYSTEM_USER) -> dict[str, Any]:
    """Queue the calculation of the workspace, unless it is already queued or running."""
    key = _workspace_key(repository.db_path)
    with _jobs_guard:
        current = _jobs.get(key)
        if current and current['status'] in {'queued', 'processing'}:
            return dict(current)
        entry = {'status': 'queued', 'queued_at': time.time(), 'started_at': None, 'finished_at': None, 'error': '',
                 'done': 0, 'total': 0, 'current': '', 'result': None}
        _jobs[key] = entry

    def progress(done: int, total: int, step: str) -> None:
        with _jobs_guard:
            entry.update(done=done, total=total, current=step)

    def run() -> None:
        with _jobs_guard:
            entry.update(status='processing', started_at=time.time())
        try:
            result = calculate(repository, progress, username=username)
        except Exception as exc:  # noqa: BLE001 - tried again once what it depends on changes.
            try:
                repository.set_workspace_state(FAILED_STATE_KEY, fingerprint(repository))
                if hasattr(repository, 'try_add_log'):
                    repository.try_add_log(username, 'nq_prioritization_failed', str(exc))
            except Exception:  # noqa: BLE001 - the job reports the failure anyway.
                pass
            with _jobs_guard:
                entry.update(status='failed', error=str(exc), finished_at=time.time())
            return
        with _jobs_guard:
            entry.update(status='ready', result=result, finished_at=time.time())

    submit(run)
    with _jobs_guard:
        return dict(entry)


def status(repository: Any) -> dict[str, Any]:
    """When the values were calculated, whether a calculation runs and the state of each campaign."""
    ensure_tables(repository)
    try:
        summary = json.loads(repository.get_workspace_state(SUMMARY_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        summary = {}
    current = job(repository.db_path)
    with repository.connection() as connection:
        campaigns = [dict(row) for row in connection.execute(
            f'SELECT * FROM {PRIORITY_CAMPAIGNS_TABLE} ORDER BY nr_mode, campaign')]
    from src.modules.cdr.column_names import campaign_sort_key
    campaigns.sort(key=lambda item: (campaign_sort_key(item['campaign']), item['nr_mode']))
    return {'summary': summary if isinstance(summary, dict) else {}, 'campaigns': campaigns,
            'running': bool(current and current['status'] in {'queued', 'processing'}),
            'error': current['error'] if current and current['status'] == 'failed' else ''}


# ---------------------------------------------------------------------------
# The Prioritization panel
# ---------------------------------------------------------------------------
MAX_PANEL_KPIS = 12


def panel(repository: Any, filters: Any, username: str, view: str = 'all') -> dict[str, Any]:
    """The NQ Prioritization of the filtered calls: the calls of each step, the KPIs whose points they lose, the
    repeated issues and the calls to analyse next (prioritized, open and not attended yet) in each queue, and the tracked
    ones apart."""
    from src.modules.nq import non_qualified_calls as nq
    from src.modules.cdr.column_names import compact_campaign_value
    # (The label of each campaign once, not for each of the thousands of calls of a wide selection.)
    campaign_labels: dict[Any, str] = {}

    settings = load_settings(repository)
    options = nq.list_options(repository)
    definitions = nq.list_fields(repository)
    filters = nq._resolve_key_filters(repository, filters if isinstance(filters, dict) else {})
    closed = [item['name'] for item in options['statuses'] if item['closed']]
    # The NQ Call Status decides (tickets #172, #173): a prioritized call is in its queue while its status is one of the
    # queues (waiting for an analyst or under analysis); it waits while its status is one of the calls nobody attended.
    lists = nq.queue_statuses(options, nq.status_rules(repository))
    in_queue_names = {name.casefold() for name in lists['in_queue']}
    waiting_names = {name.casefold() for name in lists['waiting']}
    # Open: not analysed yet, waiting or under analysis (ticket #306).
    analysed_names = {name.casefold() for name in lists['analysed']}
    base, base_params = nq._base_sql(nq.untracked_status(repository, options), repository, nq._scope(filters))
    where, params = nq._filter_sql(filters, username, closed, definitions)
    with repository.connection() as connection:
        base, base_params = nq._materialized(connection, base, base_params, bool(nq._scope(filters)))
        rows = [dict(row) for row in connection.execute(
            f'WITH calls AS ({base}) SELECT call_key, join_id, service, nr_mode, campaign, operator, result, start_time, status, '
            'updated_at, attended_at, comment_count, team, analyst, root_category, field_values_json, impact_points, impact_level, impact_state, '
            'impact_json, place_label, repetitions, repeated_campaigns, repeated, prioritization, priority_rule, '
            'suggested_priority, queue, queue_step, queue_list, expected_points, expected_campaign, test_name, session_type, '
            'cluster_key, cluster_size, consecutive_key, consecutive_size, repeat_key, repeat_size '
            f'FROM calls{where}',
            [*base_params, *params])]
    # The cluster of each call, of its NR Mode (as the rules count it, and as its hotspot and consecutive failures keep to
    # it), whatever NR Modes the filters choose: a cluster never mixes the calls of two NR Modes.
    for row in rows:
        row['group_key'], row['group_size'] = row['repeat_key'], row['repeat_size']
        row['repeated'] = 'Yes' if row['group_key'] else 'No'
    is_open = [str(row['status'] or '').casefold() not in analysed_names for row in rows]
    attended = [str(row['status'] or '').casefold() not in waiting_names for row in rows]
    listed = [str(row['status'] or '').casefold() in in_queue_names for row in rows]
    strategy = settings['strategy']
    # The calls of each step of the strategy, in their order, then those none takes.
    # Each step with its number and list, its fields as the Prioritization Rules show them (NR Mode, Call Type, Area,
    # Condition and queue, with their keys for their colours) and what it takes in short and in full.
    entries = [{'kind': 'step', 'name': step['rule'], 'number': step['number'], 'label': step['label'], 'conditions': step['takes'],
                'criterion': f"{step['queue']} queue" if step['queue'] else 'Tracked',
                'priority': step['priority'], 'track_priority': '', 'list': step['list'],
                'operators': operators_text(step['operators']), 'nr_mode': step['nr_mode'], 'call_type': CALL_TYPES[step['call_type']],
                'area': STEP_AREAS[step['area']], 'condition': step_conditions_text(step['conditions'], step['joins']),
                'queue': STEP_QUEUES[step['queue']]}
               for step in strategy_steps(strategy, settings['steps'].get(strategy))
               if step['list'] == CAMPAIGN_LIST or settings['final_lists'].get(strategy, True)]
    unruled_text = 'The calls of the operators no step takes'
    # The calls out of scope, one entry whatever their reason.
    modes = [f"{item['nr_mode']} · {item['operator']}" for item in settings['excluded_modes']]
    entries.append({'kind': OUT_OF_SCOPE_KIND, 'name': OUT_OF_SCOPE, 'number': None, 'list': '',
                    'label': 'Regions, operators and NR Mode · operator pairs out of scope', 'conditions': 'The calls of the regions'
                    + (f" ({', '.join(settings['excluded_regions'])})" if settings['excluded_regions'] else '')
                    + ' and without a Region, of the operators that are not Focus operators and of the NR Mode · operator pairs'
                    + (f" ({', '.join(modes)})" if modes else '') + ' out of scope',
                    'criterion': 'Out of the queues',
                    'priority': '', 'track_priority': '', 'operators': ''})
    order = {entry['name']: index for index, entry in enumerate(entries)}
    # Waiting: open and not attended yet (a waiting status); In queue: in a status of the queues (waiting or under analysis).
    rules = [{**entry, 'calls': 0, 'prioritized': 0, 'tracked': 0, 'points': 0.0, 'open': 0, 'attended': 0, 'waiting': 0,
              'in_queue': 0} for entry in entries]
    unruled = {'kind': 'none', 'name': '', 'number': None, 'list': '', 'label': unruled_text, 'conditions': unruled_text,
               'criterion': '', 'priority': '', 'track_priority': '', 'operators': '',
               'calls': 0, 'prioritized': 0, 'tracked': 0, 'points': 0.0, 'open': 0, 'attended': 0, 'waiting': 0, 'in_queue': 0}
    levels: dict[str, int] = {}
    kpis: dict[tuple[str, str, str], dict[str, Any]] = {}
    clusters: dict[str, dict[str, Any]] = {}
    spots: dict[str, dict[str, Any]] = {}
    runs: dict[str, dict[str, Any]] = {}
    queue: list[dict[str, Any]] = []
    # The open calls in a status of the queues that only a tracked step takes, in no team queue.
    tracked: list[dict[str, Any]] = []
    for row, opened, followed, in_queue in zip(rows, is_open, attended, listed):
        points = float(row['impact_points'] or 0)
        name = OUT_OF_SCOPE if str(row['priority_rule'] or '').startswith(OUT_OF_SCOPE) else row['priority_rule']
        entry = rules[order[name]] if name in order else unruled
        entry['calls'] += 1
        entry['prioritized'] += row['prioritization'] == PRIORITIZED
        entry['tracked'] += row['prioritization'] == TRACK_ONLY
        entry['points'] += points
        entry['open'] += opened
        entry['attended'] += followed
        entry['waiting'] += opened and not followed
        entry['in_queue'] += opened and in_queue
        level = row['impact_level'] or 'Waiting'
        levels[level] = levels.get(level, 0) + 1
        try:
            lost = json.loads(row['impact_json'] or '[]')
        except (TypeError, ValueError):
            lost = []
        for item in lost if isinstance(lost, list) else []:
            if isinstance(item, dict):
                key = (str(item.get('code') or ''), str(item.get('kpi') or ''), str(item.get('environment') or ''))
                kpi = kpis.setdefault(key, {'code': key[0], 'kpi': key[1], 'category': str(item.get('category') or ''),
                                            'environment': key[2], 'calls': 0, 'points': 0.0})
                kpi['calls'] += 1
                kpi['points'] += float(item.get('points') or 0)
        kind = KIND_LABELS[call_kind(row['service'], row['test_name'], row['session_type'])]
        # Its hotspot, its run of consecutive failures and its cluster, when they hold 2 or more failures.
        for groups, key, size in ((spots, row['cluster_key'], row['cluster_size']), (runs, row['consecutive_key'], row['consecutive_size']),
                                  (clusters, row['group_key'], row['group_size'])):
            if not key or (size or 0) < 2:
                continue
            campaign = campaign_labels.get(row['campaign'])
            if campaign is None:
                campaign = campaign_labels[row['campaign']] = compact_campaign_value(row['campaign']) or str(row['campaign'] or '')
            group = groups.setdefault(key, {
                'key': key, 'operator': str(row['operator'] or ''), 'nr_mode': str(row['nr_mode'] or ''), 'campaign': campaign,
                'size': int(size), 'calls': 0, 'kinds': {KIND_LABELS[name]: 0 for name in (VOICE, WHATSAPP, DATA)}, 'places': {},
                'times': [], 'points': 0.0, 'open': 0, 'categories': {}, 'nr_modes': {}, 'campaign_names': {}})
            group['calls'] += 1
            mode = str(row['nr_mode'] or 'Unknown')
            group['nr_modes'][mode] = group['nr_modes'].get(mode, 0) + 1
            group['campaign_names'][campaign] = group['campaign_names'].get(campaign, 0) + 1
            group['kinds'][kind] = group['kinds'].get(kind, 0) + 1
            if row['place_label']:
                group['places'][row['place_label']] = group['places'].get(row['place_label'], 0) + 1
            if row['start_time']:
                group['times'].append(str(row['start_time']))
            group['points'] += points
            group['open'] += opened
            if row['root_category']:
                group['categories'][row['root_category']] = group['categories'].get(row['root_category'], 0) + 1
        if opened and in_queue:
            # Under analysis: in the queue, no longer waiting.
            row['in_analysis'] = followed
            if row['prioritization'] == PRIORITIZED:
                queue.append(row)
            elif row['prioritization'] == TRACK_ONLY:
                tracked.append(row)

    def priority_of(row: dict[str, Any]) -> str:
        try:
            values = json.loads(row['field_values_json'] or '{}') or {}
        except (TypeError, ValueError):
            values = {}
        return str(values.get(PRIORITY_FIELD) or row['suggested_priority'] or '')
    # The queues listed by hotspots (ticket #123): each hotspot with at least the Minimum hotspot size of failures of the
    # queue among the filtered calls, in the order of its first waiting call; the waiting calls of the queue out of such a
    # hotspot are listed apart, one by one. The calls of a hotspot are analysed together (ticket #126): a hotspot with calls
    # prioritized in such a queue takes along its Track only calls, which keep their Priority and leave the Tracked calls
    # (a hotspot with prioritized calls in several of these queues goes to the one with most of them, then the first).
    owners: dict[str, dict[str, int]] = {}
    for row in rows:
        if row['prioritization'] == PRIORITIZED and row['queue'] in settings['hotspot_queues'] and row['cluster_key']:
            counts = owners.setdefault(row['cluster_key'], {})
            counts[row['queue']] = counts.get(row['queue'], 0) + 1
    spot_queue = {key: min(counts, key=lambda name: (-counts[name], QUEUE_ORDER.index(name) if name in QUEUE_ORDER else len(QUEUE_ORDER)))
                  for key, counts in owners.items()}

    def queue_of_spot(row: dict[str, Any]) -> str:
        """The queue a call counts in for its hotspot: its own, or that of its hotspot for a Track only call."""
        if row['prioritization'] == PRIORITIZED:
            return str(row['queue'] or '')
        return spot_queue.get(row['cluster_key'] or '', '') if row['prioritization'] == TRACK_ONLY else ''
    queue_spots: dict[tuple[str, str], int] = {}
    # The calls of the queue in each hotspot that no longer wait: under analysis (in progress), or analysed.
    spot_states: dict[tuple[str, str], dict[str, int]] = {}
    for row, opened, followed in zip(rows, is_open, attended):
        name = queue_of_spot(row)
        if name and row['cluster_key']:
            spot = (name, row['cluster_key'])
            queue_spots[spot] = queue_spots.get(spot, 0) + 1
            counts = spot_states.setdefault(spot, {'progress': 0, 'analysed': 0, 'tracked': 0})
            counts['progress'] += bool(opened and followed)
            counts['analysed'] += not opened
            counts['tracked'] += row['prioritization'] == TRACK_ONLY
    # The waiting Track only calls a hotspot of a queue takes along, with the queue of their hotspot.
    joined = [{**row, 'queue': spot_queue[row['cluster_key']]} for row in tracked
              if row['cluster_key'] in spot_queue
              and queue_spots.get((spot_queue[row['cluster_key']], row['cluster_key']), 0) >= settings['min_hotspot_calls']]
    joined_keys = {row['call_key'] for row in joined}
    tracked = [row for row in tracked if row['call_key'] not in joined_keys]
    queue = [*queue, *joined]
    # A queue per team, in the order the analysts take its calls.
    queues = []
    names = priority_options(repository) or list(STRATEGY_PRIORITY_NAMES)
    # The queues of the steps of the strategy: Voice and Data, or the Unique queue of a strategy of one queue.
    used = {entry.get('queue') for entry in entries if entry.get('kind') == 'step'} | {row['queue'] for row in queue}
    # The view of the queues the user chose (ticket #122), with the waiting calls of every view.
    view = view if view in QUEUE_VIEWS else VIEW_ALL
    queue_teams, user_teams = queue_context(repository, username, settings)
    views = {name: sum(in_view(name, row, username, user_teams, queue_teams) for row in queue) for name in QUEUE_VIEWS}
    waiting_total = len(queue)
    queue_names = [name for name in QUEUE_ORDER if name in used] or [VOICE_QUEUE, DATA_QUEUE]
    # The waiting calls of each view in each queue (ticket #126), as the views tell them.
    view_queues = {view_name: {name: sum(row['queue'] == name and in_view(view_name, row, username, user_teams, queue_teams)
                                         for row in queue) for name in queue_names} for view_name in QUEUE_VIEWS}
    for name in queue_names:
        members = [{**row, 'priority': priority_of(row)} for row in queue
                   if row['queue'] == name and in_view(view, row, username, user_teams, queue_teams)]
        # The calls under analysis first, then those waiting, each in the order the analysts take them.
        ordered = sorted(order_queue(members, names), key=lambda row: not row.get('in_analysis'))
        queues.append({'name': name, 'total': len(members), 'rows': ordered, 'team': queue_teams.get(name, ''),
                       'in_analysis': sum(bool(row.get('in_analysis')) for row in members)})
    queue = []
    tracked = sorted(order_queue([{**row, 'priority': priority_of(row)} for row in tracked
                                  if in_view(view, row, username, user_teams, queue_teams)], names),
                     key=lambda row: not row.get('in_analysis'))
    # Every hotspot, run of consecutive failures and cluster among the filtered calls, the most calls first: its main site
    # (the place of most of its calls), its NR Modes and campaigns (the most calls first), the start of its first and last
    # call and its calls of each call type.
    spot_rows, run_rows, issue_rows = (sorted(groups.values(), key=lambda item: (-item['calls'], -item['points'], item['operator'].casefold(),
                                                                                  item['key'])) for groups in (spots, runs, clusters))
    for item in (*spot_rows, *run_rows, *issue_rows):
        for name in ('nr_modes', 'campaign_names'):
            item[name] = dict(sorted(item[name].items(), key=lambda pair: (-pair[1], pair[0])))
        places = item.pop('places')
        times = sorted(item.pop('times'))
        item['place'] = max(places.items(), key=lambda pair: (pair[1], pair[0]))[0] if places else ''
        item['places'] = len(places)
        item['first'], item['last'] = (times[0], times[-1]) if times else ('', '')
        item['points'] = round(item['points'], 2)
        categories = item.pop('categories')
        item['category'] = max(categories.items(), key=lambda pair: (pair[1], pair[0]))[0] if categories else ''
    # A short ID for each group, the same whatever the filters: H (hotspot), T (time-window issue) or C (cluster), and the
    # start of the key of its first call, longer where two groups of a table
    # would share it.
    for letter, items in (('H', spot_rows), ('T', run_rows), ('C', issue_rows)):
        for length in range(6, 33):
            taken: dict[str, int] = {}
            for item in items:
                taken[group_id(letter, item['key'], length)] = taken.get(group_id(letter, item['key'], length), 0) + 1
            for item in items:
                if 'id' not in item and taken[group_id(letter, item['key'], length)] == 1:
                    item['id'] = group_id(letter, item['key'], length)
            if all('id' in item for item in items):
                break
        for item in items:
            item.setdefault('id', group_id(letter, item['key'], 32))
    for entry in (*rules, unruled):
        entry['points'] = round(entry['points'], 2)
    level_order = [name for name, _color in nq_catalog.IMPACT_LEVELS]
    spot_info = {item['key']: item for item in spot_rows}

    def hotspot_owners(members: list[dict[str, Any]]) -> list[dict[str, Any]]:
        counts: dict[tuple[str, str], int] = {}
        for row in members:
            if row['analyst']:
                counts[(QUEUE_ANALYST, str(row['analyst']))] = counts.get((QUEUE_ANALYST, str(row['analyst'])), 0) + 1
            elif row['team']:
                counts[(QUEUE_TEAM, str(row['team']))] = counts.get((QUEUE_TEAM, str(row['team'])), 0) + 1
        ordered = sorted(counts.items(), key=lambda pair: (pair[0][0] != QUEUE_ANALYST, -pair[1], pair[0][1].casefold()))
        return [{'kind': kind, 'name': name, 'count': count} for (kind, name), count in ordered]

    def hotspot_queue(item: dict[str, Any]) -> dict[str, Any]:
        spots_of: dict[str, list[dict[str, Any]]] = {}
        singles = []
        for row in item['rows']:
            key = row['cluster_key']
            if key and queue_spots.get((item['name'], key), 0) >= settings['min_hotspot_calls']:
                spots_of.setdefault(key, []).append(row)
            else:
                singles.append(row)
        listed = []
        for position, (key, members) in enumerate(spots_of.items(), start=1):
            info, first = spot_info.get(key) or {}, members[0]
            gains = [float(row['expected_points']) for row in members if row.get('expected_points') is not None]
            levels_of = [row['impact_level'] for row in members if row['impact_level']]
            listed.append({
                'position': position, 'key': key, 'id': info.get('id') or group_id('H', key, 32),
                'place': info.get('place', ''), 'places': info.get('places', 0), 'first': info.get('first', ''),
                'last': info.get('last', ''), 'operator': first['operator'], 'nr_mode': first['nr_mode'],
                'campaign': compact_campaign_value(first['campaign']) or first['campaign'], 'priority': first['priority'],
                'step': first.get('queue_step'), 'list': first.get('queue_list') or '', 'rule': first['priority_rule'],
                'waiting': sum(not row.get('in_analysis') for row in members), 'calls': queue_spots[(item['name'], key)],
                'in_progress': spot_states[(item['name'], key)]['progress'], 'analysed': spot_states[(item['name'], key)]['analysed'],
                # Its Track only calls, which it takes along (ticket #126).
                'tracked': spot_states[(item['name'], key)]['tracked'],
                'assigned': sum(queue_state(row) == QUEUE_ANALYST for row in members),
                # Who has its waiting calls: each analyst, else each team, with how many calls, the most first.
                'owners': hotspot_owners(members),
                'gain': round(sum(gains), 2) if gains else None,
                'level': min(levels_of, key=lambda name: level_order.index(name) if name in level_order else len(level_order))
                if levels_of else '',
                'call_keys': [row['call_key'] for row in members],
                # Those without an analyst yet, which Take gives the user (ticket #122).
                'free_keys': [row['call_key'] for row in members if not row['analyst']]})
        # The waiting calls of all its hotspots, those listed or not (ticket #126).
        return {'hotspots': listed[:settings['capacity']], 'hotspot_total': len(listed), 'singles': singles,
                'hotspot_calls': sum(item['waiting'] for item in listed)}

    def next_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Next to analyse: every call under analysis, then the first waiting calls up to the capacity of the queue."""
        analysing = [row for row in rows if row.get('in_analysis')]
        return [*analysing, *[row for row in rows if not row.get('in_analysis')][:settings['capacity']]]

    def queue_row(row: dict[str, Any], position: int) -> dict[str, Any]:
        return {'position': position, 'call_key': row['call_key'], 'join_id': row['join_id'], 'operator': row['operator'],
                'service': nq.SERVICE_LABELS.get(str(row['service']), str(row['service'])), 'nr_mode': row['nr_mode'],
                'campaign': compact_campaign_value(row['campaign']) or row['campaign'], 'result': row['result'],
                'start_time': row['start_time'], 'rule': row['priority_rule'], 'priority': priority_of(row), 'step': row.get('queue_step'),
                'points': None if row['impact_points'] is None else round(float(row['impact_points']), 2),
                'gain': None if row.get('expected_points') is None else round(float(row['expected_points']), 2),
                'gain_campaign': row.get('expected_campaign') or '', 'list': row.get('queue_list') or '',
                'level': row['impact_level'], 'repetitions': row['repetitions'], 'place': row['place_label'],
                'team': row['team'], 'analyst': row['analyst'], 'state': queue_state(row),
                # Its NQ Call Status, and whether it is under analysis (no longer waiting) in its queue.
                'status': row['status'], 'in_analysis': bool(row.get('in_analysis')),
                # The team of its queue, for a call without a team of its own.
                'queue_team': '' if row['team'] else queue_teams.get(str(row['queue'] or ''), '')}
    return {
        'status': status(repository),
        'strategy': {'key': strategy, 'label': strategy_labels(settings)[strategy]},
        # Every strategy by its name, for the selector of the panel.
        'strategies': strategy_labels(settings),
        'settings': {key: settings[key] for key in ('high_share', 'medium_share', 'min_calls', 'previous_quarters', 'cluster_isd',
                                                    'spot_meters', 'cluster_road_meters', 'consecutive_minutes', 'consecutive_isd',
                                                    'consecutive_city_meters', 'consecutive_road_meters', 'hotspot_join', 'capacity',
                                                    'hotspot_queues', 'min_hotspot_calls', 'queue_teams')},
        # The view of the queues, the waiting calls of each view and the teams of the user (ticket #122).
        'view': view, 'views': views, 'view_queues': view_queues, 'user_teams': sorted(user_teams),
        'totals': {
            'calls': len(rows), 'prioritized': sum(row['prioritization'] == PRIORITIZED for row in rows),
            'tracked': sum(row['prioritization'] == TRACK_ONLY for row in rows),
            'high': sum(row['impact_level'] == IMPACT_HIGH for row in rows),
            'repeated': sum(row['repeated'] == 'Yes' for row in rows), 'places': len(issue_rows),
            'points': round(sum(float(row['impact_points'] or 0) for row in rows), 2),
            # Every waiting call of the queues, whatever the view.
            'next': waiting_total,
            'waiting': sum(not row['impact_state'] for row in rows),
        },
        'levels': [{'value': name, 'count': levels[name], 'color': dict(nq_catalog.IMPACT_LEVELS).get(name, '')}
                   for name in sorted(levels, key=lambda name: level_order.index(name) if name in level_order else len(level_order))],
        'rules': [*rules, *([unruled] if unruled['calls'] else [])],
        'kpis': sorted(({**item, 'points': round(item['points'], 2)} for item in kpis.values()),
                       key=lambda item: (-item['points'], item['code'], item['environment']))[:MAX_PANEL_KPIS],
        # Every hotspot, every run of consecutive failures and every cluster among the filtered calls, the most calls first.
        'hotspots': spot_rows, 'consecutive': run_rows,
        'issues': issue_rows, 'issue_count': len(issue_rows),
        'queue': [queue_row(row, position) for position, row in enumerate(next_rows(queue), start=1)],
        'queues': [{'name': item['name'], 'total': item['total'], 'team': item['team'], 'in_analysis': item['in_analysis'],
                    'rows': [queue_row(row, position) for position, row in enumerate(next_rows(item['rows']), start=1)],
                    # A queue listed by hotspots: its hotspots, and its other waiting calls one by one.
                    **({'by_hotspots': True, 'hotspots': grouped['hotspots'], 'hotspot_total': grouped['hotspot_total'],
                        'hotspot_calls': grouped['hotspot_calls'],
                        'singles_total': len(grouped['singles']),
                        'singles': [queue_row(row, position)
                                    for position, row in enumerate(next_rows(grouped['singles']), start=1)]}
                       if (grouped := hotspot_queue(item) if item['name'] in settings['hotspot_queues'] else None) else {})}
                   for item in queues],
        # The tracked calls, which no team takes, in the same order (the panel folds them below the queues).
        'tracked': {'name': 'Tracked', 'total': len(tracked), 'in_analysis': sum(bool(row.get('in_analysis')) for row in tracked),
                    'rows': [queue_row(row, position) for position, row in enumerate(next_rows(tracked), start=1)]},
    }
