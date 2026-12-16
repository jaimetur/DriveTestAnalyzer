"""E2E Analysis: its sub-modules over the Smart Orchestrator Logs and the TMA fields of the CDR tests."""
import json

import pandas as pd
import pytest

import src.DriveTestAnalyzer as core
from src.modules.cdr import cdr_store, tma_logs
from src.modules.core.repository import local_now_iso
from src.modules.e2e_analysis import e2e_analysis
from src.modules.smart_orchestrator import logs
from tests.cdr.test_tma_logs import add_tma, add_data_cdr as add_tma_cdr


@pytest.fixture(autouse=True)
def plenty_of_disk_space(monkeypatch):
    monkeypatch.setattr(cdr_store, 'free_space', lambda path: 1024 ** 4)


def login(client):
    client.cookies.clear()
    assert client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False).status_code == 303


def data_cdr(tmp_path):
    source = tmp_path / 'data.csv'
    source.write_text('test source', encoding='utf-8')
    rows = pd.DataFrame({'JOIN_ID': ['J1', 'J2', 'J3'], 'Operator': ['EE', 'EE', 'O2 (UK)'],
                         'Campaign': ['UK_Q3_2026', 'UK_Q3_2026', 'UK_Q3_2026']})
    dataset_id, _ = core.repository.add_dataset('data.csv', str(source), 'super')
    core.repository.replace_dataset_rows(dataset_id, rows)
    core.repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind='data', nr_mode='NSA',
                                           row_count=len(rows), column_count=len(rows.columns), processed_at=local_now_iso())
    return dataset_id


def so_dataset(tmp_path):
    second = pd.Timestamp('2026-09-01 10:00:00')
    rows = [{'JOIN_ID': 'J1', 'SO_Direction': 'DL', 'SO_Time': second + pd.Timedelta(seconds=index), 'SO_Latitude': 51.5,
             'SO_Longitude': -0.1, 'SO_LTE_NetPDSCHThroughputKbps_01': 100000.0, 'SO_LTE_NetPDSCHThroughputKbps_02': 50000.0,
             'SO_NR_NetPDSCHThroughputKbps_01': 300000.0 if index else None, 'SO_LTE_RSRP_01': -90.0} for index in range(3)]
    path = tmp_path / 'so.parquet'
    logs.write_source(pd.DataFrame(rows), path)
    dataset_id, _ = core.repository.add_dataset('so', str(path), 'super')
    core.repository.update_dataset_profile(dataset_id, dataset_kind=logs.KIND, status='ready', progress=100,
                                           summary_json=json.dumps({'so': {'seconds_kept': 3}}))


def test_the_smart_orchestrator_view_gives_coverage_kpis_carriers_and_every_second_of_a_test(client, tmp_path):
    data_cdr(tmp_path)
    so_dataset(tmp_path)
    view = e2e_analysis.smart_orchestrator_view(core.repository, [], [], 'j1')
    assert (view['tests'], view['enriched'], view['seconds']) == (3, 1, 3)
    assert {(row['operator'], row['tests'], row['enriched']) for row in view['coverage']} == {('EE', 2, 1), ('O2', 1, 0)}
    kpi = view['kpis'][0]
    # 150 Mbps of LTE each second, and 300 more of NR in 2 of them: 350 on average.
    assert (kpi['operator'], kpi['direction'], kpi['throughput'], kpi['nr_share'], kpi['lte_rsrp']) == ('EE', 'DL', 350.0, 66.7, -90.0)
    assert [value['mbps'] for value in view['carriers'][0]['values']] == [100.0, 50.0, 200.0]
    detail = view['detail']
    assert detail['seconds'] == 3 and detail['paths']['total'].startswith('M') and detail['route'][0] == [51.5, -0.1]
    # The selection leaves the other operators out.
    assert e2e_analysis.smart_orchestrator_view(core.repository, [], ['O2 (UK)'])['seconds'] == 0


def test_the_tma_view_gives_the_matching_and_the_core_network_kpis(client, tmp_path):
    add_tma(tmp_path)
    cdr = add_tma_cdr(tmp_path)
    tma_logs.fill_dataset(core.repository, cdr, 'data')
    view = e2e_analysis.tma_view(core.repository, [], [])
    assert (view['tests'], view['matched'], view['sources']) == (4, 2, ['PCG'])
    pcg = view['pcg']
    assert pcg['by_cdr'][0]['matched'] == 2 and pcg['buckets'][1]['tests'] == 1
    assert pcg['nodes'][0]['node'] == 'cPCGGR01' and pcg['operators'][0]['irtt_server'] == 30.0
    # Without AMF or SMF exports, their sections are not shown.
    assert view['amf'] is None and view['smf'] is None and view['dra'] is None


