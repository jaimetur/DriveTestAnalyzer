"""Starter content: every workspace starts with the shipped methodology, Report Templates and Designs."""
import csv
import hashlib
import io
import json
import re

import pytest
from src.config import PROJECT_ROOT
from src.modules.core import starter_content

ASSETS = PROJECT_ROOT / 'assets'
FDFS = 'DT Analyzer - FDFS DL (NSA & SA)'
VENDOR_FILTER = re.compile(r'^\s*(Operator|Vendor|Operator_Vendor|Vendor_Operator)\s', re.IGNORECASE | re.MULTILINE)


def _seed_favourites(repository):
    """The favourites a new workspace starts with, which the client fixture leaves out (see conftest)."""
    return (starter_content._seed_favourite_scorings(repository),
            starter_content._seed_bundle_report_template_favourites(repository, 'system'))


def test_the_shipped_content_names_no_operator_or_vendor():
    # One library: each template serves any NR Mode.
    templates = sorted((ASSETS / 'ppt-templates').glob('*.csv'))
    assert not list((ASSETS / 'ppt-templates').glob('*/*.csv'))
    assert {path.stem for path in templates} == {'NetCheck CDR Report', 'NetCheck CDR Report (Main Cities)', 'RF Quality (RSRP & SINR)',
                                                 'DT Analyzer - Tableau Dashboards', 'DT Analyzer - Tableau Charts',
                                                 'DT Analyzer - Tableau Charts - Only Maps', 'DT Analyzer - FDFS DL (NSA & SA)',
                                                 'DT Analyzer - All Supported Chart Types', 'Quarterly BNP Report - City',
                                                 'Quarterly BNP Report - Vendor Split', 'Quarterly BNP Report - SA vs NSA',
                                                 'E2E - NetCheck BMP Report'}
    for path in templates:
        rows = list(csv.DictReader(io.StringIO(path.read_text(encoding='utf-8'))))
        # No template filters an Operator, nor Vendors by their operator (3_Ericsson); the Tableau templates of the UK
        # workspace chart some Vendors of their own.
        assert rows and not re.search(r'Operator\s+(NOT\s+)?IN\s*\(', path.read_text(encoding='utf-8')), path.name
        assert not any(re.search(r'\bVendor\s+(NOT\s+)?IN\s*\([^)]*_', row.get('Filters') or '', re.I) for row in rows), path.name
        # Nor a city of the UK workspace (each Design chooses its own Main Cities), nor the UK in its title.
        assert not re.search(r'G_Level_4\s+(NOT\s+)?IN\s*\(', path.read_text(encoding='utf-8')), path.name
        assert not any(re.search(r'\bUK\b', row.get('Slide Tittle') or '') for row in rows), path.name
        assert path.stem.startswith('DT Analyzer - Tableau') or not any(VENDOR_FILTER.search(row.get('Filters') or '') for row in rows), path.name
    designs = [json.loads(path.read_text(encoding='utf-8')) for path in (ASSETS / 'ppt-designs').glob('*.json')]
    # The Designs of the UK workspace: one per NR Mode of the NetCheck and RF Quality templates, and one in NSA & SA
    # named after its template of each example of the application (DT Analyzer - …).
    assert {(item['name'], item['template'], item['nr_mode']) for item in designs} == {
        (f'{nr_mode} - {template}', template, nr_mode) for nr_mode in ('NSA', 'SA') for template in (
            'NetCheck CDR Report', 'NetCheck CDR Report (Main Cities)', 'RF Quality (RSRP & SINR)')
    } | {(f'DT Analyzer - {name}', f'DT Analyzer - {name}', 'NSA+SA') for name in (
        'Tableau Dashboards', 'Tableau Charts', 'FDFS DL (NSA & SA)', 'All Supported Chart Types')} | {
        # The chapters of the Quarterly BNP Report (ticket #202), each named after its template.
        ('E2E - NetCheck BMP Report', 'E2E - NetCheck BMP Report', 'NSA+SA'),
        ('Quarterly BNP Report - City', 'Quarterly BNP Report - City', 'NSA+SA'),
        ('Quarterly BNP Report - Vendor Split', 'Quarterly BNP Report - Vendor Split', 'NSA'),
        ('Quarterly BNP Report - SA vs NSA', 'Quarterly BNP Report - SA vs NSA', 'NSA+SA')}
    assert not any({'technology', 'template_technology'} & set(item) for item in designs)
    # The (Main Cities) Designs use the Main Cities of each workspace.
    assert all(item['filters']['City'] == ['@main-cities'] for item in designs
               if item['name'].endswith('(Main Cities)') or item['name'] == 'Quarterly BNP Report - Vendor Split')
    for item in designs:
        assert 'datasets' not in item and not any(
            field.replace(' ', '_').casefold() in {'operator', 'vendor', 'operator_vendor', 'vendor_operator'}
            for field in item.get('filters') or {})
        # Each Design uses a shipped Report Template.
        assert (ASSETS / 'ppt-templates' / f"{item['template']}.csv").exists()
    methodology = json.loads((ASSETS / 'scoring-methodologies' / 'NetCheck_2026.json').read_text(encoding='utf-8'))
    assert [profile['name'] for profile in methodology['profiles']] == ['NetCheck 2026']


