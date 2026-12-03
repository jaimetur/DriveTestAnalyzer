"""TMA Logs: the session reports of the Vodafone core network (the PCG exports of TMA) and the TMA fields of the CDRs.

A TMA Logs dataset is one or more CSV exports of the PCG nodes (``PCG_Q3_11_14.csv``…, or their ZIP), written as its
Parquet source in the input folder and never in the workspace database. Its rows of the APNs of the drive test SIMs
(``wap.vodafone.co.uk`` by default) become its records: one per UE IP, IMSI and time, with the identity of the report
(PCG node, cells, nodes, IPs, RAT, TAC) and its KPIs (bytes and TCP segments added, the highest throughputs and the
average initial RTTs of the services it reports).

Each test of a CDR takes, as its ``TMA_`` fields, the record of its UE IP (from ``Source_IP``) and IMSI nearest in time to
its end (``Test_End_Time``), 300 seconds apart at most, as the manual process did (Tableau Prep 1 and 2 and the TMA
correlation script); ``TMA_Time_Difference_s`` says how far. The fields are written in the columnar copy of the CDRs,
in the background (see cdr_store.change_copy_columns), so every module reads them as any field of the CDR.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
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
ROW_GROUP_ROWS = 16384
RECORDS_VERSION = 1
COLUMN_PREFIX = 'TMA_'
JOIN_COLUMN = 'JOIN_ID'
KEY_COLUMN = '__join_key'
FILLS_TABLE = 'tma_logs_fills'
TABLE_TITLES = {FILLS_TABLE: 'TMA Logs Fills'}
CDR_KINDS = ('data', 'voice', 'speech')
SETTINGS_STATE_KEY = 'tma_logs_settings_v1'
DEFAULT_APNS = ('wap.vodafone.co.uk',)
DEFAULT_WINDOW_SECONDS = 300
TIME_DIFFERENCE_FIELD = 'TMA_Time_Difference_s'
RECORDS_FIELD = 'TMA_Records'
TIME_FIELD = 'TMA_Time'
# The UE IP of a test: the address of its TCP flows in Source_IP (as Tableau Prep 1 extracted it).
UE_IP_PATTERN = re.compile(r'([0-9a-fA-F:.]+)\s*\(TCP\)')
# The CDR columns a test is matched with.
CDR_FIELDS = ('JOIN_ID', 'Source_IP', 'IMSI', 'Test_End_Time')

ProgressCallback = Callable[[int], None]


def _identity(name: object) -> str:
    return re.sub(r'[^A-Z0-9]', '', str(name).upper())


# The columns of the PCG exports kept, by identity (any spelling: ``CP IP:IPV4`` and ``CP_IP:IPV4`` are the same), and
# the field each one gives: the identity of the report (its first row at that time), the totals, the highest values and
# the averages of the rows of the report. MSISDN and IMEISV are never kept.
IDENTITY_FIELDS = {
    'ME': 'TMA_ME', 'APN': 'TMA_APN', 'CI': 'TMA_CI', 'CPIPIPV4': 'TMA_CP_IP', 'ECI': 'TMA_ECI', 'IMSI': 'TMA_IMSI',
    'SRCIPADDRESSIPV4': 'TMA_UE_IP', 'UPIPIPV4': 'TMA_UP_IP', 'ECELLID': 'TMA_eCellId', 'ENODEB': 'TMA_eNodeB',
    'GCI': 'TMA_gCI', 'GNODEB': 'TMA_gNodeB', 'RAT': 'TMA_RAT', 'TAC': 'TMA_TAC', 'LAC': 'TMA_LAC',
    'MOBILEEQUIPMENT': 'TMA_Device',
}
SUM_FIELDS = {
    'SERVICEDLBYTES': 'TMA_Service_DL_Bytes', 'SERVICEULBYTES': 'TMA_Service_UL_Bytes',
    'TCPDLBYTES': 'TMA_TCP_DL_Bytes', 'TCPULBYTES': 'TMA_TCP_UL_Bytes',
    'DLTCPSEGMENTS': 'TMA_DL_TCP_Segments', 'ULTCPSEGMENTS': 'TMA_UL_TCP_Segments',
    'RTXDLTCPSEGMENTS': 'TMA_RTX_DL_TCP_Segments', 'RTXULTCPSEGMENTS': 'TMA_RTX_UL_TCP_Segments',
}
MAX_FIELDS = {
    'MAXDLTHROUGHPUT': 'TMA_Max_DL_Throughput', 'MAXULTHROUGHPUT': 'TMA_Max_UL_Throughput', 'DURATION': 'TMA_Duration',
}
# (Their values are lists, [] or [12, 34]: their highest value.)
BURST_FIELDS = {'IPDLBURST': 'TMA_IP_DL_Burst_Throughput', 'IPULBURST': 'TMA_IP_UL_Burst_Throughput'}
MEAN_FIELDS = {
    'IRTTSERVER': 'TMA_IRTT_Server', 'IRTTUSER': 'TMA_IRTT_User', 'TCPIRTTSERVER': 'TMA_TCP_IRTT_Server',
    'TCPIRTTUSER': 'TMA_TCP_IRTT_User',
}
TIME_COLUMN = 'TIME'


def quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def sql_text(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def is_kind(kind: object) -> bool:
    return str(kind or '').strip().casefold() == KIND


def is_field(column: object) -> bool:
    return str(column or '').startswith(COLUMN_PREFIX)


def numeric_fields() -> list[str]:
    return [*SUM_FIELDS.values(), *MAX_FIELDS.values(), *BURST_FIELDS.values(), *MEAN_FIELDS.values(), RECORDS_FIELD,
            TIME_DIFFERENCE_FIELD]


def text_fields() -> list[str]:
    return [*IDENTITY_FIELDS.values(), TIME_FIELD]


def all_fields() -> list[str]:
    return [*text_fields(), *numeric_fields()]


def store_root(database_path: Any) -> Path:
    return Path(str(database_path)).resolve().parent / STORE_FOLDER


def records_path(database_path: Any, dataset_id: int) -> Path:
    return store_root(database_path) / str(int(dataset_id)) / RECORDS_FILE


def fill_path(database_path: Any, dataset_id: int) -> Path:
    return store_root(database_path) / FILLS_FOLDER / f'{int(dataset_id)}.parquet'


# -- settings ------------------------------------------------------------------------------------------------------

def settings(repository: Any) -> dict[str, Any]:
    """The APNs whose reports are kept (none: every APN) and the largest time difference of a match, of a workspace."""
    try:
        stored = json.loads(repository.get_workspace_state(SETTINGS_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    apns = stored.get('apns') if isinstance(stored, dict) else None
    window = stored.get('window_seconds') if isinstance(stored, dict) else None
    return {'apns': [str(value) for value in apns] if isinstance(apns, list) else list(DEFAULT_APNS),
            'window_seconds': int(window) if isinstance(window, int) else DEFAULT_WINDOW_SECONDS}


def save_settings(repository: Any, apns: Iterable[str], window_seconds: Any) -> dict[str, Any]:
    names = list(dict.fromkeys(value.strip() for value in apns if str(value).strip()))
    try:
        window = int(window_seconds)
    except (TypeError, ValueError) as exc:
        raise ValueError('The largest time difference must be a number of seconds.') from exc
    if not 1 <= window <= 3600:
        raise ValueError('The largest time difference must be between 1 and 3600 seconds.')
    repository.set_workspace_state(SETTINGS_STATE_KEY, json.dumps({'apns': names, 'window_seconds': window}))
    return settings(repository)


def records_version(current: dict[str, Any]) -> str:
    """What the records of a dataset depend on: their version and the APNs kept."""
    return hashlib.sha1(json.dumps([RECORDS_VERSION, sorted(name.casefold() for name in current['apns'])]).encode()).hexdigest()[:12]


# -- the delivery --------------------------------------------------------------------------------------------------

def _delivery_files(source: Path, work: Path) -> list[Path]:
    suffix = source.suffix.casefold()
    if suffix in {'.csv', '.txt', SOURCE_SUFFIX}:
        return [source]
    if suffix != '.zip':
        raise ValueError('TMA Logs are the CSV exports of the PCG nodes, or their ZIP.')
    work.mkdir(parents=True, exist_ok=True)
    files = []
    with zipfile.ZipFile(source) as archive:
        members = [info for info in archive.infolist() if not info.is_dir()
                   and Path(info.filename).suffix.casefold() in {'.csv', '.txt'}
                   and not Path(info.filename).name.startswith(('.', '~$')) and '__MACOSX' not in Path(info.filename).parts]
        if not members:
            raise ValueError('The ZIP has no CSV export of TMA.')
        for index, info in enumerate(members):
            target = work / f'{index:03d}-{Path(info.filename).name}'
            with archive.open(info) as reader, target.open('wb') as writer:
                shutil.copyfileobj(reader, writer, 8 * 1024 ** 2)
            files.append(target)
    return files


def _read_relation(files: list[Path]) -> str:
    names = ', '.join(sql_text(path) for path in files)
    if all(path.suffix.casefold() == SOURCE_SUFFIX for path in files):
        return f'read_parquet([{names}], union_by_name = true)'
    return (f'read_csv([{names}], header = true, all_varchar = true, union_by_name = true, null_padding = true, '
            f'max_line_size = 16777216)')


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


def records_sql(relation: str, columns: Iterable[str], apns: list[str]) -> str:
    """The records of a delivery: one per UE IP, IMSI and time of the rows of the APNs kept."""
    present = _columns_by_identity(columns)
    for required in ('SRCIPADDRESSIPV4', 'IMSI', TIME_COLUMN):
        if required not in present:
            raise ValueError(f'These are not TMA Logs: they have no {required} column (the PCG exports have SRC_IP_ADDRESS:IPV4, '
                             'IMSI and TIME).')
    column = lambda key: quote(present[key])  # noqa: E731
    where = ''
    if apns and 'APN' in present:
        where = f' AND lower(TRIM({column("APN")})) IN ({", ".join(sql_text(name.casefold()) for name in apns)})'
    rows = (f"SELECT TRIM({column('SRCIPADDRESSIPV4')}) AS __ip, regexp_replace(CAST({column('IMSI')} AS VARCHAR), '[^0-9]', '', 'g') AS __imsi, "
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
            f"FROM ({rows}) WHERE __ip <> '' AND __imsi <> '' AND __time IS NOT NULL{where} GROUP BY __ip, __imsi, __time")


def build_records(source: Path, target: Path, current: dict[str, Any]) -> dict[str, Any]:
    """Write the records of a delivery (its Parquet source) for the APNs kept now."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
    with duckdb.connect(config={'memory_limit': '2GB', 'threads': 2}) as duck:
        relation = f'read_parquet({sql_text(source)})'
        columns = [row[0] for row in duck.execute(f'DESCRIBE SELECT * FROM {relation}').fetchall()]
        duck.execute(f'COPY ({records_sql(relation, columns, current["apns"])} ORDER BY __ip, __imsi, __time) '
                     f'TO {sql_text(temporary)} (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {ROW_GROUP_ROWS})')
        records, imsis, first, last = duck.execute(
            f'SELECT COUNT(*), COUNT(DISTINCT __imsi), min(__time), max(__time) FROM read_parquet({sql_text(temporary)})').fetchone()
    os.replace(temporary, target)
    return {'records': int(records), 'imsis': int(imsis), 'first': str(first or '')[:19], 'last': str(last or '')[:19],
            'version': records_version(current)}


