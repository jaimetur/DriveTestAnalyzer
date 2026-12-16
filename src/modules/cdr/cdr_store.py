"""Columnar copy of the CDR rows: the Parquet files of each CDR, read with DuckDB, their only store.

Every ready CDR (Data, Voice or Speech) of a workspace is copied in the background to ``.cdr-store/<kind>/<dataset
id>/part-*.parquet`` beside the workspace database, with its SQLite row id, its dataset id and its NR Mode, and copied
again when its rows change: triggers on its table count every insert, update and delete, so no writer has to tell.
Once copied, its table is emptied (its columns and indexes kept), and so are the combined tables once the copies hold
their CDRs: the SQL of the application that reads them is given their rows from the copies (see Repository's
coordinated connection). ``.cdr-store/catalog.duckdb`` holds one view per CDR type (``cdr_data``, ``cdr_voice``,
``cdr_speech``) over the CDRs the combined tables include, for tools such as Tableau.

The rows of a copy never go back to a table. A CDR is changed where its rows are (change_cdr): in its copy, only the
columns that change rewritten with DuckDB (change_copy_columns, seconds per CDR; replace_copy_rows for the same rows given
again with some columns changed, as a mapping gives them), or in its table with SQL while the table still holds them
(hold). SQL whose result depends only on which values the rows hold reads each distinct row of an emptied combined table
once (distinct_rows). Putting every row of a CDR back in SQLite to change it there and copying it again took minutes
per CDR and kept the workspace locked, hours for a whole workspace: SQL cannot write an emptied table (Repository's
coordinated connection refuses it), and a change no copy function covers gets one here, never a round trip through
SQLite. See "Changing CDRs whose rows are in their columnar copy" in AGENTS.md.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Callable
from uuid import uuid4

import numpy as np
import pandas as pd

from src.modules.core.file_locks import FileLock, held_elsewhere, shared_hold
from src.modules.core import workspace_store

STORE_FOLDER = '.cdr-store'
STORE_VERSION = 5
CDR_KINDS = ('data', 'voice', 'speech')
VERSIONS_TABLE = 'cdr_store_versions'
# The CDRs whose table is kept empty (its columns and indexes only) while their copy holds their rows.
SHADOWS_TABLE = 'cdr_store_shadows'
# The combined tables kept empty the same way, and the CDR row each of their rows is.
COMBINED_SHADOWS_TABLE = 'cdr_store_combined_shadows'
COMBINED_ROWS_TABLE = 'cdr_store_combined_rows'
TABLE_TITLES = {VERSIONS_TABLE: 'CDR Store Versions', SHADOWS_TABLE: 'CDR Store Shadows',
                COMBINED_SHADOWS_TABLE: 'CDR Store Combined Shadows', COMBINED_ROWS_TABLE: 'CDR Store Combined Rows'}
CATALOG_FILE = 'catalog.duckdb'
CATALOG_STATE_FILE = 'catalog.json'
# The same views for PostgreSQL with pg_duckdb (the Tableau server keeps them as materialized views): their SELECT, with
# {root} for the folder of the copies as the server sees it.
POSTGRES_VIEWS_FILE = 'postgres-views.json'
# The columns the copy adds to the columns of the CDR.
ROWID, DATASET_ID, NR_MODE = '__rowid', '__dataset_id', '__nr_mode'
# A column with text and numbers keeps its text, and its integers and reals in companion columns, so it is read back
# with the Python type of each value.
INT_PREFIX, REAL_PREFIX = '__int__', '__real__'
READ_BATCH_ROWS = 50_000
# The copy of a CDR waits while the disk would keep less than this free after it (its files take from 130 to 490
# bytes per row, written batch after batch without holding the CDR in memory).
FREE_SPACE_MARGIN = 1024 ** 3
BYTES_PER_ROW_ESTIMATE = 600
SYNC_PRIORITY = (9, 1)
STORE_IDLE_SECONDS = 2 * 60
# The application copies the CDRs by itself (the tests copy them when they need it).
AUTOMATIC = True
# The subquery of the keys of one part of a copy, in the SQL of the keyed values of change_copy_columns.
KEYS_TOKEN = '/*KEYS*/'


def quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def store_root(database_path: Any) -> Path:
    """The folder of the columnar copy of a workspace, beside its database."""
    return Path(str(database_path)).resolve().parent / STORE_FOLDER


def cdr_folder(root: Path, kind: str, dataset_id: int) -> Path:
    """The folder of the copy of a CDR: one Parquet file per batch of its rows."""
    return root / kind / str(int(dataset_id))


def cdr_parts(root: Path, kind: str, dataset_id: int) -> str:
    """The files of the copy of a CDR, as DuckDB reads them."""
    return str(cdr_folder(root, kind, dataset_id) / '*.parquet')


def _sql_text(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def manifest_file(root: Path, kind: str, dataset_id: int) -> Path:
    return root / kind / f'{int(dataset_id)}.json'


def read_raw_manifest(path: Path) -> dict[str, Any] | None:
    """The manifest of a copy as its files hold it, without the fields of its side files (what writes the copy reads)."""
    try:
        manifest = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return manifest if isinstance(manifest, dict) and manifest.get('version') == STORE_VERSION else None


def read_manifest(path: Path) -> dict[str, Any] | None:
    """The manifest of a copy with the fields of its side files among its columns (see side files below): every reader
    sees them as columns of the CDR; ``side`` says the file of each."""
    manifest = read_raw_manifest(path)
    if manifest is None:
        return None
    side = side_columns_of(path.with_name(f'{path.stem}{SIDE_SUFFIX}'))
    if not side:
        return manifest
    # (A field of a side file takes the place of a column of the same name the copy still holds from before.)
    columns = [item for item in manifest.get('columns') or [] if item[0] not in side]
    return {**manifest, 'columns': [*columns, *([name, column_type] for name, (column_type, _file) in side.items())],
            'side': {name: file for name, (_type, file) in side.items()}}


# ---------------------------------------------------------------------------------------------------------------------
# Side files: the fields other sources add to the tests of a CDR (TMA Logs, Smart Orchestrator, CA Appendix: see
# enrichment_fields) are kept beside its copy, one Parquet file per source (``<id>.enrich/<source>.parquet``: the row id
# and the CDR of each row, and its fields), never in the files of the copy. Writing them never rewrites the copy nor
# changes its revision; readers see them as columns of the CDR (read_manifest), joined by row id (copy_relation).
SIDE_SUFFIX = '.enrich'
SIDE_INDEX = 'index.json'


def side_folder(root: Path, kind: str, dataset_id: int) -> Path:
    return root / kind / f'{int(dataset_id)}{SIDE_SUFFIX}'


def side_columns_of(folder: Path) -> dict[str, tuple[str, str]]:
    """The fields of the side files in ``folder``: name → (type, file)."""
    try:
        index = json.loads((folder / SIDE_INDEX).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    found: dict[str, tuple[str, str]] = {}
    for source, entry in (index.items() if isinstance(index, dict) else ()):
        file = folder / f'{source}.parquet'
        if not isinstance(entry, dict) or not file.is_file():
            continue
        for name, column_type in entry.get('columns') or []:
            found[str(name)] = (str(column_type), str(file))
    return found


# The side file of the Auto-calculated Fields of a CDR (see write_side_fields): a change of a field rewrites only it,
# never the parts of the copy, which hold hundreds of other columns.
AUTO_FIELDS_SOURCE = 'auto-fields'


def side_fields(database_path: Any, kind: str, dataset_id: int, source: str) -> list[str]:
    """The fields ``source`` keeps in the side file of a CDR."""
    folder = side_folder(store_root(database_path), kind, dataset_id)
    try:
        index = json.loads((folder / SIDE_INDEX).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [str(item[0]) for item in (index.get(source) or {}).get('columns') or []]


def copy_columns(database_path: Any, kind: str, dataset_id: int) -> list[str]:
    """The columns the files of the copy of a CDR hold (without the fields of its side files)."""
    manifest = read_raw_manifest(manifest_file(store_root(database_path), kind, dataset_id)) or {}
    return [str(item[0]) for item in manifest.get('columns') or []]


def side_stamp(root: Path, kind: str, dataset_id: int) -> str:
    """What the side files of a CDR are now (for what keeps values read from it)."""
    index = side_folder(root, kind, dataset_id) / SIDE_INDEX
    try:
        return str(index.stat().st_mtime_ns)
    except OSError:
        return ''


def copy_relation(root: Path, kind: str, dataset_id: int, manifest: dict[str, Any] | None, columns: Any = None,
                  alias: str = '') -> str:
    """The rows of the copy of a CDR as DuckDB reads them, with the fields of its side files among ``columns`` (all of
    them when None) joined by row id: ``read_parquet(...)`` alone when none is wanted, as before."""
    parts = f'read_parquet({_sql_text(cdr_parts(root, kind, dataset_id))})'
    side = (manifest or {}).get('side') or {}
    wanted = [name for name in side if columns is None or name in set(columns)]
    if not wanted:
        return f'{parts}{f" {alias}" if alias else ""}'
    files: dict[str, list[str]] = {}
    for name in wanted:
        files.setdefault(side[name], []).append(name)
    joins, selected = [], []
    for index, (file, names) in enumerate(files.items()):
        joins.append(f' LEFT JOIN read_parquet({_sql_text(file)}) s{index} ON s{index}.{quote(ROWID)} = p.{quote(ROWID)}')
        selected += [f's{index}.{quote(name)}' for name in names]
    # (A column of the copy with the name of a field of a side file, from before the side files, is left out.)
    stored = {str(item[0]) for item in (read_raw_manifest(manifest_file(root, kind, dataset_id)) or {}).get('columns') or []}
    shadowed = [quote(name) for name in side if name in stored]
    everything = f'p.* EXCLUDE ({", ".join(shadowed)})' if shadowed else 'p.*'
    return f'(SELECT {everything}, {", ".join(selected)} FROM {parts} p{"".join(joins)}){f" {alias}" if alias else ""}'


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    temporary.write_text(json.dumps(payload, sort_keys=True, ensure_ascii=False), encoding='utf-8')
    os.replace(temporary, path)


# ---------------------------------------------------------------------------------------------------------------------
# The changes of the rows of a CDR: a counter per CDR that the triggers of its table raise.

def ensure_versions_table(connection: sqlite3.Connection) -> None:
    connection.execute(f'CREATE TABLE IF NOT EXISTS {VERSIONS_TABLE} '
                       '(dataset_id INTEGER PRIMARY KEY, version INTEGER NOT NULL DEFAULT 0)')


def ensure_change_triggers(connection: sqlite3.Connection, dataset_id: int) -> None:
    """Count every insert, update and delete of the rows of a CDR (a recreated table loses its triggers: the copy
    adds them again, and the new processing date of the CDR already tells its rows changed)."""
    dataset_id = int(dataset_id)
    table = quote(f'dataset_rows_{dataset_id}')
    connection.execute(f'INSERT OR IGNORE INTO {VERSIONS_TABLE} (dataset_id, version) VALUES (?, 0)', (dataset_id,))
    for event in ('INSERT', 'UPDATE', 'DELETE'):
        connection.execute(
            f'CREATE TRIGGER IF NOT EXISTS {quote(f"cdr_store_{dataset_id}_{event.lower()}")} AFTER {event} ON {table} '
            f'BEGIN UPDATE {VERSIONS_TABLE} SET version = version + 1 WHERE dataset_id = {dataset_id}; END')


def ensure_shadows_table(connection: sqlite3.Connection) -> None:
    connection.execute(f'CREATE TABLE IF NOT EXISTS {SHADOWS_TABLE} (dataset_id INTEGER PRIMARY KEY, emptied_at TEXT)')


def shadows(connection: sqlite3.Connection) -> set[int]:
    """The CDRs whose table is empty, their copy holding their rows."""
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (SHADOWS_TABLE,)).fetchone():
        return set()
    return {int(row[0]) for row in connection.execute(f'SELECT dataset_id FROM {SHADOWS_TABLE}')}


def forget_shadow(connection: sqlite3.Connection, dataset_id: int) -> None:
    """The table of a CDR holds its rows again (written again, or removed with the CDR); once committed, ``filled``
    tells this process."""
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (SHADOWS_TABLE,)).fetchone():
        connection.execute(f'DELETE FROM {SHADOWS_TABLE} WHERE dataset_id = ?', (int(dataset_id),))


def _as_it_is(connection: Any) -> None:
    """The store reads and writes the tables of the CDRs as they are (see Repository's coordinated connection)."""
    if hasattr(connection, 'write_cdr_tables'):
        connection.write_cdr_tables()


def filled(database_path: Any, dataset_id: int) -> None:
    """The table of a CDR holds its rows again, committed (see forget_shadow)."""
    _set_shadow(database_path, dataset_id, False)


# The emptied tables of each workspace, as this process knows them: a table joins them before it is emptied and
# leaves them once its rows are back, so the SQL that reads it is always given its rows (see provide_rows). They belong
# to the database file they were read from: a database put in its place (by a restore or an import) is read again.
_shadow_sets: dict[str, tuple[Any, set[int]]] = {}
_shadow_guard = Lock()


def _database_file(database_path: Any) -> Any:
    try:
        found = os.stat(database_path)
    except OSError:
        return None
    return found.st_dev, found.st_ino


def _known_set(sets: dict[str, tuple[Any, set[Any]]], database_path: Any, read: Callable[[sqlite3.Connection], set[Any]],
               connection: Any = None) -> set[Any]:
    """The set ``read`` gives of a workspace database, read once for each database file (callers hold no guard); through
    ``connection`` when given (a connection of the workspace in PostgreSQL asking it while it holds locks of its tables:
    another connection would wait for it)."""
    key, file = _workspace_key(database_path), _database_file(database_path)
    with _shadow_guard:
        known = sets.get(key)
    if known is None or known[0] != file:
        try:
            if connection is not None:
                found = read(connection)
            else:
                with closing(workspace_store.connect(f'file:{Path(str(database_path)).resolve()}?mode=ro', uri=True, timeout=30)) as reader, reader:
                    found = read(reader)
        except sqlite3.Error:
            found = set()
        with _shadow_guard:
            known = sets.get(key)
            if known is None or known[0] != file:
                known = sets[key] = (file, set(found))
    return known[1]


def shadow_ids(database_path: Any, connection: Any = None) -> frozenset[int]:
    found = _known_set(_shadow_sets, database_path, shadows, connection)
    with _shadow_guard:
        return frozenset(found)


def _set_shadow(database_path: Any, dataset_id: int, empty: bool) -> None:
    found = _known_set(_shadow_sets, database_path, shadows)
    with _shadow_guard:
        (found.add if empty else found.discard)(int(dataset_id))


def forget_shadow_sets(database_path: Any = None) -> None:
    """Read the emptied tables of a workspace (of every one, without one) from its database again."""
    with _shadow_guard:
        for sets in (_shadow_sets, _combined_shadow_sets):
            if database_path is None:
                sets.clear()
            else:
                sets.pop(_workspace_key(database_path), None)


def _on_postgresql(connection: Any) -> bool:
    return getattr(connection, 'dialect', '') == 'postgresql'


# The types of PostgreSQL of the numbers a copy holds (see _column_types).
_PG_NUMBER_TYPES = {'BIGINT': 'BIGINT', 'DOUBLE': 'DOUBLE PRECISION', 'DOUBLE:I': 'DOUBLE PRECISION'}


def _value_kind(values: Any) -> str:
    """The type of the copy the values of a column would have: BIGINT, DOUBLE or VARCHAR (any text)."""
    seen_integer = seen_real = False
    for value in values:
        if value is None or (isinstance(value, (float, np.floating)) and value != value):
            continue
        if isinstance(value, (bool, np.bool_)):
            return 'VARCHAR'
        if isinstance(value, (int, np.integer)):
            seen_integer = True
        elif isinstance(value, (float, np.floating)):
            seen_real = True
        else:
            return 'VARCHAR'
    return 'DOUBLE' if seen_real else 'BIGINT' if seen_integer else 'VARCHAR'


def _typed_as_held(connection: Any, selected: list[tuple[str, str]], kinds: dict[str, str]) -> list[tuple[str, str]]:
    """On PostgreSQL, a column declared as text, or with no type (SQLite adds them so, and keeps each value with its
    own type), takes the type of the numbers its rows hold (``kinds``: the types of the copy), as SQLite reads them."""
    if not _on_postgresql(connection):
        return selected
    return [(column, _PG_NUMBER_TYPES[kinds[column]] if declared.strip().upper() in ('', 'TEXT') and kinds.get(column) in _PG_NUMBER_TYPES
             else declared) for column, declared in selected]


def _create_temp_rows(connection: Any, name: str, selected: list[tuple[str, str]], with_rowid: bool = True) -> None:
    """The TEMP table ``name`` with ``selected`` (columns and their declared types); on PostgreSQL with its row ids in a
    column ``rowid`` (SQLite keeps them as the rowid of the table)."""
    columns = ", ".join(f"{quote(column)} {column_type}".strip() for column, column_type in selected)
    if _on_postgresql(connection) and with_rowid:
        columns = '"rowid" BIGINT' + (', ' + columns if columns else '')
    connection.execute(f'CREATE TEMP TABLE {quote(name)} ({columns})')


def _insert_temp_rows(connection: Any, name: str, columns: list[str], rows: Any, with_rowid: bool = True) -> None:
    """Rows into the TEMP table ``name`` (each starting with its row id when ``with_rowid``)."""
    names = (['rowid'] if with_rowid else []) + list(columns)
    if _on_postgresql(connection):
        connection.copy_rows(f'pg_temp.{quote(name)}', names, rows)
        return
    connection.executemany(f'INSERT INTO temp.{quote(name)} ({", ".join("rowid" if column == "rowid" and with_rowid else quote(column) for column in names)}) '
                           f'VALUES ({", ".join("?" for _ in names)})', rows)


def provide_rows(connection: sqlite3.Connection, dataset_id: int, columns: Any, name: str, first: int | None = None,
                 in_part: tuple[Any, Any] | None = None) -> None:
    """Give the SQL of ``connection`` the rows of a CDR whose table is empty: the TEMP table ``name`` with ``columns`` (the
    first column without any), with their declared types, the row ids and the indexes on those columns, from the copy of
    the CDR (the SQL then reads it in place of the empty table, see Repository's coordinated connection); with ``first``,
    its first rows only (in row id order). With ``in_part`` (some of those columns, and some of those rows by row id),
    every row has the values of those columns, and only those rows the others."""
    dataset_id = int(dataset_id)
    table = f'dataset_rows_{dataset_id}'
    declared = [(str(row[1]), str(row[2] or '')) for row in connection.execute(f'PRAGMA main.table_info({quote(table)})')]
    names = {column.casefold(): column for column, _type in declared}
    wanted = {names[str(column).casefold()] for column in columns if str(column).casefold() in names}
    if not wanted and declared:
        wanted = {declared[0][0]}
    database = next((str(row[2]) for row in connection.execute('PRAGMA database_list') if row[1] == 'main'), '')
    kind = str(connection.execute('SELECT dataset_kind FROM main.dataset_profiles WHERE dataset_id = ?',
                                  (dataset_id,)).fetchone()[0]).casefold()
    selected = [(column, column_type) for column, column_type in declared if column in wanted]
    if _on_postgresql(connection):
        manifest = read_manifest(manifest_file(store_root(database), kind, dataset_id)) or {'columns': []}
        selected = _typed_as_held(connection, selected, {str(column): str(column_type) for column, column_type in manifest['columns']})
    _create_temp_rows(connection, name, selected)

    def insert(names: list[str], rowids: Any = None, left_out: Any = None) -> None:
        values, _length = _raw(database, kind, dataset_id, [ROWID, *names], rowids=rowids, first=None if rowids else first)
        rows = zip(*(_python_values(values[column]).tolist() for column in [ROWID, *names]))
        if left_out:
            rows = (row for row in rows if row[0] not in left_out)
        _insert_temp_rows(connection, name, names, rows)

    every = [column for column, _type in selected]
    if in_part is None:
        insert(every)
    else:
        part = {names[str(column).casefold()] for column in in_part[0] if str(column).casefold() in names}
        full = {int(rowid) for rowid in in_part[1]}
        insert([column for column in every if column in part], left_out=full)
        if full:
            insert(every, rowids=sorted(full))
    _copy_indexes(connection, table, name, every)


# ---------------------------------------------------------------------------------------------------------------------
# The combined tables of a workspace whose copies are the only store: empty, each of their rows a row of a CDR.

def ensure_combined_tables(connection: sqlite3.Connection) -> None:
    connection.execute(f'CREATE TABLE IF NOT EXISTS {COMBINED_SHADOWS_TABLE} (kind TEXT PRIMARY KEY, emptied_at TEXT)')
    connection.execute(f'CREATE TABLE IF NOT EXISTS {COMBINED_ROWS_TABLE} (kind TEXT NOT NULL, row_id INTEGER NOT NULL, '
                       'dataset_id INTEGER NOT NULL, source_row_id INTEGER NOT NULL, PRIMARY KEY (kind, row_id))')
    connection.execute(f'CREATE INDEX IF NOT EXISTS idx_{COMBINED_ROWS_TABLE}_dataset ON {COMBINED_ROWS_TABLE} (kind, dataset_id)')


def combined_shadows(connection: sqlite3.Connection) -> set[str]:
    """The CDR types whose combined table is empty, the copies of its CDRs holding its rows."""
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                              (COMBINED_SHADOWS_TABLE,)).fetchone():
        return set()
    return {str(row[0]) for row in connection.execute(f'SELECT kind FROM {COMBINED_SHADOWS_TABLE}')}