def test_a_new_workspace_starts_with_the_shipped_content_once(client):
    import src.DriveTestAnalyzer as app_module

    repository = app_module.repository
    assert repository.get_workspace_state(starter_content.STATE_KEY) == '1'
    assert 'NetCheck 2026' in [profile['name'] for profile in repository.get_scoring_profiles()['profiles']]
    templates = {row['name'] for row in repository.list_report_templates()}
    assert {'NetCheck CDR Report', 'NetCheck CDR Report (Main Cities)', 'RF Quality (RSRP & SINR)'} <= templates
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    names = sorted((item['name'], item['template'], item['nr_mode']) for item in designs.values())
    assert ('NSA - NetCheck CDR Report', 'NetCheck CDR Report', 'NSA') in names
    assert ('SA - NetCheck CDR Report', 'NetCheck CDR Report', 'SA') in names
    assert ('NSA - RF Quality (RSRP & SINR)', 'RF Quality (RSRP & SINR)', 'NSA') in names
    assert ('DT Analyzer - Tableau Charts', 'DT Analyzer - Tableau Charts', 'NSA+SA') in names
    # It is added once: content deleted or renamed later is not added again.
    assert starter_content.seed_starter_content(repository) is None
    # A workspace that already has content with those names keeps it.
    _seed_favourites(repository)
    repository.set_workspace_state(starter_content.STATE_KEY, '0')
    assert set(starter_content.seed_starter_content(repository).values()) == {0}


def test_a_workspace_already_set_up_gets_the_auto_calculated_fields_the_templates_use(client):
    import src.DriveTestAnalyzer as app_module

    repository = app_module.repository
    shipped = json.loads((ASSETS / 'autocalculated-fields' / 'default-autocalculated-fields.json').read_text(encoding='utf-8'))
    repository.replace_calculated_dimensions([shipped[0]])
    repository.set_workspace_state(starter_content.STATE_KEY, '0')
    added = starter_content.seed_starter_content(repository)
    assert added['auto_calculated_fields'] == len(shipped) - 1
    assert [item['name'] for item in repository.list_calculated_dimensions()] == [item['name'] for item in shipped]


def test_the_other_starter_content_fits_any_market(client):
    import src.DriveTestAnalyzer as app_module
    from src.modules.reporting import report_tasks
    from src.modules.scoring.scoring_reports import load_report_state

    repository = app_module.repository
    # Scoring report configurations without filters of a market (the GAP compares the Focus operators of the Operator
    # Maps); their Geographical Areas show the Main Cities of the workspace.
    saved = {item['name']: item['configuration'] for item in load_report_state(repository)['configurations']}
    assert {'National', 'National - Best Network Only', 'National - Most Reliable Network Only', 'National & Main Cities',
            'National per Vendor'} <= set(saved)
    for configuration in saved.values():
        for scenario in configuration['scenarios']:
            assert scenario['context_filters'] == {}
            assert all('operators' not in options['gap'] for options in scenario['scorings'].values())
            assert not scenario['area_summary']['cities'] and scenario['area_summary']['main_cities']
    # Query Builder queries on the views of the chosen CDRs.
    queries = {row['name']: row for row in repository.list_query_builder_queries()}
    assert len(queries) >= 7 and all(json.loads(row['dataset_ids_json']) == [] for row in queries.values())
    assert all(re.search(r'\bselected_(data|voice|speech)\b', row['query_sql']) for row in queries.values())
    # No schedule is shipped: the reports are generated by hand until they are given one.
    assert report_tasks.list_tasks(repository) == [] and not list((ASSETS / 'reporting-jobs').glob('*.json'))


