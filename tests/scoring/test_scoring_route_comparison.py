"""Route Comparison (ticket #212): where two campaigns drove, operator by operator."""
from __future__ import annotations

import json

import pandas as pd
import pytest

import src.DriveTestAnalyzer as app_module
from src.modules.core.repository import Repository
from src.modules.scoring import saved_scorings
from src.modules.scoring.scoring_route_comparison import BOTH, ONLY_A, ONLY_B, compare_positions
from tests.scoring.test_scoring_impact import _add_cdrs, _methodology, _wait_inline
from tests.support.scoring_cdr_synthetic import SOUTH, synthetic_cdr_frames

LATITUDE = {'data': 'Test_Start_Latitude', 'voice': 'Call_Start_Latitude_A', 'speech': 'Recording_Latitude'}
LONGITUDE = {'data': 'Test_Start_Longitude', 'voice': 'Call_Start_Longitude_A', 'speech': 'Recording_Longitude'}


def _positions(rows: list[tuple[str, float, float, str]]) -> pd.DataFrame:
    return pd.DataFrame([{'operator': operator, 'latitude': latitude, 'longitude': longitude, 'city': city, 'region': 'North'}
                         for operator, latitude, longitude, city in rows])


def test_each_cell_is_driven_in_both_campaigns_or_only_in_one():
    # A road of 10 cells of 250 m to the north: both campaigns drive its first half, only A its second half, only B a road to the east.
    # The cell next to the half driven in both counts as driven in both (the tests of a road fall in neighbouring cells).
    step = 250 / 111_320
    first = _positions([('VF', 53.0 + index * step, -1.5, 'Leeds') for index in range(10)])
    second = _positions([('VF', 53.0 + index * step, -1.5, 'Leeds') for index in range(5)]
                        + [('VF', 53.0, -1.4 + index * step * 1.7, 'York') for index in range(6)])
    route = compare_positions(first, second, 250)
    operator = route['operators'][0]
    parts = [cell[2] for cell in operator['cells']]
    assert parts.count(BOTH) == 6 and parts.count(ONLY_A) == 4 and parts.count(ONLY_B) == 6
    summary = operator['summary']
    assert (summary['km_a'], summary['km_b'], summary['km_both'], summary['km_only_a'], summary['km_only_b']) == (2.5, 3.0, 1.5, 1.0, 1.5)
    assert summary['tests_a'] == 10 and summary['tests_b'] == 11 and summary['tests_a_common'] == 6
    assert summary['common_share'] == round(100 * 6 / 16, 1)
    # The stretches that differ, by the City of their tests, longest first.
    assert [(item['place'], item['part']) for item in operator['stretches']] == [('York', 'only_b'), ('Leeds', 'only_a')]
    assert operator['stretches'][0]['km'] == 1.5


def test_a_few_cells_of_one_campaign_next_to_the_route_of_the_other_are_the_same_road():
    # Both campaigns drive the same road of 20 cells; a test of A falls two cells beside it (the GPS, another lane) and
    # another one of B far from any route. The cell beside the road is the same road; the one far away is a route of its own.
    step = 250 / 111_320
    road = [('VF', 53.0 + index * step, -1.5, 'Leeds') for index in range(20)]
    first = _positions([*road, ('VF', 53.0 + 10 * step, -1.5 + 2 * step * 1.7, 'Leeds')])
    second = _positions([*road[::3], ('VF', 53.0 + 10 * step, -1.5 + 12 * step * 1.7, 'Leeds')])
    operator = compare_positions(first, second, 250)['operators'][0]
    parts = [cell[2] for cell in operator['cells']]
    assert parts.count(ONLY_A) == 0 and parts.count(ONLY_B) == 1
    assert operator['summary']['km_only_a'] == 0
    # The options of step 7: without loose cells the cell beside the road is a route of its own.
    from src.modules.scoring.scoring_route_comparison import normalize_route_options
    strict = compare_positions(first, second, 250, {'loose_cells': 0})['operators'][0]
    assert [cell[2] for cell in strict['cells']].count(ONLY_A) == 1
    # (Loose cells only as far as their distance: one cell away, the cell two cells beside the road is a route of its own.)
    close = compare_positions(first, second, 250, {'loose_distance': 0})['operators'][0]
    assert [cell[2] for cell in close['cells']].count(ONLY_A) == 1
    assert normalize_route_options({'near': 9, 'loose_cells': 'x'}) == {'near': 3, 'loose_cells': 4, 'loose_distance': 2}
    assert normalize_route_options({'near': 1, 'loose_cells': 6}, only_changed=True) == {'loose_cells': 6}


