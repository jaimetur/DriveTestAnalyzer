"""The NQ Analysis Center catalog: sections, fields, root cause catalog and automatic status rules.

Every Non-Qualified Call is followed up with the fields of a workspace catalog, grouped in six
sections (General, RCA, Failure Event, Analysis, Implementation and Planning). A field gets its
value from one source:

- ``user``: entered by the analysts (lists, text, numbers, dates, Yes / No);
- ``tracking``: the follow-up of the call (status, team, analyst, reviewer, last change, comments and the
  selected root category and cause);
- ``cdr``: an indexed call field or a CDR column (read only);
- ``rca``: the RadioLogs RCA results imported by JOIN_ID (read only);
- ``derived``: a list value derived from call fields by keywords (for example the Session Type
  summary CALL / MULTI-RAB / WhatsApp);
- ``priority``: a value of the NQ Prioritization (see ``nq_prioritization``): the scoring impact, the
  repetitions and the prioritization rule of the call (read only).

The root cause catalog groups the Root Categories and the Root Causes of the analysts under the
technical Domains (RF, RAN, CORE, E2E…): categories and causes are chosen independently, and
the domain of each one gives the colour, the grouping of the lists and the domain statistics.

The NQ Call Status follows ordered rules on the phase fields (Analysis, Implementation and
Planning status, or any other list or Yes / No field): the first rule whose conditions hold
gives the status, else the first status of the list. Rules name list values, so renaming a
value renames it in the rules and removing it removes it from them.

This module has no database access: it holds the defaults, validation and the Excel catalog
format shared by ``non_qualified_calls``.
"""

from __future__ import annotations

import re
from functools import lru_cache
from io import BytesIO
from typing import Any

COLOR_PATTERN = re.compile(r'#[0-9a-fA-F]{6}')
_KEY = re.compile(r'[^a-z0-9]+')

# -- sections -----------------------------------------------------------------------------------
# The six sections of the Analysis Center, in the order of the call panel tabs. Implementation and Planning
# share one tab, in green (Planning darker); Failure Event is red. Their names and colours are editable; their keys are fixed.
SECTIONS = (
    ('general', 'General', '#0070C0'),
    ('rca', 'RCA', '#FFC000'),
    ('failure_event', 'Failure Details', '#FF0000'),
    ('analysis', 'Analysis', '#7030A0'),
    ('implementation', 'Implementation', '#00B050'),
    ('planning', 'Planning', '#00843D'),
)
# The colours of the first layout, replaced once while unchanged.
FIRST_SECTION_COLORS = {'failure_event': '#00B050', 'implementation': '#C55A11', 'planning': '#FF0000'}
# The section names of the first layout, renamed once while unchanged.
FIRST_SECTION_LABELS = {'failure_event': 'Failure Event'}
# The order of the Analysis fields in the first layout, replaced once while unchanged.
FIRST_ANALYSIS_ORDER = ('analysis_status', 'proposed_measure', 'tunnel_failure', 'failure_latitude', 'failure_longitude',
                        'problem_location', 'solution_location', 'needed_technology', 'findings')
SECTION_KEYS = tuple(key for key, _label, _color in SECTIONS)

# -- fields --------------------------------------------------------------------------------------
FIELD_TYPES = {
    'list': 'List', 'text': 'Text', 'long_text': 'Long text', 'number': 'Number', 'date': 'Date', 'yes_no': 'Yes / No',
}
FIELD_SOURCES = {
    'user': 'Entered by the analysts', 'tracking': 'Follow-up of the call', 'cdr': 'From the CDR',
    'rca': 'From the RadioLogs RCA', 'dta': 'From the DT Analyzer RCA', 'derived': 'Derived from the call',
    'priority': 'From the NQ Prioritization',
}
# The CDR values of the NetCheck RCA, filtered by filters of their own (Failure Classification, Category, Subcategory).
NETCHECK_RCA_REFS = ('failure_classification', 'failure_category', 'failure_subcategory')
# The short texts filtered by their values: those found by the tool (RCA, CDR, NQ Prioritization IDs).
TEXT_FILTER_SOURCES = frozenset({'dta', 'rca', 'cdr', 'priority'})


def is_filter_field(field: dict[str, Any]) -> bool:
    """Whether a catalog field has a filter ``field:<key>`` in the Filters panel: its lists and Yes / No fields, the short
    texts found by the tool and those the tool suggests to the analysts (the follow-up and the NetCheck RCA have filters
    of their own). non_qualified_calls.js (isFilterField) follows the same rule."""
    source, kind = field.get('source'), field.get('type')
    if source == 'tracking' or (source == 'cdr' and field.get('source_ref') in NETCHECK_RCA_REFS):
        return False
    if kind in {'list', 'yes_no'}:
        return True
    return kind == 'text' and (source in TEXT_FILTER_SOURCES or bool(field.get('suggest_from')))


# Follow-up values a tracking field shows.
TRACKING_REFS = {
    'status': 'NQ Call Status', 'team': 'Team', 'analyst': 'Analyst', 'reviewer': 'Reviewer', 'updated_at': 'Last modification',
    'comments': 'Comments', 'root_category': 'Root Category', 'root_cause': 'Root Cause', 'root_technology': 'Root Technology',
}
# Values of the imported RadioLogs RCA results; any other column of the file is kept as well.
RCA_REFS = {
    'auto_rca_category_a': 'RadioLogs RCA Category A', 'auto_rca_subcategory_a': 'RadioLogs RCA Subcategory A',
    'auto_rca_category_b': 'RadioLogs RCA Category B', 'auto_rca_subcategory_b': 'RadioLogs RCA Subcategory B',
    'rca_initial_category': 'RadioLogs RCA Initial Category', 'rca_initial_cause': 'RadioLogs RCA Initial Subcategory',
    'rca_category': 'RadioLogs RCA Suggested Category', 'rca_cause': 'RadioLogs RCA Suggested Cause', 'rca_evidence': 'RadioLogs RCA Evidence',
}
# Values of the DT Analyzer RCA (see nq_dta_rca): what it finds on the root cause catalog, the rule and the evidence.
DTA_REFS = {
    'dta_domain': 'DT Analyzer RCA Root Domain', 'dta_category': 'DT Analyzer RCA Root Category',
    'dta_cause': 'DT Analyzer RCA Root Cause', 'dta_rule': 'DT Analyzer RCA Rule',
    'dta_evidence': 'DT Analyzer RCA Evidence', 'dta_technology': 'DT Analyzer RCA Root Technology',
    'dta_confidence': 'DT Analyzer RCA Confidence', 'dta_shared_failure': 'Shared Failure',
}
# Values of the NQ Prioritization (see nq_prioritization): their name and type, and the values of its lists.
PRIORITY_REFS = {
    'impact_level': 'Scoring Impact', 'impact_points': 'Scoring Points Lost', 'impact_kpis': 'Scoring KPIs Lost',
    'repeated': 'Repeated Issue', 'repetitions': 'Repetitions', 'repeated_campaigns': 'Repeated Campaigns',
    'place_label': 'Repetition Place', 'prioritization': 'Prioritization', 'priority_rule': 'Prioritization Rule',
    'queue': 'Prioritization Queue', 'expected_points': 'Expected Gain', 'hotspot_id': 'Hotspot ID', 'consecutive_id': 'Time-Window ID',
    'cluster_id': 'Cluster ID',
}
PRIORITY_TYPES = {
    'impact_level': 'list', 'impact_points': 'number', 'impact_kpis': 'text', 'repeated': 'yes_no', 'repetitions': 'number',
    'repeated_campaigns': 'number', 'place_label': 'text', 'prioritization': 'list', 'priority_rule': 'list',
    'queue': 'list', 'expected_points': 'number', 'hotspot_id': 'text', 'consecutive_id': 'text', 'cluster_id': 'text',
}
PRIORITY_NUMBERS = frozenset(ref for ref, kind in PRIORITY_TYPES.items() if kind == 'number')
IMPACT_HIGH, IMPACT_MEDIUM, IMPACT_LOW = 'High', 'Medium', 'Low'
IMPACT_NONE, IMPACT_NOT_SCORED, IMPACT_EXCLUDED = 'No impact', 'Not scored', 'Excluded from Scoring'
IMPACT_LEVELS = ((IMPACT_HIGH, '#c8102e'), (IMPACT_MEDIUM, '#e08a1e'), (IMPACT_LOW, '#3a7fc1'), (IMPACT_NONE, '#9aa5ad'),
                 (IMPACT_NOT_SCORED, '#c4ccd2'), (IMPACT_EXCLUDED, '#7b8790'))
PRIORITIZED, TRACK_ONLY, NO_RULE = 'Prioritized', 'Track only', 'No rule'
PRIORITIZATION_VALUES = ((PRIORITIZED, '#2e8b57'), (TRACK_ONLY, '#9aa5ad'), (NO_RULE, '#c4ccd2'))
# The queues of the teams of the strategies.
QUEUE_VALUES = (('Voice', '#1366d6'), ('Data', '#0b8a7a'), ('Unique', '#b0234f'))


def priority_options(ref: str, rule_names: list[str] = ()) -> list[dict[str, Any]]:
    """The values of a list of the NQ Prioritization: the impact levels, the prioritizations, the queues or the steps and
    rules."""
    values = {'impact_level': IMPACT_LEVELS, 'prioritization': PRIORITIZATION_VALUES, 'queue': QUEUE_VALUES,
              'priority_rule': tuple((name, '') for name in rule_names)}.get(ref, ())
    return [{'name': name, 'color': color, 'keywords': []} for name, color in values]


# The values of the confidence of the DT Analyzer RCA (nq_dta_rca.CONFIDENCES), with their colours.
DTA_CONFIDENCE_VALUES = (('High', '#2e8b57'), ('Medium', '#e08a1e'), ('Low', '#9aa5ad'), ('Learned', '#245a96'))


def dta_options(ref: str) -> list[dict[str, Any]]:
    """The values of a list of the DT Analyzer RCA: those of its confidence."""
    values = DTA_CONFIDENCE_VALUES if ref == 'dta_confidence' else ()
    return [{'name': name, 'color': color, 'keywords': []} for name, color in values]


MAX_FIELDS = 120
MAX_FIELD_TEXT = 2000
MAX_LONG_TEXT = 20000
YES_NO = ('Yes', 'No')


def _clean(value: Any, limit: int = 80) -> str:
    return re.sub(r'\s+', ' ', str(value if value is not None else '')).strip()[:limit]


def field_key(label: str, taken: set[str]) -> str:
    """A stable key from a field name, unique among ``taken``."""
    base = _KEY.sub('_', label.casefold()).strip('_')[:40] or 'field'
    key, index = base, 2
    while key in taken:
        key, index = f'{base}_{index}', index + 1
    return key


# The colours of the priorities P1 to P8, as the queues and the steps of the NQ Prioritization show them.
PRIORITY_COLORS = ('#c92a2a', '#e8590c', '#d97706', '#5c940d', '#0c8599', '#1971c2', '#6741d9', '#5f6b7a')


def _option(name: str, color: str = '', keywords: tuple[str, ...] = (), final: bool = False) -> dict[str, Any]:
    # A final value ends its phase (Finished, Implemented, Planned...): choosing it warns while fields of the analysts are
    # still empty (ticket #121).
    return {'name': name, 'color': color, 'keywords': list(keywords), **({'final': True} if final else {})}


def _field(key: str, label: str, section: str, field_type: str, source: str = 'user', ref: str = '', *,
           options: tuple[dict[str, Any], ...] = (), in_table: bool = False, in_summary: bool = False,
           suggest_from: str = '', description: str = '') -> dict[str, Any]:
    return {
        'key': key, 'label': label, 'section': section, 'type': field_type, 'source': source, 'source_ref': ref,
        'options': [dict(option) for option in options], 'in_table': in_table, 'in_export': True, 'in_summary': in_summary,
        'required_to_close': False, 'suggest_from': suggest_from, 'description': description, 'applies_when': [],
    }


