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
    assert row['status'] == 'ready' and Path(row['stored_path']).name == 'PCG.parquet'
    assert Path(row['stored_path']).parent.name == 'PCG_Q3_1_4.tma' and not (tmp_path / 'input' / 'PCG_Q3_1_4.csv').exists()
    with duckdb.connect() as duck:
        records = duck.execute(f"SELECT * FROM read_parquet('{tma_logs.records_path(core.repository.db_path, dataset_id)}') "
                               'ORDER BY __time').df()
    first = records.iloc[0]
    assert (first['TMA_PCG_ME'], first['TMA_PCG_CP_IP'], first['TMA_PCG_UE_IP'], first['TMA_PCG_eNodeB']) == ('cPCGGR01', '10.129.71.224', '10.9.84.106', '1680')
    assert (first['TMA_PCG_Service_DL_Bytes'], first['TMA_PCG_Max_DL_Throughput'], first['TMA_PCG_IRTT_Server'],
            first['TMA_PCG_IP_DL_Burst_Throughput'], first['TMA_PCG_Records']) == (1500.0, 9000.0, 30.0, 3400.0, 2.0)
    # MSISDN and IMEISV are never kept.
    assert not any('MSISDN' in column or 'IMEISV' in column for column in records.columns)


def test_each_cdr_test_takes_the_report_of_its_ue_ip_and_imsi_nearest_to_its_end_within_the_window(client, tmp_path):
    add_tma(tmp_path)
    cdr = add_data_cdr(tmp_path)
    assert tma_logs.stale_datasets(core.repository) == [(cdr, 'data')]
    # 0xAA01 (29 s before the report of 15:19:56) and 0xAA02 (10 min 4 s after that of 15:29:56: too far, 300 s at most);
    # 0xAA03 matches by UDP and 0xAA04 has another SIM.
    assert tma_logs.fill_dataset(core.repository, cdr, 'data') == 2
    fields = cdr_store.read_cdr(core.repository.db_path, 'data', cdr, ['JOIN_ID', 'TMA_PCG_ME', 'TMA_PCG_ECI', 'TMA_PCG_Time',
                                                                       'TMA_PCG_Time_Difference_s', 'TMA_PCG_Service_DL_Bytes'])
    matched = fields.set_index('JOIN_ID')
    assert matched.loc['0xAA01', 'TMA_PCG_ME'] == 'cPCGGR01' and matched.loc['0xAA01', 'TMA_PCG_Time'] == '2026-09-01 15:19:56.490'
    assert matched.loc['0xAA01', 'TMA_PCG_Time_Difference_s'] == pytest.approx(29.49) and matched.loc['0xAA01', 'TMA_PCG_Service_DL_Bytes'] == 1500
    assert matched.loc['0xAA03', 'TMA_PCG_ME'] == 'cPCGGR01'
    assert matched.loc[['0xAA02', '0xAA04'], 'TMA_PCG_ME'].isna().all()
    assert tma_logs.stale_datasets(core.repository) == []
    # A larger window matches 0xAA02 with the report of 15:29:56; the fields are written again.
    tma_logs.save_settings(core.repository, ['wap.vodafone.co.uk'], 900)
    assert tma_logs.stale_datasets(core.repository) == [(cdr, 'data')]
    assert tma_logs.fill_dataset(core.repository, cdr, 'data') == 3
    assert tma_logs.matched_summary(core.repository)['matched'] == 3
    # The TMA fields are fields of the CDR, in a section of their own.
    assert tma_logs.is_field('TMA_PCG_ECI') and not tma_logs.is_field('ECI')
    assert tma_logs.category_of('TMA_AMF_Handovers') == 'TMA Logs · AMF'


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
    assert describe_app_event(event['action'], json.loads(event['details'])) == 'TMA fields written in data.csv: 2 tests with a TMA report.'
    assert tma_logs.fill_tasks(core.repository.db_path) == []


