"""The demo of RadioLogs RCA (see tools/demo_videos/demo_instance.py): the RadioLogs RCA of the demo workspace as a team
has it after its last campaign, run by this server every night.

- Its settings: In this server, Nightly, the logs downloaded from ``logs.demo.test`` (a name of the reserved ``.test``
  domain, which no network resolves) with no password, so nothing is ever downloaded. Besides, the demo instance never
  runs its schedules, so the pipeline never runs.
- Its days: those of the latest campaign, as its runner keeps them (``radiologs_rca_state.sqlite``), each with its run
  imported (the results of ``seeds/dt-analyzer-rca.py`` are those runs), the newest one not on the server yet and the one
  before it failed; the older days processed with V1.1, the others with V1.2.
- What stage 1 kept of the last days (``OUTPUT/days/<day>/Consolidated_Dataset.csv``): the radio each side of their
  Voice calls measured before the failure, as the findings of ``seeds/dt-analyzer-rca.py`` read it, so that Compare Two
  Versions and the Dry Run run stage 2 of the versions on them, here.
- Access to RCA Logic: User C edits it and User D views it.
"""
from __future__ import annotations

import csv
import json
import sqlite3
import zlib
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

CAMPAIGN = '2026-Q3'
DOWNLOAD_HOST = 'logs.demo.test'
# The days processed with the first version of the logic (the others with the second one).
FIRST_VERSION, SECOND_VERSION, SECOND_FROM = 'V1.1', 'V1.2', '2026-08-10'
# The days whose Consolidated_Dataset is kept, the newest processed ones.
KEPT_DAYS = 6
# The radio of the failed side of a Voice call by its provider failure category: (LTE RSRP, SINR, UE transmit power).
RADIO = {'coverage problem': (-121.0, -4.0, 22), 'interference': (-88.0, -3.5, 6), 'paging': (-97.0, 9.0, 3),
         'ims': (-90.0, 13.5, 2), 'ue problem': (-95.0, 10.0, 4)}
OTHER_SIDE = (-93.0, 12.0, 3)
COLUMNS = ['JoinID', 'UE', 'Call_Start_Time', 'Call_End_Time', 'Source_File_Name', 'Campaign', 'Operator', 'Call_Status',
           'Session_Type', 'Session_Name', 'Session_Duration', 'SourceTable', 'EventFullDate', 'RANConfiguration',
           'Radio_CarrierIndex', 'Radio_EARFCN', 'Radio_PhyCellId', 'Radio_RSRP', 'Radio_RSRQ', 'Radio_SINR',
           'PUSCH_CarrierIndex', 'PUSCH_PuschTxPower', 'CellInfo_EARFCN', 'CellInfo_PCI', 'CellInfo_ECI', 'LTE_ECI',
           'NR_NCI', 'Latitude', 'Longitude']
# The table of the days of the runner (radiologs_rca_run.STATE_SCHEMA).
DAYS_TABLE = ('CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, status TEXT NOT NULL, logs_sig TEXT, cdr_sig TEXT, '
              'config_sig TEXT, logfiles INTEGER, cdr_rows INTEGER, calls INTEGER, last_run_id TEXT, message TEXT, '
              'updated_at TEXT)')