_GREY, _AMBER, _GREEN, _RED, _BLUE, _SLATE = '#9aa5ad', '#e08a1e', '#2e8b57', '#b0234f', '#245a96', '#7b8790'
# The teams of a new workspace: (name, colour). They are also the streams an implementation can be given to.
DEFAULT_TEAMS = (
    ('E2E Team', '#b85b20'), ('RAN Planning Coverage', '#0f6f7d'), ('RAN Planning Capacity', '#245a96'),
    ('RF OPT (Hot Spots) WP2a', '#c8102e'), ('Operations', '#5b6b2e'), ('Netcheck', '#6941a4'),
    ('PCI Planning Team', '#e08a1e'),
)
# The 37 fields of the meeting workbook and those its analyses add (the initial root category and cause, the priority,
# analyst and reviewer, a description, the implementation team and the planned fiscal year), in its order (the order
# of the table and of the Excel export) but with the DT Analyzer RCA first, then the NetCheck RCA and the RadioLogs RCA, with
# the initial category and subcategory of the script before its suggestion and its evidence after it, then the Last
# Cell ID and Failure Comment of
# the CDR in Failure Details and the Analysis fields in the order of the call panel: the long texts (Description,
# Findings, Proposed Measure) last.
DEFAULT_FIELDS = (
    _field('dta_rca_domain', 'DT Analyzer RCA Root Domain', 'rca', 'text', 'dta', 'dta_domain',
           description='Root domain the DT Analyzer RCA finds from the data of the CDR (that of its category, else of its cause).'),
    _field('dta_rca_category', 'DT Analyzer RCA Root Category', 'rca', 'text', 'dta', 'dta_category',
           description='Root Category of the catalog the DT Analyzer RCA finds from the data of the CDR.'),
    _field('dta_rca_cause', 'DT Analyzer RCA Root Cause', 'rca', 'text', 'dta', 'dta_cause',
           description='Root Cause of the catalog the DT Analyzer RCA finds from the data of the CDR.'),
    _field('dta_rca_rule', 'DT Analyzer RCA Rule', 'rca', 'text', 'dta', 'dta_rule',
           description='The rule of the DT Analyzer RCA that explains the failure (the first one whose conditions hold).'),
    _field('dta_rca_confidence', 'DT Analyzer RCA Confidence', 'rca', 'list', 'dta', 'dta_confidence',
           description='How far the data confirms the root cause of the DT Analyzer RCA: High when the radio of the call or '
                       'around it confirms its Coverage or Interference, Medium when nothing confirms it or measurements decided '
                       'another one, Low when only descriptions decided it; Learned when it comes from the analysts.'),
    _field('shared_failure', 'Shared Failure', 'rca', 'yes_no', 'dta', 'dta_shared_failure',
           description='Yes when at least half of the other operators tested within 2 min and 500 m of the call (the same car) '
                       'failed too: a problem of the place, not of the operator alone. Empty without other operators there.'),
    _field('dta_rca_evidence', 'DT Analyzer RCA Evidence', 'rca', 'long_text', 'dta', 'dta_evidence',
           description='Why the DT Analyzer RCA chose its root cause: the values of the call that met the rule.'),
    _field('netcheck_failure_classification', 'NetCheck RCA Failure Classification', 'rca', 'text', 'cdr', 'failure_classification',
           description='Failure classification of the NetCheck RCA (CDR Failure_Classification).'),
    _field('netcheck_suggested_category', 'NetCheck RCA Suggested Category', 'rca', 'text', 'cdr', 'failure_category',
           description='Category suggested by the NetCheck RCA (CDR Failure_Category).'),
    _field('netcheck_suggested_cause', 'NetCheck RCA Suggested Cause', 'rca', 'text', 'cdr', 'failure_subcategory',
           description='Cause suggested by the NetCheck RCA (CDR Failure_Subcategory).'),
    _field('auto_rca_category_a', 'RadioLogs RCA Category A', 'rca', 'text', 'rca', 'auto_rca_category_a',
           description='Root cause category of the A side found by the RadioLogs RCA (imported by JOIN_ID).'),
    _field('auto_rca_subcategory_a', 'RadioLogs RCA Subcategory A', 'rca', 'text', 'rca', 'auto_rca_subcategory_a',
           description='Root cause subcategory of the A side found by the RadioLogs RCA.'),
    _field('auto_rca_category_b', 'RadioLogs RCA Category B', 'rca', 'text', 'rca', 'auto_rca_category_b',
           description='Root cause category of the B side found by the RadioLogs RCA.'),
    _field('auto_rca_subcategory_b', 'RadioLogs RCA Subcategory B', 'rca', 'text', 'rca', 'auto_rca_subcategory_b',
           description='Root cause subcategory of the B side found by the RadioLogs RCA.'),
    _field('rca_initial_category', 'RadioLogs RCA Initial Category', 'rca', 'text', 'rca', 'rca_initial_category',
           description='First category of the RadioLogs RCA, before its final checks (RCA_Category of its Auto RCA output).'),
    _field('rca_initial_subcategory', 'RadioLogs RCA Initial Subcategory', 'rca', 'text', 'rca', 'rca_initial_cause',
           description='First subcategory of the RadioLogs RCA, before its final checks (RCA_Subcategory of its Auto RCA output).'),
    _field('rca_suggested_category', 'RadioLogs RCA Suggested Category', 'rca', 'text', 'rca', 'rca_category',
           description='Root category suggested by the RadioLogs RCA (Final_RCA_Category of its Auto RCA output).'),
    _field('rca_suggested_cause', 'RadioLogs RCA Suggested Cause', 'rca', 'text', 'rca', 'rca_cause',
           description='Root cause suggested by the RadioLogs RCA (Final_RCA_Subcategory of its Auto RCA output).'),
    _field('rca_evidence', 'RadioLogs RCA Evidence', 'rca', 'long_text', 'rca', 'rca_evidence',
           description='Why the RadioLogs RCA chose its category: the measurements and the condition that matched.'),
    _field('initial_root_category', 'Initial Root Category', 'rca', 'text',
           description='The first root category the analysts gave the call, before the selected one.'),
    _field('initial_root_cause', 'Initial Root Cause', 'rca', 'text',
           description='The first root cause the analysts gave the call, before the selected one.'),
    _field('selected_root_category', 'Selected Root Category', 'rca', 'list', 'tracking', 'root_category', in_table=True,
           description='Final root category of the call, from the Root Categories of the root cause catalog.'),
    _field('selected_root_cause', 'Selected Root Cause', 'rca', 'list', 'tracking', 'root_cause', in_table=True,
           description='Final root cause of the call, from the Root Causes of the root cause catalog.'),
    _field('selected_root_technology', 'Selected Root Technology', 'rca', 'list', 'tracking', 'root_technology',
           description='Technology of the final root cause of the call: 5G - NR, 4G - LTE, 3G - UMTS or 2G - GSM.'),
    _field('nq_call_status', 'NQ Call Status', 'general', 'list', 'tracking', 'status', in_table=True,
           description='Set by the status rules from the phase fields, or by hand.'),
    _field('priority', 'Priority', 'general', 'list', options=tuple(_option(f'P{number}', color) for number, color in enumerate(PRIORITY_COLORS, start=1)),
           in_table=True,
           description='How urgent the analysis of the call is; shown after the NQ Call Status at the top of the call.'),
    _field('prioritization', 'Prioritization', 'general', 'list', 'priority', 'prioritization', in_table=True, in_summary=True,
           description='Prioritized or Track only, by the strategy of the NQ Prioritization: the step of its lists whose '
                       'conditions the call meets.'),
    _field('prioritization_rule', 'Prioritization Rule', 'general', 'list', 'priority', 'priority_rule',
           description='The step of the strategy (Campaign 1 · SA Voice · Connecting Roads...) that decides the prioritization '
                       'and the priority of the call.'),
    _field('prioritization_queue', 'Prioritization Queue', 'general', 'list', 'priority', 'queue',
           description='Voice or Data: the queue of the team that analyses the call, or Unique for a strategy of one queue such as '
                       'Vodafone Proposal (empty when the call is only tracked or out of the queues).'),
    _field('expected_gain', 'Expected Gain', 'general', 'number', 'priority', 'expected_points',
           description='The scoring points the analysis of the call is expected to recover, which orders the calls of the same '
                       'step: its Scoring Points Lost once the Final CDR of its campaign is scored, else the points its failure '
                       'lost in the latest campaign of its NR Mode with a Final CDR.'),
    _field('scoring_impact', 'Scoring Impact', 'general', 'list', 'priority', 'impact_level', in_summary=True,
           description='High, Medium or Low: the share of the scoring points its campaign, operator and service lose that the '
                       'call holds (the calls that hold the first half of the points are High), the calls in scope compared '
                       'only with each other and those out of scope apart.'),
    _field('scoring_points_lost', 'Scoring Points Lost', 'general', 'number', 'priority', 'impact_points', in_table=True,
           description='The points of the scoring of its campaign the call loses, in every KPI it misses.'),
    _field('scoring_kpis_lost', 'Scoring KPIs Lost', 'general', 'text', 'priority', 'impact_kpis',
           description='The KPIs and environments in which the call loses its points, the most first.'),
    _field('repeated_issue', 'Repeated Issue', 'general', 'yes_no', 'priority', 'repeated', in_table=True, in_summary=True,
           description='Yes when other Non-Qualified Calls of the operator failed within the Cluster distance of the call or at '
                       'its site in its campaign or the campaigns before it (the Cluster period).'),
    _field('repetitions', 'Repetitions', 'general', 'number', 'priority', 'repetitions',
           description='The Non-Qualified Calls of the operator within the Cluster distance of the call or at its site in its '
                       'campaign and the campaigns before it (the call included), whatever their service and NR Mode.'),
    _field('repeated_campaigns', 'Repeated Campaigns', 'general', 'number', 'priority', 'repeated_campaigns',
           description='The campaigns those calls belong to.'),
    _field('repetition_place', 'Repetition Place', 'general', 'text', 'priority', 'place_label',
           description='The site where the repeated issues list the call: the site of the cell where the call ended, the site '
                       'that served its start, its eNB / gNB or the spot where it started.'),
    _field('hotspot_id', 'Hotspot ID', 'general', 'text', 'priority', 'hotspot_id',
           description='The ID of the hotspot of the call (H-...) in the NQ Hotspots, Clustered & Time-Window Issues panel: the '
                       'failures of its operator, NR Mode and campaign linked to each other in time or distance (empty when it '
                       'is in none of 2 calls or more).'),
    _field('consecutive_id', 'Time-Window ID', 'general', 'text', 'priority', 'consecutive_id',
           description='The ID of the time-window issue of the call (T-...) in the NQ Hotspots, Clustered & Time-Window Issues '
                       'panel: the failures of its operator, NR Mode, campaign and drive one after another, each within the Time '
                       'window of the one before (empty when it is in none of 2 calls or more).'),
    _field('cluster_id', 'Cluster ID', 'general', 'text', 'priority', 'cluster_id',
           description='The ID of the cluster of the call (C-...) in the NQ Hotspots, Clustered & Time-Window Issues panel: the '
                       'calls of its operator and NR Mode failed close to each other or at the same site, in its campaign and '
                       'those of the Cluster period (empty when it is in none of 2 calls or more).'),
    _field('team_responsible', 'Team Responsible', 'general', 'list', 'tracking', 'team', in_table=True),
    _field('analyst', 'Analyst', 'general', 'list', 'tracking', 'analyst', in_table=True,
           description='Who analyses the call: a user account, a member of the responsible team (any user of the workspace when '
                       'the team has no members); an analyst without account comes only from the analyses of the previous tool.'),
    _field('reviewer', 'Reviewer', 'general', 'list', 'tracking', 'reviewer',
           description='Who reviewed the analysis of the call: a user account of the workspace; a reviewer without account comes '
                       'only from the analyses of the previous tool.'),
    _field('unique_id', 'Unique ID', 'general', 'text',
           description='The identifier of the analysis in the workbooks of the previous tool (their Unique ID).'),
    _field('date_last_modification', 'Date last modification', 'general', 'date', 'tracking', 'updated_at',
           description='Set automatically each time the call is changed.'),
    _field('comments', 'Comments', 'general', 'long_text', 'tracking', 'comments', in_table=True,
           description='Every comment with its date, time and author (one per line in the Excel export).'),
    _field('session_type', 'Session Type', 'failure_event', 'list', 'derived', 'session_type,test_name', options=(
        _option('WhatsApp', '#25a35a', ('whatsapp',)), _option('MULTI-RAB', '#6a63c9', ('multirab', 'multi-rab', 'multi rab', 'mrab')),
        _option('CALL', _BLUE, ('call',)),
        _option('HTTP Transfer', '#0f6f7d', ('httptransfer', 'http transfer', 'fdfs')),
        _option('Browsing & Streaming', '#b85b20', ('httpbrowser', 'browser', 'videostreaming', 'video streaming', 'youtube')),
        _option('Interactivity & Ping', '#6941a4', ('interactivity', 'ping', 'icmp')),
    ), in_summary=True, description='CALL, MULTI-RAB or WhatsApp for Voice and Speech; three groups of tests for Data.'),
    _field('failed_party', 'Failed Party (MOC/MTC) (UE1/UE2)', 'failure_event', 'list', options=(
        _option('UE_A (MO)'), _option('UE_A (MT)'), _option('UE_B (MT)'), _option('UE_B (MO)'))),
    _field('host_network_when_failure', 'Host Network when Failure', 'failure_event', 'list', options=(
        _option('H3G'), _option('Vodafone'), _option('Telefónica')), suggest_from='operator'),
    _field('last_cell_id', 'Last Cell ID', 'failure_event', 'text', 'cdr', 'last_cell_id',
           description='The last cell of the Cell ID chain of the call in the CDR (the cell where it ended).'),
    _field('serving_cell_when_failure', 'Serving Cell when Failure', 'failure_event', 'text', suggest_from='last_cell_id'),
    _field('band_when_failure', 'Band when Failure', 'failure_event', 'list', options=tuple(_option(name) for name in (
        'LTE2100', 'LTE1400', 'LTE1800', 'LTE700', 'LTE800', 'LTE800-NBIoT', 'LTE900', 'LTE2300', 'LTE2600TDD', 'LTE2600',
        'LTE2100-NBIoT', 'NR3600', 'NR3400', 'NR2100', 'NR700', 'NR900', 'NR3700', 'GSM900', 'GSM1800'))),
    _field('vendor_when_failure', 'Vendor 1 when Failure', 'failure_event', 'list', options=(
        _option('Ericsson'), _option('Huawei'), _option('NSN'), _option('Samsung')), suggest_from='vendor',
        description='The vendor where the call failed (the first one when the failure involves two).'),
    _field('vendor_2_when_failure', 'Vendor 2 when Failure', 'failure_event', 'list', options=(
        _option('Ericsson'), _option('Huawei'), _option('NSN'), _option('Samsung')),
        description='The second vendor when the failure involves two.'),
    _field('failure_comment', 'Failure Comment', 'failure_event', 'long_text', 'cdr', 'failure_comment',
           description='The comment NetCheck writes on the failure in the CDR (Failure_Comment).'),
    _field('analysis_status', 'Analysis Status', 'analysis', 'list', options=(
        _option('Pending', _GREY), _option('Ongoing', _AMBER), _option('Finished', _GREEN, final=True),
        _option('Rejected', _RED, final=True), _option('Invalidated', _SLATE, final=True)), in_table=True, in_summary=True),
    _field('tunnel_failure', 'Tunnel Failure', 'analysis', 'yes_no'),
    _field('needed_technology', 'Needed Technology', 'analysis', 'text'),
    _field('failure_latitude', 'Failure Latitude', 'analysis', 'number', suggest_from='latitude'),
    _field('failure_longitude', 'Failure Longitude', 'analysis', 'number', suggest_from='longitude'),
    _field('problem_location', 'Problem Location', 'analysis', 'text'),
    _field('solution_location', 'Solution Location', 'analysis', 'text'),
    _field('polygon_area', 'Polygon Area', 'analysis', 'text', description='The area (polygon) of an analysis of several data tests.'),
    _field('description', 'Description', 'analysis', 'long_text', description='How the failure happened, as the analysts describe it.'),
    _field('findings', 'Findings', 'analysis', 'long_text'),
    _field('proposed_measure', 'Proposed Measure', 'analysis', 'long_text'),
    _field('implementation_status', 'Implementation Status', 'implementation', 'list', options=(
        _option('Not yet evaluated', _RED), _option('Under evaluation', _AMBER), _option('Evaluated', _BLUE, final=True),
        _option('Implemented', _GREEN, final=True), _option('Not Applicable', _SLATE, final=True)), in_table=True, in_summary=True),
    _field('implementation_team', 'Implementation Team', 'implementation', 'list',
           options=tuple(_option(name, color) for name, color in DEFAULT_TEAMS),
           description='The team responsible for the implementation (it can differ from the team that analysed the call).'),
    _field('implementation_proposal', 'Implementation Proposals', 'implementation', 'list', options=tuple(_option(name) for name in (
        'New Site', 'NNS', 'Tilt', 'E2E Analysis', 'NR SA Layer Addition', 'NR Digital Tilt', 'RS Power', 'NR Power Boost'))),
    _field('implementation_site', 'Implementation Site', 'implementation', 'text'),
    _field('notice_to_vf3', 'Notice to VF3', 'implementation', 'yes_no'),
    _field('planned_status', 'Planned Status', 'planning', 'list', options=(
        _option('Not Planned', _GREY), _option('Planned', _GREEN, final=True)), in_summary=True),
    _field('planned_date', 'Planned Date', 'planning', 'date', description='Today by default; choose the date in the calendar.'),
    _field('planned_fy', 'Planned FY', 'planning', 'list', options=tuple(_option(f'FY{year}') for year in range(26, 32)),
           description='The fiscal year (FY27) the measure is planned for, when there is no exact date.'),
)

