import json
import time
import zipfile
from collections import Counter
from io import BytesIO
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

import src.DriveTestAnalyzer as core
from src.modules.core import code_signature
from src.modules.reporting import bundle_report_templates, pptx_compose
from src.modules.network_insights import network_insights_export as ni
from src.modules.nq import non_qualified_calls_export as nq_export
from src.modules.reporting import report_tasks
from src.modules.cdr_analysis.cdr_reporting import _remove_all_slides
from src.modules.reporting.pptx_to_docx import PackItem, pack_pages, packed_component_document
from src.modules.scoring.scoring_reports import normalize_report_configuration

TEMPLATE = Path(__file__).resolve().parents[2] / 'assets' / 'powerpoint-templates' / 'Template_VodafoneThree.pptx'
PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00'
       b'\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82')


def login(client, username='super', password='super123'):
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303


def _generated(client, definition, name='Report', refresh=False):
    """A report saved (again) with ``definition`` and generated from the page: its run, once it ends, and what its preview
    shows."""
    existing = next((item['id'] for item in bundle_report_templates.list_favourites(core.repository) if item['name'] == name), None)
    favourite = bundle_report_templates.save_favourite(core.repository, existing, name, definition, 'super')
    response = client.post(f"/api/reporting/bundle-report-template/favourites/{favourite['id']}/generate", json={'refresh': refresh})
    assert response.status_code == 200, response.text
    run_id = response.json()['run_id']
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        opened = client.get(f'/api/reporting/runs/{run_id}/report').json()
        if opened['run']['status'] not in report_tasks.RUN_ACTIVE_STATUSES:
            return run_id, opened
        time.sleep(0.1)
    raise AssertionError('The report was not generated.')


def _deck(build) -> bytes:
    presentation = Presentation(TEMPLATE)
    _remove_all_slides(presentation)
    build(presentation)
    output = BytesIO()
    presentation.save(output)
    return output.getvalue()


def _table_pages(presentation, title='Serving Cells · By serving band', rows=30, panel='serving'):
    start = len(presentation.slides)
    ni._table_slides(presentation, title, ['Group', 'Band', 'Samples'], [[f'Op{index}', f'B{index}', '1,000'] for index in range(rows)], 'Scope')
    ni._tag_report_slides(presentation, start, panel)


def _small_table(presentation, title, panel):
    start = len(presentation.slides)
    slide = ni._slide(presentation, title, 'Scope')
    left, top, _width, _height = ni._content_frame(slide)
    ni._add_table(slide, ['Network', 'Sites'], [['EE', '10'], ['VF', '12']], left, top, 5)
    ni._tag_report_slides(presentation, start, panel)


def _unique_parts(content: bytes) -> bool:
    names = zipfile.ZipFile(BytesIO(content)).namelist()
    return not [name for name, count in Counter(names).items() if count > 1]


def test_definitions_keep_the_order_and_options_of_every_section():
    defaults = bundle_report_templates.normalize_definition({})
    assert [section['key'] for section in defaults['sections']] == list(bundle_report_templates.SECTION_KEYS)
    assert defaults['filters'] == {'nr_mode': 'NSA', 'operators': [], 'operator_vendors': [], 'vendor_operators': [], 'vendors': [],
                                   'regions': [], 'clusters': [], 'cities': [], 'main_cities': False}
    # Each section has its own Campaigns; Network Insights one campaign, Latest campaign by default.
    assert all(section['options']['campaigns'] == (['@latest-campaign'] if section['key'] == 'network_insights' else [])
               and 'nr_mode' not in section['options'] for section in defaults['sections'])
    # A Network Insights section saved with several campaigns keeps the newest one; with Latest 2 campaigns or All
    # available campaigns, Latest campaign.
    for saved, kept in ((['2026-Q1', '2026-Q3', '2026-Q2'], ['2026-Q3']), (['@latest-2-campaigns'], ['@latest-campaign']),
                        (['@all-campaigns'], ['@latest-campaign']), (['@previous-campaign'], ['@previous-campaign'])):
        section = bundle_report_templates.normalize_definition({'sections': [{'key': 'network_insights', 'options': {'campaigns': saved}}]})
        assert section['sections'][0]['options']['campaigns'] == kept
    scoring = next(section for section in defaults['sections'] if section['key'] == 'scoring')
    assert [item['key'] for item in scoring['items']] == ['summary', 'charts', 'tables', 'geographical_areas', 'trends', 'gap', 'points',
                                                         'nns', 'core_nodes', 'node_impact', 'impact']
    assert all(all(item['components'].values()) for item in scoring['items'])
    assert scoring['options']['scorings'] == ['best_network'] and scoring['options']['environments'] == ['all']
    # Saved order first, then what the report did not have yet; unknown keys are dropped. A report saved when the
    # Campaigns were a common filter gives them to the sections without their own.
    definition = bundle_report_templates.normalize_definition({
        'title': '  Monthly  ', 'filters': {'nr_mode': 'sa', 'campaigns': ['@latest-campaign', ''], 'operators': ['EE', 'EE']},
        'sections': [
            {'key': 'network_insights', 'enabled': True, 'items': [
                {'key': 'spectrum', 'enabled': True, 'components': {'licensed': False}}, {'key': 'unknown'}],
             'options': {'technology': 'nr', 'group': ['vendor', 'nonsense'], 'overshoot_km': 500, 'campaigns': ['2026-Q2']}},
            {'key': 'designs', 'enabled': False, 'items': [{'key': 'd1', 'label': 'Weekly'}, {'key': 'd1'}]},
            {'key': 'bogus'},
        ]})
    assert definition['title'] == 'Monthly'
    assert definition['filters']['nr_mode'] == 'SA' and definition['filters']['operators'] == ['EE']
    assert 'campaigns' not in definition['filters']
    campaigns = {section['key']: section['options']['campaigns'] for section in definition['sections']}
    assert campaigns == {'network_insights': ['2026-Q2'], 'designs': ['@latest-campaign'], 'scoring': ['@latest-campaign'],
                         'non_qualified_calls': ['@latest-campaign'], 'dataset_analysis': ['@latest-campaign']}
    # A report saved when the NR Mode was an option of each section takes that of the first one.
    assert bundle_report_templates.normalize_definition({'sections': [{'key': 'scoring', 'options': {'nr_mode': 'SA'}}]})['filters']['nr_mode'] == 'SA'
    assert [section['key'] for section in definition['sections']] == ['network_insights', 'designs', 'scoring', 'non_qualified_calls',
                                                                      'dataset_analysis']
    network = definition['sections'][0]
    assert network['items'][0]['key'] == 'spectrum' and network['items'][0]['components']['licensed'] is False
    assert network['items'][0]['components']['observed'] is True
    assert len(network['items']) == len(ni.REPORT_PANELS)
    assert network['options']['technology'] == 'nr' and network['options']['group'] == ['vendor']
    assert network['options']['overshoot_km'] == 100
    assert definition['sections'][1]['items'] == [{'key': 'd1', 'label': 'Weekly', 'enabled': True, 'nr_mode': '', 'areas': []}]
    chosen = [section['key'] for section in bundle_report_templates.enabled_sections(definition)]
    # Designs is unchecked; Scoring, Network Insights and Non-Qualified Calls have checked sub-modules; CDR Analysis,
    # added after the report was saved, is unchecked.
    assert chosen == ['network_insights', 'scoring', 'non_qualified_calls']


def test_the_cdr_analysis_section_chooses_cdr_types_parts_metrics_and_comparisons():
    defaults = bundle_report_templates.normalize_definition({})
    cdr = next(section for section in defaults['sections'] if section['key'] == 'dataset_analysis')
    # A new report includes it, last: each CDR type with every part of its analysis, every metric, Global Comparison Auto.
    assert defaults['sections'][-1] is cdr and cdr['enabled']
    assert [item['key'] for item in cdr['items']] == ['data', 'voice', 'speech', 'route']
    assert all(item['components'] == {'summary': True, 'cards': True, 'visuals': True, 'table': True} for item in cdr['items'][:3])
    # (The Route Comparison of its campaigns, unchecked unless asked for.)
    assert cdr['items'][3] == {'key': 'route', 'enabled': False, 'components': {'routes': True}, 'areas': []}
    assert cdr['options'] == {'campaigns': [], 'metrics': {}, 'aggregation': 'all', 'cdf_grouping': 'operator'}
    saved = bundle_report_templates.normalize_definition({'sections': [{'key': 'dataset_analysis', 'items': [
        {'key': 'voice', 'components': {'cards': False}}, {'key': 'data', 'enabled': False}],
        'options': {'metrics': {'voice': ['MOS', 'MOS', ''], 'unknown': ['x']}, 'aggregation': 'vendor', 'cdf_grouping': 'bogus'}}]})
    cdr = saved['sections'][0]
    assert cdr['enabled'] and [item['key'] for item in cdr['items']] == ['voice', 'data', 'speech', 'route']
    assert cdr['items'][0]['components']['cards'] is False and not cdr['items'][1]['enabled']
    assert cdr['options'] == {'campaigns': [], 'metrics': {'voice': ['MOS']}, 'aggregation': 'vendor', 'cdf_grouping': 'operator'}
    [chosen] = [section for section in bundle_report_templates.enabled_sections(saved) if section['key'] == 'dataset_analysis']
    assert bundle_report_templates.section_lines(chosen) == [
        'Campaigns: All campaigns', 'Global comparison: Vendor · Global CDF comparison: Operator',
        'Metrics · CDR Voice: MOS · CDR Speech: All']
    catalogue = bundle_report_templates.catalogue_payload([])['sections'][-1]
    assert catalogue['key'] == 'dataset_analysis' and catalogue['feature'] == 'datasets-analysis'
    assert [component['title'] for component in catalogue['items'][0]['components']] == [
        'CDR Summary', 'Selected Metric Cards', 'Visual Analytics of each metric', 'Processed Metrics']


def test_the_cdr_analysis_section_analyses_the_cdrs_of_each_chosen_type(client, monkeypatch):
    login(client)
    content = b"market,period,operator,score\nES,2026-Q1,EE,91\nES,2026-Q1,O2,87\nES,2026-Q1,EE,85\n"
    client.post('/datasets-analysis/upload', data={'dataset_kinds': 'data'},
                files={'dataset_files': ('cdr_data.csv', BytesIO(content), 'text/csv')}, follow_redirects=False)
    dataset_id = max(int(row['id']) for row in core.repository.list_datasets())
    chosen, analysed = [], []

    def cdrs(generator, section):
        chosen.append((generator.filters['nr_mode'], section['options']['campaigns'], [item['key'] for item in section['items']]))
        return {'data': [dataset_id], 'voice': []}

    original = core.build_dataset_summary_reports
    monkeypatch.setattr(bundle_report_templates.SectionGenerator, 'cdr_analysis_cdrs', cdrs)
    monkeypatch.setattr(core, 'build_dataset_summary_reports',
                        lambda ids, username, **options: analysed.append((ids, options)) or original(ids, username, **options))
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.document_pdf', lambda content, suffix: None)
    definition = bundle_report_templates.normalize_definition({'filters': {'nr_mode': 'SA', 'operators': ['EE']}})
    for section in definition['sections']:
        section['enabled'] = section['key'] == 'dataset_analysis'
    cdr = next(section for section in definition['sections'] if section['key'] == 'dataset_analysis')
    cdr['options'].update(campaigns=['@latest-campaign'], metrics={'data': ['score']}, aggregation='operator')
    for item in cdr['items']:
        item['enabled'] = item['key'] not in {'speech', 'route'}
        item['components'] = {key: key in {'summary', 'visuals'} for key in item['components']}
    _run_id, opened = _generated(client, definition, 'CDRs')
    assert opened['run']['status'] == 'completed', opened
    outline = opened['report']['outline']
    # The CDRs of the NR Mode of the report and the Campaigns of the section, of the checked CDR types (Voice has none),
    # analysed with the common filters and the options of the section.
    assert chosen[-1] == ('SA', ['@latest-campaign'], ['data', 'voice'])
    assert analysed == [([dataset_id], {'filters': {'operator': ['EE']}, 'metrics': {'data': ['score']}, 'aggregation': 'operator',
                                        'cdf_grouping': 'operator'})]
    titles = [item['title'] for item in outline]
    # The cover of each CDR is named after it, and only the checked parts of its analysis follow it.
    assert titles[1] == 'cdr_data'
    assert 'CDR Summary' in titles and 'Visual Analytics · score' in titles
    assert 'Selected Metric Cards' not in titles and 'Processed Metrics' not in titles
    assert {item['section'] for item in outline[1:-1]} == {'dataset_analysis'}


def test_the_cdr_analysis_section_has_the_route_comparison_of_its_campaigns(client, monkeypatch):
    import pandas as pd

    from src.modules.scoring import scoring_route_comparison
    login(client)
    step = 250 / 111_320
    first = pd.DataFrame([{'operator': 'VF', 'latitude': 53.0 + index * step, 'longitude': -1.5, 'city': 'Leeds', 'region': 'North'}
                          for index in range(12)])
    second = first.iloc[:6]
    route = {**scoring_route_comparison.compare_positions(first, second, 250), 'campaigns': {'a': {'label': '26-Q3'}, 'b': {'label': '26-Q4'}},
             'selection': {'nr_mode': 'NSA', 'service': 'all'}}
    route['operators'][0].update(label='VF', focus=True)
    asked = []
    monkeypatch.setattr(bundle_report_templates.SectionGenerator, 'route_prepared',
                        lambda generator, section: asked.append(section['options']['campaigns']) or {'key': 'f' * 64})
    monkeypatch.setattr(scoring_route_comparison, 'read_route', lambda repository, key: route)
    monkeypatch.setattr(scoring_route_comparison, 'render_route_map', lambda cells, cell_metres, width=0, **_drawn: _png())
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.document_pdf', lambda content, suffix: None)
    definition = bundle_report_templates.normalize_definition({})
    for section in definition['sections']:
        section['enabled'] = section['key'] == 'dataset_analysis'
    cdr = next(section for section in definition['sections'] if section['key'] == 'dataset_analysis')
    cdr['options']['campaigns'] = ['@latest-2-campaigns']
    for item in cdr['items']:
        item['enabled'] = item['key'] == 'route'
    _run_id, opened = _generated(client, definition, 'Routes')
    assert opened['run']['status'] == 'completed', opened
    assert asked and asked[-1] == ['@latest-2-campaigns']
    titles = [item['title'] for item in opened['report']['outline']]
    assert any(title.startswith('Route Comparison — VF') for title in titles), titles


def _png():
    from io import BytesIO

    from PIL import Image
    output = BytesIO()
    Image.new('RGB', (40, 30), '#ffffff').save(output, format='PNG')
    return output.getvalue()


def test_reports_saved_before_the_scoring_trends_keep_their_trend_after_the_locations():
    definition = bundle_report_templates.normalize_definition({'sections': [{'key': 'scoring', 'items': [
        {'key': 'locations', 'components': {}}, {'key': 'charts', 'components': {'trend': False}}],
        'options': {'area_summary': {'enabled': True, 'campaigns': ['@all-campaigns', '2026-Q1']}}}]})
    scoring = next(section for section in definition['sections'] if section['key'] == 'scoring')
    keys = [item['key'] for item in scoring['items']]
    assert keys[:3] == ['geographical_areas', 'trends', 'charts']
    trends = next(item for item in scoring['items'] if item['key'] == 'trends')
    assert trends['components'] == {'trend': False, 'areas': True}
    # The campaigns of the Scoring Trends: an automatic choice stands alone.
    assert scoring['options']['area_summary']['campaigns'] == ['@all-campaigns']
    lines = bundle_report_templates._option_lines(scoring, None, None)
    assert lines[-1] == 'Scoring Trends: All available campaigns · Country Areas: each Region and London · time split Campaign'