def test_new_workspaces_take_their_vendor_maps_from_the_assets(client):
    import src.DriveTestAnalyzer as app_module

    shipped = json.loads((ASSETS / 'labels-vendors' / 'default-vendor-maps.json').read_text(encoding='utf-8'))
    groups = app_module.repository.list_vendor_mapping_groups()
    assert [group['canonical'] for group in groups[:len(shipped)]] == [item['canonical'] for item in shipped]
    assert [group['color'] for group in groups[:len(shipped)]] == [item['color'] for item in shipped]


def test_netcheck_2026_q3_splits_video_streaming_between_youtube_and_tiktok():
    def load(name):
        return json.loads((ASSETS / 'scoring-methodologies' / name).read_text(encoding='utf-8'))['profiles'][0]

    base, q3 = load('NetCheck_2026.json'), load('NetCheck_2026-Q3.json')
    assert q3['name'] == 'NetCheck 2026-Q3' and q3['id'] != base['id']
    video = {m['kpi']: m for m in q3['configuration']['metrics'] if m['category'] == 'VIDEO STREAM'}
    assert sorted(video) == sorted([f'{service} VIDEO STREAMING {kpi}' for service in ('YOUTUBE', 'TIK TOK')
                                    for kpi in ('SUCCESS RATIO [%]', 'TTFP >= 10 s [%]', 'IRRITATING EXPERIENCE [%]')])
    tiktok = video['TIK TOK VIDEO STREAMING SUCCESS RATIO [%]']
    assert tiktok['calculation']['filters'] == {'Type_of_Test': ['VideoStreaming'], 'Test_Name': ['TikTok']}
    assert (tiktok['contexts']['Drive - City']['max_points'], tiktok['contexts']['Drive - City']['most_reliable_points']) == (18.928, 29.575)
    assert video['YOUTUBE VIDEO STREAMING SUCCESS RATIO [%]']['calculation']['filters']['Test_Name'] == ['YouTube']
    # Video Streaming keeps its 20 %: every environment keeps its Best Network and Most Reliable points.
    for environment in ('Drive - City', 'Drive - Connecting Roads'):
        for field in ('max_points', 'most_reliable_points'):
            total = lambda profile: round(sum(m['contexts'][environment].get(field) or 0 for m in profile['configuration']['metrics']), 6)
            assert total(q3) == total(base)
    # The other KPIs are those of NetCheck 2026.
    others = lambda profile: [m for m in profile['configuration']['metrics'] if m['category'] != 'VIDEO STREAM']
    assert others(q3) == others(base)


def test_a_methodology_shipped_later_reaches_existing_workspaces_once(client):
    import src.DriveTestAnalyzer as app_module

    repository = app_module.repository
    names = lambda: [profile['name'] for profile in repository.get_scoring_profiles()['profiles']]
    # A workspace set up before NetCheck 2026-Q3 was shipped.
    profiles = repository.get_scoring_profiles()
    repository.replace_scoring_profiles({**profiles, 'profiles': [p for p in profiles['profiles'] if p['name'] != 'NetCheck 2026-Q3']})
    with repository.connection() as connection:
        connection.execute("DELETE FROM workspace_state WHERE key = ?", (starter_content.METHODOLOGIES_STATE_KEY,))
    active = repository.get_scoring_profiles()['active_profile_id']
    assert 'NetCheck 2026-Q3' not in names()
    assert starter_content.seed_starter_content(repository) == {'methodologies': 1}
    assert 'NetCheck 2026-Q3' in names() and repository.get_scoring_profiles()['active_profile_id'] == active
    # Deleted later, it is not given again.
    profiles = repository.get_scoring_profiles()
    repository.replace_scoring_profiles({**profiles, 'profiles': [p for p in profiles['profiles'] if p['name'] != 'NetCheck 2026-Q3']})
    assert starter_content.seed_starter_content(repository) is None and 'NetCheck 2026-Q3' not in names()


