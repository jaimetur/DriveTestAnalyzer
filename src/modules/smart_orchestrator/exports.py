"""Smart Orchestrator Exports: the exports of the database of Smart Orchestrator uploaded as a dataset, the source of an
Enrich with Smart Orchestrator when the tool cannot read the database itself.

They are the CSV files the SQL queries of the manual process write (the ``Merged`` folder of Smart Orchestrator): one per
radio source (``LTE_DL.csv``, ``LTE_UL.csv``, ``LTE_Radio.csv``, ``NR_DL.csv``, ``NR_UL.csv``, ``NR_Radio.csv``) and
``Sessions.csv``, uploaded together in a ZIP. On upload each one becomes a Parquet file of the dataset (in a folder beside
its ZIP), so an Enrich reads only the rows of the log files of its CDRs, quickly; the summary keeps the log files, days,
operators and rows of each source. The ZIP stays as the source of the dataset: Reprocess reads it again.
"""
from __future__ import annotations

import json
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

import duckdb
import pandas as pd

from src.modules.smart_orchestrator import pipeline

KIND = 'smart_orchestrator_exports'
LABEL = 'Smart Orchestrator Exports'
SESSIONS = 'Sessions'
# The files of an export, by their name without extension (case and folders do not matter).
FILES = (*pipeline.SOURCE_NAMES, SESSIONS)
# The names the manual process gives the columns of the sessions, as the queries of the tool name them.
SESSION_RENAMES = {'RawSessionId': 'Raw_Session_Id', 'TestId': 'Raw_Test_Id', 'StartTime': 'Start_Time', 'EndTime': 'End_Time'}
FOLDER_SUFFIX = '.exports'
# The columns every source and the sessions must have.
REQUIRED = {'File_Name', 'Device_Name', 'Time'}


def is_kind(kind: Any) -> bool:
    return str(kind or '') == KIND


SECONDS = 'Seconds'


def seconds_path(source: Path) -> Path:
    """The seconds (every SO_ field of each second of the CDR tests) the exports made, in their folder."""
    return folder_of(source) / f'{SECONDS}.parquet'


def folder_of(source: Path) -> Path:
    """The folder of the Parquet files of an export, beside its ZIP."""
    source = Path(source)
    return source.with_name(f'{source.stem}{FOLDER_SUFFIX}')


