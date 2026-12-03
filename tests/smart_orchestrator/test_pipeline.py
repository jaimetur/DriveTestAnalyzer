"""The pipeline that turns the radio logs of Smart Orchestrator into one row per second of the CDR tests."""
from __future__ import annotations

import glob
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.modules.smart_orchestrator import pipeline, queries
from src.modules.smart_orchestrator.connector import ConnectionSettings

SETTINGS = ConnectionSettings(host='so', database='VFUK_DB_5', username='reader', password='secret')


def samples(source, rows):
    """Samples of a source: (time, carrier, values…) for the car BM2 EE of one test."""
    base = {'Date': '2026-05-12', 'Device_Name': 'BM2 EE UK Data', 'Service': 'Capacity DL', 'File_Name': 'f1.mf',
            'Operator': 'EE', 'Raw_Session_Id': 4294967300, 'Raw_Test_Id': 4294967299, 'Latitude': 51.5, 'Longitude': -0.1}
    return pd.DataFrame([{**base, 'Time': time, 'Carrier_Index_Id': carrier, **values} for time, carrier, values in rows])


def test_each_second_keeps_the_mean_of_its_measures_and_the_most_frequent_cell_the_latest_on_a_tie():
    frame = samples('LTE_DL', [
        ('2026-05-12 10:21:40.100', 0, {'PCI_LTE': 44, 'NetPDSCHThroughput': 1000, 'Latitude': 51.0}),
        ('2026-05-12 10:21:40.300', 0, {'PCI_LTE': 44, 'NetPDSCHThroughput': 2000, 'Latitude': 52.0}),
        ('2026-05-12 10:21:40.900', 0, {'PCI_LTE': 45, 'NetPDSCHThroughput': 3000, 'Latitude': 53.0}),
        ('2026-05-12 10:21:41.200', 0, {'PCI_LTE': 200, 'NetPDSCHThroughput': 10}),
        ('2026-05-12 10:21:41.700', 0, {'PCI_LTE': 270, 'NetPDSCHThroughput': None}),
        ('2026-05-12 10:21:41.100', 1, {'PCI_LTE': 7, 'NetPDSCHThroughput': 5}),
    ])
    binned = pipeline.bin_seconds(frame).set_index(['Carrier_Index_Id', 'Second'])
    first = binned.loc[(0, pd.Timestamp('2026-05-12 10:21:40'))]
    assert first['NetPDSCHThroughput'] == 2000 and first['PCI_LTE'] == '44' and first['Latitude'] == pytest.approx(52.0)
    # A tie: the value of the latest sample of the second; a missing measure is left out of the mean.
    second = binned.loc[(0, pd.Timestamp('2026-05-12 10:21:41'))]
    assert second['PCI_LTE'] == '270' and second['NetPDSCHThroughput'] == 10
    assert len(binned) == 3 and binned.loc[(1, pd.Timestamp('2026-05-12 10:21:41'))]['PCI_LTE'] == '7'


def test_each_carrier_of_each_source_has_columns_of_its_own_and_a_cell_comes_from_the_radio_first():
    second = pd.Timestamp('2026-05-12 10:21:40')
    identity = {'Device_Name': 'BM2 EE UK Data', 'Second': second, 'Service': 'Capacity DL', 'File_Name': 'f1.mf',
                'Operator': 'EE', 'Raw_Session_Id': '1', 'Raw_Test_Id': '2', 'Latitude': 51.5, 'Longitude': -0.1}
    binned = {
        'LTE_DL': pd.DataFrame([{**identity, 'Carrier_Index_Id': 0, 'NetPDSCHThroughput': 100.0, 'CGI': 'dl-cell'},
                                {**identity, 'Carrier_Index_Id': 1, 'NetPDSCHThroughput': 50.0, 'CGI': 'dl-cell-2'},
                                {**identity, 'Carrier_Index_Id': 7, 'NetPDSCHThroughput': 1.0, 'CGI': 'far'}]),
        'LTE_UL': pd.DataFrame([{**identity, 'Carrier_Index_Id': 0, 'Pathloss': 110.0}]),
        'LTE_Radio': pd.DataFrame([{**identity, 'Carrier_Index_Id': 0, 'RSRP': -90.0, 'CGI': 'radio-cell'}]),
        'NR_DL': pd.DataFrame([{**identity, 'Carrier_Index_Id': 2, 'NR_TB_Rate': 3.0}]),
    }
    wide, dropped = pipeline.carriers_to_columns(binned)
    row = wide.iloc[0]
    assert len(wide) == 1 and dropped == {'LTE_DL': 1}
    assert (row['LTE_NetPDSCHThroughputKbps_01'], row['LTE_NetPDSCHThroughputKbps_02']) == (100.0, 50.0)
    assert row['LTE_RSRP_01'] == -90.0 and row['LTE_UL_Pathloss_01'] == 110.0 and row['NR_DL_TB_Rate_03'] == 3.0
    # The cell of a carrier comes from the radio first, then the downlink.
    assert (row['LTE_CGI_01'], row['LTE_CGI_02']) == ('radio-cell', 'dl-cell-2')
    assert (row['File_Name'], row['Raw_Test_Id'], row['Service']) == ('f1.mf', '2', 'Capacity DL')