def test_netcheck_2025_follows_the_2025_26_methodology_up_to_2026_q1():
    from src.modules.scoring.scoring_config import validate_scoring_profiles
    from src.modules.scoring.scoring_methodologies import methodology_for

    def load(name):
        return json.loads((ASSETS / 'scoring-methodologies' / name).read_text(encoding='utf-8'))['profiles'][0]

    old, base, q3 = load('NetCheck_2025.json'), load('NetCheck_2026.json'), load('NetCheck_2026-Q3.json')
    assert (old['id'], old['name']) == ('netcheck-2025', 'NetCheck 2025')
    metrics = {m['code']: m for m in old['configuration']['metrics']}
    base_metrics = {m['code']: m for m in base['configuration']['metrics']}
    # Call Setup Time > 15 s instead of > 10 s, with the same thresholds.
    assert metrics['K3']['kpi'] == 'CALL SETUP TIME > 15 s [%]'
    assert metrics['K3']['calculation']['formula'] == '100 * SUM(Call_Setup_Time > 15) / COUNT(Call_Status)'
    assert metrics['K3']['contexts']['Drive - City']['thresholds'] == base_metrics['K3']['contexts']['Drive - City']['thresholds']
    # The 2025/26 drive test points (City 65 %, Roads 35 %): classic calls 252, WhatsApp calls 84, Multi RAB 14.
    city = lambda code: round(metrics[code]['contexts']['Drive - City']['max_points'], 4)
    road = lambda code: round(metrics[code]['contexts']['Drive - Connecting Roads']['max_points'], 4)
    assert [city(f'K{n}') for n in range(1, 12)] == [92.82, 10.92, 5.46, 27.3, 9.1, 18.2, 36.4, 9.1, 3.0333, 6.0667, 9.1]
    assert [road(f'K{n}') for n in range(1, 12)] == [49.98, 5.88, 2.94, 14.7, 4.9, 9.8, 19.6, 4.9, 1.6333, 3.2667, 4.9]
    for environment, total in (('Drive - City', 650), ('Drive - Connecting Roads', 350)):
        assert round(sum(m['contexts'][environment]['max_points'] for m in metrics.values()), 6) == total
    # Data, thresholds and Most Reliable points are those of NetCheck 2026 (weight_share is derived from the points).
    plain = lambda metric: {**metric, 'contexts': {name: {key: value for key, value in context.items() if key != 'weight_share'}
                                                   for name, context in metric['contexts'].items()}}
    for code in metrics:
        if int(code[1:]) > 11:
            assert plain(metrics[code]) == plain(base_metrics[code])
        for environment in ('Drive - City', 'Drive - Connecting Roads'):
            assert metrics[code]['contexts'][environment].get('most_reliable_points') == base_metrics[code]['contexts'][environment].get('most_reliable_points')
    # Each shipped methodology applies to its campaigns, without overlaps.
    assert [old['campaigns'], base['campaigns'], q3['campaigns']] == [
        {'from': '', 'to': '2026-Q1'}, {'from': '2026-Q2', 'to': '2026-Q2'}, {'from': '2026-Q3', 'to': ''}]
    profiles = validate_scoring_profiles({'active_profile_id': base['id'], 'profiles': [base, old, q3]})
    assert [methodology_for(profiles, campaign)['id'] for campaign in ('UK_BM_Q2_2025', 'UK_Q1_2026', 'UK_Q2_2026', 'UK_Q3_NSA_2026')] == [
        'netcheck-2025', 'netcheck-2025', 'netcheck-2026', 'netcheck-2026-q3']


def test_netcheck_2025_reaches_a_workspace_with_overlapping_campaigns_without_them(client):
    import src.DriveTestAnalyzer as app_module

    repository = app_module.repository
    profiles = repository.get_scoring_profiles()
    # A new workspace keeps NetCheck 2026 as its active methodology.
    assert profiles['active_profile_id'] == 'netcheck-2026'
    assert 'netcheck-2025' in [profile['id'] for profile in profiles['profiles']]
    # A workspace whose NetCheck 2026 applies up to 2026-Q2, set up before NetCheck 2025 was shipped.
    kept = [{**profile, 'campaigns': {'from': '', 'to': '2026-Q2'}} if profile['id'] == 'netcheck-2026' else profile
            for profile in profiles['profiles'] if profile['id'] != 'netcheck-2025']
    repository.replace_scoring_profiles({**profiles, 'profiles': kept})
    repository.set_workspace_state(starter_content.METHODOLOGIES_STATE_KEY, json.dumps(['netcheck-2026', 'netcheck-2026-q3']))
    assert starter_content.seed_starter_content(repository) == {'methodologies': 1}
    added = next(profile for profile in repository.get_scoring_profiles()['profiles'] if profile['id'] == 'netcheck-2025')
    assert not added.get('campaigns')