@pytest.fixture()
def workspace(client, tmp_path):
    assert client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False).status_code == 303
    active = app_module.active_workspace
    repository = Repository(active.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    first, second = _methodology('NetCheck_2026'), _methodology('NetCheck_2026-Q3')
    repository.replace_scoring_profiles({'active_profile_id': second['id'], 'profiles': [first, second]})
    data = synthetic_cdr_frames(campaigns=('2026-Q2', '2026-Q3'), repeats=1)
    data = {kind: frame.assign(Region=frame['City'].map(lambda city: 'South' if city in SOUTH else 'North')) for kind, frame in data.items()}
    # 2026-Q3 no longer drives London to Birmingham and takes Bristol to Cardiff 5 km further north.
    for kind, frame in data.items():
        later = frame['Campaign'] == '2026-Q3'
        frame = frame.loc[~(later & (frame['City'] == 'London to Birmingham'))].copy()
        moved = (frame['Campaign'] == '2026-Q3') & (frame['City'] == 'Bristol to Cardiff')
        for column in {LATITUDE[kind], 'Playing_Latitude'} & set(frame.columns):
            frame.loc[moved, column] = pd.to_numeric(frame.loc[moved, column]) + .045
        data[kind] = frame
    ids = [*_add_cdrs(repository, tmp_path, data, '2026-Q2'), *_add_cdrs(repository, tmp_path, data, '2026-Q3')]
    saved, _created = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin', baseline_operator='EE',
                                                      scoring_profile_id='by-campaign')
    return {'client': client, 'repository': repository, 'filter_id': saved['id'], 'ids': ids}


def test_the_routes_of_two_campaigns_are_compared_once_in_the_background(workspace, monkeypatch):
    client, repository, filter_id = workspace['client'], workspace['repository'], workspace['filter_id']
    jobs = _wait_inline(monkeypatch)
    offered = client.get('/api/cdr-analysis/route-comparison/options').json()
    # The latest campaign of the workspace against the one before it, by default.
    assert offered['defaults']['campaign_a'] == '2026-Q2' and offered['defaults']['campaign_b'] == '2026-Q3'
    response = client.get('/api/cdr-analysis/route-comparison')
    assert response.status_code == 200, response.text
    state = response.json()
    assert state['status'] == 'completed' and len(jobs) == 1
    route = state['route']
    assert route['campaigns']['a']['value'] == '2026-Q2' and route['campaigns']['b']['value'] == '2026-Q3'
    operators = {item['operator']: item for item in route['operators']}
    assert len(operators) == 4 and all(item['color'] is not None for item in operators.values())
    vodafone = next(item for name, item in operators.items() if 'vodafone' in name.casefold() or name.casefold().startswith('vf'))
    places = {(item['place'], item['part']) for item in vodafone['stretches']}
    assert ('London to Birmingham', 'only_a') in places
    assert ('Bristol to Cardiff', 'only_a') in places and ('Bristol to Cardiff', 'only_b') in places
    summary = vodafone['summary']
    assert summary['km_only_a'] > summary['km_only_b'] > 0 and 0 < summary['common_share'] < 100
    # Asked again: read from the cache, not calculated again.
    again = client.get('/api/cdr-analysis/route-comparison').json()
    assert again['status'] == 'completed' and len(jobs) == 1 and again['key'] == state['key']
    status = client.get('/api/cdr-analysis/route-comparison/status', params={'key': state['key']}).json()
    assert status['status'] == 'completed'
    # The Region filter shows some Regions only (or every Region but them) from the same comparison, not calculated again.
    assert route['regions'] == ['North', 'South'] and all(len(cell) == 3 for cell in vodafone['cells'])
    north = client.get('/api/cdr-analysis/route-comparison', params={'regions': 'North'}).json()
    left_out = client.get('/api/cdr-analysis/route-comparison',
                          params={'regions': 'North', 'region_exclude': 'true'}).json()
    assert north['key'] == left_out['key'] == state['key'] and len(jobs) == 1
    assert north['route']['regions'] == ['North', 'South'] and north['route']['region_filter'] == {'values': ['North'], 'exclude': False}
    for shown in (north, left_out):
        item = next(entry for entry in shown['route']['operators'] if entry['operator'] == vodafone['operator'])
        assert 0 < len(item['cells']) < len(vodafone['cells']) and item['summary']['km_a'] < summary['km_a']
    cells = {name: sum(len(next(entry for entry in shown['route']['operators'] if entry['operator'] == vodafone['operator'])['cells'])
                       for _ in [0]) for name, shown in (('north', north), ('south', left_out))}
    assert cells['north'] + cells['south'] <= len(vodafone['cells'])
    assert all(stretch['region'] == 'North' for entry in north['route']['operators'] for stretch in entry['stretches'])
    # Another cell size is another comparison; the same campaign twice is refused.
    assert client.get('/api/cdr-analysis/route-comparison', params={'cell': 1000}).json()['key'] != state['key']
    refused = client.get('/api/cdr-analysis/route-comparison',
                         params={'campaign_a': '2026-Q3', 'campaign_b': '2026-Q3'})
    assert refused.status_code == 400
    events = [row for row in repository.list_logs(limit=50) if str(row['action']).startswith('scoring_route_comparison')]
    assert 'scoring_route_comparison_calculated' in {row['action'] for row in events}
    assert any(row['action'] == 'cdr_route_comparison_requested' for row in repository.list_logs(limit=50))
    assert json.loads(next(row for row in events if row['action'] == 'scoring_route_comparison_calculated')['details'])['campaign_b'] == '2026-Q3'