def test_admins_change_the_apns_and_window_from_the_workspace(client, tmp_path, monkeypatch):
    client.post('/login', data={'username': 'super', 'password': 'super123'})
    monkeypatch.setattr(core, 'queue_tma_logs_fill', lambda _repository: None)
    page = client.get('/workspace').text
    assert 'id="tma-logs"' in page and 'wap.vodafone.co.uk' in page
    saved = client.post('/workspace/tma-logs/settings', data={'apns': 'wap.vodafone.co.uk, pp.vodafone.co.uk',
                                                              'window_seconds': '120'}, follow_redirects=False)
    assert 'workspace_notice=' in saved.headers['location']
    assert tma_logs.settings(core.repository) == {'apns': ['wap.vodafone.co.uk', 'pp.vodafone.co.uk'],
                                                  'voice_apns': list(tma_logs.DEFAULT_VOICE_APNS), 'window_seconds': 120}
    # The APNs of the voice calls, apart.
    client.post('/workspace/tma-logs/settings', data={'apns': 'wap.vodafone.co.uk', 'voice_apns': 'ims; ims.5g',
                                                      'window_seconds': '300'}, follow_redirects=False)
    assert tma_logs.settings(core.repository)['voice_apns'] == ['ims', 'ims.5g']
    refused = client.post('/workspace/tma-logs/settings', data={'apns': '', 'window_seconds': '0'}, follow_redirects=False)
    assert 'workspace_error=' in refused.headers['location']


AMF_HEADER = ['ME', 'APN', 'BEARERS[EPS BEARER ID,BEARER QCI]', 'CAUSE_CODE_ID', 'EVENT_ID', 'EVENT_RESULT', 'IMSI', 'L_RAT',
              'MMEC', 'SUB_CAUSE_CODE', 'TAI:TAC', 'TIME', 'eCI', 'eNodeB']
SMF_HEADER = ['ME', 'ALLOCATED_UE_ADDRESS:IPV4', 'APN', 'APN_AMBR_DL', 'CAUSE_CODE_ID', 'ECI', 'EVENT_ID', 'EVENT_RESULT', 'IMSI',
              'PDN_TYPE', 'RAT', 'SUB_CAUSE_CODE', 'TAC', 'TIME']
DRA_LOG = """Banner of the node
>show-config
ManagedElement=XBEvDRA01EL
   DscFunction=1
      DscAdjacentRealm=EPC
         realm="epc.mnc015.mcc234.3gppnetwork.org"
         DscRemotePeers=1
            DscRemotePeer=PCRF01
               administrativeState=UNLOCKED
               capabilityProfile="Gx"
               hostIdentity="pcrf01.epc"
               DscRemoteTransportEndpoints=1
                  DscTransportEndpoint=sctp-PCRF01
                     endpointAddress="10.0.0.8"
                     up
                  up
               up
            up
         up
      up
>exit
"""


def semicolon_csv(header, rows):
    # (As TMA writes them: ; between values and no quotes, values with commas and quotes inside.)
    return '\n'.join(';'.join(row) for row in [header, *rows]) + '\n'


def delivery_zip(tmp_path, name='TMA Logs_0901_0902.zip'):
    import io
    import zipfile

    (tmp_path / 'input').mkdir(exist_ok=True)
    pcg = io.BytesIO()
    with zipfile.ZipFile(pcg, 'w') as inner:
        inner.writestr('PCG_Q3_1_4.csv', pd.DataFrame(pcg_rows(), columns=HEADER).to_csv(index=False, sep=';'))
    amf_rows = [
        # During 0xBB01 (15:19:00 – 15:19:30): a handover rejected and one done; the cell is eNodeB × 256 + eCI.
        ['cPCCBK01-MM', '', '[5,5]', '#11(UNKNOWN TARGETID)', 'L_HANDOVER', 'REJECT', SIM, 'WB', '88', '#747(DNS LOOKUP FAILED)',
         '8257', '2026-09-01 15:19:10.000', '20', '1680'],
        ['cPCCBK01-MM', '', '[5,5]', '#0(NOCAUSECODE)', 'L_HANDOVER', 'SUCCESS', SIM, 'WB', '88', '', '8257',
         '2026-09-01 15:19:20.000', '21', '1680'],
        # An IMS bearer of the SIM: of another APN, not of the test.
        ['cPCCBK01-MM', 'ims.mnc015.mcc234.gprs', '["234","15",1]', '#0(NOCAUSECODE)', 'L_BEARER_MODIFY', 'REJECT', SIM, 'WB',
         '88', '', '8257', '2026-09-01 15:19:25.000', '21', '1680'],
    ]
    smf_rows = [
        ['cPCCGL02-SM', '10.9.84.106', 'wap.vodafone.co.uk.mnc015.mcc234.gprs', '4294960', '#16(REQUEST ACCEPTED)', '430124',
         'SESSION_CREATION', 'SUCCESS', SIM, 'IPV4', 'LTE', '', '8257', '2026-09-01 15:18:00.000'],
        ['cPCCGL02-SM', '', '', '', '#90(UNABLE TO PAGE UE)', '', 'DOWNLINK_DATA_NOTIFICATION', 'REJECT', SIM, '', '', '#23(MME UNABLE TO PAGE UE)',
         '', '2026-09-01 15:19:15.000'],
    ]
    path = tmp_path / 'input' / name
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('TMA Logs_0901_0902/PCG_Q3_1_4.csv.zip', pcg.getvalue())
        archive.writestr('TMA Logs_0901_0902/AMF - SMF Q3/Q3_BM_1_2_Sep.csv', semicolon_csv(AMF_HEADER, amf_rows))
        archive.writestr('TMA Logs_0901_0902/AMF - SMF Q3/SMF_Q3_1_2.csv', semicolon_csv(SMF_HEADER, smf_rows))
        # The same export again, zipped: read once.
        smf = io.BytesIO()
        with zipfile.ZipFile(smf, 'w') as inner:
            inner.writestr('SMF_Q3_1_2.csv', semicolon_csv(SMF_HEADER, smf_rows))
        archive.writestr('TMA Logs_0901_0902/AMF - SMF Q3/SMF_Q3_1_2.csv.zip', smf.getvalue())
        archive.writestr('TMA Logs_0901_0902/DRABE01_config.log', DRA_LOG)
        archive.writestr('TMA Logs_0901_0902/notes.pdf', b'%PDF')
        archive.writestr('__MACOSX/TMA Logs_0901_0902/._DRABE01_config.log', b'mac')
    dataset_id, _created = core.repository.add_dataset(name, str(path), 'super')
    core.repository.update_dataset_profile(dataset_id, status='processing', dataset_kind=tma_logs.KIND)
    return dataset_id, tma_logs.process_delivery(core.repository, dataset_id, path)