def test_section_lines_and_filters_describe_the_report():
    definition = bundle_report_templates.normalize_definition({'subtitle': ' Q3 benchmark ', 'filters': {'regions': ['North'], 'main_cities': True}})
    assert definition['subtitle'] == 'Q3 benchmark'
    assert bundle_report_templates.filter_lines(definition) == ['NR Mode: NSA', 'Regions: North · Main Cities']
    # The covers name every common filter, All when it has no value.
    assert bundle_report_templates.common_filter_items(definition) == [
        'NR Mode: NSA', 'Operators: All', 'Operator_Vendor: All', 'Vendor_Operator: All', 'Vendors: All', 'Regions: North',
        'Clusters: All', 'Cities: Main Cities']
    scoring = next(section for section in definition['sections'] if section['key'] == 'scoring')
    scoring['options'].update(scorings=['best_network', 'most_reliable'], environments=['all', 'Cities'], campaigns=['@latest-campaign'])
    lines = bundle_report_templates.section_lines(scoring)
    assert lines[0] == 'Campaigns: Latest campaign'
    assert lines[1] == 'Best Network, Most Reliable Network · Environments: All Environments, Cities'


def test_scoring_scenarios_keep_their_chosen_environments():
    configuration = normalize_report_configuration({'scenarios': [{'name': 'A', 'scorings': {
        'best_network': {'enabled': True, 'environments': 'split', 'environment_names': ['All Environments', 'Cities']}}}]})
    options = configuration['scenarios'][0]['scorings']['best_network']
    assert options['environment_names'] == ['All Environments', 'Cities']
    # Configurations saved before have none.
    assert 'environment_names' not in configuration['scenarios'][0]['scorings']['most_reliable']


def test_network_insights_slides_are_named_after_their_panel_and_component():
    assert ni.report_component('Serving Cells · By serving band') == 'serving.breakdowns'
    assert ni.report_component('Serving Cells · NR cell of the NSA samples') == 'serving.nr_leg'
    assert ni.report_component('5G Availability · Sites with the most samples without NR') == 'nr_availability.sites_without_nr'
    assert ni.report_component('RF Quality · LTE') == 'rf_quality.cdfs'
    assert ni.report_component('Primary bandwidth of each test: LTE + NR') == 'spectrum.bandwidth'
    assert ni.report_component('Under 25 MHz by location (Download tests)') == 'spectrum.bandwidth_splits'
    keys = {f'{panel}.{component}' for panel, _title, components in ni.REPORT_PANELS for component, _label in components}
    assert {key for _start, key in ni._COMPONENT_TITLES if not key.startswith('selection.')} <= keys


def test_network_insights_export_keeps_only_the_chosen_components(tmp_path):
    analysis = {'serving': {'overshoot_km': 5, 'summary': [{'operator': 'EE', 'samples': 10, 'matched_share': 90, 'median_km': 1,
                                                           'p90_km': 2, 'overshoot_share': 1, 'hosted_elsewhere_share': 0}],
                            'overshooting_cells': [{'operator': 'EE', 'cell': 'C1', 'site': 'S1', 'band': 'B1', 'vendor': 'V',
                                                    'network': 'EE', 'host': 'EE', 'samples_beyond': 1, 'samples': 2,
                                                    'median_km': 1, 'max_km': 6}]},
                'sections': [{}], 'group_label': 'Operator'}
    full, chosen = tmp_path / 'full.pptx', tmp_path / 'chosen.pptx'
    ni.export_network_insights_powerpoint(full, analysis, {}, {}, lambda *_args: b'', template=TEMPLATE)
    ni.export_network_insights_powerpoint(chosen, analysis, {}, {}, lambda *_args: b'', template=TEMPLATE,
                                          components=['serving.overshooting'])
    titles = [pptx_compose.title_parts(slide)[0] for slide in Presentation(chosen).slides]
    assert 'Serving Cells · Overshooting cells' in titles
    assert 'Serving Cells · Distance and overshooting' not in titles
    assert len(Presentation(full).slides) > len(Presentation(chosen).slides)
    tags = {pptx_compose.title_parts(slide)[0]: pptx_compose.slide_tag(slide) for slide in Presentation(chosen).slides}
    assert tags['Serving Cells · Overshooting cells'] == 'serving' and tags['Analysis Selection'] == 'selection'


def test_non_qualified_calls_slides_keep_the_chosen_components(tmp_path, monkeypatch):
    image = BytesIO(PNG)
    panels = [('summary', 'executive', 'Executive Summary', image), ('root', 'netcheck', 'Root Cause Analysis', BytesIO(PNG)),
              ('root', 'analysts', 'Root Cause Analysis', BytesIO(PNG))]
    monkeypatch.setattr(nq_export, 'keyed_report_panels', lambda *_args: panels)
    destination = tmp_path / 'nq.pptx'
    nq_export.export_powerpoint(destination, ['Every call'], {}, [], {'granularity': 'week'}, {}, template=TEMPLATE,
                                components=['summary.executive', 'root.analysts'])
    slides = list(Presentation(destination).slides)
    assert [pptx_compose.slide_tag(slide) for slide in slides] == ['cover', 'summary', 'root', '']
    assert nq_export._failure_component('Voice · Technology and classification') == 'technology'
    keys = {key for _panel, _title, components in nq_export.REPORT_PANELS for key, _label in components}
    assert {'executive', 'netcheck', 'script', 'analysts', 'pipeline', 'details', 'activity'} <= keys


def test_slides_are_copied_with_their_charts_and_pictures_into_one_deck():
    def build(presentation):
        _table_pages(presentation)
        slide = ni._slide(presentation, 'Chart slide')
        data = CategoryChartData()
        data.categories = ['a', 'b']
        data.add_series('S', (1, 2))
        slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(6), Inches(4), data)
        slide.shapes.add_picture(BytesIO(PNG), Inches(8), Inches(2), Inches(1), Inches(1))
        slide.notes_slide.notes_text_frame.text = 'Speaker notes'

    source = pptx_compose.deck(_deck(build))
    composer = pptx_compose.DeckComposer(TEMPLATE)
    composer.add_layout_slide('Title Page')
    copies = [composer.add_slide(slide) for slide in source.slides]
    # Slides added by python-pptx between the copies keep their own part names.
    composer.add_layout_slide('Title Page')
    composer.add_slide(source.slides[0])
    composer.remove_slide(copies[1])
    composer.add_layout_slide('Black logo end slide')
    content = composer.save()
    assert _unique_parts(content)
    reopened = Presentation(BytesIO(content))
    chart_slide = next(slide for slide in reopened.slides if pptx_compose.title_parts(slide)[0] == 'Chart slide')
    assert any(shape.has_chart for shape in chart_slide.shapes)
    assert chart_slide.shapes[-1].shape_type == 13  # The picture.
    assert chart_slide.notes_slide.notes_text_frame.text == 'Speaker notes'
    assert [slide.slide_layout.name for slide in reopened.slides][0] == 'Title Page'


def test_a_table_spread_over_several_slides_becomes_one_table_on_one_slide():
    source = pptx_compose.deck(_deck(_table_pages))
    assert len(source.slides) == 3 and all(pptx_compose.is_continued(slide) for slide in source.slides)
    composer = pptx_compose.DeckComposer(TEMPLATE)
    pages = [composer.add_slide(slide) for slide in source.slides]
    assert pptx_compose.join_table_pages(composer, pages)
    assert len(composer.presentation.slides) == 1
    table = next(shape for shape in pptx_compose.content_shapes(pages[0]) if shape.has_table).table
    # One header and every row.
    assert len(table.rows) == 31 and table.cell(0, 0).text == 'Group' and table.cell(30, 0).text == 'Op29'
    scale = pptx_compose.merge_onto_slide(composer, pages[0], [pptx_compose.Block(pages[0], pptx_compose.content_shapes(pages[0]))],
                                          captions=False)
    assert 0.3 < scale < 1
    shape = pptx_compose.content_shapes(pages[0])[0]
    assert shape.top + shape.height <= composer.height


def test_wide_tables_join_their_parts_and_long_tables_continue_side_by_side():
    columns = ['Operator → Campaign', *[f'Location number {index}' for index in range(14)]]
    source = pptx_compose.deck(_deck(lambda presentation: ni._table_slides(
        presentation, 'Under 25 MHz', columns, [[f'VF · Q{row}', *[f'{row + index}%' for index in range(14)]] for row in range(12)], 'Scope')))
    assert len(source.slides) == 2
    composer = pptx_compose.DeckComposer(TEMPLATE)
    pages = [composer.add_slide(slide) for slide in source.slides]
    assert pptx_compose.join_table_pages(composer, pages)
    table = pptx_compose.content_shapes(pages[0])[0].table
    # The second part adds its columns (without repeating the first one) to the same rows.
    assert [table.cell(0, index).text for index in range(len(table.columns))] == columns
    assert len(table.rows) == 13 and table.cell(12, 14).text == '24%'
    frame = pptx_compose.content_frame(pages[0], composer.width, composer.height, [pptx_compose.bounds(pptx_compose.content_shapes(pages[0]))])
    assert pptx_compose.fit_table(pages[0], frame) > 0.9
    shape = pptx_compose.content_shapes(pages[0])[0]
    assert shape.left + shape.width <= frame[0] + frame[2] + 10 and shape.top + shape.height <= frame[1] + frame[3]

    source = pptx_compose.deck(_deck(lambda presentation: _table_pages(presentation, rows=70)))
    pages = [composer.add_slide(slide) for slide in source.slides]
    assert pptx_compose.join_table_pages(composer, pages)
    frame = pptx_compose.content_frame(pages[0], composer.width, composer.height, [pptx_compose.bounds(pptx_compose.content_shapes(pages[0]))])
    scale = pptx_compose.fit_table(pages[0], frame)
    tables = pptx_compose.content_shapes(pages[0])
    # The rows continue in tables beside the first one, each under the header, at a larger size than in one table.
    assert len(tables) > 1 and scale > 0.5
    assert all(shape.table.cell(0, 0).text == 'Group' for shape in tables)
    assert [shape.table.cell(row, 0).text for shape in tables for row in range(1, len(shape.table.rows))] == [f'Op{index}' for index in range(70)]
    assert all(shape.top + shape.height <= frame[1] + frame[3] and shape.left + shape.width <= frame[0] + frame[2] + 10 for shape in tables)
    assert len({shape.shape_id for shape in tables}) == len(tables)


def test_a_table_too_long_for_a_legible_font_continues_on_more_slides():
    def build(presentation):
        _table_pages(presentation, rows=400)

    section = bundle_report_templates.SectionDeck('network_insights', 'Network Insights', [], decks=[(None, _deck(build))], order=['serving'])
    component = bundle_report_templates._components(bundle_report_templates._section_entries(section))[0]
    composer = pptx_compose.DeckComposer(TEMPLATE)
    pages = bundle_report_templates._place_component(composer, component)
    assert len(pages) > 1 and len(composer.presentation.slides) == len(pages)
    titles = [pptx_compose.title_parts(page)[0] for page in pages]
    assert titles == [f'Serving Cells · By serving band · {number}/{len(pages)}' for number in range(1, len(pages) + 1)]
    # Every row once, in its order, each slide under the header and with values of a legible size.
    tables = [shape.table for page in pages for shape in pptx_compose.content_shapes(page)]
    assert all(table.cell(0, 0).text == 'Group' for table in tables)
    assert [table.cell(row, 0).text for table in tables for row in range(1, len(table.rows))] == [f'Op{index}' for index in range(400)]
    sizes = [run.font.size.pt for table in tables for row in list(table.rows)[1:] for cell in row.cells
             for paragraph in cell.text_frame.paragraphs for run in paragraph.runs if run.font.size]
    assert min(sizes) >= pptx_compose.LEGIBLE_FONT / 100
    # The slides of a table that continues are not compacted with other components.
    content, _outline, _covers = bundle_report_templates.compose_powerpoint(TEMPLATE, 'Report', '', [], [section], {})
    assert len(Presentation(BytesIO(content)).slides) == 1 + len(pages) + 1


def test_a_table_with_a_legend_keeps_it_under_the_table_when_joined_fitted_and_continued():
    from src.modules.network_insights.network_insights import RSRP_CLASSES, SINR_CLASSES

    classes = lambda definition: [{'label': label, 'colour': colour, 'share': 20.0} for label, _lower, colour in definition]
    columns = ['Operator → Campaign', 'NR band', 'Samples', 'Share of the group', 'Median SS-RSRP', 'Median SS-SINR', 'RSRP classes',
               'SINR classes']
    rows = [[f'VF · Q{index}', 'n78', '1,000', '10.0%', '-90.0 dBm', '7.0 dB', '', ''] for index in range(40)]
    bars = [(classes(RSRP_CLASSES), classes(SINR_CLASSES), '#E60000')] * len(rows)

    def build(presentation):
        start = len(presentation.slides)
        ni._bar_table_slides(presentation, 'RF Quality · NR quality per carrier', columns, rows, bars, 'Scope')
        ni._tag_report_slides(presentation, start, 'rf_quality')

    section = bundle_report_templates.SectionDeck('network_insights', 'Network Insights', [], decks=[(None, _deck(build))], order=['rf_quality'])
    component = bundle_report_templates._components(bundle_report_templates._section_entries(section))[0]
    assert len(component.slides) == 4
    composer = pptx_compose.DeckComposer(TEMPLATE)
    pages = bundle_report_templates._place_component(composer, component)
    names, flows = [], []
    for page in pages:
        shapes = pptx_compose.content_shapes(page)
        tables = [shape for shape in shapes if shape.has_table]
        legends = [shape for shape in shapes if shape.name == pptx_compose.TABLE_LEGEND]
        # One legend per slide, under its tables and inside the content area.
        assert len(legends) == 1 and legends[0].top >= max(shape.top + shape.height for shape in tables)
        assert legends[0].top + legends[0].height <= composer.height - Inches(0.3)
        flows.append(len(tables))
        names.extend(shape.table.cell(row, 0).text.replace('\u25A0', '').strip() for shape in tables for row in range(1, len(shape.table.rows)))
    # The pages are joined and fitted as a table without a legend: every row once, in its order, in tables side by side.
    assert names == [f'VF · Q{index}' for index in range(len(rows))]
    assert max(flows) > 1


def test_charts_with_a_table_too_long_to_share_their_slide_keep_its_first_rows_and_the_table_continues():
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from src.modules.network_insights.network_insights import RSRP_CLASSES, SINR_CLASSES

    classes = lambda definition: [{'label': label, 'colour': colour, 'share': 20.0} for label, _lower, colour in definition]
    section = {'rf_rows': [{'operator': f'VF · Q{index}', 'samples': 5751, 'rsrp_median': -90.4, 'rsrp_p10': -104.8, 'low_coverage_share': 2.4,
                            'sinr_median': 6.9, 'sinr_p10': -0.8, 'high_interference_share': 13.8, 'rsrp_classes': classes(RSRP_CLASSES),
                            'sinr_classes': classes(SINR_CLASSES)} for index in range(25)]}

    def build(presentation):
        start = len(presentation.slides)
        ni._visual_slides(presentation, 'RF Quality', [('', BytesIO(PNG), '', None), ('', BytesIO(PNG), '', None)],
                          ni.rf_quality_table(section), 'Scope')
        ni._tag_report_slides(presentation, start, 'rf_quality')

    deck = _deck(build)
    first_rows = len(next(shape for shape in Presentation(BytesIO(deck)).slides[0].shapes if shape.has_table).table.rows) - 1
    bundle = bundle_report_templates.SectionDeck('network_insights', 'Network Insights', [], decks=[(None, deck)], order=['rf_quality'])
    component = bundle_report_templates._components(bundle_report_templates._section_entries(bundle))[0]
    assert len(component.slides) > 1
    composer = pptx_compose.DeckComposer(TEMPLATE)
    pages = bundle_report_templates._place_component(composer, component)
    # Joined under the charts the whole would need less than 60 % of its size: the charts keep the first rows as the
    # module drew them, and the rest of the table continues on the next slides at a legible size.
    assert len(pages) > 1
    assert [pptx_compose.title_parts(page)[0] for page in pages] == [f'RF Quality · {number}/{len(pages)}' for number in range(1, len(pages) + 1)]
    assert sum(shape.shape_type == MSO_SHAPE_TYPE.PICTURE for shape in pptx_compose.content_shapes(pages[0])) == 2
    names = []
    for page in pages:
        shapes = pptx_compose.content_shapes(page)
        tables = [shape for shape in shapes if shape.has_table]
        legends = [shape for shape in shapes if shape.name == pptx_compose.TABLE_LEGEND]
        assert len(legends) == 1 and legends[0].top >= max(shape.top + shape.height for shape in tables)
        assert all(shape.top + shape.height <= composer.height - Inches(0.3) for shape in shapes)
        sizes = [run.font.size.pt for shape in tables for row in list(shape.table.rows)[1:] for cell in row.cells
                 for paragraph in cell.text_frame.paragraphs for run in paragraph.runs if run.font.size]
        assert min(sizes) >= pptx_compose.LEGIBLE_FONT / 100
        names.extend(shape.table.cell(row, 0).text for shape in tables for row in range(1, len(shape.table.rows)))
    assert names == [f'VF · Q{index}' for index in range(25)]
    assert sum(len(shape.table.rows) - 1 for shape in pptx_compose.content_shapes(pages[0]) if shape.has_table) == first_rows