def test_the_new_cells_are_split_in_stretches_named_by_their_route_of_the_cdr():
    # Both campaigns drive Leeds. The current one also drives a road to the east that crosses York (6 cells) and ends with
    # two cells Hull names, and, far to the north, five cells of Leeds with a cell without a test between each two, and
    # 12 km further two more cells of Leeds, each on its own.
    step = 250 / 111_320
    leeds = [('VF', 53.0 + index * step, -1.5, 'Leeds') for index in range(5)]
    first = _positions(leeds)
    second = _positions(leeds + [('VF', 53.0, -1.4 + index * step * 1.7, 'York') for index in range(6)]
                        + [('VF', 53.0, -1.4 + (6 + index) * step * 1.7, 'Hull') for index in range(2)]
                        + [('VF', 53.2 + index * step * 2, -1.4, 'Leeds') for index in range(5)]
                        + [('VF', 53.33 + index * .08, -1.4, 'Leeds') for index in range(2)])
    operator = compare_positions(first, second, 250)['operators'][0]
    # The two cells of Hull are part of the stretch of York they end (a route of the CDR is cut where it changes, not in
    # crumbs); the cells of Leeds two cells apart are one stretch, of a route the previous campaign drove too.
    assert [(item['number'], item['name'], item['cdr_route'], item['km'], item['tests']) for item in operator['new_routes']] == [
        (1, 'NR-01 · York · 2 km', 'York', 2.0, 8), (2, 'NR-02 · Leeds · 1.2 km', 'Leeds', 1.25, 5),
        # (The pieces of less than a kilometre left alone, kilometres apart, are one stretch of their route.)
        (3, 'NR-03 · Leeds · 0.5 km', 'Leeds', 0.5, 2)]
    # Each cell carries the number of its stretch (0 when it is not new).
    numbers = [cell[6] for cell in operator['cells']]
    assert numbers.count(1) == 8 and numbers.count(2) == 5 and numbers.count(3) == 2 and numbers.count(0) == 5
    # The reach of a stretch is the same with smaller cells: the cells of Leeds 500 m apart are still one stretch.
    small = compare_positions(first, second, 100)['operators'][0]
    assert [item['cdr_route'] for item in small['new_routes']].count('York') == 1
    assert all(cell[2] == ONLY_B for cell in operator['cells'] if cell[6])
    west, south, east, north = operator['new_routes'][0]['bounds']
    assert west <= operator['new_routes'][0]['center'][0] <= east and south <= operator['new_routes'][0]['center'][1] <= north