def test_a_new_workspace_starts_with_the_favourites_of_the_uk_workspace(client):
    import src.DriveTestAnalyzer as app_module
    from src.modules.reporting import bundle_report_templates
    from src.modules.scoring import saved_scorings

    repository = app_module.repository

    def shipped(folder):
        return [json.loads(path.read_text(encoding='utf-8')) for path in sorted((ASSETS / folder).glob('*.json'))]

    assert _seed_favourites(repository) == (len(shipped('scoring-favourite-scorings')),
                                            len(shipped('bundle-report-template-favourites')))

    # The favourite Bundle Report Templates, with the shipped Designs of their NR Mode checked as they were.
    favourites = {item['name']: item['definition'] for item in bundle_report_templates.list_favourites(repository)}
    assert {item['name'] for item in shipped('bundle-report-template-favourites')} <= set(favourites)
    # For the whole country and every operator (the Operator Maps leave out the SA tests of Three).
    assert all(not any(definition['filters'][key] for key in ('operators', 'regions', 'clusters', 'cities'))
               for definition in favourites.values())
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    for name, nr_mode in (('SCO+NI+NQ+PPT+CDR (@Latest 2 campaigns) · NSA · Nationwide', 'NSA'),
                          ('SCO+NI+NQ+PPT+CDR (@Latest 2 campaigns) · SA · Nationwide', 'SA')):
        items = next(section for section in favourites[name]['sections'] if section['key'] == 'designs')['items']
        checked = [designs[item['key']] for item in items if item['enabled']]
        assert checked and all(design['nr_mode'] == nr_mode for design in checked)
        assert f'{nr_mode} - NetCheck CDR Report (Main Cities)' in [design['name'] for design in checked]
    # The Favourite Scorings, in their order, wait for the CDRs of their Campaign choice.
    filters = [item for item in saved_scorings.list_saved_scorings(repository) if item['pinned']]
    assert [item['name'] for item in filters] == [item['name'] for item in sorted(
        shipped('scoring-favourite-scorings'), key=lambda item: item['position'])]
    assert all(item['dataset_ids'] == [] and item['area_summary']['main_cities'] for item in filters)
    assert filters[0]['missing_cdrs'] == ['Latest campaign CDRs']
    for item in shipped('scoring-favourite-scorings'):
        assert 'cdrs' not in item and item['context_filters']['Campaign'][0].startswith('@')
        assert not any(values for key, values in item['context_filters'].items() if key != 'Campaign')


def test_the_starter_reports_start_without_a_schedule(client):
    import src.DriveTestAnalyzer as app_module
    from src.modules.reporting import bundle_report_templates, report_tasks

    repository = app_module.repository
    _seed_favourites(repository)
    assert bundle_report_templates.list_favourites(repository)
    assert report_tasks.report_tasks_by_favourite(repository) == {}


def test_the_nsa_and_sa_example_reaches_an_existing_workspace_once(client):
    import src.DriveTestAnalyzer as app_module

    repository = app_module.repository
    # A workspace set up before the example was shipped.
    repository.delete_report_template(FDFS)
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    repository.set_workspace_state(starter_content.DESIGNS_STATE_KEY, json.dumps(
        {key: item for key, item in designs.items() if item['template'] != FDFS}))
    repository.set_workspace_state(starter_content.LATER_EXAMPLES_STATE_KEY, '[]')
    assert starter_content.seed_starter_content(repository) == {'examples': 2}
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    example = next(item for item in designs.values() if item['template'] == FDFS)
    assert example['nr_mode'] == 'NSA+SA' and example['sa_campaigns'] == ['@latest-campaign']
    assert example['filters']['Campaign'] == ['@latest-3-campaigns']
    # Deleted later, it is not added again.
    repository.delete_report_template(FDFS)
    assert starter_content.seed_starter_content(repository) is None


