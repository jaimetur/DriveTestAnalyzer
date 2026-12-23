"""The points shown by a Scoring are exact in every combination of its options: each figure of its tables, its Scoring
Trends and its Country Areas, in Best Network and Most Reliable Network, is worked out again from its KPI scores with an
arithmetic apart (tests/support/scoring_oracle) and compared with the one shown."""
from __future__ import annotations

import copy
import itertools
import random
import zlib

import pytest

from src.modules.core.repository import Repository, local_now_iso
from src.modules.scoring import saved_scorings, scoring, scoring_history
from src.modules.scoring.scoring_config import validate_scoring_configuration, validate_scoring_profiles
from src.modules.scoring.scoring_methodologies import BY_CAMPAIGN
from tests.scoring.test_scoring_history import _rows
from tests.support.scoring_cdr_synthetic import netcheck_2026_configuration
from tests.support.scoring_oracle import check_result

CAMPAIGNS = {'2026-Q1': '2026-02-0', '2026-Q2': '2026-05-0', '2026-Q3': '2026-08-0', '2026-Q4': '2026-11-0'}
GROUPS = [{'name': 'Whole North', 'regions': ['North']}, {'name': 'Everywhere', 'regions': ['North', 'South']}]
TRENDS = {
    'its campaigns': {'time_split': 'Campaign'},
    'every campaign': {'time_split': 'Campaign', 'campaigns': ['@all-campaigns']},
    'latest campaign': {'time_split': 'Campaign', 'campaigns': ['@latest-campaign']},
    'monthly': {'time_split': 'Monthly', 'campaigns': ['@all-campaigns']},
}
AREAS = {
    'regions': {'breakdown': 'Region', 'cities': ['London']},
    'regions and groups': {'breakdown': 'Region', 'cities': [], 'region_groups': GROUPS},
    'clusters': {'breakdown': 'Cluster', 'cities': ['Leeds', 'Glasgow']},
    'cities': {'breakdown': 'City', 'cities': []},
}
COUNTRIES = {'its campaigns': {}, 'every campaign': {'country_campaigns': ['@all-campaigns']},
             'latest campaign': {'country_campaigns': ['@latest-campaign']}}
SELECTIONS = {
    'two methodologies': (['Operator', 'Campaign'], {'Campaign': ['2026-Q2', '2026-Q3']}),
    'every campaign by Region': (['Operator', 'Region', 'Campaign'], {}),
    'one methodology': (['Operator', 'Campaign'], {'Campaign': ['2026-Q4']}),
    'one Region': (['Operator', 'City', 'Campaign'], {'Campaign': ['2026-Q1', '2026-Q3'], 'Region': ['North']}),
}


def _methodologies() -> dict:
    """Three methodologies with different points, two of them leaving out the tests of some KPIs."""
    first = netcheck_2026_configuration()
    profiles = []
    for index, (name, campaigns) in enumerate((('A', {'to': '2026-Q2'}), ('B', {'from': '2026-Q3', 'to': '2026-Q3'}),
                                               ('C', {'from': '2026-Q4'}))):
        configuration = copy.deepcopy(first)
        for metric in configuration['metrics']:
            for context in metric['contexts'].values():
                # (Other proportions between the KPIs, so points taken from the wrong methodology are always seen.)
                factor = 1 + index * (zlib.crc32(metric['code'].encode()) % 5) / 10
                for key in ('max_points', 'most_reliable_points'):
                    if context.get(key):
                        context[key] = context[key] * factor
                context.pop('weight_share', None)
        if index:
            configuration['kpi_exclusions'] = [{'kpis': ['K28', 'K29'], 'from': '', 'to': '2026-08-01' if index == 1 else ''}]
        profiles.append({'id': f'methodology-{name.lower()}', 'name': f'Methodology {name}',
                         'configuration': validate_scoring_configuration(configuration), 'campaigns': campaigns})
    return validate_scoring_profiles({'active_profile_id': 'methodology-a', 'profiles': profiles})


