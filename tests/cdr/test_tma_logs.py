"""TMA Logs: the PCG exports of the Vodafone core network, their reports and the TMA fields of the CDR tests."""
import json
import os
from pathlib import Path

import duckdb
import pandas as pd
import pytest

import src.DriveTestAnalyzer as core
from src.modules.cdr import cdr_store, tma_logs
from src.modules.core.app_event_details import describe_app_event
from src.modules.core.repository import local_now_iso


@pytest.fixture(autouse=True)
def plenty_of_disk_space(monkeypatch):
    monkeypatch.setattr(cdr_store, 'free_space', lambda path: 1024 ** 4)


HEADER = ['ME', 'APN', 'CI', 'CP_IP:IPV4', 'ECI', 'IMSI', 'IMEISV', 'MSISDN', 'IP_DL_BURST[IP DL BURST THROUGHPUT]',
          'IRTT_SERVER', 'MAX_DL_THROUGHPUT', 'RAT', 'SERVICE_DL_BYTES', 'SRC_IP_ADDRESS:IPV4', 'TAC', 'TIME', 'UP_IP:IPV4',
          'eNodeB']
SIM = '234159560218080'


def pcg_rows():
    report = ['cPCGGR01', 'wap.vodafone.co.uk', '', '10.129.71.224', '430124', SIM, '3506346004176211', '447700900000']
    return [
        # One report of the SIM at 15:19:56 (two services: their bytes are added, their highest throughput kept).
        report + ['[1200, 3400]', '20', '5000', 'EUTRAN', '1000', '10.9.84.106', '40968', '2026-09-01 15:19:56.490', '10.129.68.11', '1680'],
        report + ['[]', '40', '9000', 'EUTRAN', '500', '10.9.84.106', '40968', '2026-09-01 15:19:56.490', '10.129.68.11', '1680'],
        # Another report 10 minutes later.
        report[:4] + ['999'] + report[5:] + ['[]', '', '1', 'NR', '7', '10.9.84.106', '40968', '2026-09-01 15:29:56.000', '10.129.68.11', '77'],
        # A report of another APN, left out.
        ['cPCGBK01', 'internet', '', '1.1.1.1', '1', SIM, '', '', '[]', '', '1', 'EUTRAN', '1', '10.9.84.106', '1',
         '2026-09-01 15:20:00.000', '1.1.1.1', '1'],
    ]


def add_tma(tmp_path, name='PCG_Q3_1_4'):
    (tmp_path / 'input').mkdir(exist_ok=True)
    source = tmp_path / 'input' / f'{name}.csv'
    pd.DataFrame(pcg_rows(), columns=HEADER).to_csv(source, index=False, sep=';')
    dataset_id, _created = core.repository.add_dataset(name, str(source), 'super')
    core.repository.update_dataset_profile(dataset_id, status='processing', dataset_kind=tma_logs.KIND)
    return dataset_id, tma_logs.process_delivery(core.repository, dataset_id, source)


def add_data_cdr(tmp_path):
    source = tmp_path / 'data.csv'
    source.write_text('test source', encoding='utf-8')
    rows = pd.DataFrame({
        'JOIN_ID': ['0xAA01', '0xAA02', '0xAA03', '0xAA04'], 'Operator': ['Vodafone UK'] * 3 + ['EE'],
        'Source_IP': ['10.9.84.106 (TCP)', '10.9.84.106 (TCP)', '10.9.84.106 (UDP)', '10.0.0.1 (TCP)'],
        'IMSI': [float(SIM), float(SIM), float(SIM), 1.0],
        'Test_End_Time': ['1.9.2026 15:19:27.000', '1.9.2026 15:40:00.000', '1.9.2026 15:20:00.000', '1.9.2026 15:20:00.000'],
        'Campaign': ['UK_Q3_2026'] * 4,
    })
    dataset_id, _created = core.repository.add_dataset('data.csv', str(source), 'super')
    core.repository.replace_dataset_rows(dataset_id, rows)
    core.repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind='data', nr_mode='NSA',
                                           row_count=len(rows), column_count=len(rows.columns), processed_at=local_now_iso())
    core.repository.set_workspace_state(cdr_store.ONLY_COPIES_STATE_KEY, '1')
    repository = core.Repository(core.active_workspace.database_path, global_db_path=core.repository.global_db_path)
    cdr_store.start_store_sync(repository, lambda run: run(), lambda: cdr_store.included_cdrs(repository))
    assert dataset_id in cdr_store.shadow_ids(core.repository.db_path)
    return dataset_id