def _sql_text(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """The files of an export in a ZIP, by name (the first of each name, in any folder)."""
    wanted = {name.casefold(): name for name in FILES}
    found: dict[str, zipfile.ZipInfo] = {}
    for info in archive.infolist():
        if info.is_dir():
            continue
        path = Path(info.filename)
        if path.suffix.casefold() != '.csv' or '__MACOSX' in path.parts or path.name.startswith('._'):
            continue
        name = wanted.get(path.stem.casefold())
        if name and name not in found:
            found[name] = info
    return found


def process_delivery(repository: Any, dataset_id: int, source: Path, *, progress: Callable[[int], None] | None = None,
                     should_stop: Callable[[], bool] = lambda: False, normalization_version: int | None = None) -> dict[str, Any]:
    """Check an uploaded export (a ZIP of the CSV files of Smart Orchestrator) and keep each file as Parquet: its summary."""
    started = time.monotonic()
    report = progress or (lambda _value: None)
    source = Path(source)
    if not zipfile.is_zipfile(source):
        raise ValueError('Smart Orchestrator Exports are a ZIP with the CSV files of its queries (LTE_DL.csv … NR_Radio.csv '
                         'and Sessions.csv).')
    target = folder_of(source)
    work = target.with_name(f'.{target.name}.tmp')
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    summary: dict[str, Any] = {'files': {}, 'rows': {}}
    try:
        with zipfile.ZipFile(source) as archive:
            members = _members(archive)
            if SESSIONS not in members or not any(name in members for name in pipeline.SOURCE_NAMES):
                raise ValueError('These are not Smart Orchestrator Exports: the ZIP must have Sessions.csv and the CSV files of '
                                 'its radio sources (LTE_DL.csv, LTE_UL.csv, LTE_Radio.csv, NR_DL.csv, NR_UL.csv, NR_Radio.csv).')
            for index, name in enumerate(FILES):
                if should_stop():
                    raise pipeline.Stopped()
                info = members.get(name)
                if info is None:
                    continue
                report(5 + int(85 * index / len(FILES)))
                csv_path = work / f'{name}.csv'
                with archive.open(info) as reader, csv_path.open('wb') as writer:
                    shutil.copyfileobj(reader, writer, 16 * 1024 * 1024)
                with duckdb.connect(config={'memory_limit': '2GB', 'threads': 2}) as duck:
                    relation = f'read_csv({_sql_text(csv_path)}, all_varchar = true, header = true)'
                    header = [row[0] for row in duck.execute(f'DESCRIBE SELECT * FROM {relation}').fetchall()]
                    renamed = [SESSION_RENAMES.get(column, column) if name == SESSIONS else column for column in header]
                    missing = REQUIRED - set(renamed)
                    if missing:
                        raise ValueError(f'{info.filename} has no {", ".join(sorted(missing))} column: it is not an export of '
                                         'Smart Orchestrator.')
                    columns = ', '.join(f'"{old}" AS "{new}"' for old, new in zip(header, renamed))
                    duck.execute(f'COPY (SELECT {columns} FROM {relation}) TO {_sql_text(work / f"{name}.parquet")} '
                                 '(FORMAT parquet, COMPRESSION zstd)')
                    summary['rows'][name] = int(duck.execute(
                        f'SELECT COUNT(*) FROM read_parquet({_sql_text(work / f"{name}.parquet")})').fetchone()[0])
                csv_path.unlink(missing_ok=True)
                summary['files'][name] = info.filename
        with duckdb.connect() as duck:
            sessions = _sql_text(work / f'{SESSIONS}.parquet')
            first, last, files, operators = duck.execute(
                f'SELECT min(try_cast("Time" AS TIMESTAMP)), max(try_cast("Time" AS TIMESTAMP)), count(DISTINCT "File_Name"), '
                f'list(DISTINCT "Operator" ORDER BY "Operator") FROM read_parquet({sessions})').fetchone()
        summary.update(first=str(first or '')[:10], last=str(last or '')[:10], log_files=int(files or 0),
                       operators=[value for value in operators or [] if value], sources=sorted(
                           name for name in summary['files'] if name != SESSIONS),
                       seconds_taken=round(time.monotonic() - started, 1))
        shutil.rmtree(target, ignore_errors=True)
        work.replace(target)
        from src.modules.core.repository import local_now_iso

        profile = {
            'status': 'ready', 'progress': 100, 'processing_step': 'Completed', 'dataset_kind': KIND,
            'row_count': int(sum(summary['rows'].values())), 'column_count': 0, 'default_metric': '',
            'default_aggregation': 'all', 'available_metrics_json': '[]', 'available_aggregations_json': '[]',
            'filter_options_json': '{}', 'summary_json': json.dumps({'so_exports': summary}, ensure_ascii=False),
            'kpis_json': '{}', 'processed_at': local_now_iso(), 'last_error': None,
        }
        if normalization_version is not None:
            profile['normalization_version'] = int(normalization_version)
        repository.update_dataset_profile(int(dataset_id), **profile)
        report(100)
        return summary
    finally:
        shutil.rmtree(work, ignore_errors=True)


def dataset_summary(row: Any) -> dict[str, Any]:
    try:
        summary = json.loads((row.get('summary_json') if isinstance(row, dict) else row['summary_json']) or '{}')
    except (TypeError, ValueError):
        summary = {}
    return summary.get('so_exports') or {}


def summary_text(summary: dict[str, Any]) -> str:
    """Its log files and days, as the connection of an enrichment."""
    if not summary or not summary.get('log_files'):
        return 'no log files'
    days = summary.get('first') or ''
    if summary.get('last') and summary.get('last') != days:
        days = f'{days} – {summary["last"]}'
    return f'{int(summary["log_files"]):,} log files of {days}'


def extractor(folder: Path) -> Callable[..., pipeline.Extraction]:
    """What an Enrich with Smart Orchestrator reads from an export instead of the database: the rows of the log files of its
    CDRs (pipeline.extract reads the same from the database)."""
    folder = Path(folder)

    def read(_settings: Any, files: list[str], *, progress: Callable[[str, float], None] = lambda *_: None,
             should_stop: Callable[[], bool] = lambda: False) -> pipeline.Extraction:
        extraction = pipeline.Extraction()
        names = sorted({str(name).strip() for name in files if str(name).strip()})
        steps = [*pipeline.SOURCE_NAMES, SESSIONS]
        with duckdb.connect(config={'memory_limit': '4GB'}) as duck:
            duck.register('wanted', pd.DataFrame({'File_Name': names}, dtype='string'))
            for index, name in enumerate(steps):
                if should_stop():
                    raise pipeline.Stopped()
                progress(name.lower() if name == SESSIONS else name, index / len(steps))
                path = folder / f'{name}.parquet'
                if not path.is_file():
                    frame = pd.DataFrame()
                else:
                    frame = duck.execute(f'SELECT * FROM read_parquet({_sql_text(path)}) '
                                         'WHERE "File_Name" IN (SELECT "File_Name" FROM wanted)').df()
                if name == SESSIONS:
                    extraction.sessions = frame
                else:
                    extraction.sources[name] = frame
                extraction.rows[name if name != SESSIONS else 'sessions'] = int(len(frame))
        progress('done', 1.0)
        # (The sessions count as rows read only with radio rows: alone they give no seconds.)
        if not any(extraction.rows.get(name) for name in pipeline.SOURCE_NAMES):
            extraction.rows = {key: 0 for key in extraction.rows}
        return extraction

    return read


def log_files(folder: Path) -> set[str]:
    """The log files of the sessions of an export."""
    path = Path(folder) / f'{SESSIONS}.parquet'
    if not path.is_file():
        return set()
    with duckdb.connect() as duck:
        return {str(row[0]).strip() for row in duck.execute(
            f'SELECT DISTINCT "File_Name" FROM read_parquet({_sql_text(path)}) WHERE "File_Name" IS NOT NULL').fetchall()}


def matching_cdrs(repository: Any, folder: Path, cdrs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Data CDRs whose tests are in an export: those with log files (File_Name) among its sessions, with how many of
    their log files it has. The campaign and NR Mode come from the CDRs themselves, not from the name of the ZIP."""
    from src.modules.cdr import cdr_store
    from src.modules.cdr.column_names import resolve_column_name

    held = log_files(folder)
    if not held:
        return []
    root = cdr_store.store_root(repository.db_path)
    matches = []
    for cdr in cdrs:
        dataset_id = int(cdr['id'])
        manifest = cdr_store.read_manifest(cdr_store.manifest_file(root, 'data', dataset_id)) or {}
        columns = [str(item[0]) for item in manifest.get('columns') or []]
        in_copy = bool(columns)
        if not in_copy:
            columns = list(repository.list_dataset_row_columns(dataset_id))
        column = resolve_column_name(columns, 'File_Name')
        if not column:
            continue
        frame = (cdr_store.read_cdr(repository.db_path, 'data', dataset_id, [column]) if in_copy
                 else repository.load_dataset_rows(dataset_id, [column], {}))
        files = {str(value).strip() for value in frame[column].dropna() if str(value).strip()}
        shared = files & held
        if shared:
            matches.append({'id': dataset_id, 'file_name': str(cdr.get('file_name') or ''), 'log_files': len(shared),
                            'cdr_log_files': len(files)})
    return sorted(matches, key=lambda match: (-match['log_files'], match['id']))


def record_matches(repository: Any, dataset_id: int, matches: list[dict[str, Any]], enrichment_id: int | None) -> None:
    """Keep, in the summary of an export, the CDRs found in it and the Smart Orchestrator Logs made for them."""
    row = repository.get_dataset(int(dataset_id))
    if not row:
        return
    try:
        whole = json.loads(row['summary_json'] or '{}')
    except (TypeError, ValueError):
        whole = {}
    summary = whole.setdefault('so_exports', {})
    summary['cdrs'] = matches
    summary['enrichment_id'] = enrichment_id
    repository.update_dataset_profile(int(dataset_id), summary_json=json.dumps(whole, ensure_ascii=False))


def forget_datasets(repository: Any, input_dir: Path) -> None:
    """Remove the Parquet folders of the exports whose ZIP is no longer a dataset (they are beside it, in the input folder)."""
    folder = Path(input_dir)
    if not folder.is_dir():
        return
    with repository.connection() as connection:
        alive = {folder_of(Path(str(row[0]))).resolve() for row in connection.execute('SELECT stored_path FROM datasets')}
    for path in folder.glob(f'*{FOLDER_SUFFIX}'):
        if path.is_dir() and path.resolve() not in alive:
            shutil.rmtree(path, ignore_errors=True)