def test_the_all_chart_types_example_draws_every_supported_chart_type_and_reaches_an_existing_workspace_once(client):
    import src.DriveTestAnalyzer as app_module
    from src.modules.cdr_analysis.cdr_reporting import CHART_TYPES, parse_catalog_csv

    name = 'DT Analyzer - All Supported Chart Types'
    entries = [entry for entry in parse_catalog_csv((ASSETS / 'ppt-templates' / f'{name}.csv').read_text(encoding='utf-8'))
               if entry.source_kind]
    assert {entry.chart_type.casefold() for entry in entries} == set(CHART_TYPES)
    # At most two columns a slide: wider frames would stretch the charts.
    assert all(re.search(r'\+ [12] columns', entry.layout) for entry in entries)
    repository = app_module.repository
    # A workspace set up before the example was shipped.
    repository.delete_report_template(name)
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    repository.set_workspace_state(starter_content.DESIGNS_STATE_KEY, json.dumps(
        {key: item for key, item in designs.items() if item['template'] != name}))
    repository.set_workspace_state(starter_content.LATER_EXAMPLES_STATE_KEY, json.dumps([FDFS]))
    assert starter_content.seed_starter_content(repository) == {'examples': 2}
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    example = next(item for item in designs.values() if item['template'] == name)
    assert example['name'] == name and example['nr_mode'] == 'NSA+SA'
    assert example['filters']['Campaign'] == ['@latest-2-campaigns'] and example['sa_campaigns'] == ['@latest-2-campaigns']
    repository.delete_report_template(name)
    assert starter_content.seed_starter_content(repository) is None


NAME = 'DT Analyzer - All Supported Chart Types'


def _offer_the_superseded_example(repository, monkeypatch, earlier='All Chart Types', offered=('All Chart Types',),
                                  content=b'Slide,Layout\n1,Title Page\n', design_changes=None):
    """A workspace given an earlier version of the example of every chart type, as it was shipped (or changed)."""
    for name in (NAME, *starter_content.SUPERSEDED_EXAMPLES):
        repository.delete_report_template(name)
    repository.add_report_template(earlier, content, updated_by='system')
    superseded = starter_content.SUPERSEDED_EXAMPLES[earlier]
    shipped = hashlib.sha256(repository.report_template_content(earlier)).hexdigest()
    monkeypatch.setitem(starter_content.SUPERSEDED_EXAMPLES, earlier, {**superseded, 'template_sha256': shipped})
    designs = {key: item for key, item in json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY)).items()
               if item['template'] not in {NAME, *starter_content.SUPERSEDED_EXAMPLES}}
    designs['old-example'] = {**superseded['designs'][0], 'template_uid': 'uid-of-before', **(design_changes or {})}
    repository.set_workspace_state(starter_content.DESIGNS_STATE_KEY, json.dumps(designs))
    repository.set_workspace_state(starter_content.LATER_EXAMPLES_STATE_KEY, json.dumps([*offered, FDFS]))


@pytest.mark.parametrize('earlier, offered', [
    ('All Chart Types', ('All Chart Types',)),
    # Replaced once already (All Chart Types became DT Analyzer - All Chart Types in place): its name is gone, not deleted.
    ('DT Analyzer - All Chart Types', ('All Chart Types', 'DT Analyzer - All Chart Types')),
])
def test_a_superseded_example_of_every_chart_type_is_replaced_in_place_when_it_is_as_it_was_shipped(client, monkeypatch, earlier, offered):
    import src.DriveTestAnalyzer as app_module

    repository = app_module.repository
    _offer_the_superseded_example(repository, monkeypatch, earlier, offered)
    uid = repository.report_template_uids()[earlier]
    assert starter_content.seed_starter_content(repository) == {'examples_replaced': 1}
    # The same template and Design, renamed, with the content shipped now.
    assert repository.report_template_uids().get(NAME) == uid and earlier not in repository.report_template_uids()
    assert repository.report_template_content(NAME).count(b'\n') > 30
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    assert designs['old-example']['name'] == NAME and designs['old-example']['nr_mode'] == 'NSA+SA'
    assert designs['old-example']['template_uid'] == 'uid-of-before'
    assert [item['name'] for item in designs.values() if item['template'] == NAME] == [NAME]
    with repository.connection() as connection:
        logged = connection.execute("SELECT details FROM audit_logs WHERE action = 'starter_examples_replaced'").fetchall()
    assert json.loads(logged[-1]['details'])[0] == {'template': earlier, 'replaced_by': NAME, 'designs': [
        starter_content.SUPERSEDED_EXAMPLES[earlier]['designs'][0]['name']], 'designs_replaced_by': [NAME]}
    assert starter_content.seed_starter_content(repository) is None