def test_the_page_has_its_four_sub_modules(client, tmp_path):
    login(client)
    data_cdr(tmp_path)
    so_dataset(tmp_path)
    page = client.get('/e2e-analysis?tab=smart-orchestrator').text
    assert 'Smart Orchestrator' in page and 'TMA Logs' in page and 'ETNA KPIs' in page and 'TWAMP' in page
    assert 'Not available yet' in page and 'e2-loading' in page and 'Data Sources &amp; Statistics' in page
    assert 'Each Second By Operator And Direction' not in page
    assert 'Each Second By Operator And Direction' in client.get('/e2e-analysis?tab=smart-orchestrator&panels=true').text
    assert 'No TMA Logs yet' in client.get('/e2e-analysis?tab=tma-logs&panels=true').text
    assert 'ETNA KPIs: not available yet' in client.get('/e2e-analysis?tab=etna-kpis').text
    detail = client.get('/e2e-analysis?tab=smart-orchestrator&test=J1').text
    assert 'Every Second Of A Test' in detail and 'class="e2e-series"' in detail


def test_performance_dashboard_and_reusable_report(client, tmp_path):
    from src.modules.cdr_analysis.cdr_reporting import catalog_chart_payload
    from src.modules.ppt_designer.design_slides import entries_from_slides
    login(client)
    dataset_id = data_cdr(tmp_path)
    so_dataset(tmp_path)
    frame = pd.DataFrame({
        'JOIN_ID': ['J1', 'J2', 'J3'], 'Operator': ['EE', 'EE', '3'], 'Campaign': ['UK_Q3_2026'] * 3,
        'Test_Name': ['FDFS HTTP DL ST'] * 3, 'Test_Result': ['Completed'] * 3,
        'Mean_Data_Rate': [20, 40, 100], 'Transfer_Duration': [3, 2, 1], 'city': ['London', 'London', 'Leeds'],
        'TMA_PCG_ME': ['A', None, 'B'], 'TMA_PCG_DL_TCP_Segments': [10, None, 0],
        'TMA_PCG_RTX_DL_TCP_Segments': [1, None, 0], 'NR_PCell_SINR_Avg': [10, 20, 5],
    })
    core.repository.replace_dataset_rows(dataset_id, frame)
    page = client.get('/e2e-analysis').text
    assert 'aria-expanded="true" aria-controls="ep-controls"' in page and '<div id="ep-controls">' in page
    advanced = page.split('<details id="ep-advanced">', 1)[1].split('</details>', 1)[0]
    assert 'id="ep-settings"' in advanced and 'id="ep-extra"' in advanced and '<details' not in advanced
    assert 'id="ep-loading"' in page and '<progress aria-labelledby="ep-loading-label">' in page
    assert page.index('id="ep-http"') < page.index('id="ep-https"') < page.index('id="ep-udp"')
    assert page.index('id="ep-udp"') < page.index('id="ep-ping"') < page.index('id="ep-streaming"')
    assert 'Video Streaming' in page
    assert page.index('id="ep-streaming"') < page.index('id="ep-browsing"') < page.index('id="ep-interactivity"') < page.index('id="ep-city-drive"')
    assert 'Performance Dashboards' in page and page.count('data-guide=') == 8
    assert 'Export PowerPoint' in page and 'Save and edit' not in page and 'ep-explorer' in page
    assert client.get('/api/e2e-analysis/options').json()['city'] == ['Leeds', 'London']
    url = '/api/e2e-analysis/performance/'
    selection = {'filters': {'city': ['London'], 'NR Mode': ['NSA']}}
    view = client.post(url + 'view', json=selection).json()
    assert view['counts']['PCG'] == 1 and view['count'] == 2
    assert not view['rows']
    assert view['operators'] == 1 and len(view['reference']) == 8
    ratio = next(c['index'] for c in view['charts'] if c['keys'] == ['TMA_DL_Segment_Ratio'])
    subset = dict(selection, sample_chart=ratio)
    samples = client.post(url + 'samples', json=subset).json()
    assert samples['count'] == 1 and samples['rows'][0]['JOIN_ID'] == 'J1'
    assert client.post(url + 'detail', json=subset).json()['JOIN_ID'] == 'J1'
    assert 'J2' not in client.post(url + 'csv', json=subset).text
    assert client.post(url + 'samples', json=dict(selection, sample_chart=999)).status_code == 422
    radio = client.post(url + 'view', json=dict(selection, view='Radio & Core Correlation')).json()
    assert any(c['keys'] == ['NR_PCell_SINR_Avg', 'Mean_Data_Rate'] and c['series'] for c in radio['charts'])
    assert any(c['keys'] == ['TMA_DL_Segment_Ratio'] and c['series'] for c in view['charts'])
    no_pcg = client.post(url + 'view', json={'filters': {'city': ['London']}, 'search': 'J2',
                                              'view': 'Core Network', 'split': 'TMA_PCG_ME'}).json()
    assert no_pcg['split'] == 'Operator'
    assert no_pcg['tma_count'] == 0
    assert not any(c['series'] for c in no_pcg['charts'])
    matched = client.post(url + 'view', json=dict(selection, view='Core Network')).json()
    assert matched['tma_count'] == 1
    assert any(c['keys'] == ['TMA_DL_Segment_Ratio'] and c['series'] for c in matched['charts'])
    explore = dict(selection, view='Test Explorer', order='fast')
    listed = client.post(url + 'view', json=explore).json()
    assert [row['JOIN_ID'] for row in listed['rows']] == ['J2', 'J1']
    assert client.post(url + 'detail', json=explore).json()['JOIN_ID'] == 'J2'
    assert client.post(url + 'view', json=dict(explore, search='j1')).json()['count'] == 1
    assert view['charts'][0]['series'][0]['percentiles'][3] == 30
    assert not view['charts'][2]['series']
    assert client.post(url + 'detail', json=selection).json()['radio']['seconds'] == 3
    assert client.post(url + 'view', json=dict(selection, fingerprint='stale')).status_code == 409
    assert client.post(url + 'view', json={'split': 'invalid'}).status_code == 422
    assert client.post(url + 'view', json={'population': 'ETNA'}).json()['count'] == 0
    assert client.post(url + 'view', json={'split': 'TMA_PCG_ME'}).json()['count'] == 3
    scatter = client.post(url + 'view', json=dict(selection, view='Radio & Core Correlation')).json()
    assert scatter['charts'][3]['series'][0]['rho'] == 1
    comparison = dict(view='Radio & Core Correlation', split='Campaign', charts=[3])
    panels = client.post(url + 'view', json=comparison).json()['charts'][3]['series']
    assert len({s['operator'] for s in panels}) == 2
    assert sorted(s['n'] for s in panels) == [1, 2]
    preview = client.post(url + 'preview', json=comparison).json()['slides']
    assert len({slide['title'] for slide in preview if 'Correlation' in slide['title']}) == 2
    assert 'J3' not in client.post(url + 'csv', json=selection).text
    from src.modules.e2e_analysis import performance
    request = performance.Selection(**selection, report=performance.FULL)
    data, _, coverage = performance.load(core.repository, request, extra=performance.DESIGN)
    definition = performance.design(data, request, coverage)
    assert client.post(url + 'design', json=selection).status_code == 404
    entries = entries_from_slides(definition['own_slides'])
    assert any('London' in e.slide_title for e in entries)
    assert not any('Leeds' in e.slide_title or 'ETNA_' in e.kpi for e in entries)
    first = next(e for e in entries if e.kpi == 'Mean_Data_Rate')
    assert catalog_chart_payload(frame, first)['type'] != 'empty'
    ratio = next(e for e in entries if e.kpi == 'TMA_DL_Segment_Ratio')
    assert catalog_chart_payload(frame, ratio)['type'] != 'empty'
    scatter_ratio = next(e for e in entries if e.kpi == 'Mean_Data_Rate vs TMA_DL_Segment_Ratio')
    assert catalog_chart_payload(frame.copy(), scatter_ratio)['type'] == 'scatter'
    columns = core.reporting_query_columns('data', [ratio], False)
    assert set(performance.designer_inputs(ratio.kpi)) <= set(columns)
    dashboards = [view for view, charts in performance.VIEWS.items() if charts]
    multi = dict(selection, dashboards=dashboards, charts=[0])
    result = client.post(url + 'preview', json=multi).json()
    counts = {section['view']: section['charts'] for section in result['sections']}
    assert counts['E2E Overview'] == 1 and counts['Core Network'] == 2 and counts['Transport'] == 0
    assert sum(counts.values()) == sum(len(slide['titles']) for slide in result['slides'])
    assert any('DL retransmitted segments (%)' in slide['titles'] for slide in result['slides'])
    assert client.post(url + 'preview', json=dict(selection, dashboards=['Test Explorer'])).status_code == 422