def test_a_wide_table_of_few_rows_keeps_one_slide():
    places = ['London', 'Birmingham', 'Glasgow', 'Lowestoft to Rochester', 'Kingston upon Hull (Hull)', 'Plymouth to Oxford',
              'Newcastle upon Tyne', 'Bangor to Newcastle-under-Lyme', 'Blackburn to Liverpool', 'Luton to Lowestoft',
              *[f'Location number {index}' for index in range(16)]]

    def build(presentation):
        start = len(presentation.slides)
        ni._table_slides(presentation, 'Spectrum · Under 25 MHz by location (Download tests)', ['Operator → Campaign', *places],
                         [[f'{operator} · 26-Q3', *[f'{(row * 7 + index) % 50}%' for index in range(len(places))]]
                          for row, operator in enumerate(['VF', 'Three', 'BT', 'VMO2'])], 'Scope')
        ni._tag_report_slides(presentation, start, 'spectrum')

    section = bundle_report_templates.SectionDeck('network_insights', 'Network Insights', [], decks=[(None, _deck(build))], order=['spectrum'])
    component = bundle_report_templates._components(bundle_report_templates._section_entries(section))[0]
    composer = pptx_compose.DeckComposer(TEMPLATE)
    pages = bundle_report_templates._place_component(composer, component)
    # Its columns, not its rows, keep its font small: more slides would not make it larger, so its four rows stay
    # together instead of one per slide.
    assert len(pages) == 1
    tables = [shape.table for shape in pptx_compose.content_shapes(pages[0]) if shape.has_table]
    assert sum(len(table.rows) - 1 for table in tables) == 4


def test_pages_that_would_be_too_small_on_one_slide_continue_on_more_slides():
    def pages(width, *heights):
        def build(presentation):
            for number, height in enumerate(heights, start=1):
                slide = ni._slide(presentation, f'Sites · {number}/{len(heights)}', 'Scope')
                left, top, _width, _height = ni._content_frame(slide)
                slide.shapes.add_picture(BytesIO(PNG), Inches(left), Inches(top), Inches(width), Inches(height))
        return [composer.add_slide(slide) for slide in pptx_compose.deck(_deck(build)).slides]

    composer = pptx_compose.DeckComposer(TEMPLATE)
    minimum = bundle_report_templates.PAGE_MINIMUM_SCALE
    # Small pages share one slide; pages as large as the slide each keep a slide of their own, and a short last page
    # joins the one before it; pages of the same size share the slides evenly.
    assert pptx_compose.page_groups(composer, pages(5, 2, 2, 2, 2), minimum) == [[0, 1, 2, 3]]
    assert pptx_compose.page_groups(composer, pages(12, 4.5, 4.5, 4.5, 4.5), minimum) == [[0], [1], [2], [3]]
    assert pptx_compose.page_groups(composer, pages(12, 4.5, 4.5, 4.5, 0.4), minimum) == [[0], [1], [2, 3]]
    assert pptx_compose.page_groups(composer, pages(12, 2.2, 2.2, 2.2, 2.2), minimum) == [[0, 1], [2, 3]]


def test_tables_side_by_side_continue_together_on_as_few_slides_as_keep_them_legible():
    counts = {'VF': 110, 'Three': 60, 'VMO2': 14}

    def build(presentation):
        start = len(presentation.slides)
        ni._paired_table_slides(presentation, 'Network Deployment · Cluster', [
            (f'{operator} (2026-09-17)', ['Cluster', 'Sites', 'Cells'], [[f'{operator}_Cluster{index:03d}', '10', '1,000'] for index in range(rows)])
            for operator, rows in counts.items()], 'Scope')
        ni._tag_report_slides(presentation, start, 'deployment')

    section = bundle_report_templates.SectionDeck('network_insights', 'Network Insights', [], decks=[(None, _deck(build))], order=['deployment'])
    component = bundle_report_templates._components(bundle_report_templates._section_entries(section))[0]
    assert len(component.slides) == 10
    composer = pptx_compose.DeckComposer(TEMPLATE)
    pages = bundle_report_templates._place_component(composer, component)
    assert 1 < len(pages) < 10
    rows = {operator: [] for operator in counts}
    for page in pages:
        captions = {shape.text_frame.text for shape in pptx_compose.content_shapes(page) if not shape.has_table and shape.has_text_frame}
        for shape in (shape for shape in pptx_compose.content_shapes(page) if shape.has_table):
            names = [shape.table.cell(row, 0).text for row in range(1, len(shape.table.rows))]
            operator = names[0].split('_')[0]
            rows[operator].extend(names)
            assert shape.table.cell(0, 0).text == 'Cluster' and f'{operator} (2026-09-17)' in captions
        # A table that has run out of rows leaves its place empty, with its caption.
        assert len(captions) == len([shape for shape in pptx_compose.content_shapes(page) if shape.has_table])
    assert rows == {operator: [f'{operator}_Cluster{index:03d}' for index in range(count)] for operator, count in counts.items()}


def test_components_join_the_pages_of_a_chart_or_table_but_not_slides_of_the_same_title():
    def build(presentation):
        _small_table(presentation, 'RF Quality', 'rf_quality')
        _small_table(presentation, 'RF Quality · 2/2', 'rf_quality')
        _small_table(presentation, 'Position', 'rf_quality')
        _small_table(presentation, 'Position', 'rf_quality')

    section = bundle_report_templates.SectionDeck('network_insights', 'Network Insights', [], decks=[(None, _deck(build))], order=['rf_quality'])
    components = bundle_report_templates._components(bundle_report_templates._section_entries(section))
    assert [len(component.slides) for component in components] == [2, 1, 1]
    assert components[0].title == ('RF Quality', 'Scope')


def test_sections_follow_the_order_of_their_sub_modules_inside_each_block():
    def build(presentation):
        cover = presentation.slides.add_slide(next(layout for layout in presentation.slide_layouts if layout.name == 'Title Page'))
        pptx_compose.tag(cover, 'cover')
        _small_table(presentation, 'Spectrum table', 'spectrum')
        _small_table(presentation, 'Overview cards', 'overview')
        _small_table(presentation, 'Snapshot table', 'snapshot')

    section = bundle_report_templates.SectionDeck('network_insights', 'Network Insights', [], decks=[(None, _deck(build))],
                                           order=['snapshot', 'spectrum', 'overview'])
    entries = bundle_report_templates._section_entries(section)
    # The report cover of the module is left out.
    assert [entry.item for entry in entries] == ['snapshot', 'spectrum', 'overview']


def test_the_powerpoint_omits_a_single_module_cover_and_compacts_small_components():
    def build(presentation):
        _table_pages(presentation)
        _small_table(presentation, 'Network Snapshot', 'snapshot')
        _small_table(presentation, 'Network Snapshot · Inventory quality', 'snapshot')

    section = bundle_report_templates.SectionDeck('network_insights', 'Network Insights', ['Technology: LTE'], decks=[(None, _deck(build))],
                                           order=['serving', 'snapshot'], item_titles={'snapshot': 'Network Snapshot'})
    content, outline, covers = bundle_report_templates.compose_powerpoint(
        TEMPLATE, 'Monthly', 'Network benchmark', ['NR Mode: NSA', 'Operators: All'], [section], {}, 'Generated today')
    assert _unique_parts(content)
    titles = [item['title'] for item in outline]
    assert titles[:3] == ['Monthly', 'Serving Cells · By serving band', 'Network Snapshot']
    assert len(titles) == 4 and covers == [0]
    deck = Presentation(BytesIO(content))
    cover = deck.slides[0]
    # The report cover: a large title, the subtitle and every common filter; the section cover adds its options.
    cover_title = next(shape for shape in cover.placeholders if shape.placeholder_format.type in {1, 3})
    assert cover_title.text_frame.paragraphs[0].runs[0].font.size.pt == bundle_report_templates.COVER_TITLE_PT
    cover_texts = [shape.text_frame.text for shape in cover.shapes if shape.has_text_frame]
    assert 'Network benchmark' in cover_texts
    assert 'Common filters\nNR Mode: NSA · Operators: All' in cover_texts and 'Generated today' in cover_texts
    snapshot = deck.slides[2]
    texts = [shape.text_frame.text for shape in snapshot.shapes if shape.has_text_frame]
    assert any(text.startswith('Network Snapshot · Inventory quality') for text in texts)
    # A caption does not repeat the title of the slide: the subtitle of the first table is its caption then.
    assert 'Scope' in texts and not any(text.startswith('Network Snapshot\n') for text in texts)


def _item(width, height):
    return PackItem('image', image=PNG, width=width, height=height)


def test_word_pages_take_consecutive_components_of_one_section_without_splitting_them():
    items = [PackItem('heading1', 'Scoring'), _item(3.4, 4), _item(7, 2.5), _item(3.4, 4), _item(7, 5),
             PackItem('heading1', 'Network Insights'), _item(7, 14), _item(7, 2), PackItem('heading2', 'Best Network'), _item(7, 9)]
    pages = pack_pages(items, 7.37, 10.4)
    flattened = [item for rows, _scale in pages for row in rows for item in row]
    assert sorted(map(id, flattened)) == sorted(map(id, items))
    order = {id(item): position for position, item in enumerate(items)}
    page_ranges = [sorted(order[id(item)] for row in rows for item in row) for rows, _scale in pages]
    # Every page holds a run of consecutive items (reordered inside the page at most).
    assert all(numbers == list(range(numbers[0], numbers[-1] + 1)) for numbers in page_ranges)
    assert all(earlier[-1] < later[0] for earlier, later in zip(page_ranges, page_ranges[1:]))
    # A section starts a new page; a heading never ends a page.
    assert [rows[0][0].kind for rows, _scale in pages if rows[0][0].kind == 'heading1'] == ['heading1', 'heading1']
    assert all(rows[-1][0].kind == 'image' for rows, _scale in pages)
    # The two narrow components of the first page share a row (1, 3, 2): reordered inside the page, they fit at full size.
    first_rows, first_scale = pages[0]
    assert [len(row) for row in first_rows] == [1, 2, 1] and first_scale == 1
    # One taller than the page fills a page on its own, smaller.
    assert any(len(row) == 2 for rows, _scale in pages for row in rows)
    tall = next((rows, scale) for rows, scale in pages if any(item.height == 14 for row in rows for item in row))
    assert tall[1] < 1
    document = packed_component_document(items)
    assert document[:2] == b'PK'


def test_favourites_are_saved_listed_and_travel_as_their_own_element(client):
    login(client)
    options = client.get('/api/reporting/bundle-report-template/options')
    assert options.status_code == 200, options.text
    payload = options.json()
    assert payload['favourites'] == [] and payload['can_edit'] is True
    assert [section['key'] for section in payload['catalogue']['sections']] == list(bundle_report_templates.SECTION_KEYS)
    definition = payload['defaults']
    # PPT Designer and then CDR Analysis are the last sections by default.
    assert [section['key'] for section in definition['sections']][-2:] == ['designs', 'dataset_analysis']
    next(section for section in definition['sections'] if section['key'] == 'designs')['items'] = [
        {'key': 'd1', 'label': 'Weekly Design', 'enabled': True}]
    created = client.post('/api/reporting/bundle-report-template/favourites', json={'name': 'Monthly', 'definition': definition})
    assert created.status_code == 200, created.text
    favourite = created.json()['favourite']
    assert client.post('/api/reporting/bundle-report-template/favourites', json={'name': 'monthly', 'definition': definition}).status_code == 400
    renamed = client.put(f"/api/reporting/bundle-report-template/favourites/{favourite['id']}", json={'name': 'Monthly report', 'definition': definition})
    assert renamed.status_code == 200 and renamed.json()['favourite']['name'] == 'Monthly report'
    actions = [row['action'] for row in core.repository.list_logs(limit=20)]
    assert 'bundle_report_template_favourite_saved' in actions
    # The reports travel as the Reports element (not with their schedules), and are added or replaced by name.
    assert 'complete_reports' not in json.loads(report_tasks.export_tasks_document(core.repository))
    document = json.loads(bundle_report_templates.export_favourites_document(core.repository))
    assert document['format'] == bundle_report_templates.FAVOURITES_FORMAT
    assert [item['name'] for item in document['favourites']] == ['Monthly report']
    assert client.delete(f"/api/reporting/bundle-report-template/favourites/{favourite['id']}").status_code == 200
    assert bundle_report_templates.list_favourites(core.repository) == []
    assert core._restore_workspace_bundle_report_template_favourites(core.active_workspace, json.dumps(document).encode(), 'super') == 1
    restored = bundle_report_templates.list_favourites(core.repository)
    assert [item['name'] for item in restored] == ['Monthly report']
    assert next(section for section in restored[0]['definition']['sections']
                if section['key'] == 'designs')['items'][0]['label'] == 'Weekly Design'
    assert 'bundle_report_template_favourite_deleted' in [row['action'] for row in core.repository.list_logs(limit=20)]
    # Documents exported when they were called Complete Reports or Reporting Jobs Templates still import.
    for former in bundle_report_templates.LEGACY_FAVOURITES_FORMATS:
        assert bundle_report_templates.import_favourites_document(core.repository, json.dumps({**document, 'format': former}), 'super') == 1
    # The element, the workspace packages and the backups carry them.
    assert 'bundle-report-template-favourites' in core.WORKSPACE_ELEMENT_EXPORT_TARGETS
    assert core.archive_workspace_components_for_target('bundle-report-template-favourites') == ['bundle_report_template_favourites']
    assert 'bundle_report_template_favourites' in core.full_workspace_archive_components()
    output = BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        core._archive_workspace_bundle_report_template_favourites(archive, core.active_workspace, 'workspaces/Default')
    assert zipfile.ZipFile(BytesIO(output.getvalue())).namelist() == [f'workspaces/Default/{core.BRT_FAVOURITES_ARCHIVE_NAME}']
    page = client.get('/admin').text
    assert 'Report Definitions (from active workspace)' in page and 'Scoring &amp; GAP Favourite Scorings (from active workspace)' in page


def test_word_pages_do_not_repeat_the_title_of_components_that_share_it():
    def component(group, height=3.0):
        return PackItem('image', 'Biggest levers', image=PNG, width=7, height=height, group=group, untitled=PNG,
                        untitled_width=7, untitled_height=height - 0.5)

    items = [PackItem('heading1', 'Scoring'), component('levers'), component('levers'), component('other'), component('levers')]
    shown = [item for rows, _scale in pack_pages(items, 7.37, 10.4) for row in rows for item in row if item.kind == 'image']
    # On the same page, a component after one with the same title and context goes without its title.
    assert [item.height for item in shown] == [3.0, 2.5, 3.0, 3.0]
    # One that starts a page shows its title.
    pages = pack_pages([component('levers', 7), component('levers', 7)], 7.37, 10.4)
    assert [[item.height for row in rows for item in row] for rows, _scale in pages] == [[7], [7]]