def test_a_changed_example_of_every_chart_type_stays_beside_the_new_one_and_a_deleted_one_is_not_given_again(client, monkeypatch):
    import src.DriveTestAnalyzer as app_module

    repository = app_module.repository
    _offer_the_superseded_example(repository, monkeypatch, design_changes={'filters': {'Campaign': ['@latest-campaign']}})
    assert starter_content.seed_starter_content(repository) == {'examples': 2}
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    assert designs['old-example']['name'] == 'NSA - All Chart Types'
    assert {'All Chart Types', NAME} <= set(repository.report_template_uids())
    _offer_the_superseded_example(repository, monkeypatch, 'DT Analyzer - All Chart Types', ('All Chart Types', 'DT Analyzer - All Chart Types'))
    repository.delete_report_template('DT Analyzer - All Chart Types')
    assert starter_content.seed_starter_content(repository) is None
    assert NAME not in repository.report_template_uids()


def test_the_earlier_nsa_and_sa_example_is_replaced_in_place_when_it_is_as_it_was_shipped(client, monkeypatch):
    import src.DriveTestAnalyzer as app_module

    repository = app_module.repository
    earlier = 'FDFS DL (NSA & SA)'
    repository.delete_report_template(FDFS)
    repository.add_report_template(earlier, b'Slide,Layout\n1,Title Page\n', updated_by='system')
    superseded = starter_content.SUPERSEDED_EXAMPLES[earlier]
    shipped = hashlib.sha256(repository.report_template_content(earlier)).hexdigest()
    monkeypatch.setitem(starter_content.SUPERSEDED_EXAMPLES, earlier, {**superseded, 'template_sha256': shipped})
    designs = {key: item for key, item in json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY)).items()
               if item['template'] != FDFS}
    designs['old-example'] = {**superseded['designs'][0], 'template_uid': 'uid-of-before'}
    repository.set_workspace_state(starter_content.DESIGNS_STATE_KEY, json.dumps(designs))
    repository.set_workspace_state(starter_content.LATER_EXAMPLES_STATE_KEY, json.dumps([earlier, NAME]))
    assert starter_content.seed_starter_content(repository) == {'examples_replaced': 1}
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    assert {key: designs['old-example'][key] for key in ('name', 'template', 'nr_mode', 'sa_campaigns', 'template_uid')} == {
        'name': FDFS, 'template': FDFS, 'nr_mode': 'NSA+SA', 'sa_campaigns': ['@latest-campaign'], 'template_uid': 'uid-of-before'}
    assert earlier not in repository.report_template_uids()
    assert starter_content.seed_starter_content(repository) is None


def test_auto_calculated_fields_shipped_later_reach_an_existing_workspace_once(client):
    # Ticket #202: the fields of the Quarterly BNP Report templates reach a workspace set up before them once; one
    # deleted afterwards is not given again.
    import src.DriveTestAnalyzer as app_module

    repository = app_module.repository
    shipped = json.loads((ASSETS / 'autocalculated-fields' / 'default-autocalculated-fields.json').read_text(encoding='utf-8'))
    before = [item for item in shipped if item['name'] in starter_content.FIELDS_SHIPPED_BEFORE]
    repository.replace_calculated_dimensions(before)
    repository.set_workspace_state('calculated_dimensions_initialized', '1')
    repository.set_workspace_state(starter_content.FIELDS_STATE_KEY, '')
    assert starter_content._seed_later_fields(repository) == len(shipped) - len(before)
    names = [item['name'] for item in repository.list_calculated_dimensions()]
    assert {'LTE_PCell_Band', 'NR_PCell_Band', 'NR_Call_Band', 'LTE_Carriers', 'NR_Carriers'} <= set(names)
    repository.replace_calculated_dimensions([item for item in repository.list_calculated_dimensions() if item['name'] != 'NR_Carriers'])
    assert starter_content._seed_later_fields(repository) == 0
    assert 'NR_Carriers' not in [item['name'] for item in repository.list_calculated_dimensions()]