def test_a_test_of_smart_orchestrator_takes_the_join_id_of_the_cdr_test_ending_in_the_same_second():
    sessions = pd.DataFrame([
        {'Operator': 'EE', 'File_Name': 'f1.mf', 'Raw_Session_Id': 10, 'Raw_Test_Id': 11, 'Model': 'S24',
         'End_Time': '2026-05-12 10:22:15.120'},
        {'Operator': 'O2 (UK)', 'File_Name': 'f2.mf', 'Raw_Session_Id': 10, 'Raw_Test_Id': 11, 'Model': 'S24',
         'End_Time': '2026-05-12 11:00:00.999'},
        {'Operator': 'EE', 'File_Name': 'f3.mf', 'Raw_Session_Id': 20, 'Raw_Test_Id': 21, 'Model': 'S24',
         'End_Time': '2026-05-12 12:00:00.000'},
    ])
    cdr = pd.DataFrame([
        {'JOIN_ID': 'J1', 'Operator': 'ee', 'File_Name': 'f1.mf', 'Test_End_Time': '12.5.2026 10:22:15.480'},
        # (One second apart: accepted when no test ends in the same second.)
        {'JOIN_ID': 'J2', 'Operator': 'O2 (UK)', 'File_Name': 'f2.mf', 'Test_End_Time': '12.5.2026 11:00:01.010'},
        {'JOIN_ID': 'J3', 'Operator': 'EE', 'File_Name': 'other.mf', 'Test_End_Time': '12.5.2026 12:00:00.000'},
    ])
    ids = pipeline.test_join_ids(sessions, cdr).set_index('File_Name')
    assert ids['JOIN_ID'].to_dict() == {'f1.mf': 'J1', 'f2.mf': 'J2'}


def test_the_seconds_take_the_join_id_of_the_test_of_their_own_log_file_since_ids_repeat_between_files():
    second = pd.Timestamp('2026-05-12 10:21:40')
    wide = pd.DataFrame([
        {'Device_Name': 'BM2 EE UK Data', 'Second': second, 'Service': 'Capacity DL', 'File_Name': 'f1.mf',
         'Operator': 'EE', 'Raw_Session_Id': 4294967300, 'Raw_Test_Id': '4294967299', 'Latitude': 51.5,
         'Longitude': -0.1, 'LTE_RSRP_01': -90.0},
        {'Device_Name': 'BM2 EE UK Data', 'Second': second + pd.Timedelta(days=9), 'Service': 'Capacity UL',
         'File_Name': 'f2.mf', 'Operator': 'EE', 'Raw_Session_Id': 4294967300, 'Raw_Test_Id': 4294967299,
         'Latitude': 51.6, 'Longitude': -0.2, 'LTE_RSRP_01': -100.0},
    ])
    ids = pd.DataFrame([{'File_Name': 'f1.mf', 'Raw_Session_Id': '4294967300', 'Raw_Test_Id': 4294967299.0,
                         'Model': 'S24', 'JOIN_ID': 'J1'},
                        {'File_Name': 'f2.mf', 'Raw_Session_Id': 4294967300, 'Raw_Test_Id': 4294967299,
                         'Model': 'S24', 'JOIN_ID': 'J2'}])
    result = pipeline.join_ids(wide, ids)
    assert list(result.columns[:len(pipeline.BASE_COLUMNS)]) == list(pipeline.BASE_COLUMNS)
    # Every field of Smart Orchestrator starts with SO_.
    assert result[['JOIN_ID', 'SO_Direction', 'SO_LTE_RSRP_01']].values.tolist() == [['J1', 'DL', -90.0], ['J2', 'UL', -100.0]]
    assert all(name.startswith('SO_') for name in result.columns if name != 'JOIN_ID')


class Cursor:
    def __init__(self, calls, stop_after=None):
        self.calls, self.rows, self.stop_after = calls, [], stop_after

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params):
        self.calls.append((sql, list(params)))
        self.description = [('File_Name',), ('Value',)]
        self.rows = [[[name, 1] for name in params]]

    def fetchmany(self, _size):
        return self.rows.pop() if self.rows else []


class Connection:
    def __init__(self, calls):
        self.calls, self.closed = calls, False

    def cursor(self):
        return Cursor(self.calls)

    def close(self):
        self.closed = True