# The value of a field of the analysts that does not apply to a call (ticket #186): it counts as filled, as any value.
NOT_APPLICABLE = 'N/A'
# The call types a condition reads (``@service``): Voice and Speech calls have two parties (UE A and UE B), Data tests one.
CALL_TYPES = ('Voice', 'Speech', 'Data')
_TWO_PARTIES = [{'field': '@service', 'op': 'in', 'values': ['Voice', 'Speech']}]
_PLANNED = [{'field': 'planned_status', 'op': 'in', 'values': ['Planned']}]
# When the fields of the analysts apply (every condition holds); a call they do not apply to counts them as filled
# (*Not applicable (Auto)*) unless an analyst fills them. The party and the second vendor of the failure only exist in a
# call between two UEs, and the date and fiscal year of a plan only when the measure is planned.
DEFAULT_APPLIES_WHEN = {'failed_party': _TWO_PARTIES, 'vendor_2_when_failure': _TWO_PARTIES,
                        'planned_date': _PLANNED, 'planned_fy': _PLANNED}
for _default_field in DEFAULT_FIELDS:
    _default_field['applies_when'] = [dict(condition, values=list(condition['values']))
                                      for condition in DEFAULT_APPLIES_WHEN.get(_default_field['key'], [])]

# -- statuses, teams and status rules ---------------------------------------------------------
# (name, colour, closed). A call given a team or an analyst and not attended yet is Assigned (it still waits in its
# queue); an attended call is open: Under Analysis, Analysis Finished, then Under Implementation or Under Planning (Open,
# their group, is their sum), until it is closed.
DEFAULT_STATUSES = (
    ('Not Attended', '#9aa5ad', False),
    ('Assigned', '#2f80c8', False),
    ('Under Analysis', '#7030A0', False),
    ('Analysis Finished', '#0E7C86', False),
    ('Under Implementation', '#C55A11', False),
    ('Under Planning', '#e0464e', False),
    ('Closed', '#2e8b57', True),
)
# The statuses whose prioritized calls are in their queue (tickets #172, #173): those waiting for an analyst and those
# under analysis. A status without its own In Queue setting takes it from here (the first status is always in it).
DEFAULT_IN_QUEUE = frozenset({'not attended', 'assigned', 'under analysis'})
# What the calls of a status are, told in its card of the pipeline of Lifecycle & Phases.
STATUS_NOTES = {
    'not attended': 'Nobody has them yet',
    'assigned': 'Given a team or an analyst',
    'under analysis': 'Attended, still in their queue',
    'analysis finished': 'Implementation not decided yet',
    'under implementation': 'Being evaluated or implemented',
    'under planning': 'The measure planned',
    'closed': 'Nothing left to do',
}
# Conditions read list and Yes / No fields of the catalog, the team and analyst, and "@attended"
# (the call has been followed up or commented).
ATTENDED_FIELD = '@attended'
RULE_OPERATORS = {'in': 'is one of', 'not_in': 'is not one of', 'empty': 'is empty', 'not_empty': 'is not empty'}
# The first rule that holds gives the status, so they go from the end of the pipeline to its start: Closed, Under
# Planning, Under Implementation, Analysis Finished and Under Analysis (a finished analysis waits for the decision on its
# implementation: Implemented or Not Applicable closes the call).
_IMPLEMENTING = ['Not yet evaluated', 'Under evaluation', 'Evaluated']
# A call not attended yet with an analyst or a team is Assigned (after every other rule: attending it moves it on).
ASSIGNED_RULES = (
    {'status': 'Assigned', 'conditions': [{'field': '@analyst', 'op': 'not_empty', 'values': []}]},
    {'status': 'Assigned', 'conditions': [{'field': '@team', 'op': 'not_empty', 'values': []}]},
)
DEFAULT_STATUS_RULES = (
    {'status': 'Closed', 'conditions': [{'field': 'analysis_status', 'op': 'in', 'values': ['Rejected', 'Invalidated']}]},
    {'status': 'Closed', 'conditions': [{'field': 'implementation_status', 'op': 'in', 'values': ['Implemented', 'Not Applicable']}]},
    {'status': 'Under Planning', 'conditions': [{'field': 'planned_status', 'op': 'in', 'values': ['Planned']}]},
    {'status': 'Under Implementation', 'conditions': [{'field': 'implementation_status', 'op': 'in', 'values': _IMPLEMENTING}]},
    {'status': 'Analysis Finished', 'conditions': [{'field': 'analysis_status', 'op': 'in', 'values': ['Finished']}]},
    {'status': 'Under Analysis', 'conditions': [{'field': 'analysis_status', 'op': 'in', 'values': ['Ongoing']}]},
    {'status': 'Under Analysis', 'conditions': [{'field': ATTENDED_FIELD, 'op': 'in', 'values': ['Yes']}]},
    *ASSIGNED_RULES,
)

