"""The demo of E2E Analysis (see tools/demo_videos/demo_instance.py): what the radio and the core network add to the Data
tests of the demo workspace, as a team has it once it loaded a delivery of each source for its latest campaigns.

- **Core network (TMA Logs):** a delivery with the PCG reports, the AMF mobility events, the SMF session events and the
  configuration of a DRA node, all of one operator (a delivery covers the core of one operator), read by the application
  as one uploaded in Workspace. Three packet gateways, one of them slower, so that comparing them finds something.
- **Radio (Smart Orchestrator Logs):** every second of most capacity tests of every operator, carrier by carrier.

Everything is made up: the SIMs are of the test network 999-70 and the addresses of a private range (demo_instance gives
them to the tests), and the nodes have names of no network.
"""
from __future__ import annotations

import io
import json
import random
import zipfile
from pathlib import Path

CAMPAIGNS = ('2026-Q2', '2026-Q3')
CORE_OPERATOR = 'Operator A'
APN = 'internet'
DELIVERY = 'Demo_Core_Logs_2026_Q2_Q3'
SECONDS_NAME = 'Demo_Smart_Orchestrator_2026_Q2_Q3'
CAPACITY_TESTS = ('FDTT http DL MT', 'FDTT UDP UL ST')
# The gateways: name, its address and the initial round trip of its server and user sides (ms).
GATEWAYS = (('PCG-SOUTH-01', '10.99.1.1', 12, 24), ('PCG-NORTH-01', '10.99.2.1', 15, 27), ('PCG-NORTH-02', '10.99.2.2', 31, 46))
PCG_HEADER = ('ME', 'APN', 'CI', 'CP_IP:IPV4', 'ECI', 'IMSI', 'IRTT_SERVER', 'IRTT_USER', 'TCP_IRTT_SERVER', 'TCP_IRTT_USER',
              'MAX_DL_THROUGHPUT', 'MAX_UL_THROUGHPUT', 'DL_TCP_SEGMENTS', 'UL_TCP_SEGMENTS', 'RTX_DL_TCP_SEGMENTS',
              'RTX_UL_TCP_SEGMENTS', 'RAT', 'SERVICE_DL_BYTES', 'SRC_IP_ADDRESS:IPV4', 'TAC', 'TIME', 'UP_IP:IPV4', 'eNodeB')
AMF_HEADER = ('ME', 'APN', 'CAUSE_CODE_ID', 'EVENT_ID', 'EVENT_RESULT', 'IMSI', 'L_RAT', 'MMEC', 'SUB_CAUSE_CODE', 'TAI:TAC', 'TIME',
              'eCI', 'eNodeB')
SMF_HEADER = ('ME', 'ALLOCATED_UE_ADDRESS:IPV4', 'APN', 'APN_AMBR_DL', 'CAUSE_CODE_ID', 'ECI', 'EVENT_ID', 'EVENT_RESULT', 'IMSI',
              'PDN_TYPE', 'RAT', 'SUB_CAUSE_CODE', 'TAC', 'TIME')
DRA_PEERS = (('PCRF-01', 'Gx', '10.99.8.1', 'UNLOCKED'), ('PCRF-02', 'Gx', '10.99.8.2', 'UNLOCKED'),
             ('OCS-01', 'Gy', '10.99.8.11', 'UNLOCKED'), ('HSS-01', 'S6a', '10.99.8.21', 'UNLOCKED'),
             ('HSS-02', 'S6a', '10.99.8.22', 'LOCKED'))
NO_CAUSE = '#0(NOCAUSECODE)'


def _csv(header, rows) -> str:
    return '\n'.join(';'.join(str(value) for value in row) for row in (header, *rows)) + '\n'


def _dra() -> str:
    lines = ['>show-config', 'ManagedElement=DRA-DEMO-01', '   DscFunction=1', '      DscAdjacentRealm=EPC',
             '         realm="epc.mnc070.mcc999.3gppnetwork.org"', '         DscRemotePeers=1']
    for name, profile, address, state in DRA_PEERS:
        lines += [f'            DscRemotePeer={name}', f'               administrativeState={state}',
                  f'               capabilityProfile="{profile}"', f'               hostIdentity="{name.lower()}.epc"',
                  '               DscRemoteTransportEndpoints=1', f'                  DscTransportEndpoint=sctp-{name}',
                  f'                     endpointAddress="{address}"', '                     up', '                  up',
                  '               up', '            up']
    return '\n'.join([*lines, '         up', '      up', '>exit', ''])


