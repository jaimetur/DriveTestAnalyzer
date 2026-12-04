"""Smart Orchestrator Logs: the datasets of the radio logs of Smart Orchestrator, one row per second of the CDR tests.

**Enrich with Smart Orchestrator** (Workspace → Datasets) makes one: the tests of the Data CDRs chosen are looked up in
the database of Smart Orchestrator of a connection (Application Config → Smart Orchestrator), and each second of them
(the KPIs of every LTE and NR carrier, ``pipeline``) is kept with the JOIN_ID of its test. It keeps only the fields of
Smart Orchestrator: the fields of the test (Campaign, Operator, Region…) are those of the CDR with the same JOIN_ID.

Its rows are in a Parquet file of the input folder of the workspace (its source, as a CA Appendix or Layer3 Logs), so
backups, transfers and copies of the workspace take it as any other dataset; it has no rows in SQLite.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import duckdb
import pandas as pd

from src.modules.cdr import cdr_store
from src.modules.cdr.column_names import resolve_column_name
from src.modules.smart_orchestrator import pipeline
from src.modules.smart_orchestrator.connector import ConnectionSettings, database_coverage


def coverage(settings: ConnectionSettings) -> dict[str, Any]:
    return database_coverage(settings)

# (Never 'smart_orchestrator_logs': that name of an input type became Layer3 Logs, see l3_dt_logs.LEGACY_KINDS.)
KIND = 'smart_orchestrator'
LABEL = 'Smart Orchestrator Logs'
SOURCE_SUFFIX = '.parquet'
# The fields of a CDR test the enrichment needs.
CDR_FIELDS = ('JOIN_ID', 'Operator', 'File_Name', 'Test_End_Time')
INTERRUPTED = 'Interrupted by a restart of the server: run Enrich with Smart Orchestrator again.'


def is_kind(kind: Any) -> bool:
    return str(kind or '').strip().casefold() == KIND


def is_field(name: Any) -> bool:
    """A field of the datasets of Smart Orchestrator Logs (not one of the CDR test it is joined to)."""
    return str(name or '').startswith(pipeline.FIELD_PREFIX)


def sql_text(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def dataset_summary(row: Any) -> dict[str, Any]:
    """What the Datasets card shows of a dataset of Smart Orchestrator Logs (``summary_json['so']``)."""
    try:
        summary = json.loads((row.get('summary_json') if isinstance(row, dict) else row['summary_json']) or '{}')
    except (TypeError, ValueError):
        summary = {}
    return summary.get('so') or {}


def source_columns(source: Any) -> list[str]:
    path = Path(str(source or ''))
    if path.suffix.casefold() != SOURCE_SUFFIX or not path.is_file():
        return []
    with duckdb.connect() as duck:
        return [row[0] for row in duck.execute(f'DESCRIBE SELECT * FROM read_parquet({sql_text(path)})').fetchall()]


def seconds_path(row: Any) -> Path | None:
    """The Parquet file of the seconds of a dataset: that of Smart Orchestrator Logs, or the seconds Smart Orchestrator
    Exports made for the Data CDRs whose log files they have (beside their ZIP, see exports)."""
    from src.modules.smart_orchestrator import exports

    stored = Path(str(row['stored_path'] or ''))
    if is_kind(row['dataset_kind']):
        return stored
    if exports.is_kind(row['dataset_kind']):
        return exports.seconds_path(stored)
    return None


def ready_sources(repository: Any, dataset_ids: Any = None) -> list[tuple[int, Path]]:
    """The Parquet files of the seconds of the ready datasets of a workspace (those given, else all): Smart Orchestrator
    Logs and Smart Orchestrator Exports with their seconds."""
    wanted = {int(value) for value in dataset_ids} if dataset_ids is not None else None
    sources = []
    for row in repository.list_datasets():
        if str(row['status'] or '') != 'ready':
            continue
        if wanted is not None and int(row['id']) not in wanted:
            continue
        path = seconds_path(row)
        if path is not None and path.is_file():
            sources.append((int(row['id']), path))
    return sources


def cdr_tests(repository: Any, dataset_ids: list[int]) -> pd.DataFrame:
    """The JOIN_ID, operator, log file and end time of every test of the Data CDRs given, read where their rows are (their
    columnar copy, or their table while it still holds them)."""
    root = cdr_store.store_root(repository.db_path)
    frames = []
    for dataset_id in dataset_ids:
        manifest = cdr_store.read_manifest(cdr_store.manifest_file(root, 'data', int(dataset_id))) or {}
        columns = [str(item[0]) for item in manifest.get('columns') or []]
        in_copy = bool(columns)
        if not in_copy:
            columns = list(repository.list_dataset_row_columns(int(dataset_id)))
        resolved = {field: resolve_column_name(columns, field) for field in CDR_FIELDS}
        missing = [field for field, column in resolved.items() if not column]
        if missing:
            raise ValueError(f'CDR {dataset_id} has no {", ".join(missing)}: only NetCheck Data CDRs can be enriched.')
        physical = list(resolved.values())
        frame = (cdr_store.read_cdr(repository.db_path, 'data', int(dataset_id), physical) if in_copy
                 else repository.load_dataset_rows(int(dataset_id), physical, {}))
        frames.append(frame.rename(columns={column: field for field, column in resolved.items()})[list(CDR_FIELDS)])
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=list(CDR_FIELDS))


def write_source(frame: pd.DataFrame, path: Path) -> None:
    """The rows of a dataset, as its Parquet source (written apart and then put in place)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.tmp')
    with duckdb.connect() as duck:
        duck.execute('SET threads TO 1')
        duck.register('rows', frame)
        duck.execute(f"COPY (SELECT * FROM rows) TO {sql_text(temporary)} (FORMAT PARQUET, COMPRESSION ZSTD, "
                     'ROW_GROUP_SIZE 16384)')
    temporary.replace(path)