def test_previews_on_linux_use_installed_fonts_instead_of_missing_ones(monkeypatch):
    from pptx import Presentation as NewPresentation
    from src.modules.reporting import pptx_to_docx

    presentation = NewPresentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    paragraph = slide.shapes.add_textbox(0, 0, 914400, 914400).text_frame.paragraphs[0]
    for text, font in (('GAP Analysis', 'Ericsson Hilda Light'), (' vs EE', 'Arial')):
        run = paragraph.add_run()
        run.text, run.font.name = text, font
    output = BytesIO()
    presentation.save(output)
    content = output.getvalue()
    # Where LibreOffice finds stand-ins itself (macOS, Windows), the document is converted as it is.
    monkeypatch.setattr(pptx_to_docx, 'installed_fonts', lambda: None)
    assert pptx_to_docx.with_installed_fonts(content) == content
    # On Linux a missing font would come out with spaced letters: an installed one stands in for it.
    monkeypatch.setattr(pptx_to_docx, 'installed_fonts', lambda: frozenset({'liberation sans', 'arial'}))
    converted = NewPresentation(BytesIO(pptx_to_docx.with_installed_fonts(content)))
    runs = converted.slides[0].shapes[0].text_frame.paragraphs[0].runs
    assert [run.font.name for run in runs] == ['Liberation Sans', 'Arial']
    # The fonts of the theme too; the references to them are kept.
    converted_zip = zipfile.ZipFile(BytesIO(pptx_to_docx.with_installed_fonts(content)))
    theme = next(converted_zip.read(name) for name in converted_zip.namelist() if name.startswith('ppt/theme/'))
    assert b'typeface="Liberation Sans"' in theme and b'typeface="Calibri"' not in theme
    # The Docker image installs LibreOffice Writer too, which renders the previews of the Word documents.
    dockerfile = (core.PROJECT_ROOT / 'docker/dockerfile').read_text(encoding='utf-8')
    assert 'libreoffice-impress-nogui' in dockerfile and 'libreoffice-writer-nogui' in dockerfile


def test_long_decks_are_converted_by_several_libreoffice_runs_at_once(monkeypatch):
    import pymupdf
    from pptx import Presentation as NewPresentation
    from src.modules.reporting import pptx_to_docx

    presentation = NewPresentation()
    for number in range(20):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, 914400, 914400).text_frame.text = f'Slide {number + 1}'
    output = BytesIO()
    presentation.save(output)
    runs = []

    def convert(soffice, content, suffix, slides):
        # Each run gets consecutive slides and a time limit that grows with them.
        deck = NewPresentation(BytesIO(content))
        texts = [slide.shapes[0].text_frame.text for slide in deck.slides]
        runs.append((texts, slides))
        with pymupdf.open() as document:
            for text in texts:
                document.new_page().insert_text((72, 72), text)
            return document.tobytes()

    monkeypatch.setattr(pptx_to_docx, '_soffice', lambda: '/usr/bin/soffice')
    monkeypatch.setattr(pptx_to_docx, '_convert_to_pdf', convert)
    monkeypatch.setattr(pptx_to_docx, 'libreoffice_workers', lambda: 3)
    pdf = pptx_to_docx.document_pdf(output.getvalue(), 'pptx')
    assert len(runs) == 3 and all(slides == len(texts) for texts, slides in runs)
    with pymupdf.open(stream=pdf, filetype='pdf') as document:
        # The PDFs of the runs are joined in the order of the deck.
        assert [document[index].get_text().strip() for index in range(document.page_count)] == [f'Slide {n + 1}' for n in range(20)]
    # More processors than runs of six slides: the runs keep six slides at least.
    runs.clear()
    monkeypatch.setattr(pptx_to_docx, 'libreoffice_workers', lambda: 8)
    pptx_to_docx.document_pdf(output.getvalue(), 'pptx')
    assert len(runs) == 3  # Twenty slides give three runs of at least six.
    # The number of runs at once can be set for the machine.
    monkeypatch.undo()
    monkeypatch.setenv('DRIVETEST_ANALYZER_LIBREOFFICE_WORKERS', '2')
    assert pptx_to_docx.libreoffice_workers() == 2


def test_a_report_being_generated_can_be_stopped_and_tells_its_processing_time(client, monkeypatch):
    login(client)
    started = __import__('threading').Event()
    release = __import__('threading').Event()

    def slow_build(*args, progress=lambda *_: None, **kwargs):
        started.set()
        release.wait(5)
        progress(50, 'Composing the PowerPoint')
        raise AssertionError('A stopped report goes no further.')

    monkeypatch.setattr(bundle_report_templates, 'build_report', slow_build)
    favourite = bundle_report_templates.save_favourite(core.repository, None, 'Slow', bundle_report_templates.normalize_definition({}), 'super')
    run_id = client.post(f"/api/reporting/bundle-report-template/favourites/{favourite['id']}/generate", json={}).json()['run_id']
    assert started.wait(5)
    assert client.post('/api/reporting/runs/stop', json={'ids': [run_id]}).json()['stopping'] == [run_id]
    release.set()
    # The generation stops at its next step: nothing of the report is kept and no email is sent.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and report_tasks.get_run(core.repository, run_id)['status'] != 'stopped':
        time.sleep(0.05)
    run = report_tasks.get_run(core.repository, run_id)
    assert run['status'] == 'stopped' and run['email_status'] == '' and not [item for item in run['artifacts'] if item['status'] == 'ready']
    assert 'stop_reporting_job_run' in [row['action'] for row in core.repository.list_logs(limit=20)]
    page = (core.PROJECT_ROOT / 'src/web_interface/templates/report_jobs.html').read_text(encoding='utf-8')
    # While it runs, the dialog offers Stop and Hide (it keeps being generated) and shows its processing time.
    assert all(f'id="{name}"' in page for name in ('brt-dialog-cancel', 'brt-dialog-hide', 'brt-dialog-done', 'brt-dialog-elapsed'))
    script = (core.PROJECT_ROOT / 'src/web_interface/static/js/reporting/bundle_report_template.js').read_text(encoding='utf-8')
    assert "title: 'Report Ready'" in script and 'processed in ${duration(job.elapsed_seconds)}' in script
    assert "await api('/api/reporting/runs/stop', {method: 'POST', body: JSON.stringify({ids: [job.id]})});" in script
    # Every page tells, one after another, when the reports hidden or queued in Reporting are ready.
    app_script = (core.PROJECT_ROOT / 'src/web_interface/static/js/core/app.js').read_text(encoding='utf-8')
    assert "(function watchReportRuns()" in app_script and '/reporting?report_run=' in app_script
    assert 'stored().forEach((job, index) => window.setTimeout(() => check(job.id)' in app_script
    # Generate on another report while one is generated queues it instead of reopening the first one.
    assert 'const queued = watched.size > 0 || requesting.size > 0;' in script and 'isPending(currentJob) && currentJob.id' not in script


def test_one_action_generates_both_formats_and_the_preview_chooses_one():
    page = (core.PROJECT_ROOT / 'src/web_interface/templates/report_jobs.html').read_text(encoding='utf-8')
    assert 'js/help/presentation_viewer.js' in page
    script = (core.PROJECT_ROOT / 'src/web_interface/static/js/reporting/bundle_report_template.js').read_text(encoding='utf-8')
    assert script.count('/favourites/${report.id}/generate`') == 1
    # The slide viewer switches between the formats generated: their pages, their sections and their download.
    assert "formats: available.length > 1 ?" in script and 'window.PresentationViewer.open(other, target);' in script
    assert "file: job.downloads?.[format] || '#'," in script
    viewer = (core.PROJECT_ROOT / 'src/web_interface/static/js/help/presentation_viewer.js').read_text(encoding='utf-8')
    assert 'data-presentation-formats' in viewer and 'item.select(viewerIndex)' in viewer


def test_the_report_editor_keeps_its_step_stays_open_after_saving_and_asks_before_losing_changes():
    root = core.PROJECT_ROOT / 'src/web_interface'
    page = (root / 'templates/report_jobs.html').read_text(encoding='utf-8')
    steps = page.split('id="rp-steps"', 1)[1].split('</nav>', 1)[0]
    assert steps.count('<svg ') == 4 and steps.count('aria-current="step"') == 1
    footer = page[page.index('<footer class="rp-editor-foot">'):page.index('</footer>', page.index('<footer class="rp-editor-foot">'))]
    assert all(f'id="{name}"' in footer for name in ('rp-step-back', 'rp-step-next', 'rp-editor-close', 'rp-generate-edited', 'brt-save'))
    script = (root / 'static/js/reporting/bundle_report_template.js').read_text(encoding='utf-8')
    # Another report opens on the step shown; Save leaves the editor open; Close and another report ask with changes.
    assert "showStep(draft?.step || (wasOpen ? step : 'cover'));" in script
    assert "$('brt-save').addEventListener('click', () => { void saveReport(); });" in script
    assert "$('rp-editor-close').addEventListener('click', async () => { if (await confirmDiscard()) closeEditor(); });" in script
    assert "if (!draft && !await confirmDiscard()) return;" in script


def test_a_report_without_sections_is_refused_and_the_table_is_listed(client):
    login(client)
    definition = bundle_report_templates.normalize_definition({})
    for section in definition['sections']:
        section['enabled'] = False
    favourite = bundle_report_templates.save_favourite(core.repository, None, 'Empty', definition, 'super')
    response = client.post(f"/api/reporting/bundle-report-template/favourites/{favourite['id']}/generate", json={})
    assert response.status_code == 400
    assert report_tasks.list_runs(core.repository) == []
    page = client.get('/super-admin')
    assert page.status_code == 200
    assert 'Bundle Report Templates' in page.text


def test_a_report_job_generates_the_chosen_sections_and_previews_them(client, monkeypatch):
    login(client)

    def network_summary(selection, export_kind, destination, components=None, compose=True, theme=None):
        # The Bundle Report Template composes the deck of the module itself.
        assert export_kind == 'powerpoint' and components == ['snapshot.snapshot'] and not compose
        # The NR Mode of the report and the Campaigns of the section.
        assert selection['nr_mode'] == 'SA' and selection['campaigns'] == ['2026-Q3']
        Path(destination).write_bytes(_deck(lambda presentation: _small_table(presentation, 'Network Snapshot', 'snapshot')))
        return {}

    monkeypatch.setattr(core, 'write_network_insights_summary', network_summary)
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.document_pdf', lambda content, suffix: b'%PDF-1.4')
    rendered = []
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.pdf_page_images',
                        lambda pdf, dpi, pages=None: rendered.append((dpi, pages)) or [PNG] * (len(pages) if pages is not None else 2))
    # The Word version is packed with the PowerPoint, before the preview opens.
    packed = packed_component_document([PackItem('heading1', 'Network Insights')])
    monkeypatch.setattr(bundle_report_templates, 'compose_word', lambda *args, **kwargs: (
        packed, [{'title': 'Network Insights', 'pages': [{'index': 0, 'title': 'Network Snapshot'}, {'index': 1, 'title': 'Network Snapshot'}]}]))
    definition = bundle_report_templates.normalize_definition({'filters': {'nr_mode': 'SA'}})
    for section in definition['sections']:
        section['enabled'] = section['key'] == 'network_insights'
        section['options'].update(campaigns=['2026-Q3'])
        for item in section['items']:
            item['enabled'] = item['key'] == 'snapshot'
            if 'components' in item:
                item['components'] = {key: key == 'snapshot' for key in item['components']}
    run_id, opened = _generated(client, definition, 'Snapshot')
    assert opened['run']['status'] == 'completed', opened
    report = opened['report']
    assert report['title'] == 'Snapshot' and [item['title'] for item in report['outline']][:2] == ['Snapshot', 'Network Snapshot']
    # Both formats are ready with their previews: the slides of the PowerPoint and the pages of the Word document.
    assert {name: item['previews'] for name, item in report['formats'].items()} == {'powerpoint': 2, 'word': 2}
    assert report['formats']['word']['navigation'][0]['title'] == 'Network Insights'
    assert report['formats']['powerpoint']['file_name'].endswith('.pptx') and report['formats']['word']['file_name'].endswith('.docx')
    for export_format in ('powerpoint', 'word'):
        assert client.get(f'/api/reporting/runs/{run_id}/preview/{export_format}/1').content == PNG
    # Opened on the whole screen, a page is rendered large from the preview PDF, once.
    for _attempt in range(2):
        assert client.get(f'/api/reporting/runs/{run_id}/preview/word/1?large=true').content == PNG
    assert rendered == [(bundle_report_templates.PREVIEW_DPI['pptx'], None), (bundle_report_templates.PREVIEW_DPI['docx'], None),
                        (bundle_report_templates.LARGE_PREVIEW_DPI['docx'], [1])]
    assert client.get(f'/api/reporting/runs/{run_id}/preview/pdf/1').status_code == 404
    # The files are the artifacts of the run, listed in History, and each format of the preview downloads its own.
    run = report_tasks.get_run(core.repository, run_id)
    assert [(item['title'], item['format'], item['status']) for item in run['artifacts']] == [('Snapshot', 'powerpoint', 'ready'), ('Snapshot', 'word', 'ready')]
    for export_format in ('powerpoint', 'word'):
        download = client.get(report['downloads'][export_format])
        assert download.status_code == 200 and download.content[:2] == b'PK'
    assert download.headers['content-disposition'].endswith('.docx')
    actions = [row['action'] for row in core.repository.list_logs(limit=20)]
    assert {'bundle_report_template_requested', 'reporting_job_run', 'download_reporting_job_artifact'} <= set(actions)
    # What it generated stays in the folder of the run, without the working folder of the report.
    assert not list(Path(run['output_dir']).glob('.bundle-report-template-*'))
    assert (Path(run['output_dir']) / bundle_report_templates.RUN_REPORT_FOLDER / 'report.json').is_file()


def test_a_report_is_the_artifact_of_its_schedule(client, monkeypatch, tmp_path):
    login(client)

    def network_summary(selection, export_kind, destination, components=None, compose=True, theme=None):
        Path(destination).write_bytes(_deck(lambda presentation: _small_table(presentation, 'Network Snapshot', 'snapshot')))
        return {}

    monkeypatch.setattr(core, 'write_network_insights_summary', network_summary)
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.document_pdf', lambda content, suffix: None)
    definition = bundle_report_templates.normalize_definition({})
    for section in definition['sections']:
        section['enabled'] = section['key'] == 'network_insights'
    favourite = bundle_report_templates.save_favourite(core.repository, None, 'Weekly', definition, 'super')
    provider = report_tasks.ARTIFACT_PROVIDERS['bundle_report_template']
    assert provider['values'](core.SessionUser(username='super', role='super-admin')) == {'favourites': [[str(favourite['id']), 'Weekly']]}
    artifacts = provider['generate']({'formats': ['powerpoint'], 'options': {'filters': {'favourites': [str(favourite['id'])]}}},
                                     tmp_path, '20261017_120000', core.SessionUser(username='super', role='super-admin'))
    assert [item['status'] for item in artifacts] == ['ready'], artifacts
    assert (artifacts[0]['title'], artifacts[0]['format']) == ('Weekly', 'powerpoint')
    assert (tmp_path / artifacts[0]['file_name']).read_bytes()[:2] == b'PK'
    assert not list(tmp_path.glob('.bundle-report-template-*'))
    # The run of one report keeps what its preview shows.
    shown = json.loads((tmp_path / bundle_report_templates.RUN_REPORT_FOLDER / 'report.json').read_text(encoding='utf-8'))
    assert shown['report_id'] == favourite['id'] and shown['formats']['powerpoint']['file_name'] == artifacts[0]['file_name']
    # The schedule of a report that no longer exists says so.
    with pytest.raises(bundle_report_templates.BundleReportTemplateError, match='The report no longer exists.'):
        provider['generate']({'formats': ['powerpoint'], 'options': {'filters': {'favourites': ['999999']}}}, tmp_path, '20261017_120000',
                             core.SessionUser(username='super', role='super-admin'))


