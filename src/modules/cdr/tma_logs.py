"""TMA Logs: the exports of TMA from the Vodafone core network, and the TMA fields of the CDR tests.

A TMA Logs dataset is a delivery of TMA: its CSV exports and logs, or a ZIP of them (ZIPs and 7-Zip archives inside it are
opened too). Each file is recognised by its columns, never by its name, as one of the sources of TMA:

- **PCG** (the service usage reports of the packet core): one record per UE IP, IMSI and time of the APNs kept
  (``wap.vodafone.co.uk`` by default), with the identity of the report (PCG node, cells, nodes, IPs, RAT, TAC) and its
  KPIs (bytes and TCP segments added, the highest throughputs and the average initial RTTs of the services it reports).
- **AMF** (the mobility events of the MME and AMF: handovers, service requests, tracking area updates, pagings, attaches
  and detaches) and **SMF** (the session events of the SMF and PGW: sessions and bearers created, updated and deleted,
  downlink data notifications, policy and charging), with their result and cause.
- **DRA** (the configuration of the Diameter Routing Agents: their realms, remote peers and routing rules).

Each source is written as a Parquet file of the dataset (``<name>.tma/PCG.parquet``…, never in the workspace database),
with every column it has. The CDR tests take, as their ``TMA_PCG_`` fields, the PCG record of their UE IP (from
``Source_IP``) and IMSI nearest to their end or, if missing, their start. TCP at test end takes priority.
Fallback IP matches include UDP and ICMP and require a unique node. The tests take as their
``TMA_AMF_`` and ``TMA_SMF_`` fields, the events of their IMSI between their start and end (how many of each kind, the
failed ones and their causes) and the state of the UE in the core at their end (node, RAT, cell, TAC, APN, UE IP…). The
fields are written beside the columnar copy of the CDRs, in their side files, in the background (see cdr_store.write_side_fields), so every
module reads them as any field of the CDR. The DRA configuration is shown in E2E Analysis.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterable

import duckdb
import pandas as pd

KIND = 'tma_logs'
LABEL = 'TMA Logs'
STORE_FOLDER = '.tma-store'
RECORDS_FILE = 'records.parquet'
FILLS_FOLDER = 'fills'
SOURCE_SUFFIX = '.parquet'
# The folder of the Parquet files of a delivery, one per source, beside where it was uploaded.
FOLDER_SUFFIX = '.tma'
ROW_GROUP_ROWS = 16384
# The sources of TMA, in the order they are shown.
SOURCES = ('PCG', 'AMF', 'SMF', 'DRA')
SOURCE_LABELS = {
    'PCG': 'PCG · service usage reports',
    'AMF': 'AMF / MME · mobility events',
    'SMF': 'SMF / PGW · session events',
    'DRA': 'DRA · Diameter routing configuration',
}
# The sources whose events the CDR tests take.
EVENT_SOURCES = ('AMF', 'SMF')
RECORDS_VERSION = 2
EVENTS_VERSION = 1
# The version of the TMA fields written in the CDRs (their names and how they are made; 3: the Voice and Speech calls).
FIELDS_VERSION = 4
# The side file of the CDRs with the TMA fields (see cdr_store side files).
SIDE_SOURCE = 'tma'
COLUMN_PREFIX = 'TMA_'
JOIN_COLUMN = 'JOIN_ID'
KEY_COLUMN = '__join_key'
FILLS_TABLE = 'tma_logs_fills'
TABLE_TITLES = {FILLS_TABLE: 'TMA Logs Fills'}
CDR_KINDS = ('data', 'voice', 'speech')
SETTINGS_STATE_KEY = 'tma_logs_settings_v1'
DEFAULT_APNS = ('wap.vodafone.co.uk',)
# The APNs of the voice calls (IMS): the events of the SIM of a Voice or Speech call kept, with those of no APN.
DEFAULT_VOICE_APNS = ('ims', 'ims.5g', 'ims5g.virtual')
DEFAULT_WINDOW_SECONDS = 300
# The events of a test: those of its IMSI from its start to its end, these seconds before and after (clocks apart).
EVENT_MARGIN_SECONDS = 2
# The state of the UE at the end of a test: from its last events, this long before at most.
STATE_WINDOW_SECONDS = 3600
# The failures of a test listed in its Failures field, and the kinds of event in its Event Types field.
FAILURES_LISTED = 5
EVENT_TYPES_LISTED = 6
PCG_PREFIX = 'TMA_PCG_'
TIME_DIFFERENCE_FIELD = 'TMA_PCG_Time_Difference_s'
RECORDS_FIELD = 'TMA_PCG_Records'
TIME_FIELD = 'TMA_PCG_Time'
METHOD = 'TMA_PCG_Match_Method'
CONFIDENCE = 'TMA_PCG_Match_Confidence'
REASON = 'TMA_PCG_Unmatched_Reason'
# The UE IP of a test: the address of its TCP flows in Source_IP (as Tableau Prep 1 extracted it).
UE_IP_PATTERN = re.compile(r'([0-9a-fA-F:.]+)\s*\(TCP\)')
# The CDR columns a test is matched with: those it must have, and those it may have.
CDR_FIELDS = ('JOIN_ID', 'IMSI', 'Test_End_Time')
OPTIONAL_CDR_FIELDS = ('Source_IP', 'Test_Start_Time')
# The columns of each kind of CDR read as those fields: a call is matched by the SIM of its side A and its own times.
CDR_COLUMNS = {
    'data': {'JOIN_ID': 'JOIN_ID', 'IMSI': 'IMSI', 'Test_End_Time': 'Test_End_Time', 'Source_IP': 'Source_IP',
             'Test_Start_Time': 'Test_Start_Time'},
    'voice': {'JOIN_ID': 'JOIN_ID', 'IMSI': 'IMSI_A', 'Test_End_Time': 'Call_End_Time', 'Test_Start_Time': 'Call_Start_Time'},
    'speech': {'JOIN_ID': 'JOIN_ID', 'IMSI': 'IMSI_A', 'Test_End_Time': 'Call_End_Time', 'Test_Start_Time': 'Call_Start_Time'},
}
# The sources whose fields each kind of CDR takes: the calls (IMS, no UE IP of their own) no PCG report, and the events
# of the APNs of the voice calls (their IMS sessions, see settings).
KIND_SOURCES = {'data': ('PCG', 'AMF', 'SMF'), 'voice': ('AMF', 'SMF'), 'speech': ('AMF', 'SMF')}
# The files read in a delivery, and the archives opened in it (at most this deep).
TEXT_SUFFIXES = {'.csv', '.txt', '.log'}
ARCHIVE_SUFFIXES = {'.zip', '.7z'}
MAX_ARCHIVE_DEPTH = 4

ProgressCallback = Callable[[int], None]


def _identity(name: object) -> str:
    return re.sub(r'[^A-Z0-9]', '', str(name).upper())


# The columns of the PCG exports kept, by identity (any spelling: ``CP IP:IPV4`` and ``CP_IP:IPV4`` are the same), and
# the field each one gives: the identity of the report (its first row at that time), the totals, the highest values and
# the averages of the rows of the report. MSISDN and IMEISV are never kept.
IDENTITY_FIELDS = {
    'ME': 'TMA_PCG_ME', 'APN': 'TMA_PCG_APN', 'CI': 'TMA_PCG_CI', 'CPIPIPV4': 'TMA_PCG_CP_IP', 'ECI': 'TMA_PCG_ECI',
    'IMSI': 'TMA_PCG_IMSI', 'SRCIPADDRESSIPV4': 'TMA_PCG_UE_IP', 'UPIPIPV4': 'TMA_PCG_UP_IP', 'ECELLID': 'TMA_PCG_eCellId',
    'ENODEB': 'TMA_PCG_eNodeB', 'GCI': 'TMA_PCG_gCI', 'NCI': 'TMA_PCG_NCI', 'GNODEB': 'TMA_PCG_gNodeB', 'RAT': 'TMA_PCG_RAT',
    'TAC': 'TMA_PCG_TAC', 'LAC': 'TMA_PCG_LAC', 'MOBILEEQUIPMENT': 'TMA_PCG_Device',
}
SUM_FIELDS = {
    'SERVICEDLBYTES': 'TMA_PCG_Service_DL_Bytes', 'SERVICEULBYTES': 'TMA_PCG_Service_UL_Bytes',
    'TCPDLBYTES': 'TMA_PCG_TCP_DL_Bytes', 'TCPULBYTES': 'TMA_PCG_TCP_UL_Bytes',
    'DLTCPSEGMENTS': 'TMA_PCG_DL_TCP_Segments', 'ULTCPSEGMENTS': 'TMA_PCG_UL_TCP_Segments',
    'RTXDLTCPSEGMENTS': 'TMA_PCG_RTX_DL_TCP_Segments', 'RTXULTCPSEGMENTS': 'TMA_PCG_RTX_UL_TCP_Segments',
}
MAX_FIELDS = {
    'MAXDLTHROUGHPUT': 'TMA_PCG_Max_DL_Throughput', 'MAXULTHROUGHPUT': 'TMA_PCG_Max_UL_Throughput',
    'DURATION': 'TMA_PCG_Duration',
}
# (Their values are lists, [] or [12, 34]: their highest value.)
BURST_FIELDS = {'IPDLBURST': 'TMA_PCG_IP_DL_Burst_Throughput', 'IPULBURST': 'TMA_PCG_IP_UL_Burst_Throughput'}
MEAN_FIELDS = {
    'IRTTSERVER': 'TMA_PCG_IRTT_Server', 'IRTTUSER': 'TMA_PCG_IRTT_User', 'TCPIRTTSERVER': 'TMA_PCG_TCP_IRTT_Server',
    'TCPIRTTUSER': 'TMA_PCG_TCP_IRTT_User',
}
TIME_COLUMN = 'TIME'

# The columns that tell the source of an export of events (by identity).
AMF_MARKERS = {'MMEC', 'MMEGI', 'MMEUES1APID', 'ENBUES1APID', 'LRAT', 'NRATTYPE', 'AMFREGIONID', 'LSERVICEREQTRIGGER'}
SMF_MARKERS = {'PDNTYPE', 'CPNODEIDPFCPNODEIPADDRESSIPV4', 'CPFSEIDIPADDRESSPAIRIPV4', 'ALLOCATEDUEADDRESSIPV4', 'PDNID',
               'PGWADDRESSIPV4', 'APNAMBRDL'}
# The causes of an event, by identity, the most precise last (a cause #0 says nothing and is left out).
EVENT_CAUSES = {
    'AMF': ('CAUSECODEID', 'SUBCAUSECODE', 'NSUBCAUSECODE'),
    'SMF': ('CAUSECODEID', 'SUBCAUSECODE', 'N11CAUSE', 'N2CAUSECAUSERADIONETWORK'),
}
# The state of the UE an event gives (the last value of each, event after event): its name and the columns (by
# identity) it is read from, the first one the event has.
EVENT_STATE = {
    'AMF': (('node', ('ME',)), ('rat', ('LRAT', 'NRATTYPE')), ('tac', ('TAITAC', 'NTAC')), ('enodeb', ('ENODEB',)),
            ('eci', ('ECI',)), ('sgw', ('SGWIPV4',)), ('apn', ('APN',))),
    'SMF': (('node', ('ME',)), ('rat', ('RAT',)), ('apn', ('APN', 'DNN', 'APNDNN')), ('ue_ip', ('ALLOCATEDUEADDRESSIPV4',)),
            ('pdn_type', ('PDNTYPE',)), ('eci', ('ECI',)), ('nci', ('NCI',)), ('tac', ('TAC',)), ('enodeb', ('ENODEB',)),
            ('gnodeb', ('GNODEB',)), ('pgw', ('PGWADDRESSIPV4',)), ('ambr_dl', ('APNAMBRDL',)), ('ambr_ul', ('APNAMBRUL',))),
}
# (The eCI of the MME is the cell in its eNodeB: the ECI is eNodeB × 256 + eCI, as in the PCG, SMF and CDRs.)
# The fields of the state at the end of a test, by source: field (after TMA_<source>_) and state (the APN of an event
# only chooses the events of a test: those of the APNs kept, or of none).
STATE_FIELDS = {
    'AMF': (('Node', 'node'), ('RAT', 'rat'), ('TAC', 'tac'), ('eNodeB', 'enodeb'), ('ECI', 'eci'), ('SGW_IP', 'sgw')),
    'SMF': (('Node', 'node'), ('RAT', 'rat'), ('APN', 'apn'), ('UE_IP', 'ue_ip'), ('PDN_Type', 'pdn_type'), ('ECI', 'eci'),
            ('NCI', 'nci'), ('TAC', 'tac'), ('eNodeB', 'enodeb'), ('gNodeB', 'gnodeb'), ('PGW_IP', 'pgw'),
            ('APN_AMBR_DL', 'ambr_dl'), ('APN_AMBR_UL', 'ambr_ul')),
}
NUMERIC_STATES = {'ambr_dl', 'ambr_ul'}


def _events_in(*names: str) -> str:
    return '__event IN (' + ', '.join(f"'{name}'" for name in names) + ')'


# The events counted in each test, by source: field (after TMA_<source>_) and the events it counts.
EVENT_COUNTS = {
    'AMF': (
        ('Events', 'TRUE'),
        ('Failed_Events', '__failed'),
        ('Handovers', _events_in('L_HANDOVER', 'AMF_HANDOVER')),
        ('Failed_Handovers', '__failed AND ' + _events_in('L_HANDOVER', 'AMF_HANDOVER')),
        ('Service_Requests', _events_in('L_SERVICE_REQUEST', 'AMF_SERVICE_REQUEST')),
        ('Failed_Service_Requests', '__failed AND ' + _events_in('L_SERVICE_REQUEST', 'AMF_SERVICE_REQUEST')),
        ('Tracking_Area_Updates', _events_in('L_TAU', 'AMF_REGISTRATION_UPDATE')),
        ('Pagings', _events_in('AMF_PAGING', 'L_PAGING')),
        ('Releases', _events_in('AMF_AN_RELEASE', 'L_S1_RELEASE')),
        ('Attaches', _events_in('L_ATTACH', 'AMF_INITIAL_REGISTRATION')),
        ('Detaches', _events_in('L_DETACH', 'AMF_DEREGISTRATION')),
    ),
    'SMF': (
        ('Events', 'TRUE'),
        ('Failed_Events', '__failed'),
        ('Session_Creations', _events_in('SESSION_CREATION', 'PDU_SESSION_CREATION', 'P_SESSION_CREATION',
                                         'PDP_CONTEXT_CREATION')),
        ('Failed_Session_Creations', '__failed AND ' + _events_in('SESSION_CREATION', 'PDU_SESSION_CREATION',
                                                                  'P_SESSION_CREATION', 'PDP_CONTEXT_CREATION')),
        ('Session_Deletions', _events_in('SESSION_DELETION', 'PDU_SESSION_DELETION', 'P_SESSION_DELETION',
                                         'PDP_CONTEXT_DELETION')),
        ('Session_Updates', _events_in('PDU_SESSION_UPDATE', 'BEARER_MODIFICATION', 'P_BEARER_MODIFICATION',
                                       'BEARER_UPDATE', 'P_BEARER_UPDATE', 'PDP_CONTEXT_UPDATE')),
        ('Failed_Session_Updates', '__failed AND ' + _events_in('PDU_SESSION_UPDATE', 'BEARER_MODIFICATION',
                                                                'P_BEARER_MODIFICATION', 'BEARER_UPDATE',
                                                                'P_BEARER_UPDATE', 'PDP_CONTEXT_UPDATE')),
        ('DL_Data_Notifications', _events_in('DOWNLINK_DATA_NOTIFICATION')),
        ('Failed_DL_Data_Notifications', '__failed AND ' + _events_in('DOWNLINK_DATA_NOTIFICATION')),
        ('Policy_Charging_Events', "regexp_matches(__event, '^(N7|N40|GX|GY)_')"),
    ),
}
# The event results that are a failure.
FAILED_RESULT = 'REJECT|ABORT|FAIL|ERROR|TIMEOUT'


def quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def sql_text(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def is_kind(kind: object) -> bool:
    return str(kind or '').strip().casefold() == KIND


def is_field(column: object) -> bool:
    return str(column or '').startswith(COLUMN_PREFIX)


def source_of_field(column: object) -> str | None:
    """The source of TMA a TMA field comes from (TMA_AMF_Handovers: AMF)."""
    name = str(column or '')
    return next((source for source in SOURCES if name.startswith(f'{COLUMN_PREFIX}{source}_')), None)


def category_of(column: object) -> str:
    """The section of a TMA field in the field lists (TMA Logs · AMF…)."""
    source = source_of_field(column)
    return f'{LABEL} · {source}' if source else LABEL


def pcg_numeric_fields() -> list[str]:
    return [*SUM_FIELDS.values(), *MAX_FIELDS.values(), *BURST_FIELDS.values(), *MEAN_FIELDS.values(), RECORDS_FIELD,
            TIME_DIFFERENCE_FIELD]


def pcg_text_fields() -> list[str]:
    return [*IDENTITY_FIELDS.values(), TIME_FIELD, METHOD, CONFIDENCE, REASON]


def event_numeric_fields(source: str) -> list[str]:
    prefix = f'{COLUMN_PREFIX}{source}_'
    return ([prefix + name for name, _condition in EVENT_COUNTS[source]]
            + [prefix + name for name, state in STATE_FIELDS[source] if state in NUMERIC_STATES]
            + [prefix + 'State_Age_s'])


def event_text_fields(source: str) -> list[str]:
    prefix = f'{COLUMN_PREFIX}{source}_'
    return ([prefix + 'Event_Types', prefix + 'Failures']
            + [prefix + name for name, state in STATE_FIELDS[source] if state not in NUMERIC_STATES]
            + [prefix + 'State_Time'])


def numeric_fields(sources: Iterable[str] = ('PCG', *EVENT_SOURCES)) -> list[str]:
    chosen = set(sources)
    return [*(pcg_numeric_fields() if 'PCG' in chosen else []),
            *(name for source in EVENT_SOURCES if source in chosen for name in event_numeric_fields(source))]


def text_fields(sources: Iterable[str] = ('PCG', *EVENT_SOURCES)) -> list[str]:
    chosen = set(sources)
    return [*(pcg_text_fields() if 'PCG' in chosen else []),
            *(name for source in EVENT_SOURCES if source in chosen for name in event_text_fields(source))]


def all_fields(sources: Iterable[str] = ('PCG', *EVENT_SOURCES)) -> list[str]:
    chosen = list(sources)
    return [*text_fields(chosen), *numeric_fields(chosen)]


def store_root(database_path: Any) -> Path:
    return Path(str(database_path)).resolve().parent / STORE_FOLDER


def records_path(database_path: Any, dataset_id: int) -> Path:
    return store_root(database_path) / str(int(dataset_id)) / RECORDS_FILE


def events_path(database_path: Any, dataset_id: int, source: str) -> Path:
    return store_root(database_path) / str(int(dataset_id)) / f'events_{source}.parquet'


def fill_path(database_path: Any, dataset_id: int) -> Path:
    return store_root(database_path) / FILLS_FOLDER / f'{int(dataset_id)}.parquet'


def source_files(stored_path: Any) -> dict[str, Path]:
    """The Parquet file of each source of a TMA Logs dataset (the PCG exports alone, as a dataset processed before the
    other sources were read had them)."""
    stored = Path(str(stored_path or ''))
    if stored.parent.name.endswith(FOLDER_SUFFIX):
        return {source: stored.parent / f'{source}.parquet' for source in SOURCES
                if (stored.parent / f'{source}.parquet').is_file()}
    if stored.suffix.casefold() == SOURCE_SUFFIX and stored.is_file():
        return {'PCG': stored}
    return {}


# -- settings ------------------------------------------------------------------------------------------------------

def settings(repository: Any) -> dict[str, Any]:
    """The APNs whose reports are kept (none: every APN) and the largest time difference of a match, of a workspace."""
    try:
        stored = json.loads(repository.get_workspace_state(SETTINGS_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    apns = stored.get('apns') if isinstance(stored, dict) else None
    voice_apns = stored.get('voice_apns') if isinstance(stored, dict) else None
    window = stored.get('window_seconds') if isinstance(stored, dict) else None
    return {'apns': [str(value) for value in apns] if isinstance(apns, list) else list(DEFAULT_APNS),
            'voice_apns': [str(value) for value in voice_apns] if isinstance(voice_apns, list) else list(DEFAULT_VOICE_APNS),
            'window_seconds': int(window) if isinstance(window, int) else DEFAULT_WINDOW_SECONDS}


def save_settings(repository: Any, apns: Iterable[str], window_seconds: Any,
                  voice_apns: Iterable[str] | None = None) -> dict[str, Any]:
    names = list(dict.fromkeys(value.strip() for value in apns if str(value).strip()))
    voice_names = (list(dict.fromkeys(value.strip() for value in voice_apns if str(value).strip()))
                   if voice_apns is not None else settings(repository)['voice_apns'])
    try:
        window = int(window_seconds)
    except (TypeError, ValueError) as exc:
        raise ValueError('The largest time difference must be a number of seconds.') from exc
    if not 1 <= window <= 3600:
        raise ValueError('The largest time difference must be between 1 and 3600 seconds.')
    repository.set_workspace_state(SETTINGS_STATE_KEY, json.dumps({'apns': names, 'voice_apns': voice_names,
                                                                   'window_seconds': window}))
    return settings(repository)


def records_version(current: dict[str, Any]) -> str:
    """What the records of a dataset depend on: their version and the APNs kept."""
    return hashlib.sha1(json.dumps([RECORDS_VERSION, sorted(name.casefold() for name in current['apns'])]).encode()).hexdigest()[:12]


# -- the delivery --------------------------------------------------------------------------------------------------

def _seven_zip(source: Path, target: Path) -> bool:
    """Extract a 7-Zip archive with the 7-Zip or libarchive (bsdtar) of the server; False when it has neither."""
    target.mkdir(parents=True, exist_ok=True)
    for name in ('7zz', '7z', '7za'):
        tool = shutil.which(name)
        if tool:
            subprocess.run([tool, 'x', '-y', f'-o{target}', str(source)], check=True, capture_output=True, timeout=1800)
            return True
    tool = shutil.which('bsdtar')
    if tool:
        subprocess.run([tool, '-xf', str(source), '-C', str(target)], check=True, capture_output=True, timeout=1800)
        return True
    return False


def _skipped_name(name: str) -> bool:
    parts = Path(name).parts
    return '__MACOSX' in parts or Path(name).name.startswith(('.', '~$'))


def _delivery_files(source: Path, work: Path) -> tuple[list[tuple[Path, str]], list[dict[str, str]]]:
    """The files of a delivery (the CSV exports and logs of it and of the archives in it), each with its name in the
    delivery, and the files left out with why."""
    found: list[tuple[Path, str]] = []
    skipped: list[dict[str, str]] = []
    counter = [0]

    def folder() -> Path:
        counter[0] += 1
        path = work / f'{counter[0]:04d}'
        path.mkdir(parents=True, exist_ok=True)
        return path

    def visit(path: Path, name: str, depth: int) -> None:
        suffix = path.suffix.casefold()
        if suffix in TEXT_SUFFIXES or suffix == SOURCE_SUFFIX:
            found.append((path, name))
            return
        if suffix not in ARCHIVE_SUFFIXES:
            skipped.append({'file': name, 'reason': 'not a CSV export, a log or an archive'})
            return
        if depth > MAX_ARCHIVE_DEPTH:
            skipped.append({'file': name, 'reason': 'archive nested too deep'})
            return
        if suffix == '.zip':
            target = folder()
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    if info.is_dir() or _skipped_name(info.filename):
                        continue
                    member = target / f'{len(list(target.iterdir())):04d}-{Path(info.filename).name}'
                    inner = f'{name}/{info.filename}'
                    if Path(info.filename).suffix.casefold() not in TEXT_SUFFIXES | ARCHIVE_SUFFIXES:
                        skipped.append({'file': inner, 'reason': 'not a CSV export, a log or an archive'})
                        continue
                    with archive.open(info) as reader, member.open('wb') as writer:
                        shutil.copyfileobj(reader, writer, 8 * 1024 ** 2)
                    visit(member, inner, depth + 1)
            return
        target = folder()
        try:
            extracted = _seven_zip(path, target)
        except (OSError, subprocess.SubprocessError) as exc:
            skipped.append({'file': name, 'reason': f'the 7-Zip archive could not be opened: {str(exc)[:200]}'})
            return
        if not extracted:
            skipped.append({'file': name, 'reason': 'the server has no 7-Zip reader'})
            return
        for member in sorted(item for item in target.rglob('*') if item.is_file()):
            relative = member.relative_to(target).as_posix()
            if not _skipped_name(relative):
                visit(member, f'{name}/{relative}', depth + 1)

    work.mkdir(parents=True, exist_ok=True)
    visit(Path(source), Path(source).name, 0)
    return found, skipped


def _content_digest(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(8 * 1024 ** 2), b''):
            digest.update(block)
    return digest.hexdigest()


def _first_text(path: Path, size: int = 65536) -> str:
    with path.open('rb') as handle:
        return handle.read(size).decode('utf-8-sig', errors='replace')


def _delimiter(header: str) -> str:
    return ';' if header.count(';') >= header.count(',') else ','


def classify(path: Path) -> str | None:
    """The source of TMA a file of a delivery is, by its columns (or its content, for the DRA logs); None when it is
    none of them."""
    if path.suffix.casefold() == SOURCE_SUFFIX:
        # (The Parquet source of a dataset processed before the other sources were read: PCG exports.)
        return 'PCG'
    text = _first_text(path)
    if 'ManagedElement=' in text and ('Dsc' in text or 'DRA' in text.upper()):
        return 'DRA'
    header = next((line for line in text.splitlines() if line.strip()), '')
    names = {_identity(name) for name in header.split(_delimiter(header))}
    if not {'IMSI', TIME_COLUMN} <= names:
        return None
    if names & AMF_MARKERS:
        return 'AMF'
    if names & SMF_MARKERS:
        return 'SMF'
    return 'PCG'


def _csv_relation(files: list[Path]) -> str:
    """The rows of CSV exports of TMA (of one source): TMA writes them with ; and without quotes, its values with
    commas and quotes inside ([“234”,“15”,…]); others are read as CSV."""
    groups: dict[str, list[Path]] = {}
    for path in files:
        groups.setdefault(_delimiter(next((line for line in _first_text(path, 16384).splitlines() if line.strip()), '')),
                          []).append(path)
    parts = []
    for delimiter, paths in groups.items():
        names = ', '.join(sql_text(path) for path in paths)
        options = "delim = ';', quote = '', escape = ''" if delimiter == ';' else "delim = ','"
        parts.append(f'SELECT * FROM read_csv([{names}], header = true, all_varchar = true, union_by_name = true, '
                     f'null_padding = true, max_line_size = 16777216, {options})')
    return '(' + ' UNION ALL BY NAME '.join(parts) + ')'


def _read_relation(files: list[Path]) -> str:
    if all(path.suffix.casefold() == SOURCE_SUFFIX for path in files):
        return f"read_parquet([{', '.join(sql_text(path) for path in files)}], union_by_name = true)"
    return _csv_relation(files)


def _columns_by_identity(columns: Iterable[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for column in columns:
        key = _identity(column)
        # (IP_DL_BURST(IP DL BURST THROUGHPUT) and IP_DL_BURST[...]: their identity starts with that of the field.)
        for burst in BURST_FIELDS:
            if key.startswith(burst):
                key = burst
        found.setdefault(key, column)
    return found


def _number(expression: str) -> str:
    return f"TRY_CAST(NULLIF(regexp_replace(TRIM(CAST({expression} AS VARCHAR)), '[^0-9eE+.-]', '', 'g'), '') AS DOUBLE)"


def _time(expression: str) -> str:
    text = f'TRIM(CAST({expression} AS VARCHAR))'
    return (f"COALESCE(TRY_CAST({text} AS TIMESTAMP), try_strptime({text}, '%m/%d/%Y %I:%M:%S %p'), "
            f"try_strptime({text}, '%d/%m/%Y %H:%M:%S'), try_strptime({text}, '%d.%m.%Y %H:%M:%S.%g'))")


def _imsi_sql(expression: str) -> str:
    return f"regexp_replace(CAST({expression} AS VARCHAR), '[^0-9]', '', 'g')"


def records_sql(relation: str, columns: Iterable[str], apns: list[str]) -> str:
    """The PCG records of a delivery: one per UE IP, IMSI and time of the rows of the APNs kept (an export without UE IP
    gives records of its IMSI alone)."""
    present = _columns_by_identity(columns)
    for required in ('IMSI', TIME_COLUMN):
        if required not in present:
            raise ValueError(f'These are not PCG exports of TMA: they have no {required} column (the PCG exports have '
                             'SRC_IP_ADDRESS:IPV4, IMSI and TIME).')
    column = lambda key: quote(present[key])  # noqa: E731
    where = ''
    if apns and 'APN' in present:
        where = f' AND lower(TRIM({column("APN")})) IN ({", ".join(sql_text(name.casefold()) for name in apns)})'
    ip = f"COALESCE(TRIM({column('SRCIPADDRESSIPV4')}), '')" if 'SRCIPADDRESSIPV4' in present else "''"
    rows = (f"SELECT {ip} AS __ip, {_imsi_sql(column('IMSI'))} AS __imsi, "
            f"{_time(column(TIME_COLUMN))} AS __time, * FROM {relation}")
    aggregates = []
    for key, name in IDENTITY_FIELDS.items():
        # (The first value the report has: a row of another service of the report may lack it.)
        aggregates.append(f'any_value(NULLIF(TRIM(CAST({column(key)} AS VARCHAR)), \'\')) AS {quote(name)}' if key in present
                          else f'NULL::VARCHAR AS {quote(name)}')
    for fields, function in ((SUM_FIELDS, 'sum'), (MAX_FIELDS, 'max'), (MEAN_FIELDS, 'avg')):
        for key, name in fields.items():
            aggregates.append(f'{function}({_number(column(key))}) AS {quote(name)}' if key in present
                              else f'NULL::DOUBLE AS {quote(name)}')
    for key, name in BURST_FIELDS.items():
        aggregates.append(
            f"max(list_max(list_transform(regexp_extract_all(CAST({column(key)} AS VARCHAR), '[0-9]+(\\.[0-9]+)?'), "
            f"lambda value: TRY_CAST(value AS DOUBLE)))) AS {quote(name)}" if key in present else f'NULL::DOUBLE AS {quote(name)}')
    return (f'SELECT __ip, __imsi, __time, {", ".join(aggregates)}, COUNT(*)::DOUBLE AS {quote(RECORDS_FIELD)} '
            f"FROM ({rows}) WHERE __imsi <> '' AND __time IS NOT NULL{where} GROUP BY __ip, __imsi, __time")


def _duck(work: Path | None = None, memory: str = '2GB', threads: int = 2) -> duckdb.DuckDBPyConnection:
    config: dict[str, Any] = {'memory_limit': memory, 'threads': threads, 'preserve_insertion_order': False}
    if work is not None:
        work.mkdir(parents=True, exist_ok=True)
        config['temp_directory'] = str(work)
    return duckdb.connect(config=config)


def build_records(source: Path, target: Path, current: dict[str, Any]) -> dict[str, Any]:
    """Write the PCG records of a delivery (its PCG Parquet file) for the APNs kept now."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
    with _duck(target.parent / '.spill') as duck:
        relation = f'read_parquet({sql_text(source)})'
        columns = [row[0] for row in duck.execute(f'DESCRIBE SELECT * FROM {relation}').fetchall()]
        duck.execute(f'COPY ({records_sql(relation, columns, current["apns"])} ORDER BY __ip, __imsi, __time) '
                     f'TO {sql_text(temporary)} (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {ROW_GROUP_ROWS})')
        records, imsis, first, last = duck.execute(
            f'SELECT COUNT(*), COUNT(DISTINCT __imsi), min(__time), max(__time) FROM read_parquet({sql_text(temporary)})').fetchone()
    shutil.rmtree(target.parent / '.spill', ignore_errors=True)
    os.replace(temporary, target)
    return {'records': int(records), 'imsis': int(imsis), 'first': str(first or '')[:19], 'last': str(last or '')[:19],
            'version': records_version(current)}