_combined_shadow_sets: dict[str, tuple[Any, set[str]]] = {}
# The CDRs the SQL being run reads of the combined tables, when its caller knows them (see combined_scope).
_combined_scope: ContextVar[frozenset[int] | None] = ContextVar('cdr_store_combined_scope', default=None)


# The rows (row ids) the SQL being run reads of a combined table, when its caller knows them (see combined_rows).
_combined_rows: ContextVar[frozenset[int] | None] = ContextVar('cdr_store_combined_rows', default=None)


@contextmanager
def combined_rows(row_ids: Any):
    """Run SQL that reads these rows only of the combined tables (its WHERE keeps their row ids): an emptied combined
    table is given them alone."""
    token = _combined_rows.set(frozenset(int(item) for item in row_ids))
    try:
        yield
    finally:
        _combined_rows.reset(token)


@contextmanager
def combined_scope(dataset_ids: Any):
    """Run SQL that reads the rows of these CDRs only from the combined tables (its WHERE keeps their dataset ids): an
    emptied combined table is given their rows alone, with their row ids and order."""
    token = _combined_scope.set(frozenset(int(item) for item in dataset_ids))
    try:
        yield
    finally:
        _combined_scope.reset(token)


# The SQL being run gives the same result on each distinct row of the columns it reads (see distinct_rows).
_combined_distinct: ContextVar[bool] = ContextVar('cdr_store_combined_distinct', default=False)


@contextmanager
def distinct_rows():
    """Run SQL whose result depends only on which rows the combined tables hold, not on how many nor on their row ids
    (SELECT DISTINCT, MIN, MAX, json_group_array(DISTINCT ...), GROUP BY without counts): an emptied combined table is
    given each distinct row of the columns it reads, grouped by DuckDB on the copy of each CDR, instead of every row."""
    token = _combined_distinct.set(True)
    try:
        yield
    finally:
        _combined_distinct.reset(token)


def combined_shadow_kinds(database_path: Any, connection: Any = None) -> frozenset[str]:
    found = _known_set(_combined_shadow_sets, database_path, combined_shadows, connection)
    with _shadow_guard:
        return frozenset(found)


def _set_combined_shadow(database_path: Any, kind: str, empty: bool) -> None:
    found = _known_set(_combined_shadow_sets, database_path, combined_shadows)
    with _shadow_guard:
        (found.add if empty else found.discard)(str(kind))


def empty_combined_table(repository: Any, kind: str) -> bool:
    """Empty the combined table of a CDR type once the copy of each of its CDRs holds the CDR as it is: it keeps its
    columns and indexes (how SQLite reads it), and the CDR row each of its rows is, in CDR Store Combined Rows; returns
    whether it was emptied."""
    kind = str(kind).casefold()
    table = f'reporting_rows_{kind}'
    with closing(workspace_store.connect(repository.db_path, timeout=30)) as connection, connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
            return False
        if kind in combined_shadows(connection):
            return False
        cdrs = {int(row[0]) for row in connection.execute(f'SELECT DISTINCT dataset_id FROM {quote(table)}')}
    if not cdrs <= fresh_copies(repository.db_path, cdrs):
        return False
    _set_combined_shadow(repository.db_path, kind, True)
    try:
        with repository.connection() as connection:
            _as_it_is(connection)
            connection.execute('BEGIN IMMEDIATE')
            ensure_combined_tables(connection)
            connection.execute(f'DELETE FROM {COMBINED_ROWS_TABLE} WHERE kind = ?', (kind,))
            connection.execute(f'INSERT INTO {COMBINED_ROWS_TABLE} (kind, row_id, dataset_id, source_row_id) '
                               f'SELECT ?, rowid, dataset_id, source_row_id FROM {quote(table)}', (kind,))
            connection.execute(f'DELETE FROM {quote(table)}')
            connection.execute(f'INSERT OR REPLACE INTO {COMBINED_SHADOWS_TABLE} (kind, emptied_at) VALUES (?, ?)',
                               (kind, datetime.now(timezone.utc).isoformat(timespec='seconds')))
    except BaseException:
        _set_combined_shadow(repository.db_path, kind, False)
        raise
    return True


def provide_combined_rows(connection: sqlite3.Connection, kind: str, columns: Any, name: str) -> None:
    """Give the SQL of ``connection`` the rows of an empty combined table: the TEMP table ``name`` with ``columns`` (the
    first column without any), their declared types, the row ids and the indexes on those columns, each row read from the
    copy of its CDR as the combined table copied it (the last column of the CDR with the identity of the combined
    column; the dataset id, the row id in the CDR and the NR Mode of the CDR unless the CDR has an NR Mode column), or
    under distinct_rows each distinct row once."""
    table = f'reporting_rows_{kind}'
    declared = [(str(row[1]), str(row[2] or '')) for row in connection.execute(f'PRAGMA main.table_info({quote(table)})')]
    names = {column.casefold(): column for column, _type in declared}
    wanted = {names[str(column).casefold()] for column in columns if str(column).casefold() in names}
    if not wanted and declared:
        wanted = {declared[0][0]}
    selected = [(column, column_type) for column, column_type in declared if column in wanted]
    database = next((str(row[2]) for row in connection.execute('PRAGMA database_list') if row[1] == 'main'), '')
    scope, rows = _combined_scope.get(), _combined_rows.get()
    if _combined_distinct.get() and rows is None and 'source_row_id' not in wanted:
        _provide_distinct_combined_rows(connection, kind, selected, database, scope, name)
        return
    mapped = connection.execute(
        f'SELECT row_id, dataset_id, source_row_id FROM main.{COMBINED_ROWS_TABLE} WHERE kind = ?'
        + (f' AND dataset_id IN ({", ".join("?" for _ in scope)})' if scope is not None else '')
        + (' AND row_id IN (SELECT CAST(value AS INTEGER) FROM json_each(?))' if rows is not None else '') + ' ORDER BY row_id',
        (kind, *(sorted(scope) if scope is not None else ()), *([json.dumps(sorted(rows))] if rows is not None else ()))).fetchall()
    length = len(mapped)
    values = {column: np.full(length, None, dtype=object) for column, _type in selected}
    by_dataset: dict[int, list[int]] = {}
    for position, row in enumerate(mapped):
        by_dataset.setdefault(int(row[1]), []).append(position)
    root = store_root(database)
    # A CDR whose copy is not up to date yet (just processed) gives the rows of its table.
    fresh = fresh_copies(database, list(by_dataset))
    for dataset_id, positions in by_dataset.items():
        source_rows = [int(mapped[position][2]) for position in positions]
        physical, read, nr_mode = _combined_sources(connection, kind, dataset_id, selected, dataset_id in fresh, root)
        if not read:
            found = {}
        elif dataset_id in fresh:
            found = rows_by_rowid(database, kind, dataset_id, read, source_rows)
        else:
            found = {}
            for start in range(0, len(source_rows), 500):
                chunk = source_rows[start:start + 500]
                found.update({int(row[0]): tuple(row[1:]) for row in connection.execute(
                    f'SELECT rowid{"".join(", " + quote(column) for column in read)} FROM main.{quote(f"dataset_rows_{dataset_id}")} '
                    f'WHERE rowid IN ({", ".join("?" for _ in chunk)})', chunk)})
        at = {column: index for index, column in enumerate(read)}
        for column, source in physical.items():
            if source == 'dataset':
                values[column][positions] = dataset_id
            elif source == 'source':
                values[column][positions] = source_rows
            elif source == 'nr_mode':
                values[column][positions] = nr_mode
            elif isinstance(source, tuple):
                index = at[source[1]]
                values[column][positions] = [found[row][index] if row in found else None for row in source_rows]
    selected = _typed_as_held(connection, selected, {column: _value_kind(values[column]) for column, _type in selected})
    _create_temp_rows(connection, name, selected)
    _insert_temp_rows(connection, name, [column for column, _type in selected],
                      zip([int(row[0]) for row in mapped], *(values[column].tolist() for column, _type in selected)))
    _copy_indexes(connection, table, name, [column for column, _type in selected])


def _combined_sources(connection: sqlite3.Connection, kind: str, dataset_id: int, selected: list[tuple[str, str]],
                      fresh: bool, root: Path) -> tuple[dict[str, Any], list[str], str | None]:
    """Where each combined column of the rows of a CDR comes from (see provide_combined_rows): the CDR columns to read
    (from its copy when ``fresh``, else from its table) and the NR Mode of the CDR."""
    from src.modules.cdr.column_names import column_identity
    from src.modules.cdr.nr_mode import dataset_nr_mode

    if fresh:
        manifest = read_manifest(manifest_file(root, kind, dataset_id)) or {'columns': []}
        cdr_columns_in_order = [column for column, _type in manifest['columns']]
    else:
        cdr_columns_in_order = [str(row[1]) for row in connection.execute(
            f'PRAGMA main.table_info({quote(f"dataset_rows_{dataset_id}")})')]
    lookup = {column_identity(column): column for column in cdr_columns_in_order}
    profile = connection.execute('SELECT d.file_name, p.nr_mode FROM main.datasets d LEFT JOIN main.dataset_profiles p '
                                 'ON p.dataset_id = d.id WHERE d.id = ?', (dataset_id,)).fetchone()
    nr_mode = dataset_nr_mode(kind, profile[1], profile[0]) if profile else None
    physical = {}
    for column, _type in selected:
        identity = column_identity(column)
        physical[column] = ('dataset' if column == 'dataset_id' else 'source' if column == 'source_row_id'
                            else ('cdr', lookup[identity]) if identity in lookup
                            else 'nr_mode' if identity == column_identity('NR_Mode') else None)
    read = sorted({item[1] for item in physical.values() if isinstance(item, tuple)})
    return physical, read, nr_mode


def _provide_distinct_combined_rows(connection: sqlite3.Connection, kind: str, selected: list[tuple[str, str]],
                                    database: str, scope: frozenset[int] | None, name: str) -> None:
    """provide_combined_rows under distinct_rows: the distinct rows of the CDR columns read, grouped by DuckDB on the
    copy of each CDR (its rows in the combined table only), each with the combined columns it gives, in the order they
    first come in the combined table (so values ORDER BY ranks alike keep their order); no row ids."""
    import duckdb

    table = f'reporting_rows_{kind}'
    # The CDRs in the order of their rows in the combined table.
    counts = {int(row[0]): int(row[1]) for row in connection.execute(
        f'SELECT dataset_id, COUNT(*), MIN(row_id) FROM main.{COMBINED_ROWS_TABLE} WHERE kind = ?'
        + (f' AND dataset_id IN ({", ".join("?" for _ in scope)})' if scope is not None else '') + ' GROUP BY dataset_id ORDER BY 3',
        (kind, *(sorted(scope) if scope is not None else ()))).fetchall()}
    root = store_root(database)
    # A CDR whose copy is not up to date yet (just processed) gives the rows of its table.
    fresh = fresh_copies(database, list(counts))
    output: list[tuple[Any, ...]] = []
    duck = duckdb.connect()
    try:
        for dataset_id, count in counts.items():
            physical, read, nr_mode = _combined_sources(connection, kind, dataset_id, selected, dataset_id in fresh, root)
            source_rows = None
            manifest = read_manifest(manifest_file(root, kind, dataset_id)) if dataset_id in fresh else None
            if manifest is None or int(count) != int(manifest.get('rows') or 0):
                # Only some rows of the CDR are in the combined table.
                source_rows = [int(row[0]) for row in connection.execute(
                    f'SELECT source_row_id FROM main.{COMBINED_ROWS_TABLE} WHERE kind = ? AND dataset_id = ?', (kind, dataset_id))]
            if manifest is not None:
                types = {**dict(manifest['columns']), ROWID: 'BIGINT'}
                where = ''
                if source_rows is not None:
                    duck.register('combined_source_rows', pd.DataFrame({'rowid': pd.Series(source_rows, dtype='int64')}))
                    where = f' WHERE {quote(ROWID)} IN (SELECT rowid FROM combined_source_rows)'
                grouped = ', '.join(quote(part) for part in stored_parts(read, types)) or '1'
                raw = duck.execute(f'SELECT {grouped}, MIN({quote(ROWID)}) AS first_row FROM '
                                   f'{copy_relation(root, kind, dataset_id, manifest, read)}'
                                   f'{where} GROUP BY {grouped} ORDER BY first_row').df()
                if source_rows is not None:
                    duck.unregister('combined_source_rows')
                combos = (list(zip(*(_python_values(part) for part in copy_values(raw, read, types).values()))) if read
                          else [()] * min(len(raw), 1))
            else:
                combos = []
                for start in range(0, len(source_rows), 500):
                    chunk = source_rows[start:start + 500]
                    grouped = ', '.join(quote(column) for column in read) or '1'
                    combos += [tuple(row)[:-1] for row in connection.execute(
                        f'SELECT {grouped}, MIN(rowid) AS first_row FROM main.{quote(f"dataset_rows_{dataset_id}")} '
                        f'WHERE rowid IN ({", ".join("?" for _ in chunk)}) GROUP BY {grouped} ORDER BY first_row', chunk)]
                combos = combos if read else [()] * min(len(combos), 1)
            at = {column: index for index, column in enumerate(read)}
            sources = [physical[column] for column, _type in selected]
            output += [tuple(dataset_id if source == 'dataset' else nr_mode if source == 'nr_mode'
                             else combo[at[source[1]]] if isinstance(source, tuple) else None for source in sources)
                       for combo in combos]
    finally:
        duck.close()
    selected = _typed_as_held(connection, selected, {column: _value_kind(row[index] for row in output)
                                                     for index, (column, _type) in enumerate(selected)})
    _create_temp_rows(connection, name, selected, with_rowid=False)
    _insert_temp_rows(connection, name, [column for column, _type in selected], output, with_rowid=False)
    _copy_indexes(connection, table, name, [column for column, _type in selected])


def map_cdr_rows(connection: sqlite3.Connection, kind: str, dataset_id: int, source_rows: list[int]) -> int:
    """Put the rows of a CDR in an emptied combined table, after its other rows, with the row ids SQLite would give
    them (one more than the last row id, in the order of the rows of the CDR)."""
    connection.execute(f'DELETE FROM {COMBINED_ROWS_TABLE} WHERE kind = ? AND dataset_id = ?', (kind, int(dataset_id)))
    last = int(connection.execute(f'SELECT MAX(row_id) FROM {COMBINED_ROWS_TABLE} WHERE kind = ?', (kind,)).fetchone()[0] or 0)
    connection.executemany(f'INSERT INTO {COMBINED_ROWS_TABLE} (kind, row_id, dataset_id, source_row_id) VALUES (?, ?, ?, ?)',
                           [(kind, last + position, int(dataset_id), int(row)) for position, row in enumerate(source_rows, start=1)])
    return len(source_rows)


# How many rows of a CDR one transaction puts in (or takes out of) an emptied combined table: a CDR of a million rows in
# one transaction held the write lock of its workspace for minutes, and every user waited (2026-12-01).
MAPPING_BATCH = 50_000


def _in_batches(connection: sqlite3.Connection, write: Callable[[], int]) -> int:
    """Run ``write`` (one batch, returning how many rows it changed) in transactions of its own until a batch changes
    fewer than MAPPING_BATCH rows; the write lock of the workspace is released between them."""
    if connection.in_transaction:
        connection.commit()
    total = 0
    while True:
        connection.execute('BEGIN IMMEDIATE')
        try:
            changed = write()
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        total += changed
        if changed < MAPPING_BATCH:
            return total


def map_cdr_rows_in_batches(connection: sqlite3.Connection, kind: str, dataset_id: int, source_rows: list[int]) -> int:
    """map_cdr_rows a batch of rows at a time, each batch in a transaction of its own (see MAPPING_BATCH), so that the
    other writers of the workspace (and so its users) wait for a batch, never for the whole CDR. Until it ends, the
    combined table holds some rows of the CDR, which its readers read as such (see provide_combined_rows)."""
    unmap_cdr_rows_in_batches(connection, kind, [dataset_id])
    rows = [int(row) for row in source_rows]
    position = 0

    def write() -> int:
        nonlocal position
        batch = rows[position:position + MAPPING_BATCH]
        last = int(connection.execute(f'SELECT MAX(row_id) FROM {COMBINED_ROWS_TABLE} WHERE kind = ?', (kind,)).fetchone()[0] or 0)
        connection.executemany(f'INSERT INTO {COMBINED_ROWS_TABLE} (kind, row_id, dataset_id, source_row_id) VALUES (?, ?, ?, ?)',
                               [(kind, last + offset, int(dataset_id), row) for offset, row in enumerate(batch, start=1)])
        position += len(batch)
        # (A full last batch is followed by an empty one.)
        return len(batch)

    return _in_batches(connection, write)


def unmap_cdr_rows_in_batches(connection: sqlite3.Connection, kind: str, dataset_ids: Any) -> int:
    """unmap_cdr_rows a batch of rows at a time, each batch in a transaction of its own (see MAPPING_BATCH)."""
    ids = [int(item) for item in dataset_ids or ()]
    if not ids:
        return 0
    if getattr(connection, 'dialect', '') == 'postgresql':
        # (PostgreSQL lets readers go on while it writes: one statement, by the index of the CDR, instead of batches
        # that each look for their rows again, 0.2 s instead of 5 s for a 370,000-row CDR.)
        if connection.in_transaction:
            connection.commit()
        with connection:
            return unmap_cdr_rows(connection, kind, ids)
    marks = ', '.join('?' for _ in ids)
    return _in_batches(connection, lambda: connection.execute(
        f'DELETE FROM {COMBINED_ROWS_TABLE} WHERE rowid IN (SELECT rowid FROM {COMBINED_ROWS_TABLE} '
        f'WHERE kind = ? AND dataset_id IN ({marks}) LIMIT {MAPPING_BATCH})', (kind, *ids)).rowcount)


def unmap_cdr_rows(connection: sqlite3.Connection, kind: str, dataset_ids: Any = None, *, orphans: bool = False) -> int:
    """Take the rows of CDRs (or of the CDRs that are gone, ``orphans``) out of an emptied combined table."""
    if orphans:
        # (The CDRs the table holds, read from its index, instead of a look at every row for each one.)
        held = {int(row[0]) for row in connection.execute(f'SELECT DISTINCT dataset_id FROM {COMBINED_ROWS_TABLE} WHERE kind = ?', (kind,))}
        gone = sorted(held - {int(row[0]) for row in connection.execute('SELECT id FROM datasets')})
        return unmap_cdr_rows(connection, kind, gone) if gone else 0
    ids = [int(item) for item in dataset_ids or ()]
    if not ids:
        return 0
    return connection.execute(f'DELETE FROM {COMBINED_ROWS_TABLE} WHERE kind = ? AND dataset_id IN ({", ".join("?" for _ in ids)})',
                              (kind, *ids)).rowcount


def mapped_cdrs(connection: sqlite3.Connection, kind: str) -> set[int]:
    """The CDRs whose rows an emptied combined table holds."""
    return {int(row[0]) for row in connection.execute(f'SELECT DISTINCT dataset_id FROM {COMBINED_ROWS_TABLE} WHERE kind = ?', (kind,))}


