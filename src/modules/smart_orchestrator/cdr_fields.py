"""The Smart Orchestrator fields of the Data CDR tests: each second of a test (Smart Orchestrator Logs) summed up per test.

A dataset of Smart Orchestrator Logs has one row per second of the tests of the Data CDRs; PPT Designer charts it at that
resolution (the Smart Orchestrator Logs source). Each test of the Data CDRs also takes, in its columnar copy, the summary
of its seconds as fields of the same names: the mean of every measure (RSRP, SINR, throughput… of each carrier), the most
frequent value of every identity (cell, PCI, channel, car, model…), the first second (``SO_Time``) and the seconds it has
(``SO_Seconds``), so the Data source has them per test, as those of TMA Logs (``TMA_``) and the CA Appendix (``CA_``).

A test in several datasets takes the newest one. They are written in the background when a dataset of Smart Orchestrator
Logs is made or deleted, and at a quiet moment for a CDR processed again (see queue_fill).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

import duckdb

from src.modules.smart_orchestrator import logs

PREFIX = 'SO_'
JOIN_COLUMN = 'JOIN_ID'
KEY_COLUMN = '__join_key'
SECONDS_FIELD = 'SO_Seconds'
TIME_FIELD = 'SO_Time'
FILLS_TABLE = 'smart_orchestrator_fills'
TABLE_TITLES = {FILLS_TABLE: 'Smart Orchestrator Fills'}
STORE_FOLDER = '.so-store'
FIELDS_VERSION = 1
_NUMERIC = {'DOUBLE', 'FLOAT', 'REAL', 'BIGINT', 'INTEGER', 'DECIMAL', 'HUGEINT', 'SMALLINT', 'TINYINT', 'UBIGINT',
            'UINTEGER', 'USMALLINT', 'UTINYINT'}


def quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def store_root(database_path: Any) -> Path:
    return Path(database_path).parent / STORE_FOLDER


def ready_datasets(repository: Any) -> list[dict[str, Any]]:
    """The ready datasets of Smart Orchestrator Logs with rows, newest first, with their source."""
    datasets = []
    rows = {int(row['id']): row for row in repository.list_datasets()}
    for dataset_id, path in logs.ready_sources(repository):
        row = rows[dataset_id]
        if int(row['row_count'] or 0):
            datasets.append({'id': dataset_id, 'path': path, 'revision': str(row['processed_at'] or '')})
    return sorted(datasets, key=lambda item: item['id'], reverse=True)


def fields_version(datasets: list[dict[str, Any]]) -> str:
    payload = json.dumps([FIELDS_VERSION, [(item['id'], item['revision']) for item in datasets]])
    return hashlib.sha1(payload.encode('utf-8')).hexdigest()[:16]


def _columns(datasets: list[dict[str, Any]]) -> dict[str, bool]:
    """Every field of the datasets (numeric or not), with the SO_ prefix."""
    found: dict[str, bool] = {}
    with duckdb.connect() as duck:
        for item in datasets:
            for row in duck.execute(f'DESCRIBE SELECT * FROM read_parquet({logs.sql_text(item["path"])})').fetchall():
                name, kind = str(row[0]), str(row[1]).split('(')[0]
                if name == JOIN_COLUMN:
                    continue
                name = name if name.startswith(PREFIX) else f'{PREFIX}{name}'
                found[name] = found.get(name, True) and kind in _NUMERIC
    return found


def aggregates_path(database_path: Any, version: str) -> Path:
    return store_root(database_path) / f'tests-{version}.parquet'


def build_aggregates(repository: Any, datasets: list[dict[str, Any]], version: str) -> tuple[Path, list[str], list[str]]:
    """The summary of the seconds of each test (once per version of the datasets): its path, fields and numeric fields."""
    columns = _columns(datasets)
    fields = [SECONDS_FIELD, *[name for name in columns if name != SECONDS_FIELD]]
    numeric = [SECONDS_FIELD, *[name for name, is_number in columns.items() if is_number and name != TIME_FIELD]]
    path = aggregates_path(repository.db_path, version)
    if path.is_file():
        return path, fields, numeric
    path.parent.mkdir(parents=True, exist_ok=True)
    for old in path.parent.glob('tests-*.parquet'):
        old.unlink(missing_ok=True)
    branches = []
    for item in datasets:
        with duckdb.connect() as duck:
            present = {str(row[0]) for row in duck.execute(f'DESCRIBE SELECT * FROM read_parquet({logs.sql_text(item["path"])})').fetchall()}
        projection = ', '.join(
            f'{quote(physical)} AS {quote(name)}' if physical in present else f'NULL AS {quote(name)}'
            for name in columns for physical in [name if name in present else name.removeprefix(PREFIX)])
        # (The copies of the CDRs compare their keys in lower case, see cdr_store.change_copy_columns.)
        branches.append(f'SELECT lower(trim(CAST({quote(JOIN_COLUMN)} AS VARCHAR))) AS {quote(KEY_COLUMN)}, {item["id"]} AS "__so_dataset", '
                        f'{projection} FROM read_parquet({logs.sql_text(item["path"])})')
    summary = [f'count(*) AS {quote(SECONDS_FIELD)}']
    for name, is_number in columns.items():
        if name == TIME_FIELD:
            summary.append(f'min({quote(name)}) AS {quote(name)}')
        elif is_number:
            summary.append(f'avg({quote(name)}) AS {quote(name)}')
        else:
            summary.append(f'mode({quote(name)}) AS {quote(name)}')
    temporary = path.with_name(f'.{path.name}.tmp')
    spill = path.parent / '.duckdb-spill'
    spill.mkdir(parents=True, exist_ok=True)
    keys = ' UNION ALL '.join(
        f'SELECT DISTINCT lower(trim(CAST({quote(JOIN_COLUMN)} AS VARCHAR))) AS k, {item["id"]} AS d '
        f'FROM read_parquet({logs.sql_text(item["path"])})' for item in datasets)
    try:
        with duckdb.connect(config={'memory_limit': '3GB', 'preserve_insertion_order': False,
                                    'temp_directory': str(spill), 'threads': 2}) as duck:
            # The dataset each test takes its seconds from (the newest that has it), then its seconds summed up.
            duck.execute(f'CREATE TEMP TABLE newest AS SELECT k, max(d) AS d FROM ({keys}) GROUP BY k')
            duck.execute(
                f'COPY (WITH seconds AS ({" UNION ALL BY NAME ".join(branches)}) '
                f'SELECT s.{quote(KEY_COLUMN)}, {", ".join(summary)} FROM seconds s JOIN newest n '
                f'ON n.k = s.{quote(KEY_COLUMN)} AND n.d = s."__so_dataset" WHERE s.{quote(KEY_COLUMN)} IS NOT NULL '
                f'GROUP BY s.{quote(KEY_COLUMN)}) TO {logs.sql_text(temporary)} (FORMAT parquet, COMPRESSION zstd)')
    finally:
        shutil.rmtree(spill, ignore_errors=True)
    temporary.replace(path)
    return path, fields, numeric


# -- the fields of the CDRs ------------------------------------------------------------------------------------------

def ensure_table(repository: Any) -> None:
    from src.modules.core.repository import schema_in_place

    schema = (f'CREATE TABLE IF NOT EXISTS {FILLS_TABLE} (dataset_id INTEGER PRIMARY KEY, version TEXT NOT NULL, '
              'cdr_revision TEXT NOT NULL, tests INTEGER NOT NULL DEFAULT 0, matched INTEGER NOT NULL DEFAULT 0, '
              'filled_at TEXT NOT NULL)')
    with repository.connection() as connection:
        if not schema_in_place(connection, schema):
            connection.execute(schema)


def _ready_cdrs(repository: Any) -> dict[int, dict[str, Any]]:
    return {int(row['id']): {'revision': str(row['processed_at'] or ''), 'file_name': str(row['file_name'] or '')}
            for row in repository.list_datasets()
            if str(row['dataset_kind'] or '').casefold() == 'data' and str(row['status'] or '').casefold() == 'ready'}


def stale_datasets(repository: Any) -> list[int]:
    """The ready Data CDRs (copied) whose Smart Orchestrator fields are not those of the current datasets, newest first."""
    from src.modules.cdr import cdr_store

    ensure_table(repository)
    ready = _ready_cdrs(repository)
    if not ready:
        return []
    datasets = ready_datasets(repository)
    version = fields_version(datasets)
    copied = cdr_store.shadow_ids(repository.db_path)
    with repository.connection() as connection:
        fills = {int(row['dataset_id']): row for row in connection.execute(f'SELECT * FROM {FILLS_TABLE}').fetchall()}
    stale = []
    for dataset_id, cdr in ready.items():
        if dataset_id not in copied:
            continue
        fill = fills.get(dataset_id)
        if fill is None and not datasets:
            continue
        if (fill is None or fill['version'] != version or fill['cdr_revision'] != cdr['revision']
                or cdr_store.enrichment_in_copy_only(repository.db_path, 'data', dataset_id, 'so', PREFIX)):
            stale.append(dataset_id)
    return sorted(stale, reverse=True)


def _record_fill(repository: Any, dataset_id: int, version: str, revision: str, tests: int, matched: int) -> None:
    from src.modules.core.repository import local_now_iso

    with repository.connection() as connection:
        connection.execute(
            f'INSERT INTO {FILLS_TABLE} (dataset_id, version, cdr_revision, tests, matched, filled_at) VALUES (?, ?, ?, ?, ?, ?) '
            'ON CONFLICT(dataset_id) DO UPDATE SET version = excluded.version, cdr_revision = excluded.cdr_revision, '
            'tests = excluded.tests, matched = excluded.matched, filled_at = excluded.filled_at',
            (int(dataset_id), version, revision, int(tests), int(matched), local_now_iso()))


def fill_dataset(repository: Any, dataset_id: int, should_stop: Callable[[], bool] = lambda: False) -> int:
    """Write the Smart Orchestrator fields of the tests of a Data CDR in its side file (beside its columnar copy); a CDR without any test in the
    datasets keeps no SO_ column. Returns the tests with fields, or -1 to write it later."""
    from src.modules.cdr import cdr_store
    from src.modules.cdr.cdr_store import KEYS_TOKEN
    from src.modules.cdr.column_names import resolve_column_name

    ensure_table(repository)
    dataset_id = int(dataset_id)
    cdr = _ready_cdrs(repository).get(dataset_id)
    if cdr is None or dataset_id not in cdr_store.shadow_ids(repository.db_path):
        return -1
    datasets = ready_datasets(repository)
    version = fields_version(datasets)
    columns = repository.list_dataset_row_columns(dataset_id)
    existing = [column for column in columns if str(column).startswith(PREFIX)]
    join_id = resolve_column_name(columns, JOIN_COLUMN)
    tests = matched = 0
    if datasets and join_id:
        path, fields, numeric = build_aggregates(repository, datasets, version)
        keys = cdr_store.read_cdr(repository.db_path, 'data', dataset_id, [join_id])[join_id].dropna().astype(str).str.strip().str.lower()
        tests = int(keys.nunique())
        with duckdb.connect() as duck:
            duck.register('keys', keys.to_frame('k').drop_duplicates())
            matched = int(duck.execute(f'SELECT count(*) FROM read_parquet({logs.sql_text(path)}) a JOIN keys ON '
                                       f'a.{quote(KEY_COLUMN)} = keys.k').fetchone()[0])
    if should_stop():
        return -1
    if not matched:
        if existing and not cdr_store.write_enrichment(repository, dataset_id, 'so', existing, None, should_stop=should_stop):
            return -1
    else:
        selected = ', '.join([quote(KEY_COLUMN)] + [
            f'TRY_CAST({quote(name)} AS DOUBLE) AS {quote(name)}' if name in numeric else f'CAST({quote(name)} AS VARCHAR) AS {quote(name)}'
            for name in fields])
        sql = f'SELECT {selected} FROM read_parquet({logs.sql_text(path)}) WHERE {quote(KEY_COLUMN)} IN {KEYS_TOKEN}'
        # (In the side file of the CDR, never rewriting its copy: see cdr_store side files.)
        if not cdr_store.write_enrichment(repository, dataset_id, 'so', existing, (sql, join_id, KEY_COLUMN, fields),
                                          numeric, should_stop):
            return -1
    _record_fill(repository, dataset_id, version, cdr['revision'], tests, matched)
    return matched


def matched_summary(repository: Any) -> dict[str, Any]:
    """The Data CDRs with Smart Orchestrator fields: how many of their tests have them."""
    ensure_table(repository)
    ready = _ready_cdrs(repository)
    with repository.connection() as connection:
        rows = connection.execute(f'SELECT dataset_id, tests, matched FROM {FILLS_TABLE}').fetchall()
    cdrs = [{'dataset_id': int(row['dataset_id']), 'file_name': ready[int(row['dataset_id'])]['file_name'],
             'tests': int(row['tests']), 'matched': int(row['matched'])} for row in rows if int(row['dataset_id']) in ready]
    return {'cdrs': [item for item in cdrs if item['matched']], 'tests': sum(item['tests'] for item in cdrs),
            'matched': sum(item['matched'] for item in cdrs)}


def forget_datasets(repository: Any) -> None:
    """The rows of deleted CDRs leave the fills; the summaries of datasets no longer current are removed when rebuilt."""
    ensure_table(repository)
    with repository.connection() as connection:
        alive = {int(row[0]) for row in connection.execute('SELECT id FROM datasets')}
        for row in connection.execute(f'SELECT dataset_id FROM {FILLS_TABLE}').fetchall():
            if int(row[0]) not in alive:
                connection.execute(f'DELETE FROM {FILLS_TABLE} WHERE dataset_id = ?', (int(row[0]),))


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
    """Queue the writing of the Smart Orchestrator fields of the Data CDRs whose fields are not those of the current
    datasets (once per workspace, one CDR per job)."""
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
            stale = [item for item in stale_datasets(repository) if (key, item) not in _failed]
            with _jobs_guard:
                _jobs[key]['total'] = max(_jobs[key]['total'], _jobs[key]['done'] + len(stale))
            if stale:
                dataset_id = stale[0]
                name = _ready_cdrs(repository).get(dataset_id, {}).get('file_name', '')
                with _jobs_guard:
                    _jobs[key]['name'] = name
                try:
                    matched = (FILL or fill_dataset)(repository, dataset_id, should_stop)
                    if matched < 0:
                        return
                    if hasattr(repository, 'try_add_log'):
                        repository.try_add_log('system', 'smart_orchestrator_fields_filled', json.dumps(
                            {'dataset_id': dataset_id, 'file': name, 'tests_with_so_fields': matched}, ensure_ascii=False))
                except Exception as exc:  # noqa: BLE001 - a CDR that cannot be written keeps its fields until restart.
                    _failed.add((key, dataset_id))
                    if hasattr(repository, 'try_add_log'):
                        repository.try_add_log('system', 'smart_orchestrator_fields_fill_failed', json.dumps(
                            {'dataset_id': dataset_id, 'file': name, 'error': str(exc)}, ensure_ascii=False))
                with _jobs_guard:
                    _jobs[key]['done'] += 1
                follow = any((key, item) not in _failed for item in stale_datasets(repository))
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
    """The writing of the Smart Orchestrator fields in the Data CDRs, as a background task card."""
    with _jobs_guard:
        job = dict(_jobs.get(_key(database_path)) or {})
    if not job:
        return []
    detail = ((f"{job['done']} of {job['total']} CDRs written; waiting for the work before the next" if job['total']
               else 'Waiting for the work before it') if job['status'] == 'queued' else
              f"{job['name']} (CDR {job['done'] + 1} of {job['total']})" if job['total'] else 'Finding the CDRs to write')
    return [{
        'id': 'smart-orchestrator-fill', 'label': 'Smart Orchestrator fields of the CDRs', 'detail': detail,
        'status': job['status'], 'progress': round(100 * job['done'] / job['total']) if job['total'] else None,
        'queued_at': job['queued_at'], 'started_at': job['started_at'], 'completed_at': None,
    }]