def _clean(expression: str) -> str:
    return f"NULLIF(TRIM(CAST({expression} AS VARCHAR)), '')"


def _cause(expression: str) -> str:
    # (A cause #0 (NO CAUSE CODE, NO INFORMATION, NO VALUE…) or 0 says nothing.)
    value = _clean(expression)
    return f"CASE WHEN regexp_matches({value}, '^(#0\\(|0$)') THEN NULL ELSE {value} END"


def _state_value(state: str, expression: str) -> str:
    value = _clean(expression)
    if state == 'rat':
        return f"CASE upper({value}) WHEN 'WB' THEN 'LTE' WHEN 'EUTRAN' THEN 'LTE' WHEN 'WB-EUTRAN' THEN 'LTE' ELSE {value} END"
    if state == 'apn':
        return f"regexp_replace({value}, '\\.mnc[0-9]+\\.mcc[0-9]+\\.gprs$', '')"
    if state in NUMERIC_STATES:
        return _number(expression)
    return value


def events_sql(source: str, relation: str, columns: Iterable[str]) -> str:
    """The events of an AMF or SMF export, one row each: IMSI, time, event, result, failure, cause and the state of the UE
    the event gives."""
    present = _columns_by_identity(columns)
    for required in ('IMSI', TIME_COLUMN, 'EVENTID'):
        if required not in present:
            raise ValueError(f'These are not {source} exports of TMA: they have no {required} column.')
    column = lambda key: quote(present[key])  # noqa: E731
    causes = [_cause(column(key)) for key in EVENT_CAUSES[source] if key in present]
    cause = f"NULLIF(concat_ws(' / ', {', '.join(causes)}), '')" if causes else 'NULL::VARCHAR'
    result = _clean(column('EVENTRESULT')) if 'EVENTRESULT' in present else 'NULL::VARCHAR'
    states = []
    for state, keys in EVENT_STATE[source]:
        values = [_state_value(state, column(key)) for key in keys if key in present]
        if source == 'AMF' and state == 'eci' and values and 'ENODEB' in present:
            values = [f"CAST(TRY_CAST({_clean(column('ENODEB'))} AS BIGINT) * 256 + TRY_CAST({_clean(column('ECI'))} AS BIGINT) AS VARCHAR)"]
        empty = 'NULL::DOUBLE' if state in NUMERIC_STATES else 'NULL::VARCHAR'
        states.append(f'{"COALESCE(" + ", ".join(values) + ")" if len(values) > 1 else values[0] if values else empty} AS {quote(state)}')
    return (f"SELECT * FROM (SELECT {_imsi_sql(column('IMSI'))} AS __imsi, {_time(column(TIME_COLUMN))} AS __time, "
            f"{_clean(column('EVENTID'))} AS __event, {result} AS __result, "
            f"COALESCE(regexp_matches(upper({result}), '{FAILED_RESULT}'), false) AS __failed, {cause} AS __cause, "
            f"{', '.join(states)} FROM {relation}) WHERE __imsi <> '' AND __time IS NOT NULL AND __event IS NOT NULL")