@pytest.fixture(scope='module')
def workspace(tmp_path_factory):
    folder = tmp_path_factory.mktemp('exactness')
    repository = Repository(folder / 'workspace.db', global_db_path=folder / 'global.db')
    repository.initialize()
    repository.replace_scoring_profiles(_methodologies())
    ids = []
    for index, (campaign, month) in enumerate(CAMPAIGNS.items()):
        for kind in ('data', 'voice', 'speech'):
            generator = random.Random(index)
            frame = _rows(kind, seed=index + 3)
            frame['Campaign'] = campaign
            frame['Event_Start_Time'] = [f'{month}{generator.randint(1, 3)} 10:00:00' for _row in range(len(frame))]
            if campaign == '2026-Q1':
                # A campaign without Connecting Roads.
                frame['G_Level_2'] = 'City'
            # A city measured in one environment, and an operator not measured in another one.
            frame.loc[frame['City'] == 'Glasgow', 'G_Level_2'] = 'City'
            frame = frame[~((frame['City'] == 'Leeds') & (frame['Operator'] == 'Three UK') & (campaign == '2026-Q3'))]
            if kind == 'data' and campaign == '2026-Q3':
                # An operator has video tests on the days left out only.
                video = frame['Type_of_Test'].eq('VideoStreaming') & frame['Operator'].eq('EE') & frame['City'].eq('London')
                frame.loc[video, 'Event_Start_Time'] = '2026-08-01 10:00:00'
            frame = frame.reset_index(drop=True)
            name = f'NetCheck_UK_CDR_{kind.title()}_{campaign.replace("-", "_")}.xlsx'
            source = folder / name
            source.write_text(name, encoding='utf-8')
            dataset_id, _created = repository.add_dataset(name, str(source), 'super')
            repository.replace_dataset_rows(dataset_id, frame)
            repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind=kind, nr_mode='NSA',
                                              row_count=len(frame), column_count=len(frame.columns), processed_at=local_now_iso())
            repository.replace_cdr_catalogue(
                dataset_id, vendors=['Nokia', 'Ericsson'], vendors_only=['Nokia', 'Ericsson'], regions=['North', 'South'],
                cities=['Leeds', 'London', 'Glasgow'], campaigns=[campaign])
            ids.append(dataset_id)
    scoring_history.sync_history(repository)
    return repository, ids


@pytest.mark.parametrize('selection, areas, trends, countries', [
    pytest.param(*names, id=' · '.join(names)) for names in itertools.product(SELECTIONS, AREAS, TRENDS, COUNTRIES)])
def test_every_figure_shown_is_the_exact_one(workspace, monkeypatch, selection, areas, trends, countries):
    repository, ids = workspace
    levels, filters = SELECTIONS[selection]
    saved, _reused = saved_scorings.save_saved_scoring(
        repository, ids, levels, 'NSA', scoring_profile_id=BY_CAMPAIGN, context_filters=filters,
        area_summary={**AREAS[areas], **TRENDS[trends], **COUNTRIES[countries]}, force=True)
    stored = saved_scorings.calculate_saved_scoring(repository, saved['id'], lambda job: None)
    assert stored['status'] == 'completed', stored['error']
    counts, wrong = check_result(stored, stored['result'])
    assert not wrong, f'{len(wrong)} of {sum(counts.values())} figures differ:\n' + '\n'.join(wrong[:10])
    for scoring_name in ('best_network', 'most_reliable'):
        for view in ('score tables', 'trends', 'Country Areas'):
            assert counts.get(f'{scoring_name} {view}'), (view, counts)


def test_the_points_lost_map_of_most_reliable_loses_the_points_of_its_tables(workspace, monkeypatch):
    """A scoring with several methodologies tells each point lost once, in every place and in its total (ticket #302)."""
    from src.modules.scoring.scoring_views import build_scoring_views

    repository, ids = workspace
    saved, _reused = saved_scorings.save_saved_scoring(
        repository, ids, ['Operator', 'Campaign'], 'NSA', scoring_profile_id=BY_CAMPAIGN, force=True)
    stored = saved_scorings.calculate_saved_scoring(repository, saved['id'], lambda job: None)
    assert stored['status'] == 'completed', stored['error']
    result = stored['result']
    assert len(result['methodology_groups']) == 3
    places = [{'campaign': row['campaign'], 'operator': row['operator'], 'environment': row['environment'],
               'kpi_code': row['kpi_code'], 'areas': {'City': {'Leeds': 0.75, 'London': 0.25}}, 'weight': 4, 'tests': True}
              for row in result['scoring'] if row.get('score') is not None]
    result = {**result, 'points_loss': {'version': 2, 'shares': places, 'areas': {}, 'serving_tests': []}}
    reliable = scoring.most_reliable_result(result, 'EE')
    for shown in (result, reliable):
        lost: dict[tuple, float] = {}
        for row in shown['scoring']:
            if row.get('score') is not None:
                key = (row['campaign'], row['operator'], row['environment'])
                lost[key] = lost.get(key, 0) + row['max_points'] - row['weighted_points']
        maps = [item for item in build_scoring_views({**stored, 'configuration': shown['configuration']}, shown, [])['insights']['points_loss_maps']
                if item['field'] == 'City' and item['environment'] != 'Combined']
        assert {item['context']['campaign'] for item in maps} == set(CAMPAIGNS)
        for item in maps:
            expected = lost[(item['context']['campaign'], item['operator'], item['environment'])]
            assert item['total'] == pytest.approx(expected)
            assert {area['name']: area['points'] for area in item['areas']} == pytest.approx(
                {'Leeds': expected * 0.75, 'London': expected * 0.25})
