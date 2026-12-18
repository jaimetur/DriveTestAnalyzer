"""NQ Calls in new routes (ticket #280): the Non-Qualified Calls on the routes a campaign drove and the one before it did not."""
from __future__ import annotations

import json

import pytest

import src.DriveTestAnalyzer as core
from src.modules.nq import non_qualified_calls as nq
from src.modules.nq import nq_new_routes
from src.modules.scoring import scoring_route_comparison as routes
from tests.nq.test_non_qualified_calls import enable_module, login
from tests.scoring.test_scoring_impact import _wait_inline
from tests.scoring.test_scoring_route_comparison import workspace  # noqa: F401  (two campaigns whose routes differ)


@pytest.fixture(autouse=True)
def background_work_runs_at_once(monkeypatch):
    monkeypatch.setattr(core, 'submit_background_task', lambda callback, *args: callback(*args))


def test_the_settings_are_checked_kept_when_changed_and_travel_with_the_configuration(client):
    enable_module()
    login(client)
    defaults = nq_new_routes.default_settings()
    assert defaults == {'cell': 250, 'near': 1, 'loose_cells': 4, 'loose_distance': 2}
    # (What is not valid is refused when saved, and takes its default when read.)
    assert nq_new_routes.normalize_settings({'cell': 300, 'near': 'x', 'loose_cells': 99}) == {**defaults, 'loose_cells': 20}
    with pytest.raises(ValueError, match='Same road tolerance must be from 0 to 3'):
        nq_new_routes.normalize_settings({'near': 9}, strict=True)
    assert client.put('/api/non-qualified-calls/new-routes', json={'settings': {'cell': 300}}).status_code == 400
    saved = client.put('/api/non-qualified-calls/new-routes', json={'settings': {'loose_cells': 6}}).json()
    assert saved['settings'] == {**defaults, 'loose_cells': 6} and saved['defaults'] == defaults
    assert nq_new_routes.load_settings(core.repository)['loose_cells'] == 6
    # They travel with the NQ Calls Configuration: the preview of an import tells those that change.
    document = json.loads(nq.export_configuration_document(core.repository))
    assert document['new_routes']['loose_cells'] == 6
    changed = dict(document, new_routes={'loose_cells': 0, 'near': 2})
    lines = nq.configuration_changes(document, nq.predicted_configuration(document, changed))
    assert [line for line in lines if line.startswith('NQ Calls in new routes')] == [
        'NQ Calls in new routes · Same road tolerance: 1 → 2', 'NQ Calls in new routes · Hide patches smaller than: 6 → 0']
    nq.import_configuration_document(core.repository, json.dumps(changed))
    assert nq_new_routes.load_settings(core.repository) == {**defaults, 'near': 2, 'loose_cells': 0}
    # (A package exported before them leaves those of the workspace.)
    nq.import_configuration_document(core.repository, json.dumps({key: value for key, value in document.items() if key != 'new_routes'}))
    assert nq_new_routes.load_settings(core.repository)['near'] == 2


