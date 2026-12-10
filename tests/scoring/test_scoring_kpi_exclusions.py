"""Excluded KPIs of a scoring methodology (ticket #228): tests of some KPIs left out between two days, and the points of
a KPI left without tests given to the other KPIs of its category (or of its service)."""
from __future__ import annotations

import copy

import pytest

from src.modules.scoring import scoring, scoring_history
from src.modules.scoring.scoring_config import configuration_hash, validate_scoring_configuration
from src.modules.scoring.scoring_kpi_exclusions import EXCLUDED_FLAG, EXCLUDED_TESTS, notices
from tests.support.scoring_cdr_synthetic import netcheck_2026_configuration
from tests.scoring.test_scoring_history import _assert_same, _by_rows, history_repository  # noqa: F401

VIDEO = ('K28', 'K29', 'K30')


def _with_exclusions(configuration: dict, *rules: dict) -> dict:
    configuration = copy.deepcopy(configuration)
    configuration['kpi_exclusions'] = list(rules)
    return validate_scoring_configuration(configuration)


def _category(configuration: dict, code: str) -> str:
    return next(metric['category'] for metric in configuration['metrics'] if metric['code'] == code)


def _overall(result: dict) -> dict:
    return {(row.get('operator'), row.get('campaign'), row['environment']): row for row in result['totals']
            if row['category'] == 'Overall'}


def test_rules_are_checked_and_only_rules_switched_on_change_the_methodology(history_repository):
    _repository, _ids, configuration = history_repository
    rule = {'kpis': ['k28', 'K999'], 'from': '2026-07-07', 'to': '', 'reason': 'Not scored yet'}
    validated = _with_exclusions(configuration, rule)
    assert validated['kpi_exclusions'][0] | {'id': ''} == {'id': '', 'kpis': ['K28'], 'from': '2026-07-07', 'to': '',
                                                           'reason': 'Not scored yet', 'enabled': True}
    assert configuration_hash(validated) != configuration_hash(configuration)
    assert configuration_hash(_with_exclusions(configuration, {**rule, 'enabled': False})) == configuration_hash(configuration)
    assert configuration_hash(_with_exclusions(configuration, {**rule, 'reason': 'Other'})) == configuration_hash(validated)
    with pytest.raises(ValueError, match='From date must not be after'):
        _with_exclusions(configuration, {'kpis': ['K28'], 'from': '2026-07-08', 'to': '2026-07-07'})
    with pytest.raises(ValueError, match='choose the KPIs'):
        _with_exclusions(configuration, {'kpis': [], 'from': '2026-07-08'})
    # A rule whose KPIs the methodology no longer has is dropped with them.
    assert 'kpi_exclusions' not in _with_exclusions(configuration, {'kpis': ['K999']})


@pytest.mark.parametrize('levels, time_split', [(['Operator', 'Campaign'], None), (['Operator', 'Campaign'], 'Daily'),
                                                (['Operator', 'Dataset Type'], None)])
def test_the_history_leaves_out_the_same_tests_as_the_rows_of_the_cdrs(history_repository, levels, time_split):
    repository, ids, configuration = history_repository
    configuration = _with_exclusions(configuration, {'kpis': ['K28'], 'to': '2026-07-07'},
                                     {'kpis': ['K29', 'K30'], 'from': '2026-07-15', 'to': '2026-07-15'})
    scoring_history.sync_history(repository)
    by_rows = _by_rows(repository, ids, levels, configuration, time_split=time_split)
    from_history = scoring_history.calculate_scoring_from_history(repository, ids, levels, configuration=configuration,
                                                                  time_split=time_split)
    _assert_same(by_rows, from_history)
    assert by_rows['notices'] == from_history['notices']
    assert any(row.get(EXCLUDED_TESTS) for row in by_rows['scoring'])