def test_a_whole_delivery_is_read_at_once_each_file_by_its_columns(client, tmp_path):
    dataset_id, result = delivery_zip(tmp_path)
    assert set(result['sources']) == {'PCG', 'AMF', 'SMF', 'DRA'} and result['files'] == 4 and result['skipped'] == 2
    row = core.repository.get_dataset(dataset_id)
    files = tma_logs.source_files(row['stored_path'])
    assert set(files) == {'PCG', 'AMF', 'SMF', 'DRA'} and Path(row['stored_path']) == files['PCG']
    summary = tma_logs.dataset_summary(row)
    assert summary['sources']['AMF']['events'] == 3 and summary['sources']['AMF']['failed'] == 2
    assert summary['sources']['SMF']['events'] == 2 and summary['skipped'][0]['file'].endswith('notes.pdf')
    assert summary['skipped'][1]['reason'].startswith('same content as ')
    with duckdb.connect() as duck:
        # Every column of each source is kept, its values whole (commas and quotes inside).
        amf = duck.execute(f"SELECT * FROM read_parquet('{files['AMF']}') ORDER BY TIME").df()
    assert list(amf.columns) == AMF_HEADER and amf.loc[2, 'BEARERS[EPS BEARER ID,BEARER QCI]'] == '["234","15",1]'
    peers = tma_logs.dra_peers(files['DRA'])
    assert peers == [{'node': 'XBEvDRA01EL', 'peer': 'PCRF01', 'realm': 'epc.mnc015.mcc234.3gppnetwork.org',
                      'host': 'pcrf01.epc', 'profile': 'Gx', 'state': 'UNLOCKED', 'reason': '', 'addresses': ['10.0.0.8']}]
    # Deleting it removes its sources.
    core.repository.delete_dataset(dataset_id)
    folder = files['PCG'].parent
    os.utime(folder, (0, 0))
    tma_logs.forget_datasets(core.repository, folder.parent)
    assert not folder.exists()