def test_tma_segment_share_keeps_missing_and_zero_denominators_separate():
    from src.modules.e2e_analysis.performance import designer_value
    frame = pd.DataFrame({'TMA_PCG_DL_TCP_Segments': [10, 0, None, 10],
                          'TMA_PCG_RTX_DL_TCP_Segments': [1, 0, 3, 0]})
    assert designer_value(frame, 'TMA_DL_Segment_Ratio').dropna().tolist() == [10, 0]


def test_dashboard_design_exports_a_powerpoint_in_the_job_queue(client):
    import time
    from io import BytesIO
    from zipfile import ZipFile
    from xml.etree import ElementTree

    login(client)
    source = (b'Operator,City,Mean_Data_Rate,Test_Name,Test_Start_Time,Test_Result,Transfer_Duration,Campaign,JOIN_ID,TMA_PCG_DL_TCP_Segments,TMA_PCG_RTX_DL_TCP_Segments,TMA_PCG_UL_TCP_Segments,TMA_PCG_RTX_UL_TCP_Segments\n'
              b'A,London,10,FDFS HTTP DL ST,2026-09-01,Completed,3,Q3,alpha,10,1,20,1\n'
              b'B,London,20,FDFS HTTP DL ST,2026-09-02,Completed,2,Q3,beta,10,2,20,2\n')
    response = client.post('/datasets-analysis/upload', data={'dataset_kinds': 'data'}, files={
        'dataset_files': ('sample.csv', BytesIO(source), 'text/csv')})
    assert response.status_code == 200
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and core.repository.get_dataset(1)['status'] != 'ready':
        time.sleep(0.05)
    assert core.repository.get_dataset(1)['status'] == 'ready'
    selection = {'filters': {'Test_Name': ['FDFS HTTP DL ST'], 'Test_Result': ['Completed']},
                 'report': 'City Performance', 'name': 'Quarterly cities'}
    from src.modules.core.starter_content import DESIGNS_STATE_KEY
    before = core.repository.get_workspace_state(DESIGNS_STATE_KEY)
    built = client.post('/api/e2e-analysis/performance/preview', json=selection)
    assert built.status_code == 200 and built.json()['slides'][1]['charts'] == 2, built.text
    assert 'own_slides' not in built.json()
    queued = client.post('/api/e2e-analysis/performance/export', json=selection)
    assert queued.status_code == 202, queued.text
    while True:
        job = next(j for j in client.get('/api/ppt-designer/ppt-jobs').json()['jobs']
                   if j['id'] == queued.json()['job_id'])
        if job['status'] in {'ready', 'failed'} or time.monotonic() > deadline:
            break
        time.sleep(0.1)
    assert job['status'] == 'ready' and job['charts'] == 2, job
    assert core.repository.get_workspace_state(DESIGNS_STATE_KEY) == before
    path = f"/api/e2e-analysis/exports/{job['id']}"
    assert client.get(path).json()['status'] == 'ready'
    with ZipFile(BytesIO(client.get(path + '?download=true').content)) as ppt:
        assert b'London' in ppt.read('ppt/slides/slide2.xml')

    from src.modules.e2e_analysis.performance import VIEWS
    multi = dict(selection, report='Current Dashboard', view='CDR Performance',
                 dashboards=[view for view, charts in VIEWS.items() if charts])
    planned = client.post('/api/e2e-analysis/performance/preview', json=multi).json()
    assert len(planned['sections']) == 7
    expected = sum(group['charts'] for group in planned['sections'])
    assert expected > 6 and planned['sections'][3]['charts'] == 4, planned
    queued = client.post('/api/e2e-analysis/performance/export', json=multi)
    assert queued.status_code == 202, queued.text
    path = f"/api/e2e-analysis/exports/{queued.json()['job_id']}"
    deadline = time.monotonic() + 40
    while True:
        state = client.get(path).json()
        if state['status'] in {'ready', 'failed'} or time.monotonic() > deadline:
            break
        time.sleep(0.1)
    assert state['status'] == 'ready' and state['rendered'] == expected and not state['missing'], state
    with ZipFile(BytesIO(client.get(path + '?download=true').content)) as ppt:
        for i, slide in enumerate(planned['slides'][1:], 2):
            root = ElementTree.fromstring(ppt.read(f'ppt/slides/slide{i}.xml'))
            assert slide['title'] in ''.join(node.text or '' for node in root.findall('.//{*}t'))
            assert len(root.findall('.//{*}pic')) == slide['charts']
    assert core.repository.get_workspace_state(DESIGNS_STATE_KEY) == before