def test_a_kpi_without_tests_gives_its_points_to_the_other_kpis_of_its_category(history_repository):
    repository, ids, configuration = history_repository
    levels = ['Operator', 'Campaign']
    before = _by_rows(repository, ids, levels, configuration, time_split='Daily')
    excluded = _with_exclusions(configuration, {'kpis': ['K28'], 'from': '2026-07-15'})
    after = _by_rows(repository, ids, levels, excluded, time_split='Daily')
    maxima = {(row['operator'], row['campaign'], row['environment'], row['kpi_code']): row['max_points']
              for row in before['scoring']}
    for row in after['scoring']:
        key = (row['operator'], row['campaign'], row['environment'], row['kpi_code'])
        if row['campaign'] != '2026-07-15':
            # Days outside the exclusion keep their tests and points.
            assert row['max_points'] == maxima[key] and not row.get(EXCLUDED_FLAG)
        elif row['kpi_code'] == 'K28' and maxima[key] > 0:
            assert row[EXCLUDED_FLAG] and row['max_points'] == 0 and row['weighted_points'] is None
            assert row['excluded_points'] == maxima[key]
        elif row['kpi_code'] in ('K29', 'K30') and maxima[key] > 0:
            k28 = maxima[key[:3] + ('K28',)]
            share = k28 * maxima[key] / (maxima[key[:3] + ('K29',)] + maxima[key[:3] + ('K30',)])
            assert row['max_points'] == pytest.approx(maxima[key] + share)
        else:
            assert row['max_points'] == maxima[key]
    # The maximum of every group stays the same, and so do the KPI values of the other KPIs.
    totals_before, totals_after = _overall(before), _overall(after)
    assert totals_before.keys() == totals_after.keys()
    for key, row in totals_after.items():
        assert row['max_points'] == pytest.approx(totals_before[key]['max_points'])
    category = _category(configuration, 'K28')
    category_before = {(row['operator'], row['campaign'], row['environment']): row for row in before['totals']
                       if row['category'] == category}
    for row in after['totals']:
        if row['category'] == category:
            assert row['max_points'] == pytest.approx(category_before[(row['operator'], row['campaign'],
                                                                       row['environment'])]['max_points'])
    assert any('K28' in notice and f'the other KPIs of {category}' in notice for notice in after['notices'])


def test_a_category_without_kpis_gives_its_points_to_the_other_kpis_of_its_service(history_repository):
    repository, ids, configuration = history_repository
    levels = ['Operator']
    before = _by_rows(repository, ids, levels, configuration)
    after = _by_rows(repository, ids, levels, _with_exclusions(configuration, {'kpis': list(VIDEO)}))
    category = _category(configuration, 'K28')
    data = [row for row in before['scoring'] if row['dataset_type'] == 'Data' and row['kpi_code'] not in VIDEO]
    voice = {row['kpi_code'] for row in before['scoring'] if row['dataset_type'] != 'Data'}
    by_key = {(row['operator'], row['environment'], row['kpi_code']): row for row in before['scoring']}
    for row in after['scoring']:
        was = by_key[(row['operator'], row['environment'], row['kpi_code'])]
        if row['kpi_code'] in VIDEO:
            assert row['max_points'] == 0 and (row[EXCLUDED_FLAG] or not was['max_points'])
        elif row['kpi_code'] in voice:
            assert row['max_points'] == was['max_points']
        elif was['max_points']:
            group = [other for other in data if (other['operator'], other['environment']) == (row['operator'], row['environment'])]
            video = sum(by_key[(row['operator'], row['environment'], code)]['max_points'] for code in VIDEO)
            assert row['max_points'] == pytest.approx(
                was['max_points'] * (1 + video / sum(other['max_points'] for other in group)))
    assert not any(row['category'] == category and row['max_points'] for row in after['totals'])
    totals_before, totals_after = _overall(before), _overall(after)
    for key, row in totals_after.items():
        assert row['max_points'] == pytest.approx(totals_before[key]['max_points'])
        assert row['complete_coverage'] == totals_before[key]['complete_coverage']


def test_most_reliable_gives_the_reliable_points_to_the_other_reliable_kpis(history_repository):
    repository, ids, _configuration = history_repository
    configuration = netcheck_2026_configuration()
    # K28 (Reliable) is the only Reliable KPI of its category: its points go to the other Reliable Data KPIs.
    result = _by_rows(repository, ids, ['Operator'], _with_exclusions(configuration, {'kpis': ['K28']}))
    reliable = scoring.most_reliable_result(result, 'EE')
    plain = scoring.most_reliable_result(_by_rows(repository, ids, ['Operator'], configuration), 'EE')
    assert all(not row['max_points'] for row in reliable['scoring'] if row['kpi_code'] == 'K28')
    assert any(row.get('redistributed_points') for row in reliable['scoring'] if row['dataset_type'] == 'Data')
    assert not any(row.get('redistributed_points') for row in reliable['scoring'] if row['dataset_type'] != 'Data')
    for key, row in _overall(reliable).items():
        assert row['max_points'] == pytest.approx(_overall(plain)[key]['max_points'])


