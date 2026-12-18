"""GAP Analysis against another campaign: each operator against itself between two campaigns (ticket #278)."""
from __future__ import annotations

import csv
from io import BytesIO, StringIO

import pytest
from pptx import Presentation

from src.modules.scoring.scoring_campaign_gap import campaign_gap_campaigns, campaign_gap_matrix
from src.modules.scoring.scoring_exports import export_campaign_gap_csv, export_scoring_powerpoint
from src.modules.scoring.scoring_insights import comparison_rows
from src.modules.scoring.scoring_views import build_scoring_views
from tests.support.scoring_fixtures import export_panels_only
from tests.support.scoring_synthetic import synthetic_result
from tests.scoring.test_scoring_exports import TEMPLATE


def _views(levels=('Operator', 'City', 'Campaign'), **kwargs):
    job, result = synthetic_result(levels=levels, **kwargs)
    return job, result, build_scoring_views(job, result)


def _combined(views):
    matrix = next(item for item in views['hierarchy_gap_tables'] if item['context']['environment'] == 'Combined')
    comparisons = [item for item in views['insights']['campaign_comparisons'] if item['environment'] == 'Combined']
    return matrix, comparisons


def test_campaign_gap_compares_each_operator_with_itself_in_the_two_latest_campaigns():
    _job, result, views = _views()
    matrix, comparisons = _combined(views)
    table = campaign_gap_matrix(matrix, comparisons)
    assert campaign_gap_campaigns(comparisons) == ['25-Q2', '25-Q3', '25-Q4', '26-Q1', '26-Q2']
    assert (table['baseline_campaign'], table['compared_campaign']) == ('26-Q1', '26-Q2')
    # One column per operator and city, the reference operator included, without the Campaign level.
    assert table['hierarchy_levels'] == ['Operator', 'City']
    assert len(table['hierarchy_columns']) == len(comparisons)
    assert 'EE' in {column['operator'] for column in table['hierarchy_columns']}
    assert not any(column['is_reference'] for column in table['hierarchy_columns'])
    # Each GAP is the Δ Points of the Campaign Comparison of that operator and city, and the total their sum.
    for column in table['hierarchy_columns']:
        city = next(entry['value'] for entry in column['path'] if entry['level'] == 'City')
        comparison = next(item for item in comparisons
                          if (item['label'] or item['operator']) == column['operator'] and item['group_context']['city'] == city)
        deltas = {row['kpi_code']: row['delta'] for row in comparison['rows']}
        for row in table['rows']:
            assert row['gaps'][column['id']] == pytest.approx(deltas[row['kpi_code']])
        assert table['total']['gaps'][column['id']] == pytest.approx(comparison['total_delta'])


def test_campaign_gap_takes_any_two_campaigns_and_swapping_them_changes_the_sign():
    _job, _result, views = _views()
    matrix, comparisons = _combined(views)
    forward = campaign_gap_matrix(matrix, comparisons, baseline='25-Q3', compared='26-Q1')
    backward = campaign_gap_matrix(matrix, comparisons, baseline='26-Q1', compared='25-Q3')
    assert (forward['baseline_campaign'], forward['compared_campaign']) == ('25-Q3', '26-Q1')
    assert forward['gap_header_label'] == '26-Q1 − 25-Q3'
    for before, after in zip(forward['rows'], backward['rows']):
        for column_id, gap in before['gaps'].items():
            assert after['gaps'][column_id] == pytest.approx(-gap)
    # The same campaign twice, or one the scoring does not have, falls back to the campaign before the compared one.
    same = campaign_gap_matrix(matrix, comparisons, baseline='26-Q2', compared='26-Q2')
    assert (same['baseline_campaign'], same['compared_campaign']) == ('26-Q1', '26-Q2')
    first = campaign_gap_matrix(matrix, comparisons, baseline='Unknown', compared='25-Q2')
    assert (first['baseline_campaign'], first['compared_campaign']) == ('25-Q3', '25-Q2')


