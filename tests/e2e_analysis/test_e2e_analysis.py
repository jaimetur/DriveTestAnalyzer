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
    assert {(row['operator'], row['tests'], row['enriched']) for row in view['coverage']} == {('EE', 2, 1), ('O2 (UK)', 1, 0)}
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
    assert (view['tests'], view['matched'], view['sources']) == (4, 1, ['PCG'])
    pcg = view['pcg']
    assert pcg['by_cdr'][0]['matched'] == 1 and pcg['buckets'][1]['tests'] == 1
    assert pcg['nodes'][0]['node'] == 'cPCGGR01' and pcg['operators'][0]['irtt_server'] == 30.0
    # Without AMF or SMF exports, their sections are not shown.
    assert view['amf'] is None and view['smf'] is None and view['dra'] is None


def test_the_page_has_its_four_sub_modules(client, tmp_path):
    login(client)
    data_cdr(tmp_path)
    so_dataset(tmp_path)
    page = client.get('/e2e-analysis').text
    assert 'Smart Orchestrator' in page and 'TMA Logs' in page and 'ETNA KPIs' in page and 'TWAMP' in page
    assert 'Not available yet' in page and 'Each Second By Operator And Direction' in page and 'UK_Q3_2026' in page
    assert 'No TMA Logs yet' in client.get('/e2e-analysis?tab=tma-logs').text
    assert 'ETNA KPIs: not available yet' in client.get('/e2e-analysis?tab=etna-kpis').text
    detail = client.get('/e2e-analysis?tab=smart-orchestrator&test=J1').text
    assert 'Every Second Of A Test' in detail and 'class="e2e-series"' in detail
