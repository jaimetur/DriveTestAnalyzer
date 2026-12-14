"""Starter content of every workspace: what it needs to show charts as soon as it has CDRs.

New deployments and new workspaces, and existing workspaces once, receive the content shipped in
``assets`` that they do not have yet (matched by name, so nothing of theirs is replaced):

- ``assets/scoring-methodologies/*.json``: Scoring & GAP Analysis methodologies (portable format), each with the
  campaigns it applies to (NetCheck 2025 up to 2026-Q1, NetCheck 2026 for 2026-Q2, NetCheck 2026-Q3 from 2026-Q3;
  NetCheck 2026 is the active one of a new workspace); a methodology added to the folder later reaches every existing
  workspace once too (without its campaigns when they overlap those of one of its methodologies);
- ``assets/ppt-templates/*.csv``: Report Templates, named after their file, each serving the CDRs of any NR Mode (their
  titles name it with ``{NR Mode}`` and ``{NR Mode Name}``);
- ``assets/ppt-designs/*.json``: PPT Designs, which use those templates, each reading the CDRs of its NR Mode
  (``nr_mode``: NSA, SA or NSA+SA for both, whose SA CDRs follow ``sa_campaigns``); the templates and PPT Designs shipped
  later (``LATER_EXAMPLES``: the NSA & SA comparison DT Analyzer - FDFS DL (NSA & SA), DT Analyzer - All Supported Chart Types, an
  example of every chart type drawn on the NSA and SA CDRs of the workspace, and the three chapters of the Quarterly BNP
  Report) reach every existing workspace once, and an example
  shipped before that a workspace keeps as it was shipped is replaced in place by the one that followed it
  (``SUPERSEDED_EXAMPLES``);
- ``assets/autocalculated-fields/default-autocalculated-fields.json``: the Auto-calculated Fields every new
  workspace starts with, which the templates use; those shipped later (after ``FIELDS_SHIPPED_BEFORE``) reach every
  existing workspace once;
- ``assets/scoring-report-configurations/*.json``: saved Scoring report configurations (``name`` and
  ``configuration``);
- ``assets/query-builder-queries/*.json``: saved Query Builder queries (``name``, ``description`` and
  ``query_sql`` on the ``selected_data``, ``selected_voice`` and ``selected_speech`` views);
- ``assets/bundle-report-template-favourites/*.json``: the reports of Reporting (``name`` and ``definition``, as
  their export carries them), which find the shipped PPT Designs by their name; they start without a schedule;
- ``assets/scoring-favourite-scorings/*.json``: Scoring & GAP Favourite Scorings (an entry of their export without its
  CDRs), each with a Campaign choice (Latest campaign…) whose CDRs it takes once the workspace has them.

The Vendor Maps of a new workspace come from ``assets/labels-vendors/default-vendor-maps.json`` (see ``repository``);
the default Campaign Maps from ``assets/labels-campaigns/default-campaign-map.json`` (see ``column_names``).
The content is that of the UK workspace without what only fits it (its regions, London, its cities one by one and its
operators), the comments of the slides, CDRs, email recipients or users; its GAP references are UK operators.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from src.config import PROJECT_ROOT
from src.modules.cdr.column_names import column_identity

ASSETS = PROJECT_ROOT / 'assets'
STATE_KEY = 'starter_content_initialized_v2'
DESIGNS_STATE_KEY = 'ppt_designs_v2'
SCORING_STATE_KEY = 'scoring_configuration'
# The shipped methodologies each workspace was given, so a methodology shipped later reaches it once and a
# methodology it deleted is not given again. Workspaces set up before this record received these.
METHODOLOGIES_STATE_KEY = 'starter_methodologies_offered'
METHODOLOGIES_SHIPPED_BEFORE = ('netcheck-2026',)
# The methodology a new workspace starts with as its active one (the others apply to the campaigns they name).
BASE_METHODOLOGY = 'netcheck-2026'
# The Report Templates shipped after workspaces were set up, which reach each of them once with their PPT Designs (those
# of ``assets/ppt-designs`` that use them); a workspace that deleted them is not given them again.
LATER_EXAMPLES_STATE_KEY = 'starter_examples_offered'
LATER_EXAMPLES = ('DT Analyzer - FDFS DL (NSA & SA)', 'DT Analyzer - All Supported Chart Types',
                  # v0.12.8: the chapters of the Quarterly BNP Report (ticket #202).
                  'Quarterly BNP Report - City', 'Quarterly BNP Report - Vendor Split', 'Quarterly BNP Report - SA vs NSA',
                  'E2E - NetCheck BMP Report')
# The shipped Auto-calculated Fields each workspace was given, so a field shipped later reaches it once (one it deleted
# is not given again). Workspaces set up before this record received these.
FIELDS_STATE_KEY = 'starter_fields_offered'
FIELDS_SHIPPED_BEFORE = ('Call_Family', 'Test_Family', 'Test_Result_Group', 'RAT_Group', 'NR_Mode_from_RAT')
# Starter examples shipped before under another name or with another content, each with the example that follows it
# now, the SHA-256 of its template and its PPT Designs as they were shipped. A workspace that still has one as it was
# shipped (template and PPT Designs unchanged) has it replaced in place by the example that follows it, keeping their
# identities so whatever names them follows; one it changed stays as it is, beside the example that follows it; one it
# deleted (with every later one) is not given again.
SUPERSEDED_EXAMPLES: dict[str, dict[str, Any]] = {
    # v0.10.1: an NSA Design on the latest 3 campaigns, with slides of three columns.
    'All Chart Types': {
        'successor': 'DT Analyzer - All Supported Chart Types',
        'template_sha256': '1b9f19150f87a13680ddd1acdac1b9afcc91c178132e8259667b56951d7eec0c',
        'designs': [{
            'name': 'NSA - All Chart Types', 'template': 'All Chart Types', 'nr_mode': 'NSA', 'scope': 'single',
            'vendor_comparison': 'operator_vendor', 'custom_fields': [], 'hidden_filters': [], 'auto_cdrs': True,
            'filters': {'Campaign': ['@latest-3-campaigns']}, 'slide_comments': {},
        }],
    },
    # v0.10.1: the same example as it follows now, under a shorter name.
    'DT Analyzer - All Chart Types': {
        'successor': 'DT Analyzer - All Supported Chart Types',
        'template_sha256': '8b4d001425d3af1cf7d54f4002501aba32e8585208581768ffd9883c98db3d28',
        'designs': [{
            'name': 'DT Analyzer - All Chart Types', 'template': 'DT Analyzer - All Chart Types', 'nr_mode': 'NSA+SA',
            'sa_campaigns': ['@latest-2-campaigns'], 'scope': 'single', 'vendor_comparison': 'operator_vendor',
            'custom_fields': [], 'hidden_filters': [], 'auto_cdrs': True, 'filters': {'Campaign': ['@latest-2-campaigns']},
            'slide_comments': {},
        }],
    },
    # v0.10.1: the same NSA & SA comparison, before the examples of the application were named after it.
    'FDFS DL (NSA & SA)': {
        'successor': 'DT Analyzer - FDFS DL (NSA & SA)',
        'template_sha256': 'b5f110ea6e277f7f2cfa5b3ad2e0adfe21fa466fc1306632c4338ee39204e5ac',
        'designs': [{
            'name': 'NSA & SA - FDFS DL (NSA & SA)', 'template': 'FDFS DL (NSA & SA)', 'nr_mode': 'NSA+SA', 'scope': 'single',
            'vendor_comparison': 'operator_vendor', 'custom_fields': [], 'hidden_filters': [], 'auto_cdrs': True,
            'filters': {'Campaign': ['@latest-3-campaigns']}, 'sa_campaigns': ['@latest-campaign'], 'slide_comments': {},
        }],
    },
}
# What the application adds to a stored PPT Design without the user changing it.
DESIGN_KEYS_ADDED_BY_THE_APP = frozenset({'template_uid'})


def _json_files(folder: Path) -> list[Path]:
    return sorted(folder.glob('*.json')) if folder.is_dir() else []


def _seed_methodologies(repository: Any) -> int:
    """Add the shipped methodologies not given to the workspace yet (matched by id or name); keep its active one."""
    from src.modules.scoring.scoring_config import unwrap_scoring_profiles_payload, validate_scoring_profiles
    from src.modules.scoring.scoring_methodologies import check_campaign_overlaps

    stored = repository.get_workspace_state(METHODOLOGIES_STATE_KEY)
    if stored is not None:
        offered = set(json.loads(stored or '[]'))
    else:
        offered = set(METHODOLOGIES_SHIPPED_BEFORE) if repository.get_workspace_state(STATE_KEY) == '1' else set()
    shipped = []
    for path in _json_files(ASSETS / 'scoring-methodologies'):
        payload = unwrap_scoring_profiles_payload(json.loads(path.read_text(encoding='utf-8')))
        shipped.extend(payload['profiles'] if payload else [])
    # The base methodology first: it is the active one of a new workspace.
    shipped = [profile for profile in sorted(shipped, key=lambda item: (item['id'] != BASE_METHODOLOGY, str(item['name']).casefold()))
               if profile['id'] not in offered]
    added = 0
    for profile in shipped:
        raw = repository.get_workspace_state(SCORING_STATE_KEY)
        if raw is None or not raw.strip():
            repository.replace_scoring_profiles(validate_scoring_profiles({'active_profile_id': profile['id'], 'profiles': [profile]}))
            added += 1
        else:
            current = repository.get_scoring_profiles()
            known = {item['id'] for item in current['profiles']} | {item['name'].casefold() for item in current['profiles']}
            if profile['id'] not in known and profile['name'].casefold() not in known:
                try:
                    profiles = validate_scoring_profiles({
                        'active_profile_id': current['active_profile_id'], 'profiles': [*current['profiles'], profile]})
                    check_campaign_overlaps(profiles['profiles'])
                except ValueError:
                    # Its campaigns overlap those of a methodology of the workspace: it is added without them.
                    profiles = validate_scoring_profiles({
                        'active_profile_id': current['active_profile_id'],
                        'profiles': [*current['profiles'], {key: value for key, value in profile.items() if key != 'campaigns'}]})
                repository.replace_scoring_profiles(profiles)
                added += 1
        offered.add(profile['id'])
    if shipped or stored is None:
        repository.set_workspace_state(METHODOLOGIES_STATE_KEY, json.dumps(sorted(offered)))
    return added


def _seed_templates(repository: Any, username: str) -> int:
    added = 0
    existing = {str(row['name']).casefold() for row in repository.list_report_templates()}
    for path in sorted((ASSETS / 'ppt-templates').glob('*.csv')):
        if path.stem.casefold() in existing:
            continue
        repository.add_report_template(path.stem, path.read_bytes(), updated_by=username)
        added += 1
    return added


def _seed_designs(repository: Any) -> int:
    stored = repository.get_workspace_state(DESIGNS_STATE_KEY)
    designs = json.loads(stored) if stored else {}
    if not isinstance(designs, dict):
        return 0
    existing = {str(item.get('name') or '').casefold() for item in designs.values() if isinstance(item, dict)}
    added = 0
    for path in _json_files(ASSETS / 'ppt-designs'):
        definition = json.loads(path.read_text(encoding='utf-8'))
        key = str(definition.get('name') or '').casefold()
        if not key or key in existing:
            continue
        designs[str(uuid.uuid4())] = definition
        existing.add(key)
        added += 1
    if added:
        repository.set_workspace_state(DESIGNS_STATE_KEY, json.dumps(designs))
    return added


def _seed_later_examples(repository: Any, username: str) -> int:
    """Add once the templates of ``LATER_EXAMPLES`` (and their PPT Designs) a workspace was not given yet."""
    stored = repository.get_workspace_state(LATER_EXAMPLES_STATE_KEY)
    offered = set(json.loads(stored or '[]'))
    if 'NetCheck E2E BMP Report' in offered:
        offered.add('E2E - NetCheck BMP Report')
    pending = [name for name in LATER_EXAMPLES if name not in offered]
    if not pending:
        return 0
    templates = {str(row['name']).casefold() for row in repository.list_report_templates()}
    raw = repository.get_workspace_state(DESIGNS_STATE_KEY)
    designs = json.loads(raw) if raw else {}
    names = {str(item.get('name') or '').casefold() for item in designs.values() if isinstance(item, dict)}
    added = 0
    for name in pending:
        path = ASSETS / 'ppt-templates' / f'{name}.csv'
        if path.is_file() and name.casefold() not in templates:
            repository.add_report_template(name, path.read_bytes(), updated_by=username)
            added += 1
        for design_path in _json_files(ASSETS / 'ppt-designs'):
            definition = json.loads(design_path.read_text(encoding='utf-8'))
            key = str(definition.get('name') or '').casefold()
            if definition.get('template') == name and key and key not in names and isinstance(designs, dict):
                designs[str(uuid.uuid4())] = definition
                names.add(key)
                added += 1
        offered.add(name)
    if isinstance(designs, dict) and added:
        repository.set_workspace_state(DESIGNS_STATE_KEY, json.dumps(designs))
    repository.set_workspace_state(LATER_EXAMPLES_STATE_KEY, json.dumps(sorted(offered)))
    return added


def _replace_superseded_examples(repository: Any, username: str) -> list[dict[str, Any]]:
    """Replace in place the superseded examples (``SUPERSEDED_EXAMPLES``) a workspace keeps as they were shipped; returns
    what was replaced."""
    offered = set(json.loads(repository.get_workspace_state(LATER_EXAMPLES_STATE_KEY) or '[]'))
    successors = [name for name in dict.fromkeys(item['successor'] for item in SUPERSEDED_EXAMPLES.values()) if name not in offered]
    earlier = {successor: [name for name, item in SUPERSEDED_EXAMPLES.items() if item['successor'] == successor and name in offered]
               for successor in successors}
    if not any(earlier.values()):
        return []
    templates = {str(row['name']) for row in repository.list_report_templates()}
    raw = repository.get_workspace_state(DESIGNS_STATE_KEY)
    designs = json.loads(raw) if raw else {}
    designs = designs if isinstance(designs, dict) else {}
    replaced = []
    for successor, names in earlier.items():
        kept = [name for name in names if name in templates]
        if names and not kept:
            # Every earlier one deleted (one replaced in place lives on under the later name): the example that follows
            # them is not given either.
            offered.add(successor)
            continue
        for name in kept:
            superseded = SUPERSEDED_EXAMPLES[name]
            uses = {key: item for key, item in designs.items() if isinstance(item, dict) and item.get('template') == name}
            as_shipped = [{key: value for key, value in item.items() if key not in DESIGN_KEYS_ADDED_BY_THE_APP}
                          for item in uses.values()]
            if (successor in templates
                    or hashlib.sha256(repository.report_template_content(name)).hexdigest() != superseded['template_sha256']
                    or any(item not in superseded['designs'] for item in as_shipped)):
                # Changed: it stays, and the example that follows it is added beside it (_seed_later_examples).
                continue
            repository.rename_report_template(name, successor, updated_by=username)
            repository.set_report_template_content(successor, (ASSETS / 'ppt-templates' / f'{successor}.csv').read_bytes(),
                                                   updated_by=username)
            followers = [definition for definition in (json.loads(path.read_text(encoding='utf-8'))
                                                       for path in _json_files(ASSETS / 'ppt-designs'))
                         if definition.get('template') == successor]
            for (key, item), definition in zip(uses.items(), followers):
                designs[key] = {**definition, **{field: item[field] for field in DESIGN_KEYS_ADDED_BY_THE_APP if field in item}}
            replaced.append({'template': name, 'replaced_by': successor, 'designs': [item.get('name') for item in uses.values()],
                             'designs_replaced_by': [item.get('name') for item in followers[:len(uses)]]})
            templates = (templates - {name}) | {successor}
            offered.add(successor)
            break
    if replaced:
        repository.set_workspace_state(DESIGNS_STATE_KEY, json.dumps(designs))
    repository.set_workspace_state(LATER_EXAMPLES_STATE_KEY, json.dumps(sorted(offered)))
    return replaced


def _seed_calculated_dimensions(repository: Any) -> int:
    """Add the shipped Auto-calculated Fields a workspace already set up does not have."""
    if repository.get_workspace_state('calculated_dimensions_initialized') != '1':
        # Not set up yet: it starts from the shipped definitions when it is first used.
        return 0
    path = ASSETS / 'autocalculated-fields' / 'default-autocalculated-fields.json'
    shipped = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    current = repository.list_calculated_dimensions()
    known = {column_identity(item.get('name', '')) for item in current}
    missing = [item for item in shipped if column_identity(item.get('name', '')) not in known]
    if not missing:
        return 0
    from src.modules.cdr_analysis.cdr_reporting import calculated_dimensions_json, parse_calculated_dimensions
    # The CDRs get the new fields when the workspace materializes them in the background.
    repository.replace_calculated_dimensions(calculated_dimensions_json(parse_calculated_dimensions([*current, *missing])))
    return len(missing)


def _seed_later_fields(repository: Any) -> int:
    """Add once the shipped Auto-calculated Fields a workspace already set up was not given yet (such as those of the
    Quarterly BNP Report templates); the CDRs get them when the workspace materializes them in the background."""
    if repository.get_workspace_state('calculated_dimensions_initialized') != '1':
        return 0
    path = ASSETS / 'autocalculated-fields' / 'default-autocalculated-fields.json'
    shipped = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    stored = repository.get_workspace_state(FIELDS_STATE_KEY)
    offered = {column_identity(name) for name in (json.loads(stored) if stored else FIELDS_SHIPPED_BEFORE)}
    pending = [item for item in shipped if column_identity(item.get('name', '')) not in offered]
    if not pending:
        return 0
    current = repository.list_calculated_dimensions()
    known = {column_identity(item.get('name', '')) for item in current}
    missing = [item for item in pending if column_identity(item.get('name', '')) not in known]
    if missing:
        from src.modules.cdr_analysis.cdr_reporting import calculated_dimensions_json, parse_calculated_dimensions
        repository.replace_calculated_dimensions(calculated_dimensions_json(parse_calculated_dimensions([*current, *missing])))
    repository.set_workspace_state(FIELDS_STATE_KEY, json.dumps(sorted({*offered, *(column_identity(item.get('name', '')) for item in shipped)})))
    return len(missing)


def _shipped_report_configurations() -> dict[str, dict[str, Any]]:
    configurations = {}
    for path in _json_files(ASSETS / 'scoring-report-configurations'):
        item = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(item, dict) and str(item.get('name') or '').strip():
            configurations[str(item['name']).strip()] = item['configuration']
    return configurations


def _seed_report_configurations(repository: Any) -> int:
    from src.modules.scoring.scoring_reports import load_report_state, save_named_configuration

    existing = {item['name'].casefold() for item in load_report_state(repository)['configurations']}
    added = 0
    for name, configuration in _shipped_report_configurations().items():
        if name.casefold() not in existing:
            save_named_configuration(repository, name, configuration)
            added += 1
    return added


def _seed_queries(repository: Any, username: str) -> int:
    existing = {str(row['name']).casefold() for row in repository.list_query_builder_queries()}
    added = 0
    for path in _json_files(ASSETS / 'query-builder-queries'):
        item = json.loads(path.read_text(encoding='utf-8'))
        name = str(item.get('name') or '').strip()
        if not name or name.casefold() in existing or not str(item.get('query_sql') or '').strip():
            continue
        # No CDRs are chosen: the query runs on the CDRs chosen in Query Builder.
        repository.save_query_builder_query(name, str(item.get('description') or ''), str(item['query_sql']), [], username)
        added += 1
    return added


def _shipped_entries(folder: str, existing: set[str]) -> list[dict[str, Any]]:
    """The shipped items of a folder whose name the workspace does not have yet."""
    entries = []
    for path in _json_files(ASSETS / folder):
        item = json.loads(path.read_text(encoding='utf-8'))
        name = str(item.get('name') or '').strip() if isinstance(item, dict) else ''
        if name and name.casefold() not in existing:
            entries.append(item)
    return entries


QUARTERLY_REPORT_KEY = 'starter_netcheck_e2e_report_v1'


def _rename_e2e_example(repository, username):
    """Rename the original example in place, keeping template, Design, report and schedule IDs."""
    old = 'NetCheck E2E Quarterly'
    template = 'E2E - NetCheck BMP Report'
    design = template
    offered = set(json.loads(repository.get_workspace_state(LATER_EXAMPLES_STATE_KEY) or '[]'))
    if old not in offered:
        return
    from src.modules.reporting import bundle_report_templates as bundles
    from src.modules.reporting.report_tasks import rename_report_task

    names = {row['name'] for row in repository.list_report_templates()}
    if old in names and template.casefold() not in {name.casefold() for name in names}:
        repository.rename_report_template(old, template, updated_by=username)
        content = repository.report_template_content(template)
        repository.set_report_template_content(template, content.replace(
            b'1,NetCheck E2E Quarterly,', b'1,E2E - NetCheck BMP Report,', 1), updated_by=username)
        names.remove(old)
        names.add(template)
    if template in names and old not in names:
        designs = json.loads(repository.get_workspace_state(DESIGNS_STATE_KEY) or '{}')
        changed = set()
        taken = any(str(item.get('name')).casefold() == design.casefold() for item in designs.values())
        for key, item in designs.items():
            if item.get('template') in (old, template):
                item['template'] = template
                if item.get('name') == old and not taken:
                    item['name'] = design
                    taken = True
                if item.get('name') == design:
                    changed.add(key)
        repository.set_workspace_state(DESIGNS_STATE_KEY, json.dumps(designs))
        reports = bundles.list_favourites(repository)
        suffix = ' · Main Cities'
        used = {report['name'].casefold() for report in reports}
        for report in reports:
            definition = report['definition']
            linked = [item for section in definition['sections'] if section['key'] == 'designs'
                      for item in section['items'] if item['key'] in changed]
            if not linked:
                continue
            name = report['name']
            relabel = any(item.get('label') == old for item in linked)
            for item in linked:
                if item.get('label') == old:
                    item['label'] = design
            if name == old + suffix and ('E2E NetCheck BMP Report · Main Cities').casefold() not in used:
                name = 'E2E NetCheck BMP Report · Main Cities'
                if definition.get('title') == old:
                    definition['title'] = design
            if name != report['name'] or relabel:
                bundles.save_favourite(repository, report['id'], name, definition, username)
            if name != report['name']:
                rename_report_task(repository, report['id'], name)
        repository.try_add_log(username, 'e2e_example_renamed', json.dumps({'template': template, 'designs': sorted(changed)}))
    offered.remove(old)
    offered.add(template)
    repository.set_workspace_state(LATER_EXAMPLES_STATE_KEY, json.dumps(sorted(offered)))


def _seed_quarterly_report(repository, username):
    from src.modules.reporting.bundle_report_templates import import_entries, list_favourites, workspace_designs

    version = repository.get_workspace_state(QUARTERLY_REPORT_KEY)
    if version == '2':
        return 0
    designs = workspace_designs(repository)
    if ('E2E - NetCheck BMP Report', 'NSA+SA') not in designs.values():
        return 0
    existing = {row['name'].casefold() for row in list_favourites(repository)}
    variants = ('-nsa', '-sa') if version else ('', '-nsa', '-sa')
    folder = ASSETS / 'bundle-report-template-favourites'
    entries = [json.loads((folder / f'netcheck-e2e-quarterly{suffix}.json').read_text(encoding='utf-8'))
               for suffix in variants]
    pending = [item for item in entries if item['name'].casefold() not in existing]
    count = import_entries(repository, pending, username, designs) if pending else 0
    repository.set_workspace_state(QUARTERLY_REPORT_KEY, '2')
    return count


def _seed_bundle_report_template_favourites(repository: Any, username: str) -> int:
    from src.modules.reporting.bundle_report_templates import import_entries, list_favourites, workspace_designs

    entries = _shipped_entries('bundle-report-template-favourites', {item['name'].casefold() for item in list_favourites(repository)})
    # Each finds the shipped PPT Designs by their name.
    return import_entries(repository, entries, username, workspace_designs(repository)) if entries else 0


def _seed_favourite_scorings(repository: Any) -> int:
    from src.modules.scoring.saved_scorings import SAVED_SCORINGS_FORMAT, SAVED_SCORINGS_VERSION, import_saved_scorings, list_saved_scorings

    entries = _shipped_entries('scoring-favourite-scorings', {item['name'].casefold() for item in list_saved_scorings(repository)})
    if not entries:
        return 0
    # (After the Favourite Scorings the workspace has, whatever their place among the starter ones.)
    return import_saved_scorings(repository, {'format': SAVED_SCORINGS_FORMAT, 'version': SAVED_SCORINGS_VERSION,
                                             'saved_scorings': entries}, takes_order=False)


def seed_starter_content(repository: Any, username: str = 'system') -> dict[str, int] | None:
    """Add the shipped starter content once per workspace; returns what was added, or None when done before.

    Methodologies shipped after the workspace was set up are added to it once too.
    """
    if repository.get_workspace_state(STATE_KEY) == '1':
        _rename_e2e_example(repository, username)
        replaced = _replace_superseded_examples(repository, username)
        if replaced and hasattr(repository, 'try_add_log'):
            repository.try_add_log(username, 'starter_examples_replaced', json.dumps(replaced))
        added = {'methodologies': _seed_methodologies(repository), 'examples_replaced': len(replaced),
                 'examples': _seed_later_examples(repository, username), 'auto_calculated_fields': _seed_later_fields(repository)}
        added['quarterly_report'] = _seed_quarterly_report(repository, username)
        added = {key: value for key, value in added.items() if value}
        if not added:
            return None
        if hasattr(repository, 'try_add_log'):
            repository.try_add_log(username, 'starter_content_added', json.dumps(added))
        return added
    added = {
        'methodologies': _seed_methodologies(repository),
        'report_templates': _seed_templates(repository, username),
        'designs': _seed_designs(repository),
        'auto_calculated_fields': _seed_calculated_dimensions(repository),
        'scoring_report_configurations': _seed_report_configurations(repository),
        'query_builder_queries': _seed_queries(repository, username),
        'favourite_scorings': _seed_favourite_scorings(repository),
    }
    # After the PPT Designs and the report configurations, which the reports name.
    added['bundle_report_template_favourites'] = _seed_bundle_report_template_favourites(repository, username)
    repository.set_workspace_state(QUARTERLY_REPORT_KEY, '2')
    # The later examples came with the templates and PPT Designs above.
    repository.set_workspace_state(LATER_EXAMPLES_STATE_KEY, json.dumps(sorted(LATER_EXAMPLES)))
    shipped_fields = ASSETS / 'autocalculated-fields' / 'default-autocalculated-fields.json'
    if shipped_fields.exists():
        repository.set_workspace_state(FIELDS_STATE_KEY, json.dumps(sorted(
            column_identity(item.get('name', '')) for item in json.loads(shipped_fields.read_text(encoding='utf-8')))))
    repository.set_workspace_state(STATE_KEY, '1')
    if any(added.values()) and hasattr(repository, 'try_add_log'):
        repository.try_add_log(username, 'starter_content_added', json.dumps(added))
    return added