def test_imported_favourites_find_their_designs_by_name_only_when_their_id_is_unknown(client):
    login(client)
    definition = bundle_report_templates.normalize_definition({'sections': [{'key': 'designs', 'items': [
        {'key': 'elsewhere', 'label': 'Weekly'}, {'key': 'sa-weekly', 'label': 'Weekly'}]}]})
    imported = bundle_report_templates.import_entries(core.repository, [{'name': 'Imported', 'definition': definition}], 'super',
                                               {'nsa-weekly': ('Weekly', 'NSA'), 'sa-weekly': ('Other', 'SA')})
    assert imported == 1
    favourite = bundle_report_templates.list_favourites(core.repository)[0]
    designs = next(section for section in favourite['definition']['sections'] if section['key'] == 'designs')
    assert [item['key'] for item in designs['items']] == ['nsa-weekly', 'sa-weekly']


def test_favourites_keep_their_designs_checked_and_ordered_in_another_workspace(client):
    from src.modules.ppt_designer.ppt_designer import STATE_KEY

    login(client)

    def designs(ids):
        names = ['NetCheck CDR Report', 'NetCheck CDR Report (Main Cities)', 'RF Quality (RSRP & SINR)']
        return {ids[index * 2 + offset]: {'name': name, 'technology': mode}
                for index, name in enumerate(names) for offset, mode in enumerate(('nsa', 'sa'))}

    # The source workspace: every Design in NSA and in SA with the same name; the NSA report checks two of them,
    # RF Quality first.
    source = [f'source-{index}' for index in range(6)]
    core.repository.set_workspace_state(STATE_KEY, json.dumps(designs(source)))
    definition = bundle_report_templates.normalize_definition({'sections': [{'key': 'designs', 'items': [
        {'key': source[4], 'enabled': True}, {'key': source[0], 'enabled': True}, {'key': source[2], 'enabled': False},
        {'key': source[1], 'enabled': False}, {'key': source[3], 'enabled': False}, {'key': source[5], 'enabled': False}]}]})
    bundle_report_templates.save_favourite(core.repository, None, 'Final CDR', definition, 'super')
    document = bundle_report_templates.export_favourites_document(core.repository)
    exported = json.loads(document)['favourites'][0]['definition']['sections'][0]['items']
    # Each Design travels with its name and NR Mode.
    assert [(item['label'], item['nr_mode']) for item in exported[:2]] == [('RF Quality (RSRP & SINR)', 'NSA'), ('NetCheck CDR Report', 'NSA')]
    # Another workspace has the same Designs with other IDs, in another order.
    target = [f'target-{index}' for index in range(6)]
    core.repository.set_workspace_state(STATE_KEY, json.dumps(dict(reversed(list(designs(target).items())))))
    bundle_report_templates.delete_favourite(core.repository, bundle_report_templates.list_favourites(core.repository)[0]['id'])
    assert bundle_report_templates.import_favourites_document(core.repository, document, 'super') == 1
    items = bundle_report_templates.list_favourites(core.repository)[0]['definition']['sections'][0]['items']
    # They find the Designs of their NR Mode, in the same order and checked as they were.
    assert [(item['key'], item['enabled']) for item in items] == [
        (target[4], True), (target[0], True), (target[2], False), (target[1], False), (target[3], False), (target[5], False)]
    # Documents of earlier versions do not name the NR Mode: the checked Designs take those of the report's NR Mode.
    legacy = json.loads(document)
    for item in legacy['favourites'][0]['definition']['sections'][0]['items']:
        item.pop('nr_mode')
    bundle_report_templates.delete_favourite(core.repository, bundle_report_templates.list_favourites(core.repository)[0]['id'])
    bundle_report_templates.import_favourites_document(core.repository, json.dumps(legacy), 'super')
    items = bundle_report_templates.list_favourites(core.repository)[0]['definition']['sections'][0]['items']
    assert [item['key'] for item in items if item['enabled']] == [target[4], target[0]]
    assert len({item['key'] for item in items}) == 6
    # The page refuses the name of another report before saving, and each Design travels with its NR Mode.
    script = (core.PROJECT_ROOT / 'src/web_interface/static/js/reporting/bundle_report_template.js').read_text(encoding='utf-8')
    assert "status(`A report named ${clash.name} already exists: choose another name.`, 'error');" in script
    assert "nr_mode: catalogueItem.nr_mode || ''" in script


def test_a_stored_scheduled_reporting_title_becomes_reporting_once(client):
    from src.modules.core.module_labels import (
        MODULE_LABELS_STATE_KEY, REPORTING_TITLE_MIGRATION_KEY, load_module_labels, migrate_reporting_title,
    )

    core.repository.set_application_state(REPORTING_TITLE_MIGRATION_KEY, '')
    profile = next(item for item in core.repository.list_modules_profiles() if item['name'] == 'Non-Qualified Calls')
    core.repository.save_modules_profile(profile['id'], profile['name'], 'Workspace, Non-Qualified Calls, Scheduled Reporting, Builders & Bugs Report.',
                                         profile['modules'])
    core.repository.set_application_state(MODULE_LABELS_STATE_KEY, json.dumps({
        'reporting': {'title': 'Scheduled Reporting', 'short_title': 'Scheduled Reporting', 'tab_color': '#123456'}}))
    assert migrate_reporting_title(core.repository) is True
    labels = load_module_labels(core.repository)
    assert labels['reporting']['title'] == 'Reporting' and labels['reporting']['short_title'] == 'Reporting'
    assert labels['reporting']['tab_color'] == '#123456'
    profile = next(item for item in core.repository.list_modules_profiles() if item['name'] == 'Non-Qualified Calls')
    assert profile['description'] == 'Workspace, Non-Qualified Calls, Reporting, Builders & Bugs Report.'
    # A title chosen afterwards stays.
    core.repository.set_application_state(MODULE_LABELS_STATE_KEY, json.dumps({'reporting': {'title': 'Scheduled Reporting'}}))
    assert migrate_reporting_title(core.repository) is False
    assert load_module_labels(core.repository)['reporting']['title'] == 'Scheduled Reporting'


def test_covers_fill_word_pages_of_their_own():
    items = [PackItem('cover', image=PNG), PackItem('cover', image=PNG), _item(7, 3), _item(7, 3), PackItem('cover', image=PNG),
             _item(7, 2)]
    pages = pack_pages(items, 7.37, 10.4)
    assert [[item.kind for row in rows for item in row] for rows, _scale in pages] == [
        ['cover'], ['cover'], ['image', 'image'], ['cover'], ['image']]
    from docx import Document
    document = Document(BytesIO(packed_component_document(items[1:], PNG)))
    # Covers without margins, each with a section of its own; the pages of components with margins.
    margins = [section.left_margin for section in document.sections]
    assert margins[:3] == [0, 0, Inches(0.45)] and len(document.sections) == 5
    # No empty paragraph closes a section (it would add a blank page after a full-page cover).
    assert all(paragraph.runs for paragraph in document.paragraphs)


def test_word_pages_start_what_does_not_fit_whole_on_the_next_page():
    def image(caption, height, group=''):
        return PackItem('image', caption, image=PNG, width=7, height=height, group=group or caption)

    items = [PackItem('heading1', 'Scoring'), image('Standings', 4), image('Where to act — VF', 3.5), image('Where to act — 3', 3.5),
             image('Route stretches — VF', 3.4, 'VF 1'), image('Route stretches — VF', 3.4, 'VF 2'),
             image('Route stretches — 3', 3.4, '3 1'), image('Route stretches — 3', 3.4, '3 2')]
    pages = pack_pages(items, 7.37, 10.4)
    # The two Where to act fit together only on a page of their own; Route stretches, larger than a page, keeps each
    # operator on one page (the second would have started under the first).
    assert [[item.text for row in rows for item in row] for rows, _scale in pages] == [
        ['Scoring', 'Standings'], ['Where to act — VF', 'Where to act — 3'], ['Route stretches — VF', 'Route stretches — VF'],
        ['Route stretches — 3', 'Route stretches — 3']]


def test_word_contents_follow_the_cover_in_the_theme_of_the_report():
    from docx import Document
    from src.modules.reporting.bundle_report_templates import word_navigation
    from src.modules.reporting.pptx_to_docx import CONTENTS_TITLE, contents_entries
    from src.modules.scoring.scoring_themes import get_theme

    def image(caption, height=3.0):
        return PackItem('image', caption, image=PNG, width=7, height=height, group=caption)

    items = [PackItem('cover', 'Cover', image=PNG), PackItem('cover', 'Scoring', image=PNG, level=1, contents='01  Scoring'),
             PackItem('heading2', '1.1  Best Network', level=2, contents='1.1  Best Network'), image('Where to act — VF'),
             image('Where to act — 3'), image('Biggest levers — vs EE'), PackItem('cover', 'Insights', image=PNG, level=1,
                                                                                  contents='02  Insights'), image('Overview', 8)]
    # The sections, their parts and the topics of their components (one entry for the components of every operator).
    assert [(level, text) for _item, level, text in contents_entries(items)] == [
        (1, '01  Scoring'), (2, '1.1  Best Network'), (3, 'Where to act'), (3, 'Biggest levers — vs EE'), (1, '02  Insights'),
        (2, 'Overview')]
    page_items = []
    document = Document(BytesIO(packed_component_document(items, page_items=page_items, contents=get_theme('ericsson'))))
    # The cover, the contents, then the pages they number (the cover of each section on its own page).
    assert [[item.kind for item in page] for page in page_items] == [
        ['cover'], ['contents'], ['cover'], ['heading2', 'image', 'image', 'image'], ['cover'], ['image']]
    assert [page['title'] for group in word_navigation(page_items) for page in group['pages']][:2] == ['Cover', CONTENTS_TITLE]
    body = document.element.body
    xml = body.xml
    assert CONTENTS_TITLE in xml and 'Ericsson Hilda' in xml and '0068BF' in xml
    # Each entry links to its bookmark and shows its page, which Word and LibreOffice update with the document.
    anchors = [link.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}anchor')
               for link in body.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}hyperlink')]
    bookmarks = {mark.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}name')
                 for mark in body.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}bookmarkStart')}
    assert len(anchors) == 6 and set(anchors) == bookmarks
    instructions = [text.text for text in body.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}instrText')]
    assert instructions[0] == f' PAGEREF {anchors[0]} \\h '
    results = [run.text for paragraph in body.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}hyperlink')
               for run in paragraph.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t')]
    assert [results[index] for index in (2, 5, 7, 9, 12, 14)] == ['3', '4', '4', '4', '5', '6']
    # A dark theme shows the contents on its slide colour; the fonts of the theme are declared with their kind.
    dark = Document(BytesIO(packed_component_document(items, contents=get_theme('midnight'))))
    assert dark.tables and '080D18' in dark.tables[0]._tbl.xml
    from docx.opc.constants import RELATIONSHIP_TYPE
    assert b'w:name="Segoe UI"' in dark.part.part_related_by(RELATIONSHIP_TYPE.FONT_TABLE).blob


def test_long_titles_fit_one_line_and_short_ones_keep_their_size():
    from src.modules.reporting.slide_titles import fit_slide_title

    presentation = Presentation(TEMPLATE)
    layout = next(item for item in presentation.slide_layouts if item.name == 'Title + 1 rows + 1 columns')
    short = presentation.slides.add_slide(layout)
    short.shapes.title.text = 'Overview'
    assert fit_slide_title(short) is None
    long = presentation.slides.add_slide(layout)
    long.shapes.title.text = 'Spectrum · Total bandwidth, LTE and NR (Download tests) per Operator and Environment'
    size = fit_slide_title(long)
    assert size is not None and 18 <= size < 40
    assert {run.font.size.pt for run in long.shapes.title.text_frame.paragraphs[0].runs} == {size}


def test_dark_layouts_draw_the_white_ericsson_logo_and_light_slides_the_dark_one():
    from src.modules.scoring.scoring_exports import _slide
    from src.modules.reporting.template_logos import WHITE_LOGO_SHAPES

    presentation = Presentation(TEMPLATE)
    layouts = {layout.name: layout for layout in presentation.slide_masters[0].slide_layouts}
    for name in ('Title Page', 'Transition', 'Black Transition', 'Title Only'):
        assert layouts[name]._element.get('showMasterSp') == '0'
        assert {shape.name for shape in layouts[name].shapes} >= WHITE_LOGO_SHAPES
    # Content layouts keep the dark logos of the master.
    assert layouts['Title + 1 rows + 1 columns']._element.get('showMasterSp') is None
    _remove_all_slides(presentation)
    slide = _slide(presentation, 'Scoring Tables — Summary', 'Best Network')
    assert slide._element.get('showMasterSp') == '0'
    assert {'Logo', 'Graphic 6'} <= {shape.name for shape in slide.shapes}
    output = BytesIO()
    presentation.save(output)
    assert _unique_parts(output.getvalue())


def test_slides_with_pictures_pillow_cannot_read_are_copied():
    from src.modules.scoring.scoring_exports import _slide

    # The Scoring slides draw the WMF logo of the master themselves.
    source = pptx_compose.deck(_deck(lambda presentation: _slide(presentation, 'Scoring Tables — Summary', 'Best Network')))
    composer = pptx_compose.DeckComposer(TEMPLATE)
    copied = composer.add_slide(source.slides[0])
    assert {'Logo', 'Graphic 6'} <= {shape.name for shape in copied.shapes}
    content = composer.save()
    assert _unique_parts(content)
    assert len(Presentation(BytesIO(content)).slides) == 1


def test_a_second_export_reuses_the_sections_whose_data_has_not_changed(client, monkeypatch):
    login(client)
    calls = []

    def network_summary(selection, export_kind, destination, components=None, compose=True, theme=None):
        calls.append(selection['campaigns'])
        Path(destination).write_bytes(_deck(lambda presentation: _small_table(presentation, 'Network Snapshot', 'snapshot')))
        return {}

    monkeypatch.setattr(core, 'write_network_insights_summary', network_summary)
    monkeypatch.setattr(core, 'network_insights_summary_key', lambda selection: 'analysis-' + ','.join(selection['campaigns']))
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.document_pdf', lambda content, suffix: None)
    definition = bundle_report_templates.normalize_definition({})
    for section in definition['sections']:
        section['enabled'] = section['key'] == 'network_insights'
        section['options']['campaigns'] = ['2026-Q3']

    def export(**extra):
        _run_id, opened = _generated(client, definition, **extra)
        assert opened['run']['status'] == 'completed', opened
        return opened['report']

    composed = []
    original_compose = bundle_report_templates.compose_powerpoint
    monkeypatch.setattr(bundle_report_templates, 'compose_powerpoint', lambda *args, **kwargs: composed.append(1) or original_compose(*args, **kwargs))
    first, second = export(), export()
    assert first['reused'] == [] and second['reused'] == ['Network Insights'] and calls == [['2026-Q3']]
    # The same sections, titles and filters reuse the document composed (and, for Word, packed) the first time.
    assert first['document_reused'] is False and second['document_reused'] is True and len(composed) == 1
    # Another identity (other Campaigns), or Generate again, generates it.
    assert export(refresh=True)['reused'] == [] and len(calls) == 2
    next(section for section in definition['sections'] if section['key'] == 'network_insights')['options']['campaigns'] = ['2026-Q2']
    assert export()['reused'] == [] and calls[-1] == ['2026-Q2']