def test_mapped_filters_merge_aliases_and_keep_raw_design_references(client, tmp_path, monkeypatch):
    from src.modules.mapping.campaign_maps import save_campaign_map
    login(client)
    dataset_id = data_cdr(tmp_path)
    core.repository.replace_dataset_rows(dataset_id, pd.DataFrame({
        'JOIN_ID': ['A', 'B'], 'Operator': ['Alias A', 'Alias B'],
        'Campaign': ['UK_Q3_NSA_2026', 'UK_Q3_SA_2026'], 'Mean_Data_Rate': [20, 40]}))
    url = '/api/e2e-analysis/'
    assert 'Alias A' in client.get(url + 'options').json()['Operator']
    core.repository.replace_operator_mapping_group(None, 'Network A', ['Alias A', 'Alias B'], color='#802222')
    save_campaign_map(core.repository, {'format': 'Wave {quarter} {year}', 'modes_in_label': []})
    options = client.get(url + 'options').json()
    assert options['Operator'] == ['Network A']
    assert options['Campaign'] == ['Wave 3 2026']
    selection = {'filters': {'Operator': options['Operator'], 'Campaign': options['Campaign']}}
    view = client.post(url + 'performance/view', json=selection).json()
    assert view['count'] == 2
    assert view['charts'][0]['series'][0]['label'] == 'Network A'
    assert view['charts'][0]['series'][0]['percentiles'][3] == 30
    exported = []
    monkeypatch.setattr(core.design_reporting, 'queue_e2e', lambda user, definition: exported.append(definition) or 42)
    assert client.post(url + 'performance/export', json=selection).status_code == 202
    design = exported[0]
    assert set(design['filters']['Campaign']) == {'UK_Q3_NSA_2026', 'UK_Q3_SA_2026'}
    assert set(design['filters']['Operator']) == {'Alias A', 'Alias B'}
    assert 'Alias B' in client.post(url + 'performance/csv', json=selection).text
    page = client.get('/e2e-analysis?tab=smart-orchestrator&operator=Alias%20A').text
    assert 'Network A' in page and 'Wave 3 2026' in page and 'e2-art' in page
    assert 'data-mapped-labels' in page and 'data-campaign-preset' in page