def _delivery(tests, generator: random.Random) -> tuple[list, list, list]:
    import pandas as pd

    pcg, amf, smf = [], [], []
    middle = pd.to_numeric(tests['Mean_Data_Rate'], errors='coerce').groupby(tests['Test_Name']).transform('median')
    stamp = lambda moment: moment.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]  # noqa: E731
    for row, typical in zip(tests.itertuples(index=False), middle):
        start, end = pd.Timestamp(row.Test_Start_Time), pd.Timestamp(row.Test_End_Time)
        length = max((end - start).total_seconds(), 1)
        rate = float(row.Mean_Data_Rate) if pd.notna(row.Mean_Data_Rate) else None
        cell = int(row.Cell_ID)
        enodeb, sector, area, address = cell // 256, cell % 256, 8000 + cell // 256 % 90, row.Source_IP.split(' ')[0]
        # (The slow gateway serves the tests below the median three times as often.)
        slow = rate is not None and rate < typical
        gateway = GATEWAYS[generator.choices(range(3), weights=(3, 3, 5 if slow else 1.6))[0]]
        name, user_plane, server, user = gateway
        rat = 'NR' if row.RAT == 'NR' else 'EUTRAN'
        if generator.random() < .93:
            down, up = generator.randint(9000, 60000), generator.randint(3000, 15000)
            loss = max(.0005, generator.gauss(.006 + (.010 if gateway is GATEWAYS[2] else 0) + (.004 if slow else 0), .003))
            first, second = max(3, generator.gauss(server, 3)), max(8, generator.gauss(user + (9 if slow else 0), 6))
            pcg.append((name, APN, '', user_plane, cell, row.IMSI, f'{first:.0f}', f'{second:.0f}', f'{first * 1.08:.0f}',
                        f'{second * 1.1:.0f}', f'{(rate or 1) * generator.uniform(1.2, 1.7):.1f}',
                        f'{(rate or 1) * generator.uniform(.08, .2):.1f}', down, up, int(down * loss), int(up * loss * .7), rat,
                        generator.randint(5, 90) * 1_000_000, address, area,
                        stamp(end + pd.Timedelta(seconds=generator.uniform(1, 45))), user_plane, enodeb))
        failed = row.Test_Result == 'Failed'
        handovers = generator.choices((0, 1, 2, 3), weights=(5, 3, 2, 1))[0] + (1 if row.G_Level_2 == 'Connecting Roads' else 0)
        moments = sorted(generator.uniform(.05, .95) * length for _ in range(handovers))
        for position, offset in enumerate(moments):
            rejected = generator.random() < (.18 if failed else .02)
            amf.append(('AMF-DEMO-01' if sector % 2 else 'AMF-DEMO-02', '', '#11(UNKNOWN TARGETID)' if rejected else NO_CAUSE, 'L_HANDOVER',
                        'REJECT' if rejected else 'SUCCESS', row.IMSI, 'WB', '10', '', area, stamp(start + pd.Timedelta(seconds=offset)),
                        (sector + position) % 3 + 1, enodeb))
        amf.append(('AMF-DEMO-01' if sector % 2 else 'AMF-DEMO-02', '', NO_CAUSE, 'L_SERVICE_REQUEST', 'SUCCESS', row.IMSI, 'WB', '10', '', area,
                    stamp(end - pd.Timedelta(milliseconds=200)), sector, enodeb))
        rejected = generator.random() < (.22 if failed else .012)
        smf.append(('SMF-DEMO-01', address, APN, 4294960, '#16(REQUEST ACCEPTED)' if not rejected else '#26(INSUFFICIENT RESOURCES)', cell,
                    'SESSION_CREATION', 'REJECT' if rejected else 'SUCCESS', row.IMSI, 'IPV4', rat, '', area,
                    stamp(start + pd.Timedelta(milliseconds=120))))
        if failed and generator.random() < .3:
            smf.append(('SMF-DEMO-01', '', '', '', '#90(UNABLE TO PAGE UE)', '', 'DOWNLINK_DATA_NOTIFICATION', 'REJECT', row.IMSI, '', '', '', '',
                        stamp(start + pd.Timedelta(seconds=length * .6))))
    return pcg, amf, smf