# -- root cause catalog -----------------------------------------------------------------------
# Generic Root Categories and specific Root Causes (ticket #139): a category groups the technologies and directions, a
# cause says why (DL or UL when that is all a source says), and the technology is a value of the call of its own.
# Domains: (name, colour, keywords looked for in the CDR failure classification), each in a colour of its own.
DEFAULT_DOMAINS = (
    ('RF', '#3a7fc1', ('rf',)),
    ('RAN', '#e08a1e', ('ran', 'paging')),
    ('CORE', '#6941a4', ('core', 'aaa', 'volte', 'vonr', 'ims')),
    ('E2E', '#1679ad', ('e2e', 'end to end', 'gsm', 'epsfb', 'eps fallback', 'cs problems', 'csfb', 'srvcc', 'whatsapp')),
    ('Protocol', '#0f6f7d', ('protocol',)),
    ('Device', '#7b8790', ('device',)),
    ('Operational', '#5b6b2e', ()),
    # The calls without a root cause of the network: those whose cause is not known yet, and those that do not count.
    ('Indeterminate', '#d4b106', ()),
    ('Invalid', '#c62828', ()),
)
# Root Categories: (name, domain, keywords). "a+b" needs both words. A source value that names a cause takes the
# category of that cause; the keywords of a category only count when no cause matches.
# The categories of the RadioLogs RCA that name no root cause, and their subcategories (from its V1.2), as Root Causes of
# Indeterminate: the call had no radio logs, its radio shows no cause (look at the core, IMS or the device), or its access
# (GSM, UMTS) is not analysed.
RADIOLOGS_RCA_INDETERMINATE_KEYWORDS = ('unknown', 'other lte', 'other nr', 'other gsm', 'other umts')
RADIOLOGS_RCA_INDETERMINATE_CAUSES = (
    ('No radio logs for the call', 'Indeterminate', ('no logfile matched', 'no radio measurements', 'rsrp not available')),
    ('Radio OK: no radio cause found', 'Indeterminate', ('no radio rule matched',)),
    ('Not analysed (GSM/UMTS)', 'Indeterminate', ('gsm not analysed', 'umts not analysed')),
)
DEFAULT_CATEGORIES = (
    ('Coverage', 'RF', ('coverage', 'plmn lost', 'no service', 'out of service', 'ul max power', 'tunnel')),
    ('Interference', 'RF', ('interference',)),
    ('Radio Link Quality', 'RF', ('bler',)),
    ('Mobility', 'RAN', ('handover', 'mobility', 'inter-rat', 'irat', 'ping-pong', 'ping pong', 'scg failure')),
    ('Radio Signalling', 'RAN', ('rrc', 'rab', 'paging', 'radio link failure')),
    ('Capacity', 'RAN', ('capacity', 'prb', 'congestion', 'overload', 'low throughput')),
    ('Configuration & Planning', 'RAN', ('configuration', 'planning', 'procedure overlap', 'mocn')),
    ('Registration & Authentication', 'CORE', ('aaa', 'authentication', 'authorization', 'registration', 'attach', 'imsi',
                                                'security', 'service reject')),
    ('Session & Mobility Management', 'CORE', ('area update', 'tau', 'deregistered', 'bearer deactivation', 'pdu session', 'nas',
                                                'mme', 'pcrf', 'core network', 'insufficient resources')),
    ('Fallback & Legacy', 'E2E', ('epsfb', 'eps fallback', 'csfb', 'srvcc', 'session in gsm', 'legacy core')),
    ('Voice Core (IMS)', 'CORE', ('volte', 'vonr', 'ims', 'sip', 'qci1', 'qci 1')),
    ('End-to-End', 'E2E', ('e2e', 'end to end', 'whatsapp')),
    ('Server & Protocol', 'Protocol', ('protocol', 'dns', 'http', 'tcp', 'server', 'service unavailable')),
    ('Data Transport', 'Protocol', ('packet loss', 'latency', 'timeout', 'no dl packets', 'tcp stream', 'ping', 'retransmission')),
    ('Device & Test Setup', 'Device', ('device', 'modem', 'test setup', 'not initiated')),
    ('Network Operations', 'Operational', ('outage', 'alarm', 'incident', 'crq', 'kpi degradation')),
    # The generic categories of the RadioLogs RCA (UNKNOWN, Other LTE…) are no root cause: their subcategory says why.
    ('Indeterminate', 'Indeterminate', ('unclear', 'further investigation', 'additional investigation', 'indeterminate',
                                        *RADIOLOGS_RCA_INDETERMINATE_KEYWORDS)),
    ('Invalid', 'Invalid', ('invalidated', 'invalid', 'no failure', 'normal release')),
)
# Root Causes: (name, Root Category, keywords), the most specific first within a category (the first one whose keywords
# appear is taken). Their domain is that of their category.
DEFAULT_CAUSE_ENTRIES = (
    # Coverage: why the signal was weak; DL coverage when a source only says the downlink coverage was poor.
    # A tunnel (no cell of its own inside) is a coverage gap: the place says why before any symptom does (ticket #283).
    ('Tunnel Issue', 'Coverage', ('tunnel',)),
    ('Coverage hole (no service)', 'Coverage', ('plmn lost', 'no service', 'nservice', 'out of service', 'coverage gap', 'coverage hole')),
    ('UL coverage (UE at maximum power)', 'Coverage', ('ul max power', 'max power reached', 'ul coverage', 'uplink coverage', 'ul tx power')),
    ('Weak signal with low SINR', 'Coverage', ('noise limited', 'noise-limited', 'weak signal with low sinr')),
    ('NLOS due to clutter or terrain profile', 'Coverage', ('nlos', 'clutter', 'terrain')),
    ('LOS but weak signal', 'Coverage', ('los but weak signal',)),
    ('Large distance to the nearest site', 'Coverage', ('distance to',)),
    ('Road constrains', 'Coverage', ('road',)),
    ('Served from a far site (overshooting)', 'Coverage', ('served from a far', 'far site')),
    ('Antenna or site RF issue', 'Coverage', ('antenna', 'vswr')),
    ('DL coverage', 'Coverage', ('dl coverage', 'downlink coverage', 'coverage')),
    # Interference: its source; DL or UL interference when a source only says which link suffered.
    ('Lack of dominant cell', 'Interference', ('lack of dominant', 'pilot pollution', 'dominance')),
    ('Overshooting or excessive cell overlap', 'Interference', ('overshoot', 'overshooting', 'cell overlap')),
    ('PCI Collision/PCI MOD 3 Collision', 'Interference', ('pci collision', 'pci mod', 'pci confusion')),
    ('External UL interference', 'Interference', ('external interference', 'external ul interference')),
    ('Internal UL interference', 'Interference', ('internal interference', 'internal ul interference', 'pim')),
    ('UL interference', 'Interference', ('ul interference', 'uplink interference')),
    ('DL interference', 'Interference', ('dl interference', 'downlink interference', 'interference')),
    ('High UL BLER', 'Radio Link Quality', ('ul bler',)),
    ('High DL BLER', 'Radio Link Quality', ('dl bler', 'bler')),
    ('Missing or late handover', 'Mobility', ('late handover', 'missing handover', 'missing neighbour', 'missing neighbor')),
    ('Ping-pong handover', 'Mobility', ('ping-pong', 'ping pong')),
    ('SCG failure', 'Mobility', ('scg failure', 'scgfailure')),
    ('Inter-RAT transition', 'Mobility', ('inter-rat', 'irat', 'redirection')),
    ('Handover failure', 'Mobility', ('handover',)),
    ('No answer to RRC connection request', 'Radio Signalling', ('no answer to rrc', 'rrc connection request')),
    ('Unexpected RRC release', 'Radio Signalling', ('unexpected rrc', 'rrc connection release')),
    ('RAB setup failure', 'Radio Signalling', ('rab',)),
    ('Paging', 'Radio Signalling', ('paging',)),
    ('Radio link failure', 'Radio Signalling', ('radio link failure', 'rlf', 't310', 'reestablishment', 'random access', 'rach')),
    ('Access rejected (no resources)', 'Capacity', ('rrc connection reject', 'immediate assignment reject')),
    ('Cell overload', 'Capacity', ('overload', 'prb', 'congestion')),
    ('Low throughput', 'Capacity', ('low throughput',)),
    ('Radio configuration inconsistency', 'Configuration & Planning', ('configuration inconsistency',)),
    ('Procedure overlap', 'Configuration & Planning', ('procedure overlap',)),
    ('MOCN configuration', 'Configuration & Planning', ('mocn',)),
    ('VoNR not enabled in source/neighbor site', 'Configuration & Planning', ('vonr not enabled',)),
    ('Subscriber identity (IMSI)', 'Registration & Authentication', ('imsi', 'ue identity cannot be derived')),
    ('Security failure', 'Registration & Authentication', ('security failure', 'security mode')),
    ('Authentication/Authorization', 'Registration & Authentication', ('authentication', 'authorization')),
    ('Registration or attach reject', 'Registration & Authentication', ('registration reject', 'attach reject', 'service reject')),
    ('TAU reject', 'Session & Mobility Management', ('tracking area update', 'routing area update', 'location area update', 'tau')),
    ('PDU session reject or release', 'Session & Mobility Management', ('pdu session',)),
    ('EPS bearer deactivation', 'Session & Mobility Management', ('bearer deactivation', 'eps mobility management', 'deregistered')),
    ('NAS mobility management', 'Session & Mobility Management', ('nnas', 'nas')),
    ('Insufficient resources', 'Session & Mobility Management', ('insufficient resources',)),
    ('MME/PCRF/IMS issue', 'Session & Mobility Management', ('mme', 'pcrf')),
    ('EPS fallback failure', 'Fallback & Legacy', ('epsfb', 'eps fallback')),
    ('CSFB or SRVCC failure', 'Fallback & Legacy', ('csfb', 'srvcc')),
    ('WhatsApp session in GSM', 'Fallback & Legacy', ('session in gsm',)),
    ('Legacy core failure', 'Fallback & Legacy', ('legacy core',)),
    ('No QCI1 established', 'Voice Core (IMS)', ('qci1', 'qci 1')),
    ('SIP 500 Server Internal Error', 'Voice Core (IMS)', ('server internal error', 'sip 500')),
    ('No INVITE at MT side', 'Voice Core (IMS)', ('no invite',)),
    ('Mobility collision and double dedicated bearer', 'Voice Core (IMS)', ('double dedicated bearer', 'mobility collision')),
    ('VoLTE core', 'Voice Core (IMS)', ('volte core', 'vonr core', 'core services failure')),
    ('WhatsApp app/server issue', 'End-to-End', ('whatsapp',)),
    ('E2E trace required', 'End-to-End', ('cause cannot be identified', 'unspecified reason', 'e2e trace')),
    ('Potential E2E Issue', 'End-to-End', ('potential e2e',)),
    ('E2E Unclear', 'End-to-End', ()),
    ('Service unavailable', 'Server & Protocol', ('service unavailable',)),
    ('DNS', 'Server & Protocol', ('dns',)),
    ('HTTP', 'Server & Protocol', ('http', 'https')),
    ('TCP connection errors', 'Server & Protocol', ('tcp connection', 'handshake', 'tcp rst')),
    ('TCP stream interrupted', 'Data Transport', ('tcp stream',)),
    ('No DL packets', 'Data Transport', ('no dl packets',)),
    ('Packet loss', 'Data Transport', ('packet loss', 'no answer to ping', 'retransmission', 'no answer to hello')),
    ('Latency', 'Data Transport', ('latency',)),
    ('Data transfer timeout', 'Data Transport', ('timeout',)),
    ('No measurements in the log', 'Device & Test Setup', ('no measurements',)),
    ('Call not initiated', 'Device & Test Setup', ('not initiated',)),
    ('Device or test setup', 'Device & Test Setup', ('device', 'modem', 'test setup')),
    ('Cell/Site Outage', 'Network Operations', ('outage', 'site down', 'cell down')),
    ('Open alarms', 'Network Operations', ('alarm', 'alarms')),
    ('Incident', 'Network Operations', ('incident',)),
    ('CRQ implementation on Site or Neighbour', 'Network Operations', ('crq',)),
    ('Performance ticket (KPI degradation)', 'Network Operations', ('kpi degradation',)),
    ('Further investigation required', 'Indeterminate', ('further investigation', 'additional investigation')),
    ('Unclear', 'Indeterminate', ('unclear',)),
    *RADIOLOGS_RCA_INDETERMINATE_CAUSES,
    ('Invalid', 'Invalid', ('invalidated', 'invalid')),
    ('Normal release', 'Invalid', ('normal release', 'no failure')),
)
# The canonical values are also the stable keys used by tracking exports.
E2E_UNCLEAR = 'E2E Unclear'
PENDING_E2E = ('E2E trace required', 'Potential E2E Issue')
LEGACY_CORE_DOMAINS = {'core/e2e', 'ims/e2e', 'core 2g/4g/5g', 'core epsfb', 'aaa'}
SPLIT_DOMAINS = {name.casefold(): domain for name, domain, _ in DEFAULT_CATEGORIES if domain in ('CORE', 'E2E')}
SPLIT_DOMAINS.update({name.casefold(): SPLIT_DOMAINS[category.casefold()]
                      for name, category, _ in DEFAULT_CAUSE_ENTRIES if category.casefold() in SPLIT_DOMAINS})


def evidence_result(result, evidence, catalog):
    """Keep automatic attribution provisional when only a symptom is known."""
    if result.get('domain') not in ('CORE', 'E2E'):
        return result
    text = normalized_text(evidence)
    cause = result.get('cause', '')
    trace = any(term in text for term in ('e2e trace', 'end-to-end trace', 'trace required', 'e2e analysis required'))
    node_failure = re.search(r'\b(?:mme|pcrf|amf|smf|ims|aaa) (?:node |server )?(?:error|failure|reject|issue|fault|outage)\b', text)
    localized = node_failure or any(term in text for term in (
        'volte core failure', 'vonr core failure', 'ims core failure', 'ims registration reject', 'aaa reject', 'authentication reject', 'authentication failure',
        'authorization failure', 'security mode reject', 'registration reject', 'attach reject', 'tau reject',
        'tracking area update reject', 'pdu session establishment reject', 'pdu session reject',
        'ue identity cannot be derived', 'eps bearer deactivation', 'nas reject', 'core network failure'))
    if trace:
        pending = 'E2E trace required'
    elif cause == E2E_UNCLEAR or (result.get('domain') == 'CORE' and not localized):
        pending = 'Potential E2E Issue'
    else:
        return result
    if not any(item['name'] == pending for item in catalog.get('causes', [])):
        return result
    return dict(result, domain='E2E', category='End-to-End', cause=pending)


# The default Root Causes given another Root Category after the catalogs of the workspaces were created: (cause, former
# category, category, keywords of the cause that go from the former category to the new one). Ticket #283: Tunnel Issue
# is a coverage gap, not a failure of the core.
MOVED_CAUSES = (('Tunnel Issue', 'Session & Mobility Management', 'Coverage', ('tunnel',)),)