def test_campaign_stages_are_distinct_in_source_and_performance_filters(client, tmp_path):
    login(client)
    data_cdr(tmp_path)
    for stage, campaign in [('weekly', 'UK_Q3_2026'), ('daily', 'UK_Q3_2026'), ('final', 'UK_Flex_2026')]:
        path = tmp_path / (stage + '.csv')
        path.write_text('source', encoding='utf-8')
        dataset_id, _ = core.repository.add_dataset(path.name, str(path), 'super')
        frame = pd.DataFrame({'JOIN_ID': [stage], 'Campaign': [campaign], 'Operator': ['EE']})
        core.repository.replace_dataset_rows(dataset_id, frame)
        core.repository.update_dataset_profile(dataset_id, status='ready', dataset_kind='data', cdr_stage=stage,
                                               nr_mode='NSA', row_count=1, column_count=3, processed_at=local_now_iso())
    groups = e2e_analysis.selection_options(core.repository)['groups']
    assert [g['name'] for g in groups] == ['Standard · Final', 'Standard · Weekly', 'Standard · Daily', 'Flex · Final']
    page = client.get('/e2e-analysis?tab=smart-orchestrator').text
    for group, count in zip(groups, [3, 1, 1, 1]):
        assert group['name'] in page
        result = client.post('/api/e2e-analysis/performance/view', json={
            'filters': {'Campaign': group['labels']}, 'view': 'Test Explorer'})
        assert result.json()['count'] == count