def test_the_extraction_reads_only_the_log_files_of_the_cdrs_in_blocks_and_can_be_stopped(monkeypatch):
    calls = []
    opened = []
    monkeypatch.setattr(pipeline, 'FILES_PER_QUERY', 2)

    def connector(settings):
        opened.append(Connection(calls))
        return opened[-1]

    files = ['a.mf', 'b.mf', 'c.mf', 'a.mf', '']
    extraction = pipeline.extract(SETTINGS, files, connector=connector)
    assert opened[0].closed and len(calls) == 7 * 2
    assert all(sql.lstrip().upper().startswith('SELECT') and ';' not in sql for sql, _params in calls)
    assert [params for _sql, params in calls[:2]] == [['a.mf', 'b.mf'], ['c.mf']]
    assert extraction.rows['LTE_DL'] == 3 and len(extraction.sessions) == 3
    with pytest.raises(pipeline.Stopped):
        pipeline.extract(SETTINGS, files, connector=connector, should_stop=lambda: True)
    assert opened[-1].closed


def test_every_query_reads_the_capacity_tests_of_the_files_given():
    for source in queries.SOURCES.values():
        sql = source.sql(3)
        assert "LIKE 'Capacity%%'" in sql and sql.count('%s') == 3 and '[Carrier_Index_Id]' in sql
        # The driver formats the parameters in the pyformat style: the SQL is valid once formatted.
        assert "LIKE 'Capacity%'" in sql % ("'a'", "'b'", "'c'")
    assert queries.sessions_sql(2).count('%s') == 2 and '[End_Time]' in queries.sessions_sql(2)


SAMPLES = os.environ.get('DTA_SMART_ORCHESTRATOR_SAMPLES', '')


def _step_frame(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path, sep='\t', dtype=str)
    frame = frame.loc[:, ~frame.columns.str.startswith('Unnamed')]
    frame = frame[frame['Date'] != 'Date'].copy()
    frame['Second'] = pd.to_datetime(frame['Date'] + ' ' + frame['bin_key'].str[2:].str.replace(r'\.00$', '', regex=True),
                                     format='mixed')
    return frame


@pytest.mark.skipif(not SAMPLES or not Path(SAMPLES).is_dir(), reason='DTA_SMART_ORCHESTRATOR_SAMPLES (the Log_processing '
                    'folder of the manual process) not given')
def test_the_pipeline_gives_what_the_manual_process_gave_on_its_samples():
    """Parity with ubin (step0 → step1) and the Pentaho job (step1 → step2) on the samples of the manual process.

    The measures and positions are those of ubin to 2 decimals; the identities (cell, PCI, channel) are its most frequent
    value, and on a tie ubin chose one without a fixed rule (about 1% of the seconds): they are not compared then.
    """
    root = Path(SAMPLES)
    binned = {}
    for source in pipeline.SOURCE_NAMES:
        mine = pipeline.bin_seconds(pd.read_csv(root / 'step0_export' / f'{source}.csv', dtype=str))
        ubin = _step_frame(root / 'step1_export_txt_bin' / f'{source}_bin.txt')
        mine['Carrier_Index_Id'] = mine['Carrier_Index_Id'].astype(str)
        merged = mine.merge(ubin, on=['Device_Name', 'Service', 'Carrier_Index_Id', 'Second'], suffixes=('', '_ubin'))
        assert len(merged) == len(mine) == len(ubin), source
        for column in mine.columns:
            if f'{column}_ubin' not in merged or column in pipeline.IDENTITY_FIELDS:
                continue
            ours, theirs = pd.to_numeric(merged[column], errors='coerce'), pd.to_numeric(merged[f'{column}_ubin'], errors='coerce')
            if theirs.notna().any():
                assert np.allclose(ours.round(2), theirs, atol=0.0101, equal_nan=True), (source, column)
        binned[source] = ubin.rename(columns={'latitude': 'Latitude', 'longitude': 'Longitude'}).drop(
            columns=['bin_key', 'time', 'file', 'Date', 'CarrierIndexName'], errors='ignore')
    wide, _dropped = pipeline.carriers_to_columns(binned)
    compared = 0
    for path in glob.glob(str(root / 'step2_export_txt_bin_output' / '*.txt')):
        if not os.path.getsize(path):
            continue
        pentaho = _step_frame(Path(path)).assign(Device_Name=Path(path).stem)
        merged = wide.merge(pentaho, on=['Device_Name', 'Second'], suffixes=('', '_pentaho'))
        for column in pentaho.columns:
            if not re.search(r'_\d\d$', column) or column.startswith(('device_', 'file_', 'Carrier_Index_Id')):
                continue
            ours = re.sub(r'^(LTE|NR)_DL_Pathloss', r'\1_UL_Pathloss', column)
            theirs = merged[column]
            if ours not in merged or not theirs.notna().any():
                continue
            numbers = pd.to_numeric(theirs, errors='coerce')
            if numbers[theirs.notna()].notna().all():
                assert np.allclose(pd.to_numeric(merged[ours], errors='coerce')[theirs.notna()], numbers[theirs.notna()],
                                   atol=0.011), column
            else:
                assert (merged[ours][theirs.notna()].astype(str) == theirs[theirs.notna()].astype(str)).all(), column
            compared += 1
        for ours, theirs in (('File_Name', 'File_Name_pentaho'), ('Raw_Test_Id', 'Raw_Test_Id_pentaho')):
            assert (merged[ours].astype(str) == merged[theirs].astype(str)).all()
    assert compared > 100