def test_the_pcg_exports_become_one_report_per_ue_ip_imsi_and_time_of_the_apns_kept(client, tmp_path):
    dataset_id, result = add_tma(tmp_path)
    assert (result['rows'], result['records'], result['imsis']) == (4, 2, 1)
    row = core.repository.get_dataset(dataset_id)
    assert row['status'] == 'ready' and Path(row['stored_path']).suffix == '.parquet'
    with duckdb.connect() as duck:
        records = duck.execute(f"SELECT * FROM read_parquet('{tma_logs.records_path(core.repository.db_path, dataset_id)}') "
                               'ORDER BY __time').df()
    first = records.iloc[0]
    assert (first['TMA_ME'], first['TMA_CP_IP'], first['TMA_UE_IP'], first['TMA_eNodeB']) == ('cPCGGR01', '10.129.71.224', '10.9.84.106', '1680')
    assert (first['TMA_Service_DL_Bytes'], first['TMA_Max_DL_Throughput'], first['TMA_IRTT_Server'], first['TMA_IP_DL_Burst_Throughput'],
            first['TMA_Records']) == (1500.0, 9000.0, 30.0, 3400.0, 2.0)
    # MSISDN and IMEISV are never kept.
    assert not any('MSISDN' in column or 'IMEISV' in column for column in records.columns)


def test_each_cdr_test_takes_the_report_of_its_ue_ip_and_imsi_nearest_to_its_end_within_the_window(client, tmp_path):
    add_tma(tmp_path)
    cdr = add_data_cdr(tmp_path)
    assert tma_logs.stale_datasets(core.repository) == [(cdr, 'data')]
    # 0xAA01 (29 s before the report of 15:19:56) and 0xAA02 (10 min 4 s after that of 15:29:56: too far, 300 s at most);
    # 0xAA03 has no TCP UE IP and 0xAA04 another SIM.
    assert tma_logs.fill_dataset(core.repository, cdr, 'data') == 1
    fields = cdr_store.read_cdr(core.repository.db_path, 'data', cdr, ['JOIN_ID', 'TMA_ME', 'TMA_ECI', 'TMA_Time',
                                                                       'TMA_Time_Difference_s', 'TMA_Service_DL_Bytes'])
    matched = fields.set_index('JOIN_ID')
    assert matched.loc['0xAA01', 'TMA_ME'] == 'cPCGGR01' and matched.loc['0xAA01', 'TMA_Time'] == '2026-09-01 15:19:56.490'
    assert matched.loc['0xAA01', 'TMA_Time_Difference_s'] == pytest.approx(29.49) and matched.loc['0xAA01', 'TMA_Service_DL_Bytes'] == 1500
    assert matched.loc[['0xAA02', '0xAA03', '0xAA04'], 'TMA_ME'].isna().all()
    assert tma_logs.stale_datasets(core.repository) == []
    # A larger window matches 0xAA02 with the report of 15:29:56; the fields are written again.
    tma_logs.save_settings(core.repository, ['wap.vodafone.co.uk'], 900)
    assert tma_logs.stale_datasets(core.repository) == [(cdr, 'data')]
    assert tma_logs.fill_dataset(core.repository, cdr, 'data') == 2
    assert tma_logs.matched_summary(core.repository)['matched'] == 2
    # The TMA fields are fields of the CDR, in a section of their own.
    assert tma_logs.is_field('TMA_ECI') and not tma_logs.is_field('ECI')


def test_without_tma_logs_the_cdrs_lose_their_tma_fields(client, tmp_path):
    tma_id, _ = add_tma(tmp_path)
    cdr = add_data_cdr(tmp_path)
    tma_logs.fill_dataset(core.repository, cdr, 'data')
    core.repository.delete_dataset(tma_id)
    tma_logs.forget_datasets(core.repository)
    assert tma_logs.stale_datasets(core.repository) == [(cdr, 'data')]
    assert tma_logs.fill_dataset(core.repository, cdr, 'data') == 0
    assert not any(tma_logs.is_field(column) for column in core.repository.list_dataset_row_columns(cdr))