def test_the_scoring_section_is_kept_while_its_inputs_stay_and_generated_again_when_the_excluded_calls_change(client, monkeypatch):
    # Ticket #202: calculating Saved Scorings (the report itself, or any user) does not change the identity of a Scoring
    # section, so the next report reuses it; the Excluded Calls lists, which change the scores, do.
    login(client)
    definition = bundle_report_templates.normalize_definition({})
    scoring = next(section for section in definition['sections'] if section['key'] == 'scoring')
    before = bundle_report_templates.section_fingerprint(core, core.repository, definition, scoring, None)
    with core.repository.connection() as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS saved_scorings_probe (id INTEGER)")
    assert bundle_report_templates.section_fingerprint(core, core.repository, definition, scoring, None) == before
    lists = iter([[[1, 'u', 'List', '', '', '[]', 1, 3, 'h1']], [[1, 'u', 'List', '', '', '[]', 0, 3, 'h1']]])
    monkeypatch.setattr(bundle_report_templates, '_exclusions_signature', lambda repository: next(lists))
    first = bundle_report_templates.section_fingerprint(core, core.repository, definition, scoring, None)
    assert first != bundle_report_templates.section_fingerprint(core, core.repository, definition, scoring, None)


def test_the_logs_written_in_the_background_never_make_a_section_outdated(client, monkeypatch):
    # The Layer3 Logs of the RadioLogs RCA change every few minutes and the TMA Logs only add fields to the CDRs: a change
    # of theirs keeps every section (they generated the reports again and again while nobody used the application);
    # a change of a CDR does not.
    login(client)
    definition = bundle_report_templates.normalize_definition({})
    scoring = next(section for section in definition['sections'] if section['key'] == 'scoring')
    rows = [{'id': 1, 'dataset_kind': 'data', 'processed_at': 'a'}, {'id': 2, 'dataset_kind': 'l3_dt_logs', 'processed_at': 'a'},
            {'id': 3, 'dataset_kind': 'tma_logs', 'processed_at': 'a'}]
    monkeypatch.setattr(core.repository, 'list_datasets', lambda: [dict(row) for row in rows])
    before = bundle_report_templates.section_fingerprint(core, core.repository, definition, scoring, None)
    rows[1]['processed_at'] = rows[2]['processed_at'] = 'b'
    assert bundle_report_templates.section_fingerprint(core, core.repository, definition, scoring, None) == before
    rows[0]['processed_at'] = 'b'
    assert bundle_report_templates.section_fingerprint(core, core.repository, definition, scoring, None) != before


def test_a_section_is_generated_again_only_when_the_code_it_ran_changes(client, monkeypatch, tmp_path):
    login(client)
    definition = bundle_report_templates.normalize_definition({})
    scoring = next(section for section in definition['sections'] if section['key'] == 'scoring')
    # The identity of a section holds its inputs, not the code: a deployment keeps it.
    before = bundle_report_templates.section_fingerprint(core, core.repository, definition, scoring, None)
    assert bundle_report_templates.section_fingerprint(core, core.repository, definition, scoring, None) == before
    # The section keeps the code it ran: the same code reuses it, a change of one of its functions generates it again.
    deck = bundle_report_templates.SectionDeck('scoring', '', [], decks=[('charts', b'deck')], order=['charts'])
    with code_signature.recording() as recorded:
        bundle_report_templates.report_title({'title': 'Weekly'}, 'Weekly')
    bundle_report_templates._store_section(tmp_path, 'key', deck, recorded.signature())
    assert deck.generated_at and bundle_report_templates._cached_section(tmp_path, 'key').decks == [('charts', b'deck')]
    monkeypatch.setattr(code_signature, 'current_digest', lambda relative, qualname: 'changed')
    assert bundle_report_templates._cached_section(tmp_path, 'key') is None
    monkeypatch.undo()
    # A section kept before the code was recorded is generated again.
    bundle_report_templates._store_section(tmp_path, 'old', deck)
    assert bundle_report_templates._cached_section(tmp_path, 'old') is None
    # The runs of the Reporting Jobs name the sections taken from an earlier export.
    source = Path(bundle_report_templates.__file__).read_text(encoding='utf-8')
    assert "['Reused from an earlier export: ' + ', '.join(SECTION_TITLES.get(key, key) for key in result.reused)]" in source


def test_a_generated_section_is_kept_while_it_is_used(tmp_path):
    # Ticket #204: kept SECTION_CACHE_DAYS since it was last used (not a day since it was generated).
    import os
    deck = bundle_report_templates.SectionDeck('scoring', '', [], decks=[('charts', b'deck')], order=['charts'])
    with code_signature.recording() as recorded:
        bundle_report_templates.report_title({'title': 'Weekly'}, 'Weekly')
    bundle_report_templates._store_section(tmp_path, 'key', deck, recorded.signature())
    meta = tmp_path / 'key' / 'section.json'
    three_days = time.time() - 3 * 24 * 3600
    os.utime(meta, (three_days, three_days))
    assert bundle_report_templates._cached_section(tmp_path, 'key').decks == [('charts', b'deck')]
    assert meta.stat().st_mtime > time.time() - 60
    old = time.time() - (bundle_report_templates.SECTION_CACHE_DAYS + 1) * 24 * 3600
    os.utime(meta, (old, old))
    assert bundle_report_templates._cached_section(tmp_path, 'key') is None
    bundle_report_templates.forget_old_sections(tmp_path)
    assert not (tmp_path / 'key').exists()


def test_the_reports_in_use_are_generated_in_advance_while_nobody_uses_the_application(client, monkeypatch):
    # Ticket #204: a report generated recently is generated again in the background, with the sections it lacks, so the
    # next generation reuses everything.
    login(client)
    calls = []

    def network_summary(selection, export_kind, destination, components=None, compose=True, theme=None):
        calls.append(selection['campaigns'])
        Path(destination).write_bytes(_deck(lambda presentation: _small_table(presentation, 'Network Snapshot', 'snapshot')))
        return {}

    monkeypatch.setattr(core, 'write_network_insights_summary', network_summary)
    monkeypatch.setattr(core, 'network_insights_summary_key', lambda selection: 'analysis-' + ','.join(selection['campaigns']))
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.document_pdf', lambda content, suffix: None)
    definition = bundle_report_templates.normalize_definition({})
    for section in definition['sections']:
        section['enabled'] = section['key'] == 'network_insights'
        section['options']['campaigns'] = ['2026-Q3']
    _run_id, opened = _generated(client, definition, name='Weekly report')
    assert opened['run']['status'] == 'completed' and calls == [['2026-Q3']]
    # New data: its sections are no longer those kept.
    import shutil
    shutil.rmtree(bundle_report_templates.section_cache_root(core.repository), ignore_errors=True)
    idle = next(callback for _seconds, callback in core.IDLE_TASK_CALLBACKS if callback.__name__ == 'pregenerate_when_idle')
    idle()
    thread = idle.__closure__ and next(cell.cell_contents for cell in idle.__closure__
                                       if isinstance(cell.cell_contents, dict) and 'thread' in cell.cell_contents)['thread']
    thread.join(60)
    assert calls == [['2026-Q3'], ['2026-Q3']]
    event = json.loads(next(row['details'] for row in core.repository.list_logs() if row['action'] == 'report_pregenerated'))
    assert event['report'] == 'Weekly report' and event['errors'] == []
    # Checked again only after a while: nothing more now.
    idle()
    next(cell.cell_contents for cell in idle.__closure__ if isinstance(cell.cell_contents, dict) and 'thread' in cell.cell_contents)['thread'].join(60)
    assert len(calls) == 2
    # Later, with the workspace as it was, it is not checked again; once something is written there, it is, and nothing is
    # recorded when it was ready already (ticket #295).
    state = next(cell.cell_contents for cell in idle.__closure__
                 if isinstance(cell.cell_contents, dict) and 'thread' in cell.cell_contents)
    versions = {'value': ('epoch', {'datasets': 1, 'audit_logs': 1})}
    monkeypatch.setattr('src.modules.core.shared_cache.workspace_table_versions', lambda _workspace: versions['value'])

    def checked_after(seconds):
        for key in state['checked']:
            state['checked'][key] = time.monotonic() - seconds
        before = dict(state['checked'])
        idle()
        state['thread'].join(60)
        return state['checked'] != before
    events = lambda: sum(row['action'] == 'report_pregenerated' for row in core.repository.list_logs())  # noqa: E731
    recorded = events()
    assert checked_after(700)
    versions['value'] = ('epoch', {'datasets': 1, 'audit_logs': 9})
    assert not checked_after(700) and checked_after(bundle_report_templates.PREGENERATION_UNCHANGED_SECONDS + 1)
    versions['value'] = ('epoch', {'datasets': 2, 'audit_logs': 9})
    assert not checked_after(60) and checked_after(700)
    assert len(calls) == 2 and events() == recorded
    # Generated by hand, everything is reused.
    _run_id, opened = _generated(client, definition, name='Weekly report')
    assert opened['report']['reused'] == ['Network Insights'] and opened['report']['document_reused'] is True and len(calls) == 2


def test_with_worker_processes_the_reports_are_generated_in_advance_out_of_the_process_of_the_pages(client, monkeypatch):
    # Ticket #244: the process of the pages only chooses the reports due and waits for a worker process
    # (src.report_worker --pregenerate) that generates them; it builds none itself.
    import subprocess
    import threading

    login(client)
    calls = []

    def network_summary(selection, export_kind, destination, components=None, compose=True, theme=None):
        calls.append((threading.current_thread().name, selection['campaigns']))
        Path(destination).write_bytes(_deck(lambda presentation: _small_table(presentation, 'Network Snapshot', 'snapshot')))
        return {}

    monkeypatch.setattr(core, 'write_network_insights_summary', network_summary)
    monkeypatch.setattr(core, 'network_insights_summary_key', lambda selection: 'analysis-' + ','.join(selection['campaigns']))
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.document_pdf', lambda content, suffix: None)
    definition = bundle_report_templates.normalize_definition({})
    for section in definition['sections']:
        section['enabled'] = section['key'] == 'network_insights'
        section['options']['campaigns'] = ['2026-Q4']
    _run_id, opened = _generated(client, definition, name='Monthly report')
    assert opened['run']['status'] == 'completed' and len(calls) == 1
    import shutil
    shutil.rmtree(bundle_report_templates.section_cache_root(core.repository), ignore_errors=True)
    commands = []

    def worker(command, **kwargs):
        # (The worker process, here in a thread of its own: what src.report_worker runs with --pregenerate.)
        commands.append(command)
        ids = command[command.index('--pregenerate') + 1]
        runner = threading.Thread(target=core.pregenerate_bundle_reports, args=({value for value in ids.split(',')},),
                                  name='report-worker')
        runner.start()
        runner.join(60)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(core, 'task_workers_enabled', lambda: True)
    monkeypatch.setattr(subprocess, 'run', worker)
    idle = next(callback for _seconds, callback in core.IDLE_TASK_CALLBACKS if callback.__name__ == 'pregenerate_when_idle')
    # (Called here only: the idle tasks of the application would call it at the same time.)
    monkeypatch.setattr(core, 'IDLE_TASK_CALLBACKS', [])
    idle()
    next(cell.cell_contents for cell in idle.__closure__
         if isinstance(cell.cell_contents, dict) and 'thread' in cell.cell_contents)['thread'].join(60)
    favourite = next(item for item in bundle_report_templates.list_favourites(core.repository) if item['name'] == 'Monthly report')
    assert len(commands) == 1 and commands[0][1:3] == ['-m', 'src.report_worker']
    assert commands[0][commands[0].index('--pregenerate') + 1].split(',') == [str(favourite['id'])]
    assert commands[0][commands[0].index('--workspace-id') + 1] == core.active_workspace.id
    # Generated by the worker, none in the thread of the process of the pages.
    assert [name for name, _campaigns in calls[1:]] == ['report-worker']
    event = json.loads(next(row['details'] for row in core.repository.list_logs() if row['action'] == 'report_pregenerated'))
    assert event['report'] == 'Monthly report' and event['errors'] == []


def test_a_saved_scoring_of_the_same_cdrs_and_filters_is_used_whatever_its_split_by(monkeypatch):
    def item(**changes):
        return {'id': 1, 'status': 'completed', 'dataset_ids': [3, 1, 2], 'nr_mode': 'NSA', 'baseline_operator': 'EE',
                'scoring_profile_id': 'by-campaign', 'context_filters': {'Campaign': ['@latest-campaign'], 'Operator': ['VF']},
                'levels': ['Operator', 'City', 'Campaign'], 'area_summary': None, **changes}

    starred = item(id=7)
    monkeypatch.setattr(core, 'list_saved_scorings', lambda _repository: [
        item(id=5, status='failed'), item(id=6, dataset_ids=[1, 2]), item(id=8, scoring_profile_id='netcheck'), starred, item(id=9)])
    base = {'nr_mode': 'nsa', 'baseline_operator': 'ee', 'scoring_profile_id': 'by-campaign'}
    # The Campaign filter is not compared: the CDRs are the campaigns.
    assert core._matching_saved_scoring(None, base, [1, 2, 3], {'Operator': ['vf']}) is starred
    assert core._matching_saved_scoring(None, base, [1, 2, 3], {'Operator': ['EE']}) is None
    assert core._matching_saved_scoring(None, {**base, 'scoring_profile_id': None}, [1, 2, 3], {'Operator': ['VF']}) is None


def test_favourite_elements_are_exported_and_imported_on_their_own(client):
    import time

    login(client)
    definition = bundle_report_templates.normalize_definition({})
    bundle_report_templates.save_favourite(core.repository, None, 'Quarterly', definition, 'super')
    from src.modules.scoring.scoring_reports import load_report_state

    configurations = [item['name'] for item in load_report_state(core.repository)['configurations']]
    # The message names one item or several (``1 Report``, ``2 Reports``).
    for target, label in (('bundle-report-template-favourites', 'Imported 1 Report Definition into'),
                          ('scoring-favourite-scorings', 'Scoring & GAP Favourite Scoring'),
                          ('scoring-report-templates', 'Scoring & GAP Report Template')):
        exported = client.get(f'/admin/import-export/export?export_target={target}')
        assert exported.status_code == 200, exported.text
        with zipfile.ZipFile(BytesIO(exported.content)) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            document = json.loads(archive.read(manifest['archive_path']))
        assert manifest['kind'] == target and manifest['source_workspace']['name'] == 'Default'
        inspection = client.post('/admin/import-export/inspect',
                                 files={'package': (f'{target}.zip', BytesIO(exported.content), 'application/zip')})
        assert inspection.status_code == 200, inspection.text
        imported = client.post('/admin/import-export/import/jobs', data={
            'upload_id': inspection.headers['X-Import-Upload-Id'], 'confirmed_import': 'true', 'workspace_ids': 'default'})
        assert imported.status_code == 200, imported.text
        for _attempt in range(100):
            status = client.get(imported.json()['status_url']).json()
            if status['status'] in {'ready', 'failed'}:
                break
            time.sleep(0.01)
        assert status['status'] == 'ready', status
        assert label in json.dumps(status)
        if target == 'bundle-report-template-favourites':
            assert [item['name'] for item in document['favourites']] == ['Quarterly']
            assert [item['name'] for item in bundle_report_templates.list_favourites(core.repository)] == ['Quarterly']
        elif target == 'scoring-favourite-scorings':
            assert document['saved_scorings'] == []
        else:
            # The saved configurations of the Scoring report editor travel on their own too.
            assert document['format'] == 'drivetest-analyzer-scoring-report-configurations'
            assert [item['name'] for item in document['configurations']] == configurations and configurations
            assert [item['name'] for item in load_report_state(core.repository)['configurations']] == configurations