def test_calls_are_placed_on_the_new_stretch_of_their_operator():
    from src.modules.nq.nq_new_routes import locate
    step = 250 / 111_320
    leeds = [(operator, 53.0 + index * step, -1.5, 'Leeds') for operator in ('VF', 'EE') for index in range(5)]
    first = _positions(leeds)
    second = _positions(leeds + [('VF', 53.0, -1.4 + index * step * 1.7, 'York') for index in range(6)])
    route = compare_positions(first, second, 250)
    # A call of VF on the new road, one of EE at the same place (EE did not drive it), one of VF on the road of both
    # campaigns, one without a position and one of an operator the comparison does not have.
    part, stretch, _region = locate(route, ['vf', 'EE', 'VF', 'VF', 'O2'], [53.0, 53.0, 53.0 + step, float('nan'), 53.0],
                                    [-1.4 + 2 * step * 1.7, -1.4 + 2 * step * 1.7, -1.5, -1.5, -1.5])
    assert part.tolist() == [ONLY_B, -1, BOTH, -1, -1]
    assert stretch.tolist() == [1, 0, 0, 0, 0]


def test_each_operator_has_a_slide_with_its_route_and_the_stretches_that_differ(monkeypatch):
    from pptx import Presentation

    from src.modules.cdr_analysis import cdr_reporting
    from src.modules.scoring.scoring_route_comparison import add_route_comparison_slides
    # (No OpenStreetMap tiles in the tests: the map is drawn on its plain background.)
    monkeypatch.setattr(cdr_reporting, '_load_osm_tile', lambda *_args: None)
    step = 250 / 111_320
    first = _positions([(operator, 53.0 + index * step, -1.5, 'Leeds') for operator in ('VF', 'EE') for index in range(10)])
    second = _positions([(operator, 53.0 + index * step, -1.5, 'Leeds') for operator in ('VF', 'EE') for index in range(4)])
    route = {**compare_positions(first, second, 250), 'campaigns': {'a': {'label': '26-Q3'}, 'b': {'label': '26-Q4'}}}
    presentation = Presentation()
    titles = []

    def new_slide(deck, title, subtitle):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        titles.append((title, subtitle))
        return slide
    add_route_comparison_slides(presentation, route, lambda operator, _label=None: operator == 'VF', new_slide=new_slide)
    assert titles == [('Route Comparison — VF', '26-Q3 (previous) vs 26-Q4 (current)')]
    slide = presentation.slides[0]
    assert any(shape.name == 'Route Comparison Map' for shape in slide.shapes)
    texts = ' '.join(shape.text_frame.text for shape in slide.shapes if shape.has_text_frame)
    assert 'Only in 26-Q3' in texts and 'Leeds — Only in the previous campaign: 1.2 km' in texts and 'Route of 26-Q3 (previous)' in texts


def test_the_route_comparison_left_the_scoring_for_cdr_analysis_and_its_reports_follow(workspace, monkeypatch):
    from src.modules.reporting.bundle_report_templates import normalize_definition
    client, repository, ids, filter_id = workspace['client'], workspace['repository'], workspace['ids'], workspace['filter_id']
    first = saved_scorings.get_saved_scoring(repository, filter_id)
    # A Saved Scoring asked with the step of before is the same one, without it (the scoring is not calculated again).
    again = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin', baseline_operator='EE',
                                              scoring_profile_id='by-campaign',
                                              area_summary={**(first['area_summary'] or {}), 'route_comparison': True})[0]
    assert (again['id'], again['result_key']) == (first['id'], first['result_key'])
    assert 'route_comparison' not in saved_scorings.get_saved_scoring(repository, filter_id)['area_summary']
    page = client.get('/scoring').text
    assert 'data-result-tab="route"' not in page and 'data-scoring-config-section="route"' not in page
    # A report that had it in its Scoring section has it in its CDR Analysis section (the CDR types left out).
    report = normalize_definition({'sections': [{'key': 'scoring', 'enabled': True, 'items': [
        {'key': 'summary'}, {'key': 'route_comparison', 'enabled': True, 'components': {'routes': True}}]}]})
    sections = {section['key']: section for section in report['sections']}
    assert 'route_comparison' not in {item['key'] for item in sections['scoring']['items']}
    assert sections['dataset_analysis']['enabled'] and {(item['key'], item['enabled']) for item in sections['dataset_analysis']['items']} == {
        ('data', False), ('voice', False), ('speech', False), ('route', True)}
    # Unchecked in a report of before that did not have it.
    plain = normalize_definition({'sections': [{'key': 'dataset_analysis', 'enabled': True, 'items': [{'key': 'data'}]}]})
    assert ('route', False) in {(item['key'], item['enabled']) for section in plain['sections'] for item in section['items']
                                if section['key'] == 'dataset_analysis'}
    # The PowerPoint and Word of CDR Analysis: a cover and a slide per operator chosen.
    jobs = _wait_inline(monkeypatch)
    state = client.get('/api/cdr-analysis/route-comparison').json()
    assert state['status'] == 'completed' and jobs
    vodafone = next(item['operator'] for item in state['route']['operators'] if item['operator'].casefold().startswith(('vf', 'vodafone')))
    deck = client.get('/datasets-analysis/route-comparison/export/ppt', params={'operators': vodafone})
    assert deck.status_code == 200, deck.text
    from io import BytesIO
    from pptx import Presentation
    titles = [slide.shapes.title.text_frame.text for slide in Presentation(BytesIO(deck.content)).slides if slide.shapes.title is not None]
    assert any(title.startswith(f'Route Comparison — {vodafone}') for title in titles)
    assert client.get('/datasets-analysis/route-comparison/export/word').status_code == 200
    assert any(row['action'] == 'export_cdr_route_comparison_ppt' for row in repository.list_logs(limit=50))