def test_the_background_job_writes_the_cdrs_and_logs_them(client, tmp_path):
    add_tma(tmp_path)
    cdr = add_data_cdr(tmp_path)
    queued = []
    assert tma_logs.queue_fill(core.repository, queued.append)
    assert tma_logs.fill_tasks(core.repository.db_path)[0]['label'] == 'TMA fields of the CDRs'
    while queued:
        queued.pop(0)()
    event = next(row for row in core.repository.list_logs() if row['action'] == 'tma_logs_fields_filled')
    assert describe_app_event(event['action'], json.loads(event['details'])) == 'TMA fields written in data.csv: 1 tests with a TMA report.'
    assert tma_logs.fill_tasks(core.repository.db_path) == []


def test_admins_change_the_apns_and_window_from_the_workspace(client, tmp_path, monkeypatch):
    client.post('/login', data={'username': 'super', 'password': 'super123'})
    monkeypatch.setattr(core, 'queue_tma_logs_fill', lambda _repository: None)
    page = client.get('/workspace').text
    assert 'id="tma-logs"' in page and 'wap.vodafone.co.uk' in page
    saved = client.post('/workspace/tma-logs/settings', data={'apns': 'wap.vodafone.co.uk, pp.vodafone.co.uk',
                                                              'window_seconds': '120'}, follow_redirects=False)
    assert 'workspace_notice=' in saved.headers['location']
    assert tma_logs.settings(core.repository) == {'apns': ['wap.vodafone.co.uk', 'pp.vodafone.co.uk'], 'window_seconds': 120}
    refused = client.post('/workspace/tma-logs/settings', data={'apns': '', 'window_seconds': '0'}, follow_redirects=False)
    assert 'workspace_error=' in refused.headers['location']


SAMPLES = os.environ.get('DTA_TMA_SAMPLES', '')


@pytest.mark.skipif(not SAMPLES or not Path(SAMPLES).is_dir(), reason='DTA_TMA_SAMPLES (the folder of the manual process '
                    'with TableauPrep1, TableauPrep2 and Script outputs) not given')
def test_the_matching_gives_what_the_correlation_script_gave_on_its_samples():
    root = Path(SAMPLES)
    sessions = pd.read_csv(next((root / 'TableauPrep1' / 'output').glob('*.csv')), dtype=str)
    script = pd.read_csv(next((root / 'Script' / 'output').glob('*.csv')), dtype=str, low_memory=False)
    reports = next((root / 'TableauPrep2' / 'output').glob('*.csv'))
    tests = tma_logs.test_keys(pd.DataFrame({'JOIN_ID': sessions['JOIN_ID'], 'Source_IP': sessions['UE_IP'] + ' (TCP)',
                                             'IMSI': sessions['IMSI'], 'Test_End_Time': sessions['Test_End_Time']}))
    with duckdb.connect() as duck:
        columns = [row[0] for row in duck.execute(f"DESCRIBE SELECT * FROM read_csv('{reports}', all_varchar = true)").fetchall()]
    relation = ('(SELECT ' + ', '.join(f'"{column}" AS "{column.removeprefix("TMA_")}"' for column in columns)
                + f" FROM read_csv('{reports}', all_varchar = true))")
    records = tma_logs.records_sql(relation, [column.removeprefix('TMA_') for column in columns], ['wap.vodafone.co.uk'])
    ours = tma_logs.match_tests(tests, records, 300).set_index('__join_key')
    theirs = script[script['TMA_Time_Difference'].notna()].set_index(script['JOIN_ID'].str.strip().str.lower()
                                                                     [script['TMA_Time_Difference'].notna()])
    assert set(ours.index) == set(theirs.index)
    difference = pd.to_timedelta(theirs.loc[ours.index, 'TMA_Time_Difference']).dt.total_seconds()
    assert ((ours['TMA_Time_Difference_s'] - difference.values).abs() < 1.001).all()
    assert (ours['TMA_ME'] == theirs.loc[ours.index, 'CSV_B_TMA_ME']).all()