@pytest.mark.parametrize('from_history', [False, True])
def test_a_kpi_without_any_test_on_its_excluded_days_still_gives_its_points(history_repository, from_history):
    # A KPI whose tests are not in the CDRs on its excluded days (left out of a final CDR, for example): the groups with
    # tests on those days give its points to the others; the groups of other days keep it as a KPI without tests.
    repository, ids, configuration = history_repository
    configuration = copy.deepcopy(configuration)
    for metric in configuration['metrics']:
        if metric['code'] == 'K28':
            metric['calculation']['filters'] = {'Type_of_Test': ['NoSuchTest']}
    repository.replace_scoring_configuration(configuration)
    configuration = repository.get_scoring_profile()['configuration']
    levels = ['Operator', 'Campaign']
    before = _by_rows(repository, ids, levels, configuration, time_split='Daily')
    excluded = _with_exclusions(configuration, {'kpis': ['K28'], 'from': '2026-07-15', 'to': '2026-07-15'})
    if from_history:
        scoring_history.sync_history(repository)
        after = scoring_history.calculate_scoring_from_history(repository, ids, levels, configuration=excluded,
                                                               time_split='Daily')
        _assert_same(_by_rows(repository, ids, levels, excluded, time_split='Daily'), after)
    else:
        after = _by_rows(repository, ids, levels, excluded, time_split='Daily')
    maxima = {(row['operator'], row['campaign'], row['environment'], row['kpi_code']): row['max_points']
              for row in before['scoring']}
    moved = 0
    for row in after['scoring']:
        key = (row['operator'], row['campaign'], row['environment'], row['kpi_code'])
        if row['kpi_code'] != 'K28' or not maxima[key]:
            continue
        assert row['value'] is None and not row.get(EXCLUDED_TESTS)
        if row['campaign'] == '2026-07-15':
            assert row[EXCLUDED_FLAG] and row['max_points'] == 0 and row['excluded_points'] == maxima[key]
            moved += 1
        else:
            assert not row.get(EXCLUDED_FLAG) and row['max_points'] == maxima[key]
    assert moved
    for key, row in _overall(after).items():
        if key[1] == '2026-07-15':
            assert row['max_points'] == pytest.approx(_overall(before)[key]['max_points'])
            assert row['available_points'] > _overall(before)[key]['available_points']
    assert any('K28' in notice and 'its points go to' in notice for notice in after['notices'])


@pytest.mark.parametrize('calculate', ['rows', 'history'])
def test_the_kpis_of_a_rule_share_one_notice_naming_only_the_campaigns_they_left_out(history_repository, calculate):
    repository, ids, configuration = history_repository
    excluded = _with_exclusions(configuration, {'kpis': ['K28', 'K29'], 'from': '2026-07-15', 'to': '2026-07-15'})
    if calculate == 'rows':
        result = _by_rows(repository, ids, ['Operator', 'Campaign'], excluded, time_split='Daily')
    else:
        scoring_history.sync_history(repository)
        result = scoring_history.calculate_scoring_from_history(repository, ids, ['Operator', 'Campaign'],
                                                                configuration=excluded, time_split='Daily')
    campaigns = {row['campaign'] for row in result['scoring']}
    assert '2026-07-15' in campaigns and len(campaigns) > 1
    notices = [notice for notice in result['notices'] if notice.startswith('Excluded KPIs')]
    # One notice for both KPIs, naming the only campaign (day) whose tests were left out.
    assert len(notices) == 1
    assert notices[0].startswith('Excluded KPIs: the tests of ')
    assert '(K28) and ' in notices[0] and '(K29) on 2026-07-15 in 2026-07-15 are excluded from the scoring, and their ' \
        'points go to the other KPIs of ' in notices[0]
    assert not any(day in notices[0] for day in campaigns - {'2026-07-15'})


def test_the_notice_tells_where_the_points_of_the_excluded_kpis_move():
    # A KPI with tests left in some groups keeps its points there: its points move only where no test remains.
    entry = {'kpis': [['K33', 'TikTok']], 'days': 'from 2026-11-11 to 2026-11-22', 'campaigns': ['26-Q4'],
             'destination': 'the other KPIs of VIDEO STREAM'}
    assert notices([entry]) == ['Excluded KPIs: the tests of TikTok (K33) from 2026-11-11 to 2026-11-22 in 26-Q4 are '
                                'excluded from the scoring, and its points go to the other KPIs of VIDEO STREAM.']
    assert notices([{**entry, 'partly_kept': True}]) == [
        'Excluded KPIs: the tests of TikTok (K33) from 2026-11-11 to 2026-11-22 in 26-Q4 are excluded from the scoring; '
        'where no test remains, its points go to the other KPIs of VIDEO STREAM.']
    # Scored with the tests of its other days in every group, it gives no points.
    assert notices([{**entry, 'destination': ''}]) == [
        'Excluded KPIs: the tests of TikTok (K33) from 2026-11-11 to 2026-11-22 in 26-Q4 are excluded from the scoring.']


def test_a_kpi_scored_with_the_tests_of_its_other_days_gives_no_points(history_repository):
    # Without a split by day, the campaign keeps the tests of the other days: no points move and the notice says so.
    repository, ids, configuration = history_repository
    excluded = _with_exclusions(configuration, {'kpis': ['K28'], 'from': '2026-07-15', 'to': '2026-07-15'})
    result = _by_rows(repository, ids, ['Operator', 'Campaign'], excluded)
    assert any(row.get(EXCLUDED_TESTS) for row in result['scoring'])
    assert not any(row.get(EXCLUDED_FLAG) for row in result['scoring'])
    notice = [text for text in result['notices'] if text.startswith('Excluded KPIs')]
    assert len(notice) == 1
    assert notice[0].endswith('are excluded from the scoring.') and 'points go to' not in notice[0]