def cdr_rowids(connection: sqlite3.Connection, kind: str, dataset_id: int) -> list[int]:
    """The row ids of a CDR in their order: from its table, or from its copy when the table is empty."""
    dataset_id = int(dataset_id)
    if dataset_id in shadows(connection):
        database = next((str(row[2]) for row in connection.execute('PRAGMA database_list') if row[1] == 'main'), '')
        return [int(rowid) for rowid in cdr_columns(database, kind, dataset_id, [ROWID])[ROWID]]
    return [int(row[0]) for row in connection.execute(f'SELECT rowid FROM main.{quote(f"dataset_rows_{dataset_id}")} ORDER BY rowid')]


def combined_reference(kind: str) -> re.Pattern[str]:
    """How SQL names a combined table, quoted or not (not in a schema it names)."""
    table = f'reporting_rows_{kind}'
    return re.compile(rf'(?<![.\w"`\[])(?:"{table}"|`{table}`|\[{table}\]|{table}\b)', re.IGNORECASE)


def index_columns(connection: sqlite3.Connection, table: str) -> dict[str, tuple[int, str, set[str]]]:
    """The indexes of ``table``: by name, their position, CREATE INDEX and the columns they read (those they name quoted,
    and those of the table they name bare, casefolded)."""
    names = {str(row[1]).casefold() for row in connection.execute(f'PRAGMA main.table_info({quote(table)})')}
    found = {}
    for position, (index_name, sql) in enumerate(connection.execute(
            "SELECT name, sql FROM main.sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL", (table,)).fetchall()):
        indexed = str(sql)[str(sql).upper().index(' ON ') + 4:]
        indexed = indexed[indexed.index('('):] if '(' in indexed else ''
        referenced = {match.group(1).replace('""', '"').casefold() for match in re.finditer(r'"((?:[^"]|"")*)"', indexed)}
        referenced |= {word.casefold() for word in re.findall(r'(?<!["\w])([A-Za-z_]\w*)(?![\w"])', indexed)
                       if word.casefold() in names}
        found[str(index_name)] = (position, str(sql), referenced)
    return found


def _copy_indexes(connection: sqlite3.Connection, table: str, name: str, columns: list[str]) -> None:
    """The indexes of ``table`` on ``columns`` on the TEMP table ``name``, so SQLite reads its rows in the same order
    (PostgreSQL reads in no index order: nothing to copy)."""
    if _on_postgresql(connection):
        return
    for position, sql, referenced in index_columns(connection, table).values():
        if referenced <= {column.casefold() for column in columns}:
            body = str(sql)[str(sql).upper().index(' ON ') + 4:].lstrip()
            body = re.sub(rf'^(?:"{table}"|{table})', quote(name), body, flags=re.IGNORECASE)
            connection.execute(f'CREATE INDEX temp.{quote(f"{name}_index_{position}")} ON {body}')


def table_reference(dataset_id: int) -> re.Pattern[str]:
    """How SQL names the table of a CDR, quoted or not (not in a schema it names, as main.dataset_rows_1: the table
    itself)."""
    table = f'dataset_rows_{int(dataset_id)}'
    return re.compile(rf'(?<![.\w"`\[])(?:"{table}"|`{table}`|\[{table}\]|{table}\b)', re.IGNORECASE)


def drop_change_triggers(connection: sqlite3.Connection, dataset_id: int) -> None:
    for event in ('insert', 'update', 'delete'):
        connection.execute(f'DROP TRIGGER IF EXISTS {quote(f"cdr_store_{int(dataset_id)}_{event}")}')


def _versions(connection: sqlite3.Connection) -> dict[int, int]:
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (VERSIONS_TABLE,)).fetchone():
        return {}
    return {int(row[0]): int(row[1]) for row in connection.execute(f'SELECT dataset_id, version FROM {VERSIONS_TABLE}')}