def test_presets_count_quarters_once_and_nr_mode_selects_the_cdr(client, tmp_path):
    login(client)
    for quarter, mode, stage in [(1, 'NSA', 'final'), (2, 'NSA', 'final'), (2, 'SA', 'final'),
                                 (3, 'NSA', 'final'), (4, 'SA', 'weekly')]:
        name = f'UK_Q{quarter}_{mode}_2026'
        path = tmp_path / (name + '.csv')
        path.write_text('source', encoding='utf-8')
        dataset_id, _ = core.repository.add_dataset(path.name, str(path), 'super')
        core.repository.replace_dataset_rows(dataset_id, pd.DataFrame({
            'JOIN_ID': [name], 'Campaign': [name], 'Operator': ['EE'], 'Mean_Data_Rate': [quarter]}))
        core.repository.update_dataset_profile(dataset_id, status='ready', dataset_kind='data', cdr_stage=stage,
                                               nr_mode=mode, row_count=1, column_count=4, processed_at=local_now_iso())
    options = e2e_analysis.selection_options(core.repository)
    assert options['campaigns'] == ['26-Q3', '26-Q2', '26-Q1', '26-Q4 · Weekly']
    for tab in ('performance', 'smart-orchestrator'):
        page = client.get('/e2e-analysis?tab=' + tab).text
        assert 'Previous campaign' in page and 'Latest 4 campaigns' in page
        if tab == 'smart-orchestrator':
            assert 'value="@latest-campaign" selected' in page
            assert 'data-e2-campaign="true"' in page
            assert page.index('Latest campaign') < page.index('Latest 2 campaigns')
            cleared = client.get('/e2e-analysis?tab=smart-orchestrator&campaign=').text
            assert 'value="@latest-campaign" selected' not in cleared
        else:
            assert '"campaigns": ["@latest-campaign"]' in page
            assert '"scope":' in page
            manual = client.get('/e2e-analysis?campaign=26-Q2').text
            assert '"campaigns": ["26-Q2"]' in manual
            assert '"campaigns": ["@latest-campaign"]' in client.get('/e2e-analysis').text

    curves = client.post('/api/e2e-analysis/performance/view', json={
        'filters': {'Campaign': ['@latest-2-campaigns']}, 'view': 'CDR Performance',
        'split': 'Campaign', 'by_operator': True}).json()['charts'][0]['series']
    assert {s['campaign']: (s['operator'], s['width']) for s in curves} == {
        '26-Q2': ('EE', 1), '26-Q3': ('EE', 4)}

    def tests(campaign, modes):
        response = client.post('/api/e2e-analysis/performance/view', json={
            'filters': {'Campaign': [campaign], 'NR Mode': modes}, 'view': 'Test Explorer'})
        assert response.status_code == 200, response.text
        return {(r['Campaign'], r['NR Mode']) for r in response.json()['rows']}

    assert tests('26-Q2', ['SA']) == {('26-Q2', 'SA')}
    implicit = client.post('/api/e2e-analysis/performance/view', json={
        'filters': {'Campaign': ['@latest-2-campaigns']}, 'view': 'CDR Performance',
        'split': 'Operator', 'by_operator': True}).json()
    assert implicit['split'] == 'Operator'
    assert [(s['label'], s['n']) for s in implicit['charts'][0]['series']] == [('EE', 3)]
    assert tests('@latest-campaign', ['SA']) == {('26-Q2', 'SA')}
    assert tests('@previous-campaign', ['SA']) == set()
    assert tests('@latest-2-campaigns', []) == {('26-Q2', 'NSA'), ('26-Q2', 'SA'), ('26-Q3', 'NSA')}
    assert tests('@previous-campaign', []) == {('26-Q2', 'NSA'), ('26-Q2', 'SA')}


def test_dashboard_plots_have_one_owner():
    from src.modules.e2e_analysis.performance import VIEWS, axes, chart_kind, source
    seen = set()
    for view, charts in VIEWS.items():
        for chart in charts:
            keys = axes(chart)
            identity = (chart_kind(view, keys), tuple(keys))
            assert identity not in seen, (view, identity)
            seen.add(identity)
            if view == 'Core Network':
                assert any(source(key) == 'TMA' for key in keys)