def _seconds(tests, generator: random.Random):
    """Every second of the capacity tests: the throughput of each carrier (kbps) and the radio of the primary ones."""
    import math

    import pandas as pd

    rows = []
    carriers = lambda value: int(str(value)[0]) if str(value)[:1].isdigit() else 0  # noqa: E731 - (3CC)
    for row in tests.itertuples(index=False):
        if pd.isna(row.Mean_Data_Rate) or generator.random() > .82:
            continue
        direction = 'UL' if ' UL ' in f' {row.Test_Name} ' else 'DL'
        channel = 'NetPUSCHThroughputKbps' if direction == 'UL' else 'NetPDSCHThroughputKbps'
        lte, nr = carriers(row.LTE_Carriers), carriers(row.NR_Carriers)
        if direction == 'UL':
            lte, nr = 1, min(1, nr)
        total, start, length = float(row.Mean_Data_Rate) * 1000, pd.Timestamp(row.Test_Start_Time).floor('s'), generator.randint(12, 20)
        nr_share = generator.uniform(.55, .75) if nr else 0
        phase = generator.uniform(0, 6)
        for second in range(length):
            # (The ramp of the first seconds, then a fading of its own, with an occasional dip.)
            level = min(1, .35 + second * .22) * (1 + .22 * math.sin(phase + second * .9) + generator.gauss(0, .07))
            level = max(.04, level * (.35 if generator.random() < .05 else 1))
            item = {'JOIN_ID': row.JOIN_ID, 'SO_Direction': direction, 'SO_Time': start + pd.Timedelta(seconds=second),
                    'SO_Latitude': float(row.Test_Start_Latitude) + second * .00012, 'SO_Longitude': float(row.Test_Start_Longitude) + second * .00016,
                    'SO_LTE_RSRP_01': round(float(row.LTE_PCell_RSRP_Avg) + 3 * math.sin(phase + second * .5), 1),
                    'SO_LTE_SINR_01': round(float(row.LTE_PCell_SINR_Avg) + generator.gauss(0, 1.5), 1),
                    'SO_NR_RSRP_01': round(float(row.NR_PCell_RSRP_Avg) + generator.gauss(0, 1.5), 1) if nr else None,
                    'SO_NR_SINR_01': round(float(row.NR_PCell_SINR_Avg) + generator.gauss(0, 1.5), 1) if nr else None}
            for number, technology, share in ((lte, 'LTE', 1 - nr_share), (nr, 'NR', nr_share)):
                weights = [1 / (index + 1) ** .7 for index in range(number)]
                for index, weight in enumerate(weights, 1):
                    item[f'SO_{technology}_{channel}_{index:02d}'] = round(total * level * share * weight / sum(weights))
            rows.append(item)
    return pd.DataFrame(rows)


def seed(core, root: Path) -> None:
    from src.modules.cdr import cdr_store, tma_logs
    from src.modules.smart_orchestrator import logs

    import pandas as pd

    repository = core.repository
    generator = random.Random(83)
    wanted = ['JOIN_ID', 'Operator', 'Campaign', 'Cell_ID', 'RAT', 'G_Level_2', 'Test_Name', 'Test_Result', 'Test_Start_Time', 'Test_End_Time',
              'Test_Start_Latitude', 'Test_Start_Longitude', 'Mean_Data_Rate', 'LTE_Carriers', 'NR_Carriers', 'LTE_PCell_RSRP_Avg',
              'LTE_PCell_SINR_Avg', 'NR_PCell_RSRP_Avg', 'NR_PCell_SINR_Avg', 'IMSI', 'Source_IP']
    frames, cdrs = [], []
    for row in repository.list_datasets():
        if str(row['dataset_kind']) != 'data' or not any(campaign.replace('-', '_') in row['file_name'] for campaign in CAMPAIGNS):
            continue
        frames.append(cdr_store.read_cdr(repository.db_path, 'data', int(row['id']), wanted))
        cdrs.append(int(row['id']))
    tests = pd.concat(frames, ignore_index=True)

    # The core network: a ZIP as TMA delivers it, read by the application.
    tma_logs.save_settings(repository, [APN], 300, ['ims'])
    pcg, amf, smf = _delivery(tests[tests['Operator'].eq(CORE_OPERATOR) & tests['IMSI'].notna()], generator)
    source = Path(core.active_workspace.input_dir) / f'{DELIVERY}.zip'
    source.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, header, rows in (('PCG_2026_Q2_Q3', PCG_HEADER, pcg), ('AMF_2026_Q2_Q3', AMF_HEADER, amf), ('SMF_2026_Q2_Q3', SMF_HEADER, smf)):
            archive.writestr(f'{DELIVERY}/{name}.csv', _csv(header, rows))
        archive.writestr(f'{DELIVERY}/DRA_DEMO_01_config.log', _dra())
    dataset_id, _created = repository.add_dataset(f'{DELIVERY}.zip', str(source), 'EUSER01')
    repository.update_dataset_profile(dataset_id, status='processing', dataset_kind=tma_logs.KIND)
    tma_logs.process_delivery(repository, dataset_id, source)
    matched = [tma_logs.fill_dataset(repository, cdr, 'data') for cdr in cdrs]

    # The radio, second by second.
    path = logs.source_path(Path(core.active_workspace.input_dir), SECONDS_NAME)
    path.parent.mkdir(parents=True, exist_ok=True)
    seconds = _seconds(tests[tests['Test_Name'].isin(CAPACITY_TESTS)], generator)
    logs.write_source(seconds, path)
    dataset_id, _created = repository.add_dataset(SECONDS_NAME, str(path), 'EUSER02')
    repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind=logs.KIND, row_count=len(seconds),
                                      column_count=len(seconds.columns), summary_json=json.dumps({'so': {'seconds_kept': len(seconds)}}))
    repository.add_log('EUSER01', 'demo_e2e_seeded', json.dumps({'tests': len(tests), 'with_core': sum(max(0, count) for count in matched),
                                                                 'seconds': len(seconds)}))
