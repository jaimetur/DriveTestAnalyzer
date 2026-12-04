"""From the radio logs of Smart Orchestrator to one row per second of each capacity test of the CDRs.

It replaces the manual process (7 SQL exports, the split and ``ubin`` binning scripts, a Pentaho job and a Tableau Prep
flow) with one pipeline, in memory:

1. ``extract``: the 7 queries (``queries``), for the log files of the CDRs only, read in blocks.
2. ``bin_seconds``: each source to one row per car, carrier and second, as ``ubin`` did (bins of 1 s from the start of
   the second; the mean of every measure, the most frequent value of every identity such as the cell, its PCI or
   channel; on a tie the value of the latest sample, where ubin chose one without a fixed rule).
3. ``carriers_to_columns``: one row per car and second, each carrier in columns of its own (``LTE_RSRP_01`` …
   ``LTE_RSRP_06`` for LTE carriers 0–5, ``NR_RSRP_01`` … ``NR_RSRP_03`` for NR carriers 0–2), as the Pentaho job did;
   the datasets name them with the prefix of every field of Smart Orchestrator (``SO_LTE_RSRP_01``…).
   The pathloss, a measure of the uplink, is named ``LTE_UL_Pathloss`` and ``NR_UL_Pathloss`` (Pentaho named it DL).
4. ``join_ids``: the JOIN_ID of the CDR test of each second. The CDR test and the test of Smart Orchestrator are the
   same when their operator, log file and end time (to the second) are (as the Join 1 of the Tableau Prep flow; one
   second apart is accepted when no test ends in the same second); each second takes the JOIN_ID of the test of its log
   file, session and test ids (the Join 3 of the flow matched without the log file, and ids repeat between files).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable

import duckdb
import pandas as pd

from src.modules.smart_orchestrator import queries
from src.modules.smart_orchestrator.connector import ConnectionSettings, connect

SOURCE_NAMES = ('LTE_DL', 'LTE_UL', 'LTE_Radio', 'NR_DL', 'NR_UL', 'NR_Radio')
# The carriers kept in columns of their own: LTE carrier indexes 0-5 and NR 0-2 (as the manual process).
CARRIER_SLOTS = {'LTE': 6, 'NR': 3}
# The identities of a sample: the most frequent one of each second is kept.
IDENTITY_FIELDS = frozenset({'CGI', 'CGI_new', 'PCI_LTE', 'DL_EARFCN', 'BandNumber', 'NRARFCN', 'PCI_NR'})
# What identifies the test, car and position of a second (taken, for each second, from the first source that has it).
TEST_FIELDS = ('File_Name', 'Service', 'Operator', 'Raw_Session_Id', 'Raw_Test_Id')
FILES_PER_QUERY = 400
FETCH_ROWS = 50_000

# The name of each field of each source in the columns of the carriers (before _01, _02…); the fields not named here
# are ``<prefix>_<field>`` (LTE_DL_BLER, NR_UL_NumRBs…).
_NAMES: dict[str, tuple[str, dict[str, str]]] = {
    'LTE_DL': ('LTE_DL', {
        'NetPDSCHThroughput': 'LTE_NetPDSCHThroughputKbps', 'ScheduledPDSCHThroughput': 'LTE_ScheduledPDSCHThroughputKbps',
        'DLBandWidth': 'LTE_DLBandWidth', 'PCI_LTE': 'PCI_LTE', 'DL_EARFCN': 'DL_EARFCN', 'CGI': 'LTE_CGI',
        'CGI_new': 'LTE_CGI_new'}),
    'LTE_UL': ('LTE_UL', {
        'ULCellBandWidth': 'LTE_ULCellBandWidth', 'GrantedPUSCHThroughputKbps': 'LTE_GrantedPUSCHThroughputKbps',
        'ScheduledPUSCHThroughputKbps': 'LTE_ScheduledPUSCHThroughputKbps', 'NetPUSCHThroughputKbps': 'LTE_NetPUSCHThroughputKbps',
        'AveragePUSCHLayers': 'LTE_AveragePUSCHLayers', 'PuschTxPower': 'LTE_PuschTxPower', 'NumULGrant': 'LTE_NumULGrant',
        'CGI': 'LTE_CGI', 'CGI_new': 'LTE_CGI_new'}),
    'LTE_Radio': ('LTE', {
        'RSRP': 'LTE_RSRP', 'SINR': 'LTE_SINR', 'RSRQ': 'LTE_RSRQ', 'RSSI_LTE': 'RSSI_LTE', 'DL_EARFCN': 'DL_EARFCN',
        'CGI': 'LTE_CGI', 'CGI_new': 'LTE_CGI_new'}),
    'NR_DL': ('NR_DL', {
        'NetPDSCHThroughputKbps': 'NR_NetPDSCHThroughputKbps', 'ScheduledPDSCHThroughputKbps': 'NR_ScheduledPDSCHThroughputKbps',
        'PDSCH_BLER': 'NR_PDSCH_BLER', 'Residual_PDSCH_BLER': 'NR_Residual_PDSCH_BLER', 'NR_TB_Rate': 'NR_DL_TB_Rate',
        'NR_TB_Size': 'NR_DL_TB_Size', 'Avg_Num PDSCH RBs per Slot': 'NR_Avg_Num_PDSCH_RBs_per_Slot',
        'AVG_Num PDSCH REs per TB': 'NR_AVG_Num_PDSCH_REs_per_TB', 'DLCellBandWidth': 'NR_DLCellBandWidth',
        'BandNumber': 'NR_BandNumber', 'CGI': 'NR_CGI', 'CGI_new': 'NR_CGI_new'}),
    'NR_UL': ('NR_UL', {
        'NetPUSCHThroughputKbps': 'NR_NetPUSCHThroughputKbps', 'ScheduledPUSCHThroughputKbps': 'NR_ScheduledPUSCHThroughputKbps',
        'PUSCHTxPower': 'NR_PUSCHTxPower', 'ULBandwidth': 'NR_ULBandwidth', 'BandNumber': 'NR_BandNumber', 'CGI': 'NR_CGI',
        'CGI_new': 'NR_CGI_new'}),
    'NR_Radio': ('NR', {
        'NRARFCN': 'NRARFCN', 'PCI_NR': 'PCI_NR', 'BandNumber': 'NR_BandNumber', 'CGI': 'NR_CGI', 'CGI_new': 'NR_CGI_new'}),
}
# Where a column comes from several sources (the cell of a carrier), the first of these that has it.
SOURCE_PRIORITY = ('LTE_Radio', 'LTE_DL', 'LTE_UL', 'NR_Radio', 'NR_DL', 'NR_UL')
# The columns of a dataset of Smart Orchestrator Logs before those of the carriers.
JOIN_COLUMN = 'JOIN_ID'
FIELD_PREFIX = 'SO_'
BASE_COLUMNS = (JOIN_COLUMN, 'SO_Direction', 'SO_Time', 'SO_Device', 'SO_File_Name', 'SO_Latitude', 'SO_Longitude',
                'SO_Session_Id', 'SO_Test_Id', 'SO_Model')


class Stopped(Exception):
    """The user stopped the enrichment."""


def column_name(source: str, field_name: str) -> str:
    prefix, named = _NAMES[source]
    if field_name in named:
        return named[field_name]
    return f'{prefix}_{re.sub(r"[^0-9A-Za-z]+", "_", field_name).strip("_")}'


def technology(source: str) -> str:
    return source.split('_', 1)[0]


@dataclass
class Extraction:
    sources: dict[str, pd.DataFrame] = field(default_factory=dict)
    sessions: pd.DataFrame = field(default_factory=pd.DataFrame)
    rows: dict[str, int] = field(default_factory=dict)


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _read(cursor: Any, sql: str, params: list[str], should_stop: Callable[[], bool]) -> pd.DataFrame:
    cursor.execute(sql, params)
    names = [column[0] for column in cursor.description]
    frames = []
    while True:
        if should_stop():
            raise Stopped()
        rows = cursor.fetchmany(FETCH_ROWS)
        if not rows:
            break
        frames.append(pd.DataFrame.from_records(rows, columns=names))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=names)


def extract(settings: ConnectionSettings, files: Iterable[str], *, progress: Callable[[str, float], None] = lambda *_: None,
            should_stop: Callable[[], bool] = lambda: False, connector: Callable[..., Any] = connect) -> Extraction:
    """Read the 6 radio sources and the sessions of the log files given (read only, in blocks)."""
    names = sorted({str(name).strip() for name in files if str(name or '').strip()})
    result = Extraction()
    if not names:
        return result
    steps = [*SOURCE_NAMES, 'sessions']
    connection = connector(settings)
    try:
        with connection.cursor() as cursor:
            for index, step in enumerate(steps):
                progress(step, index / len(steps))
                parts = []
                for chunk in _chunks(names, FILES_PER_QUERY):
                    sql = queries.sessions_sql(len(chunk)) if step == 'sessions' else queries.SOURCES[step].sql(len(chunk))
                    parts.append(_read(cursor, sql, chunk, should_stop))
                frame = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
                result.rows[step] = len(frame)
                if step == 'sessions':
                    result.sessions = frame
                else:
                    result.sources[step] = frame
    finally:
        try:
            connection.close()
        except Exception:
            pass
    progress('done', 1.0)
    return result


def _quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def bin_seconds(frame: pd.DataFrame) -> pd.DataFrame:
    """One row per car, service, carrier and second: the mean of each measure and the most frequent value of each identity
    (the latest sample on a tie), with the position as the mean of its samples."""
    if frame is None or frame.empty:
        return pd.DataFrame(columns=['Device_Name', 'Service', 'Carrier_Index_Id', 'Second'])
    data = frame.copy()
    data['Time'] = pd.to_datetime(data['Time'], errors='coerce', format='mixed')
    data = data[data['Time'].notna()]
    # (By log file too, as the Pentaho job of the manual process joins them: a car never records two at once, but a second
    # it switched files in keeps the samples of each apart.)
    keys = ['Device_Name', *(['File_Name'] if 'File_Name' in data.columns else []), 'Service', 'Carrier_Index_Id']
    identity = [name for name in data.columns if (name in IDENTITY_FIELDS or name in TEST_FIELDS) and name not in keys]
    measures = [name for name in data.columns if name not in {*keys, *identity, 'Time', 'Date'}]
    for name in measures:
        data[name] = pd.to_numeric(data[name], errors='coerce')
    for name in identity:
        data[name] = data[name].astype('string')
    connection = duckdb.connect()
    try:
        connection.register('samples', data)
        group = ', '.join(_quote(name) for name in keys)
        base = (f'SELECT {group}, date_trunc(\'second\', "Time") AS "Second", '
                + ', '.join(f'avg({_quote(name)}) AS {_quote(name)}' for name in measures)
                + (', ' if measures else '') + f'max("Time") AS "__last" FROM samples GROUP BY ALL')
        result = connection.execute(base).df().drop(columns='__last')
        for name in identity:
            # (The count of each value in its second and its latest sample decide: count first, then the latest.)
            mode = connection.execute(
                f'WITH counted AS (SELECT {group}, date_trunc(\'second\', "Time") AS "Second", {_quote(name)} AS value, '
                f'count(*) AS n, max(epoch_ms("Time")) AS latest FROM samples WHERE {_quote(name)} IS NOT NULL '
                f'GROUP BY ALL) SELECT {group}, "Second", arg_max(value, n * 10000000000000 + latest) AS {_quote(name)} '
                f'FROM counted GROUP BY ALL').df()
            result = result.merge(mode, on=[*keys, 'Second'], how='left')
    finally:
        connection.close()
    return result.sort_values([*keys, 'Second'], kind='stable').reset_index(drop=True)


def carriers_to_columns(binned: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, dict[str, int]]:
    """One row per car and second with each carrier of each source in columns of its own; also the seconds of carriers
    beyond those kept, by source."""
    pieces: dict[str, pd.DataFrame] = {}
    identities: list[pd.DataFrame] = []
    dropped: dict[str, int] = {}
    # One row per car, log file and second (the key of the Pentaho job: File_Name + device + second).
    with_file = all('File_Name' in frame.columns for frame in binned.values() if frame is not None and not frame.empty)
    keys = ['Device_Name', *(['File_Name'] if with_file else []), 'Second']
    for source in SOURCE_PRIORITY:
        frame = binned.get(source)
        if frame is None or frame.empty:
            continue
        frame = frame.copy()
        frame['Carrier_Index_Id'] = pd.to_numeric(frame['Carrier_Index_Id'], errors='coerce')
        slots = CARRIER_SLOTS[technology(source)]
        beyond = ~frame['Carrier_Index_Id'].between(0, slots - 1)
        if beyond.any():
            dropped[source] = int(beyond.sum())
        frame = frame[~beyond]
        if frame.empty:
            continue
        test = [name for name in (*TEST_FIELDS, 'Latitude', 'Longitude') if name in frame.columns and name not in keys]
        ordered = frame.sort_values('Carrier_Index_Id', kind='stable')
        identities.append(ordered.groupby(keys, as_index=False)[test].first().assign(__source=SOURCE_PRIORITY.index(source)))
        values = [name for name in frame.columns if name not in {*keys, 'Carrier_Index_Id', 'Service', *TEST_FIELDS,
                                                                 'Latitude', 'Longitude'}]
        wide = frame.set_index([*keys, 'Carrier_Index_Id'])[values].unstack('Carrier_Index_Id')
        wide.columns = [f'{column_name(source, name)}_{int(carrier) + 1:02d}' for name, carrier in wide.columns]
        pieces[source] = wide
    if not pieces:
        return pd.DataFrame(columns=keys), dropped
    combined: pd.DataFrame | None = None
    for wide in pieces.values():
        if combined is None:
            combined = wide
            continue
        shared = [name for name in wide.columns if name in combined.columns]
        combined = combined.join(wide.drop(columns=shared), how='outer')
        for name in shared:
            # (A cell named by several sources: the first source of SOURCE_PRIORITY that has it.)
            combined[name] = combined[name].combine_first(wide[name].reindex(combined.index))
    identity = (pd.concat(identities, ignore_index=True).sort_values('__source', kind='stable')
                .groupby(keys, as_index=False).first().drop(columns='__source'))
    result = combined.reset_index().merge(identity, on=keys, how='left')
    carrier_columns = sorted([name for name in combined.columns], key=_carrier_order)
    return result[[*keys, *[name for name in identity.columns if name not in keys], *carrier_columns]], dropped


def _carrier_order(name: str) -> tuple[int, str, str]:
    base, _, slot = name.rpartition('_')
    return (0 if base.startswith(('LTE', 'PCI_LTE', 'DL_EARFCN', 'RSSI_LTE')) else 1, base, slot)


def _end_second(values: pd.Series) -> pd.Series:
    """The second of each time: those of SQL Server (2026-05-12 10:22:15.120 or a datetime) and those of the CDRs, day
    first (12.5.2026 10:22:15.480)."""
    if pd.api.types.is_datetime64_any_dtype(values):
        return values.dt.floor('s')
    text = values.astype('string').str.strip()
    iso = text.str.match(r'^\d{4}-').fillna(False).astype(bool)
    parsed = pd.Series(pd.NaT, index=values.index, dtype='datetime64[ns]')
    if iso.any():
        parsed[iso] = pd.to_datetime(text[iso], errors='coerce', format='mixed')
    if (~iso).any():
        parsed[~iso] = pd.to_datetime(text[~iso], errors='coerce', format='mixed', dayfirst=True)
    return parsed.dt.floor('s')


def _operator_key(values: pd.Series) -> pd.Series:
    return values.astype('string').str.strip().str.casefold()


def test_join_ids(sessions: pd.DataFrame, cdr_tests: pd.DataFrame) -> pd.DataFrame:
    """The JOIN_ID of each test of Smart Orchestrator: the CDR test of the same operator and log file that ends in the same
    second (or, when none does, one second apart). Columns: File_Name, Raw_Session_Id, Raw_Test_Id, Model, JOIN_ID."""
    columns = ['File_Name', 'Raw_Session_Id', 'Raw_Test_Id', 'Model', JOIN_COLUMN]
    if sessions is None or sessions.empty or cdr_tests is None or cdr_tests.empty:
        return pd.DataFrame(columns=columns)
    so = sessions.copy()
    so['__operator'] = _operator_key(so['Operator'])
    so['__file'] = so['File_Name'].astype('string').str.strip()
    so['__end'] = _end_second(so['End_Time'])
    cdr = cdr_tests.copy()
    cdr['__operator'] = _operator_key(cdr['Operator'])
    cdr['__file'] = cdr['File_Name'].astype('string').str.strip()
    cdr['__end'] = _end_second(cdr['Test_End_Time'])
    cdr = cdr[cdr[JOIN_COLUMN].notna() & cdr['__end'].notna()].drop_duplicates(['__operator', '__file', '__end'])
    keys = ['__operator', '__file', '__end']
    matched = so.merge(cdr[[*keys, JOIN_COLUMN]], on=keys, how='left')
    for offset in (pd.Timedelta(seconds=-1), pd.Timedelta(seconds=1)):
        missing = matched[JOIN_COLUMN].isna()
        if not missing.any():
            break
        shifted = cdr[[*keys, JOIN_COLUMN]].assign(__end=cdr['__end'] - offset)
        retry = matched.loc[missing, [*keys]].reset_index().merge(shifted, on=keys, how='left').set_index('index')
        matched.loc[retry.index, JOIN_COLUMN] = retry[JOIN_COLUMN]
    if 'Model' not in matched.columns:
        matched['Model'] = pd.NA
    result = matched[matched[JOIN_COLUMN].notna()][columns]
    return result.drop_duplicates(['File_Name', 'Raw_Session_Id', 'Raw_Test_Id']).reset_index(drop=True)


def _id_text(values: pd.Series) -> pd.Series:
    numbers = pd.to_numeric(values, errors='coerce')
    text = values.astype('string').str.strip()
    return text.where(numbers.isna(), numbers.astype('Int64').astype('string'))


def join_ids(wide: pd.DataFrame, test_ids: pd.DataFrame) -> pd.DataFrame:
    """The seconds of the tests of the CDRs, with their JOIN_ID and the columns of a dataset of Smart Orchestrator Logs."""
    if wide is None or wide.empty or test_ids is None or test_ids.empty:
        return pd.DataFrame(columns=list(BASE_COLUMNS))
    seconds = wide.copy()
    ids = test_ids.copy()
    for frame in (seconds, ids):
        frame['__file'] = frame['File_Name'].astype('string').str.strip()
        frame['__session'] = _id_text(frame['Raw_Session_Id'])
        frame['__test'] = _id_text(frame['Raw_Test_Id'])
    merged = seconds.merge(ids[['__file', '__session', '__test', 'Model', JOIN_COLUMN]],
                           on=['__file', '__session', '__test'], how='inner')
    service = merged['Service'].astype('string').str.casefold()
    result = pd.DataFrame({
        JOIN_COLUMN: merged[JOIN_COLUMN].astype('string'),
        'SO_Direction': service.map(lambda value: 'DL' if isinstance(value, str) and value.endswith(' dl')
                                    else 'UL' if isinstance(value, str) and value.endswith(' ul') else pd.NA),
        'SO_Time': pd.to_datetime(merged['Second']),
        'SO_Device': merged['Device_Name'].astype('string'),
        'SO_File_Name': merged['__file'],
        'SO_Latitude': pd.to_numeric(merged.get('Latitude'), errors='coerce'),
        'SO_Longitude': pd.to_numeric(merged.get('Longitude'), errors='coerce'),
        'SO_Session_Id': merged['__session'],
        'SO_Test_Id': merged['__test'],
        'SO_Model': merged['Model'].astype('string'),
    })
    carriers = [name for name in wide.columns if re.search(r'_\d\d$', name)]
    # (Every field of Smart Orchestrator starts with SO_, as those of TMA with TMA_ and of a CA Appendix with CA_.)
    result = pd.concat([result, merged[carriers].reset_index(drop=True).rename(columns=lambda name: f'{FIELD_PREFIX}{name}')],
                       axis=1)
    return result.sort_values(['SO_Device', 'SO_Time'], kind='stable').reset_index(drop=True)


@dataclass
class Enrichment:
    frame: pd.DataFrame
    summary: dict[str, Any]


def enrich(extraction: Extraction, cdr_tests: pd.DataFrame) -> Enrichment:
    """Steps 2-4 of the pipeline on what ``extract`` read: the seconds of the CDR tests with their JOIN_ID."""
    binned = {source: bin_seconds(frame) for source, frame in extraction.sources.items()}
    wide, dropped = carriers_to_columns(binned)
    test_ids = test_join_ids(extraction.sessions, cdr_tests)
    frame = join_ids(wide, test_ids)
    tests_so = int(len(extraction.sessions.drop_duplicates(['File_Name', 'Raw_Session_Id', 'Raw_Test_Id']))) \
        if not extraction.sessions.empty else 0
    summary = {
        'rows_read': dict(extraction.rows), 'seconds': int(len(wide)), 'seconds_kept': int(len(frame)),
        'so_tests': tests_so, 'tests_matched': int(len(test_ids)),
        'cdr_tests_enriched': int(frame[JOIN_COLUMN].nunique()) if not frame.empty else 0,
        'carriers_beyond_columns': dropped, 'columns': int(len(frame.columns)),
        'directions': {str(key): int(value) for key, value in frame['SO_Direction'].value_counts().items()} if not frame.empty else {},
        'built_at': datetime.now().isoformat(timespec='seconds'),
    }
    return Enrichment(frame, summary)