def test_the_calls_of_the_latest_campaign_are_placed_on_its_new_stretches(workspace, monkeypatch):  # noqa: F811
    client, repository = workspace['client'], workspace['repository']
    enable_module()
    nq.sync_nq_calls(repository)
    # The comparison of the workspace: the latest campaign against the one before it, found when what it depends on changed.
    assert nq_new_routes.needs_refresh(repository)
    found = nq_new_routes.refresh(repository, 'admin')['comparisons']
    assert not nq_new_routes.needs_refresh(repository)
    assert [(item['nr_mode'], item['previous'], item['current']) for item in found] == [('NSA', '26-Q2', '26-Q3')]
    placed = found[0]['new']
    assert 0 < placed < found[0]['calls']
    payload = client.get('/api/non-qualified-calls/new-routes').json()
    assert sum(item['calls'] for item in payload['stretches']) == placed
    assert all(item['name'].startswith('NR-') and f" · {item['cdr_route']} · " in item['name'] for item in payload['stretches'])
    assert client.get('/api/non-qualified-calls/state').json()['new_routes']['all'] == nq_new_routes.ALL_NEW_ROUTES

    def calls(filters):
        response = client.post('/api/non-qualified-calls/calls', json={'filters': filters, 'page': 1, 'page_size': 200})
        assert response.status_code == 200, response.text
        return response.json()
    everything = calls({})
    on_new = calls({'new_route': [nq_new_routes.ALL_NEW_ROUTES]})
    assert on_new['total'] == placed
    # Each call tells its stretch and its route of the CDR (its City).
    assert all(call['new_route'].startswith('NR-') and call['cdr_route'] == call['city'] for call in on_new['calls'])
    # One stretch alone, and Exclude: every call but those on new routes.
    stretch = payload['stretches'][0]['name']
    expected = sum(item['calls'] for item in payload['stretches'] if item['name'] == stretch)
    assert calls({'new_route': [stretch]})['total'] == expected
    assert calls({'new_route': [nq_new_routes.ALL_NEW_ROUTES], 'excluded': ['new_route']})['total'] == everything['total'] - placed
    # The saved filters keep it, with its Exclude, and the documents name it.
    saved = nq.normalize_saved_filters({'new_route': [stretch], 'excluded': ['new_route']})
    assert saved == {'new_route': [stretch], 'excluded': ['new_route']}
    from src.modules.nq import non_qualified_calls_export as nq_export
    assert any(line.startswith('NQ Calls in new routes') for line in nq_export.selection_lines(saved, {}, 'month'))
    assert dict(nq.EXPORT_COLUMNS)['New Route'] == 'new_route' and dict(nq.EXPORT_COLUMNS)['CDR Route'] == 'cdr_route'
    assert nq.NQ_TABLE_TITLES[nq_new_routes.NEW_ROUTES_TABLE] == 'NQ Call New Routes'

    # Route Comparison shows the same calls: those of each new stretch and of each operator, linked to the filter while
    # it shows the comparison of the workspace.
    _wait_inline(monkeypatch)
    state = client.get('/api/cdr-analysis/route-comparison', params={'nr_mode': 'NSA', 'campaign_a': '2026-Q2', 'campaign_b': '2026-Q3'}).json()
    if state['status'] != 'completed':
        state = client.get('/api/cdr-analysis/route-comparison/status', params={'key': state['key']}).json()
    operators = state['route']['operators']
    assert sum(item['nq']['new'] for item in operators) == placed
    assert all(item['nq']['new'] == sum(stretch['nq_calls'] for stretch in item['new_routes']) for item in operators)
    # (Where each call started, for the dots of the map, with its new stretch, which the page highlights with its cells.)
    assert all(sum(1 for point in item['nq_points'] if point[2]) == item['nq']['new'] for item in operators)
    assert all({point[2] for point in item['nq_points'] if point[2]} <= {cell[3] for cell in item['cells']} for item in operators)
    assert all(item['nq']['url'].startswith('/non-qualified-calls#new-routes=') and not item['nq']['note'] for item in operators)
    # Another comparison (other settings) counts its own calls and says that the filter is not of it.
    other = client.get('/api/cdr-analysis/route-comparison', params={'nr_mode': 'NSA', 'campaign_a': '2026-Q2', 'campaign_b': '2026-Q3',
                                                                    'loose_cells': 0}).json()
    if other['status'] != 'completed':
        other = client.get('/api/cdr-analysis/route-comparison/status', params={'key': other['key']}).json()
    assert all(item['nq']['url'] == '' and 'comparison of the workspace' in item['nq']['note'] for item in other['route']['operators'])
    # Its slide carries the card and the new stretches with their calls.
    route = nq_new_routes.annotate(repository, routes.read_route(repository, state['key']), routes.view_route(routes.read_route(repository, state['key'])))
    from pptx import Presentation

    from src.modules.cdr_analysis import cdr_reporting
    monkeypatch.setattr(cdr_reporting, '_load_osm_tile', lambda *_args: None)
    presentation = Presentation()
    routes.add_route_comparison_slides(presentation, route, lambda _operator, _label=None: True,
                                       new_slide=lambda deck, _title, _subtitle: deck.slides.add_slide(deck.slide_layouts[6]), max_slides=1)
    texts = ' '.join(shape.text_frame.text for shape in presentation.slides[0].shapes if shape.has_text_frame)
    assert 'NQ Calls in new routes' in texts and 'New routes of 26-Q3 (NQ Calls, NQ rate)' in texts and 'NR-01 · ' in texts