def process_delivery(repository: Any, dataset_id: int, source: Path, *, progress: ProgressCallback | None = None,
                     normalization_version: int | None = None) -> dict[str, Any]:
    """Read TMA Logs, write them as the Parquet source of their dataset and derive their records."""
    from src.modules.core.repository import local_now_iso

    started = time.monotonic()
    report = progress or (lambda _value: None)
    dataset = repository.get_dataset(int(dataset_id))
    if not dataset:
        raise ValueError('Dataset not found.')
    source = Path(source)
    work = store_root(repository.db_path) / 'tmp' / f'{int(dataset_id)}-{os.getpid()}'
    shutil.rmtree(work, ignore_errors=True)
    try:
        report(10)
        files = _delivery_files(source, work / 'files')
        stem = Path(str(dataset['file_name'] or source.name)).stem
        target = source.parent / f'{stem}{SOURCE_SUFFIX}'
        rewrite = [path.resolve() for path in files] != [target.resolve()]
        temporary = target.with_name(f'.{target.name}.{os.getpid()}.tmp') if rewrite else target
        with duckdb.connect(config={'memory_limit': '2GB', 'threads': 1, 'preserve_insertion_order': True}) as duck:
            delivery = _read_relation(files)
            header = [row[0] for row in duck.execute(f'DESCRIBE SELECT * FROM {delivery}').fetchall()]
            present = _columns_by_identity(header)
            if not {'SRCIPADDRESSIPV4', 'IMSI', TIME_COLUMN} <= set(present):
                raise ValueError('These are not TMA Logs: the PCG exports have SRC_IP_ADDRESS:IPV4, IMSI and TIME columns.')
            report(30)
            if rewrite:
                duck.execute(f'COPY (SELECT * FROM {delivery}) TO {sql_text(temporary)} '
                             f'(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {ROW_GROUP_ROWS})')
            rows = int(duck.execute(f'SELECT COUNT(*) FROM read_parquet({sql_text(temporary)})').fetchone()[0])
            nodes = dict(duck.execute(
                f'SELECT CAST({quote(present["ME"])} AS VARCHAR), COUNT(*) FROM read_parquet({sql_text(temporary)}) '
                'GROUP BY ALL ORDER BY 2 DESC LIMIT 20').fetchall()) if 'ME' in present else {}
        if not rows:
            raise ValueError('The TMA Logs have no rows.')
        report(60)
        records = build_records(temporary, records_path(repository.db_path, dataset_id), settings(repository))
        report(90)
        if rewrite:
            os.replace(temporary, target)
        if source.resolve() != target.resolve():
            if source.exists():
                source.unlink()
            with repository.connection() as connection:
                connection.execute('UPDATE datasets SET stored_path = ? WHERE id = ?', (str(target), int(dataset_id)))
        summary = {'tma': {**records, 'rows': rows, 'files': len(files), 'nodes': nodes, 'file': target.name}}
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
        return {'rows': rows, **records, 'files': len(files), 'file': target.name, 'seconds': round(time.monotonic() - started, 1)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def dataset_summary(row: Any) -> dict[str, Any]:
    try:
        summary = json.loads((row.get('summary_json') if isinstance(row, dict) else row['summary_json']) or '{}')
    except (TypeError, ValueError):
        summary = {}
    return summary.get('tma') or {}


def ready_datasets(repository: Any) -> list[dict[str, Any]]:
    """The ready TMA Logs of a workspace with their records, newest first."""
    datasets = []
    for row in repository.list_datasets():
        if not is_kind(row['dataset_kind']) or str(row['status'] or '') != 'ready':
            continue
        path = records_path(repository.db_path, int(row['id']))
        if path.is_file():
            datasets.append({'id': int(row['id']), 'file_name': row['file_name'], 'uploaded_at': row['uploaded_at'],
                             'processed_at': row['processed_at'], 'records_path': path, **dataset_summary(row)})
    datasets.sort(key=lambda item: (str(item.get('uploaded_at') or ''), int(item['id'])), reverse=True)
    return datasets


def ensure_records(repository: Any) -> list[int]:
    """Derive again the records of the ready TMA Logs whose records are missing or of other APNs or version."""
    current = settings(repository)
    version = records_version(current)
    rebuilt = []
    for row in repository.list_datasets():
        if not is_kind(row['dataset_kind']) or str(row['status'] or '') != 'ready':
            continue
        path = records_path(repository.db_path, int(row['id']))
        summary = dataset_summary(row)
        if path.is_file() and summary.get('version') == version:
            continue
        source = Path(str(row['stored_path'] or ''))
        if source.suffix.casefold() != SOURCE_SUFFIX or not source.is_file():
            continue
        records = build_records(source, path, current)
        try:
            whole = json.loads(row['summary_json'] or '{}')
        except (TypeError, ValueError):
            whole = {}
        whole['tma'] = {**(whole.get('tma') or {}), **records}
        repository.update_dataset_profile(int(row['id']), summary_json=json.dumps(whole, ensure_ascii=False))
        rebuilt.append(int(row['id']))
    return rebuilt


def forget_datasets(repository: Any) -> None:
    """Remove the records of the TMA Logs deleted and the fields written for the CDRs deleted."""
    root = store_root(repository.db_path)
    if not root.is_dir():
        return
    with repository.connection() as connection:
        alive = {int(row[0]) for row in connection.execute('SELECT id FROM datasets')}
    for folder in root.iterdir():
        if folder.is_dir() and folder.name.isdigit() and int(folder.name) not in alive:
            shutil.rmtree(folder, ignore_errors=True)
    for path in (root / FILLS_FOLDER).glob('*.parquet') if (root / FILLS_FOLDER).is_dir() else ():
        if path.stem.isdigit() and int(path.stem) not in alive:
            path.unlink(missing_ok=True)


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
    """The end time of each test: day first in the CDRs (12.5.2026 10:21:45.400), ISO or month first otherwise."""
    text = values.astype('string').str.strip()
    parsed = pd.Series(pd.NaT, index=values.index, dtype='datetime64[ns]')
    for pattern, dayfirst in ((r'^\d{4}-', False), (r'^\d{1,2}\.\d{1,2}\.\d{4}', True), (r'^\d{1,2}/\d{1,2}/\d{4}', False)):
        chosen = text.str.match(pattern).fillna(False).astype(bool) & parsed.isna()
        if chosen.any():
            parsed[chosen] = pd.to_datetime(text[chosen], errors='coerce', format='mixed', dayfirst=dayfirst)
    return parsed


def test_keys(tests: pd.DataFrame) -> pd.DataFrame:
    """The JOIN_ID key, UE IP, IMSI and end time of the tests of a CDR (those without them are left out)."""
    frame = pd.DataFrame({
        KEY_COLUMN: tests[JOIN_COLUMN].astype('string').str.strip().str.lower(),
        '__ip': tests['Source_IP'].map(ue_ip),
        '__imsi': tests['IMSI'].map(_imsi),
        '__t': _end_times(tests['Test_End_Time']),
    })
    frame = frame[frame[KEY_COLUMN].notna() & frame[KEY_COLUMN].ne('') & frame['__ip'].ne('') & frame['__imsi'].ne('')
                  & frame['__t'].notna()]
    return frame.drop_duplicates(KEY_COLUMN).reset_index(drop=True)


def match_sql(records: str, window_seconds: int) -> str:
    """The TMA fields of each test of the table ``tests``: the record of ``records`` (a relation with __ip, __imsi,
    __time and the fields) of its UE IP and IMSI nearest to its end, the earlier one on a tie, ``window_seconds`` apart at
    most."""
    fields = all_fields()[:-1]
    out = ', '.join(f'm.{quote(name)}' for name in fields if name != TIME_FIELD)
    return (
        f'WITH recs AS ({records}), '
        'before AS (SELECT t.' + quote(KEY_COLUMN) + ' AS k, 0 AS side, epoch(t.__t) - epoch(r.__time) AS d, r.* FROM tests t '
        'ASOF JOIN recs r ON t.__ip = r.__ip AND t.__imsi = r.__imsi AND t.__t >= r.__time), '
        'after AS (SELECT t.' + quote(KEY_COLUMN) + ' AS k, 1 AS side, epoch(r.__time) - epoch(t.__t) AS d, r.* FROM tests t '
        'ASOF JOIN recs r ON t.__ip = r.__ip AND t.__imsi = r.__imsi AND t.__t <= r.__time), '
        'candidates AS (SELECT * FROM before UNION ALL BY NAME SELECT * FROM after), '
        f'm AS (SELECT * FROM candidates WHERE d <= {int(window_seconds)} '
        'QUALIFY row_number() OVER (PARTITION BY k ORDER BY d, side) = 1) '
        f'SELECT m.k AS {quote(KEY_COLUMN)}, {out}, strftime(m.__time, \'%Y-%m-%d %H:%M:%S.%g\') AS {quote(TIME_FIELD)}, '
        f'round(m.d, 3) AS {quote(TIME_DIFFERENCE_FIELD)} FROM m')


def match_tests(tests: pd.DataFrame, records: str, window_seconds: int) -> pd.DataFrame:
    """The TMA fields of the tests (``test_keys``) matched with the records (a DuckDB relation)."""
    if tests.empty:
        return pd.DataFrame(columns=[KEY_COLUMN, *all_fields()])
    with duckdb.connect() as duck:
        duck.register('tests', tests)
        return duck.execute(match_sql(records, window_seconds)).df()


def records_relation(datasets: list[dict[str, Any]]) -> str:
    """The records of the TMA Logs given (newest first): a time of a UE IP and IMSI in several of them is the newest one."""
    files = [str(item['records_path']) for item in datasets]
    order = 'CASE filename ' + ' '.join(f'WHEN {sql_text(path)} THEN {index}' for index, path in enumerate(files)) + ' END'
    names = ', '.join(sql_text(path) for path in files)
    return (f'SELECT * EXCLUDE (filename) FROM read_parquet([{names}], union_by_name = true, filename = true) '
            f'QUALIFY row_number() OVER (PARTITION BY __ip, __imsi, __time ORDER BY {order}) = 1')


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
    payload = json.dumps([records_version(current), current['window_seconds'],
                          [(item['id'], str(item.get('processed_at') or ''), item.get('version')) for item in datasets]])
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
        if fill is None or fill['version'] != version or fill['cdr_revision'] != cdr['revision']:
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
    """The JOIN_ID, Source_IP, IMSI and end time of the tests of a CDR, from its copy; None when it lacks one of them."""
    from src.modules.cdr import cdr_store
    from src.modules.cdr.column_names import resolve_column_name

    columns = repository.list_dataset_row_columns(int(dataset_id))
    resolved = {field: resolve_column_name(columns, field) for field in CDR_FIELDS}
    if not all(resolved.values()):
        return None
    frame = cdr_store.read_cdr(repository.db_path, kind, int(dataset_id), list(resolved.values()))
    return frame.rename(columns={column: field for field, column in resolved.items()})


def fill_dataset(repository: Any, dataset_id: int, kind: str, should_stop: Callable[[], bool] = lambda: False) -> int:
    """Write the TMA fields of the tests of a CDR in its columnar copy: those of the record matched for each test; a CDR
    without any match keeps no ``TMA_`` column. Returns the tests with TMA fields, or -1 to fill it later."""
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
    tests = cdr_tests(repository, dataset_id, kind) if datasets else None
    keys = test_keys(tests) if tests is not None else pd.DataFrame()
    matched_frame = match_tests(keys, records_relation(datasets), current['window_seconds']) if not keys.empty else pd.DataFrame()
    if should_stop():
        return -1
    matched = int(len(matched_frame))
    if not matched:
        if existing and not cdr_store.change_copy_columns(repository, dataset_id, drop=existing, should_stop=should_stop):
            return -1
    else:
        path = fill_path(repository.db_path, dataset_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect() as duck:
            duck.register('fields', matched_frame)
            duck.execute(f'COPY (SELECT * FROM fields) TO {sql_text(path)} (FORMAT parquet, COMPRESSION zstd)')
        fields = all_fields()
        numeric = numeric_fields()
        selected = ', '.join([quote(KEY_COLUMN)] + [
            f'TRY_CAST({quote(name)} AS DOUBLE) AS {quote(name)}' if name in numeric else f'CAST({quote(name)} AS VARCHAR) AS {quote(name)}'
            for name in fields])
        sql = f'SELECT {selected} FROM read_parquet({sql_text(path)}) WHERE {quote(KEY_COLUMN)} IN {KEYS_TOKEN}'
        join_id = resolve_column_name(columns, JOIN_COLUMN)
        drop = [column for column in existing if column not in set(fields)]
        if not cdr_store.change_copy_columns(repository, dataset_id, drop=drop, should_stop=should_stop,
                                             keyed=(sql, join_id, KEY_COLUMN, fields), numeric=numeric):
            return -1
    _record_fill(repository, dataset_id, version, cdr['revision'], len(keys), matched, [item['id'] for item in datasets])
    return matched


def matched_summary(repository: Any) -> dict[str, Any]:
    """The CDRs with TMA fields: how many of their tests (with a UE IP and IMSI) have them, for the TMA Logs card."""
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
                    matched = fill_dataset(repository, dataset_id, kind, should_stop)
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