def move_causes(catalog: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """A catalog (stored, ``stored_root_catalog``, or as a document carries it) with each cause of MOVED_CAUSES still in
    its former Root Category in the new one, first among its causes, with the domain of that category when it had the domain of the former one (a
    domain chosen otherwise is kept), and its keywords moved between both categories. Returns the catalog (the same
    object when nothing moves) and the moves made (``cause``, ``from``, ``to``, as the catalog names them)."""
    if not all(isinstance(catalog.get(key), list) for key in ('categories', 'causes')):
        return catalog, []
    categories = [dict(item) if isinstance(item, dict) else item for item in catalog['categories']]
    causes = [dict(item) if isinstance(item, dict) else item for item in catalog['causes']]

    def named(items: list[Any], name: str) -> dict[str, Any] | None:
        return next((item for item in items if isinstance(item, dict) and str(item.get('name') or '').casefold() == name.casefold()), None)

    moves = []
    for name, former, target, words in MOVED_CAUSES:
        cause, source, destination = named(causes, name), named(categories, former), named(categories, target)
        if not cause or not source or not destination or str(cause.get('category') or '').casefold() != former.casefold():
            continue
        cause['category'] = destination['name']
        for key in ('domain', 'manual_domain'):
            if cause.get(key) and cause[key] == (source.get(key) or ''):
                cause[key] = destination.get(key) or ''
        moved = {word.casefold() for word in words}
        source['keywords'] = [word for word in source.get('keywords') or [] if str(word).casefold() not in moved]
        known = {str(word).casefold() for word in destination.get('keywords') or []}
        destination['keywords'] = list(destination.get('keywords') or []) + [word for word in words if word.casefold() not in known]
        causes.remove(cause)
        first = next((index for index, item in enumerate(causes) if isinstance(item, dict)
                      and str(item.get('category') or '').casefold() == target.casefold()), len(causes))
        causes.insert(first, cause)
        moves.append({'cause': str(cause['name']), 'from': str(source['name']), 'to': str(destination['name'])})
    if not moves:
        return catalog, []
    return dict(catalog, categories=categories, causes=causes), moves


def split_domain(name: Any, category='', cause='') -> str:
    """Resolve legacy identifiers by the catalog, keeping unknown combined assignments out of CORE."""
    text = str(name or '').strip()
    key = text.casefold()
    if key not in LEGACY_CORE_DOMAINS | {'core', 'e2e'}:
        return text
    default = 'CORE' if key in ('core', 'core 2g/4g/5g', 'aaa') else 'E2E'
    return SPLIT_DOMAINS.get(str(category).casefold()) or SPLIT_DOMAINS.get(str(cause).casefold()) or default


def split_catalog(catalog):
    """Upgrade a combined or pre-merge catalog, preserving custom entries and ordering."""
    domains = catalog.get('domains') or []
    if not any(item.get('name') == 'Core' or str(item.get('name')).casefold() in LEGACY_CORE_DOMAINS for item in domains):
        return catalog
    old = [item for item in domains if str(item['name']).casefold() in LEGACY_CORE_DOMAINS | {'core', 'e2e'}]
    result = [item for item in domains if item not in old]
    defaults = [item for item in default_root_catalog()['domains'] if item['name'] in ('CORE', 'E2E')]
    known = {word for item in defaults for word in item['keywords']}
    for item in old:
        target = defaults[0 if split_domain(item['name']) == 'CORE' else 1]
        if item['name'] in ('CORE', 'Core', 'E2E') and item.get('color'):
            target['color'] = item['color']
        for word in item.get('keywords') or []:
            if word not in known:
                target['keywords'].append(word)
                known.add(word)
    index = domains.index(old[0])
    result[index:index] = defaults

    def migrate(item, category):
        entry = dict(item)
        for key in ('domain', 'manual_domain'):
            if key in entry:
                entry[key] = split_domain(entry[key], category, item['name'])
        return entry

    categories = [migrate(item, item['name']) for item in catalog['categories']]
    causes = [migrate(item, item.get('category')) for item in catalog['causes']]
    if any(item['name'] == 'End-to-End' for item in categories) and not any(
            item['name'].casefold() == E2E_UNCLEAR.casefold() for item in causes):
        causes.append(dict(name=E2E_UNCLEAR, category='End-to-End', domain='E2E', keywords=[]))
    return dict(catalog, domains=result, categories=categories, causes=causes)


_CATEGORY_DOMAINS = {name: domain for name, domain, _keywords in DEFAULT_CATEGORIES}
DEFAULT_CAUSES = tuple((name, _CATEGORY_DOMAINS[category], keywords) for name, category, keywords in DEFAULT_CAUSE_ENTRIES)
DEFAULT_CAUSE_CATEGORIES = {name: category for name, category, _keywords in DEFAULT_CAUSE_ENTRIES}
# The technology of the root cause of a call, a value of its own next to its Root Category and Root Cause, with the words
# of the sources that name it ("a+b" needs both).
ROOT_TECHNOLOGIES = ('5G - NR', '4G - LTE', '3G - UMTS', '2G - GSM')
TECHNOLOGY_KEYWORDS = {
    '5G - NR': ('nr', '5g', 'vonr', 'en-dc', 'ne-dc', 'endc'),
    '4G - LTE': ('lte', '4g', 'volte'),
    '3G - UMTS': ('umts', 'wcdma', 'hspa', '3g'),
    '2G - GSM': ('gsm', 'gprs', 'edge', '2g'),
}
# The short names a value can be given by (the rules, the API, the former catalog): LTE, NR, 3G, 2G...
_TECHNOLOGY_ALIASES = {alias: name for name in ROOT_TECHNOLOGIES
                       for alias in (name.casefold(), *(part.strip().casefold() for part in name.split(' - ')))}


def canonical_technology(value: Any) -> str:
    """The Root Technology a value names (5G - NR, 4G - LTE, 3G - UMTS or 2G - GSM, also by LTE, 4G, NR...); empty
    when it names none."""
    return _TECHNOLOGY_ALIASES.get(str(value or '').strip().casefold(), '')


def technology_of(*texts: Any) -> str:
    """The technology the texts name (5G - NR, 4G - LTE, 3G - UMTS or 2G - GSM); the most recent one when they name
    several (5G/4G and EN-DC: 5G - NR); empty when they name none."""
    text = normalized_text(' | '.join(str(value or '') for value in texts)).replace('/', ' ')
    return next((name for name, words in TECHNOLOGY_KEYWORDS.items() if keyword_found(list(words), text)), '')


# -- root cause catalog (former, up to v0.12.4) ----------------------------------------------------
# The catalog before the generic Root Categories (ticket #139): the one-time migrations written for it (V29, V31, V32) read
# it, and nq_root_migration translates its values onto the current catalog.
# -- former root cause catalog -----------------------------------------------------------------------
# Domains: (name, colour, keywords looked for in the CDR failure classification).
LEGACY_DOMAINS = (
    ('RF', '#3a7fc1', ('rf',)),
    ('RAN', '#e08a1e', ('ran', 'paging')),
    ('Core', '#6941a4', ('core', 'gsm')),
    ('Core EPSFB', '#245a96', ('epsfb', 'eps fallback')),
    ('IMS/E2E', '#b85b20', ('volte', 'ims')),
    ('AAA', '#2e8b57', ('aaa',)),
    ('Protocol', '#0f6f7d', ('protocol',)),
    ('Device', '#7b8790', ('device',)),
    ('Operational', '#5b6b2e', ()),
)
# The keywords of the Root Categories of the DT Analyzer RCA (a workspace whose categories have none takes them, see
# non_qualified_calls): the NetCheck values of each domain they translate onto the catalog, such as DNS, HTTP, Registration
# reject or RRC layer. A domain chosen by the Failure Classification keeps them in it.
LEGACY_DTA_CATEGORY_KEYWORDS = {
    'Protocol / Server': ('protocol', 'dns', 'http', 'tcp', 'ftp', 'server'),
    'RAN Performance': ('rrc', 'rab', 'paging', 'scg', 'bler problems', 'ran problems'),
    'Core Network': ('core network', 'core problems', 'legacy core', 'cs problems', 'nas', 'pdn'),
    'Authentication & Registration': ('aaa', 'authentication', 'authorization', 'registration', 'attach', 'service reject', 'area update',
                                      'deregistered'),
    'IMS / VoLTE': ('volte', 'ims', 'sip', 'qci1', 'qci 1'),
    'EPS Fallback': ('epsfb', 'eps fallback'),
    'BLER LTE': ('bler+lte', 'bler+4g'),
    'BLER NR': ('bler+nr', 'bler+5g'),
}
# Root Categories of the meeting workbook: (name, domain, keywords). "a+b" needs both words.
LEGACY_CATEGORIES = (
    ('E2E', 'IMS/E2E', ('e2e',)),
    ('Poor Coverage LTE', 'RF', ('coverage+lte', 'coverage+4g')),
    ('DL Interference LTE', 'RF', ('dl interference+lte', 'dl interference+4g')),
    ('UL Interference LTE', 'RF', ('ul interference+lte', 'ul interference+4g')),
    ('Poor Coverage NR', 'RF', ('coverage+nr', 'coverage+5g')),
    ('DL Interference NR', 'RF', ('dl interference+nr', 'dl interference+5g')),
    ('UL Interference NR', 'RF', ('ul interference+nr', 'ul interference+5g')),
    ('Poor Coverage 2G/3G', 'RF', ('coverage+gsm', 'coverage+umts', 'coverage+2g', 'coverage+3g')),
    ('DL Interference 2G/3G', 'RF', ('dl interference+gsm', 'dl interference+umts', 'dl interference+2g', 'dl interference+3g')),
    ('UL Interference 2G/3G', 'RF', ('ul interference+gsm', 'ul interference+umts', 'ul interference+2g', 'ul interference+3g')),
    ('UE / Test Setup Issue', 'Device', ('test setup', 'modem')),
    ('Unclear', 'Operational', ()),
    ('Operational', 'Operational', ()),
    ('Invalidated', 'Operational', ()),
    ('Procedure Overlap', 'RAN', ('procedure overlap',)),
    ('Radio Configuration Inconsistency', 'RAN', ('configuration inconsistency',)),
    ('High PRB Utilization', 'RAN', ('prb', 'congestion')),
    ('Mobility LTE', 'RAN', ('handover+lte', 'mobility+lte', 'handover+4g')),
    ('Mobility NR', 'RAN', ('handover+nr', 'mobility+nr', 'handover+5g')),
    ('No Failure/ Drop', 'Operational', ()),
    ('IMSI Issue', 'Core', ('imsi',)),
    ('VONR not Enabled in Source/Neighbor Site', 'IMS/E2E', ('vonr',)),
    # The categories of the causes the DT Analyzer RCA finds outside the radio coverage and interference (nq_dta_rca),
    # with the words of the Failure Classification, Category and Subcategory of NetCheck that they stand for.
    ('Protocol / Server', 'Protocol', LEGACY_DTA_CATEGORY_KEYWORDS['Protocol / Server']),
    ('RAN Performance', 'RAN', LEGACY_DTA_CATEGORY_KEYWORDS['RAN Performance']),
    ('Core Network', 'Core', LEGACY_DTA_CATEGORY_KEYWORDS['Core Network']),
    ('Authentication & Registration', 'AAA', LEGACY_DTA_CATEGORY_KEYWORDS['Authentication & Registration']),
    ('IMS / VoLTE', 'IMS/E2E', LEGACY_DTA_CATEGORY_KEYWORDS['IMS / VoLTE']),
    ('EPS Fallback', 'Core EPSFB', LEGACY_DTA_CATEGORY_KEYWORDS['EPS Fallback']),
    ('BLER LTE', 'RF', LEGACY_DTA_CATEGORY_KEYWORDS['BLER LTE']),
    ('BLER NR', 'RF', LEGACY_DTA_CATEGORY_KEYWORDS['BLER NR']),
    ('RAN Capacity', 'RAN', ('capacity',)),
)
# The Root Category of the default causes of the DT Analyzer RCA categories.
LEGACY_CAUSE_CATEGORIES = {
    **{cause: 'Protocol / Server' for cause in ('DNS', 'HTTP', 'TCP connection errors', 'Packet loss', 'Latency', 'Data transfer timeout',
                                                'No DL packets')},
    **{cause: 'RAN Performance' for cause in ('Low throughput', 'RRC layer', 'Paging', 'Inter-RAT transition')},
    **{cause: 'Core Network' for cause in ('TAU reject', 'EPS bearer deactivation', 'NAS mobility management', 'WhatsApp session in GSM')},
    'Authentication/Authorization': 'Authentication & Registration',
    'No QCI1 established': 'IMS / VoLTE', 'VoLTE core': 'IMS / VoLTE',
    'EPS fallback failure': 'EPS Fallback',
    'Access rejected (no resources)': 'RAN Capacity', 'Cell overload': 'RAN Capacity',
    'Insufficient resources': 'Core Network', 'Ping-pong handover': 'Mobility LTE',
}
LEGACY_DTA_CATEGORIES = ('Protocol / Server', 'RAN Performance', 'Core Network', 'Authentication & Registration', 'IMS / VoLTE', 'EPS Fallback',
                  'BLER LTE', 'BLER NR', 'RAN Capacity')
# Root Causes the DT Analyzer RCA added to the catalog (a workspace without them takes them, see non_qualified_calls).
LEGACY_DTA_CAUSES = ('Access rejected (no resources)', 'Insufficient resources', 'Ping-pong handover')
# Root Causes: those of the meeting workbook, then the causes of the first catalog, each in its domain.
LEGACY_CAUSES = (
    ('NLOS due to clutter or terrain profile', 'RF', ('nlos', 'clutter', 'terrain')),
    ('LOS but weak signal', 'RF', ('weak signal',)),
    ('Large distance to the nearest site', 'RF', ('distance to',)),
    ('Road constrains', 'RF', ('road',)),
    ('Missing or late handover', 'RAN', ('late handover', 'missing handover', 'missing neighbour', 'missing neighbor')),
    ('Lack of dominant cell', 'RF', ('lack of dominant', 'pilot pollution')),
    ('Overshooting or excessive cell overlap', 'RF', ('overshoot', 'overshooting', 'cell overlap')),
    ('External UL interference', 'RF', ('external interference', 'external ul interference')),
    ('Internal UL interference', 'RF', ('internal interference', 'internal ul interference')),
    ('Antenna or site RF issue', 'RF', ('antenna', 'vswr')),
    ('Cell overload', 'RAN', ('overload',)),
    ('Incident', 'Operational', ('incident',)),
    ('Open alarms', 'Operational', ('alarm', 'alarms')),
    ('Performance ticket (KPI degradation)', 'Operational', ('kpi degradation',)),
    ('Potential E2E Issue', 'IMS/E2E', ('potential e2e',)),
    ('CRQ implementation on Site or Neighbour', 'Operational', ('crq',)),
    ('Cell/Site Outage', 'Operational', ('outage', 'site down', 'cell down')),
    ('MME/PCRF/IMS issue', 'Core', ('mme', 'pcrf')),
    ('Tunnel Issue', 'Core', ('tunnel',)),
    ('PCI Collision/PCI MOD 3 Collision', 'RAN', ('pci',)),
    ('Call not initiated', 'Device', ('not initiated',)),
    # The causes of the first catalog, with their keywords.
    ('DL interference', 'RF', ('dl interference', 'downlink interference')),
    ('UL interference', 'RF', ('ul interference', 'uplink interference')),
    ('Coverage', 'RF', ('coverage',)),
    ('BLER', 'RF', ('bler',)),
    ('Handover failure', 'RAN', ('handover',)),
    ('RRC layer', 'RAN', ('rrc',)),
    ('Inter-RAT transition', 'RAN', ('inter-rat',)),
    ('Low throughput', 'RAN', ('low throughput',)),
    ('Paging', 'RAN', ('paging',)),
    ('EPS bearer deactivation', 'Core', ('bearer deactivation', 'eps mobility management')),
    ('TAU reject', 'Core', ('tracking area update', 'tau')),
    ('NAS mobility management', 'Core', ('nnas', 'nas')),
    ('WhatsApp session in GSM', 'Core', ('session in gsm',)),
    ('EPS fallback failure', 'Core EPSFB', ('epsfb', 'eps fallback')),
    ('No QCI1 established', 'IMS/E2E', ('qci1', 'qci 1')),
    ('VoLTE core', 'IMS/E2E', ('volte core',)),
    ('E2E trace required', 'IMS/E2E', ('e2e',)),
    ('Authentication/Authorization', 'AAA', ('authentication', 'authorization')),
    ('Packet loss', 'Protocol', ('packet loss',)),
    ('TCP connection errors', 'Protocol', ('tcp',)),
    ('DNS', 'Protocol', ('dns',)),
    ('HTTP', 'Protocol', ('http',)),
    ('Data transfer timeout', 'Protocol', ('timeout',)),
    ('No DL packets', 'Protocol', ('no dl packets',)),
    ('Latency', 'Protocol', ('latency',)),
    ('Device or test setup', 'Device', ('device', 'modem')),
    # The causes of the lack of resources and the handovers the DT Analyzer RCA finds.
    ('Access rejected (no resources)', 'RAN', ('rrc connection reject', 'immediate assignment reject')),
    ('Insufficient resources', 'Core', ('insufficient resources',)),
    ('Ping-pong handover', 'RAN', ('ping-pong', 'ping pong')),
)
ROOT_KINDS = ('domain', 'category', 'cause')
ROOT_KIND_LABELS = {'domain': 'Domains', 'category': 'Root Categories', 'cause': 'Root Causes'}


def legacy_root_catalog() -> dict[str, list[dict[str, Any]]]:
    """The default catalog before ticket #139, which the one-time migrations written for it (V29, V31, V32) complete."""
    return {
        'domains': [{'name': name, 'color': color, 'keywords': list(keywords)} for name, color, keywords in LEGACY_DOMAINS],
        'categories': [{'name': name, 'domain': domain, 'keywords': list(keywords)} for name, domain, keywords in LEGACY_CATEGORIES],
        'causes': [{'name': name, 'domain': domain, 'keywords': list(keywords), 'category': LEGACY_CAUSE_CATEGORIES.get(name, '')}
                   for name, domain, keywords in LEGACY_CAUSES],
    }


def is_current_catalog(catalog: dict[str, Any]) -> bool:
    """Whether a catalog has the generic Root Categories of ticket #139 (any of them)."""
    names = {str(item.get('name') or '').casefold() for item in catalog.get('categories') or [] if isinstance(item, dict)}
    return bool(names & {name.casefold() for name, _domain, _keywords in DEFAULT_CATEGORIES})


def default_root_catalog() -> dict[str, list[dict[str, Any]]]:
    return {
        'domains': [{'name': name, 'color': color, 'keywords': list(keywords)} for name, color, keywords in DEFAULT_DOMAINS],
        'categories': [{'name': name, 'domain': domain, 'keywords': list(keywords)} for name, domain, keywords in DEFAULT_CATEGORIES],
        'causes': [{'name': name, 'domain': domain, 'keywords': list(keywords), 'category': DEFAULT_CAUSE_CATEGORIES.get(name, '')}
                   for name, domain, keywords in DEFAULT_CAUSES],
    }


def default_sections() -> list[dict[str, str]]:
    return [{'key': key, 'label': label, 'color': color} for key, label, color in SECTIONS]


def default_fields() -> list[dict[str, Any]]:
    return [{**field, 'options': [dict(option) for option in field['options']]} for field in DEFAULT_FIELDS]


def default_status_rules() -> list[dict[str, Any]]:
    return [{'status': rule['status'], 'conditions': [dict(condition, values=list(condition['values']))
                                                      for condition in rule['conditions']]} for rule in DEFAULT_STATUS_RULES]


# -- keywords -----------------------------------------------------------------------------------
def normalized_text(value: Any) -> str:
    """Lower-case text with underscores and non-breaking spaces as spaces, for keyword matching."""
    return _normalized(str(value or ''))


@lru_cache(maxsize=65536)
def _normalized(value: str) -> str:
    return re.sub(r'\s+', ' ', value.replace('_', ' ').replace('\xa0', ' ')).strip().casefold()


def keywords(values: Any) -> list[str]:
    """Clean keyword list (a string is split at commas, semicolons and new lines)."""
    if isinstance(values, str):
        values = re.split(r'[,;\n]', values)
    if not isinstance(values, (list, tuple)):
        return []
    cleaned = []
    for value in values:
        parts = [normalized_text(part) for part in str(value or '').split('+')]
        if all(parts):
            cleaned.append('+'.join(parts))
    return list(dict.fromkeys(cleaned))[:30]


@lru_cache(maxsize=4096)
def _word_pattern(keyword: str) -> re.Pattern[str]:
    return re.compile(rf'(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])')


def _word(keyword: str, text: str, match: str) -> bool:
    # Most keywords are not in the text at all: only those that are need the whole-word check.
    if keyword not in text:
        return False
    return match == 'text' or _word_pattern(keyword).search(text) is not None


def keyword_found(values: list[str], text: str, match: str = 'words') -> bool:
    """Whether one keyword appears in the text: as whole words ("rf" in "RF Problems", not in "performance"),
    or anywhere with partial matching. A keyword "a+b" needs every part."""
    if not text:
        return False
    return any(all(_word(part, text, match) for part in keyword.split('+')) for keyword in values)


# -- validation ------------------------------------------------------------------------------
def normalize_sections(items: Any) -> list[dict[str, str]]:
    """The six sections with their names and colours (unknown keys are ignored, missing ones keep their defaults)."""
    given = {str(item.get('key')): item for item in items or [] if isinstance(item, dict)}
    sections = []
    for key, label, color in SECTIONS:
        item = given.get(key) or {}
        name = _clean(item.get('label'), 40) or label
        chosen = str(item.get('color') or '').strip()
        sections.append({'key': key, 'label': name, 'color': chosen if COLOR_PATTERN.fullmatch(chosen) else color})
    return sections


def normalize_options(items: Any, label: str, *, with_keywords: bool = False) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    names: set[str] = set()
    for option in items or []:
        if isinstance(option, str):
            option = {'name': option}
        if not isinstance(option, dict):
            raise ValueError(f'The values of "{label}" are invalid.')
        name = _clean(option.get('name'))
        if not name or name.casefold() in names:
            continue
        names.add(name.casefold())
        color = str(option.get('color') or '').strip()
        entry = {'name': name, 'color': color if COLOR_PATTERN.fullmatch(color) else '',
                 'previous': _clean(option.get('previous'))}
        if with_keywords:
            entry['keywords'] = keywords(option.get('keywords'))
        if _flag(option.get('final')):
            entry['final'] = True
        options.append(entry)
    return options


def normalize_fields(items: Any, existing: dict[str, dict[str, Any]], call_fields: tuple[str, ...]) -> list[dict[str, Any]]:
    """A valid field catalog: unique names and keys, known sections, types and sources.

    The fields bound to the follow-up keep their source and type; new fields get a key from their name.
    """
    if not isinstance(items, list):
        raise ValueError('The field list is invalid.')
    if len(items) > MAX_FIELDS:
        raise ValueError(f'Keep at most {MAX_FIELDS} fields.')
    normalized: list[dict[str, Any]] = []
    labels: set[str] = set()
    taken = set(existing)
    tracking_refs: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('The field list is invalid.')
        label = _clean(item.get('label'), 60)
        if not label:
            raise ValueError('Every field needs a name.')
        if label.casefold() in labels:
            raise ValueError(f'The field "{label}" is repeated.')
        labels.add(label.casefold())
        key = str(item.get('key') or '')
        if key in taken and key not in existing:
            key = ''
        if key not in existing and not re.fullmatch(r'[a-z0-9_]{1,40}', key):
            key = field_key(label, taken)
        taken.add(key)
        previous = existing.get(key) or {}
        source = str(item.get('source') or previous.get('source') or 'user')
        if source not in FIELD_SOURCES:
            raise ValueError(f'Choose where "{label}" takes its value from.')
        ref = str(item.get('source_ref') or previous.get('source_ref') or '').strip()[:200]
        field_type = str(item.get('type') or previous.get('type') or 'text')
        if field_type not in FIELD_TYPES:
            raise ValueError(f'Choose a type for "{label}".')
        if source == 'tracking':
            if ref not in TRACKING_REFS:
                raise ValueError(f'"{label}" shows an unknown follow-up value.')
            if ref in tracking_refs:
                raise ValueError(f'Two fields show the {TRACKING_REFS[ref]}.')
            tracking_refs.add(ref)
        elif source == 'rca' and not ref:
            raise ValueError(f'Choose the RadioLogs RCA column of "{label}".')
        elif source == 'dta' and ref not in DTA_REFS:
            raise ValueError(f'"{label}" shows an unknown value of the DT Analyzer RCA.')
        elif source == 'cdr':
            if not ref:
                raise ValueError(f'Choose the CDR value of "{label}".')
            if ref not in call_fields and not ref.startswith('column:'):
                ref = f'column:{ref}'
        elif source == 'derived':
            if not ref:
                raise ValueError(f'Choose the call values "{label}" is derived from.')
            field_type = 'list'
        elif source == 'priority':
            if ref not in PRIORITY_REFS:
                raise ValueError(f'"{label}" shows an unknown value of the NQ Prioritization.')
            field_type = PRIORITY_TYPES[ref]
        options: list[dict[str, Any]] = []
        if field_type == 'list' and source in {'user', 'derived'}:
            options = normalize_options(item.get('options'), label, with_keywords=source == 'derived')
            if not options:
                raise ValueError(f'Add at least one value to the list "{label}".')
        section = str(item.get('section') or previous.get('section') or 'analysis')
        if section not in SECTION_KEYS:
            raise ValueError(f'Choose a section for "{label}".')
        editable = source == 'user'
        normalized.append({
            'key': key, 'label': label, 'section': section, 'type': field_type, 'source': source, 'source_ref': ref,
            'options': options, 'in_table': bool(item.get('in_table')), 'in_export': bool(item.get('in_export', True)),
            'in_summary': bool(item.get('in_summary')) and field_type in {'list', 'yes_no'},
            'required_to_close': bool(item.get('required_to_close')) and editable,
            'suggest_from': str(item.get('suggest_from') or '') if editable and str(item.get('suggest_from') or '') in call_fields else '',
            'description': str(item.get('description') or '').strip()[:300],
            # (A catalog of before #186 has no conditions: the field keeps its own.)
            'applies_when': (normalize_conditions(item['applies_when'] if 'applies_when' in item else previous.get('applies_when'), label)
                             if editable else []),
        })
    return normalized


def normalize_root_catalog(catalog: Any) -> dict[str, list[dict[str, Any]]]:
    """Valid domains (unique, coloured) and categories and causes (unique, each in a known domain or none, the domain
    chosen by hand), each cause with the known root category it is mapped to or none."""
    if not isinstance(catalog, dict):
        raise ValueError('The root cause catalog is invalid.')
    result: dict[str, list[dict[str, Any]]] = {'domains': [], 'categories': [], 'causes': []}
    seen: set[str] = set()
    for item in catalog.get('domains') or []:
        if not isinstance(item, dict):
            raise ValueError('The root cause catalog is invalid.')
        name = _clean(item.get('name'), 60)
        if not name:
            raise ValueError('Every domain needs a name.')
        if name.casefold() in seen:
            raise ValueError(f'The domain "{name}" is repeated.')
        seen.add(name.casefold())
        color = str(item.get('color') or '').strip()
        result['domains'].append({'name': name, 'color': color if COLOR_PATTERN.fullmatch(color) else '#7b8790',
                                  'keywords': keywords(item.get('keywords')), 'previous': _clean(item.get('previous'), 60)})
    domains = {domain['name'].casefold(): domain['name'] for domain in result['domains']}
    renamed = {domain['previous'].casefold(): domain['name'] for domain in result['domains'] if domain['previous']}
    categories: dict[str, str] = {}
    for kind, plural, title in (('category', 'categories', 'Root Category'), ('cause', 'causes', 'Root Cause')):
        names: set[str] = set()
        for item in catalog.get(plural) or []:
            if not isinstance(item, dict):
                raise ValueError('The root cause catalog is invalid.')
            name = _clean(item.get('name'))
            if not name:
                raise ValueError(f'Every {title} needs a name.')
            if name.casefold() in names:
                raise ValueError(f'The {title} "{name}" is repeated.')
            names.add(name.casefold())
            domain = _clean(item.get('domain'), 60)
            domain = domains.get(domain.casefold()) or renamed.get(domain.casefold()) or ''
            entry = {'name': name, 'domain': domain, 'keywords': keywords(item.get('keywords')), 'previous': _clean(item.get('previous'))}
            if kind == 'cause':
                category = _clean(item.get('category'))
                entry['category'] = categories.get(category.casefold(), '')
            result[plural].append(entry)
        if kind == 'category':
            # A cause mapped to a renamed category follows it.
            categories = {item['previous'].casefold(): item['name'] for item in result['categories'] if item['previous']}
            categories.update({item['name'].casefold(): item['name'] for item in result['categories']})
    return result


def resolve_root_catalog(catalog: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """The domain of every root category and cause: the one chosen for it by hand; else, for a cause, that of the root
    category it is mapped to; else the first domain whose keywords appear in its name or keywords. Each entry keeps
    the domain chosen by hand (``manual_domain``) and where its domain comes from (``domain_from``: manual, category,
    keywords, or empty without a domain)."""
    domains = catalog.get('domains') or []

    def by_keywords(item: dict[str, Any]) -> str:
        text = normalized_text(' | '.join([item['name'], *(item.get('keywords') or [])]))
        return next((domain['name'] for domain in domains if keyword_found(domain.get('keywords') or [], text)), '')

    resolved: dict[str, dict[str, Any]] = {}
    for item in catalog.get('categories') or []:
        manual = item.get('manual_domain', item.get('domain')) or ''
        automatic = '' if manual else by_keywords(item)
        item.update(manual_domain=manual, domain=manual or automatic,
                    domain_from='manual' if manual else 'keywords' if automatic else '')
        resolved[item['name'].casefold()] = item
    for item in catalog.get('causes') or []:
        manual = item.get('manual_domain', item.get('domain')) or ''
        category = resolved.get(str(item.get('category') or '').casefold())
        inherited = '' if manual or category is None else category['domain']
        automatic = '' if manual or inherited else by_keywords(item)
        item.update(manual_domain=manual, category=category['name'] if category else '', domain=manual or inherited or automatic,
                    domain_from='manual' if manual else 'category' if inherited else 'keywords' if automatic else '')
    return catalog


def stored_root_catalog(catalog: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """The catalog as it is stored: each root category and cause with the domain chosen by hand (empty when it
    follows its category or the keywords) and each cause with its root category."""
    def stored(item: dict[str, Any], cause: bool) -> dict[str, Any]:
        entry = {key: value for key, value in item.items() if key not in {'manual_domain', 'domain_from', 'color'}}
        entry['domain'] = item.get('manual_domain', item.get('domain')) or ''
        if cause:
            entry['category'] = item.get('category') or ''
        return entry

    return {'domains': [dict(item) for item in catalog.get('domains') or []],
            'categories': [stored(item, False) for item in catalog.get('categories') or []],
            'causes': [stored(item, True) for item in catalog.get('causes') or []]}


def normalize_status_rules(rules: Any, statuses: list[str], fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rules naming known statuses and conditions on list and Yes / No fields, the team, the analyst or "attended"."""
    if not isinstance(rules, list):
        raise ValueError('The status rules are invalid.')
    names = {name.casefold(): name for name in statuses}
    known = condition_fields(fields)
    normalized = []
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValueError('The status rules are invalid.')
        status = names.get(_clean(rule.get('status'), 60).casefold())
        if not status:
            raise ValueError(f'"{rule.get("status")}" is not one of the statuses.')
        conditions = []
        for condition in rule.get('conditions') or []:
            if not isinstance(condition, dict):
                raise ValueError('The status rules are invalid.')
            field = str(condition.get('field') or '')
            if field not in known:
                raise ValueError(f'The status rule of {status} reads an unknown field.')
            op = str(condition.get('op') or 'in')
            if op not in RULE_OPERATORS:
                raise ValueError(f'The status rule of {status} has an unknown condition.')
            values = [_clean(value) for value in condition.get('values') or [] if _clean(value)]
            if op in {'in', 'not_in'} and not values:
                raise ValueError(f'Choose the values of every condition of the {status} rule.')
            conditions.append({'field': field, 'op': op, 'values': list(dict.fromkeys(values)) if op in {'in', 'not_in'} else []})
        if not conditions:
            raise ValueError(f'Give the {status} rule at least one condition.')
        normalized.append({'status': status, 'conditions': conditions})
    return normalized


# Whether a newer CDR no longer has the call (removed by NetCheck after its review, ticket #211), for the status rules.
REMOVED_FIELD = '@removed'


def condition_fields(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The fields a status rule can read, with the values it can choose."""
    known: dict[str, dict[str, Any]] = {ATTENDED_FIELD: {'label': 'Attended (followed up or commented)', 'values': list(YES_NO)},
                                        '@service': {'label': 'Call type', 'values': list(CALL_TYPES)},
                                        REMOVED_FIELD: {'label': 'Removed in a newer CDR', 'values': list(YES_NO)}}
    for field in fields:
        if field['source'] == 'tracking' and field['source_ref'] in {'team', 'analyst', 'reviewer', 'root_category', 'root_cause'}:
            known[f"@{field['source_ref']}"] = {'label': field['label'], 'values': []}
        elif field['source'] in {'user', 'derived'} and field['type'] in {'list', 'yes_no'}:
            values = [option['name'] for option in field['options']] if field['type'] == 'list' else list(YES_NO)
            known[field['key']] = {'label': field['label'], 'values': values}
    return known


def rules_after_field_changes(rules: list[dict[str, Any]], before: list[dict[str, Any]],
                              after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rules with renamed list values renamed, removed values and fields dropped, and empty rules removed."""
    del before
    new = {field['key']: field for field in after}
    kept: list[dict[str, Any]] = []
    for rule in rules:
        conditions = []
        for condition in rule['conditions']:
            field = condition['field']
            if field.startswith('@'):
                conditions.append(condition)
                continue
            target = new.get(field)
            if target is None or target['type'] not in {'list', 'yes_no'}:
                continue
            if target['type'] == 'list':
                renamed = {option.get('previous', '').casefold(): option['name'] for option in target['options'] if option.get('previous')}
                names = {option['name'].casefold(): option['name'] for option in target['options']}
                values = []
                for value in condition['values']:
                    value = renamed.get(value.casefold(), value) if value.casefold() not in names else names[value.casefold()]
                    if value.casefold() in names:
                        values.append(names[value.casefold()])
                if condition['op'] in {'in', 'not_in'} and not values:
                    continue
                condition = {**condition, 'values': list(dict.fromkeys(values))}
            conditions.append(condition)
        if conditions:
            kept.append({**rule, 'conditions': conditions})
    return kept


def rules_after_status_changes(rules: list[dict[str, Any]], renamed: dict[str, str], statuses: list[str]) -> list[dict[str, Any]]:
    names = {name.casefold() for name in statuses}
    result = []
    for rule in rules:
        status = renamed.get(rule['status'].casefold(), rule['status'])
        if status.casefold() in names:
            result.append({**rule, 'status': status})
    return result


def normalize_conditions(conditions: Any, label: str) -> list[dict[str, Any]]:
    """The conditions of when a field applies, as those of a status rule (field, operator and values)."""
    if not conditions:
        return []
    if not isinstance(conditions, list):
        raise ValueError(f'The conditions of "{label}" are invalid.')
    result = []
    for condition in conditions:
        if not isinstance(condition, dict) or not str(condition.get('field') or '').strip():
            raise ValueError(f'Every condition of "{label}" needs a field.')
        op = str(condition.get('op') or 'in')
        if op not in RULE_OPERATORS:
            raise ValueError(f'A condition of "{label}" has an unknown operator.')
        values = [str(value).strip() for value in condition.get('values') or [] if str(value).strip()]
        if op in {'in', 'not_in'} and not values:
            raise ValueError(f'Choose the values of every condition of "{label}".')
        result.append({'field': str(condition['field']).strip(), 'op': op, 'values': values if op in {'in', 'not_in'} else []})
    return result


def conditions_text(conditions: list[dict[str, Any]]) -> str:
    """The conditions of a field as the catalog workbook writes them: ``planned_status in Planned; @service in Voice|Speech``."""
    return '; '.join(' '.join(part for part in (condition['field'], condition['op'], '|'.join(condition.get('values') or [])) if part)
                     for condition in conditions)


def conditions_from_text(text: Any) -> list[dict[str, Any]]:
    """The conditions of a field read from the catalog workbook (see ``conditions_text``)."""
    conditions = []
    for part in str(text or '').split(';'):
        words = part.strip().split(' ', 2)
        if len(words) >= 2 and words[1] in RULE_OPERATORS:
            values = [value.strip() for value in (words[2] if len(words) > 2 else '').split('|') if value.strip()]
            conditions.append({'field': words[0], 'op': words[1], 'values': values})
    return conditions


def applies_when_after_field_changes(fields: list[dict[str, Any]], before: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The fields with the conditions of when they apply following the list values renamed, without the values removed
    and the fields no longer there (a condition left without values goes, and the field applies to more calls)."""
    for field in fields:
        if field.get('applies_when'):
            kept = rules_after_field_changes([{'status': '', 'conditions': field['applies_when']}], before, fields)
            field['applies_when'] = kept[0]['conditions'] if kept else []
    return fields


def not_applicable_keys(fields: list[dict[str, Any]], values: dict[str, str]) -> set[str]:
    """The fields of the analysts that do not apply to a call (some condition of when they apply does not hold for
    ``values``, those the status rules read), whatever the value they have."""
    return {field['key'] for field in fields if field['source'] == 'user' and field.get('applies_when')
            and not all(_condition_holds(condition, values) for condition in field['applies_when'])}


def evaluate_status(rules: list[dict[str, Any]], values: dict[str, str], fallback: str) -> str:
    """The status of the first rule whose conditions all hold for ``values`` (field key → value), else ``fallback``."""
    for rule in rules:
        if all(_condition_holds(condition, values) for condition in rule['conditions']):
            return rule['status']
    return fallback


def _condition_holds(condition: dict[str, Any], values: dict[str, str]) -> bool:
    value = str(values.get(condition['field']) or '').strip()
    wanted = {item.casefold() for item in condition['values']}
    if condition['op'] == 'empty':
        return not value
    if condition['op'] == 'not_empty':
        return bool(value)
    if condition['op'] == 'not_in':
        return value.casefold() not in wanted
    return value.casefold() in wanted


# -- Excel catalog --------------------------------------------------------------------------
CATALOG_FORMAT = 'NQ Analysis Center catalog'
_YES = {'yes', 'y', 'true', '1', 'x', 'si', 'sí'}


def _flag(value: Any) -> bool:
    return str(value if value is not None else '').strip().casefold() in _YES


def catalog_workbook(sections: list[dict[str, str]], fields: list[dict[str, Any]], statuses: list[dict[str, Any]],
                     teams: list[dict[str, Any]], root: dict[str, list[dict[str, Any]]], rules: list[dict[str, Any]]) -> bytes:
    """The catalog as an Excel workbook: About, Sections, Fields, Lists, Root Catalog and Status Rules sheets.

    Every sheet is a plain table, so the catalog can be edited in Excel and imported again.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    header_font = Font(bold=True, color='FFFFFF')
    by_section = {section['key']: section for section in sections}

    def sheet(title: str, headers: list[str], rows: list[list[Any]], widths: list[int], fill: str = '7D1238',
              colors: list[str] | None = None):
        target = workbook.create_sheet(title)
        target.append(headers)
        for cell in target[1]:
            cell.font, cell.fill = header_font, PatternFill('solid', fgColor=fill)
        for index, row in enumerate(rows):
            target.append(row)
            if colors and colors[index]:
                target.cell(index + 2, 1).fill = PatternFill('solid', fgColor=colors[index].lstrip('#'))
                target.cell(index + 2, 1).font = Font(bold=True, color=contrast_color(colors[index]))
        target.freeze_panes = 'A2'
        for index, width in enumerate(widths, start=1):
            target.column_dimensions[get_column_letter(index)].width = width
        for row in target.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical='top', wrap_text=True)
        return target

    about = workbook.active
    about.title = 'About'
    for line in (
        [CATALOG_FORMAT],
        ['Edit the sheets and import the workbook again in Non-Qualified Calls → Analysis Center → Fields & Sections → Import Catalog.'],
        ['Sections: the name and colour of the six sections (their keys are fixed).'],
        ['Fields: one row per field, in the order of the table and of the Excel export. Source is user, tracking, cdr, rca or derived.'],
        ['Lists: the values of every list field (List = field key), with their colour and, for derived lists, their keywords.'],
        ['Root Catalog: Domains, Root Categories and Root Causes. A category names its domain, a cause its root category and its domain; '
         'an empty domain follows the category of the cause, else the keywords of the domains. Keywords suggest them.'],
        ['Statuses and Teams: the NQ Call Status values (Closed = Yes ends the follow-up) and the responsible teams.'],
        ['Status Rules: the first rule whose conditions all hold sets the status; Field "@attended" is Yes once the call is followed up.'],
    ):
        about.append(line)
    about['A1'].font = Font(bold=True, size=14, color='7D1238')
    about.column_dimensions['A'].width = 120
    sheet('Sections', ['Key', 'Section', 'Colour'], [[section['key'], section['label'], section['color']] for section in sections],
          [18, 26, 12], colors=[section['color'] for section in sections])
    sheet('Fields', ['Order', 'Section', 'Field', 'Key', 'Type', 'Source', 'Source Reference', 'In Table', 'In Excel', 'In Summary',
                     'Required to Close', 'Suggest From', 'Description', 'Applies When'],
          [[index + 1, by_section.get(field['section'], {}).get('label', field['section']), field['label'], field['key'],
            field['type'], field['source'], field['source_ref'], 'Yes' if field['in_table'] else 'No',
            'Yes' if field.get('in_export', True) else 'No', 'Yes' if field['in_summary'] else 'No',
            'Yes' if field['required_to_close'] else 'No', field.get('suggest_from', ''), field.get('description', ''),
            conditions_text(field.get('applies_when') or [])]
           for index, field in enumerate(fields)],
          [7, 16, 34, 30, 11, 10, 26, 9, 9, 11, 10, 14, 60, 40],
          colors=[by_section.get(field['section'], {}).get('color', '') for field in fields])
    list_rows = [[field['key'], option['name'], option.get('color', ''), ', '.join(option.get('keywords') or []),
                  'Yes' if option.get('final') else '']
                 for field in fields if field['type'] == 'list' and field['source'] in {'user', 'derived'}
                 for option in field['options']]
    sheet('Lists', ['List', 'Value', 'Colour', 'Keywords', 'Final'], list_rows, [30, 40, 12, 60, 8])
    stored = stored_root_catalog(root)
    root_rows = [['Domain', item['name'], '', '', item.get('color', ''), ', '.join(item.get('keywords') or [])] for item in stored['domains']]
    root_rows += [['Root Category', item['name'], '', item['domain'], '', ', '.join(item.get('keywords') or [])]
                  for item in stored['categories']]
    root_rows += [['Root Cause', item['name'], item['category'], item['domain'], '', ', '.join(item.get('keywords') or [])]
                  for item in stored['causes']]
    sheet('Root Catalog', ['Kind', 'Name', 'Root Category', 'Domain', 'Colour', 'Keywords'], root_rows, [16, 44, 34, 18, 12, 60])
    option_rows = [['Status', item['name'], item['color'], 'Yes' if item.get('closed') else 'No', 'Yes' if item.get('in_queue') else 'No', '']
                   for item in statuses]
    option_rows += [['Team', item['name'], item['color'], '', '', ', '.join(item.get('members') or [])] for item in teams]
    sheet('Statuses and Teams', ['Kind', 'Name', 'Colour', 'Closed', 'In Queue', 'Members'], option_rows, [10, 34, 12, 9, 10, 50])
    rule_rows = [[index + 1, rule['status'], condition['field'], condition['op'], ', '.join(condition['values'])]
                 for index, rule in enumerate(rules) for condition in rule['conditions']]
    sheet('Status Rules', ['Rule', 'Status', 'Field', 'Condition', 'Values'], rule_rows, [7, 24, 28, 12, 60])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def contrast_color(hex_color: str) -> str:
    match = COLOR_PATTERN.fullmatch(hex_color or '')
    if not match:
        return 'FFFFFF'
    value = int(hex_color[1:], 16)
    red, green, blue = (value >> 16) & 255, (value >> 8) & 255, value & 255
    return '2A1A20' if (0.299 * red + 0.587 * green + 0.114 * blue) > 160 else 'FFFFFF'


def _rows(sheet) -> list[dict[str, Any]]:
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [normalized_text(value) for value in rows[0]]
    return [{header: value for header, value in zip(headers, row) if header} for row in rows[1:]
            if any(value not in (None, '') for value in row)]


def _split(value: Any) -> list[str]:
    return [part.strip() for part in re.split(r'[,;\n]', str(value or '')) if part.strip()]


def read_catalog_workbook(content: bytes) -> dict[str, Any]:
    """The catalog of a workbook: the format written by ``catalog_workbook`` or the meeting layout
    (sections in the first row, field names in the second and value lists below)."""
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    names = {sheet.title.casefold(): sheet for sheet in workbook.worksheets}
    if 'fields' not in names:
        return _read_meeting_layout(workbook.worksheets[0])
    catalog: dict[str, Any] = {'format': 'catalog'}
    if 'sections' in names:
        catalog['sections'] = [{'key': str(row.get('key') or '').strip(), 'label': row.get('section'), 'color': row.get('colour') or row.get('color')}
                               for row in _rows(names['sections'])]
    section_keys = {normalized_text(section['label']): section['key'] for section in catalog.get('sections') or default_sections()}
    section_keys.update({key: key for key in SECTION_KEYS})
    section_keys.update({normalized_text(label): key for key, label, _color in SECTIONS})
    lists: dict[str, list[dict[str, Any]]] = {}
    if 'lists' in names:
        for row in _rows(names['lists']):
            lists.setdefault(str(row.get('list') or '').strip(), []).append(
                {'name': row.get('value'), 'color': row.get('colour') or row.get('color') or '', 'keywords': _split(row.get('keywords')),
                 'final': _flag(row.get('final'))})
    fields = []
    for row in sorted(_rows(names['fields']), key=lambda row: float(row.get('order') or 0) if str(row.get('order') or '').replace('.', '', 1).isdigit() else 0):
        label = str(row.get('field') or '').strip()
        if not label:
            continue
        key = str(row.get('key') or '').strip()
        fields.append({
            'key': key, 'label': label, 'section': section_keys.get(normalized_text(row.get('section')), 'analysis'),
            'type': str(row.get('type') or 'text').strip(), 'source': str(row.get('source') or 'user').strip(),
            'source_ref': str(row.get('source reference') or '').strip(), 'options': lists.get(key) or lists.get(label) or [],
            'in_table': _flag(row.get('in table')), 'in_export': _flag(row.get('in excel')) if row.get('in excel') is not None else True,
            'in_summary': _flag(row.get('in summary')), 'required_to_close': _flag(row.get('required to close')),
            'suggest_from': str(row.get('suggest from') or '').strip(), 'description': str(row.get('description') or '').strip(),
            # (A workbook of before #186 has no Applies When: the fields keep their conditions.)
            **({'applies_when': conditions_from_text(row.get('applies when'))} if 'applies when' in row else {}),
        })
    catalog['fields'] = fields
    if 'root catalog' in names:
        root: dict[str, list[dict[str, Any]]] = {'domains': [], 'categories': [], 'causes': []}
        plural = {'domain': 'domains', 'root category': 'categories', 'category': 'categories', 'root cause': 'causes', 'cause': 'causes'}
        for row in _rows(names['root catalog']):
            target = plural.get(normalized_text(row.get('kind')))
            if not target:
                continue
            item = {'name': row.get('name'), 'keywords': _split(row.get('keywords'))}
            if target == 'domains':
                item['color'] = row.get('colour') or row.get('color') or ''
            else:
                item['domain'] = row.get('domain') or ''
            if target == 'causes':
                item['category'] = row.get('root category') or ''
            root[target].append(item)
        catalog['root'] = root
    if 'statuses and teams' in names:
        statuses, teams = [], []
        for row in _rows(names['statuses and teams']):
            kind = normalized_text(row.get('kind'))
            if kind == 'status':
                status = {'name': row.get('name'), 'color': row.get('colour') or '', 'closed': _flag(row.get('closed'))}
                if str(row.get('in queue') or '').strip():
                    status['in_queue'] = _flag(row.get('in queue'))
                statuses.append(status)
            elif kind == 'team':
                teams.append({'name': row.get('name'), 'color': row.get('colour') or '', 'members': _split(row.get('members'))})
        catalog['statuses'], catalog['teams'] = statuses, teams
    if 'status rules' in names:
        rules: dict[int, dict[str, Any]] = {}
        for row in _rows(names['status rules']):
            number = int(float(row.get('rule') or 0)) if str(row.get('rule') or '').replace('.', '', 1).isdigit() else len(rules) + 1
            rule = rules.setdefault(number, {'status': str(row.get('status') or '').strip(), 'conditions': []})
            rule['conditions'].append({'field': str(row.get('field') or '').strip(), 'op': str(row.get('condition') or 'in').strip(),
                                       'values': _split(row.get('values'))})
        catalog['rules'] = [rules[number] for number in sorted(rules)]
    return catalog


# The meeting layout: section titles in the first row, field names in the second, then a status
# row, the value kind, notes and the example values below.
_SECTION_TITLES = {'rca': 'rca', 'general': 'general', 'failure event': 'failure_event', 'analysis': 'analysis',
                   'implementation': 'implementation', 'planning': 'planning'}


def _read_meeting_layout(sheet) -> dict[str, Any]:
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    if len(rows) < 2:
        raise ValueError('The workbook has no fields.')
    defaults = {normalized_text(field['label']): field for field in DEFAULT_FIELDS}
    defaults.update({normalized_text(field['key']): field for field in DEFAULT_FIELDS})
    fields = []
    section = 'general'
    labels: set[str] = set()
    for index, title in enumerate(rows[1]):
        heading = normalized_text(rows[0][index] if index < len(rows[0]) else '')
        for word, key in _SECTION_TITLES.items():
            if heading.startswith(word):
                section = key
        label = re.sub(r'\s+', ' ', str(title or '')).strip()[:60]
        if not label or label.casefold() in labels:
            continue
        labels.add(label.casefold())
        known = defaults.get(normalized_text(label))
        values = []
        for row in rows[5:]:
            text = re.sub(r'\s+', ' ', str(row[index] if index < len(row) and row[index] is not None else '')).strip()
            if text and text.casefold() not in {value.casefold() for value in values}:
                values.append(text)
        if known is not None:
            field = {**known, 'section': section, 'options': [dict(option) for option in known['options']]}
            if field['source'] == 'user' and field['type'] == 'list':
                names = {option['name'].casefold() for option in field['options']}
                field['options'] += [{'name': value, 'color': '', 'keywords': []} for value in values
                                     if value.casefold() not in names and value.casefold() != 'user define']
            fields.append(field)
            continue
        kind = normalized_text(rows[3][index] if len(rows) > 3 and index < len(rows[3]) else '')
        lowered = [value.casefold() for value in values]
        if 'boole' in kind or (lowered and set(lowered) <= {'yes', 'no'}):
            field_type, options = 'yes_no', []
        elif 'fecha' in kind or 'date' in kind:
            field_type, options = 'date', []
        elif 'decimal' in kind or 'number' in kind:
            field_type, options = 'number', []
        elif 'lista' in kind or 'list' in kind:
            field_type, options = 'list', [{'name': value, 'color': '', 'keywords': []} for value in values if value.casefold() != 'user define']
        else:
            field_type, options = ('long_text' if 'ilimitado' in kind or 'unlimited' in kind else 'text'), []
        if field_type == 'list' and not options:
            field_type = 'text'
        fields.append(_field('', label, section, field_type, options=tuple(options)))
    return {'format': 'meeting', 'fields': fields}