def test_cdr_analysis_compares_the_routes_of_two_campaigns_without_a_saved_scoring(workspace, monkeypatch):
    client = workspace['client']
    jobs = _wait_inline(monkeypatch)
    page = client.get('/datasets-analysis/route-comparison')
    assert page.status_code == 200 and 'data-cdr-route-panel' in page.text and 'href="/datasets-analysis/route-comparison" aria-current="page"' in page.text
    assert 'href="/datasets-analysis/route-comparison"' in client.get('/datasets-analysis').text
    offered = client.get('/api/cdr-analysis/route-comparison/options').json()
    assert offered['defaults']['campaign_a'] == '2026-Q2' and offered['defaults']['campaign_b'] == '2026-Q3'
    state = client.get('/api/cdr-analysis/route-comparison', params={'loose_cells': 4}).json()
    assert state['status'] == 'completed' and len(jobs) == 1 and state['route']['options']['loose_cells'] == 4
    # Other options are another comparison; the same ones are read from the cache.
    assert client.get('/api/cdr-analysis/route-comparison', params={'loose_cells': 4}).json()['key'] == state['key']
    other = client.get('/api/cdr-analysis/route-comparison', params={'loose_cells': 0}).json()
    assert other['key'] != state['key'] and other['route']['options']['loose_cells'] == 0
    status = client.get('/api/cdr-analysis/route-comparison/status', params={'key': state['key'], 'regions': 'North'}).json()
    assert status['status'] == 'completed' and status['route']['region_filter']['values'] == ['North']


def test_the_route_is_that_of_every_test_and_a_service_only_chooses_the_tests_counted():
    from src.modules.scoring.scoring_route_comparison import cells_of, compare_cells
    # Both campaigns drive the same road of 20 cells with a test in each. The calls of one service start every 5 cells, and
    # not in the same cells in both campaigns: alone they would say that the road changed.
    step = 250 / 111_320
    road = [('VF', 53.0 + index * step, -1.5, 'Leeds') for index in range(20)]
    first, second = cells_of(_positions(road), 250), cells_of(_positions(road), 250)
    calls_a, calls_b = cells_of(_positions(road[0::5]), 250), cells_of(_positions(road[2::5]), 250)
    alone = compare_cells(calls_a, calls_b, 250, {'loose_cells': 0})['operators'][0]
    assert alone['summary']['km_only_b'] > 0
    operator = compare_cells(first, second, 250, {'loose_cells': 0}, (calls_a, calls_b))['operators'][0]
    assert operator['summary']['km_only_a'] == 0 and operator['summary']['km_only_b'] == 0 and operator['new_routes'] == []
    assert (operator['summary']['km_both'], operator['summary']['tests_a'], operator['summary']['tests_b']) == (5.0, 4, 4)