def test_each_cdr_test_takes_the_amf_and_smf_events_of_its_sim_and_its_state_at_the_end(client, tmp_path):
    delivery_zip(tmp_path)
    source = tmp_path / 'data2.csv'
    source.write_text('test source', encoding='utf-8')
    rows = pd.DataFrame({
        'JOIN_ID': ['0xBB01', '0xBB02'], 'Operator': ['Vodafone UK'] * 2, 'Source_IP': ['10.9.84.106 (TCP)'] * 2,
        'IMSI': [float(SIM)] * 2, 'Test_Start_Time': ['1.9.2026 15:19:00.000', '1.9.2026 18:00:00.000'],
        'Test_End_Time': ['1.9.2026 15:19:30.000', '1.9.2026 18:00:10.000'], 'Campaign': ['UK_Q3_2026'] * 2,
    })
    cdr, _created = core.repository.add_dataset('data2.csv', str(source), 'super')
    core.repository.replace_dataset_rows(cdr, rows)
    core.repository.update_dataset_profile(cdr, status='ready', progress=100, dataset_kind='data', nr_mode='NSA',
                                           row_count=len(rows), column_count=len(rows.columns), processed_at=local_now_iso())
    core.repository.set_workspace_state(cdr_store.ONLY_COPIES_STATE_KEY, '1')
    repository = core.Repository(core.active_workspace.database_path, global_db_path=core.repository.global_db_path)
    cdr_store.start_store_sync(repository, lambda run: run(), lambda: cdr_store.included_cdrs(repository))
    assert tma_logs.fill_dataset(core.repository, cdr, 'data') == 1
    fields = cdr_store.read_cdr(core.repository.db_path, 'data', cdr, ['JOIN_ID', *tma_logs.all_fields(('AMF', 'SMF'))])
    test = fields.set_index('JOIN_ID').loc['0xBB01']
    assert (test['TMA_AMF_Events'], test['TMA_AMF_Handovers'], test['TMA_AMF_Failed_Handovers']) == (2, 2, 1)
    assert test['TMA_AMF_Failures'] == 'L_HANDOVER REJECT: #11(UNKNOWN TARGETID) / #747(DNS LOOKUP FAILED)'
    assert test['TMA_AMF_Event_Types'] == 'L_HANDOVER ×2'
    assert (test['TMA_AMF_RAT'], test['TMA_AMF_ECI'], test['TMA_AMF_TAC']) == ('LTE', str(1680 * 256 + 21), '8257')
    assert (test['TMA_SMF_Events'], test['TMA_SMF_Failed_DL_Data_Notifications']) == (1, 1)
    assert (test['TMA_SMF_APN'], test['TMA_SMF_UE_IP'], test['TMA_SMF_APN_AMBR_DL']) == ('wap.vodafone.co.uk', '10.9.84.106', 4294960)
    # 0xBB02, hours later, has no event and no state of its SIM that recent.
    assert pd.isna(fields.set_index('JOIN_ID').loc['0xBB02', 'TMA_AMF_Events'])
    datasets = tma_logs.ready_datasets(core.repository)
    events = tma_logs.test_events(datasets, SIM, pd.Timestamp('2026-09-01 15:19:00'), pd.Timestamp('2026-09-01 15:19:30'))
    assert list(events['source']) == ['SMF', 'AMF', 'SMF', 'AMF', 'AMF', 'PCG']
    assert events['in_test'].tolist() == [False, True, True, True, True, False] and events['failed'].sum() == 3


def test_a_voice_cdr_takes_the_amf_and_smf_events_of_its_calls_and_unchanged_fields_are_not_written_again(client, tmp_path, monkeypatch):
    delivery_zip(tmp_path)
    source = tmp_path / 'voice.csv'
    source.write_text('test source', encoding='utf-8')
    rows = pd.DataFrame({
        'JOIN_ID': ['0xCC01'], 'Operator': ['Vodafone UK'], 'IMSI_A': [float(SIM)], 'Call_Status': ['Completed'],
        'Call_Start_Time': ['1.9.2026 15:19:00.000'], 'Call_End_Time': ['1.9.2026 15:19:30.000'], 'Campaign': ['UK_Q3_2026'],
    })
    cdr, _created = core.repository.add_dataset('voice.csv', str(source), 'super')
    core.repository.replace_dataset_rows(cdr, rows)
    core.repository.update_dataset_profile(cdr, status='ready', progress=100, dataset_kind='voice', nr_mode='NSA',
                                           row_count=len(rows), column_count=len(rows.columns), processed_at=local_now_iso())
    core.repository.set_workspace_state(cdr_store.ONLY_COPIES_STATE_KEY, '1')
    repository = core.Repository(core.active_workspace.database_path, global_db_path=core.repository.global_db_path)
    cdr_store.start_store_sync(repository, lambda run: run(), lambda: cdr_store.included_cdrs(repository))
    assert tma_logs.fill_dataset(core.repository, cdr, 'voice') == 1
    columns = core.repository.list_dataset_row_columns(cdr)
    # The calls take the AMF and SMF fields (those of the APNs of the voice calls: the IMS bearer is theirs), never
    # those of the PCG.
    assert 'TMA_AMF_Events' in columns and not any(column.startswith('TMA_PCG_') for column in columns)
    call = cdr_store.read_cdr(core.repository.db_path, 'voice', cdr, ['TMA_AMF_Events', 'TMA_AMF_Failed_Events']).iloc[0]
    assert (call['TMA_AMF_Events'], call['TMA_AMF_Failed_Events']) == (3, 2)
    # Without IMS among the APNs of the voice calls, its IMS bearer is not its own.
    tma_logs.save_settings(core.repository, ['wap.vodafone.co.uk'], 300, ['internet'])
    assert tma_logs.fill_dataset(core.repository, cdr, 'voice') == 1
    call = cdr_store.read_cdr(core.repository.db_path, 'voice', cdr, ['TMA_AMF_Events']).iloc[0]
    assert call['TMA_AMF_Events'] == 2
    tma_logs.save_settings(core.repository, ['wap.vodafone.co.uk'], 300, list(tma_logs.DEFAULT_VOICE_APNS))
    assert tma_logs.fill_dataset(core.repository, cdr, 'voice') == 1
    # Written again with the same fields, its copy is left as it is.
    writes = []
    monkeypatch.setattr(cdr_store, 'change_copy_columns', lambda *args, **kwargs: writes.append(args) or True)
    assert tma_logs.fill_dataset(core.repository, cdr, 'voice') == 1 and writes == []