def test_cdf_auto_scale_trims_only_the_viewport_before_sampling():
    from src.modules.e2e_analysis.performance import scale_cdf
    chart = {'series': [{'_values': [0, *([10] * 199), maximum]} for maximum in (3482000, 8191000)]}
    scale_cdf(chart, 100)
    assert chart['domain'] == [0, 10] and chart['trimmed']
    for line in chart['series']:
        assert len(line['points']) == 100
        assert line['points'][-1] == (10, 200 / 201)
    chart = {'series': [{'_values': [0, 10, 100]}, {'_values': [0, 10, 200]}]}
    scale_cdf(chart, 100)
    assert chart['domain'] == [0, 200] and not chart['trimmed']


def test_gateway_peers_and_handover_selection(client, tmp_path):
    login(client)
    dataset_id = data_cdr(tmp_path)
    core.repository.replace_dataset_rows(dataset_id, pd.DataFrame({
        'Operator': ['EE', 'EE', 'EE', 'VF'], 'Campaign': ['Q3'] * 4, 'Test_Name': ['DL'] * 4,
        'TMA_PCG_ME': ['A', 'B', 'C', 'D'], 'TMA_AMF_Handovers': [1, 1, 0, 1],
        'city': ['London'] * 4, 'RAT': ['NR'] * 4, 'Mean_Data_Rate': [30, 50, 80, 90],
        'NR_Carriers': [2, 2, 3, 2], 'NR_PCell_SINR_Avg': [21, 22, 23, 24],
    }))
    url = '/api/e2e-analysis/performance/'
    query = dict(view='Core Network', filters={'TMA_PCG_ME': ['A']}, handovers=1)
    view = client.post(url + 'view', json=query).json()
    assert view['count'] == 1
    assert {row[2]: row[6] for row in view['pcg']['peers']} == {'Selected': 1, 'Other PCGs': 1}
    assert len(view['pcg']['matched']) == 2
    assert client.post(url + 'view', json=dict(query, handovers=2)).json()['count'] == 0


def test_performance_cascading_choices_follow_other_filters(client, tmp_path):
    login(client)
    dataset_id = data_cdr(tmp_path)
    core.repository.replace_dataset_rows(dataset_id, pd.DataFrame({
        'Test_Name': ['FDFS HTTP DL ST', 'YouTube', 'TikTok', 'Netflix', 'Browser'],
        'Type_of_Test': ['Transfer', 'VideoStreaming', 'VideoStreaming', 'VideoStreaming', 'httpBrowser'],
        'Operator': ['EE', 'EE', 'EE', 'VF', 'VF'], 'Campaign': ['UK_Q3_2026'] * 5,
        'Test_Result': ['Completed'] * 5, 'city': ['London', 'London', 'Leeds', 'London', 'Leeds'],
        'G_Level_1': ['Drive'] * 5, 'NR_PCell_SINR_Avg': [10, 30, 20, 15, 5],
        'TMA_AMF_Handovers': [0, 0, 1, 1, 1], 'Test_Start_Time': ['2026-09-01'] * 5,
    }))
    url = '/api/e2e-analysis/'
    initial = client.get(url + 'options').json()
    assert initial['tests_by_type']['VideoStreaming'] == ['Netflix', 'TikTok', 'YouTube']
    query = {'Type_of_Test': ['VideoStreaming'], 'city': ['London'], 'Test_Result': ['Completed']}
    def choices(**params):
        response = client.post(url + 'performance/facets', json={'filters': query, **params})
        assert response.status_code == 200
        return response.json()
    result = choices()
    assert result['Test_Name'] == ['Netflix', 'YouTube']
    assert result['city'] == ['Leeds', 'London']
    assert result['Type_of_Test'] == ['Transfer', 'VideoStreaming']
    assert choices(sinr=20)['Test_Name'] == ['YouTube']
    assert choices(handovers=1)['Test_Name'] == ['Netflix']
    assert choices(start='2026-10-01')['Test_Name'] == []
    query['Test_Name'] = ['YouTube']
    assert choices()['Test_Name'] == ['Netflix', 'YouTube']
    assert choices()['Operator'] == ['EE']
    query.clear()
    assert choices()['Test_Name'] == initial['Test_Name']