def table_schema(connection: sqlite3.Connection, dataset_id: int) -> dict[str, Any]:
    """How the table of a CDR is created: its CREATE TABLE and the CREATE INDEX of its indexes (not the triggers of
    the copy), to make the table again from its copy."""
    table = f'dataset_rows_{int(dataset_id)}'
    created = connection.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    indexes = [str(row[0]) for row in connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL ORDER BY rowid", (table,))]
    return {'table': str(created[0]) if created else '', 'indexes': indexes}


def _table_columns(connection: sqlite3.Connection, dataset_id: int) -> list[str]:
    return [str(row[1]) for row in connection.execute(f'PRAGMA table_info({quote(f"dataset_rows_{int(dataset_id)}")})')]


def _ready_cdrs(connection: sqlite3.Connection, *, ready_only: bool = True) -> dict[int, dict[str, Any]]:
    """The ready Data, Voice and Speech CDRs of the workspace (any of them, being processed too, without
    ``ready_only``): those with a table of rows (``table``), which their copy follows, and those whose copy is their
    only store (their table empty, or gone)."""
    empty = shadows(connection)
    tables = {str(row[0]) for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'dataset_rows_%'")}
    rows = connection.execute(
        'SELECT d.id, d.file_name, p.status, p.dataset_kind, p.nr_mode, p.processed_at, p.normalization_version, p.row_count '
        'FROM datasets d JOIN dataset_profiles p ON p.dataset_id = d.id').fetchall()
    from src.modules.cdr.nr_mode import dataset_nr_mode

    # The NR Mode of a CDR as its combined rows keep it.
    return {
        int(row[0]): {'id': int(row[0]), 'file_name': str(row[1] or ''), 'kind': str(row[3] or '').casefold(),
                      'nr_mode': dataset_nr_mode(row[3], row[4], row[1]) or '', 'processed_at': str(row[5] or ''),
                      'normalization_version': int(row[6] or 1), 'row_count': int(row[7] or 0),
                      'table': f'dataset_rows_{int(row[0])}' in tables and int(row[0]) not in empty}
        for row in rows
        if (str(row[2] or '').casefold() == 'ready' or not ready_only) and str(row[3] or '').casefold() in CDR_KINDS
    }


def revision(cdr: dict[str, Any], columns: list[str], version: int) -> str:
    """What the copy of a CDR depends on: its processing, its columns and the changes of its rows."""
    return json.dumps({
        'v': STORE_VERSION, 'kind': cdr['kind'], 'nr_mode': cdr['nr_mode'], 'processed_at': cdr['processed_at'],
        'normalization_version': cdr['normalization_version'], 'row_count': cdr['row_count'], 'columns': columns,
        'version': version,
    }, sort_keys=True, ensure_ascii=False)


def fresh_copies(database_path: Any, dataset_ids: Any) -> set[int]:
    """The CDRs among ``dataset_ids`` whose copy holds their rows as they are now."""
    root = store_root(database_path)
    if not root.is_dir():
        return set()
    with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
        cdrs = _ready_cdrs(connection)
        versions = _versions(connection)
        fresh = set()
        for dataset_id in {int(item) for item in dataset_ids}:
            cdr = cdrs.get(dataset_id)
            if cdr is None:
                continue
            manifest = read_manifest(manifest_file(root, cdr['kind'], dataset_id))
            if not manifest or not cdr_folder(root, cdr['kind'], dataset_id).is_dir():
                continue
            # Without a table the copy is the store of the CDR.
            if not cdr['table'] or manifest.get('revision') == revision(cdr, _table_columns(connection, dataset_id),
                                                                         versions.get(dataset_id, 0)):
                fresh.add(dataset_id)
    return fresh


def store_changes(database_path: Any) -> dict[str, Any]:
    """The CDRs whose copy is missing or out of date (of those with a table of rows), and the copies of CDRs that are
    gone: deleted, or now of another type while their table holds them. The copy of a CDR being processed again, or
    whose copy is its only store, is kept. Where the copies are the only store, ``tables`` are the CDRs whose table can
    go (their copy holds them as they are)."""
    root = store_root(database_path)
    only = only_copies(database_path)
    with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
        cdrs = _ready_cdrs(connection)
        versions = _versions(connection)
        existing = {int(row[0]) for row in connection.execute('SELECT id FROM datasets')}
        pending, tables = [], []
        for dataset_id, cdr in sorted(cdrs.items()):
            if not cdr['table']:
                continue
            manifest = read_manifest(manifest_file(root, cdr['kind'], dataset_id))
            current = revision(cdr, _table_columns(connection, dataset_id), versions.get(dataset_id, 0))
            if manifest is None or manifest.get('revision') != current or not cdr_folder(root, cdr['kind'], dataset_id).is_dir():
                pending.append(cdr)
            elif only and not held(database_path, dataset_id):
                tables.append(dataset_id)
    orphans = [path for kind in CDR_KINDS for path in (root / kind).glob('*.json')
               if not path.stem.isdigit() or int(path.stem) not in existing
               or (int(path.stem) in cdrs and cdrs[int(path.stem)]['table'] and cdrs[int(path.stem)]['kind'] != kind)]
    return {'pending': pending, 'orphans': orphans, 'cdrs': cdrs, 'tables': tables}


# ---------------------------------------------------------------------------------------------------------------------
# Copying one CDR.

def _column_types(connection: sqlite3.Connection, table: str, columns: list[str]) -> dict[str, str]:
    """The type of each column over all its values, in one pass: BIGINT when every value is an integer, DOUBLE when
    every value is a real, DOUBLE:I when it has integers and reals, VARCHAR when every value is text (or it has no
    value), and MIXED:I, MIXED:R or MIXED:IR when it has text and integers, reals or both. On PostgreSQL each column
    holds one type: its declared one (VARCHAR for a column with no value, as SQLite tells it)."""
    if _on_postgresql(connection):
        declared = {str(row[1]): str(row[2] or '').lower() for row in connection.execute(f'PRAGMA table_info({quote(table)})')}
        counts = connection.execute(f'SELECT {", ".join(f"COUNT({quote(column)})" for column in columns)} FROM {quote(table)}').fetchone() \
            if columns else ()
        types = {}
        for column, count in zip(columns, counts):
            kind = declared.get(column, 'text')
            types[column] = ('VARCHAR' if not count else 'BIGINT' if kind in ('bigint', 'integer', 'smallint')
                             else 'DOUBLE' if kind in ('double precision', 'real', 'numeric') else 'VARCHAR')
        return types
    flags = ', '.join(
        f"MAX(typeof({quote(column)}) IN ('text', 'blob')) * 4 + MAX(typeof({quote(column)}) = 'real') * 2 "
        f"+ MAX(typeof({quote(column)}) = 'integer')" for column in columns)
    row = connection.execute(f'SELECT {flags} FROM {quote(table)}').fetchone() if columns else ()
    types = {}
    for column, flag in zip(columns, row):
        flag = int(flag or 0)
        if flag & 4 and flag & 3:
            types[column] = 'MIXED:' + ('I' if flag & 1 else '') + ('R' if flag & 2 else '')
        else:
            types[column] = 'VARCHAR' if flag & 4 or not flag else {1: 'BIGINT', 2: 'DOUBLE', 3: 'DOUBLE:I'}[flag]
    return types


def _stored_columns(columns: list[str], types: dict[str, str]) -> list[tuple[str, str, str]]:
    """The columns of the Parquet file of a CDR: (name, SQLite expression, type) for each column, for a column with
    text and numbers its text, integers and reals apart, and for a column with integers and reals its integers too."""
    stored = []
    for column in columns:
        source, column_type = quote(column), types[column]
        if column_type == 'DOUBLE:I':
            stored.append((column, source, 'DOUBLE'))
            stored.append((INT_PREFIX + column, f"CASE WHEN typeof({source}) = 'integer' THEN {source} END", 'BIGINT'))
        elif column_type.startswith('MIXED:'):
            stored.append((column, f"CASE WHEN typeof({source}) IN ('text', 'blob') THEN CAST({source} AS TEXT) END", 'VARCHAR'))
            if 'I' in column_type:
                stored.append((INT_PREFIX + column, f"CASE WHEN typeof({source}) = 'integer' THEN {source} END", 'BIGINT'))
            if 'R' in column_type:
                stored.append((REAL_PREFIX + column, f"CASE WHEN typeof({source}) = 'real' THEN {source} END", 'DOUBLE'))
        else:
            stored.append((column, f'CAST({source} AS TEXT)' if column_type == 'VARCHAR' else source, column_type))
    return stored


def required_space(row_count: int) -> int:
    return int(row_count) * BYTES_PER_ROW_ESTIMATE + FREE_SPACE_MARGIN


def free_space(path: Path) -> int:
    """The space the file system has free: a copy never counts on what macOS may free on demand later."""
    path.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(path).free


class NotEnoughSpace(RuntimeError):
    def __init__(self, needed: int, free: int) -> None:
        super().__init__(f'{needed / 1024 ** 3:.1f} GB of free disk space needed, {free / 1024 ** 3:.1f} GB free')
        self.needed, self.free = needed, free


def export_rows(connection: sqlite3.Connection, dataset_id: int, nr_mode: str, columns: list[str], types: dict[str, str],
                target: Path, should_stop: Callable[[], bool] = lambda: False) -> int | None:
    """Write the rows of a CDR table, read in batches through ``connection``, to the folder ``target``, one Parquet file
    per batch with the given column types (nothing of the CDR is held in memory or spilled to disk); returns how many
    rows it wrote, or None when it stopped."""
    import duckdb

    table = f'dataset_rows_{int(dataset_id)}'
    stored = [(ROWID, 'rowid', 'BIGINT'), (DATASET_ID, str(int(dataset_id)), 'BIGINT'), (NR_MODE, '', 'VARCHAR'),
              *_stored_columns(columns, types)]
    casts = ', '.join(f'CAST({quote(name)} AS {column_type}) AS {quote(name)}' for name, _expression, column_type in stored)
    target.mkdir(parents=True, exist_ok=True)
    duck = duckdb.connect(config={'memory_limit': '1GB', 'threads': 2})
    written = 0
    try:
        last = connection.execute(f'SELECT MAX(rowid) FROM {quote(table)}').fetchone()[0] or 0
        selected = ''.join(f', {expression}' for _name, expression, _column_type in stored[3:])
        for part, low in enumerate(range(0, int(last), READ_BATCH_ROWS), start=1):
            if should_stop():
                return None
            rows = connection.execute(f'SELECT rowid{selected} FROM {quote(table)} WHERE rowid > ? AND rowid <= ? ORDER BY rowid',
                                      (low, low + READ_BATCH_ROWS)).fetchall()
            if not rows:
                continue
            values = list(zip(*rows))
            frame = pd.DataFrame({
                ROWID: pd.Series(values[0], dtype='int64'), DATASET_ID: int(dataset_id), NR_MODE: nr_mode or None,
                **{name: pd.Series(column_values, dtype={'BIGINT': 'Int64', 'DOUBLE': 'float64'}.get(column_type, 'object'))
                   for (name, _expression, column_type), column_values in zip(stored[3:], values[1:])},
            })
            duck.register('chunk', frame)
            duck.execute(f'COPY (SELECT {casts} FROM chunk) TO {_sql_text(target / f"part-{part:05d}.parquet")} '
                         '(FORMAT parquet, COMPRESSION zstd)')
            duck.unregister('chunk')
            written += len(frame)
        if not written:
            # A CDR without rows keeps the columns of its copy.
            duck.register('chunk', pd.DataFrame({name: pd.Series([], dtype=object) for name, _expression, _type in stored}))
            duck.execute(f'COPY (SELECT {casts} FROM chunk) TO {_sql_text(target / "part-00000.parquet")} (FORMAT parquet)')
        return written
    finally:
        duck.close()


def write_cdr(repository: Any, cdr: dict[str, Any], should_stop: Callable[[], bool] = lambda: False) -> dict[str, Any] | None:
    """Copy the rows of one CDR to its Parquet file, from one consistent snapshot of its table; returns its manifest,
    or None when it stopped. Raises NotEnoughSpace when the disk would keep too little room."""
    database_path = repository.db_path
    root = store_root(database_path)
    dataset_id, kind = int(cdr['id']), str(cdr['kind'])
    folder = root / kind
    folder.mkdir(parents=True, exist_ok=True)
    needed, free = required_space(cdr['row_count']), free_space(folder)
    if free < needed:
        raise NotEnoughSpace(needed, free)
    table = f'dataset_rows_{dataset_id}'
    target = cdr_folder(root, kind, dataset_id)
    temporary = folder / f'.{dataset_id}.{os.getpid()}.tmp'
    database_file = _database_file(database_path)
    shutil.rmtree(temporary, ignore_errors=True)
    with repository.connection() as writer:
        ensure_versions_table(writer)
        ensure_change_triggers(writer, dataset_id)
    with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
        # Every read below sees the same snapshot of the CDR (the database is in WAL mode; on PostgreSQL, a repeatable
        # read transaction).
        if _on_postgresql(connection):
            import psycopg
            connection._connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        connection.execute('BEGIN')
        try:
            ready = _ready_cdrs(connection).get(dataset_id)
            if ready is None or not ready['table']:
                return None
            columns = _table_columns(connection, dataset_id)
            current = revision(ready, columns, _versions(connection).get(dataset_id, 0))
            if any(column.casefold() in {ROWID, DATASET_ID, NR_MODE} or column.startswith((INT_PREFIX, REAL_PREFIX))
                   for column in columns):
                raise ValueError(f'The CDR {ready["file_name"]} has a column named like the columns the copy adds.')
            types = _column_types(connection, table, columns)
            schema = table_schema(connection, dataset_id)
            rows_written = export_rows(connection, dataset_id, ready['nr_mode'], columns, types, temporary, should_stop)
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        finally:
            connection.rollback()
    if rows_written is None:
        shutil.rmtree(temporary, ignore_errors=True)
        return None
    # The new copy takes the place of the old one at once (readers of the old one keep their open files), once no
    # archive is taking the copies, and not when the database was replaced meanwhile (it is a copy of the one before).
    lock = copies_lock(root)
    while not lock.acquire(timeout=1):
        if should_stop():
            shutil.rmtree(temporary, ignore_errors=True)
            return None
    try:
        if _database_file(database_path) != database_file:
            shutil.rmtree(temporary, ignore_errors=True)
            return None
        previous = folder / f'.{dataset_id}.{os.getpid()}.old'
        if target.exists():
            os.replace(target, previous)
        os.replace(temporary, target)
        shutil.rmtree(previous, ignore_errors=True)
        (folder / f'{dataset_id}.parquet').unlink(missing_ok=True)  # The single file of earlier copies.
        # (New rows, new row ids: the side files of the former ones go; their sources write them again.)
        shutil.rmtree(side_folder(root, kind, dataset_id), ignore_errors=True)
        manifest = {
            'version': STORE_VERSION, 'dataset_id': dataset_id, 'kind': kind, 'file_name': ready['file_name'],
            'revision': current, 'rows': rows_written, 'columns': [[column, types[column]] for column in columns],
            'schema': schema, 'written_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        }
        _write_json(manifest_file(root, kind, dataset_id), manifest)
    finally:
        lock.release()
    return manifest


def remove_copy(manifest_path: Path) -> bool:
    """Remove the copy of a CDR that is gone (or now of another type); returns whether it did (not while an archive is
    taking the copies)."""
    lock = copies_lock(manifest_path.parent.parent)
    if not lock.acquire(blocking=False):
        return False
    try:
        shutil.rmtree(manifest_path.with_suffix(''), ignore_errors=True)
        shutil.rmtree(manifest_path.with_name(f'{manifest_path.stem}{SIDE_SUFFIX}'), ignore_errors=True)
        manifest_path.with_suffix('.parquet').unlink(missing_ok=True)
        manifest_path.unlink(missing_ok=True)
    finally:
        lock.release()
    return True


# ---------------------------------------------------------------------------------------------------------------------
# The copies in backups, packages and duplicates: they travel with the database of their workspace.

# The folder of the copies in an archive of a workspace, beside its database.sqlite.
ARCHIVE_FOLDER = 'cdr-store'

# The copies of a workspace (by its store) change one at a time under its lock: a new copy takes the place of the old
# one, or the copy of a CDR that is gone is removed. An archive of the workspace holds it from the snapshot of the
# database until it has taken the copies, which then are those of that snapshot. The locks of the store hold across the
# processes of the server, whose worker processes change CDRs too (ticket #244): each is also a lock on a file beside
# the store, outside it (replace_copies moves the store itself while it holds the lock of its copies).
LOCKS_FOLDER = Path('.locks') / 'cdr-store'
_copies_locks: dict[str, FileLock] = {}


def _locks_folder(root: Any) -> Path:
    return Path(str(root)).resolve().parent / LOCKS_FOLDER


def copies_lock(root: Path) -> FileLock:
    with _shadow_guard:
        key = _workspace_key(root)
        lock = _copies_locks.get(key)
        if lock is None:
            lock = _copies_locks[key] = FileLock(_locks_folder(root) / 'copies.lock')
        return lock


@contextmanager
def steady_copies(database_path: Any):
    """No copy of the workspace changes meanwhile (see copies_lock)."""
    with copies_lock(store_root(database_path)):
        yield


def snapshot_copies(snapshot_path: Any, database_path: Any) -> list[tuple[Path, str]]:
    """The files of the copies a snapshot of a workspace database takes with it, as (file, path in the store) pairs: those
    of the CDRs whose copy is their only store, and those whose copy holds their table as the snapshot has it (the
    others are copied again), and the result files its Saved Scorings refer to (scoring.result_files). Taken under
    steady_copies, from the snapshot made under it."""
    from src.modules.scoring import result_files
    root = store_root(database_path)
    if not root.is_dir():
        return []
    files: list[tuple[Path, str]] = []
    # (The snapshot is a file; or the database of the workspace itself, in PostgreSQL.)
    with closing(workspace_store.connect(f'file:{Path(str(snapshot_path)).resolve()}?mode=ro', uri=True, timeout=30)) as connection, connection:
        for name in sorted(result_files.referenced(connection)):
            if (root / name).is_file():
                files.append((root / name, name))
        cdrs = _ready_cdrs(connection)
        versions = _versions(connection)
        for dataset_id, cdr in sorted(cdrs.items()):
            manifest_path = manifest_file(root, cdr['kind'], dataset_id)
            manifest = read_manifest(manifest_path)
            folder = cdr_folder(root, cdr['kind'], dataset_id)
            if manifest is None or not folder.is_dir():
                continue
            if cdr['table'] and manifest.get('revision') != revision(cdr, _table_columns(connection, dataset_id),
                                                                     versions.get(dataset_id, 0)):
                continue
            files += [(part, part.relative_to(root).as_posix()) for part in sorted(folder.glob('*.parquet'))]
            files.append((manifest_path, manifest_path.relative_to(root).as_posix()))
            # (Its side files with it.)
            side = side_folder(root, cdr['kind'], dataset_id)
            if (side / SIDE_INDEX).is_file():
                files += [(item, item.relative_to(root).as_posix()) for item in sorted(side.glob('*.parquet'))]
                files.append((side / SIDE_INDEX, (side / SIDE_INDEX).relative_to(root).as_posix()))
    return files


def replace_copies(database_path: Any, source: Path | None = None) -> None:
    """The copies of a workspace whose database was put in place by a restore or an import: those that came with it
    (``source``, a folder laid out as the store, moved into place), or none, its CDRs then being copied again from their
    tables."""
    root = store_root(database_path)
    with copies_lock(root):
        if root.exists():
            previous = root.with_name(f'{root.name}.{os.getpid()}.{time.time_ns()}.old')
            os.replace(root, previous)
            shutil.rmtree(previous, ignore_errors=True)
        if source is not None and source.is_dir():
            try:
                os.replace(source, root)
            except OSError:
                # Another volume (a staging folder elsewhere).
                shutil.copytree(source, root)
    forget_shadow_sets(database_path)


# ---------------------------------------------------------------------------------------------------------------------
# The table of a CDR whose copy is its only store, made again from the copy while it is changed.

# Whether the copies are the only store of the CDRs of a workspace (its workspace state, '1'): the table of a CDR then
# goes once its copy holds it.
ONLY_COPIES_STATE_KEY = 'cdr_store_only_copies'

_holds_guard = Lock()
_table_locks: dict[tuple[str, int], FileLock] = {}


def _table_lock(database_path: Any, dataset_id: int) -> FileLock:
    """The lock of the table of a CDR, held while it is emptied, changed in its copy or entered by a writer (see hold)."""
    key = (_workspace_key(database_path), int(dataset_id))
    with _holds_guard:
        lock = _table_locks.get(key)
        if lock is None:
            lock = _table_locks[key] = FileLock(_locks_folder(store_root(key[0])) / f'table-{key[1]}.lock', reentrant=False)
        return lock


def _hold_file(database_path: Any, dataset_id: int) -> Path:
    return _locks_folder(store_root(database_path)) / f'hold-{int(dataset_id)}.lock'


def _held(database_path: Any, dataset_id: int) -> bool:
    """Whether a writer of any process of the server holds the table of a CDR (see hold)."""
    return held_elsewhere(_hold_file(database_path, dataset_id))


def only_copies(database_path: Any) -> bool:
    with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'workspace_state'").fetchone():
            return False
        row = connection.execute('SELECT value FROM workspace_state WHERE key = ?', (ONLY_COPIES_STATE_KEY,)).fetchone()
    return bool(row and str(row[0]) == '1')


@contextmanager
def hold(repository: Any, dataset_id: int):
    """Keep the table of rows of a CDR as it is while SQL changes it: it is not emptied meanwhile, and its copy follows
    it afterwards in the background (where the copies are the only store, the table then goes, never while it is held).
    Yields whether the table holds the rows of the CDR: where its copy is its only store (False) the table stays empty
    and SQL cannot write it, the change goes to the copy (change_cdr, change_copy_columns)."""
    # (Held for every process of the server: a shared lock on its file, see _held.)
    with shared_hold(_hold_file(repository.db_path, dataset_id)):
        # A table being emptied goes first (see drop_copied_table).
        with _table_lock(repository.db_path, dataset_id):
            with closing(workspace_store.connect(repository.db_path, timeout=30)) as connection, connection:
                table_holds_rows = int(dataset_id) not in shadows(connection)
        yield table_holds_rows


def change_cdr(repository: Any, dataset_id: int, in_copy: Callable[[], Any], in_table: Callable[[], Any],
               should_stop: Callable[[], bool] = lambda: False) -> Any:
    """Change the rows of a CDR where they are, never moving them between its table and its columnar copy: ``in_copy``
    changes the copy (change_copy_columns) and returns None when the copy is not the store of the CDR (its table holds
    its rows) or a writer holds it; ``in_table`` changes the table with SQL, the CDR held meanwhile so that its table is
    not emptied. Returns what either returned, or None when ``should_stop``."""
    while not should_stop():
        result = in_copy()
        if result is not None:
            return result
        with hold(repository, dataset_id) as table_holds_rows:
            if table_holds_rows:
                return in_table()
        # Emptied meanwhile, or a writer held it: its copy holds its rows.
        time.sleep(0.05)
    return None


def held(database_path: Any, dataset_id: int) -> bool:
    return _held(database_path, dataset_id)


def drop_copied_table(repository: Any, dataset_id: int) -> bool:
    """Empty the table of a CDR whose copy holds it as it is, where the copies are the only store: it keeps its columns
    and indexes (how SQLite reads it) without its rows; returns whether it was emptied (not while it is held, nor when the
    copy is out of date)."""
    dataset_id = int(dataset_id)
    key = (_workspace_key(repository.db_path), dataset_id)
    lock = _table_lock(key[0], key[1])
    # A writer that holds the CDR from now on waits for the table to go, and makes it again.
    with lock:
        if _held(key[0], key[1]):
            return False
        if dataset_id not in fresh_copies(repository.db_path, [dataset_id]):
            return False
        # From now on the SQL that reads the table is given the rows of the copy (they are the same).
        _set_shadow(repository.db_path, dataset_id, True)
        emptied = False
        try:
            emptied = _empty_table(repository, dataset_id)
        finally:
            if not emptied:
                _set_shadow(repository.db_path, dataset_id, False)
        return emptied


def change_copy_columns(repository: Any, dataset_id: int, values: pd.DataFrame | None = None, drop: Any = (),
                        should_stop: Callable[[], bool] = lambda: False, *, constants: dict[str, str | None] | None = None,
                        nr_mode: bool = False, numeric: Any = (), keyed: tuple[str, str, str, list[str]] | None = None) -> bool:
    """Change some columns of a CDR whose copy is its only store in the copy itself, never putting its rows back in its
    table: ``drop`` columns, and set the text columns of ``values`` (ROWID and one column per field, a row for every
    row of the CDR; a row it lacks gets no value; the ``numeric`` ones are real numbers instead of text), of
    ``constants`` (one value for every row) and of ``keyed`` (``(sql, column, key, fields)``: the ``fields`` of the
    DuckDB query ``sql`` for each row whose ``column`` has its ``key``, compared in lower case; ``sql`` reads only the
    keys of the subquery written ``KEYS_TOKEN`` in it, those of one part of the copy at a time; read by DuckDB, never
    held in pandas), added or in place of the columns of those names; with ``nr_mode`` its rows
    take the NR Mode the CDR has now. Its empty table follows
    (ALTER TABLE), its manifest says the new columns and its version goes up (as a change of its rows), so the copy
    stays its store. Returns whether it did: not for a CDR whose table holds its rows or that a writer holds (its table
    is then changed instead, see change_cdr), nor when it stopped."""
    import duckdb

    dataset_id = int(dataset_id)
    database_path = repository.db_path
    table = f'dataset_rows_{dataset_id}'
    key = (_workspace_key(database_path), dataset_id)
    lock = _table_lock(key[0], key[1])
    # No writer changes its table meanwhile (see hold), nor is the table emptied again.
    with lock:
        if _held(key[0], key[1]):
            return False
        with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
            if dataset_id not in shadows(connection) or not connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
                return False
            # A CDR being processed again keeps its copy until its new rows replace it.
            cdr = _ready_cdrs(connection, ready_only=False).get(dataset_id)
        root = store_root(database_path)
        manifest = read_raw_manifest(manifest_file(root, cdr['kind'], dataset_id)) if cdr else None
        target = cdr_folder(root, cdr['kind'], dataset_id) if cdr else None
        if manifest is None or not target.is_dir():
            raise LookupError(f'The table of CDR {dataset_id} is empty and its columnar copy is missing.')
        types = dict(manifest['columns'])
        # (The fields of its side files are columns of its table, never of the files of its copy.)
        side_only = set(side_columns_of(side_folder(root, cdr['kind'], dataset_id))) - set(types)
        constants = {str(column): value for column, value in (constants or {}).items()}
        written = [] if values is None else [str(column) for column in values.columns if column != ROWID]
        written += [column for column in constants if column not in written]
        keyed_fields = [str(column) for column in keyed[3] if str(column) not in written] if keyed else []
        written += keyed_fields
        if any(column in {ROWID, DATASET_ID, NR_MODE} or column.startswith((INT_PREFIX, REAL_PREFIX)) for column in written):
            raise ValueError(f'The CDR {cdr["file_name"]} cannot have a column named like the columns the copy adds.')
        dropped = {str(column) for column in drop} - set(written)
        # A column written keeps its place among the columns of the copy; a new one goes last.
        columns = [column for column, _type in manifest['columns'] if column not in dropped]
        columns += [column for column in written if column not in types]
        numeric = {str(column) for column in numeric}
        new_types = {column: ('DOUBLE' if column in numeric else 'VARCHAR') if column in written else types[column] for column in columns}
        needed, free = required_space(int(manifest.get('rows') or cdr['row_count'])), free_space(target.parent)
        if free < needed:
            raise NotEnoughSpace(needed, free)
        temporary = target.parent / f'.{dataset_id}.{os.getpid()}.columns.tmp'
        previous = target.parent / f'.{dataset_id}.{os.getpid()}.columns.old'
        shutil.rmtree(temporary, ignore_errors=True)
        temporary.mkdir(parents=True)
        selected = [f'p.{quote(ROWID)}', f'p.{quote(DATASET_ID)}',
                    f'CAST({_sql_text(cdr["nr_mode"]) if cdr["nr_mode"] else "NULL"} AS VARCHAR) AS {quote(NR_MODE)}'
                    if nr_mode else f'p.{quote(NR_MODE)}']
        for column in columns:
            if column in constants:
                value = constants[column]
                selected.append(f'CAST({"NULL" if value is None else _sql_text(str(value))} AS VARCHAR) AS {quote(column)}')
            elif column in keyed_fields:
                selected.append(f'CAST(k.{quote(column)} AS {new_types[column]}) AS {quote(column)}')
            elif column in written:
                selected.append(f'CAST(v.{quote(column)} AS {new_types[column]}) AS {quote(column)}')
            else:
                selected += [f'p.{quote(part)}' for part in stored_parts([column], types)]
        spill = target.parent / f'.{dataset_id}.{os.getpid()}.spill'
        duck = duckdb.connect(config={'memory_limit': '2GB' if keyed_fields else '1GB', 'threads': 2,
                                      'temp_directory': str(spill)})
        try:
            joined = ''
            keyed_part = ''
            if keyed_fields:
                sql, key_column, key, _fields = keyed
                own_key = f'lower(TRIM(CAST(p.{quote(str(key_column))} AS VARCHAR)))'
                # The values of the keys of one part at a time (KEYS_TOKEN in ``sql``): a part joins a table of its own
                # size, never the values of the whole CDR (hundreds of columns for each of its rows).
                keyed_part = sql
                joined += f' LEFT JOIN keyed_values k ON k.{quote(key)} = {own_key}'
            from_values = [column for column in written if column not in constants and column not in keyed_fields]
            if from_values:
                frame = values[[ROWID, *from_values]].copy()
                frame[ROWID] = frame[ROWID].astype('int64')
                for column in from_values:
                    frame[column] = frame[column].astype('float64' if column in numeric else 'string')
                duck.register('field_values', frame)
                joined = f' LEFT JOIN field_values v ON v.{quote(ROWID)} = p.{quote(ROWID)}'
            # Part by part (each a range of row ids, see export_rows), so a CDR of any size is never held whole.
            for part in sorted(target.glob('*.parquet')):
                if should_stop():
                    shutil.rmtree(temporary, ignore_errors=True)
                    return False
                if keyed_part:
                    duck.execute('DROP TABLE IF EXISTS keyed_values')
                    duck.execute('CREATE TEMP TABLE keyed_values AS ' + keyed_part.replace(
                        KEYS_TOKEN, f'(SELECT {own_key} FROM read_parquet({_sql_text(part)}) p)'))
                duck.execute(f'COPY (SELECT {", ".join(selected)} FROM read_parquet({_sql_text(part)}) p{joined} '
                             f'ORDER BY p.{quote(ROWID)}) TO {_sql_text(temporary / part.name)} (FORMAT parquet, COMPRESSION zstd)')
            rows = int(duck.execute(f'SELECT COUNT(*) FROM read_parquet({_sql_text(temporary / "*.parquet")})').fetchone()[0])
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        finally:
            duck.close()
            shutil.rmtree(spill, ignore_errors=True)
        if rows != int(manifest.get('rows', rows)):
            shutil.rmtree(temporary, ignore_errors=True)
            raise RuntimeError(f'The changed copy of CDR {dataset_id} does not have the rows of its copy.')
        if should_stop():
            shutil.rmtree(temporary, ignore_errors=True)
            return False
        copies = copies_lock(root)
        while not copies.acquire(timeout=1):
            if should_stop():
                shutil.rmtree(temporary, ignore_errors=True)
                return False
        swapped = False
        try:
            with repository.connection() as connection:
                _as_it_is(connection)
                connection.execute('BEGIN IMMEDIATE')
                present = {column.casefold(): column for column in _table_columns(connection, dataset_id)}
                for column in sorted(dropped):
                    if column.casefold() in present:
                        connection.execute(f'ALTER TABLE {quote(table)} DROP COLUMN {quote(present.pop(column.casefold()))}')
                for column in written:
                    if column.casefold() not in present:
                        connection.execute(f'ALTER TABLE {quote(table)} ADD COLUMN {quote(column)} {"REAL" if column in numeric else "TEXT"}')
                table_columns = [column for column in _table_columns(connection, dataset_id) if column not in side_only]
                if sorted(table_columns) != sorted(columns):
                    raise RuntimeError(f'The table of CDR {dataset_id} and its changed copy do not have the same columns.')
                schema = table_schema(connection, dataset_id)
                # Its rows changed: what reads the copies (the catalog, the views of the Tableau server) reads it again.
                ensure_versions_table(connection)
                connection.execute(f'INSERT INTO {VERSIONS_TABLE} (dataset_id, version) VALUES (?, 1) '
                                   'ON CONFLICT(dataset_id) DO UPDATE SET version = version + 1', (dataset_id,))
                cdr = _ready_cdrs(connection, ready_only=False).get(dataset_id) or cdr
                current = revision(cdr, table_columns, _versions(connection).get(dataset_id, 0))
                # The new copy takes the place of the old one as the table changes (readers of the old one keep their
                # open files).
                shutil.rmtree(previous, ignore_errors=True)
                os.replace(target, previous)
                os.replace(temporary, target)
                swapped = True
                _write_json(manifest_file(root, cdr['kind'], dataset_id), {
                    **manifest, 'file_name': cdr['file_name'], 'revision': current, 'rows': rows, 'schema': schema,
                    'columns': [[column, new_types[column]] for column in table_columns],
                    'written_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                })
        except BaseException:
            if swapped:
                # The table did not change: the copy goes back as it was.
                shutil.rmtree(target, ignore_errors=True)
                os.replace(previous, target)
                _write_json(manifest_file(root, cdr['kind'], dataset_id), manifest)
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        finally:
            copies.release()
        shutil.rmtree(previous, ignore_errors=True)
    return True


def write_side_fields(repository: Any, dataset_id: int, source: str,
                      keyed: tuple[str, str, str, list[str]] | None, numeric: Any = (),
                      should_stop: Callable[[], bool] = lambda: False, *, values: pd.DataFrame | None = None,
                      keep: Any = (), changes_rows: bool = False) -> bool:
    """Write the fields ``source`` adds to the tests of a CDR in its side file (see side files), never in its copy:
    ``keyed`` as in change_copy_columns (``(sql, column, key, fields)``: the ``fields`` of the DuckDB query ``sql`` for
    each row whose ``column`` has its ``key``, in lower case; ``KEYS_TOKEN`` in ``sql`` stands for the keys of the copy),
    or ``values`` (ROWID and one column per field, as in change_copy_columns) beside the fields of its side file to
    ``keep`` as they are; neither removes its fields. Only the rows with values are kept; its table takes or loses the
    columns (ALTER TABLE) so every reader lists them. The copy does not change; its revision and its version neither,
    unless the fields count as a change of its rows (``changes_rows``: what reads the CDR reads it again, as after
    change_copy_columns). Returns whether it did (not for a CDR whose table holds its rows, nor when it stopped)."""
    dataset_id = int(dataset_id)
    key = (_workspace_key(repository.db_path), dataset_id)
    lock = _table_lock(key[0], key[1])
    # No writer changes its table meanwhile (see hold), as change_copy_columns.
    with lock:
        if _held(key[0], key[1]):
            return False
        return _write_side_fields(repository, dataset_id, source, keyed, numeric, should_stop, values, list(keep), changes_rows)


def _write_side_fields(repository: Any, dataset_id: int, source: str, keyed: tuple[str, str, str, list[str]] | None,
                       numeric: Any, should_stop: Callable[[], bool], values: pd.DataFrame | None = None,
                       keep: list[str] | None = None, changes_rows: bool = False) -> bool:
    import duckdb

    database_path = repository.db_path
    table = f'dataset_rows_{dataset_id}'
    with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
        if dataset_id not in shadows(connection) or not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
            return False
        cdr = _ready_cdrs(connection, ready_only=False).get(dataset_id)
    if cdr is None:
        return False
    root = store_root(database_path)
    manifest = read_raw_manifest(manifest_file(root, cdr['kind'], dataset_id))
    if manifest is None or not cdr_folder(root, cdr['kind'], dataset_id).is_dir():
        raise LookupError(f'The columnar copy of CDR {dataset_id} is missing.')
    folder = side_folder(root, cdr['kind'], dataset_id)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        index = json.loads((folder / SIDE_INDEX).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        index = {}
    before = [str(item[0]) for item in (index.get(source) or {}).get('columns') or []]
    numeric = {str(column) for column in numeric}
    file = folder / f'{source}.parquet'
    temporary = folder / f'.{source}.{os.getpid()}.tmp'
    fields: list[str] = []
    if keyed is not None:
        sql, key_column, key, fields = keyed
        fields = [str(field) for field in fields]
        if any(field.casefold() in {ROWID, DATASET_ID, NR_MODE} for field in fields):
            raise ValueError('A field of a side file cannot be named like the columns the copy adds.')
        parts = f'read_parquet({_sql_text(cdr_parts(root, cdr["kind"], dataset_id))})'
        own_key = f'lower(TRIM(CAST(p.{quote(str(key_column))} AS VARCHAR)))'
        selected = ', '.join([f'p.{quote(ROWID)}', f'p.{quote(DATASET_ID)}'] + [
            f'CAST(k.{quote(field)} AS {"DOUBLE" if field in numeric else "VARCHAR"}) AS {quote(field)}' for field in fields])
        spill = folder / f'.{source}.{os.getpid()}.spill'
        duck = duckdb.connect(config={'memory_limit': '2GB', 'threads': 2, 'temp_directory': str(spill)})
        try:
            duck.execute('CREATE TEMP TABLE keyed_values AS ' + sql.replace(KEYS_TOKEN, f'(SELECT {own_key} FROM {parts} p)'))
            duck.execute(f'COPY (SELECT {selected} FROM {parts} p JOIN keyed_values k ON k.{quote(key)} = {own_key} '
                         f'ORDER BY p.{quote(ROWID)}) TO {_sql_text(temporary)} (FORMAT parquet, COMPRESSION zstd)')
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        finally:
            duck.close()
            shutil.rmtree(spill, ignore_errors=True)
    if keyed is None and (values is not None or keep):
        # The fields to keep from its side file as they are, and the new values of the others, by row id.
        keep = [str(field) for field in keep or [] if str(field) in before]
        written = [str(column) for column in values.columns if column != ROWID] if values is not None else []
        fields = keep + [field for field in written if field not in keep]
    if keyed is None and (values is not None or keep) and not fields:
        # (Nothing left to write: its fields go.)
        values, keep = None, []
    if keyed is None and (values is not None or keep):
        if any(field.casefold() in {ROWID, DATASET_ID, NR_MODE} for field in fields):
            raise ValueError('A field of a side file cannot be named like the columns the copy adds.')
        parts = f'read_parquet({_sql_text(cdr_parts(root, cdr["kind"], dataset_id))})'
        joins, selected = '', [f'p.{quote(ROWID)}', f'p.{quote(DATASET_ID)}']
        if keep:
            joins += f' LEFT JOIN read_parquet({_sql_text(file)}) o ON o.{quote(ROWID)} = p.{quote(ROWID)}'
            selected += [f'o.{quote(field)}' for field in keep]
        if written:
            joins += f' LEFT JOIN side_values v ON v.{quote(ROWID)} = p.{quote(ROWID)}'
            selected += [f'CAST(v.{quote(field)} AS {"DOUBLE" if field in numeric else "VARCHAR"}) AS {quote(field)}'
                         for field in written if field not in keep]
        some_value = ' OR '.join(f'{quote(field)} IS NOT NULL' for field in fields)
        spill = folder / f'.{source}.{os.getpid()}.spill'
        duck = duckdb.connect(config={'memory_limit': '2GB', 'threads': 2, 'temp_directory': str(spill)})
        try:
            if written:
                duck.register('side_values', values.assign(**{ROWID: values[ROWID].astype('int64')}))
            duck.execute(f'COPY (SELECT * FROM (SELECT {", ".join(selected)} FROM {parts} p{joins}) WHERE {some_value} '
                         f'ORDER BY {quote(ROWID)}) TO {_sql_text(temporary)} (FORMAT parquet, COMPRESSION zstd)')
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        finally:
            duck.close()
            shutil.rmtree(spill, ignore_errors=True)
        keyed = ('', '', '', fields)
        numeric = numeric | {field for field in keep if dict((index.get(source) or {}).get('columns') or []).get(field) == 'DOUBLE'}
    if should_stop():
        temporary.unlink(missing_ok=True)
        return False
    stored = {str(item[0]) for item in manifest.get('columns') or []}
    others = {name for entry_source, entry in index.items() if entry_source != source
              for name, _type in (entry.get('columns') or [])}
    copies = copies_lock(root)
    while not copies.acquire(timeout=1):
        if should_stop():
            temporary.unlink(missing_ok=True)
            return False
    try:
        with repository.connection() as connection:
            _as_it_is(connection)
            connection.execute('BEGIN IMMEDIATE')
            present = {column.casefold(): column for column in _table_columns(connection, dataset_id)}
            # (Its former fields go from its table, unless the copy or another side file still has them.)
            for column in before:
                if column not in fields and column not in stored and column not in others and column.casefold() in present:
                    connection.execute(f'ALTER TABLE {quote(table)} DROP COLUMN {quote(present.pop(column.casefold()))}')
            for column in fields:
                if column.casefold() not in present:
                    connection.execute(f'ALTER TABLE {quote(table)} ADD COLUMN {quote(column)} {"REAL" if column in numeric else "TEXT"}')
            if keyed is not None:
                os.replace(temporary, file)
                index[source] = {'columns': [[field, 'DOUBLE' if field in numeric else 'VARCHAR'] for field in fields],
                                 'written_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
            else:
                file.unlink(missing_ok=True)
                index.pop(source, None)
            _write_json(folder / SIDE_INDEX, index)
            if changes_rows:
                # As a change of its rows: what reads the CDR reads it again (its version and revision go up).
                ensure_versions_table(connection)
                connection.execute(f'INSERT INTO {VERSIONS_TABLE} (dataset_id, version) VALUES (?, 1) '
                                   'ON CONFLICT(dataset_id) DO UPDATE SET version = version + 1', (dataset_id,))
                side_only = set(side_columns_of(folder)) - stored
                table_columns = [column for column in _table_columns(connection, dataset_id) if column not in side_only]
                current = revision(_ready_cdrs(connection, ready_only=False).get(dataset_id) or cdr, table_columns,
                                   _versions(connection).get(dataset_id, 0))
                _write_json(manifest_file(root, cdr['kind'], dataset_id), {
                    **manifest, 'revision': current, 'written_at': datetime.now(timezone.utc).isoformat(timespec='seconds')})
    finally:
        copies.release()
        temporary.unlink(missing_ok=True)
    if not index:
        shutil.rmtree(folder, ignore_errors=True)
    return True


def write_enrichment(repository: Any, dataset_id: int, source: str, existing: Any,
                     keyed: tuple[str, str, str, list[str]] | None, numeric: Any = (),
                     should_stop: Callable[[], bool] = lambda: False) -> bool:
    """Write the fields of an enrichment source (TMA Logs, Smart Orchestrator, CA Appendix) of a CDR in its side file
    (write_side_fields; ``keyed`` None removes them): ``existing``, its fields among the columns of the CDR now. Fields
    its copy still holds from before the side files are read from the side file once it has them; only those that no
    longer exist are dropped from the copy (change_copy_columns), the others staying in it unread."""
    dataset_id = int(dataset_id)
    cdr = _ready_cdrs_of(repository.db_path).get(dataset_id)
    if cdr is None:
        return False
    stored = {str(item[0]) for item in (read_raw_manifest(manifest_file(store_root(repository.db_path), cdr['kind'], dataset_id))
                                        or {}).get('columns') or []}
    if not write_side_fields(repository, dataset_id, source, keyed, numeric, should_stop):
        return False
    fields = set(keyed[3]) if keyed is not None else set()
    legacy = [str(column) for column in existing if str(column) in stored and str(column) not in fields]
    return not legacy or change_copy_columns(repository, dataset_id, drop=legacy, should_stop=should_stop)


def enrichment_in_copy_only(database_path: Any, kind: str, dataset_id: int, source: str, prefix: str) -> bool:
    """Whether the copy of a CDR still holds fields of an enrichment source written in it before the side files, without
    their side file: its source writes them again (in the side file, never rewriting the copy)."""
    root = store_root(database_path)
    raw = read_raw_manifest(manifest_file(root, kind, int(dataset_id))) or {}
    if not any(str(item[0]).startswith(prefix) for item in raw.get('columns') or []):
        return False
    return source not in side_sources(database_path, kind, int(dataset_id))


def _ready_cdrs_of(database_path: Any) -> dict[int, dict[str, Any]]:
    with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
        return _ready_cdrs(connection, ready_only=False)


def side_sources(database_path: Any, kind: str, dataset_id: int) -> dict[str, list[str]]:
    """The sources with a side file of a CDR and their fields."""
    try:
        index = json.loads((side_folder(store_root(database_path), kind, dataset_id) / SIDE_INDEX).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return {str(source): [str(item[0]) for item in (entry or {}).get('columns') or []] for source, entry in index.items()}


def replace_copy_rows(repository: Any, dataset_id: int, frame: pd.DataFrame,
                      make_table: Callable[[sqlite3.Connection, str, pd.DataFrame], None],
                      should_stop: Callable[[], bool] = lambda: False) -> bool:
    """Replace the rows of a CDR whose copy is its only store by ``frame`` in the copy itself, never through its table,
    when ``frame`` holds the same rows in the same order (as a mapping gives them: the rows of the CDR with some columns
    changed, added or left out). The columns whose values changed are typed as SQLite types them (written alone to a
    database in memory) and rewritten in the copy, the others kept as they are, in the order of ``frame``; its empty
    table is made again as writing ``frame`` makes it (``make_table(connection, table, frame)``: its CREATE TABLE and
    indexes) and its version goes up. Returns whether it did: not for a CDR whose table holds its rows or that a writer
    holds, nor for other rows (another number of them, or a copy whose row ids are not 1 to that number), nor when it
    stopped."""
    import duckdb
    from contextlib import closing

    dataset_id = int(dataset_id)
    database_path = repository.db_path
    table = f'dataset_rows_{dataset_id}'
    key = (_workspace_key(database_path), dataset_id)
    lock = _table_lock(key[0], key[1])
    with lock:
        if _held(key[0], key[1]):
            return False
        with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
            if dataset_id not in shadows(connection):
                return False
            cdr = _ready_cdrs(connection, ready_only=False).get(dataset_id)
        root = store_root(database_path)
        manifest = read_raw_manifest(manifest_file(root, cdr['kind'], dataset_id)) if cdr else None
        target = cdr_folder(root, cdr['kind'], dataset_id) if cdr else None
        # (The fields of its side files stay in them, the same rows keeping their row ids: never written in the copy.)
        side = set(side_columns_of(side_folder(root, cdr['kind'], dataset_id))) if cdr else set()
        if side:
            frame = frame[[column for column in frame.columns if str(column) not in side]]
        if manifest is None or not target.is_dir() or int(manifest.get('rows') or 0) != len(frame) or not len(frame):
            return False
        with duckdb.connect() as duck:
            if tuple(duck.execute(f'SELECT MIN({quote(ROWID)}), MAX({quote(ROWID)}) FROM read_parquet('
                                  f'{_sql_text(cdr_parts(root, cdr["kind"], dataset_id))})').fetchone()) != (1, len(frame)):
                return False
        columns = [str(column) for column in frame.columns]
        if any(column.casefold() in {ROWID, DATASET_ID, NR_MODE} or column.startswith((INT_PREFIX, REAL_PREFIX)) for column in columns):
            raise ValueError(f'The CDR {cdr["file_name"]} has a column named like the columns the copy adds.')
        types = dict(manifest['columns'])
        rows = frame.reset_index(drop=True)
        kept = [column for column in columns if column in types]
        before = read_cdr(database_path, cdr['kind'], dataset_id, kept) if kept else pd.DataFrame(index=range(len(rows)))
        changed = [column for column in columns if column not in types or not rows[column].equals(before[column])]
        del before
        if should_stop():
            return False
        # The changed columns as SQLite stores them when the rows are written: their types and their stored parts.
        changed_types: dict[str, str] = {}
        parts_frame = pd.DataFrame({ROWID: pd.Series(dtype='int64')})
        stored: list[tuple[str, str, str]] = []
        if changed:
            with closing(sqlite3.connect(':memory:')) as memory:
                rows[changed].to_sql('changed_rows', memory, index=False)
                changed_types = _column_types(memory, 'changed_rows', changed)
                stored = _stored_columns(changed, changed_types)
                values = list(zip(*memory.execute(f'SELECT rowid{"".join(", " + expression for _name, expression, _type in stored)} '
                                                  'FROM changed_rows ORDER BY rowid').fetchall()))
            parts_frame = pd.DataFrame({
                ROWID: pd.Series(values[0], dtype='int64'),
                **{name: pd.Series(column_values, dtype={'BIGINT': 'Int64', 'DOUBLE': 'float64'}.get(column_type, 'object'))
                   for (name, _expression, column_type), column_values in zip(stored, values[1:])},
            })
            del values
        new_types = {column: changed_types[column] if column in changed_types else types[column] for column in columns}
        needed, free = required_space(len(rows)), free_space(target.parent)
        if free < needed:
            raise NotEnoughSpace(needed, free)
        temporary = target.parent / f'.{dataset_id}.{os.getpid()}.rows.tmp'
        previous = target.parent / f'.{dataset_id}.{os.getpid()}.rows.old'
        shutil.rmtree(temporary, ignore_errors=True)
        temporary.mkdir(parents=True)
        selected = [f'p.{quote(part)}' for part in (ROWID, DATASET_ID, NR_MODE)]
        for column in columns:
            if column in changed_types:
                selected += [f'CAST(v.{quote(name)} AS {column_type}) AS {quote(name)}'
                             for name, _expression, column_type in stored if name == column or name in (INT_PREFIX + column, REAL_PREFIX + column)]
            else:
                selected += [f'p.{quote(part)}' for part in stored_parts([column], types)]
        duck = duckdb.connect(config={'memory_limit': '1GB', 'threads': 2})
        try:
            duck.register('changed_parts', parts_frame)
            # Part by part (each a range of row ids, see export_rows), so a CDR of any size is never held whole.
            for part in sorted(target.glob('*.parquet')):
                if should_stop():
                    shutil.rmtree(temporary, ignore_errors=True)
                    return False
                duck.execute(f'COPY (SELECT {", ".join(selected)} FROM read_parquet({_sql_text(part)}) p LEFT JOIN changed_parts v '
                             f'ON v.{quote(ROWID)} = p.{quote(ROWID)} ORDER BY p.{quote(ROWID)}) TO {_sql_text(temporary / part.name)} '
                             '(FORMAT parquet, COMPRESSION zstd)')
            written = int(duck.execute(f'SELECT COUNT(*) FROM read_parquet({_sql_text(temporary / "*.parquet")})').fetchone()[0])
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        finally:
            duck.close()
        if written != len(rows):
            shutil.rmtree(temporary, ignore_errors=True)
            raise RuntimeError(f'The new copy of CDR {dataset_id} does not have the rows of its copy.')
        copies = copies_lock(root)
        while not copies.acquire(timeout=1):
            if should_stop():
                shutil.rmtree(temporary, ignore_errors=True)
                return False
        swapped = False
        try:
            with repository.connection() as connection:
                _as_it_is(connection)
                connection.execute('BEGIN IMMEDIATE')
                # The table is empty: it is made again with the columns and declared types of the new rows.
                connection.execute(f'DROP TABLE IF EXISTS {quote(table)}')
                make_table(connection, table, frame)
                if _table_columns(connection, dataset_id) != columns:
                    raise RuntimeError(f'The table of CDR {dataset_id} and its new copy do not have the same columns.')
                side_types = side_columns_of(side_folder(root, cdr['kind'], dataset_id))
                for name in [name for name in side_types if name not in set(columns)]:
                    connection.execute(f'ALTER TABLE {quote(table)} ADD COLUMN {quote(name)} '
                                       f'{"REAL" if side_types[name][0] == "DOUBLE" else "TEXT"}')
                ensure_versions_table(connection)
                connection.execute(f'INSERT INTO {VERSIONS_TABLE} (dataset_id, version) VALUES (?, 1) '
                                   'ON CONFLICT(dataset_id) DO UPDATE SET version = version + 1', (dataset_id,))
                schema = table_schema(connection, dataset_id)
                cdr = _ready_cdrs(connection, ready_only=False).get(dataset_id) or cdr
                current = revision(cdr, columns, _versions(connection).get(dataset_id, 0))
                shutil.rmtree(previous, ignore_errors=True)
                os.replace(target, previous)
                os.replace(temporary, target)
                swapped = True
                _write_json(manifest_file(root, cdr['kind'], dataset_id), {
                    **manifest, 'file_name': cdr['file_name'], 'revision': current, 'rows': written, 'schema': schema,
                    'columns': [[column, new_types[column]] for column in columns],
                    'written_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                })
        except BaseException:
            if swapped:
                # The table did not change: the copy goes back as it was.
                shutil.rmtree(target, ignore_errors=True)
                os.replace(previous, target)
                _write_json(manifest_file(root, cdr['kind'], dataset_id), manifest)
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        finally:
            copies.release()
        shutil.rmtree(previous, ignore_errors=True)
    return True


def _empty_table(repository: Any, dataset_id: int) -> bool:
    """Empty the table of a CDR and list it among the shadows (whether it was there to empty)."""
    with repository.connection() as connection:
        _as_it_is(connection)
        connection.execute('BEGIN IMMEDIATE')
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                                  (f'dataset_rows_{dataset_id}',)).fetchone():
            return False
        # Emptying the table is no change of the CDR (and its dropped triggers make SQLite prepare again the
        # statements that read it).
        drop_change_triggers(connection, dataset_id)
        connection.execute(f'DELETE FROM {quote(f"dataset_rows_{dataset_id}")}')
        ensure_shadows_table(connection)
        connection.execute(f'INSERT OR REPLACE INTO {SHADOWS_TABLE} (dataset_id, emptied_at) VALUES (?, ?)',
                           (dataset_id, datetime.now(timezone.utc).isoformat(timespec='seconds')))
    return True


# ---------------------------------------------------------------------------------------------------------------------
# The copies become the only store of the CDRs of a workspace, and its database gives back the room of the rows.

# The share of free pages, and their size, from which the database of a workspace is compacted.
COMPACT_FREE_SHARE = 0.25
COMPACT_FREE_BYTES = 1024 ** 3


def move_rows_to_copies(repository: Any, step: Callable[[int, int], None] = lambda done, total: None) -> dict[str, int]:
    """Make the copies the only store of the CDRs of a workspace: the table of each CDR whose copy holds it as it is is
    emptied now (``step`` hears each), those of the others once copied in the background, and the combined table of each
    CDR type once the copies hold all its CDRs (here, or when the server is idle, see install_cdr_store). Returns how many
    CDR and combined tables it emptied."""
    if not only_copies(repository.db_path):
        repository.set_workspace_state(ONLY_COPIES_STATE_KEY, '1')
    tables = store_changes(repository.db_path)['tables']
    emptied = 0
    for position, dataset_id in enumerate(tables, start=1):
        step(position, len(tables))
        emptied += bool(drop_copied_table(repository, dataset_id))
    combined = sum(bool(empty_combined_table(repository, kind)) for kind in CDR_KINDS)
    return {'cdr_tables': emptied, 'combined_tables': combined}


def compact_database(repository: Any, starting: Callable[[], None] = lambda: None) -> dict[str, int] | None:
    """Give the disk back the room the emptied tables leave in the database of a workspace: VACUUM it when a quarter of
    it, and at least 1 GB, is free pages, and its disk has room for twice its used pages (VACUUM writes them to a
    temporary file beside the database, then through its WAL). Returns its size before and after (``skipped`` with the
    room it needs when the disk has too little), or None when it is not needed; ``starting`` hears it start. Writers of
    this process wait meanwhile."""
    from src.modules.core.repository import workspace_write_lock

    database_path = Path(str(repository.db_path)).resolve()
    with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
        page_size = int(connection.execute('PRAGMA page_size').fetchone()[0])
        pages = int(connection.execute('PRAGMA page_count').fetchone()[0])
        free = int(connection.execute('PRAGMA freelist_count').fetchone()[0])
    if free * page_size < COMPACT_FREE_BYTES or free < pages * COMPACT_FREE_SHARE:
        return None
    before, needed = pages * page_size, 2 * (pages - free) * page_size + FREE_SPACE_MARGIN
    if free_space(database_path.parent) < needed:
        return {'before': before, 'skipped': 1, 'needed': needed}
    starting()
    with workspace_write_lock(database_path):
        connection = sqlite3.connect(database_path, timeout=600, isolation_level=None)  # (only a SQLite file, see above)
        previous = connection.execute('PRAGMA temp_store_directory').fetchone()
        try:
            connection.execute(f'PRAGMA temp_store_directory = {_sql_text(str(database_path.parent))}')
            connection.execute('VACUUM')
            connection.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        finally:
            connection.execute(f'PRAGMA temp_store_directory = {_sql_text(str(previous[0]) if previous else "")}')
            connection.close()
    return {'before': before, 'after': database_path.stat().st_size}


# ---------------------------------------------------------------------------------------------------------------------
# The catalog: one view per CDR type over the copies of the CDRs the combined tables include.

# The key of ``included`` (see included_cdrs) with the Daily CDRs the views read only after a day (cdr_stage.row_windows).
WINDOWS_KEY = 'windows'


def _window_clauses(manifests: list[dict[str, Any]], value: Callable[[str], str], dataset_id: str) -> list[str]:
    """The conditions that leave out the tests of a Daily CDR up to the last day of the Weekly CDR read with it (its
    ``after_day``), on its start time column (``value``: the SQL of a column as text; ``dataset_id``: of the row)."""
    from src.modules.cdr.cdr_stage import START_COLUMNS

    clauses = []
    for manifest in manifests:
        if not (day := manifest.get('after_day')):
            continue
        columns = [column for column, _type in manifest['columns']]
        if start := next((found for name in START_COLUMNS if (found := resolve_column(columns, name))), None):
            clauses.append(f"NOT ({dataset_id} = {int(manifest['dataset_id'])} AND "
                           f"COALESCE(substr({value(start)}, 1, 10), '') <= {_sql_text(str(day)[:10])})")
    return clauses


def _view_sql(kind: str, manifests: list[dict[str, Any]], root: Path) -> str:
    view = quote(f'cdr_{kind}')
    if not manifests:
        return (f'CREATE VIEW {view} AS SELECT CAST(NULL AS BIGINT) AS dataset_id, CAST(NULL AS BIGINT) AS source_row_id, '
                'CAST(NULL AS VARCHAR) AS "NR_Mode" WHERE false')
    types: dict[str, set[str]] = {}
    names: dict[str, str] = {}
    companions: set[str] = set()
    for manifest in manifests:
        for column, column_type in manifest['columns']:
            identity = column.casefold()
            names.setdefault(identity, column)
            types.setdefault(identity, set()).add('VARCHAR' if column_type.startswith('MIXED:') else
                                                  'DOUBLE' if column_type == 'DOUBLE:I' else column_type)
            if column_type.startswith('MIXED:'):
                companions.update(prefix + column for prefix, part in ((INT_PREFIX, 'I'), (REAL_PREFIX, 'R'))
                                  if part in column_type)
    nr_mode = names.pop('nr_mode', None)
    # The view names its own dataset and row id columns.
    for identity in ('dataset_id', 'source_row_id'):
        names.pop(identity, None)
    for identity in ('nr_mode', 'dataset_id', 'source_row_id'):
        types.pop(identity, None)
    selected = [f'{quote(DATASET_ID)} AS dataset_id', f'{quote(ROWID)} AS source_row_id']
    for identity, column in names.items():
        column_types = types[identity]
        common = column_types.pop() if len(column_types) == 1 else ('DOUBLE' if column_types <= {'BIGINT', 'DOUBLE'} else 'VARCHAR')
        parts = [f'CAST({quote(name)} AS VARCHAR)' for name in (INT_PREFIX + column, REAL_PREFIX + column) if name in companions]
        value = f'COALESCE({quote(column)}, {", ".join(parts)})' if parts else quote(column)
        selected.append(f'CAST({value} AS {common}) AS {quote(column)}')
    # The NR Mode of a row: the CDR's own NR Mode column, or the NR Mode of the CDR.
    selected.append(f'COALESCE(CAST({quote(nr_mode)} AS VARCHAR), {quote(NR_MODE)}) AS "NR_Mode"' if nr_mode
                    else f'{quote(NR_MODE)} AS "NR_Mode"')
    windows = _window_clauses(manifests, lambda column: f'CAST({quote(column)} AS VARCHAR)', quote(DATASET_ID))
    where = f' WHERE {" AND ".join(windows)}' if windows else ''
    return f'CREATE VIEW {view} AS SELECT {", ".join(selected)} FROM {_copies_source(kind, manifests, root)}{where}'


def _copies_source(kind: str, manifests: list[dict[str, Any]], root: Path, read: str = 'read_parquet') -> str:
    """The rows of the copies of several CDRs of a type as one relation: their files read together, or, when some has
    side files, each copy with its side files joined (copy_relation), all of them by name."""
    if not any(manifest.get('side') for manifest in manifests):
        files = ', '.join(_sql_text(cdr_parts(root, kind, manifest['dataset_id'])) for manifest in manifests)
        return (f'read_parquet([{files}], union_by_name = true)' if read == 'read_parquet'
                else f'read_parquet(ARRAY[{files}], union_by_name := true)')
    return '(' + ' UNION ALL BY NAME '.join(
        f'SELECT * FROM {copy_relation(root, kind, int(manifest["dataset_id"]), manifest)}' for manifest in manifests) + ')'


def _catalog_inputs(database_path: Any, included: dict[str, set[int]]) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """The copies each view reads and the signature of the catalog they make."""
    root = store_root(database_path)
    windows = {int(dataset_id): str(day) for dataset_id, day in (included.get(WINDOWS_KEY) or {}).items()}
    manifests = {kind: [{**manifest, **({'after_day': windows[dataset_id]} if dataset_id in windows else {})}
                        for dataset_id in sorted(included.get(kind, ()))
                        if (manifest := read_manifest(manifest_file(root, kind, dataset_id)))
                        and cdr_folder(root, kind, dataset_id).is_dir()] for kind in CDR_KINDS}
    signature = {'version': STORE_VERSION, 'root': str(root),
                 'cdrs': {kind: [[manifest['dataset_id'], manifest['revision'],
                                  *([side_stamp(root, kind, manifest['dataset_id'])] if manifest.get('side') else [])]
                                 for manifest in items]
                          for kind, items in manifests.items()}}
    if windows:
        # (Only when some Daily CDR is read after a day: the catalogs written before stay as they are.)
        signature['windows'] = {str(dataset_id): day for dataset_id, day in sorted(windows.items())}
    return manifests, signature


def catalog_outdated(database_path: Any, included: dict[str, set[int]]) -> bool:
    root = store_root(database_path)
    try:
        written = json.loads((root / CATALOG_STATE_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        written = None
    return (written != _catalog_inputs(database_path, included)[1] or not (root / CATALOG_FILE).is_file()
            or not (root / POSTGRES_VIEWS_FILE).is_file())


def write_catalog(database_path: Any, included: dict[str, set[int]]) -> bool:
    """Write the catalog when the copies it reads changed (or the workspace moved); returns whether it was written."""
    import duckdb

    if not catalog_outdated(database_path, included):
        return False
    root = store_root(database_path)
    manifests, signature = _catalog_inputs(database_path, included)
    # A workspace without CDRs gets its catalog with its first copy.
    if not any(manifests.values()) and not (root / CATALOG_FILE).is_file():
        return False
    state_path = root / CATALOG_STATE_FILE
    root.mkdir(parents=True, exist_ok=True)
    temporary = root / f'.{CATALOG_FILE}.{os.getpid()}.tmp'
    temporary.unlink(missing_ok=True)
    catalog = duckdb.connect(str(temporary))
    try:
        for kind in CDR_KINDS:
            catalog.execute(_view_sql(kind, manifests[kind], root))
    finally:
        catalog.close()
    os.replace(temporary, root / CATALOG_FILE)
    _write_json(root / POSTGRES_VIEWS_FILE, {
        'version': 1, 'signature': hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest(),
        'views': {f'cdr_{kind}': _postgres_view_sql(kind, manifests[kind]) for kind in CDR_KINDS},
    })
    _write_json(state_path, signature)
    return True


_POSTGRES_TYPES = {'BIGINT': 'bigint', 'DOUBLE': 'double precision', 'VARCHAR': 'text'}


def _postgres_view_sql(kind: str, manifests: list[dict[str, Any]]) -> str:
    """The SELECT of the view of a CDR type for PostgreSQL with pg_duckdb, as the catalog view (_view_sql) reads the
    copies: the dataset id and row id of each row, every column of the CDRs with one type (text when the CDRs give it
    text, or text and numbers), and the NR Mode of each row; the files under {root}."""
    def name(value: str) -> str:
        return '"' + value.replace('"', '""') + '"'

    def field(value: str) -> str:
        return "r['" + value.replace("'", "''") + "']"

    if not manifests:
        return 'SELECT NULL::bigint AS dataset_id, NULL::bigint AS source_row_id, NULL::text AS "NR_Mode" WHERE false'
    types: dict[str, set[str]] = {}
    names: dict[str, str] = {}
    companions: set[str] = set()
    for manifest in manifests:
        for column, column_type in manifest['columns']:
            identity = column.casefold()
            names.setdefault(identity, column)
            types.setdefault(identity, set()).add('VARCHAR' if column_type.startswith('MIXED:') else
                                                  'DOUBLE' if column_type == 'DOUBLE:I' else column_type)
            if column_type.startswith('MIXED:'):
                companions.update(prefix + column for prefix, part in ((INT_PREFIX, 'I'), (REAL_PREFIX, 'R')) if part in column_type)
    nr_mode = names.pop('nr_mode', None)
    for identity in ('dataset_id', 'source_row_id'):
        names.pop(identity, None)
    # The fields of side files (see side files): those of each source joined by CDR and row id, read from them as
    # every reader does (a copy holding one from before is not read).
    sources: dict[str, list[tuple[int, str]]] = {}
    side_names: dict[str, str] = {}
    for manifest in manifests:
        dataset_id = int(manifest['dataset_id'])
        for column, file in (manifest.get('side') or {}).items():
            source = Path(file).stem
            if (dataset_id, source) not in sources.setdefault(source, []):
                sources[source].append((dataset_id, source))
            side_names[column.casefold()] = source
    aliases = {source: f's{index}' for index, source in enumerate(sources)}

    def value_of(column: str) -> str:
        source = side_names.get(column.casefold())
        return field(column) if source is None else f"{aliases[source]}['" + column.replace("'", "''") + "']"

    selected = [f'{field(DATASET_ID)}::bigint AS dataset_id', f'{field(ROWID)}::bigint AS source_row_id']
    # PostgreSQL keeps 63 bytes of a name: two columns that start alike keep apart.
    taken = {'dataset_id', 'source_row_id', 'nr_mode'}
    for identity, column in names.items():
        column_types = types[identity]
        common = column_types.pop() if len(column_types) == 1 else ('DOUBLE' if column_types <= {'BIGINT', 'DOUBLE'} else 'VARCHAR')
        parts = [f'{field(other)}::text' for other in (INT_PREFIX + column, REAL_PREFIX + column) if other in companions]
        value = (f'COALESCE({value_of(column)}::text, {", ".join(parts)})' if parts
                 else f'({value_of(column)})::{_POSTGRES_TYPES[common]}' if column.casefold() in side_names
                 else f'{field(column)}::{_POSTGRES_TYPES[common]}')
        label, suffix = column.encode('utf-8')[:63].decode('utf-8', 'ignore'), 1
        while label.casefold() in taken:
            suffix += 1
            label = column.encode('utf-8')[:60].decode('utf-8', 'ignore') + f'_{suffix}'
        taken.add(label.casefold())
        selected.append(f'{value} AS {name(label)}')
    selected.append(f'COALESCE({field(nr_mode)}::text, {field(NR_MODE)}::text) AS "NR_Mode"' if nr_mode
                    else f'{field(NR_MODE)}::text AS "NR_Mode"')
    files = ', '.join("'{root}/" + f"{kind}/{int(manifest['dataset_id'])}/part-*.parquet'" for manifest in manifests)
    windows = _window_clauses(manifests, lambda column: f'{field(column)}::text', f'{field(DATASET_ID)}::bigint')
    where = f' WHERE {" AND ".join(windows)}' if windows else ''
    joins = ''.join(
        f" LEFT JOIN read_parquet(ARRAY[{', '.join(chr(39) + '{root}/' + f'{kind}/{dataset_id}{SIDE_SUFFIX}/{source}.parquet' + chr(39) for dataset_id, source in items)}], "
        f"union_by_name := true) {aliases[source]} ON {aliases[source]}['{DATASET_ID}']::bigint = {field(DATASET_ID)}::bigint "
        f"AND {aliases[source]}['{ROWID}']::bigint = {field(ROWID)}::bigint"
        for source, items in sources.items())
    return f'SELECT {", ".join(selected)} FROM read_parquet(ARRAY[{files}], union_by_name := true) r{joins}{where}'



# ---------------------------------------------------------------------------------------------------------------------
# Copying in the background: one CDR at a time, after the other background work and while the server is idle.

_store_jobs: dict[str, dict[str, Any]] = {}
_store_jobs_guard = Lock()
# The CDR each workspace waits for disk space to copy, logged once in the App Events until it is copied.
_waiting_logged: dict[str, str] = {}


def _workspace_key(path: Any) -> str:
    return str(Path(str(path)).resolve())


def store_job(database_path: Any) -> dict[str, Any] | None:
    with _store_jobs_guard:
        job = _store_jobs.get(_workspace_key(database_path))
        return dict(job) if job else None


def included_cdrs(repository: Any) -> dict[str, Any]:
    """The ready CDRs of each type the combined tables include (Active), which the views read, and (WINDOWS_KEY) the
    Daily CDRs among them read only after a day."""
    from src.modules.cdr.cdr_stage import combined_inclusion

    from src.modules.cdr.cdr_stage import row_windows

    included: dict[str, Any] = {kind: set() for kind in CDR_KINDS}
    for dataset_id, item in combined_inclusion(repository).items():
        if item['included'] and item['kind'] in included:
            included[item['kind']].add(int(dataset_id))
    # The Daily CDRs read with the Weekly CDR before them give only their days after it (ticket #213).
    if windows := row_windows(repository):
        included[WINDOWS_KEY] = windows
    return included


def sync_step(repository: Any, included: Callable[[], dict[str, set[int]]], should_stop: Callable[[], bool],
              job: dict[str, Any]) -> bool:
    """Copy the next CDR that needs it (removing the copies of the CDRs that are gone first); returns whether more
    remain. The catalog follows once every copy is up to date."""
    changes = store_changes(repository.db_path)
    for orphan in changes['orphans']:
        if remove_copy(orphan):
            with _store_jobs_guard:
                job['removed'] += 1
    for dataset_id in changes['tables']:
        drop_copied_table(repository, dataset_id)
    pending = changes['pending']
    with _store_jobs_guard:
        job.update(total=max(job['total'], job['done'] + len(pending)))
    if pending:
        cdr = pending[0]
        with _store_jobs_guard:
            job.update(current=cdr['file_name'])
        key = _workspace_key(repository.db_path)
        try:
            manifest = write_cdr(repository, cdr, should_stop)
        except NotEnoughSpace as exc:
            with _store_jobs_guard:
                job.update(waiting=str(exc))
                first = _waiting_logged.get(key) != cdr['file_name']
                _waiting_logged[key] = cdr['file_name']
            if first:
                repository.try_add_log('system', 'cdr_store_waiting_for_space', json.dumps({
                    'file': cdr['file_name'], 'needed_mb': exc.needed // 1024 ** 2, 'free_mb': exc.free // 1024 ** 2,
                }))
            return False
        if manifest is None:
            return False
        if only_copies(repository.db_path):
            drop_copied_table(repository, cdr['id'])
        with _store_jobs_guard:
            job.update(done=job['done'] + 1, waiting='')
            job['written'].append(cdr['file_name'])
            _waiting_logged.pop(key, None)
        # The next step copies the next CDR, or writes the catalog once none is left.
        return True
    if write_catalog(repository.db_path, included()):
        job['catalog'] = True
    return False


def start_store_sync(repository: Any, submit: Callable[[Callable[[], None]], Any],
                     included: Callable[[], dict[str, set[int]]], should_stop: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Queue the copy of the workspace's new or changed CDRs, unless it is already queued or running: one CDR per
    background task, so the other background work goes on between them."""
    key = _workspace_key(repository.db_path)
    with _store_jobs_guard:
        current = _store_jobs.get(key)
        if current and current['status'] in {'queued', 'processing'}:
            return dict(current)
        job = {'status': 'queued', 'queued_at': time.time(), 'started_at': None, 'finished_at': None, 'error': '',
               'done': 0, 'total': 0, 'current': '', 'waiting': '', 'written': [], 'removed': 0, 'catalog': False}
        _store_jobs[key] = job

    def finish(status: str, error: str = '') -> None:
        with _store_jobs_guard:
            # A copy that waits for disk space keeps the name of the CDR it waits to copy.
            job.update(status=status, error=error, finished_at=time.time(), current=job['current'] if job['waiting'] else '')
        if job['written'] or job['removed']:
            repository.try_add_log('system', 'cdr_store_synced', json.dumps({
                'written': job['written'], 'removed': job['removed'], 'catalog': job['catalog'],
                'seconds': round(time.time() - (job['started_at'] or time.time()), 1),
            }, ensure_ascii=False))

    def run() -> None:
        with _store_jobs_guard:
            job.update(status='processing', started_at=job['started_at'] or time.time())
        try:
            more = sync_step(repository, included, should_stop, job)
        except Exception as exc:  # The next idle period tries again.
            finish('failed', str(exc))
            return
        if more and not should_stop():
            submit(run)
        else:
            finish('waiting' if job['waiting'] else 'ready')

    submit(run)
    with _store_jobs_guard:
        return dict(job)


def store_tasks(database_path: Any, task_id: str) -> list[dict[str, Any]]:
    """The copy among the background tasks, while it runs, waits for disk space or failed."""
    job = store_job(database_path)
    if not job or (job['status'] == 'ready' and time.time() - (job['finished_at'] or 0) > 5):
        return []
    if job['status'] == 'ready' and not job['written']:
        return []
    if job['status'] == 'failed':
        detail = job['error']
    elif job['waiting']:
        detail = f"Waiting for free disk space to copy {job['current'] or 'the next CDR'}: {job['waiting']}"
    elif job['current']:
        detail = f"Copying {job['current']} ({job['done'] + 1} of {job['total']})"
    else:
        detail = 'Copying the new or changed CDRs to the columnar store'
    return [{
        'id': task_id, 'label': 'CDR columnar copy', 'detail': detail,
        'status': 'queued' if job['status'] == 'waiting' else job['status'],
        'progress': round(100 * job['done'] / job['total']) if job['total'] else None,
        'queued_at': job['queued_at'], 'started_at': job['started_at'], 'completed_at': job['finished_at'],
    }]


def queue_store_sync(repository: Any, scheduler: Any, should_stop: Callable[[], bool] = lambda: False) -> dict[str, Any] | None:
    """Copy the new or changed CDRs of a workspace after the other background work: when a CDR finishes processing and
    when the workspace is opened."""
    if not AUTOMATIC:
        return None
    return start_store_sync(repository, lambda run: scheduler.submit_ordered(run, priority=SYNC_PRIORITY),
                            lambda: included_cdrs(repository), should_stop)


def install_cdr_store(core: Any) -> None:
    """Copy the CDRs of the active workspace when the server is idle, and show the copy among the background tasks."""

    def active_repository() -> Any | None:
        workspace = core.active_workspace
        if not workspace:
            return None
        return core.Repository(workspace.database_path, global_db_path=core.repository.global_db_path,
                               workspace_registry_db_path=core.workspace_registry.registry_path)

    def combined_tables_busy(workspace_id: str) -> bool:
        with core.AUTO_CALCULATED_FIELD_JOBS_LOCK:
            return any(job.get('workspace_id') == workspace_id and job.get('status') in {'queued', 'processing'}
                       for job in core.AUTO_CALCULATED_FIELD_JOBS.values())

    def copy_when_idle() -> None:
        repository = active_repository()
        if repository is None or not AUTOMATIC:
            return
        job = store_job(repository.db_path)
        if job and job['status'] in {'queued', 'processing'}:
            return
        # The combined tables whose CDRs the copies all hold go, while no update of the combined tables runs.
        if only_copies(repository.db_path) and not combined_tables_busy(core.active_workspace.id):
            emptied = [kind for kind in CDR_KINDS if empty_combined_table(repository, kind)]
            if emptied:
                repository.try_add_log('system', 'cdr_store_combined_emptied', json.dumps({'kinds': emptied}))
        changes = store_changes(repository.db_path)
        if (changes['pending'] or changes['orphans'] or changes['tables']
                or catalog_outdated(repository.db_path, included_cdrs(repository))):
            queue_store_sync(repository, core.BACKGROUND_TASK_SCHEDULER, core.APP_SHUTTING_DOWN.is_set)

    def tasks(workspace: Any) -> list[dict[str, Any]]:
        return store_tasks(workspace.database_path, f'cdr-store:{workspace.id}')

    core.register_idle_task(copy_when_idle, STORE_IDLE_SECONDS)
    core.BACKGROUND_TASK_PROVIDERS.append(tasks)


# ---------------------------------------------------------------------------------------------------------------------
# Reading a copy back: the frame pandas.read_sql_query returns from the SQLite table of the CDR.

def _raw(database_path: Any, kind: str, dataset_id: int, columns: list[str], rowids: list[int] | None = None,
         rowid_range: tuple[int, int] | None = None, first: int | None = None) -> tuple[dict[str, tuple[str, Any]], int]:
    """The values of some physical columns of one CDR (its ``first`` rows, with it), in row id order, before pandas types
    them: for each column ('int', Int64 array), ('real', float64 array with NaN for no value), ('text', array of strings
    and None) or ('object', array of Python values of several types), and the number of rows."""
    import duckdb

    root = store_root(database_path)
    manifest = read_manifest(manifest_file(root, kind, dataset_id))
    if manifest is None or not cdr_folder(root, kind, dataset_id).is_dir():
        raise LookupError(f'The columnar copy of CDR {dataset_id} is not ready.')
    # The columns of the CDR, and those the copy adds.
    types = {**dict(manifest['columns']), ROWID: 'BIGINT', DATASET_ID: 'BIGINT', NR_MODE: 'VARCHAR'}
    missing = [column for column in columns if column not in types]
    if missing:
        raise KeyError(f'The CDR {dataset_id} has no column {missing[0]}.')
    wanted = list(dict.fromkeys(columns))
    parts = [quote(column) for column in stored_parts(wanted, types)]
    # (With the fields of its side files among those wanted, joined by row id.)
    source = copy_relation(root, kind, dataset_id, manifest, wanted)
    duck = duckdb.connect()
    try:
        where = ''
        if rowids is not None:
            if len(rowids) <= 50:
                # (A few rows named in the query: only the groups of rows of the files that hold them are read.)
                where = f'WHERE {quote(ROWID)} IN ({", ".join(str(int(rowid)) for rowid in rowids) or "NULL"})'
            else:
                duck.register('wanted', pd.DataFrame({'rowid': pd.Series(list(rowids), dtype='int64')}))
                where = f'WHERE {quote(ROWID)} IN (SELECT rowid FROM wanted)'
        elif rowid_range is not None:
            where = f'WHERE {quote(ROWID)} > {int(rowid_range[0])} AND {quote(ROWID)} <= {int(rowid_range[1])}'
        raw = duck.execute(f'SELECT {", ".join(parts) or quote(ROWID)} FROM {source} {where} '
                           f'ORDER BY {quote(ROWID)}{f" LIMIT {int(first)}" if first is not None else ""}').df()
    finally:
        duck.close()
    return copy_values(raw, wanted, types), len(raw)


_TEXT_VALUES: dict[tuple[Any, ...], list[Any]] = {}
_TEXT_VALUES_LOCK = Lock()
# The distinct values read from the copy of a CDR are also kept beside it on disk, so that a restart does not read every
# copy again (the Test filters of Scoring read every CDR of the NR Mode: minutes after each restart, 2026-12-01).
VALUES_CACHE_FILE = 'distinct-values.json'


def _disk_values(root: Path, kind: str, dataset_id: int, name: str, revision: int) -> list[Any] | None:
    try:
        stored = json.loads((cdr_folder(root, kind, dataset_id) / VALUES_CACHE_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(stored, dict) or stored.get('revision') != revision:
        return None
    values = (stored.get('values') or {}).get(name)
    return values if isinstance(values, list) else None


def _keep_disk_values(root: Path, kind: str, dataset_id: int, name: str, revision: int, values: list[Any]) -> None:
    path = cdr_folder(root, kind, dataset_id) / VALUES_CACHE_FILE
    try:
        stored = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        stored = {}
    if not isinstance(stored, dict) or stored.get('revision') != revision:
        stored = {'revision': revision, 'values': {}}
    stored.setdefault('values', {})[name] = values
    try:
        _write_json(path, stored)
    except OSError:
        pass  # (Read again next time.)


def _values_revision(path: Path, manifest: dict[str, Any], columns: Any) -> int:
    """What values read from the copy of a CDR depend on: its manifest, and the side files of the columns read from
    them (the time each was written; 0 when none is)."""
    revision = path.stat().st_mtime_ns
    side = manifest.get('side') or {}
    files = {side[name] for name in ([columns] if isinstance(columns, str) else columns) if name in side}
    for file in sorted(files):
        revision = max(revision, Path(file).stat().st_mtime_ns)
    return revision


def distinct_texts(database_path: Any, kind: str, dataset_id: int, column: str) -> list[str] | None:
    """The distinct values of a text column of the copy of a CDR (trimmed, without empty ones, in alphabetical order),
    kept until the copy changes; None when the copy is not ready or does not keep the column as text."""
    import duckdb

    root = store_root(database_path)
    path = manifest_file(root, kind, dataset_id)
    manifest = read_manifest(path)
    if manifest is None or not cdr_folder(root, kind, dataset_id).is_dir() or dict(manifest['columns']).get(column) != 'VARCHAR':
        return None
    try:
        key = (str(root), kind, int(dataset_id), column, _values_revision(path, manifest, column))
    except OSError:
        return None
    with _TEXT_VALUES_LOCK:
        if key in _TEXT_VALUES:
            return list(_TEXT_VALUES[key])
    values = _disk_values(root, kind, dataset_id, f'texts:{column}', key[-1])
    if values is None:
        text = f'TRIM({quote(column)})'
        with duckdb.connect(config={'threads': 2, 'memory_limit': '1GB'}) as duck:
            rows = duck.execute(f"SELECT DISTINCT {text} FROM {copy_relation(root, kind, dataset_id, manifest, [column])} "
                                f"WHERE {quote(column)} IS NOT NULL AND {text} <> ''").fetchall()
        values = sorted((str(row[0]) for row in rows), key=lambda value: (value.casefold(), value))
        _keep_disk_values(root, kind, dataset_id, f'texts:{column}', key[-1], values)
    with _TEXT_VALUES_LOCK:
        if len(_TEXT_VALUES) > 2048:
            _TEXT_VALUES.clear()
        _TEXT_VALUES[key] = values
    return list(values)


def distinct_combinations(database_path: Any, kind: str, dataset_id: int, columns: list[str]) -> list[tuple[str, ...]] | None:
    """The distinct combinations of text columns of the copy of a CDR (each value trimmed, '' for none), kept until the
    copy changes; None when the copy is not ready or does not keep every column as text."""
    import duckdb

    root = store_root(database_path)
    path = manifest_file(root, kind, dataset_id)
    manifest = read_manifest(path)
    types = dict(manifest['columns']) if manifest else {}
    if manifest is None or not cdr_folder(root, kind, dataset_id).is_dir() or any(types.get(column) != 'VARCHAR' for column in columns):
        return None
    try:
        key = ('combinations', str(root), kind, int(dataset_id), tuple(columns), _values_revision(path, manifest, columns))
    except OSError:
        return None
    with _TEXT_VALUES_LOCK:
        if key in _TEXT_VALUES:
            return list(_TEXT_VALUES[key])
    name = 'combinations:' + '|'.join(columns)
    stored = _disk_values(root, kind, dataset_id, name, key[-1])
    if stored is not None:
        values = [tuple(str(value) for value in row) for row in stored]
    else:
        texts = ', '.join(f"TRIM(COALESCE({quote(column)}, ''))" for column in columns)
        with duckdb.connect(config={'threads': 2, 'memory_limit': '1GB'}) as duck:
            rows = duck.execute(f"SELECT DISTINCT {texts} FROM {copy_relation(root, kind, dataset_id, manifest, columns)}").fetchall()
        values = sorted((tuple(str(value) for value in row) for row in rows), key=lambda row: tuple(item.casefold() for item in row))
        _keep_disk_values(root, kind, dataset_id, name, key[-1], [list(row) for row in values])
    with _TEXT_VALUES_LOCK:
        if len(_TEXT_VALUES) > 2048:
            _TEXT_VALUES.clear()
        _TEXT_VALUES[key] = values
    return list(values)


def stored_parts(columns: list[str], types: dict[str, str]) -> list[str]:
    """The columns of a copy that hold ``columns``: each, and its integer and real companions."""
    parts = []
    for column in columns:
        parts.append(column)
        if types[column].startswith('MIXED:'):
            parts.extend(prefix + column for prefix, part in ((INT_PREFIX, 'I'), (REAL_PREFIX, 'R')) if part in types[column])
        elif types[column] == 'DOUBLE:I':
            parts.append(INT_PREFIX + column)
    return parts


def copy_values(raw: pd.DataFrame, wanted: list[str], types: dict[str, str]) -> dict[str, tuple[str, Any]]:
    """The values of ``wanted`` columns of a frame DuckDB read from a copy (with their companions, see stored_parts),
    as _raw gives them."""
    values: dict[str, tuple[str, Any]] = {}
    for column in wanted:
        column_type = types[column]
        if column_type == 'BIGINT':
            values[column] = ('int', raw[column].astype('Int64'))
        elif column_type == 'DOUBLE':
            values[column] = ('real', raw[column].astype('float64').to_numpy())
        elif column_type == 'DOUBLE:I':
            # The reals, and the integers as integers, in one column of Python values.
            # (A copy: pandas 3 gives the array of a column read-only.)
            numbers = raw[column].astype(object).to_numpy(copy=True)
            integers = raw[INT_PREFIX + column]
            present = integers.notna().to_numpy()
            numbers[present] = [int(number) for number in integers[present]]
            numbers[pd.isna(numbers)] = None
            values[column] = ('object', numbers)
        elif column_type.startswith('MIXED:'):
            # The text, integers and reals of the column back in one column of Python values.
            mixed = raw[column].astype(object).to_numpy(copy=True)
            for prefix, part, cast in ((INT_PREFIX, 'I', int), (REAL_PREFIX, 'R', float)):
                if part in column_type:
                    numbers = raw[prefix + column]
                    present = numbers.notna().to_numpy()
                    mixed[present] = [cast(number) for number in numbers[present]]
            mixed[pd.isna(mixed)] = None
            values[column] = ('object', mixed)
        else:
            text_values = raw[column].astype(object).to_numpy(copy=True)
            text_values[pd.isna(text_values)] = None
            values[column] = ('text', text_values)
    return values


def _python_values(part: tuple[str, Any]) -> Any:
    """A raw column as an array of the Python values SQLite gives (None for no value)."""
    tag, values = part
    if tag == 'int':
        return values.to_numpy(dtype=object, na_value=None)
    if tag == 'real':
        result = values.astype(object)
        result[pd.isna(values)] = None
        return result
    return values


def _typed(parts: list[tuple[str, Any]], length: int) -> Any:
    """Columns of several CDRs as one column typed as pandas.read_sql_query types the values of all of them: no value at
    all gives objects (None), integers alone int64 (float64 with a missing value), numbers float64, anything else
    objects with the Python type of each value."""
    from pandas.core.internals.construction import convert_object_array

    tags = {tag for tag, _values in parts}
    if tags <= {'int', 'real'} and parts:
        numbers = pd.concat([pd.Series(values, dtype='Int64' if tag == 'int' else 'float64') for tag, values in parts],
                            ignore_index=True)
        if numbers.isna().all():
            return np.full(length, None, dtype=object)
        if tags == {'int'} and not numbers.isna().any():
            return numbers.astype('int64').to_numpy()
        return numbers.astype('float64').to_numpy()
    values = np.concatenate([_python_values(part) for part in parts]) if parts else np.empty(0, dtype=object)
    if all(value is None for value in values):
        return np.full(length, None, dtype=object)
    return convert_object_array([values.astype(object)], dtype=None, coerce_float=True)[0]


def read_cdr(database_path: Any, kind: str, dataset_id: int, columns: list[str], *,
             rowids: list[int] | None = None) -> pd.DataFrame:
    """The columns of one CDR as ``pandas.read_sql_query`` returns them from its SQLite table in row id order (only the
    rows ``rowids`` when given): the same values, with the same Python types and dtypes."""
    values, length = _raw(database_path, kind, dataset_id, columns, rowids)
    return pd.DataFrame({column: _typed([values[column]], length) for column in columns}, columns=list(columns),
                        index=range(length))


def cdr_columns(database_path: Any, kind: str, dataset_id: int, columns: list[str]) -> dict[str, Any]:
    """The Python values sqlite3 gives for ``columns`` of every row of one CDR, read from its copy: an array per column, in
    row id order."""
    values, _length = _raw(database_path, kind, dataset_id, columns)
    return {column: _python_values(values[column]) for column in dict.fromkeys(columns)}


def coalesced_frame(database_path: Any, kind: str, dataset_id: int, outputs: list[tuple[str, list[str]]],
                    required: list[str]) -> pd.DataFrame:
    """The frame ``pandas.read_sql_query`` gives for ``SELECT COALESCE(<columns>) AS <alias>, ... FROM dataset_rows_<id>
    WHERE <alias> IS NOT NULL AND ...`` (the ``required`` aliases; an alias of no column is NULL), read from the copy of the
    CDR: the same rows, in row id order, with the same values and types."""
    from pandas.io.sql import _wrap_result

    physical = list(dict.fromkeys(column for _alias, columns in outputs for column in columns))
    if physical:
        values = cdr_columns(database_path, kind, dataset_id, physical)
        length = len(values[physical[0]])
    else:
        values, length = {}, int((read_manifest(manifest_file(store_root(database_path), kind, dataset_id)) or {}).get('rows') or 0)
    results: dict[str, np.ndarray] = {}
    for alias, columns in outputs:
        merged = np.full(length, None, dtype=object)
        for column in columns:
            # The first column with a value, as COALESCE takes it.
            empty = np.fromiter((value is None for value in merged), dtype=bool, count=length)
            merged[empty] = np.asarray(values[column], dtype=object)[empty]
        results[alias] = merged
    kept = np.ones(length, dtype=bool)
    for alias in required:
        kept &= np.fromiter((value is not None for value in results[alias]), dtype=bool, count=length)
    aliases = [alias for alias, _columns in outputs]
    return _wrap_result(list(zip(*(results[alias][kept].tolist() for alias in aliases))), aliases)


def rows_by_rowid(database_path: Any, kind: str, dataset_id: int, columns: list[str], rowids: Any) -> dict[int, tuple[Any, ...]]:
    """The Python values sqlite3 gives for ``columns`` of the rows ``rowids`` of one CDR, read from its copy, by row id (the
    row ids it does not have are left out)."""
    wanted = sorted({int(rowid) for rowid in rowids})
    values, length = _raw(database_path, kind, dataset_id, [ROWID, *columns], wanted)
    found = [_python_values(values[column]) for column in [ROWID, *columns]]
    return {int(found[0][index]): tuple(column[index] for column in found[1:]) for index in range(length)}


def fresh_rows_by_rowid(database_path: Any, dataset_id: int, columns: list[str], rowids: Any) -> dict[int, tuple[Any, ...]] | None:
    """``rows_by_rowid`` when the copy of the CDR holds its rows as they are now; None otherwise."""
    kind = fresh_kind(database_path, dataset_id)
    return rows_by_rowid(database_path, kind, dataset_id, columns, rowids) if kind else None


def resolve_column(existing: Any, requested: str) -> str | None:
    """The column of a table a requested name reads, as the CDR tables resolve it: the same name, else the same name in
    another case, else the same name with other separators (see Repository._resolve_dataset_row_column_name)."""
    from src.modules.cdr.column_names import column_identity

    existing = set(existing)
    if requested in existing:
        return requested
    lowered = str(requested).strip().lower()
    case_matches = [column for column in existing if str(column).strip().lower() == lowered]
    if case_matches:
        return next((column for column in case_matches if column == lowered), None) or sorted(case_matches)[0]
    identity = column_identity(requested)
    matches = [column for column in existing if column_identity(column) == identity]
    return sorted(matches)[0] if matches else None


def read_cdrs(database_path: Any, kind: str, dataset_ids: Any, columns: list[str], *,
              existing_columns: Any = None) -> pd.DataFrame:
    """The rows of some CDRs of one type as ``pandas.read_sql_query`` returns them from their combined table with
    ``SELECT <column> AS <requested> ... WHERE dataset_id IN (...)``: CDR after CDR by dataset id and row, each requested
    name resolved among ``existing_columns`` (the columns of the combined table; by default those of the CDRs) and read
    from the column of each CDR with the same identity, ``NR_Mode`` from the CDR when it has no such column,
    ``dataset_id`` and ``source_row_id`` from the copy, typed over every CDR as one result."""
    from src.modules.cdr.column_names import column_identity

    root = store_root(database_path)
    ids = sorted({int(item) for item in dataset_ids})
    manifests = {dataset_id: read_manifest(manifest_file(root, kind, dataset_id)) for dataset_id in ids}
    if any(manifest is None for manifest in manifests.values()):
        raise LookupError(f'The columnar copy of a CDR of {sorted(i for i, m in manifests.items() if m is None)} is not ready.')
    if existing_columns is None:
        existing_columns = {column for manifest in manifests.values() for column, _type in manifest['columns']}
    existing_columns = set(existing_columns) | {'dataset_id', 'source_row_id', 'NR_Mode'}
    selected = [(requested, physical) for requested in columns
                if (physical := resolve_column(existing_columns, requested)) is not None]
    parts: dict[str, list[tuple[str, Any]]] = {requested: [] for requested, _physical in selected}
    total = 0
    for dataset_id in ids:
        manifest = manifests[dataset_id]
        # Each combined column takes its values from the column of the CDR with the same identity (the last one).
        lookup = {column_identity(column): column for column, _type in manifest['columns']}
        sources = {requested: lookup.get(column_identity(physical)) for requested, physical in selected}
        wanted = [source for requested, source in sources.items()
                  if source and column_identity(requested) not in {'datasetid', 'sourcerowid'}]
        nr_mode = next((physical for requested, physical in selected if column_identity(physical) == 'nrmode'), None)
        values, length = _raw(database_path, kind, dataset_id, [*wanted, ROWID, NR_MODE])
        for requested, physical in selected:
            identity = column_identity(physical)
            if identity == 'datasetid':
                parts[requested].append(('int', pd.Series([dataset_id] * length, dtype='Int64')))
            elif identity == 'sourcerowid':
                parts[requested].append(values[ROWID])
            elif physical == nr_mode and sources[requested] is None:
                parts[requested].append(values[NR_MODE])
            elif sources[requested] is not None:
                parts[requested].append(values[sources[requested]])
            else:
                parts[requested].append(('object', np.full(length, None, dtype=object)))
        total += length
    return pd.DataFrame({requested: _typed(parts[requested], total) for requested, _physical in selected},
                        columns=[requested for requested, _physical in selected], index=range(total))


def copied_rows(database_path: Any, dataset_id: int) -> int:
    """How many rows the copy of a CDR holds (0 without a copy)."""
    with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
        row = connection.execute('SELECT dataset_kind FROM dataset_profiles WHERE dataset_id = ?', (int(dataset_id),)).fetchone()
    kind = str(row[0] or '').casefold() if row else ''
    manifest = read_manifest(manifest_file(store_root(database_path), kind, int(dataset_id))) if kind in CDR_KINDS else None
    return int(manifest['rows']) if manifest else 0


def fresh_kind(database_path: Any, dataset_id: int) -> str | None:
    """The type of a CDR whose copy holds its rows as they are now (None when it has no such copy)."""
    if int(dataset_id) not in fresh_copies(database_path, [dataset_id]):
        return None
    with closing(workspace_store.connect(database_path, timeout=30)) as connection, connection:
        row = connection.execute('SELECT dataset_kind FROM dataset_profiles WHERE dataset_id = ?', (int(dataset_id),)).fetchone()
    return str(row[0]).casefold() if row else None


def _plan_hint(connection: sqlite3.Connection, table: str, query: str, params: Any) -> str | None:
    """How SQLite reads ``table`` for ``query``: 'NOT INDEXED' for a scan in row id order, 'INDEXED BY <index>' for one
    index (rows in its order), or None for any other plan."""
    import re

    details = [str(row[3]) for row in connection.execute(f'EXPLAIN QUERY PLAN {query}', list(params)).fetchall()]
    own = [detail for detail in details if re.search(rf'\b(SCAN|SEARCH) {re.escape(table)}\b', detail)]
    if len(own) != 1:
        return None
    if re.fullmatch(rf'SCAN {re.escape(table)}', own[0]):
        return 'NOT INDEXED'
    match = re.fullmatch(rf'SEARCH {re.escape(table)} USING (?:COVERING )?INDEX (\S+) \(.*\)', own[0])
    return f'INDEXED BY {quote(match.group(1))}' if match else None


def _plan_rowids(database_path: Any, kind: str, dataset_id: int, query: str, where: str, params: Any,
                 filter_columns: Any) -> list[int] | None:
    """The row ids ``query`` (a SELECT on ``dataset_rows_<id>`` with ``where``) reads on the workspace database, in the
    order it reads them, found on the copy: SQLite evaluates the WHERE (its subqueries reading the workspace database,
    attached read-only) on a table in memory holding only ``filter_columns``, forced into the plan of the workspace
    database (the same expression index, or a scan). None when that plan is not one index or a scan, or the WHERE reads
    a column it was not given."""
    table = f'dataset_rows_{int(dataset_id)}'
    if workspace_store.in_postgresql(database_path):
        # A workspace in PostgreSQL: SQLite plans and evaluates the WHERE on a database in memory with the tables of the
        # workspace it reads (the table of the CDR empty, with its indexes), as on the file of the workspace.
        source = f'file:dta_plan_{uuid4().hex}?mode=memory&cache=shared'
        try:
            keeper = workspace_store.sqlite_mirror(database_path, [table], [where], target=source)
        except sqlite3.Error:
            return None
        try:
            return _plan_rowids_from(source, database_path, kind, dataset_id, table, query, where, params, filter_columns)
        finally:
            keeper.close()
    return _plan_rowids_from(f'file:{Path(str(database_path)).resolve()}?mode=ro', database_path, kind, dataset_id, table,
                             query, where, params, filter_columns)


def _plan_rowids_from(source: str, database_path: Any, kind: str, dataset_id: int, table: str, query: str, where: str,
                      params: Any, filter_columns: Any) -> list[int] | None:
    """_plan_rowids on the SQLite database ``source`` (a URI) holding the tables of the workspace."""
    with closing(sqlite3.connect(source, uri=True, timeout=30)) as workspace, workspace:
        hint = _plan_hint(workspace, table, query, params)
        index_sql = None
        if hint and hint.startswith('INDEXED BY'):
            index_sql = workspace.execute("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?",
                                          (hint[len('INDEXED BY '):].strip('"').replace('""', '"'),)).fetchone()
            index_sql = index_sql[0] if index_sql else None
    if hint is None or (hint.startswith('INDEXED BY') and not index_sql):
        return None
    filters = list(dict.fromkeys(filter_columns))
    order_keys = _index_columns(index_sql, table) if index_sql else []
    if order_keys is not None and not re.search(r'\b(_?_?rowid|oid|_rowid_)\b', str(where), re.IGNORECASE):
        try:
            return _plan_rowids_by_combination(source, table, *_filter_combinations(database_path, kind, dataset_id, filters),
                                               filters, where, params, order_keys)
        except sqlite3.OperationalError:
            return None
    values, _length = _raw(database_path, kind, dataset_id, [ROWID, *filters])
    memory = sqlite3.connect('file::memory:', uri=True)
    try:
        memory.execute('ATTACH DATABASE ? AS workspace', (source,))
        memory.execute(f'CREATE TABLE main.{quote(table)} ({quote(ROWID)} INTEGER PRIMARY KEY'
                       + ''.join(f', {quote(column)}' for column in filters) + ')')
        memory.executemany(f'INSERT INTO main.{quote(table)} VALUES ({", ".join("?" * (len(filters) + 1))})',
                           zip(*(_python_values(values[column]) for column in [ROWID, *filters])))
        if index_sql:
            memory.execute(index_sql)
        return [row[0] for row in memory.execute(f'SELECT {quote(ROWID)} FROM main.{quote(table)} {hint} WHERE {where}',
                                                  list(params)).fetchall()]
    except sqlite3.OperationalError:
        return None
    finally:
        memory.close()


def _index_columns(index_sql: str, table: str) -> list[str] | None:
    """The expressions of the columns of ``CREATE INDEX ... ON <table>(<columns>)``, in their order; None for an index
    whose order they do not tell alone (a partial index, a collation or a descending column)."""
    match = re.match(rf'\s*CREATE\s+(?:UNIQUE\s+)?INDEX\s+.+?\s+ON\s+(?:"?{re.escape(table)}"?)\s*\((.*)\)\s*$',
                     str(index_sql), re.IGNORECASE | re.DOTALL)
    if not match or re.search(r'\b(COLLATE|DESC|WHERE)\b', match.group(1), re.IGNORECASE):
        return None
    columns, depth, current, quoted = [], 0, '', None
    for character in match.group(1):
        if quoted:
            quoted = None if character == quoted else quoted
        elif character in '"\'`[':
            quoted = ']' if character == '[' else character
        elif character == '(':
            depth += 1
        elif character == ')':
            depth -= 1
        elif character == ',' and depth == 0:
            columns.append(current.strip())
            current = ''
            continue
        current += character
    columns.append(current.strip())
    return [re.sub(r'\s+ASC\s*$', '', column, flags=re.IGNORECASE) for column in columns if column]


def _filter_combinations(database_path: Any, kind: str, dataset_id: int, columns: list[str]):
    """The row ids of a CDR in row id order, the combination of values of ``columns`` of each row (0, 1...), and the
    values of each combination (for each column, its Python values as SQLite gives them), worked out by DuckDB on the
    copy without making a Python value of every row."""
    import duckdb

    root = store_root(database_path)
    manifest = read_manifest(manifest_file(root, kind, dataset_id))
    if manifest is None or not cdr_folder(root, kind, dataset_id).is_dir():
        raise LookupError(f'The columnar copy of CDR {dataset_id} is not ready.')
    types = {**dict(manifest['columns']), ROWID: 'BIGINT', DATASET_ID: 'BIGINT', NR_MODE: 'VARCHAR'}
    missing = [column for column in columns if column not in types]
    if missing:
        raise KeyError(f'The CDR {dataset_id} has no column {missing[0]}.')
    # A value is the tuple of its parts (a column and its integer and real companions).
    parts = [quote(part) for part in stored_parts(list(columns), types)]
    source = copy_relation(root, kind, dataset_id, manifest, columns)
    duck = duckdb.connect()
    try:
        if not parts:
            rowids = duck.execute(f'SELECT {quote(ROWID)} FROM {source} ORDER BY {quote(ROWID)}').fetchnumpy()[ROWID]
            return np.asarray(rowids, dtype=np.int64), np.zeros(len(rowids), dtype=np.int64), []
        listed = ', '.join(parts)
        duck.execute(f'CREATE TEMP TABLE combinations AS SELECT row_number() OVER () - 1 AS "__combination", * '
                     f'FROM (SELECT DISTINCT {listed} FROM {source})')
        distinct = duck.execute(f'SELECT {listed} FROM combinations ORDER BY "__combination"').df()
        rows = duck.execute(
            f'SELECT p.{quote(ROWID)} AS rowid, c."__combination" AS combination FROM {source} p '
            f'JOIN combinations c ON ' + ' AND '.join(f'p.{part} IS NOT DISTINCT FROM c.{part}' for part in parts)
            + f' ORDER BY p.{quote(ROWID)}').fetchnumpy()
    finally:
        duck.close()
    values = copy_values(distinct, list(columns), types)
    return (np.asarray(rows['rowid'], dtype=np.int64), np.asarray(rows['combination'], dtype=np.int64),
            [_python_values(values[column]) for column in columns])


def _plan_rowids_by_combination(source: str, table: str, rowids: Any, combination: Any, columns: list[Any],
                                filters: list[str], where: str, params: Any, order_keys: list[str]) -> list[int]:
    """_plan_rowids from the distinct combinations of the filter columns (see _filter_combinations): the WHERE of a row
    (and the key of the index it is read through) only depends on its values of those columns, so SQLite evaluates each
    combination once instead of each row. The rows are those whose combination it keeps, in row id order, or in the
    order of the index (its key, then the row id) when the plan reads one."""
    if not len(rowids):
        return []
    count = int(combination.max()) + 1
    memory = sqlite3.connect('file::memory:', uri=True)
    try:
        memory.execute('ATTACH DATABASE ? AS workspace', (source,))
        memory.execute(f'CREATE TABLE main.{quote(table)} ({quote(ROWID)} INTEGER PRIMARY KEY'
                       + ''.join(f', {quote(column)}' for column in filters) + ')')
        memory.executemany(f'INSERT INTO main.{quote(table)} VALUES ({", ".join("?" * (len(filters) + 1))})',
                           ((index, *(column[index] for column in columns)) for index in range(count)))
        kept = np.zeros(count, dtype=bool)
        kept[[row[0] for row in memory.execute(f'SELECT {quote(ROWID)} FROM main.{quote(table)} WHERE {where}',
                                               list(params)).fetchall()]] = True
        rank = np.zeros(count, dtype=np.int64)
        if order_keys:
            for index, key_rank in memory.execute(
                    f'SELECT {quote(ROWID)}, DENSE_RANK() OVER (ORDER BY {", ".join(order_keys)}) FROM main.{quote(table)}'):
                rank[index] = key_rank
    finally:
        memory.close()
    rows = np.flatnonzero(kept[combination])
    order = np.lexsort((rowids[rows], rank[combination[rows]]))
    return rowids[rows[order]].tolist()


def query_cdr(database_path: Any, kind: str, dataset_id: int, selected: list[tuple[str, str]], where: str = '',
              params: Any = (), filter_columns: Any = ()) -> pd.DataFrame | None:
    """What ``pandas.read_sql_query`` returns for ``SELECT <physical> AS <requested> ... FROM dataset_rows_<id>
    [WHERE <where>]`` on the workspace database, read from the copy of the CDR (see _plan_rowids for the rows and their
    order; ``filter_columns`` are the columns the WHERE reads). None when the copy cannot give them."""
    physical = list(dict.fromkeys(column for _requested, column in selected))

    def frame_of(values: dict[str, tuple[str, Any]], length: int, order: Any = None) -> pd.DataFrame:
        # Each column is put in ``order`` before the frame is built, so it is built once.
        typed = {column: _typed([values[column]], length) for column in physical}
        if order is not None:
            order = np.asarray(order, dtype=np.intp)
            typed = {column: array.take(order) for column, array in typed.items()}
            length = len(order)
        return pd.DataFrame({requested: typed[column] for requested, column in selected},
                            columns=[requested for requested, _column in selected], index=range(length))

    if not where:
        values, length = _raw(database_path, kind, dataset_id, physical)
        return frame_of(values, length)
    table = f'dataset_rows_{int(dataset_id)}'
    query = f'SELECT {", ".join(f"{quote(column)} AS {quote(requested)}" for requested, column in selected)} FROM {quote(table)} WHERE {where}'
    rowids = _plan_rowids(database_path, kind, dataset_id, query, where, params, filter_columns)
    if rowids is None:
        return None
    values, length = _raw(database_path, kind, dataset_id, physical, rowids)
    # The rows come back in row id order: put them in the order of the plan.
    position = {rowid: index for index, rowid in enumerate(sorted(rowids))}
    return frame_of(values, length, [position[rowid] for rowid in rowids])


def plan_rows(database_path: Any, kind: str, dataset_id: int, selected: list[tuple[str, str]], where: str = '',
              params: Any = (), filter_columns: Any = ()) -> list[int] | None:
    """The row ids query_cdr reads, in its order (every row of the CDR without ``where``); None when the copy cannot
    give them."""
    if not where:
        root = store_root(database_path)
        return _filter_combinations(database_path, kind, dataset_id, [])[0].tolist() if read_manifest(
            manifest_file(root, kind, dataset_id)) is not None else None
    table = f'dataset_rows_{int(dataset_id)}'
    query = f'SELECT {", ".join(f"{quote(column)} AS {quote(requested)}" for requested, column in selected)} FROM {quote(table)} WHERE {where}'
    return _plan_rowids(database_path, kind, dataset_id, query, where, params, filter_columns)


def read_kind_frame(database_path: Any, kind: str, parts: list[dict[str, Any]]) -> tuple[pd.DataFrame, np.ndarray]:
    """The rows of several CDRs of one type as ``pandas.concat`` (``ignore_index``, ``sort=False``) of their query_cdr
    frames gives them, each part (``dataset_id``, ``selected`` (requested, physical) columns, ``rowids`` in their
    order, ``constants`` (column: value added after them) and ``transforms`` (column: function of each value)) in
    turn, and the part of each row. The text columns (VARCHAR in every CDR) come as Categoricals of the same values,
    read by DuckDB without making a Python value of every row; the others as query_cdr types them."""
    import duckdb

    root = store_root(database_path)
    manifests, read_manifests = [], []
    for part in parts:
        manifest = read_manifest(manifest_file(root, kind, int(part['dataset_id'])))
        if manifest is None or not cdr_folder(root, kind, int(part['dataset_id'])).is_dir():
            raise LookupError(f"The columnar copy of CDR {part['dataset_id']} is not ready.")
        read_manifests.append(manifest)
        manifests.append({**dict(manifest['columns']), ROWID: 'BIGINT', DATASET_ID: 'BIGINT', NR_MODE: 'VARCHAR'})
    # The columns of the concatenation, in its order.
    order: list[str] = []
    for part in parts:
        for name in [*(requested for requested, _physical in part['selected']), *part.get('constants', {})]:
            if name not in order:
                order.append(name)
    text = [name for name in order if not any(name in part.get('constants', {}) for part in parts)
            and all(types.get(physical) == 'VARCHAR' for part, types in zip(parts, manifests)
                    for requested, physical in part['selected'] if requested == name)]
    sizes = np.asarray([len(part['rowids']) for part in parts], dtype=np.int64)
    part_of_row = np.repeat(np.arange(len(parts), dtype=np.int64), sizes)
    length = int(sizes.sum())
    columns: dict[str, Any] = {}
    if text and length:
        duck = duckdb.connect()
        try:
            duck.register('wanted', pd.DataFrame({
                'part': part_of_row,
                'position': np.arange(length, dtype=np.int64),
                'rowid': np.concatenate([np.asarray(part['rowids'], dtype=np.int64) for part in parts]),
            }))
            selects = []
            for index, (part, types) in enumerate(zip(parts, manifests)):
                physical = {requested: column for requested, column in part['selected']}
                listed = ''.join(f', {quote(physical[name])} AS {quote(name)}' for name in text if name in physical)
                source = copy_relation(root, kind, int(part['dataset_id']), read_manifests[index],
                                       [physical[name] for name in text if name in physical])
                selects.append(f'SELECT {index} AS "__part", {quote(ROWID)}{listed} FROM {source}')
            duck.execute(f'CREATE TEMP TABLE kind_rows AS SELECT w.position, u.* FROM ({" UNION ALL BY NAME ".join(selects)}) u '
                         f'JOIN wanted w ON u."__part" = w.part AND u.{quote(ROWID)} = w.rowid')
            present = {row[0] for row in duck.execute("SELECT column_name FROM duckdb_columns() WHERE table_name = 'kind_rows'").fetchall()}
            casts, plain = [], []
            for index, name in enumerate(text):
                if name not in present:
                    continue
                count = duck.execute(f'SELECT approx_count_distinct({quote(name)}) FROM kind_rows').fetchone()[0]
                if count > max(1000, length // 20):
                    # Nearly a value per row (times, identifiers): a Categorical would not save anything.
                    plain.append(name)
                    casts.append(quote(name))
                elif count:
                    duck.execute(f'CREATE TYPE "__text_{index}" AS ENUM (SELECT DISTINCT {quote(name)} FROM kind_rows '
                                 f'WHERE {quote(name)} IS NOT NULL ORDER BY 1)')
                    casts.append(f'CAST({quote(name)} AS "__text_{index}") AS {quote(name)}')
            read = duck.execute(f'SELECT {", ".join(casts) or "1 AS one"} FROM kind_rows ORDER BY position').df()
        finally:
            duck.close()
        for name in text:
            if name in plain:
                # As query_cdr types text: the strings, None for no value.
                values = read[name].to_numpy(dtype=object, copy=True)
                values[pd.isna(values)] = None
                columns[name] = values
            elif name in read.columns:
                columns[name] = pd.Categorical(read[name]).as_unordered()
            else:
                columns[name] = pd.Categorical([None] * length, categories=[])
    elif text:
        columns.update({name: pd.Categorical([], categories=[]) for name in text})
    others = [name for name in order if name not in text]
    if others:
        frames = []
        for part in parts:
            physical = [(requested, column) for requested, column in part['selected'] if requested in others]
            frame = pd.DataFrame(index=range(len(part['rowids'])))
            if physical and len(part['rowids']):
                wanted = list(dict.fromkeys(column for _requested, column in physical))
                values, count = _raw(database_path, kind, int(part['dataset_id']), wanted, list(part['rowids']))
                # The rows come back in row id order: put them in the order of the plan.
                positions = np.searchsorted(np.sort(np.asarray(part['rowids'], dtype=np.int64)),
                                            np.asarray(part['rowids'], dtype=np.int64))
                typed = {column: _typed([values[column]], count).take(positions) for column in wanted}
                frame = pd.DataFrame({requested: typed[column] for requested, column in physical},
                                     columns=[requested for requested, _column in physical], index=range(len(positions)))
            elif physical:
                frame = pd.DataFrame({requested: np.empty(0, dtype=object) for requested, _column in physical})
            for name, value in part.get('constants', {}).items():
                frame[name] = value
            frames.append(frame)
        combined = pd.concat(frames, ignore_index=True, sort=False)
        for name in others:
            columns[name] = combined[name].to_numpy() if name in combined else np.full(length, np.nan)
    frame = pd.DataFrame({name: columns[name] for name in order}, columns=order, index=range(length))
    for name in order:
        transforms = [part.get('transforms', {}).get(name) for part in parts]
        if not any(transforms):
            continue
        if name not in text:
            values = frame[name].copy()
            for index, function in enumerate(transforms):
                rows = (part_of_row == index) & frame[name].notna().to_numpy()
                if function is not None and rows.any():
                    values[rows] = frame[name][rows].map(
                        {value: function(value) for value in frame[name][rows].unique()})
            frame[name] = values
            continue
        # A function of each value of each part: computed once per value and part.
        values = frame[name].cat
        keys = part_of_row * (len(values.categories) + 1) + (values.codes.to_numpy().astype(np.int64) + 1)
        unique, inverse = np.unique(keys, return_inverse=True)
        mapped = []
        for key in unique.tolist():
            part_index, code = divmod(key, len(values.categories) + 1)
            value = values.categories[code - 1] if code else None
            function = transforms[part_index]
            mapped.append(function(value) if function is not None and value is not None else value)
        frame[name] = pd.Categorical(np.asarray(mapped, dtype=object)[inverse]).as_unordered()
    return frame, part_of_row


def query_cdr_rows(database_path: Any, kind: str, dataset_id: int, query: str, selected: list[tuple[str, str]],
                   where: str = '', params: Any = (), filter_columns: Any = (), rowid_alias: str | None = None,
                   ) -> list[dict[str, Any]] | None:
    """The rows ``query`` (``SELECT [rowid AS <rowid_alias>,] <physical> AS <alias> ... FROM dataset_rows_<id> [WHERE
    <where>]``) gives on the workspace database, read from the copy of the CDR: one dict per row with the Python value
    sqlite3 gives for each alias, in the same order. None when the copy cannot give them."""
    rowids = _plan_rowids(database_path, kind, dataset_id, query, where, params, filter_columns) if where else None
    if where and rowids is None:
        return None
    return cdr_rows_by_rowids(database_path, kind, dataset_id, selected, rowids, rowid_alias)


def cdr_rows_by_rowids(database_path: Any, kind: str, dataset_id: int, selected: list[tuple[str, str]],
                       rowids: list[int] | None, rowid_alias: str | None = None) -> list[dict[str, Any]]:
    """The rows of a CDR with these row ids (every row, in row id order, with None), in the order given, read from its
    copy: one dict per row with the Python value sqlite3 gives for each alias (and the row id as ``rowid_alias``)."""
    physical = list(dict.fromkeys(column for _alias, column in selected))
    if rowids is not None and not len(rowids):
        return []
    values, length = _raw(database_path, kind, dataset_id, [ROWID, *physical], rowids)
    columns = {column: _python_values(values[column]) for column in [ROWID, *physical]}
    order = range(length)
    if rowids is not None:
        position = {rowid: index for index, rowid in enumerate(columns[ROWID])}
        order = [position[rowid] for rowid in rowids]
    rows = []
    for index in order:
        row = {alias: columns[column][index] for alias, column in selected}
        if rowid_alias:
            row[rowid_alias] = columns[ROWID][index]
        rows.append(row)
    return rows
