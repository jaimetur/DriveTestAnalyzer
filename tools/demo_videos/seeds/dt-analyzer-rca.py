"""The demo of DT Analyzer RCA (and of Non-Qualified Calls) shows the RadioLogs RCA beside the other root cause sources:
fictitious RadioLogs RCA results for most of the Voice calls, imported by JOIN_ID as a run of the RadioLogs RCA would
import them, with the radio each side measured before the failure in their evidence. The DT Analyzer RCA then reads
that radio and calculates those calls again."""
from __future__ import annotations

import csv
import io
import zlib
from pathlib import Path

RUN_FILE = 'RadioLogs RCA run demo-2026.csv'
# The provider failure category → what the RadioLogs RCA finds in the logs of each side: (category, cause, radio of the
# failed side, radio of the other side), the radio as (LTE RSRP, SINR, UE transmit power).
FINDINGS = {
    'coverage problem': ('Coverage', 'Weak signal with low SINR', (-121.5, -4.5, 23), (-94.0, 12.5, 4)),
    'interference': ('Interference', 'DL interference', (-88.5, -3.0, 6), (-91.0, 13.0, 3)),
    'paging': ('Radio Signalling', 'Paging', (-97.0, 9.5, 2), (-93.5, 11.0, 5)),
    'ims': ('Voice Core (IMS)', 'VoLTE core', (-90.5, 14.0, 1), (-92.0, 12.0, 2)),
    'ue problem': ('Device & Test Setup', 'Device or test setup', (-95.0, 10.5, 3), (-89.0, 15.5, 1)),
}


def _radio(values: tuple[float, float, int], spread: int) -> str:
    rsrp, sinr, power = values
    return f'LTE PCell RSRP={rsrp + spread % 5 - 2:.1f} SINR={sinr + (spread % 3) - 1:.1f} TxPower={power}'


def seed(core, root: Path) -> None:
    from src.modules.nq import non_qualified_calls as nq

    repository = core.repository
    with repository.connection() as connection:
        calls = connection.execute(
            f"SELECT join_id, lower(failure_category), direction FROM {nq.NQ_CALLS_TABLE} "
            "WHERE service = 'voice' AND join_id <> '' AND session_type <> 'WhatsApp CALL'").fetchall()
    rows = io.StringIO()
    writer = csv.writer(rows)
    writer.writerow(['JOIN_ID', 'Auto_RCA_Category_A', 'Auto_RCA_Subcategory_A', 'Auto_RCA_Category_B',
                     'Auto_RCA_Subcategory_B', 'RCA_Suggested_Category', 'RCA_Suggested_Cause', 'RCA_Evidence'])
    seen = set()
    for join_id, category, direction in calls:
        spread = zlib.crc32(str(join_id).encode())
        # About three calls in four have their logs on the server; one in ten logs found no radio cause.
        if join_id in seen or spread % 4 == 0 or category not in FINDINGS:
            continue
        seen.add(join_id)
        found, cause, failed, other = FINDINGS[category]
        failed_side, other_side = ('B', 'A') if str(direction or '').upper().startswith('MT') else ('A', 'B')
        if spread % 10 == 3:
            found, cause, failed = 'Indeterminate', 'Radio OK: no radio cause found', (-92.0, 11.0, 2)
        sides = {failed_side: (found, cause, _radio(failed, spread)), other_side: ('Indeterminate', 'Radio OK: no radio cause found', _radio(other, spread >> 3))}
        evidence = ' | '.join(f'UE {side}: {sides[side][2]}' for side in ('A', 'B'))
        writer.writerow([join_id, sides['A'][0], sides['A'][1], sides['B'][0], sides['B'][1], found, cause, evidence])
    if not seen:
        return
    nq.import_rca_results(repository, rows.getvalue().encode('utf-8'), RUN_FILE, 'RadioLogs RCA')
    nq.refresh_dta_rca(repository)