def test_e2e_analysis_shows_the_sources_of_tma(client, tmp_path):
    delivery_zip(tmp_path)
    cdr = add_data_cdr(tmp_path)
    tma_logs.fill_dataset(core.repository, cdr, 'data')
    client.post('/login', data={'username': 'super', 'password': 'super123'})
    page = client.get('/e2e-analysis?tab=tma-logs&test=0xAA01')
    assert page.status_code == 200
    panels = ['CDR Tests With TMA By Source', 'Tests With A PCG Report By CDR', 'Initial RTT And Retransmissions',
              'Mobility During The Tests', 'Sessions During The Tests']
    assert sorted(panels, key=page.text.index) == panels
    for tip in ('4G: PGW-U and SGW-U', '5G: UPF', '4G: MME', '5G: AMF', '4G: PGW-C and SGW-C', '5G: SMF'):
        assert tip in page.text
    for text in ('PCG / User Plane', 'AMF / Mobility', 'SMF / Session Management', 'CDR Tests With TMA By Source', 'Mobility During The Tests', 'Sessions During The Tests',
                 'Every Event Of The SIM Of A Test', 'Diameter Routing Of The Core', 'PCRF01'):
        assert text in page.text
    preview = client.get(f'/workspace/preview/{tma_logs.ready_datasets(core.repository)[0]["id"]}?source_sheet=AMF')
    assert preview.status_code == 200 and 'L_HANDOVER' in preview.text and 'Source of TMA' in preview.text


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
    assert ((ours['TMA_PCG_Time_Difference_s'] - difference.values).abs() < 1.001).all()
    assert (ours['TMA_PCG_ME'] == theirs.loc[ours.index, 'CSV_B_TMA_ME']).all()


def test_pcg_start_and_multiple_addresses_require_one_node(client, tmp_path):
    dataset_id, _ = add_tma(tmp_path)
    path = tma_logs.records_path(core.repository.db_path, dataset_id)
    keys = tma_logs.test_keys(pd.DataFrame({
        'JOIN_ID': ['ping', 'other'], 'IMSI': [SIM, SIM],
        'Source_IP': ['10.0.0.2 (UDP), 10.9.84.106 (ICMP)', '10.0.0.1 (UDP)'],
        'Test_End_Time': [None, None], 'Test_Start_Time': ['2026-09-01 15:20:00'] * 2,
    }))
    records = f"SELECT * FROM read_parquet('{path}')"
    matched = tma_logs.match_tests(keys, records, 300, diagnostics=True).set_index(tma_logs.KEY_COLUMN)
    assert matched.loc['ping', tma_logs.METHOD] == 'ICMP / start'
    assert matched.loc['ping', tma_logs.CONFIDENCE] == 'Medium'
    assert matched.loc['other', tma_logs.REASON] == 'No matching report in window'
    conflict = records + f" UNION ALL SELECT * REPLACE ('B' AS TMA_PCG_ME, '10.0.0.2' AS __ip) FROM ({records})"
    result = tma_logs.match_tests(keys, conflict, 300, diagnostics=True).set_index(tma_logs.KEY_COLUMN)
    assert result.loc['ping', tma_logs.REASON] == 'Multiple PCG nodes'
    assert pd.isna(result.loc['ping', 'TMA_PCG_ME'])