def source_path(input_dir: Path, dataset_name: str) -> Path:
    stem = re.sub(r'[^0-9A-Za-z._ -]+', '_', dataset_name).strip() or 'Smart Orchestrator Logs'
    return Path(input_dir) / 'smart-orchestrator' / f'{stem}{SOURCE_SUFFIX}'


def run_enrichment(repository: Any, dataset_id: int, cdr_ids: list[int], settings: ConnectionSettings | None, *,
                   profile_name: str, username: str, should_stop: Callable[[], bool],
                   now: Callable[[], str] = lambda: datetime.now().astimezone().isoformat(timespec='seconds'),
                   extractor: Callable[..., pipeline.Extraction] | None = None, export: dict[str, Any] | None = None,
                   target: Path | None = None) -> dict[str, Any]:
    """Make the rows of a dataset of Smart Orchestrator Logs (already created, status queued): returns its summary.

    The rows are read from the database of the connection ``settings``, or, with ``export`` (its name and summary) and its
    ``extractor``, from Smart Orchestrator Exports uploaded (see exports). Raises ``pipeline.Stopped`` when the user stops
    it; any other error leaves it failed with its message.
    """
    from src.modules.smart_orchestrator import exports as so_exports

    where = f'the exports {export["name"]}' if export else 'Smart Orchestrator'
    started = now()
    # (Smart Orchestrator Exports keep their own seconds: the dataset stays of their kind, its seconds beside its ZIP.)
    kind = so_exports.KIND if target is not None else KIND
    repository.update_dataset_profile(dataset_id, dataset_kind=kind, status='processing', progress=2,
                                      processing_step='Reading the tests of the CDRs', processing_started_at=started,
                                      last_error=None)
    tests = cdr_tests(repository, cdr_ids)
    files = sorted({str(name).strip() for name in tests['File_Name'].dropna() if str(name).strip()})
    if not files:
        raise ValueError('The CDRs chosen have no log files (File_Name) to look up in Smart Orchestrator.')

    def progress(step: str, fraction: float) -> None:
        if should_stop():
            raise pipeline.Stopped()
        label = 'Reading the sessions' if step == 'sessions' else f'Reading {step.replace("_", " ")}' if step != 'done' else 'Read'
        repository.update_dataset_profile(dataset_id, progress=5 + int(fraction * 70),
                                          processing_step=f'{label} of {len(files):,} log files from {where}')

    extraction = (extractor or pipeline.extract)(settings, files, progress=progress, should_stop=should_stop)
    if should_stop():
        raise pipeline.Stopped()
    if not any(extraction.rows.values()) and export:
        raise ValueError(f'None of the {len(files):,} log files of the CDRs (such as {files[0]}) is in {where} (they have '
                         f'{so_exports.summary_text(export.get("summary") or {})}). Choose the exports of their campaign.')
    if not any(extraction.rows.values()):
        # Not one log file of the CDRs in the database: most likely that of another campaign.
        try:
            held = coverage(settings)
            found = f" (it has {held['text']}" + (f"; the user also reads {', '.join(held['databases'])}" if held['databases'] else '') + ')'
        except Exception:  # noqa: BLE001 - the explanation is only completed with it.
            found = ''
        raise ValueError(f'None of the {len(files):,} log files of the CDRs (such as {files[0]}) is in {settings.database}{found}. '
                         'Choose the database of their campaign in the connection (Application Config → Smart Orchestrator).')
    repository.update_dataset_profile(dataset_id, progress=80, processing_step='Binning to 1 s and joining the CDR tests')
    enrichment = pipeline.enrich(extraction, tests)
    if should_stop():
        raise pipeline.Stopped()
    dataset = repository.get_dataset(dataset_id)
    path = Path(target) if target is not None else Path(str(dataset['stored_path']))
    repository.update_dataset_profile(dataset_id, progress=92, processing_step='Writing the rows')
    write_source(enrichment.frame, path)
    summary = {**enrichment.summary, 'cdr_ids': [int(value) for value in cdr_ids], 'cdr_tests': int(tests['JOIN_ID'].nunique()),
               'log_files': len(files), 'connection': profile_name,
               'database': settings.database if settings is not None else (export or {}).get('name', ''), 'by': username}
    try:
        whole = json.loads(dataset['summary_json'] or '{}') if target is not None else {}
    except (TypeError, ValueError):
        whole = {}
    repository.update_dataset_profile(
        dataset_id, status='ready', progress=100, processing_step='Ready', processed_at=now(), dataset_kind=kind,
        row_count=int(len(enrichment.frame)), column_count=int(len(enrichment.frame.columns)),
        summary_json=json.dumps({**whole, 'so': summary}, default=str), last_error=None,
    )
    repository.replace_dataset_source_columns(dataset_id, list(enrichment.frame.columns))
    return summary