def build_events(source: str, parquet: Path, target: Path) -> dict[str, Any]:
    """Write the events of an AMF or SMF Parquet file of a delivery, by IMSI and time."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
    with _duck(target.parent / '.spill') as duck:
        relation = f'read_parquet({sql_text(parquet)})'
        columns = [row[0] for row in duck.execute(f'DESCRIBE SELECT * FROM {relation}').fetchall()]
        duck.execute(f'COPY ({events_sql(source, relation, columns)} ORDER BY __imsi, __time) TO {sql_text(temporary)} '
                     f'(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {ROW_GROUP_ROWS})')
        events, imsis, failed, first, last = duck.execute(
            'SELECT COUNT(*), COUNT(DISTINCT __imsi), COUNT(*) FILTER (WHERE __failed), min(__time), max(__time) '
            f'FROM read_parquet({sql_text(temporary)})').fetchone()
    shutil.rmtree(target.parent / '.spill', ignore_errors=True)
    os.replace(temporary, target)
    return {'events': int(events), 'imsis': int(imsis), 'failed': int(failed), 'first': str(first or '')[:19],
            'last': str(last or '')[:19], 'version': EVENTS_VERSION}


# -- the DRA configuration ------------------------------------------------------------------------------------------

DRA_LINE = re.compile(r'^([A-Za-z][\w-]*)=(.*)$')


def parse_dra(files: list[tuple[Path, str]]) -> pd.DataFrame:
    """The configuration of the DRA nodes in their logs (``show-config``): one row per attribute, with its node, the
    path of its object and the object."""
    rows: list[dict[str, str]] = []
    for path, name in files:
        node = ''
        stack: list[tuple[int, str]] = []
        started = False
        with path.open('r', encoding='utf-8', errors='replace') as handle:
            for raw in handle:
                line = raw.rstrip('\r\n')
                stripped = line.strip()
                if not stripped or stripped == 'up':
                    continue
                if stripped.startswith('>'):
                    started = True
                    continue
                if not started or stripped.startswith('['):
                    continue
                match = DRA_LINE.match(stripped)
                if not match:
                    continue
                key, value = match.groups()
                indent = len(line) - len(line.lstrip(' '))
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                if key[0].isupper() and not value.startswith('"'):
                    if key == 'ManagedElement':
                        node = value
                    stack.append((indent, f'{key}={value}'))
                    continue
                rows.append({'Node': node, 'Object': stack[-1][1] if stack else '',
                             'Path': ','.join(item for _indent, item in stack), 'Attribute': key,
                             'Value': value[1:-1] if len(value) > 1 and value.startswith('"') and value.endswith('"') else value,
                             'File': name})
    frame = pd.DataFrame(rows, columns=['Node', 'Object', 'Path', 'Attribute', 'Value', 'File'])
    return frame.drop_duplicates(['Node', 'Path', 'Attribute', 'Value']).reset_index(drop=True)


def dra_peers(path: Path) -> list[dict[str, Any]]:
    """The remote peers of the DRA nodes (Diameter hosts they route to): node, realm, peer, host, profile, state and
    addresses."""
    with duckdb.connect() as duck:
        frame = duck.execute(f'SELECT * FROM read_parquet({sql_text(path)})').df()
    for column in ('Node', 'Object', 'Path', 'Attribute', 'Value'):
        frame[column] = frame[column].astype('string').fillna('')
    if frame.empty:
        return []
    realms = (frame[frame['Object'].str.startswith('DscAdjacentRealm=') & frame['Attribute'].eq('realm')]
              .groupby(['Node', 'Path'])['Value'].first().to_dict())
    peers: dict[tuple[str, str], dict[str, Any]] = {}
    for row in frame[frame['Path'].str.contains('DscRemotePeer=', regex=False)].itertuples():
        parts = row.Path.split(',')
        index = max(position for position, part in enumerate(parts) if part.startswith('DscRemotePeer='))
        peer_path = ','.join(parts[:index + 1])
        peer = peers.setdefault((row.Node, peer_path), {
            'node': row.Node, 'peer': parts[index].split('=', 1)[1], 'realm': '', 'host': '', 'profile': '', 'state': '',
            'reason': '', 'addresses': []})
        realm_path = next((','.join(parts[:position + 1]) for position in range(index, -1, -1)
                           if parts[position].startswith('DscAdjacentRealm=')), None)
        if realm_path and not peer['realm']:
            peer['realm'] = realms.get((row.Node, realm_path), realm_path.rsplit('=', 1)[-1])
        if row.Path == peer_path:
            field = {'hostIdentity': 'host', 'capabilityProfile': 'profile', 'administrativeState': 'state',
                     'disconnectReason': 'reason'}.get(row.Attribute)
            if field and not peer[field]:
                peer[field] = row.Value
        elif row.Attribute == 'endpointAddress' and row.Value not in peer['addresses']:
            peer['addresses'].append(row.Value)
    return sorted(peers.values(), key=lambda item: (item['node'], item['realm'], item['peer']))


# -- reading a delivery ---------------------------------------------------------------------------------------------

def process_delivery(repository: Any, dataset_id: int, source: Path, *, progress: ProgressCallback | None = None,
                     normalization_version: int | None = None) -> dict[str, Any]:
    """Read a delivery of TMA: write each source as a Parquet file of the dataset, with every column it has, and derive
    the PCG records and the AMF and SMF events."""
    from src.modules.core.repository import local_now_iso

    started = time.monotonic()
    report = progress or (lambda _value: None)
    dataset = repository.get_dataset(int(dataset_id))
    if not dataset:
        raise ValueError('Dataset not found.')
    source = Path(source)
    work = store_root(repository.db_path) / 'tmp' / f'{int(dataset_id)}-{os.getpid()}'
    shutil.rmtree(work, ignore_errors=True)
    stem = Path(str(dataset['file_name'] or source.name)).stem
    existing = source_files(source) if source.parent.name.endswith(FOLDER_SUFFIX) else {}
    folder = (source.parent if existing else source.parent / f'{stem}{FOLDER_SUFFIX}')
    try:
        report(5)
        sources: dict[str, dict[str, Any]] = {}
        skipped: list[dict[str, str]] = []
        files_read = 0
        if existing:
            # (Processed again: its sources are already Parquet files; their records and events are derived again.)
            written = existing
            for name, path in written.items():
                previous = (dataset_summary(dataset).get('sources') or {}).get(name) or {}
                sources[name] = {'files': previous.get('files', 1), 'names': previous.get('names', [])}
            skipped = list(dataset_summary(dataset).get('skipped') or [])
            files_read = sum(int(item['files'] or 0) for item in sources.values())
        else:
            found, skipped = _delivery_files(source, work / 'files')
            by_source: dict[str, list[tuple[Path, str]]] = {}
            seen: dict[str, str] = {}
            for path, name in found:
                # (A file twice in a delivery, as a CSV and as its ZIP, is read once: its rows would count twice.)
                digest = _content_digest(path)
                if digest in seen:
                    skipped.append({'file': name, 'reason': f'same content as {seen[digest]}'})
                    continue
                seen[digest] = name
                kind = classify(path)
                if kind is None:
                    skipped.append({'file': name, 'reason': 'not an export of TMA (no IMSI and TIME columns)'})
                    continue
                by_source.setdefault(kind, []).append((path, name))
            if not by_source:
                raise ValueError('The delivery has no export of TMA: the PCG, AMF and SMF exports (CSV, or their ZIP) '
                                 'and the DRA configuration logs are read.')
            report(15)
            staging = folder.with_name(f'.{folder.name}.{os.getpid()}.tmp')
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True)
            with _duck(work / 'spill', memory='3GB') as duck:
                for position, name in enumerate(SOURCES):
                    items = by_source.get(name) or []
                    if not items:
                        continue
                    target = staging / f'{name}.parquet'
                    if name == 'DRA':
                        duck.register('dra_rows', parse_dra(items))
                        duck.execute(f'COPY (SELECT * FROM dra_rows) TO {sql_text(target)} (FORMAT parquet, COMPRESSION zstd)')
                        duck.unregister('dra_rows')
                    else:
                        duck.execute(f'COPY (SELECT * FROM {_read_relation([path for path, _name in items])}) TO '
                                     f'{sql_text(target)} (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {ROW_GROUP_ROWS})')
                    sources[name] = {'files': len(items), 'names': sorted(item_name for _path, item_name in items)}
                    files_read += len(items)
                    report(15 + 45 * (position + 1) // len(SOURCES))
            shutil.rmtree(folder, ignore_errors=True)
            os.replace(staging, folder)
            written = {name: folder / f'{name}.parquet' for name in sources}
        report(65)
        rows = 0
        header: list[str] = []
        with _duck() as duck:
            for name, path in written.items():
                relation = f'read_parquet({sql_text(path)})'
                columns = [row[0] for row in duck.execute(f'DESCRIBE SELECT * FROM {relation}').fetchall()]
                count = int(duck.execute(f'SELECT COUNT(*) FROM {relation}').fetchone()[0])
                present = _columns_by_identity(columns)
                nodes = {}
                if name != 'DRA' and 'ME' in present:
                    nodes = dict(duck.execute(f'SELECT CAST({quote(present["ME"])} AS VARCHAR), COUNT(*) FROM {relation} '
                                              'GROUP BY ALL ORDER BY 2 DESC LIMIT 20').fetchall())
                elif name == 'DRA':
                    nodes = dict(duck.execute(f'SELECT "Node", COUNT(*) FROM {relation} GROUP BY ALL ORDER BY 2 DESC').fetchall())
                sources[name].update({'rows': count, 'columns': len(columns), 'nodes': nodes})
                rows += count
                header.extend(column for column in columns if column not in header)
        if not rows:
            raise ValueError('The TMA Logs have no rows.')
        current = settings(repository)
        records: dict[str, Any] = {}
        if 'PCG' in written:
            records = build_records(written['PCG'], records_path(repository.db_path, dataset_id), current)
            sources['PCG'].update({key: records[key] for key in ('records', 'imsis', 'first', 'last')})
        else:
            records_path(repository.db_path, dataset_id).unlink(missing_ok=True)
        report(80)
        for name in EVENT_SOURCES:
            target = events_path(repository.db_path, dataset_id, name)
            if name in written:
                sources[name].update(build_events(name, written[name], target))
            else:
                target.unlink(missing_ok=True)
        report(95)
        primary = written[next(name for name in SOURCES if name in written)]
        if not existing and source.resolve() != primary.resolve():
            if source.exists():
                source.unlink()
            with repository.connection() as connection:
                connection.execute('UPDATE datasets SET stored_path = ? WHERE id = ?', (str(primary), int(dataset_id)))
        summary = {'tma': {**records, 'rows': rows, 'files': files_read, 'file': folder.name, 'sources': sources,
                           'skipped': skipped[:200], 'skipped_count': len(skipped),
                           'nodes': (sources.get('PCG') or {}).get('nodes', {})}}
        profile = {
            'status': 'ready', 'progress': 100, 'processing_step': 'Completed', 'dataset_kind': KIND,
            'row_count': rows, 'column_count': len(header), 'default_metric': '', 'default_aggregation': 'all',
            'available_metrics_json': '[]', 'available_aggregations_json': '[]', 'filter_options_json': '{}',
            'summary_json': json.dumps(summary, ensure_ascii=False), 'kpis_json': '{}',
            'processed_at': local_now_iso(), 'last_error': None,
        }
        if normalization_version is not None:
            profile['normalization_version'] = int(normalization_version)
        repository.replace_dataset_source_columns(int(dataset_id), header)
        repository.update_dataset_profile(int(dataset_id), **profile)
        return {'rows': rows, **{key: records.get(key) for key in ('records', 'imsis', 'first', 'last')},
                'files': files_read, 'file': folder.name, 'seconds': round(time.monotonic() - started, 1),
                'sources': {name: {key: item.get(key) for key in ('files', 'rows', 'records', 'events', 'failed', 'imsis',
                                                                  'first', 'last') if item.get(key) is not None}
                            for name, item in sources.items()},
                'skipped': len(skipped)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def dataset_summary(row: Any) -> dict[str, Any]:
    try:
        summary = json.loads((row.get('summary_json') if isinstance(row, dict) else row['summary_json']) or '{}')
    except (TypeError, ValueError, KeyError, IndexError):
        summary = {}
    tma = summary.get('tma') or {}
    if tma and not tma.get('sources'):
        # (Processed before the other sources were read: PCG exports alone.)
        tma = {**tma, 'sources': {'PCG': {key: tma.get(key) for key in ('files', 'rows', 'records', 'imsis', 'first', 'last',
                                                                         'nodes')}}}
    return tma


def ready_datasets(repository: Any) -> list[dict[str, Any]]:
    """The ready TMA Logs of a workspace with their files, records and events, newest first."""
    datasets = []
    for row in repository.list_datasets():
        if not is_kind(row['dataset_kind']) or str(row['status'] or '') != 'ready':
            continue
        dataset_id = int(row['id'])
        files = source_files(row['stored_path'])
        records = records_path(repository.db_path, dataset_id)
        events = {name: events_path(repository.db_path, dataset_id, name) for name in EVENT_SOURCES}
        # (The paths after the summary, whose 'files' is how many files the delivery had.)
        item = {**dataset_summary(row), 'id': dataset_id, 'file_name': row['file_name'], 'uploaded_at': row['uploaded_at'],
                'processed_at': row['processed_at'], 'files': files,
                'records_path': records if records.is_file() else None,
                'events_paths': {name: path for name, path in events.items() if path.is_file()}}
        if item['records_path'] or item['events_paths'] or 'DRA' in files:
            datasets.append(item)
    datasets.sort(key=lambda item: (str(item.get('uploaded_at') or ''), int(item['id'])), reverse=True)
    return datasets


def ensure_records(repository: Any) -> list[int]:
    """Derive again the PCG records and the AMF and SMF events of the ready TMA Logs that miss them or are of other APNs
    or versions."""
    current = settings(repository)
    version = records_version(current)
    rebuilt = []
    for row in repository.list_datasets():
        if not is_kind(row['dataset_kind']) or str(row['status'] or '') != 'ready':
            continue
        dataset_id = int(row['id'])
        files = source_files(row['stored_path'])
        summary = dataset_summary(row)
        sources = dict(summary.get('sources') or {})
        changed: dict[str, Any] = {}
        path = records_path(repository.db_path, dataset_id)
        if 'PCG' in files and not (path.is_file() and summary.get('version') == version):
            records = build_records(files['PCG'], path, current)
            changed.update(records)
            sources['PCG'] = {**(sources.get('PCG') or {}), **{key: records[key] for key in ('records', 'imsis', 'first', 'last')}}
        for name in EVENT_SOURCES:
            target = events_path(repository.db_path, dataset_id, name)
            if name in files and not (target.is_file() and (sources.get(name) or {}).get('version') == EVENTS_VERSION):
                sources[name] = {**(sources.get(name) or {}), **build_events(name, files[name], target)}
                changed['sources'] = sources
        if not changed:
            continue
        try:
            whole = json.loads(row['summary_json'] or '{}')
        except (TypeError, ValueError):
            whole = {}
        whole['tma'] = {**(whole.get('tma') or {}), **changed, 'sources': sources}
        repository.update_dataset_profile(dataset_id, summary_json=json.dumps(whole, ensure_ascii=False))
        rebuilt.append(dataset_id)
    return rebuilt


def forget_datasets(repository: Any, input_dir: Any = None) -> None:
    """Remove the records and events of the TMA Logs deleted, the files of their sources and the fields written for the
    CDRs deleted."""
    root = store_root(repository.db_path)
    with repository.connection() as connection:
        alive = {int(row[0]) for row in connection.execute('SELECT id FROM datasets')}
        stored = [str(row[0] or '') for row in connection.execute('SELECT stored_path FROM datasets')]
    kept_folders = {Path(path).parent.resolve() for path in stored if Path(path).parent.name.endswith(FOLDER_SUFFIX)}
    if root.is_dir():
        for folder in root.iterdir():
            if folder.is_dir() and folder.name.isdigit() and int(folder.name) not in alive:
                shutil.rmtree(folder, ignore_errors=True)
        for path in (root / FILLS_FOLDER).glob('*.*') if (root / FILLS_FOLDER).is_dir() else ():
            if path.stem.isdigit() and int(path.stem) not in alive:
                path.unlink(missing_ok=True)
    # (The folders of the sources of the TMA Logs deleted; a folder written in the last hour may be of a delivery being
    # read, whose dataset does not point at it yet.)
    parents = {Path(path).parent.parent if Path(path).parent.name.endswith(FOLDER_SUFFIX) else Path(path).parent
               for path in stored if path} | ({Path(str(input_dir))} if input_dir else set())
    for parent in parents:
        for folder in parent.glob(f'*{FOLDER_SUFFIX}') if parent.is_dir() else ():
            if folder.is_dir() and folder.resolve() not in kept_folders and time.time() - folder.stat().st_mtime > 3600:
                shutil.rmtree(folder, ignore_errors=True)


# -- matching the tests of a CDR -------------------------------------------------------------------------------------

def ue_ip(value: Any) -> str:
    """The UE IP of a test: the address of its TCP flows in Source_IP (``10.207.157.65 (TCP)``)."""
    match = UE_IP_PATTERN.search(str(value or ''))
    return match.group(1) if match else ''


def _imsi(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ''
    if isinstance(value, float):
        return str(int(value))
    return re.sub(r'[^0-9]', '', str(value))


def _end_times(values: pd.Series) -> pd.Series:
    """The times of the tests: day first in the CDRs (12.5.2026 10:21:45.400), ISO or month first otherwise."""
    text = values.astype('string').str.strip()
    parsed = pd.Series(pd.NaT, index=values.index, dtype='datetime64[ns]')
    for pattern, dayfirst in ((r'^\d{4}-', False), (r'^\d{1,2}\.\d{1,2}\.\d{4}', True), (r'^\d{1,2}/\d{1,2}/\d{4}', False)):
        chosen = text.str.match(pattern).fillna(False).astype(bool) & parsed.isna()
        if chosen.any():
            parsed[chosen] = pd.to_datetime(text[chosen], errors='coerce', format='mixed', dayfirst=dayfirst)
    return parsed


def test_keys(tests: pd.DataFrame) -> pd.DataFrame:
    """The JOIN_ID key, UE IP (empty without one), IMSI, end and start time of the tests of a CDR (those without a
    JOIN_ID, IMSI or usable timestamp are left out)."""
    frame = pd.DataFrame({
        '__addresses': tests['Source_IP'].astype('string').fillna('') if 'Source_IP' in tests else '',
        KEY_COLUMN: tests[JOIN_COLUMN].astype('string').str.strip().str.lower(),
        '__ip': tests['Source_IP'].astype('string').fillna('').map(ue_ip) if 'Source_IP' in tests else '',
        '__imsi': tests['IMSI'].map(_imsi),
        '__t': _end_times(tests['Test_End_Time']) if 'Test_End_Time' in tests else pd.NaT,
        '__start': _end_times(tests['Test_Start_Time']) if 'Test_Start_Time' in tests else pd.NaT,
    })
    frame['__start'] = pd.to_datetime(frame['__start']).fillna(frame['__t'])
    frame['__use_start'] = frame['__t'].isna()
    frame['__t'] = frame['__t'].fillna(frame['__start'])
    frame = frame[frame[KEY_COLUMN].notna() & frame[KEY_COLUMN].ne('') & frame['__imsi'].ne('') & frame['__t'].notna()]
    return frame.drop_duplicates(KEY_COLUMN).reset_index(drop=True)


def match_sql(records: str, window_seconds: int) -> str:
    """Keep the original TCP/end match first. Require one node across the entire fallback window.

    Join on adjacent time buckets to bound the candidate set even for a SIM active for months.
    Rank narrow rows before retrieving the report metrics.
    """
    fields = [*IDENTITY_FIELDS.values(), *pcg_numeric_fields()[:-1]]
    out = ', '.join(f'r.{quote(name)}' for name in fields)
    key = quote(KEY_COLUMN)
    width = max(1, int(window_seconds))
    return rf"""
        WITH recs AS MATERIALIZED ({records}),
        addresses AS (
            SELECT {key} AS k, __imsi, __t, __use_start, __ip AS primary_ip,
                   unnest(regexp_extract_all(__addresses, '([0-9a-fA-F:.]+)\s*\((TCP|UDP|ICMP)\)', 1)
                          || ['']) AS ip,
                   unnest(regexp_extract_all(__addresses, '([0-9a-fA-F:.]+)\s*\((TCP|UDP|ICMP)\)', 2)
                          || ['IMSI']) AS protocol
            FROM tests
        ), slots AS (
            SELECT *, floor(epoch(__t)/{width}) + unnest([-1,0,1]) AS bucket FROM addresses
            WHERE ip <> '' OR NOT __use_start
        ), candidates AS (
            SELECT t.*, r.__time, r.TMA_PCG_ME AS node, abs(epoch(t.__t)-epoch(r.__time)) AS d,
                   CASE WHEN NOT __use_start AND protocol='TCP' AND ip=primary_ip THEN 0
                        WHEN ip='' THEN 2 ELSE 1 END AS priority
            FROM slots t JOIN recs r ON t.__imsi=r.__imsi AND t.ip=r.__ip
              AND t.bucket=floor(epoch(r.__time)/{width})
            WHERE abs(epoch(t.__t)-epoch(r.__time)) <= {int(window_seconds)}
        ), best AS (
            SELECT *, count(DISTINCT node) OVER (PARTITION BY k, priority) AS nodes
            FROM candidates
            QUALIFY row_number() OVER (PARTITION BY k ORDER BY priority, node IS NULL, d, __time, ip, protocol)=1
        )
        SELECT t.{key}, {out}, strftime(r.__time, '%Y-%m-%d %H:%M:%S.%g') AS {TIME_FIELD},
               round(abs(epoch(t.__t)-epoch(r.__time)),3) AS {TIME_DIFFERENCE_FIELD},
               CASE WHEN r.__time IS NOT NULL THEN b.protocol || CASE WHEN b.__use_start THEN ' / start' ELSE ' / end' END END AS {METHOD},
               CASE WHEN r.__time IS NOT NULL THEN CASE b.priority WHEN 0 THEN 'High' WHEN 1 THEN 'Medium' ELSE 'Low' END END AS {CONFIDENCE},
               CASE WHEN r.TMA_PCG_ME IS NOT NULL THEN NULL
                    WHEN b.nodes > 1 THEN 'Multiple PCG nodes'
                    WHEN b.k IS NOT NULL THEN 'Report without node'
                    WHEN NOT regexp_matches(t.__addresses, '[0-9a-fA-F:.]+\s*\((TCP|UDP|ICMP)\)') THEN 'No usable UE IP'
                    ELSE 'No matching report in window' END AS {REASON}
        FROM tests t LEFT JOIN best b ON t.{key}=b.k
        LEFT JOIN recs r ON b.__imsi=r.__imsi AND b.ip=r.__ip AND b.__time=r.__time
                        AND (b.priority=0 OR b.nodes<=1)
    """


def match_tests(tests: pd.DataFrame, records: str, window_seconds: int, *, diagnostics: bool = False) -> pd.DataFrame:
    """The PCG fields of the tests (``test_keys``) matched with the records (a DuckDB relation)."""
    if tests.empty:
        return pd.DataFrame(columns=[KEY_COLUMN, *all_fields(('PCG',))])
    with duckdb.connect() as duck:
        duck.register('tests', tests)
        result = duck.execute(match_sql(records, window_seconds)).df()
        return result if diagnostics else result[result[TIME_FIELD].notna()]


def records_relation(datasets: list[dict[str, Any]], where: str = '') -> str:
    """The PCG records of the TMA Logs given (newest first): a time of a UE IP and IMSI in several of them is the newest
    one. ``where``: only those records (read with the statistics of the files, see tests_filter)."""
    files = [str(item['records_path']) for item in datasets if item.get('records_path')]
    order = 'CASE filename ' + ' '.join(f'WHEN {sql_text(path)} THEN {index}' for index, path in enumerate(files)) + ' END'
    names = ', '.join(sql_text(path) for path in files)
    return (f'SELECT * EXCLUDE (filename) FROM read_parquet([{names}], union_by_name = true, filename = true) '
            f'{"WHERE " + where if where else ""} '
            f'QUALIFY row_number() OVER (PARTITION BY __ip, __imsi, __time ORDER BY {order}) = 1')


def events_relation(datasets: list[dict[str, Any]], source: str, where: str = '') -> str | None:
    """The AMF or SMF events of the TMA Logs given (an event in several of them counts once). ``where``: only those
    events (read with the statistics of the files, see tests_filter)."""
    files = [str(item['events_paths'][source]) for item in datasets if source in (item.get('events_paths') or {})]
    if not files:
        return None
    names = ', '.join(sql_text(path) for path in files)
    condition = f' WHERE {where}' if where else ''
    if len(files) == 1:
        return f'SELECT * FROM read_parquet({names}){condition}'
    return (f'SELECT DISTINCT ON (__imsi, __time, __event, __result, node) * FROM read_parquet([{names}], '
            f'union_by_name = true){condition}')


def tests_filter(tests: pd.DataFrame, before_seconds: int, after_seconds: int) -> str:
    """The records or events that can be those of the tests (``test_keys``): of their IMSIs, from ``before_seconds``
    before the first start to ``after_seconds`` after the last end. Written with constants, so DuckDB reads only the
    row groups of the files (sorted by IMSI and time) that can hold them."""
    imsis = sorted({str(value) for value in tests['__imsi'] if str(value)})
    if not imsis or tests['__t'].isna().all():
        return 'FALSE'
    first = pd.Timestamp(tests['__start'].min()) - pd.Timedelta(seconds=before_seconds)
    last = pd.Timestamp(tests['__t'].max()) + pd.Timedelta(seconds=after_seconds)
    return (f"__imsi IN ({', '.join(sql_text(value) for value in imsis)}) AND __time BETWEEN "
            f"TIMESTAMP {sql_text(first.strftime('%Y-%m-%d %H:%M:%S'))} AND TIMESTAMP {sql_text(last.strftime('%Y-%m-%d %H:%M:%S'))}")


def event_fields_sql(source: str, events: str, apns: Iterable[str] = ()) -> str:
    """The TMA_AMF_ or TMA_SMF_ fields of each test of the table ``tests`` (__join_key, __imsi, __start, __t): its events
    from its start to its end (how many of each kind, the failures and their causes, the kinds of event) and the state of
    the UE at its end. Events of an APN that is not one of ``apns`` (IMS sessions…) are not of the tests (none: every
    APN)."""
    prefix = f'{COLUMN_PREFIX}{source}_'
    key = quote(KEY_COLUMN)
    margin = int(EVENT_MARGIN_SECONDS)
    kept = [str(name).strip().casefold() for name in apns if str(name).strip()]
    apn_filter = (f" WHERE e.apn IS NULL OR lower(e.apn) IN ({', '.join(sql_text(name) for name in kept)})" if kept else '')
    counts = ', '.join(f'COUNT(*) FILTER (WHERE {condition})::DOUBLE AS {quote(prefix + name)}'
                       for name, condition in EVENT_COUNTS[source])
    # (A test whose SIM has a state in the core at its end and no event during it has 0 of each.)
    totals = ', '.join(f'COALESCE(c.{quote(prefix + name)}, 0) AS {quote(prefix + name)}' for name, _condition in EVENT_COUNTS[source])
    failure = "__event || ' ' || COALESCE(__result, '') || COALESCE(': ' || __cause, '')"
    states = [state for _name, state in STATE_FIELDS[source]]
    carried = ', '.join(f'last_value({quote(state)} IGNORE NULLS) OVER w AS {quote(state)}' for state in states)
    state_out = ', '.join(
        f's.{quote(state)} AS {quote(prefix + name)}' if state in NUMERIC_STATES
        else f'CAST(s.{quote(state)} AS VARCHAR) AS {quote(prefix + name)}' for name, state in STATE_FIELDS[source])
    return (
        f'WITH ev AS (SELECT e.* FROM ({events}) e SEMI JOIN (SELECT DISTINCT __imsi FROM tests) i ON e.__imsi = i.__imsi'
        f'{apn_filter}), '
        # (Each test in the minutes it lasts and each event in its minute, joined by SIM and minute: an event meets only
        # the tests of its minute, never every test of its SIM.)
        f'spans AS (SELECT {key}, __imsi, __start, __t, unnest(range(CAST(floor(epoch(__start - INTERVAL {margin} SECOND) / 60) AS BIGINT), '
        f'CAST(floor(epoch(__t + INTERVAL {margin} SECOND) / 60) AS BIGINT) + 1)) AS __minute FROM tests), '
        f'inside AS (SELECT t.{key} AS k, e.* FROM spans t JOIN (SELECT *, CAST(floor(epoch(__time) / 60) AS BIGINT) AS __minute '
        f'FROM ev) e ON e.__imsi = t.__imsi AND e.__minute = t.__minute AND '
        f'e.__time BETWEEN t.__start - INTERVAL {margin} SECOND AND t.__t + INTERVAL {margin} SECOND), '
        f'counted AS (SELECT k, {counts} FROM inside GROUP BY k), '
        # (The failures of a test once each, by the time each first happened, then by name: the same list every time.)
        f'failed AS (SELECT k, string_agg(failure, \' | \' ORDER BY first_time, failure) AS {quote(prefix + "Failures")} FROM ('
        f'SELECT k, failure, first_time, row_number() OVER (PARTITION BY k ORDER BY first_time, failure) AS r FROM ('
        f'SELECT k, {failure} AS failure, min(__time) AS first_time FROM inside WHERE __failed GROUP BY k, failure)) '
        f'WHERE r <= {FAILURES_LISTED} GROUP BY k), '
        f'kinds AS (SELECT k, string_agg(__event || \' ×\' || n, \' · \' ORDER BY n DESC, __event) AS {quote(prefix + "Event_Types")} '
        f'FROM (SELECT k, __event, COUNT(*) AS n, row_number() OVER (PARTITION BY k ORDER BY COUNT(*) DESC, __event) AS r '
        f'FROM inside GROUP BY k, __event) WHERE r <= {EVENT_TYPES_LISTED} GROUP BY k), '
        f'state AS (SELECT __imsi, __time, {carried} FROM ev WINDOW w AS (PARTITION BY __imsi ORDER BY __time, __event, '
        f'__result NULLS FIRST, node NULLS FIRST '
        'ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)), '
        f'ended AS (SELECT t.{key} AS k, epoch(t.__t) - epoch(s.__time) AS age, s.* FROM tests t ASOF JOIN state s '
        f'ON t.__imsi = s.__imsi AND t.__t + INTERVAL {margin} SECOND >= s.__time), '
        f'kept AS (SELECT * FROM ended WHERE age <= {int(STATE_WINDOW_SECONDS)}) '
        f'SELECT COALESCE(c.k, s.k) AS {key}, {totals}, failed.{quote(prefix + "Failures")}, '
        f'kinds.{quote(prefix + "Event_Types")}, {state_out}, '
        f"strftime(s.__time, '%Y-%m-%d %H:%M:%S.%g') AS {quote(prefix + 'State_Time')}, "
        f'round(GREATEST(s.age, 0), 3) AS {quote(prefix + "State_Age_s")} '
        'FROM counted c FULL JOIN kept s ON c.k = s.k LEFT JOIN kinds ON kinds.k = COALESCE(c.k, s.k) '
        'LEFT JOIN failed ON failed.k = COALESCE(c.k, s.k)')


def match_events(tests: pd.DataFrame, events: str, source: str, apns: Iterable[str] = ()) -> pd.DataFrame:
    """The TMA_AMF_ or TMA_SMF_ fields of the tests (``test_keys``) from the events given (a DuckDB relation)."""
    columns = [KEY_COLUMN, *all_fields((source,))]
    if tests.empty:
        return pd.DataFrame(columns=columns)
    with _duck(memory='3GB') as duck:
        duck.register('tests', tests[[KEY_COLUMN, '__imsi', '__start', '__t']])
        frame = duck.execute(event_fields_sql(source, events, apns)).df()
    for name in columns:
        if name not in frame:
            frame[name] = pd.NA
    return frame[columns]


def test_events(datasets: list[dict[str, Any]], imsi: str, start: Any, end: Any, margin_seconds: int = 60) -> pd.DataFrame:
    """Every event and PCG record of a SIM around a test, in time order: source, time, event, result, cause, node, RAT,
    cell and TAC (for the detail of a test in E2E Analysis)."""
    imsi = _imsi(imsi)
    begin = pd.Timestamp(start) - pd.Timedelta(seconds=margin_seconds)
    finish = pd.Timestamp(end) + pd.Timedelta(seconds=margin_seconds)
    window = (f"__imsi = {sql_text(imsi)} AND __time BETWEEN TIMESTAMP {sql_text(begin.strftime('%Y-%m-%d %H:%M:%S.%f'))} "
              f"AND TIMESTAMP {sql_text(finish.strftime('%Y-%m-%d %H:%M:%S.%f'))}")
    parts = []
    for source in EVENT_SOURCES:
        relation = events_relation(datasets, source)
        if relation:
            cell = "COALESCE(eci, nci)" if source == 'SMF' else 'eci'
            parts.append(f"SELECT '{source}' AS source, __time, __event AS event, __result AS result, __cause AS cause, "
                         f"node, rat, CAST({cell} AS VARCHAR) AS cell, CAST(tac AS VARCHAR) AS tac, apn "
                         f"FROM ({relation}) WHERE {window}")
    if any(item.get('records_path') for item in datasets):
        parts.append(f"SELECT 'PCG' AS source, __time, 'SERVICE_USAGE' AS event, NULL AS result, NULL AS cause, "
                     f'{quote("TMA_PCG_ME")} AS node, {quote("TMA_PCG_RAT")} AS rat, '
                     f'COALESCE({quote("TMA_PCG_ECI")}, {quote("TMA_PCG_NCI")}) AS cell, {quote("TMA_PCG_TAC")} AS tac, '
                     f'{quote("TMA_PCG_APN")} AS apn '
                     f'FROM ({records_relation(datasets)}) WHERE {window}')
    if not parts:
        return pd.DataFrame(columns=['source', 'time', 'event', 'result', 'cause', 'node', 'rat', 'cell', 'tac', 'apn',
                                     'failed', 'in_test'])
    with duckdb.connect() as duck:
        frame = duck.execute(f'SELECT * FROM ({" UNION ALL BY NAME ".join(parts)}) ORDER BY __time, source').df()
    frame['failed'] = frame['result'].astype('string').str.upper().str.contains(FAILED_RESULT, regex=True).fillna(False)
    frame['in_test'] = (frame['__time'] >= pd.Timestamp(start) - pd.Timedelta(seconds=EVENT_MARGIN_SECONDS)) & (
        frame['__time'] <= pd.Timestamp(end) + pd.Timedelta(seconds=EVENT_MARGIN_SECONDS))
    frame['time'] = frame['__time'].dt.strftime('%Y-%m-%d %H:%M:%S.%f').str[:23]
    return frame.drop(columns='__time')


# -- the TMA fields of the CDRs ---------------------------------------------------------------------------------------

def ensure_table(repository: Any) -> None:
    from src.modules.core.repository import schema_in_place

    schema = (f'CREATE TABLE IF NOT EXISTS {FILLS_TABLE} (dataset_id INTEGER PRIMARY KEY, version TEXT NOT NULL, '
              'cdr_revision TEXT NOT NULL, tests INTEGER NOT NULL DEFAULT 0, matched INTEGER NOT NULL DEFAULT 0, '
              "tma_ids TEXT NOT NULL DEFAULT '', filled_at TEXT NOT NULL)")
    with repository.connection() as connection:
        if not schema_in_place(connection, schema):
            connection.execute(schema)


def fields_version(datasets: list[dict[str, Any]], current: dict[str, Any]) -> str:
    payload = json.dumps([FIELDS_VERSION, EVENTS_VERSION, records_version(current), current['window_seconds'],
                          sorted(name.casefold() for name in current.get('voice_apns') or []),
                          [(item['id'], str(item.get('processed_at') or ''), item.get('version'),
                            sorted(item.get('events_paths') or {})) for item in datasets]])
    return hashlib.sha1(payload.encode('utf-8')).hexdigest()[:16]


def _ready_cdrs(repository: Any) -> dict[int, dict[str, Any]]:
    return {int(row['id']): {'kind': str(row['dataset_kind']).casefold(), 'revision': str(row['processed_at'] or ''),
                             'file_name': str(row['file_name'] or '')}
            for row in repository.list_datasets()
            if str(row['dataset_kind'] or '').casefold() in CDR_KINDS and str(row['status'] or '').casefold() == 'ready'}


def _any_ready(repository: Any) -> bool:
    return any(is_kind(row['dataset_kind']) and str(row['status'] or '') == 'ready' for row in repository.list_datasets())


def stale_datasets(repository: Any) -> list[tuple[int, str]]:
    """The ready CDRs (copied) whose TMA fields are not those of the current TMA Logs and settings, newest first."""
    from src.modules.cdr import cdr_store

    ensure_table(repository)
    ready = _ready_cdrs(repository)
    if not ready:
        return []
    ensure_records(repository)
    version = fields_version(ready_datasets(repository), settings(repository))
    copied = cdr_store.shadow_ids(repository.db_path)
    with repository.connection() as connection:
        fills = {int(row['dataset_id']): row for row in connection.execute(f'SELECT * FROM {FILLS_TABLE}').fetchall()}
    stale = []
    any_ready = _any_ready(repository)
    for dataset_id, cdr in ready.items():
        if dataset_id not in copied:
            continue
        fill = fills.get(dataset_id)
        if fill is None and not any_ready:
            continue
        if (fill is None or fill['version'] != version or fill['cdr_revision'] != cdr['revision']
                or cdr_store.enrichment_in_copy_only(repository.db_path, cdr['kind'], dataset_id, SIDE_SOURCE, COLUMN_PREFIX)):
            stale.append((dataset_id, cdr['kind']))
    return sorted(stale, reverse=True)


def _record_fill(repository: Any, dataset_id: int, version: str, revision: str, tests: int, matched: int,
                 tma_ids: list[int]) -> None:
    from src.modules.core.repository import local_now_iso

    with repository.connection() as connection:
        connection.execute(
            f'INSERT INTO {FILLS_TABLE} (dataset_id, version, cdr_revision, tests, matched, tma_ids, filled_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(dataset_id) DO UPDATE SET version = excluded.version, '
            'cdr_revision = excluded.cdr_revision, tests = excluded.tests, matched = excluded.matched, '
            'tma_ids = excluded.tma_ids, filled_at = excluded.filled_at',
            (int(dataset_id), version, revision, int(tests), int(matched), ','.join(str(value) for value in tma_ids),
             local_now_iso()))


def cdr_tests(repository: Any, dataset_id: int, kind: str) -> pd.DataFrame | None:
    """The JOIN_ID, IMSI, end time (and the Source_IP and start time it has) of the tests of a CDR, from its copy; None
    without a key, IMSI or usable time column."""
    from src.modules.cdr import cdr_store
    from src.modules.cdr.column_names import resolve_column_name

    columns = repository.list_dataset_row_columns(int(dataset_id))
    names = CDR_COLUMNS.get(str(kind).casefold(), CDR_COLUMNS['data'])
    resolved = {field: resolve_column_name(columns, names[field]) for field in CDR_FIELDS}
    if kind == 'data' and not resolved['Test_End_Time'] and resolve_column_name(columns, 'Test_Start_Time'):
        del resolved['Test_End_Time']
    if not all(resolved.values()):
        return None
    resolved.update({field: column for field in OPTIONAL_CDR_FIELDS
                     if field in names and (column := resolve_column_name(columns, names[field]))})
    frame = cdr_store.read_cdr(repository.db_path, kind, int(dataset_id), list(dict.fromkeys(resolved.values())))
    return pd.DataFrame({field: frame[column] for field, column in resolved.items()})


def _sources_of(datasets: list[dict[str, Any]]) -> list[str]:
    """The sources whose fields the CDR tests take, of the TMA Logs given."""
    sources = []
    if any(item.get('records_path') for item in datasets):
        sources.append('PCG')
    sources.extend(source for source in EVENT_SOURCES if any(source in (item.get('events_paths') or {}) for item in datasets))
    return sources


def match_all(tests: pd.DataFrame, datasets: list[dict[str, Any]], window_seconds: int,
              apns: Iterable[str] = DEFAULT_APNS, only: Iterable[str] | None = None) -> pd.DataFrame:
    """Every TMA field of the tests (``test_keys``): PCG, AMF and SMF, of the sources the TMA Logs have (``only``: of
    those). Only the records and events of the IMSIs and days of the tests are read."""
    sources = [source for source in _sources_of(datasets) if only is None or source in set(only)]
    result = pd.DataFrame({KEY_COLUMN: pd.Series(dtype='string')})
    if tests.empty or not sources:
        return result
    frames = []
    if 'PCG' in sources:
        window = max(int(window_seconds), 0) + 1
        frames.append(match_tests(tests, records_relation(datasets, tests_filter(tests, window, window)), window_seconds, diagnostics=True))
    # Signalling still requires an actual end time.
    tests = tests[~tests['__use_start']]
    for source in EVENT_SOURCES:
        if tests.empty:
            break
        relation = events_relation(datasets, source, tests_filter(
            tests, int(STATE_WINDOW_SECONDS) + EVENT_MARGIN_SECONDS + 1, EVENT_MARGIN_SECONDS + 1))
        if source in sources and relation:
            frames.append(match_events(tests, relation, source, apns))
    for frame in frames:
        if frame.empty:
            continue
        frame = frame.copy()
        frame[KEY_COLUMN] = frame[KEY_COLUMN].astype('string')
        result = frame if result.empty and len(result.columns) == 1 else result.merge(frame, on=KEY_COLUMN, how='outer')
    for name in all_fields(sources):
        if name not in result:
            result[name] = pd.NA
    return result[[KEY_COLUMN, *all_fields(sources)]]


def fill_dataset(repository: Any, dataset_id: int, kind: str, should_stop: Callable[[], bool] = lambda: False) -> int:
    """Write the TMA fields of the tests of a CDR in its columnar copy: those of the PCG record matched for each test and
    of its AMF and SMF events; a CDR without any match keeps no ``TMA_`` column. Returns the tests with TMA fields, or -1
    to fill it later."""
    from src.modules.cdr import cdr_store
    from src.modules.cdr.cdr_store import KEYS_TOKEN
    from src.modules.cdr.column_names import resolve_column_name

    ensure_table(repository)
    dataset_id = int(dataset_id)
    cdr = _ready_cdrs(repository).get(dataset_id)
    if cdr is None or dataset_id not in cdr_store.shadow_ids(repository.db_path):
        return -1
    ensure_records(repository)
    datasets = ready_datasets(repository)
    current = settings(repository)
    version = fields_version(datasets, current)
    columns = repository.list_dataset_row_columns(dataset_id)
    existing = [column for column in columns if is_field(column)]
    # (The calls take the AMF and SMF fields of their SIM, of every APN; the Data tests, every source.)
    kind = str(kind).casefold()
    wanted = KIND_SOURCES.get(kind, KIND_SOURCES['data'])
    sources = [source for source in _sources_of(datasets) if source in wanted]
    tests = cdr_tests(repository, dataset_id, kind) if sources else None
    keys = test_keys(tests) if tests is not None else pd.DataFrame()
    matched_frame = (match_all(keys, datasets, current['window_seconds'],
                               current['apns'] if kind == 'data' else current.get('voice_apns') or (),
                               only=sources) if not keys.empty else pd.DataFrame())
    if should_stop():
        return -1
    # Diagnostics alone do not count as a matched report in App Events or E2E Analysis.
    matched = len(matched_frame)
    if REASON in matched_frame:
        evidence = [name for name in matched_frame if name not in (KEY_COLUMN, REASON)]
        unmatched = matched_frame[REASON].notna()
        matched -= int(matched_frame.loc[unmatched, evidence].isna().all(axis=1).sum())
    if not matched:
        if existing and not cdr_store.write_enrichment(repository, dataset_id, SIDE_SOURCE, existing, None, should_stop=should_stop):
            return -1
    else:
        fields = all_fields(sources)
        numeric = numeric_fields(sources)
        path = fill_path(repository.db_path, dataset_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # The same fields as those its copy has (the same TMA Logs read again…): its copy is not written again.
        ordered = matched_frame.sort_values(KEY_COLUMN).reset_index(drop=True)
        digest = hashlib.sha1(json.dumps([fields, str(int(pd.util.hash_pandas_object(ordered.astype('string'), index=False).sum()))])
                              .encode()).hexdigest()
        digest_path = path.with_suffix('.digest')
        unchanged = (set(existing) == set(fields) and digest_path.is_file()
                     and digest_path.read_text(encoding='utf-8').strip() == digest
                     and SIDE_SOURCE in cdr_store.side_sources(repository.db_path, cdr['kind'], dataset_id))
        if not unchanged:
            with duckdb.connect() as duck:
                duck.register('fields', matched_frame)
                duck.execute(f'COPY (SELECT * FROM fields) TO {sql_text(path)} (FORMAT parquet, COMPRESSION zstd)')
            selected = ', '.join([quote(KEY_COLUMN)] + [
                f'TRY_CAST({quote(name)} AS DOUBLE) AS {quote(name)}' if name in numeric else f'CAST({quote(name)} AS VARCHAR) AS {quote(name)}'
                for name in fields])
            sql = f'SELECT {selected} FROM read_parquet({sql_text(path)}) WHERE {quote(KEY_COLUMN)} IN {KEYS_TOKEN}'
            join_id = resolve_column_name(columns, JOIN_COLUMN)
            # (In the side file of the CDR, never rewriting its copy: see cdr_store side files.)
            if not cdr_store.write_enrichment(repository, dataset_id, SIDE_SOURCE, existing,
                                              (sql, join_id, KEY_COLUMN, fields), numeric, should_stop):
                return -1
            digest_path.write_text(digest, encoding='utf-8')
    _record_fill(repository, dataset_id, version, cdr['revision'], len(keys), matched, [item['id'] for item in datasets])
    return matched


def fields_signature(repository: Any, dataset_ids: Iterable[int]) -> str | None:
    """What the TMA fields of some CDRs are now (the TMA Logs they were written from and the CDRs as processed): None
    when none of them has TMA fields."""
    ensure_table(repository)
    ids = sorted({int(value) for value in dataset_ids})
    if not ids:
        return None
    with repository.connection() as connection:
        rows = connection.execute(
            f'SELECT dataset_id, version, cdr_revision, matched FROM {FILLS_TABLE} WHERE dataset_id IN '
            f'({", ".join("?" for _ in ids)}) ORDER BY dataset_id', ids).fetchall()
    if not any(int(row['matched'] or 0) for row in rows):
        return None
    return hashlib.sha1(json.dumps([[int(row['dataset_id']), row['version'], row['cdr_revision'], int(row['matched'] or 0)]
                                    for row in rows]).encode()).hexdigest()[:16]


def matched_summary(repository: Any) -> dict[str, Any]:
    """The CDRs with TMA fields: how many of their tests (with an IMSI) have them, for the TMA Logs card."""
    ensure_table(repository)
    ready = _ready_cdrs(repository)
    with repository.connection() as connection:
        rows = connection.execute(f'SELECT dataset_id, tests, matched FROM {FILLS_TABLE}').fetchall()
    cdrs = [{'dataset_id': int(row['dataset_id']), 'file_name': ready[int(row['dataset_id'])]['file_name'],
             'tests': int(row['tests']), 'matched': int(row['matched'])} for row in rows if int(row['dataset_id']) in ready]
    return {'cdrs': [item for item in cdrs if item['matched']], 'tests': sum(item['tests'] for item in cdrs),
            'matched': sum(item['matched'] for item in cdrs)}


# -- the background job ----------------------------------------------------------------------------------------------
_jobs: dict[str, dict[str, Any]] = {}
_failed: set[tuple[str, int]] = set()
_jobs_guard = threading.Lock()


def _key(database_path: Any) -> str:
    return str(Path(database_path).resolve())


# How each queued CDR is filled (fill_dataset), where the application runs it in a worker process (ticket #244).
FILL: Callable[..., int] | None = None


def queue_fill(repository: Any, submit: Callable[[Callable[[], None]], Any],
               should_stop: Callable[[], bool] = lambda: False) -> bool:
    """Queue the writing of the TMA fields of the CDRs whose fields are not those of the current TMA Logs (once per
    workspace, one CDR per job)."""
    key = _key(repository.db_path)
    with _jobs_guard:
        job = _jobs.get(key)
        if job and job['status'] == 'queued':
            return False
        if job and job['status'] == 'processing':
            job['again'] = True
            return False
        _jobs[key] = {'status': 'queued', 'queued_at': time.time(), 'started_at': None, 'done': 0, 'total': 0,
                      'name': '', 'again': False}

    def run() -> None:
        with _jobs_guard:
            _jobs[key].update(status='processing', started_at=_jobs[key]['started_at'] or time.time())
        follow = False
        try:
            if should_stop():
                return
            stale = [item for item in stale_datasets(repository) if (key, item[0]) not in _failed]
            with _jobs_guard:
                _jobs[key]['total'] = max(_jobs[key]['total'], _jobs[key]['done'] + len(stale))
            if stale:
                dataset_id, kind = stale[0]
                name = _ready_cdrs(repository).get(dataset_id, {}).get('file_name', '')
                with _jobs_guard:
                    _jobs[key]['name'] = name
                try:
                    # (Each CDR waits, a minute at most, while the users are making requests: they come first.)
                    from src.modules.core.idle_work import give_way, idle_work
                    with idle_work():
                        give_way(60)
                    matched = (FILL or fill_dataset)(repository, dataset_id, kind, should_stop)
                    if matched < 0:
                        return
                    if hasattr(repository, 'try_add_log'):
                        repository.try_add_log('system', 'tma_logs_fields_filled', json.dumps(
                            {'dataset_id': dataset_id, 'file': name, 'tests_with_tma_fields': matched}, ensure_ascii=False))
                except Exception as exc:  # noqa: BLE001 - a CDR that cannot be filled keeps its fields until restart.
                    _failed.add((key, dataset_id))
                    if hasattr(repository, 'try_add_log'):
                        repository.try_add_log('system', 'tma_logs_fill_failed', json.dumps(
                            {'dataset_id': dataset_id, 'file': name, 'error': str(exc)}, ensure_ascii=False))
                with _jobs_guard:
                    _jobs[key]['done'] += 1
                follow = any((key, item) not in _failed for item, _kind in stale_datasets(repository))
        finally:
            if follow:
                with _jobs_guard:
                    _jobs[key]['status'] = 'queued'
                submit(run)
            else:
                with _jobs_guard:
                    again = _jobs[key].get('again')
                    _jobs.pop(key, None)
                if again and not should_stop():
                    queue_fill(repository, submit, should_stop)

    submit(run)
    return True


def fill_tasks(database_path: Any) -> list[dict[str, Any]]:
    """The writing of the TMA fields in the CDRs, as a background task card."""
    with _jobs_guard:
        job = dict(_jobs.get(_key(database_path)) or {})
    if not job:
        return []
    detail = ((f"{job['done']} of {job['total']} CDRs written; waiting for the work before the next" if job['total']
               else 'Waiting for the work before it') if job['status'] == 'queued' else
              f"{job['name']} (CDR {job['done'] + 1} of {job['total']})" if job['total'] else 'Finding the CDRs to write')
    return [{
        'id': 'tma-logs-fill', 'label': 'TMA fields of the CDRs', 'detail': detail, 'status': job['status'],
        'progress': round(100 * job['done'] / job['total']) if job['total'] else None,
        'queued_at': job['queued_at'], 'started_at': job['started_at'], 'completed_at': None,
    }]