def test_favourites_saved_before_store_only_the_theme_of_the_report(tmp_path):
    # Favourites whose Scoring and Network Insights sections kept the theme store only that of the report.
    from src.modules.reporting import bundle_report_templates
    from src.modules.core.repository import Repository

    repository = Repository(tmp_path / 'workspace.db')
    with repository.connection() as connection:
        connection.executescript(bundle_report_templates.SCHEMA)
        legacy = {'sections': [{'key': 'scoring', 'options': {'theme': 'paper'}}, {'key': 'network_insights', 'options': {'theme': 'paper'}}]}
        connection.execute(f'INSERT INTO {bundle_report_templates.BUNDLE_REPORT_TEMPLATES_TABLE} (name, definition_json, created_by, created_at, updated_at) '
                           "VALUES ('Legacy', ?, 'super', '2026-10-18', '2026-10-18')", (json.dumps(legacy),))
    favourite = bundle_report_templates.list_favourites(repository)[0]
    with repository.connection() as connection:
        stored = json.loads(connection.execute(f'SELECT definition_json FROM {bundle_report_templates.BUNDLE_REPORT_TEMPLATES_TABLE}').fetchone()[0])
    assert stored['theme'] == favourite['definition']['theme'] == 'paper'
    assert all('theme' not in section['options'] for section in stored['sections'])
    assert json.dumps(favourite['definition']).count('"theme"') == 1


def test_favourites_saved_with_a_former_name_move_to_the_bundle_report_templates(tmp_path):
    # The favourites of a workspace made when they were Complete Reports keep their IDs (which the jobs name), and those
    # of the tables of the names they had briefly are added unless one of the same name is there.
    from src.modules.core.repository import Repository

    repository = Repository(tmp_path / 'workspace.db')
    table = bundle_report_templates.BUNDLE_REPORT_TEMPLATES_TABLE
    with repository.connection() as connection:
        for legacy in bundle_report_templates.LEGACY_TABLES:
            connection.executescript(bundle_report_templates.SCHEMA.replace(table, legacy))
        connection.execute("INSERT INTO complete_reports (id, name, definition_json, created_by, created_at, updated_at) "
                           "VALUES (7, 'Monthly', '{}', 'super', '2026-10-18', '2026-10-18')")
        connection.executemany("INSERT INTO reporting_jobs_templates (name, definition_json, created_by, created_at, updated_at) "
                               "VALUES (?, '{}', 'super', '2026-10-19', '2026-10-19')", [('monthly',), ('Weekly',)])
    favourites = bundle_report_templates.list_favourites(repository)
    assert [item['name'] for item in favourites] == ['Monthly', 'Weekly'] and favourites[0]['id'] == 7
    with repository.connection() as connection:
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    assert table in names and f'idx_{table}_name' in names
    assert not {name for name in names if any(legacy in name for legacy in bundle_report_templates.LEGACY_TABLES)}


def test_jobs_packages_and_folders_with_a_former_name_take_the_current_one(tmp_path):
    from src.modules.core.output_layout import migrate_output_layout

    # Jobs saved or exported with a former artifact key take the current one.
    for former in report_tasks.LEGACY_PROVIDER_KEYS:
        definition = report_tasks.normalize_definition({'modules': {former: {'enabled': True, 'formats': ['word'], 'options': {}}}})
        assert list(definition['modules']) == ['bundle_report_template']
    # Packages, backups and saved selections named after the Complete Reports or the Reporting Jobs Templates.
    manifest = core.current_archive_manifest({
        'kind': 'complete-report-favourites', 'targets': ['reporting-jobs-template-favourites'],
        'workspace_components': ['complete_report_favourites'],
        'packages': [{'kind': 'complete-report-favourites', 'target': 'reporting-jobs-template-favourites'}]})
    assert manifest['kind'] == manifest['targets'][0] == manifest['packages'][0]['kind'] == 'bundle-report-template-favourites'
    assert core.archive_workspace_components(manifest) == ['bundle_report_template_favourites']
    assert core.backup_components(['workspace_database', 'reporting_jobs_template_favourites']) == ['workspace_database', 'bundle_report_template_favourites']
    assert core.normalize_export_targets(['complete-report-favourites'], active_workspace_id='') == ['bundle-report-template-favourites']
    assert 'complete-report-favourites/complete-report-favourites.json' in core.BRT_FAVOURITES_ARCHIVE_NAMES
    # Their documents move to output/reports/bundle-reports once.
    for index, former in enumerate(('complete-reports', 'reporting-jobs-templates')):
        (tmp_path / 'output' / 'reports' / former / f'run-{index}').mkdir(parents=True)
    assert migrate_output_layout(tmp_path / 'output', tmp_path / 'workspace.db')
    assert sorted(path.name for path in (tmp_path / 'output' / 'reports' / 'bundle-reports').iterdir()) == ['run-0', 'run-1']


def test_favourites_travel_with_every_option_of_their_scoring_section(client):
    login(client)
    # Patterns (VF*, Not Lebara) travel as such in the Operators; Focus operators saved before are left out.
    definition = bundle_report_templates.normalize_definition({'filters': {'main_cities': True, 'operators': ['Not Lebara']}})
    scoring = next(section for section in definition['sections'] if section['key'] == 'scoring')
    scoring['options'].update({
        'campaigns': ['Latest campaign'], 'baseline_operator': 'VF', 'compared_operators': ['EE', 'O2', 'VF*', '-VF SM'],
        'area_summary': {'enabled': True, 'breakdown': 'Cluster', 'cities': ['Leeds', 'Glasgow'], 'main_cities': True,
                         'time_split': 'Quarterly', 'campaigns': ['Latest 2 campaigns']}})
    saved = bundle_report_templates.save_favourite(core.repository, None, 'Every scoring option', definition, 'super')
    document = bundle_report_templates.export_favourites_document(core.repository)
    bundle_report_templates.delete_favourite(core.repository, saved['id'])
    assert bundle_report_templates.import_favourites_document(core.repository, document, 'super') >= 1
    [imported] = [item for item in bundle_report_templates.list_favourites(core.repository) if item['name'] == 'Every scoring option']
    assert imported['definition'] == saved['definition']
    options = next(section for section in imported['definition']['sections'] if section['key'] == 'scoring')['options']
    assert 'compared_operators' not in options and options['area_summary'] == scoring['options']['area_summary']
    assert imported['definition']['filters']['main_cities'] and imported['definition']['filters']['operators'] == ['Not Lebara']


def test_each_section_shows_one_campaigns_field():
    script = (core.PROJECT_ROOT / 'src/web_interface/static/js/reporting/bundle_report_template.js').read_text(encoding='utf-8')
    # Scoring lists the campaigns of its own NR Mode while it is drawn, before the section is on the page: its Campaigns
    # field is replaced in its row, never added a second time.
    assert 'if (campaigns?.parentNode) campaigns.replaceWith(field);' in script and 'campaigns?.isConnected' not in script
    css = (core.PROJECT_ROOT / 'src/web_interface/static/css/reporting/report_jobs.css').read_text(encoding='utf-8')
    # Campaigns, GAP reference and Methodology in a row, one below the other on narrow screens.
    assert '.brt-scope { display: grid; grid-template-columns: minmax(0, 20rem) minmax(0, 14rem) minmax(20rem, 1fr);' in css
    assert css.index('.brt-scope { display: grid;') < css.index('@media (max-width: 900px) { .brt-scope {')


def test_hotspots_consecutive_and_clustered_issues_come_before_the_nq_prioritization_with_its_choice():
    items = bundle_report_templates._normalize_items('non_qualified_calls', [
        {'key': 'summary'}, {'key': 'prioritization', 'components': {'queue': True, 'hotspots': False, 'issues': True}}])
    keys = [item['key'] for item in items]
    assert keys.index('clusters') == keys.index('prioritization') - 1
    clusters = next(item for item in items if item['key'] == 'clusters')
    assert clusters['components'] == {'hotspots': False, 'consecutive': True, 'issues': True}
    assert set(next(item for item in items if item['key'] == 'prioritization')['components']) == {'queue', 'rules', 'kpis'}


def test_sub_modules_repeated_for_areas_are_generated_for_each_area_and_composed_one_after_another(client, monkeypatch):
    # Ticket #202: each sub-module can be repeated for named areas (National, London…), each time with the Regions,
    # Clusters and Cities of the area; the section shows each area after a transition named after it.
    login(client)
    selections = []

    def network_summary(selection, export_kind, destination, components=None, compose=True, theme=None):
        selections.append((selection['regions'], selection['cities'], components))
        place = ', '.join(selection['cities']) or 'Nationwide'
        Path(destination).write_bytes(_deck(lambda presentation: _small_table(presentation, f'Network Snapshot {place}', 'snapshot')))
        return {}

    monkeypatch.setattr(core, 'write_network_insights_summary', network_summary)
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.document_pdf', lambda content, suffix: b'%PDF-1.4')
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.pdf_page_images', lambda pdf, dpi, pages=None: [PNG])
    monkeypatch.setattr(bundle_report_templates, 'compose_word', lambda *args, **kwargs: (
        packed_component_document([PackItem('heading1', 'Network Insights')]), []))
    definition = bundle_report_templates.normalize_definition({
        'filters': {'nr_mode': 'NSA', 'regions': ['Vendor A']},
        'areas': [{'name': 'National'}, {'name': 'London', 'cities': ['London']}, {'name': 'Unused', 'cities': ['Leeds']}]})
    for section in definition['sections']:
        section['enabled'] = section['key'] == 'network_insights'
        for item in section['items']:
            item['enabled'] = item['key'] == 'snapshot'
            if 'components' in item:
                item['components'] = {key: key == 'snapshot' for key in item['components']}
            if item['key'] == 'snapshot':
                item['areas'] = ['National', 'London', 'Gone']
    saved = bundle_report_templates.normalize_definition(definition)
    assert next(item for item in saved['sections'][1]['items'] if item['key'] == 'snapshot')['areas'] == ['National', 'London']
    _run_id, opened = _generated(client, definition, 'Areas', refresh=True)
    assert opened['run']['status'] == 'completed', opened
    # Each area replaces the Regions, Clusters and Cities of the common filters; the unused area is not generated.
    assert [(regions, cities) for regions, cities, _components in selections] == [([], []), ([], ['London'])]
    titles = [item['title'] for item in opened['report']['outline']]
    assert titles[1:5] == ['Network Snapshot · National', 'Network Snapshot Nationwide',
                           'Network Snapshot · London', 'Network Snapshot London']
    assert any('Areas: National, London' in line for line in bundle_report_templates.section_lines(
        next(section for section in saved['sections'] if section['key'] == 'network_insights')))
    changes = bundle_report_templates.definition_changes({}, saved)
    assert 'Areas: +London (Cities: London)' in changes and 'Areas: +National (The whole country)' in changes


def test_the_methodology_impact_is_generated_only_when_the_latest_campaign_changes_methodology(client, monkeypatch, tmp_path):
    # Ticket #202: a Scoring section shows the Methodology Impact only when its latest campaign has another methodology
    # than the campaign before it (the same tests scored with both).
    from src.modules.scoring import scoring_impact, saved_scorings
    from src.modules.scoring import scoring_impact_exports

    def options(methodologies):
        entries = [{'value': value, 'label': value, 'flex': False, 'methodology_id': method, 'methodology_name': method.upper()}
                   for value, method in methodologies]
        earlier = next((entry for entry in entries[1:] if entry['methodology_id'] != entries[0]['methodology_id']), entries[1])
        return {'nr_modes': ['NSA'], 'campaigns': {'NSA': entries},
                'by_nr_mode': {'NSA': {'campaign_b': entries[0]['value'], 'campaign_a': earlier['value']}}}

    asked = []
    monkeypatch.setattr(saved_scorings, 'get_saved_scoring', lambda repository, saved_id: {'id': saved_id})
    monkeypatch.setattr(scoring_impact, 'prepare_impact', lambda repository, saved, selection: asked.append(selection) or {'key': 'k'})
    monkeypatch.setattr(scoring_impact, 'read_impact', lambda repository, key: {'scorings': {'best_network': {}}})
    monkeypatch.setattr(scoring_impact, 'read_maps', lambda repository, key: None)
    monkeypatch.setattr(scoring_impact_exports, 'export_impact_powerpoint', lambda *args, **kwargs: b'impact-deck')
    monkeypatch.setattr('src.modules.scoring.scoring_export_panels.load_export_panels', lambda repository: {
        'impact': {'changes': {'exportable': True, 'operators': 'all'}}})
    definition = bundle_report_templates.normalize_definition({})
    section = next(item for item in definition['sections'] if item['key'] == 'scoring')
    generator = bundle_report_templates.SectionGenerator(core, core.repository, None, definition, tmp_path)

    for methodologies, generated in (([('26-Q3', 'b'), ('26-Q2', 'a')], True), ([('26-Q4', 'b'), ('26-Q3', 'b'), ('26-Q2', 'a')], False)):
        monkeypatch.setattr(scoring_impact, 'impact_options', lambda repository, saved, methodologies=methodologies: options(methodologies))
        deck = bundle_report_templates.SectionDeck('scoring', '', [], decks=[(None, b'scoring')])
        generator.methodology_impact(deck, {'id': 7}, section, 'NSA')
        assert (('impact', b'impact-deck') in deck.decks) is generated
    assert asked == [{'mode': 'campaigns', 'nr_mode': 'NSA', 'campaign_a': '26-Q2', 'campaign_b': '26-Q3'}]
    assert deck.lines == ['Methodology Impact: 26-Q4 keeps the methodology of the campaign before it']
    # Reports saved before the Methodology Impact keep it unchecked; new ones have it checked.
    saved = bundle_report_templates.normalize_definition({'sections': [{'key': 'scoring', 'items': [{'key': 'charts'}]}]})
    assert [item['enabled'] for item in saved['sections'][0]['items'] if item['key'] == 'impact'] == [False]
    assert [item['enabled'] for item in section['items'] if item['key'] == 'impact'] == [True]


def test_slides_written_by_hand_open_and_close_the_report_and_travel_with_it(client, monkeypatch):
    # Ticket #202: decks of slides written by hand (an executive summary, conclusions) are uploaded once, inserted after
    # the cover or at the end of the report, each a part of its own, and travel with the report in its export.
    login(client)
    monkeypatch.setattr(core, 'write_network_insights_summary', lambda selection, export_kind, destination, **kwargs: Path(destination).write_bytes(
        _deck(lambda presentation: _small_table(presentation, 'Network Snapshot', 'snapshot'))) and {})
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.document_pdf', lambda content, suffix: b'%PDF-1.4')
    monkeypatch.setattr('src.modules.reporting.pptx_to_docx.pdf_page_images', lambda pdf, dpi, pages=None: [PNG])
    monkeypatch.setattr(bundle_report_templates, 'compose_word', lambda *args, **kwargs: (
        packed_component_document([PackItem('heading1', 'Network Insights')]), []))
    summary = _deck(lambda presentation: _small_table(presentation, 'Executive summary', 'summary'))
    refused = client.post('/api/reporting/bundle-report-template/slides', files={'file': ('notes.txt', b'hello', 'text/plain')})
    assert refused.status_code == 400
    uploaded = client.post('/api/reporting/bundle-report-template/slides', files={'file': ('Summary.pptx', summary, 'application/octet-stream')})
    assert uploaded.status_code == 200, uploaded.text
    stored = uploaded.json()
    assert stored['slides'] == 1 and stored['titles'] == ['Executive summary']
    definition = bundle_report_templates.normalize_definition({
        'filters': {'nr_mode': 'NSA'},
        'slides': [{'sha256': stored['sha256'], 'title': 'Executive summary', 'file_name': 'Summary.pptx', 'place': 'start'},
                   {'sha256': stored['sha256'], 'title': 'Conclusions', 'file_name': 'Summary.pptx', 'place': 'end', 'divider': False},
                   {'sha256': 'x' * 64, 'title': 'Not a hash'}]})
    assert [item['title'] for item in definition['slides']] == ['Executive summary', 'Conclusions']
    for section in definition['sections']:
        section['enabled'] = section['key'] == 'network_insights'
        for item in section['items']:
            item['enabled'] = item['key'] == 'snapshot'
            if 'components' in item:
                item['components'] = {key: key == 'snapshot' for key in item['components']}
    _run_id, opened = _generated(client, definition, 'Hand-written', refresh=True)
    assert opened['run']['status'] == 'completed', opened
    titles = [item['title'] for item in opened['report']['outline']]
    assert titles[:5] == ['Hand-written', 'Executive summary', 'Executive summary', 'Network Snapshot',
                          'Executive summary']
    assert 'Slides: +Executive summary (After the cover, included)' in bundle_report_templates.definition_changes({}, definition)
    # The export carries the deck; imported where it is missing, the report finds it again.
    entry = next(item for item in bundle_report_templates.export_entries(core.repository) if item['name'] == 'Hand-written')
    assert list(entry['slide_files']) == [stored['sha256']]
    with core.repository.connection() as connection:
        connection.execute(f'DELETE FROM {bundle_report_templates.BUNDLE_REPORT_TEMPLATE_SLIDES_TABLE}')
    assert bundle_report_templates.report_slides_content(core.repository, stored['sha256']) is None
    bundle_report_templates.import_entries(core.repository, [entry], 'super', bundle_report_templates.workspace_designs(core.repository))
    assert bundle_report_templates.report_slides_content(core.repository, stored['sha256']) == summary


