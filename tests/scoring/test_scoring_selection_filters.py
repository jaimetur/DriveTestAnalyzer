"""The Calculation panel keeps every context filter, each user their own (ticket #114)."""
from __future__ import annotations

import json

from src.modules.scoring.scoring_selection import load_scoring_selection, save_scoring_selection
from tests.scoring.test_scoring_api import scoring_api  # noqa: F401


def _selection(scoring_api, **filters):
    return {
        'dataset_ids': scoring_api['complete_dataset_ids'], 'aggregation_levels': ['Operator', 'Vendor'],
        'nr_mode': 'NSA', 'baseline_operator': 'EE', 'context_filters': filters,
    }


def test_the_panel_keeps_operator_vendor_vendor_operator_and_cluster(client, scoring_api):
    selection = _selection(scoring_api, Region=['North'], Cluster=['North East'], Operator_Vendor=['VF_Ericsson'],
                           Vendor_Operator=['Ericsson_VF'], Vendor=['Ericsson'])
    saved = client.put('/api/scoring/selection', json={'selection': selection})
    assert saved.status_code == 200, saved.text
    assert not saved.json()['warnings']
    filters = client.get('/api/scoring/selection').json()['selection']['context_filters']
    assert filters['Cluster'] == ['North East']
    assert filters['Operator_Vendor'] == ['VF_Ericsson']
    assert filters['Vendor_Operator'] == ['Ericsson_VF']
    assert filters['Vendor'] == ['Ericsson']
    # Unused, they are left out as before.
    client.put('/api/scoring/selection', json={'selection': _selection(scoring_api, Region=['North'])})
    filters = client.get('/api/scoring/selection').json()['selection']['context_filters']
    assert not {'Cluster', 'Operator_Vendor', 'Vendor_Operator'} & set(filters)


def test_each_user_keeps_their_own_panel_selection(scoring_api):
    repository = scoring_api['repository']
    first, _ = load_scoring_selection(repository)
    north = {**first, 'context_filters': {**first['context_filters'], 'Region': ['North']}}
    south = {**first, 'context_filters': {**first['context_filters'], 'Region': ['South']}}
    assert save_scoring_selection(repository, north, username='USERA')
    assert save_scoring_selection(repository, south, username='userb')
    assert load_scoring_selection(repository, 'usera')[0]['context_filters']['Region'] == ['North']
    assert load_scoring_selection(repository, 'USERB')[0]['context_filters']['Region'] == ['South']
    # A user without a selection of their own starts from the default one, never from another user's.
    assert not load_scoring_selection(repository, 'userc')[0]['context_filters'].get('Region')
    from src.modules.scoring.scoring_selection import has_own_scoring_selection
    assert has_own_scoring_selection(repository, 'USERA') and not has_own_scoring_selection(repository, 'userc')
    # Each tab of a user still rejects its own delayed writes.
    assert save_scoring_selection(repository, south, client_id='tab', client_revision=2, username='usera')
    assert not save_scoring_selection(repository, north, client_id='tab', client_revision=1, username='usera')
    assert load_scoring_selection(repository, 'usera')[0]['context_filters']['Region'] == ['South']


def test_the_optional_steps_and_choices_are_still_there_when_the_page_opens_again(client, scoring_api):
    from src.modules.scoring.scoring_area_summary import normalize_area_summary_request

    url = '/api/scoring/selection'
    steps = {
        'core_nodes': {'sources': ['PCG'], 'min_tests': 40}, 'methodology_impact': True,
        'region_groups': [{'name': 'VMO2', 'regions': ['VMO2 North', 'VMO2 South']}],
        'trend_region_groups': [{'name': 'Both', 'regions': ['Vendor A', 'VMO2 North']}],
        'country_campaigns': ['@latest-campaign'],
        'shown_areas': {'values': ['London'], 'exclude': True}, 'trend_shown_areas': {'values': ['London'], 'exclude': False},
    }
    areas = {'breakdown': 'Region', 'cities': ['London'], 'trend_breakdown': 'Region', 'trend_cities': []}
    expected = normalize_area_summary_request({**areas, **steps})
    assert set(steps) <= set(expected)
    selection = {**_selection(scoring_api), 'area_summary': {**areas, **steps}}
    assert client.put(url, json={'selection': selection}).status_code == 200
    saved = client.get(url).json()['selection']
    assert {key: saved['area_summary'].get(key) for key in steps} == {key: expected[key] for key in steps}
    # Saved again as it was read, it stays the same; switched off, nothing is said of them.
    client.put(url, json={'selection': saved})
    assert client.get(url).json()['selection'] == saved
    client.put(url, json={'selection': {**selection, 'area_summary': areas}})
    assert not set(steps) & set(client.get(url).json()['selection']['area_summary'])


def test_the_calculation_event_records_its_filters(client, scoring_api):
    repository = scoring_api['repository']
    response = client.post('/api/scoring/saved-scorings', json={
        **_selection(scoring_api, Region=['North'], Operator_Vendor=['VF_Ericsson'], Vendor=[]),
    })
    assert response.status_code == 200, response.text
    [event] = [row for row in repository.list_logs(limit=20) if row['action'] == 'scoring_calculation_requested']
    details = json.loads(event['details'])
    assert details['context_filters'] == {'Region': ['North'], 'Operator_Vendor': ['VF_Ericsson']}
    assert details['aggregation_levels'] == ['Operator', 'Vendor']
    assert details['baseline_operator'] == 'EE'
    assert details['dataset_ids']


def test_private_node_draft_survives_selection_changes_until_applied(client, scoring_api):
    from src.modules.scoring.scoring_selection import load_node_draft

    url = '/api/scoring/selection'
    selection = _selection(scoring_api)
    draft = dict(source='RAN', nodes=['601983', '601984'], name='', operator='', identified_only=True)
    complete = dict(draft, name='North', operator='EE')
    selection['area_summary'] = {'node_impact': complete}
    payload = dict(selection=selection, node_draft=draft, client_id='test-draft', client_revision=2)
    assert client.put(url, json=payload).json()['accepted']
    saved = client.get(url).json()
    assert saved['node_draft'] == draft
    assert not saved['selection']['area_summary'].get('node_impact')
    assert load_node_draft(scoring_api['repository'], 'ANOTHER_USER') is None
    assert client.put(url, json={'selection': _selection(scoring_api)}).json()['accepted']
    assert not client.put(url, json=dict(payload, node_draft={}, client_revision=1)).json()['accepted']
    assert client.get(url).json()['node_draft'] == draft
    assert client.put(url, json=dict(payload, node_draft={}, client_revision=3)).json()['accepted']
    saved = client.get(url).json()
    assert 'node_draft' not in saved
    assert saved['selection']['area_summary']['node_impact'] == complete
    assert client.put(url, json=dict(payload, node_draft=dict(draft, nodes=[]))).status_code == 400