def test_campaign_gap_needs_campaign_as_a_level_with_two_campaigns():
    _job, _result, views = _views(campaigns=('2026-Q2',))
    matrix, comparisons = _combined(views)
    assert campaign_gap_matrix(matrix, comparisons) is None
    _job, _result, views = _views(levels=('Operator', 'City'))
    matrix, comparisons = _combined(views)
    assert campaign_gap_matrix(matrix, comparisons) is None


def test_campaign_gap_compares_a_category_whose_methodology_changed_as_a_whole():
    _job, _result, views = _views(levels=('Operator', 'Campaign'), campaigns=('2026-Q1', '2026-Q2'))
    matrix, comparisons = _combined(views)
    # The maximum points of one KPI differ between the campaigns: its category is compared as a whole.
    changed = comparisons[0]['kpis'][0]
    for item in comparisons:
        for kpi in item['kpis']:
            if kpi['kpi_code'] == changed['kpi_code']:
                kpi['max_points'] = [kpi['max_points'][0], kpi['max_points'][1] + 5]
    table = campaign_gap_matrix(matrix, comparisons)
    category = next(row for row in table['rows'] if row.get('methodology_changed'))
    assert category['kpi'] == f"{changed['category']} · methodology changed"
    members = [row for row in table['rows'] if row.get('in_changed_category')]
    assert members and all(value is None for row in members for value in row['gaps'].values())
    for column in table['hierarchy_columns']:
        item = next(entry for entry in comparisons if (entry['label'] or entry['operator']) == column['operator'])
        expected = comparison_rows(item['kpis'], 0, 1)
        assert table['total']['gaps'][column['id']] == pytest.approx(expected['total_delta'])
    assert 'methodology changed between 26-Q1 and 26-Q2' in table['note']


def test_campaign_gap_csv_lists_both_campaigns_of_each_kpi():
    job, result, views = _views()
    rows = list(csv.DictReader(StringIO(export_campaign_gap_csv(job, result, environment='Combined',
                                                                baseline='25-Q4', compared='26-Q2'))))
    assert {row['table_type'] for row in rows} == {'gap_campaigns'}
    assert {(row['baseline_campaign'], row['compared_campaign']) for row in rows} == {('25-Q4', '26-Q2')}
    kpi = next(row for row in rows if row['row_type'] == 'kpi' and row['gap_points'])
    assert float(kpi['gap_points']) == pytest.approx(float(kpi['compared_points']) - float(kpi['baseline_points']))
    totals = [row for row in rows if row['row_type'] == 'total']
    matrix, comparisons = _combined(views)
    assert len(totals) == len(campaign_gap_matrix(matrix, comparisons)['hierarchy_columns'])
    with pytest.raises(ValueError, match='no two campaigns'):
        single_job, single_result = synthetic_result(levels=('Operator', 'City'))
        export_campaign_gap_csv(single_job, single_result)


def test_powerpoint_adds_the_gap_between_two_campaigns():
    job, result = synthetic_result()
    job = {**job, '_export_panels': export_panels_only('gap.campaigns')}
    titles = [slide.shapes.title.text_frame.text.split('\n')[0] for slide in
              Presentation(BytesIO(export_scoring_powerpoint(job, result, TEMPLATE))).slides if slide.shapes.title is not None]
    assert 'GAP Analysis — 26-Q2 vs 26-Q1' in titles
    # The campaigns chosen on the page replace the two latest.
    job['_gap_campaigns'] = {'baseline': '25-Q2', 'compared': '25-Q4'}
    titles = [slide.shapes.title.text_frame.text.split('\n')[0] for slide in
              Presentation(BytesIO(export_scoring_powerpoint(job, result, TEMPLATE))).slides if slide.shapes.title is not None]
    assert 'GAP Analysis — 25-Q4 vs 25-Q2' in titles