def test_a_scoring_section_calculates_only_what_it_shows(client, monkeypatch, tmp_path):
    # Ticket #202: a section (or a repetition for an area) without Country Areas, Scoring Trends, Summary or Points Lost
    # does not calculate them, nor waits for the Points Lost Map.
    from types import SimpleNamespace

    asked = []
    monkeypatch.setattr(bundle_report_templates, 'complete_campaign_cdrs', lambda repository, nr_mode, campaigns: ([1, 2, 3], []))
    monkeypatch.setattr(bundle_report_templates, 'resolve_campaign_filter', lambda repository, nr_mode, campaigns: ['UK_Q3_2026'])
    fake_core = SimpleNamespace(build_scoring_report_document=lambda repository, base, report, username: asked.append((base, report)) or (b'deck', 'x.pptx', {}))
    definition = bundle_report_templates.normalize_definition({})
    section = next(item for item in definition['sections'] if item['key'] == 'scoring')
    for shown, parts, points_loss in ((['charts'], {'country_areas': False, 'trends': False}, False),
                                      (['charts', 'trends', 'points'], {'country_areas': False}, True),
                                      (['summary'], {}, True)):
        chosen = {**section, 'items': [{**item, 'enabled': item['key'] in shown} for item in section['items'] if item['key'] in shown]}
        bundle_report_templates.SectionGenerator(fake_core, core.repository, SimpleNamespace(username='super'), definition, tmp_path).scoring(chosen)
        base, report = asked[-1]
        area = report['scenarios'][0]['area_summary']
        assert {part: area[part] for part in ('country_areas', 'trends') if part in area} == parts
        assert base['points_loss'] is points_loss


def test_what_the_reports_generated_in_advance_record_is_the_systems_on_behalf_of_their_owner(client):
    # Ticket #244: a report generated in advance is built with the rights of its owner, but its owner did nothing: the
    # PPT Designs it exports and the rest it records are the system's, the owner named in their details.
    from src.modules.core.repository import app_events_on_behalf_of

    repository = core.repository
    with app_events_on_behalf_of('EJAITUR'):
        repository.add_log('EJAITUR', 'export_design_ppt', json.dumps({'design_id': 'd1'}))
        repository.try_add_log('ejaitur', 'export_word', 'plain text')
        repository.add_log('EUSER02', 'save_filter', '{}')
        repository.add_log('system', 'report_pregenerated', '{}')
    repository.add_log('EJAITUR', 'export_design_ppt', json.dumps({'design_id': 'd2'}))
    events = {row['action'] + ':' + str(row['username']): row['details'] for row in repository.list_logs(limit=10)}
    assert json.loads(events['export_design_ppt:system']) == {'design_id': 'd1', 'on_behalf_of': 'EJAITUR'}
    assert events['export_word:system'] == 'plain text (on behalf of EJAITUR)'
    assert 'save_filter:EUSER02' in events and 'report_pregenerated:system' in events
    # Outside the work done on behalf of the user, the user's own events stay theirs.
    assert json.loads(events['export_design_ppt:EJAITUR']) == {'design_id': 'd2'}


def test_quarterly_bundle_generates_each_main_city_and_http_test(client, tmp_path):
    from src.modules.core import starter_content
    from src.modules.e2e_analysis.performance import TESTS

    login(client)
    repository = core.repository
    repository.set_workspace_state(starter_content.QUARTERLY_REPORT_KEY, '')
    assert starter_content._seed_quarterly_report(repository, 'system') == 1
    assert starter_content._seed_quarterly_report(repository, 'system') == 0
    report = next(item for item in bundle_report_templates.list_favourites(repository)
                  if item['name'] == 'E2E NetCheck BMP Report · Main Cities')
    section, = bundle_report_templates.enabled_sections(report['definition'])
    assert report['definition']['filters']['nr_mode'] == 'NSA+SA'
    assert bundle_report_templates.report_labels(report['definition'])['nr_mode'] == 'NSA & SA'
    guide = client.get('/api/reporting/design-repetitions', params={'design': section['items'][0]['key']})
    assert guide.status_code == 200 and any('e2e6 ·' in slide for slide in guide.json()['slides'])
    assert any(item['id'] == 'e2e6' and item['charts'][0] == 'Throughput (Mbps)' for item in guide.json()['choices'])
    assert section['items'][0]['key'] in bundle_report_templates.workspace_designs(repository)
    portable = json.loads(bundle_report_templates.export_favourites_document(repository))
    assert 'iteration' in json.dumps(portable)
    cities = ['London', 'Leeds']
    repository.set_main_cities(cities)
    rows = ['Operator,City,Mean_Data_Rate,Test_Name,Test_Start_Time,Test_Result,RAT,Campaign,Transfer_Duration,TCP_RTT_Service_Access_Delay,DNS_Service_Access_Delay,G_Level_1,G_Level_2']
    for city in [*cities, 'Bristol']:
        for test in TESTS:
            for n in range(3):
                rows.append(f'EE,{city},{n+1},{test},2026-09-01,Completed,LTE,UK_Q3_2026,2,1,1,Drive,City')
    upload = client.post('/datasets-analysis/upload', data={'dataset_kinds': 'data'}, files={
        'dataset_files': ('sample.csv', BytesIO(('\n'.join(rows)+'\n').encode()), 'text/csv')})
    assert upload.status_code == 200
    sa_rows = [rows[0], *(line.replace('UK_Q3_2026', 'UK_Q3_SA_2026') for line in rows if ',London,' in line)]
    upload = client.post('/datasets-analysis/upload', data={'dataset_kinds': 'data'}, files={
        'dataset_files': ('sample_SA.csv', BytesIO(('\n'.join(sa_rows)+'\n').encode()), 'text/csv')})
    assert upload.status_code == 200
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and any(repository.get_dataset(i)['status'] != 'ready' for i in (1, 2)):
        time.sleep(.05)
    before = core.design_reporting.list_designs(repository)
    result = bundle_report_templates.build_report(core, repository, core.SessionUser(username='super', role='super-admin'),
                                                   report['definition'], 'powerpoint', tmp_path)
    assert not result.warnings
    ppt = Presentation(BytesIO(result.powerpoint))
    titles = [' '.join(shape.text for shape in slide.shapes if shape.has_text_frame) for slide in ppt.slides]
    for city in cities:
        for test in TESTS:
            assert any(test in title and city in title for title in titles), titles
    assert not any('Bristol' in title or 'TCP by' in title or '{Cities}' in title for title in titles)
    assert sum('Radio technology' in title for title in titles) == 6
    london = [t for t in titles if 'London' in t and 'Transfer performance' in t and 'FDFS HTTP DL ST' in t]
    assert len(london) == 1
    assert london[0].index('NSA · Throughput') < london[0].index('SA · Throughput', london[0].index('NSA · Throughput') + 4)
    assert 'NSA vs SA · Throughput' in london[0]
    assert not any('Leeds' in t and 'NSA vs SA' in t for t in titles)
    assert core.design_reporting.list_designs(repository) == before


def test_quarterly_design_import_matches_previous_names_in_both_directions():
    from src.modules.reporting.bundle_report_templates import match_designs

    current = 'E2E - NetCheck BMP Report'
    for previous in ('UK - NetCheck E2E BMP Report', 'NetCheck E2E Quarterly'):
        for source, target in ((previous, current), (current, previous)):
            item = {'key': 'source', 'label': source, 'enabled': True}
            match_designs([item], {'destination': (target, 'NSA+SA')}, 'NSA+SA')
            assert item['key'] == 'destination'


def test_quarterly_repetition_uses_configured_fields_and_filters():
    import pandas as pd
    from src.modules.cdr_analysis.cdr_reporting import parse_catalog_csv
    from src.modules.ppt_designer.bundle_pages import paginate

    entries = parse_catalog_csv((TEMPLATE.parents[1] / 'ppt-templates/E2E - NetCheck BMP Report.csv').read_bytes())
    entries = [e for e in entries if e.slide == 6]
    frame = pd.DataFrame([dict(Operator=op, CustomField=vendor, Test_Name='FDFS HTTP DL ST',
                               Test_Result='Completed', Campaign=f'UK_Q{q}_2026')
                          for op, vendor in [('A','X'), ('B','Y')] for q in (1, 2, 3)])
    options = bundle_report_templates._normalize_options('designs', {'iteration': {
        'separate': True, 'filters': 'Operator = B',
        'rules': [{'fields': ['CustomField'], 'campaigns': 'both'}]}})
    frames = {'data': {'NSA': frame, 'SA': frame}}
    pages = paginate(entries, frames, options['iteration'])
    assert len(pages) == 16
    assert all('CustomField = Y' in row.filters and 'UK_Q1' not in row.filters for row in pages)
    assert 'UK_Q2' not in pages[0].filters and 'UK_Q2' in pages[8].filters
    assert 'NR Mode IN (NSA)' in pages[0].filters and 'NR Mode IN (SA)' in pages[4].filters
    options['iteration']['compare_modes'] = True
    compared = paginate(entries, frames, options['iteration'])
    assert len(compared) == 24
    assert 'NSA vs SA' in compared[8].slide_subtitle and 'NR Mode' in compared[8].columns_split
    assert 'NR Mode IN' not in compared[8].filters
    assert 'NSA vs SA' in compared[20].slide_subtitle
    options['iteration'].update(filters='', separate=False, rules=[])
    assert paginate(entries, frames, options['iteration'])[0].filters == entries[0].filters


def test_quarterly_grid_keeps_vendors_as_series_and_aligns_modes():
    import pandas as pd
    from src.modules.cdr_analysis.cdr_reporting import parse_catalog_csv
    from src.modules.ppt_designer.bundle_pages import paginate

    entries = parse_catalog_csv((TEMPLATE.parents[1] / 'ppt-templates/E2E - NetCheck BMP Report.csv').read_bytes())
    config = json.loads((TEMPLATE.parents[1] / 'bundle-report-template-favourites/netcheck-e2e-quarterly.json').read_text())
    plan = bundle_report_templates.enabled_sections(bundle_report_templates.normalize_definition(config['definition']))[0]['options']['iteration']
    frame = pd.DataFrame([dict(Operator=op, Vendor=vendor, Test_Name='FDFS HTTP DL ST', Test_Result='Completed',
                               Campaign=f'UK_Q{q}_2026', G_Level_1='Drive', G_Level_2='City')
                          for op in ('A','B','C','D') for vendor in ('Ericsson', 'Mixed (other)', 'X,Y') for q in (3,4)])
    pages = paginate([e for e in entries if e.slide == 6],
                     {'data': {'NSA': frame, 'SA': frame[frame.Operator != 'D']}}, plan)
    assert len({e.slide for e in pages}) == 1
    assert len(pages) == 10
    assert all('Vendor =' not in e.filters and 'Vendor IN' not in e.filters and 'UK_Q3' not in e.filters for e in pages)
    assert all('Vendor' in e.columns_split for e in pages)
    assert [json.loads(e.format)['place'] for e in pages] == [0,1,2,3,4,5,6,8,9,10]



def test_combined_bundle_common_mode():
    b = bundle_report_templates
    legacy = {'filters': {'nr_mode': 'NSA'}, 'sections': [
        {'key': 'designs', 'enabled': True, 'options': {'iteration': {'mode': 'NSA+SA'}}}]}
    report = b.normalize_definition(legacy)
    assert b.report_labels(report)['nr_mode'] == 'NSA & SA'
    sections = [{'key': 'designs'}, {'key': 'dataset_analysis'}, {'key': 'scoring', 'options': {'nsa_vs_sa': True}}]
    assert [scope['filters']['nr_mode'] for _, scope, _ in b.section_runs(report, sections)] == [
        'NSA+SA', 'NSA', 'SA', 'NSA+SA']
    for mode in ('SA', 'NSA', 'NSA+SA'):
        report['filters']['nr_mode'] = mode
        assert b.normalize_definition(json.loads(json.dumps(report)))['filters']['nr_mode'] == mode


def test_combined_bundle_stale_revision_cannot_replace_both_modes(client):
    login(client)
    b = bundle_report_templates
    repo = core.repository
    item = b.save_favourite(repo, None, 'Revision check', {'filters': {'nr_mode': 'NSA+SA'}}, 'system')
    with pytest.raises(ValueError, match='changed since'):
        b.save_favourite(repo, item['id'], item['name'], {}, 'system', revision='outdated')
    saved = b.get_favourite(repo, item['id'])
    assert saved['definition']['filters']['nr_mode'] == 'NSA+SA'
    b.save_favourite(repo, item['id'], item['name'], saved['definition'], 'system', revision=saved['updated_at'])


def test_bundle_consecutive_transitions_keep_city_and_context():
    b = bundle_report_templates
    def content(presentation):
        _small_table(presentation, 'KPI', 'data')

    parts = [('item', data) for area in ('North', 'South') for data in (
        b.area_transition(TEMPLATE, 'Results · ' + area, 'Cities: ' + area),
        b.area_transition(TEMPLATE, 'Results', 'Both modes'), _deck(content))]
    section = b.SectionDeck('designs', 'Designer', [], decks=parts)
    ppt, outline, covers = b.compose_powerpoint(TEMPLATE, 'Report', '', [], [section], {})
    assert covers == [0] and len(outline) == 6
    pages = Presentation(BytesIO(ppt))
    for index, area, number in [(1, 'North', '01'), (3, 'South', '02')]:
        texts = [shape.text for shape in pages.slides[index].shapes if shape.has_text_frame]
        assert number in texts and any(area in text for text in texts) and 'Both modes' in texts


def test_bundle_curves_sharing_a_colour_have_distinct_legend_keys():
    from types import SimpleNamespace
    from src.modules.ppt_designer.bundle_pages import distinguish_categories
    series = [dict(key=['A', name], colour='#FF0000', legend_name=name) for name in ('east', 'west')]
    items = [dict(label=s['legend_name']) for s in series]
    distinguish_categories(dict(series=series, legend=dict(items=items)),
                           SimpleNamespace(chart_type='CDF Line', columns_split='Operator × Gateway'))
    assert len({s['colour'] for s in series}) == 2
    assert [s['colour'] for s in series] == [i['colour'] for i in items]


def test_bundle_curves_share_gateway_colours_across_modes_and_row_splits():
    from types import SimpleNamespace
    from src.modules.ppt_designer.bundle_pages import distinguish_categories
    styles = {}
    def draw(routes, mode):
        curves = [dict(key=['A', route, mode], colour='#FF0000', legend_name=route) for route in routes]
        items = [dict(label=route) for route in routes]
        payload = dict(series=curves, legend=dict(items=items), dimensions=[['Operator'], ['Gateway'], ['NR Mode']])
        distinguish_categories(payload, SimpleNamespace(chart_type='CDF Line', rows_split='Operator',
                                                        columns_split='Gateway × NR Mode'), styles)
        assert [c['colour'] for c in curves] == [i['colour'] for i in items]
        return {c['legend_name']: c['colour'] for c in curves}

    nsa = draw(['one', 'two', 'three'], 'NSA')
    sa = draw(['three', 'one'], 'SA')
    assert len(set(nsa.values())) == 3 and all(nsa[k] == v for k, v in sa.items())