def test_the_quarterly_bnp_report_templates_use_only_fields_of_the_cdrs_or_shipped_fields():
    from src.modules.cdr_analysis.cdr_reporting import parse_catalog_csv

    shipped = {item['name'] for item in json.loads((ASSETS / 'autocalculated-fields' / 'default-autocalculated-fields.json').read_text(encoding='utf-8'))}
    for name in ('Quarterly BNP Report - City', 'Quarterly BNP Report - Vendor Split', 'Quarterly BNP Report - SA vs NSA'):
        assert name in starter_content.LATER_EXAMPLES
        entries = parse_catalog_csv((ASSETS / 'ppt-templates' / f'{name}.csv').read_bytes())
        # NSA and SA are split by NR Mode, never by campaign names that later campaigns would not match.
        assert not any('Campaign IN' in entry.filters or 'Campaign =' in entry.filters for entry in entries)
        design = next(json.loads(path.read_text(encoding='utf-8')) for path in (ASSETS / 'ppt-designs').glob('*.json')
                      if json.loads(path.read_text(encoding='utf-8'))['template'] == name)
        assert design['name'] == name
        used = {entry.kpi for entry in entries if entry.kpi in {'LTE_PCell_Band', 'NR_PCell_Band', 'NR_Call_Band', 'LTE_Carriers', 'NR_Carriers'}}
        assert used <= shipped


def test_one_e2e_design_per_workspace_with_optional_enrichment(client):
    import src.DriveTestAnalyzer as core
    from src.modules.cdr_analysis.cdr_reporting import parse_catalog_csv
    from src.modules.ppt_designer.design_slides import slides_from_entries, resolve_slides, entries_from_slides

    name = 'E2E - NetCheck BMP Report'
    repository = core.repository
    designs = json.loads(repository.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    [definition] = [d for d in designs.values() if d['template'] == name]
    entries = parse_catalog_csv(repository.report_template_content(name))
    assert any(e.kpi.startswith('ETNA_') for e in entries)
    assert any(e.rows_split == 'Operator' and e.columns_split == 'TMA_PCG_ME' for e in entries)
    resolved, _ = resolve_slides(slides_from_entries(entries), definition['slide_overrides'])
    visible = entries_from_slides(resolved)
    assert all(not e.kpi.startswith(('ETNA_', 'TMA_')) for e in visible)
    assert {'Campaign', 'NR Mode', 'Vendor', 'RAT'} <= {e.columns_split for e in visible}
    assert starter_content.seed_starter_content(repository) is None


def test_e2e_bmp_rename_keeps_template_design_and_bundle_ids(client):
    import src.DriveTestAnalyzer as app_module
    from src.modules.reporting import bundle_report_templates as bundles

    repo = app_module.repository
    old = 'NetCheck E2E Quarterly'
    template = 'E2E - NetCheck BMP Report'
    name = template
    uid = next(row['uid'] for row in repo.list_report_templates() if row['name'] == template)
    repo.rename_report_template(template, old)
    designs = json.loads(repo.get_workspace_state(starter_content.DESIGNS_STATE_KEY))
    key = next(k for k, item in designs.items() if item['name'] == name)
    designs[key].update(name=old, template=old)
    repo.set_workspace_state(starter_content.DESIGNS_STATE_KEY, json.dumps(designs))
    repo.set_workspace_state(starter_content.LATER_EXAMPLES_STATE_KEY, json.dumps(
        [old if x == template else x for x in starter_content.LATER_EXAMPLES]))
    report = bundles.save_favourite(repo, None, old + ' · Main Cities', {
        'title': old, 'sections': [{'key': 'designs', 'items': [{'key': key, 'label': old}],
                                   'options': {'quarterly': 'combined'}}]}, 'system')
    starter_content.seed_starter_content(repo)
    assert next(row['uid'] for row in repo.list_report_templates() if row['name'] == template) == uid
    assert bundles.workspace_designs(repo)[key] == (name, 'NSA+SA')
    current = bundles.get_favourite(repo, report['id'])
    assert current['name'] == 'E2E NetCheck BMP Report · Main Cities'
    item = next(s for s in current['definition']['sections'] if s['key'] == 'designs')['items'][0]
    assert item['key'] == key and item['label'] == name
    assert starter_content.seed_starter_content(repo) is None