def _consolidated(path: Path, calls: list[tuple]) -> None:
    """What stage 1 keeps of a day: for each side of each Voice call, its cell and, but for a few calls whose logs have no
    radio, the radio of its serving cell and its transmit power every 2 s of its last 40 s."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        for join_id, start, end, operator, result, category, direction, latitude, longitude, cell_id in calls:
            spread = zlib.crc32(str(join_id).encode())
            ended = datetime.fromisoformat(str(end or start))
            began = ended - timedelta(seconds=40)
            failed_side = 'B' if str(direction or '').upper().startswith('MT') else 'A'
            pci = 20 + spread % 400
            for side in ('A', 'B'):
                rsrp, sinr, power = RADIO.get(category, OTHER_SIDE) if side == failed_side else OTHER_SIDE
                base = {'JoinID': join_id, 'UE': side, 'Call_Start_Time': began.isoformat(sep=' '),
                        'Call_End_Time': ended.isoformat(sep=' '), 'Source_File_Name': f'{join_id}_UE{side}.sqc',
                        'Campaign': CAMPAIGN, 'Operator': operator, 'Call_Status': result, 'Session_Type': 'CALL',
                        'Session_Name': 'Voice', 'Session_Duration': 40}
                no_radio = side == failed_side and spread % 7 == 3
                for second in range(0, 40, 2):
                    moment = (began + timedelta(seconds=second)).isoformat(sep=' ')
                    wobble = ((spread >> (second % 9)) % 5) - 2
                    writer.writerow({**base, 'SourceTable': 'FactLTECellInfo', 'EventFullDate': moment, 'RANConfiguration': 'LTE',
                                     'CellInfo_EARFCN': 1300, 'CellInfo_PCI': pci, 'CellInfo_ECI': cell_id or 100000 + pci,
                                     'Latitude': latitude, 'Longitude': longitude})
                    if no_radio:
                        continue
                    writer.writerow({**base, 'SourceTable': 'FactLTERadio', 'EventFullDate': moment, 'Radio_CarrierIndex': 0,
                                     'Radio_EARFCN': 1300, 'Radio_PhyCellId': pci, 'Radio_RSRP': rsrp + wobble,
                                     'Radio_RSRQ': -11 - abs(wobble), 'Radio_SINR': sinr + wobble / 2})
                    writer.writerow({**base, 'SourceTable': 'FactLTEPUSCHStatisticsCarrier', 'EventFullDate': moment,
                                     'PUSCH_CarrierIndex': 0, 'PUSCH_PuschTxPower': power})


def seed(core, root: Path) -> None:
    from src.modules.nq import non_qualified_calls as nq
    from src.modules.radiologs_rca_integration import local_runner, logic
    from src.modules.radiologs_rca_integration import settings as radiologs_rca

    repository = core.repository
    radiologs_rca.save_workspace_settings(repository, core.application_config_dir, {
        'mode': 'local', 'poll_minutes': '15', 'campaigns': '', 'rca': 'on', 'layer3': 'on', 'logic_version': 'latest',
        'download_enabled': 'on', 'download_protocol': 'ftp_then_sftp', 'download_host': DOWNLOAD_HOST,
        'download_username': 'demo-logs', 'download_ftp_port': '21', 'download_sftp_port': '22', 'download_remote_base': '/',
        'download_delete_logs': 'on', 'download_only_failed': 'on', 'schedule_mode': 'nightly', 'schedule_nightly_at': '02:00',
        'schedule_settle_minutes': '10', 'schedule_reprocess_on_change': 'on', 'schedule_max_days_back': '60'})
    with repository.connection() as connection:
        calls = connection.execute(
            f"SELECT substr(start_time, 1, 10), join_id, service, start_time, end_time, operator, result, "
            f"lower(failure_category), direction, latitude, longitude, cell_id FROM {nq.NQ_CALLS_TABLE} "
            "WHERE campaign = ? AND start_time <> '' ORDER BY start_time", (CAMPAIGN,)).fetchall()
        with_results = {str(row[0]).casefold() for row in connection.execute(f'SELECT join_id FROM {nq.NQ_RCA_RESULTS_TABLE}')}
    if not calls:
        return
    per_day: dict[str, list[tuple]] = {}
    for day, join_id, service, *rest in calls:
        per_day.setdefault(day, []).append((join_id, service, *rest))
    days = sorted(per_day)
    paths = local_runner.folders(core.application_data_dir, radiologs_rca.stored(repository), core.active_workspace.id)
    for folder in ('work', 'output'):
        paths[folder].mkdir(parents=True, exist_ok=True)
    imported, rows = [], []
    for index, day in enumerate(days):
        voice = [call for call in per_day[day] if call[1] == 'voice']
        results = len({call[0] for call in voice if str(call[0]).casefold() in with_results})
        found = max(results, round(len(per_day[day]) * .8))
        processed = datetime.fromisoformat(day) + timedelta(days=1, hours=2, minutes=4 + index % 9, seconds=7 * index % 60)
        run_id = processed.strftime('%Y%m%d-%H%M%S')
        if day == days[-1]:
            rows.append((day, 'not_on_server', 0, len(per_day[day]), None, None, ''))
            continue
        if day == days[-2]:
            rows.append((day, 'failed', 3, len(per_day[day]), None, None, 'Stage 1 wrote no Consolidated_Dataset.csv (exit code 1).'))
            continue
        version = SECOND_VERSION if day >= SECOND_FROM else FIRST_VERSION
        layer3 = found * (1400 + zlib.crc32(day.encode()) % 600)
        rows.append((day, 'done', found + 2, len(per_day[day]), found, run_id, ''))
        imported.append({'run_id': run_id, 'days': [day], 'status': 'imported', 'logic_version': version, 'rca_rows': 2 * results,
                         'rca_matched': results, 'layer3_rows': layer3,
                         'imported_at': (processed + timedelta(minutes=11)).isoformat(timespec='seconds')})
        run = paths['output'] / 'runs' / run_id
        (run / 'merged').mkdir(parents=True, exist_ok=True)
        (run / 'run.json').write_text(json.dumps({
            'run_id': run_id, 'status': 'complete', 'finished_at': (processed + timedelta(minutes=9)).isoformat(timespec='seconds'),
            'days': [day], 'campaigns': [CAMPAIGN], 'package_version': version,
            'files': {'Matched_Calls_Summary.csv': found, 'RCA_Summary.csv': 2 * results, 'Consolidated_Dataset.csv': layer3}},
            indent=2), encoding='utf-8')
    for day in [day for day, status, *_rest in rows if status == 'done'][-KEPT_DAYS:]:
        _consolidated(paths['output'] / 'days' / day / 'Consolidated_Dataset.csv',
                      [(call[0], *call[2:]) for call in per_day[day] if call[1] == 'voice' and call[0]])
    connection = sqlite3.connect(paths['work'] / 'radiologs_rca_state.sqlite')
    try:
        connection.execute(DAYS_TABLE)
        connection.executemany('INSERT OR REPLACE INTO days (day, status, logfiles, cdr_rows, calls, last_run_id, message, updated_at) '
                               'VALUES (?, ?, ?, ?, ?, ?, ?, ?)', [(*row, f'{row[0]}T23:30:00') for row in rows])
        connection.commit()
    finally:
        connection.close()
    repository.set_workspace_state(radiologs_rca.IMPORTED_STATE_KEY, json.dumps(list(reversed(imported))))
    # Who reads and edits the RCA logic besides the super-admins: a user-editor edits it, another views it.
    logic.save_state(repository, {'access': {'EUSER03': 'edit', 'EUSER04': 'view'}})
    repository.add_log('RadioLogs RCA', 'radiologs_rca_import', json.dumps(
        {'runs': len(imported), 'days': len(imported), 'versions': dict(Counter(item['logic_version'] for item in imported))}))
