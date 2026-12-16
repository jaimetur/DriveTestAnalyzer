from __future__ import annotations

import copy
import functools
import sqlite3
import shutil
import re
import csv
import io
import os
import weakref
from datetime import datetime
from contextlib import closing, contextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import logging
import unicodedata
from pathlib import Path
from threading import Lock, RLock, current_thread
from threading import local as threading_local
from time import monotonic
from typing import Any, Callable, Iterable, Iterator, Literal
from uuid import uuid4

import pandas as pd

from src.modules.core import app_event_inbox, control_store, workspace_store
from src.modules.core.auth import hash_password
from src.modules.cdr.column_names import (
    MAIN_CDR_FIELDS, OPERATOR_VENDOR_FIELD, VENDOR_FIELD, clean_column_name, column_identity, mapped_vendor_only_value,
    operator_vendor_value, vendor_filter_column, vendor_filter_value, vendor_filter_values, vendor_match_values,
)
from src.modules.cdr.nr_mode import NR_MODE_DATASET_KINDS, NR_MODE_FIELD, dataset_nr_mode, infer_nr_mode, normalize_nr_mode
from src.modules.mapping.operator_roles import normalize_mapping_role, normalize_nr_modes
from src.modules.cdr.cdr_stage import CDR_STAGE_KINDS, infer_cdr_stage, normalize_cdr_stage, normalize_in_combined
from src.modules.core.module_labels import MAIN_MODULES, MODULE_LABELS_STATE_KEY
from src.modules.ppt_designer.ppt_naming import MODULE_KEYS as FORMER_MODULE_KEYS, migrate_application_database as migrate_ppt_designer_application_database
from src.modules.reporting.report_layouts import csv_with_slide_ids, normalize_catalog_layouts, rename_template_vendor_fields
from src.modules.core.runtime_config import ignore_event_time_filtering
from src.modules.cdr.value_patterns import COMBINED_FILTER_PREFIX, COMBINED_FILTER_SEPARATOR, sql_condition


DATABASE_BLANK_FILTER = '__database_blank__'
WORKSPACE_REGISTRY_TABLE = '__workspace_registry__'
# Database Management shows the rows of a CDR whose columnar copy is its only store, and of a combined table kept in
# the copies, without changing them: CDRs stay as they were imported (see cdr_store).
CDR_ROWS_IN_COPY_MESSAGE = ('These CDR rows are kept in the columnar copy of their CDR and are read-only: CDRs stay as '
                            'they were imported.')
MAIN_CITIES_STATE_KEY = 'dashboard_main_cities'
SCORING_CONFIGURATION_STATE_KEY = 'scoring_configuration'
# How many of the newest App Events the App Events table shows (every event is kept, exported and backed up): with
# twenty and more users a day, the events of several weeks.
APP_EVENTS_LIMIT = 100_000
# Where the App Events written now run (their origin): a request sets how to tell its page (see app_event_details).
APP_EVENT_ORIGIN: ContextVar[Callable[[], str] | None] = ContextVar('app_event_origin', default=None)
# The workspace connections that Repository.shared_connection() lends to every connection() of its block, by database.
_SHARED_CONNECTIONS: ContextVar[dict[str, sqlite3.Connection] | None] = ContextVar('shared_connections', default=None)


def current_app_event_origin() -> str:
    resolver = APP_EVENT_ORIGIN.get()
    try:
        return str(resolver() or '') if resolver else ''
    except Exception:  # noqa: BLE001 - an event is recorded even when its page cannot be told.
        return ''
# App Events the application once recorded under the name of a process instead of `system`, by user and action, with
# the details that keep which process it was (those it records now).
PROCESS_EVENT_DETAILS = {
    ('import', 'nq_table_columns'): 'Non-Qualified Calls table columns taken from an imported configuration.',
}

_WORKSPACE_WRITE_LOCKS: dict[str, RLock] = {}
_WORKSPACE_WRITE_LOCKS_GUARD = Lock()
_SQLITE_WRITE_ACTIONS = {
    sqlite3.SQLITE_INSERT,
    sqlite3.SQLITE_UPDATE,
    sqlite3.SQLITE_DELETE,
    sqlite3.SQLITE_CREATE_INDEX,
    sqlite3.SQLITE_CREATE_TABLE,
    sqlite3.SQLITE_CREATE_TEMP_INDEX,
    sqlite3.SQLITE_CREATE_TEMP_TABLE,
    sqlite3.SQLITE_CREATE_TEMP_TRIGGER,
    sqlite3.SQLITE_CREATE_TEMP_VIEW,
    sqlite3.SQLITE_CREATE_TRIGGER,
    sqlite3.SQLITE_CREATE_VIEW,
    sqlite3.SQLITE_DROP_INDEX,
    sqlite3.SQLITE_DROP_TABLE,
    sqlite3.SQLITE_DROP_TEMP_INDEX,
    sqlite3.SQLITE_DROP_TEMP_TABLE,
    sqlite3.SQLITE_DROP_TEMP_TRIGGER,
    sqlite3.SQLITE_DROP_TEMP_VIEW,
    sqlite3.SQLITE_DROP_TRIGGER,
    sqlite3.SQLITE_DROP_VIEW,
    sqlite3.SQLITE_ALTER_TABLE,
    sqlite3.SQLITE_REINDEX,
    sqlite3.SQLITE_ANALYZE,
    sqlite3.SQLITE_TRANSACTION,
}
logger = logging.getLogger(__name__)


def workspace_write_lock(db_path: Path | str) -> RLock:
    """Return the process-wide write coordinator for one Workspace database."""
    key = str(Path(db_path).resolve())
    with _WORKSPACE_WRITE_LOCKS_GUARD:
        return _WORKSPACE_WRITE_LOCKS.setdefault(key, RLock())


_SCHEMA_OBJECT = re.compile(r'CREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX)\s+IF\s+NOT\s+EXISTS\s+["`]?(\w+)', re.IGNORECASE)
# A statement that only creates a table or an index when it is missing, and the comments of SQL.
_CREATE_IF_NOT_EXISTS = re.compile(r'\s*CREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX)\s+IF\s+NOT\s+EXISTS\s', re.IGNORECASE)
_SQL_COMMENT = re.compile(r'--[^\n]*')


def schema_in_place(connection: Any, script: str) -> bool:
    """Whether every table and index a schema script creates (``CREATE … IF NOT EXISTS``) is already in the database.

    Running such a script takes the write lock of the workspace even when it creates nothing, so whoever only reads
    waits for the writer and counts as one: the code that makes sure of its schema on every read asks this first."""
    names = {name.casefold() for name in _SCHEMA_OBJECT.findall(script)}
    if not names:
        return False
    present = {str(row[0]).casefold() for row in connection.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    return names <= present


# How many times the connections of this process started or finished writing each Workspace database.
_WORKSPACE_WRITE_COUNTS: dict[str, int] = {}
# Of the writes finished, how many wrote each table of each database (``*``: a write whose tables are not known), and
# the writes running now: what is kept of a workspace is given again after writes to tables it never reads (phase 7 of
# the high-concurrency architecture, ticket #244, see kept_reads).
_WORKSPACE_TABLE_WRITES: dict[str, dict[str, int]] = {}
_WORKSPACE_WRITES_RUNNING: dict[str, int] = {}
_UNCOUNTED_WRITES = threading_local()


def _tables_written(key: str, tables: Iterable[str] | None) -> None:
    """(Holding the guard.) A write finished: ``None`` for one whose tables are not known."""
    _WORKSPACE_WRITE_COUNTS[key] = _WORKSPACE_WRITE_COUNTS.get(key, 0) + 1
    counts = _WORKSPACE_TABLE_WRITES.setdefault(key, {})
    for table in ('*',) if tables is None else tables:
        counts[table] = counts.get(table, 0) + 1


def _workspace_write_started(key: str) -> bool:
    """A connection starts writing ``key``; whether it is counted (see uncounted_workspace_writes)."""
    if getattr(_UNCOUNTED_WRITES, 'on', False):
        return False
    with _WORKSPACE_WRITE_LOCKS_GUARD:
        _WORKSPACE_WRITE_COUNTS[key] = _WORKSPACE_WRITE_COUNTS.get(key, 0) + 1
        _WORKSPACE_WRITES_RUNNING[key] = _WORKSPACE_WRITES_RUNNING.get(key, 0) + 1
    # (At once, in Redis too: what any process keeps there of the whole workspace is told apart from this moment on.)
    from src.modules.core import shared_cache
    if shared_cache.configured():
        shared_cache.bump_workspace_version(key)
    _announce_workspace_write(key, ())
    return True


def _workspace_write_finished(key: str, tables: Iterable[str] | None, started: bool) -> None:
    """A connection finished writing ``key`` (committed or not), the ``tables`` it wrote (None: not known)."""
    with _WORKSPACE_WRITE_LOCKS_GUARD:
        if started:
            _WORKSPACE_WRITES_RUNNING[key] = max(0, _WORKSPACE_WRITES_RUNNING.get(key, 0) - 1)
    if not started and getattr(_UNCOUNTED_WRITES, 'on', False):
        return
    _count_workspace_write(key, tables, counted=True)


def _count_workspace_write(key: str, tables: Iterable[str] | None = None, *, counted: bool = False) -> None:
    """A write of ``key`` finished: of ``tables`` (None: not known), told to Redis and the other processes."""
    if not counted and getattr(_UNCOUNTED_WRITES, 'on', False):
        return
    tables = None if tables is None else sorted(set(tables))
    with _WORKSPACE_WRITE_LOCKS_GUARD:
        _tables_written(key, tables)
    from src.modules.core import shared_cache
    if shared_cache.configured():
        shared_cache.bump_workspace_version(key, ['*'] if tables is None else tables)
    _announce_workspace_write(key, ['*'] if tables is None else tables)


def note_workspace_write(db_path: Path | str, tables: Iterable[str] | None = None) -> None:
    """Count a write another process made to a workspace database (a job of a worker process of the server, ticket
    #244), so what this process kept of it is read again, as after a write of its own (see workspace_data_stamp): of
    ``tables`` (None: not known, every read of it is read again; empty: only the reads of the whole workspace)."""
    with _WORKSPACE_WRITE_LOCKS_GUARD:
        _tables_written(str(Path(db_path).resolve()), None if tables is None else sorted(set(tables)))


def workspace_write_state(db_path: Path | str) -> tuple[int, int, dict[str, int], int, Any]:
    """What the reads kept of a workspace by table depend on (see kept_reads): the writes counted, the writes running
    now, the writes finished by table, the epoch of what this process heard, and the file of the database."""
    key = str(Path(db_path).resolve())
    with _WORKSPACE_WRITE_LOCKS_GUARD:
        state = (_WORKSPACE_WRITE_COUNTS.get(key, 0), _WORKSPACE_WRITES_RUNNING.get(key, 0),
                 dict(_WORKSPACE_TABLE_WRITES.get(key) or {}), _WORKSPACE_WRITE_EPOCH[0])
    try:
        file = os.stat(key).st_ino
    except OSError:
        file = None
    return (*state, file)


# The writes of this process are told to the others through Redis (process_notices), gathered every tenth of a second
# per database with the tables they wrote, so what they kept of it is read again too (phase 6 of the high-concurrency
# architecture; by table since phase 7).
WORKSPACE_WRITTEN = 'workspace-written'
_ANNOUNCE_SECONDS = 0.1
_announced: dict[str, set[str]] = {}
_announcer_pid = 0


def _announce_workspace_write(key: str, tables: Iterable[str]) -> None:
    global _announcer_pid
    from src.modules.core import shared_cache
    if not shared_cache.configured():
        return
    with _WORKSPACE_WRITE_LOCKS_GUARD:
        _announced.setdefault(key, set()).update(tables)
        if _announcer_pid == os.getpid():
            return
        _announcer_pid = os.getpid()
    import threading
    threading.Thread(target=_announce_writes, name='dta-workspace-writes', daemon=True).start()


def _announce_writes() -> None:
    import time
    from src.modules.core import process_notices
    pid = os.getpid()
    while _announcer_pid == pid:
        time.sleep(_ANNOUNCE_SECONDS)
        with _WORKSPACE_WRITE_LOCKS_GUARD:
            keys = sorted(_announced)
            tables = {key: sorted(_announced[key]) for key in keys}
            _announced.clear()
        if keys and not process_notices.announce(WORKSPACE_WRITTEN, databases=keys, tables=tables):
            # (Redis away: the other processes forget everything once they hear the notices again.)
            continue


# The tables that say which CDR tables are emptied (their rows only in their columnar copy, see cdr_store): what this
# process knows of them is read again when another process writes them.
_SHADOW_TABLES = frozenset({'cdr_store_shadows', 'cdr_store_combined_shadows', '*'})


def _heard_workspace_writes(notice: dict[str, Any]) -> None:
    # (By table; a notice of an earlier version, without them, as a write of any table.)
    tables = notice.get('tables') if isinstance(notice.get('tables'), dict) else {}
    for key in notice.get('databases') or []:
        written = tables.get(key)
        written = [str(table) for table in written] if isinstance(written, list) else None
        note_workspace_write(str(key), written)
        if written is None or _SHADOW_TABLES.intersection(written):
            from src.modules.cdr import cdr_store
            cdr_store.forget_shadow_sets(str(key))


def _heard_again(_notice: dict[str, Any]) -> None:
    # (Notices may have been missed: everything kept of every database is read again, the emptied CDR tables too.)
    with _WORKSPACE_WRITE_LOCKS_GUARD:
        for key in list(_WORKSPACE_WRITE_COUNTS):
            _WORKSPACE_WRITE_COUNTS[key] += 1
        _WORKSPACE_WRITE_EPOCH[0] += 1
    from src.modules.cdr import cdr_store
    cdr_store.forget_shadow_sets()


_WORKSPACE_WRITE_EPOCH = [0]


def listen_to_workspace_writes() -> None:
    """Read again what this process kept of a workspace database when another process writes to it."""
    from src.modules.core import process_notices
    process_notices.on(WORKSPACE_WRITTEN, _heard_workspace_writes)
    process_notices.on(process_notices.RECONNECTED, _heard_again)


# The App Events of work the application does on behalf of a user (the reports in use generated in advance, built with
# the rights of their owner): recorded as the system's, the user named in their details, so nobody reads them as done
# by that user (ticket #244). In a worker process that does only that work, it holds for the whole process (the work may
# use several threads); in the server process, only for the work in this context.
_ON_BEHALF_OF: ContextVar[str | None] = ContextVar('dta_app_events_on_behalf_of', default=None)
_ON_BEHALF_OF_PROCESS: list[str | None] = [None]


@contextmanager
def app_events_on_behalf_of(username: str, *, whole_process: bool = False) -> Iterator[None]:
    """The App Events of ``username`` meanwhile are the system's, on behalf of ``username``."""
    token = _ON_BEHALF_OF.set(username)
    previous = _ON_BEHALF_OF_PROCESS[0]
    if whole_process:
        _ON_BEHALF_OF_PROCESS[0] = username
    try:
        yield
    finally:
        _ON_BEHALF_OF.reset(token)
        _ON_BEHALF_OF_PROCESS[0] = previous


def _app_event_author(username: str, details: str) -> tuple[str, str]:
    """Who an App Event is recorded for: the system, on behalf of the user, while the application works for that user."""
    owner = _ON_BEHALF_OF.get() or _ON_BEHALF_OF_PROCESS[0]
    if not owner or str(username or '').casefold() != owner.casefold():
        return username, details
    try:
        payload = json.loads(details) if details else {}
    except (TypeError, ValueError):
        payload = None
    if isinstance(payload, dict):
        return 'system', json.dumps({**payload, 'on_behalf_of': owner}, ensure_ascii=False)
    return 'system', f'{details} (on behalf of {owner})'


@contextmanager
def uncounted_workspace_writes() -> Iterator[None]:
    """Writes of this thread that change nothing the reads kept of a workspace depend on (the last selection of a
    filters panel, saved on every change of it): what was read stays kept (see workspace_data_stamp)."""
    previous = getattr(_UNCOUNTED_WRITES, 'on', False)
    _UNCOUNTED_WRITES.on = True
    try:
        yield
    finally:
        _UNCOUNTED_WRITES.on = previous


def workspace_data_stamp(db_path: Path | str) -> tuple[Any, ...]:
    """What tells one state of a Workspace database from the next: it changes whenever this process writes to the
    database, so what was read from it can be kept while the stamp stays the same (read the stamp before the data).

    The writes are counted when they start and when they finish; a database put in its place (a restore) is told by
    its file. Its write-ahead log tells nothing: SQLite creates and removes it all the time while nobody writes. What
    another process writes (a CDR being processed) is not seen, so nothing is kept for long (see kept_reads)."""
    key = str(Path(db_path).resolve())
    with _WORKSPACE_WRITE_LOCKS_GUARD:
        writes = _WORKSPACE_WRITE_COUNTS.get(key, 0)
        epoch = _WORKSPACE_WRITE_EPOCH[0]
    try:
        file = os.stat(key).st_ino
    except OSError:
        file = None
    return (writes, file, epoch)


# The table of rows of a CDR, by its dataset id.
_DATASET_ROWS_TABLE = re.compile(r'dataset_rows_(\d+)')
# The combined table of a CDR type.
_COMBINED_TABLE = re.compile(r'reporting_rows_(data|voice|speech)')
# SQL that reads no rows, run without looking at it first.
_NOT_LOOKED_AT = re.compile(r'\s*(?:PRAGMA|EXPLAIN|CREATE|DROP|ANALYZE|VACUUM|BEGIN|COMMIT|END|ROLLBACK|SAVEPOINT|RELEASE|ATTACH|DETACH|REINDEX)\b',
                            re.IGNORECASE)


# A transaction that takes the write lock of SQLite at once (BEGIN IMMEDIATE or EXCLUSIVE).
_BEGIN_WRITING = re.compile(r'\s*BEGIN\s+(?:IMMEDIATE|EXCLUSIVE)\b', re.IGNORECASE)


class _CoordinatedCursor(sqlite3.Cursor):
    """A cursor whose SQL is given the rows of the CDRs whose table is empty (see _CoordinatedConnection)."""

    def execute(self, sql, parameters=()):
        connection = self.connection
        if connection._workspace_key:
            connection._note_written(sql)
        if (isinstance(sql, str) and connection._workspace_lock is not None and not connection._workspace_lock_acquired
                and _BEGIN_WRITING.match(sql)):
            # BEGIN IMMEDIATE takes the write lock of SQLite, which the authorizer does not see: the write lock of the
            # workspace is taken first, as for any write. Otherwise a connection holding the lock of SQLite waited for
            # the one of the workspace while its holder waited for SQLite, until "database is locked" (2026-12-01).
            connection._acquire_workspace_lock()
            try:
                return connection._run_with_cdr_rows(
                    sql, lambda text: super(_CoordinatedCursor, self).execute(text, parameters), parameters)
            except BaseException:
                if not connection.in_transaction:
                    connection._release_workspace_lock()
                raise
        return self.connection._run_with_cdr_rows(
            sql, lambda text: super(_CoordinatedCursor, self).execute(text, parameters), parameters)

    def executemany(self, sql, seq_of_parameters):
        if self.connection._workspace_key:
            self.connection._note_written(sql)
        if 'dataset_rows_' in str(sql).casefold():
            # Read once, to look at the SQL with its first parameters first.
            seq_of_parameters = list(seq_of_parameters)
        return self.connection._run_with_cdr_rows(
            sql, lambda text: super(_CoordinatedCursor, self).executemany(text, seq_of_parameters),
            seq_of_parameters[0] if isinstance(seq_of_parameters, list) and seq_of_parameters else None)


class _CoordinatedConnection(sqlite3.Connection):
    """Acquire a per-Workspace lock lazily when a connection starts writing.

    Where the columnar copy of a CDR is its only store, its table is empty (see cdr_store): the SQL that reads it is
    given its rows from the copy (cdr_store.provide_rows), and the SQL that writes it fails: the change goes to the copy
    (cdr_store.change_cdr), its rows never back in the table."""

    _workspace_lock: RLock | None = None
    _workspace_key = ''
    _workspace_lock_acquired = False
    _workspace_lock_acquired_at = 0.0
    _shadow_ids: frozenset[int] | None = None
    _combined_shadows: frozenset[str] = frozenset()
    _shadow_reads: dict[Any, set[str]] = {}
    _shadow_writes: set[int] = set()
    _given_tables: list[str] = []
    _giving = False
    _looking = False
    _open_cursors: Any = None
    # The tables the statements of the write running wrote (None: none understood yet), and whether it is counted.
    _written_tables: set[str] | None = None
    _write_counted = False

    def _note_written(self, sql: Any) -> None:
        tables = workspace_store.written_tables(sql)
        if tables is not None:
            self._written_tables = (self._written_tables or set()) | tables

    def configure_workspace_write_coordinator(self, db_path: Path | str) -> None:
        self._workspace_key = str(Path(db_path).resolve())
        self._workspace_lock = workspace_write_lock(db_path)
        self.set_authorizer(self._authorize_statement)

    def cursor(self, factory=None):
        cursor = super().cursor(factory or _CoordinatedCursor)
        # (A connection kept for the next use closes them: a statement left unfinished keeps the database read.)
        if self._open_cursors is None:
            self._open_cursors = weakref.WeakSet()
        self._open_cursors.add(cursor)
        return cursor

    def close_cursors(self) -> None:
        for cursor in list(self._open_cursors or ()):
            with suppress(sqlite3.Error):
                cursor.close()
        self._open_cursors = None

    def write_cdr_tables(self) -> None:
        """Let this connection read and write the tables of the CDRs as they are (the columnar store empties and fills
        them)."""
        self._shadow_ids = frozenset()

    def execute(self, sql, parameters=()):
        if not parameters and self._schema_already_in_place(sql):
            # (Creating what is there: no statement runs, so no write lock is taken.)
            return self.cursor().execute('SELECT 1 WHERE 0')
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, seq_of_parameters):
        return self.cursor().executemany(sql, seq_of_parameters)

    def executescript(self, sql_script):
        if self._schema_already_in_place(sql_script):
            # As executescript would: what the connection was writing is committed first.
            if self.in_transaction:
                sqlite3.Connection.commit(self)
            return self.cursor()
        if self._workspace_key:
            self._note_written(sql_script)
        return super().executescript(sql_script)

    def _schema_already_in_place(self, sql: Any) -> bool:
        """Whether SQL only creates tables and indexes (``CREATE … IF NOT EXISTS``) that are all in the database already.

        Such SQL changes nothing then, yet it takes the write lock of the database: every request that makes sure of its
        schema so (the accounts, the application state, the settings of the modules) would wait for whoever writes,
        and make everyone else wait in turn, however many users work at once."""
        if not self._workspace_key or not isinstance(sql, str):
            return False
        statements = [statement for statement in _SQL_COMMENT.sub('', sql).split(';') if statement.strip()]
        if not statements or any(not _CREATE_IF_NOT_EXISTS.match(statement) for statement in statements):
            return False
        names = {name.casefold() for statement in statements for name in _SCHEMA_OBJECT.findall(statement)}
        # (Every statement names one object, and none was hidden by what looked like a comment.)
        if len(names) != len(statements) or {name.casefold() for name in _SCHEMA_OBJECT.findall(sql)} != names:
            return False
        placeholders = ', '.join('?' for _ in names)
        present = super().execute(f"SELECT lower(name) FROM sqlite_master WHERE type IN ('table', 'index') "
                                  f"AND lower(name) IN ({placeholders})", tuple(names)).fetchall()
        return len(present) == len(names)

    def _run_with_cdr_rows(self, sql: Any, run: Callable[[str], Any], parameters: Any = ()) -> Any:
        """Run SQL; when it reads the empty table of a CDR, run it on a TEMP table of its own with the rows of the columns
        it reads, given from the copy (the empty table itself is never hidden, so no other SQL reads the TEMP table by
        mistake). The SQL is compiled first, without running (EXPLAIN), to see every column it reads."""
        text = str(sql).casefold()
        if (not self._workspace_key or self._shadow_ids is not None or self._giving
                or ('dataset_rows_' not in text and 'reporting_rows_' not in text) or _NOT_LOOKED_AT.match(str(sql))):
            return run(sql)
        from src.modules.cdr import cdr_store

        empty = cdr_store.shadow_ids(self._workspace_key)
        combined = cdr_store.combined_shadow_kinds(self._workspace_key)
        if not empty and not combined:
            return run(sql)
        self._forget_given_tables()
        self._shadow_ids, self._combined_shadows, self._shadow_reads, self._shadow_writes = empty, combined, {}, set()
        self._looking = True
        try:
            try:
                super().execute(f'EXPLAIN {sql}', parameters if parameters is not None else ()).fetchall()
            except (sqlite3.ProgrammingError, sqlite3.OperationalError):
                # SQL that cannot be looked at so (its parameters are not known) runs as it is.
                pass
            reads, writes = self._shadow_reads, self._shadow_writes
        finally:
            self._shadow_ids, self._looking = None, False
        if writes:
            source = sorted(writes, key=str)[0]
            raise sqlite3.OperationalError(
                f'The rows of CDR {source} are in its columnar copy, not in its table: change them in the copy '
                '(cdr_store.change_cdr, change_copy_columns).' if isinstance(source, int) else
                f'The rows of the combined {source} table are in the columnar copies of its CDRs, not in the table.')
        if not reads:
            return run(sql)
        given = str(sql)
        # Giving the rows writes only TEMP tables of this connection: it takes no write lock of the workspace, and the
        # transaction it opens (Python opens one before an INSERT) ends with it.
        in_transaction = self.in_transaction
        self._giving = True
        try:
            for source, columns in reads.items():
                if isinstance(source, int):
                    name = f'cdr_rows_{source}_{uuid4().hex[:12]}'
                    cdr_store.provide_rows(self, source, columns, name)
                    reference = cdr_store.table_reference(source)
                else:
                    name = f'combined_rows_{source}_{uuid4().hex[:12]}'
                    cdr_store.provide_combined_rows(self, source, columns, name)
                    reference = cdr_store.combined_reference(source)
                self._given_tables = [*self._given_tables, name]
                given = reference.sub(f'temp."{name}"', given)
            if self.in_transaction and not in_transaction:
                super().commit()
        finally:
            self._giving = False
        return run(given)

    def _forget_given_tables(self) -> None:
        """Remove the TEMP tables given to earlier SQL (those still read by an open cursor stay until later)."""
        kept = []
        for name in self._given_tables:
            try:
                super().execute(f'DROP TABLE IF EXISTS temp."{name}"')
            except sqlite3.OperationalError:
                kept.append(name)
        self._given_tables = kept

    def _watch_cdr_tables(self, action: int, argument_1: Any, argument_2: Any, database: Any) -> bool:
        """Note the columns of the empty CDR tables a statement reads; whether it writes one (then denied). A read of
        no column (COUNT(*), SELECT 1) names no database."""
        if database not in ('main', None):
            return False
        table = str((argument_2 if action == sqlite3.SQLITE_ALTER_TABLE else argument_1) or '')
        match = _DATASET_ROWS_TABLE.fullmatch(table)
        combined = _COMBINED_TABLE.fullmatch(table)
        if match and int(match.group(1)) in (self._shadow_ids or ()):
            source: Any = int(match.group(1))
        elif combined and combined.group(1) in self._combined_shadows:
            source = combined.group(1)
        else:
            return False
        if action == sqlite3.SQLITE_READ:
            self._shadow_reads.setdefault(source, set()).add(str(argument_2 or ''))
            return False
        # Adding a column to an empty combined table is no change of its rows.
        if action in {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE} or (
                action == sqlite3.SQLITE_ALTER_TABLE and isinstance(source, int)):
            self._shadow_writes.add(source)
            return True
        return False

    def _authorize_statement(self, action, _argument_1, _argument_2, _database, _trigger):
        if self._looking:
            # Looking at SQL before it runs (see _run_with_cdr_rows): nothing runs.
            self._watch_cdr_tables(action, _argument_1, _argument_2, _database)
            return sqlite3.SQLITE_OK
        # Temporary tables live in the connection, not in the workspace file: writing them takes no lock.
        if action in _SQLITE_WRITE_ACTIONS and _database != 'temp' and not self._workspace_lock_acquired and not self._giving:
            self._acquire_workspace_lock()
        return sqlite3.SQLITE_OK

    def _acquire_workspace_lock(self) -> None:
        wait_started = monotonic()
        assert self._workspace_lock is not None
        self._workspace_lock.acquire()
        acquired_at = monotonic()
        self._workspace_lock_acquired = True
        self._workspace_lock_acquired_at = acquired_at
        self._write_counted = _workspace_write_started(self._workspace_key)
        waited = acquired_at - wait_started
        if waited >= 1.0:
            logger.warning('Workspace database writer waited %.3fs: %s', waited, self._workspace_key)

    def _release_workspace_lock(self) -> None:
        if not self._workspace_lock_acquired:
            return
        held = monotonic() - self._workspace_lock_acquired_at
        self._workspace_lock_acquired = False
        tables, self._written_tables = self._written_tables, None
        _workspace_write_finished(self._workspace_key, tables, self._write_counted)
        assert self._workspace_lock is not None
        self._workspace_lock.release()
        if held >= 2.0:
            # (The thread names the job that held it: a background job, or a request's AnyIO worker.)
            logger.warning('Workspace database writer held lock for %.3fs: %s (%s)', held, self._workspace_key,
                           current_thread().name)

    def commit(self) -> None:
        try:
            super().commit()
        finally:
            self._release_workspace_lock()

    def rollback(self) -> None:
        try:
            super().rollback()
        finally:
            self._release_workspace_lock()

    def close(self) -> None:
        try:
            super().close()
        finally:
            self._release_workspace_lock()


def workspace_read_connection(database_path: Path | str, timeout: float = 120.0, **kwargs: Any) -> sqlite3.Connection:
    """A connection to a workspace database whose SQL is given the rows of its emptied CDR and combined tables (see
    _CoordinatedConnection), for readers that open their own (and close it)."""
    if workspace_store.in_postgresql(database_path):
        return workspace_store.open_connection(database_path, busy_seconds=timeout)
    connection = sqlite3.connect(database_path, timeout=timeout, factory=_CoordinatedConnection, **kwargs)
    connection.configure_workspace_write_coordinator(database_path)
    return connection


def local_now_iso() -> str:
    """Return an offset-aware timestamp in the server's local timezone."""
    return datetime.now().astimezone().isoformat(timespec='microseconds')


def later_timestamp(*timestamps: object) -> str:
    """The most recent of ISO timestamps written on any server (with or without their offset); '' when none is one."""
    def moment(value: str) -> datetime | None:
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.astimezone()

    dated = [(parsed, value) for value in (str(item or '').strip() for item in timestamps) if (parsed := moment(value))]
    return max(dated, key=lambda pair: pair[0])[1] if dated else ''


# The Report Templates of a workspace: one library, a template serving the CDRs of any NR Mode (the Design chooses it).
REPORT_TEMPLATES_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS {table} (
    name TEXT NOT NULL PRIMARY KEY,
    content BLOB NOT NULL DEFAULT X'',
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    uid TEXT NOT NULL DEFAULT '',
    position INTEGER
);
"""
TEMPLATE_SCHEMA = REPORT_TEMPLATES_TABLE_SQL.format(table='report_templates')

SCHEMA = TEMPLATE_SCHEMA + """
CREATE TABLE IF NOT EXISTS datasets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    uploaded_by TEXT NOT NULL,
    uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dataset_profiles (
    dataset_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'queued',
    progress INTEGER NOT NULL DEFAULT 0,
    processing_step TEXT NOT NULL DEFAULT '',
    normalization_version INTEGER NOT NULL DEFAULT 1,
    vendor_mapping_applied INTEGER NOT NULL DEFAULT 0,
    vendor_values_complete INTEGER NOT NULL DEFAULT 0,
    region_mapping_applied INTEGER NOT NULL DEFAULT 0,
    region_mapping_dataset_id INTEGER,
    cluster_mapping_applied INTEGER NOT NULL DEFAULT 0,
    cluster_mapping_dataset_id INTEGER,
    dataset_kind TEXT,
    nr_mode TEXT,
    cdr_stage TEXT,
    in_combined TEXT NOT NULL DEFAULT 'auto',
    dataset_operator TEXT,
    mapping_operators TEXT,
    snapshot_date TEXT,
    campaign TEXT,
    row_count INTEGER,
    column_count INTEGER,
    default_metric TEXT,
    default_aggregation TEXT,
    available_metrics_json TEXT NOT NULL DEFAULT '[]',
    available_aggregations_json TEXT NOT NULL DEFAULT '[]',
    filter_options_json TEXT NOT NULL DEFAULT '{}',
    summary_json TEXT NOT NULL DEFAULT '{}',
    kpis_json TEXT NOT NULL DEFAULT '{}',
    last_error TEXT,
    processing_queued_at TEXT,
    processing_started_at TEXT,
    processed_at TEXT,
    processing_options_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS dataset_source_columns (
    dataset_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    column_name TEXT NOT NULL,
    column_identity TEXT NOT NULL,
    PRIMARY KEY (dataset_id, position),
    FOREIGN KEY(dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cdr_catalogues (
    dataset_id INTEGER PRIMARY KEY,
    vendors_json TEXT NOT NULL DEFAULT '[]',
    vendors_only_json TEXT,
    regions_json TEXT NOT NULL DEFAULT '[]',
    cities_json TEXT NOT NULL DEFAULT '[]',
    campaigns_json TEXT,
    operators_json TEXT,
    g_level_1_json TEXT,
    g_level_2_json TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cdr_filter_facets (
    dataset_id INTEGER PRIMARY KEY,
    revision TEXT NOT NULL DEFAULT '',
    fields_json TEXT NOT NULL DEFAULT '[]',
    rows_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_dataset_source_columns_identity
ON dataset_source_columns(dataset_id, column_identity);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    origin TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS workspace_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS saved_query_builder_queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    query_sql TEXT NOT NULL,
    dataset_ids_json TEXT NOT NULL DEFAULT '[]',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS design_filter_selections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cache_key TEXT NOT NULL UNIQUE,
    options_json TEXT NOT NULL DEFAULT '{}',
    row_counts_json TEXT NOT NULL DEFAULT '{}',
    universe_row_counts_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_accessed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);



CREATE TABLE IF NOT EXISTS autocalculated_fields (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    definition_json TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS operator_mappings (
    source_value TEXT PRIMARY KEY COLLATE NOCASE,
    canonical_value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vendor_mappings (
    source_value TEXT PRIMARY KEY COLLATE NOCASE,
    canonical_value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chart_mapping_groups (
    mapping_type TEXT NOT NULL CHECK(mapping_type IN ('operator', 'vendor')),
    canonical_value TEXT NOT NULL COLLATE NOCASE,
    position INTEGER NOT NULL DEFAULT 0,
    color TEXT NOT NULL,
    -- The part an Operator plays everywhere: focus (the Focus operators of the Scoring exports), exclude (left out of
    -- every analysis, filter and report) or none.
    role TEXT NOT NULL DEFAULT '',
    -- The NR Modes an Operator has a network in ('' every one, else NSA or SA): its rows of the CDRs of the other NR Mode
    -- are out of scope everywhere.
    nr_modes TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (mapping_type, canonical_value)
);

-- The Saved Scorings of Scoring & GAP Analysis: every selection used, with its saved result (see
-- saved_scorings). selection_key identifies the selection, result_key what its result was calculated with.
CREATE TABLE IF NOT EXISTS saved_scorings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    selection_key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    position INTEGER,
    use_count INTEGER NOT NULL DEFAULT 1,
    calculation_count INTEGER NOT NULL DEFAULT 0,
    last_used_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    cdr_refs_json TEXT NOT NULL DEFAULT '[]',
    result_key TEXT NOT NULL DEFAULT '',
    method_version TEXT NOT NULL DEFAULT '',
    source_fingerprint TEXT NOT NULL DEFAULT '',
    dataset_ids_json TEXT NOT NULL DEFAULT '[]',
    nr_mode TEXT NOT NULL,
    levels_json TEXT NOT NULL DEFAULT '[]',
    baseline_operator TEXT NOT NULL DEFAULT 'EE',
    status TEXT NOT NULL DEFAULT 'saved' CHECK(status IN ('saved', 'queued', 'processing', 'completed', 'failed')),
    progress INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    last_error TEXT,
    created_by TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    -- The large columns last (see SAVED_SCORING_LARGE_COLUMNS): SQLite reads every byte of a row before a column asked for.
    source_metadata_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_saved_scorings_order
ON saved_scorings(pinned DESC, last_used_at DESC);

-- The Saved Scorings that have just finished are found by their date: the date is stored after the result of each
-- Saved Scoring (megabytes), and looking at it in every row read all of them.
CREATE INDEX IF NOT EXISTS idx_saved_scorings_finished
ON saved_scorings(finished_at);

"""

# The large columns of a Saved Scoring (its result, up to tens of megabytes, and the snapshot of its CDRs) are the last of
# its row: SQLite reads every byte before a column it is asked for, so listing the Saved Scorings read the results of all
# of them (1.75 GB in UK, 2–4 s each time the list was opened, ticket #244). See Repository._large_saved_scoring_columns_last.
SAVED_SCORING_LARGE_COLUMNS = ('source_metadata_json', 'result_json')

GLOBAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    workspace_ids_json TEXT NOT NULL DEFAULT '[]',
    modules_profile_id INTEGER,
    first_name TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    access_requested_at TEXT NOT NULL DEFAULT '',
    last_login_at TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    nq_email_frequency TEXT NOT NULL DEFAULT '',
    nq_email_own_changes INTEGER NOT NULL DEFAULT 0,
    ticket_email_frequency TEXT NOT NULL DEFAULT '',
    extra_modules_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS user_login_sessions (
    token_hash TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    session_marker TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS application_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transfer_offers (
    id TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_nocase
ON users(username COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS modules_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    modules_json TEXT NOT NULL DEFAULT '[]',
    color TEXT NOT NULL DEFAULT '',
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_modules_profiles_name_nocase
ON modules_profiles(name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS workspace_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    workspace_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_workspace_groups_name_nocase
ON workspace_groups(name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS workspace_group_members (
    group_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (group_id, user_id)
);

-- Ticket Center: the tickets of the bugs, improvements and new features of the tool, with their history and screenshots
-- (src/modules/ticket_center/ticket_center.py).
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL UNIQUE,
    ticket_type TEXT NOT NULL DEFAULT 'bug',
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    module TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'P3',
    status TEXT NOT NULL DEFAULT 'new',
    app_version TEXT NOT NULL DEFAULT '',
    fixed_version TEXT NOT NULL DEFAULT '',
    browser TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    assigned_to TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolved_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS ticket_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL UNIQUE,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    username TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'comment',
    body TEXT NOT NULL DEFAULT '',
    changes_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    edited_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_ticket_comments_ticket ON ticket_comments(ticket_id, id);

CREATE TABLE IF NOT EXISTS ticket_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL UNIQUE,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    comment_id INTEGER REFERENCES ticket_comments(id) ON DELETE CASCADE,
    file_name TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    content BLOB NOT NULL,
    uploaded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ticket_attachments_ticket ON ticket_attachments(ticket_id, id);

-- Admin notices: the access requests and tickets each super-admin has been told about (src/modules/core/admin_notices.py).
CREATE TABLE IF NOT EXISTS admin_notices_seen (
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    item_key TEXT NOT NULL,
    seen_at TEXT NOT NULL,
    PRIMARY KEY (user_id, kind, item_key)
);
"""

USER_ROLES = ('user-viewer', 'user-editor', 'admin', 'super-admin')
# The accounts every deployment starts with; the lists of users show them first.
DEFAULT_ACCOUNT_USERNAMES = ('super', 'admin', 'demo')
# The colours of the Modules Profiles of a new deployment.
PROFILE_COLOR_ALL_MODULES, PROFILE_COLOR_BENCHMARKING, PROFILE_COLOR_NON_QUALIFIED_CALLS = '#096767', '#1E61A3', '#D74B75'
PROFILE_COLOR_REPORTING, PROFILE_COLOR_EXECUTIVE_REPORTING = '#2E8C58', '#7A4FB5'
# The Modules Profiles of a new deployment: (name, description, modules, colour, default).
DEFAULT_MODULES_PROFILES: tuple[tuple[str, str, tuple[str, ...], str, bool], ...] = (
    ('Non-Qualified Calls', 'Workspace, Non-Qualified Calls, Reporting, Builders, AI Assistant & Ticket Center.',
     ('workspace', 'non-qualified-calls', 'reporting', 'builders', 'assistant', 'ticket-center'), PROFILE_COLOR_NON_QUALIFIED_CALLS,
     False),
    ('Benchmarking', 'Every main module except Non-Qualified Calls.',
     tuple(key for key, _name in MAIN_MODULES if key != 'non-qualified-calls'), PROFILE_COLOR_BENCHMARKING, False),
    ('All Modules', 'Every main module.', tuple(key for key, _name in MAIN_MODULES), PROFILE_COLOR_ALL_MODULES, True),
    ('Reporting', 'Reporting, AI Assistant & Ticket Center.', ('reporting', 'assistant', 'ticket-center'),
     PROFILE_COLOR_REPORTING, False),
    ('Executive Reporting', 'Scoring & GAP Analysis, Reporting, AI Assistant & Ticket Center.',
     ('scoring', 'reporting', 'assistant', 'ticket-center'), PROFILE_COLOR_EXECUTIVE_REPORTING, False),
)
# Default Modules Profiles that joined the tool after its first deployments: each one is added once to a deployment
# that has no profile of its name, so one that is later deleted or changed keeps as it was left.
PROFILES_ADDED_TO_EVERY_DEPLOYMENT: tuple[str, ...] = ('Reporting', 'Executive Reporting')
PROFILES_ADDED_TO_DEPLOYMENTS_STATE_KEY = 'modules_profiles_added_profiles'


# Main modules that joined every Modules Profile of a deployment when they were added to the tool; each one is added
# once, so a profile it is later taken out of keeps without it.
MODULES_ADDED_TO_EVERY_PROFILE: tuple[str, ...] = ('ticket-center', 'assistant')
MODULES_ADDED_TO_PROFILES_STATE_KEY = 'modules_profiles_added_modules'


def suggested_profile_color(modules: Iterable[str]) -> str:
    """The colour a Modules Profile starts with: that of the Non-Qualified Calls profile for a Non-Qualified Calls team,
    that of Benchmarking for a profile without Non-Qualified Calls, and that of All Modules for one with every kind of module."""
    chosen = set(modules)
    if 'non-qualified-calls' in chosen and 'scoring' not in chosen:
        return PROFILE_COLOR_NON_QUALIFIED_CALLS
    return PROFILE_COLOR_BENCHMARKING if 'non-qualified-calls' not in chosen else PROFILE_COLOR_ALL_MODULES


def profile_color(value: object, modules: Iterable[str]) -> str:
    """A #RRGGBB colour, or the suggested one of the modules."""
    text = str(value or '').strip()
    return text.upper() if re.fullmatch(r'#[0-9A-Fa-f]{6}', text) else suggested_profile_color(modules)


# The application state of the former user groups, read once by their migration.
LEGACY_FEATURE_ACTIVATION_KEY = 'feature_activation_v1'
LEGACY_WORKSPACE_ACCESS_RULES_KEY = 'workspace_access_rules_v1'
LEGACY_ACCESS_STATE_KEYS = (
    LEGACY_FEATURE_ACTIVATION_KEY, LEGACY_WORKSPACE_ACCESS_RULES_KEY, 'module_access_groups_v1', 'feature_reporting_all_users_v1',
)


@dataclass(slots=True)
class UserRecord:
    username: str
    password_hash: str
    role: str
    active: bool
    email: str = ''


# The domain of the address an account is given from its names (first.last@...), until its user or an administrator
# changes it.
DERIVED_EMAIL_DOMAIN = 'ericsson.com'


def derived_email(first_name: object, last_name: object, domain: str = DERIVED_EMAIL_DOMAIN) -> str:
    """``first.last@domain`` from the names of an account (accents dropped, spaces as dots); empty without both."""
    parts = []
    for name in (first_name, last_name):
        text = unicodedata.normalize('NFKD', str(name or '')).encode('ascii', 'ignore').decode().casefold()
        text = re.sub(r'[^a-z0-9]+', '.', text).strip('.')
        if not text:
            return ''
        parts.append(text)
    return f'{parts[0]}.{parts[1]}@{domain}'


# Chart mapping reads are memoised for a moment: one Design chart reads
# them several times. A mapping change in this process invalidates the memo
# at once; changes made by another process apply within seconds.
CHART_MAPPING_MEMO_SECONDS = 2.0
_chart_mapping_memo: dict[tuple[str, str, str], tuple[float, int, Any]] = {}
_chart_mapping_memo_lock = Lock()
_chart_mapping_generation = 0


def invalidate_chart_mapping_memo() -> None:
    global _chart_mapping_generation
    with _chart_mapping_memo_lock:
        _chart_mapping_generation += 1
        _chart_mapping_memo.clear()


def _invalidates_chart_mappings(method):
    @functools.wraps(method)
    def wrapper(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        finally:
            invalidate_chart_mapping_memo()
    return wrapper


def _default_vendor_maps() -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """The Vendor Maps (label, colour and CDR spellings) a new workspace starts with, in their order."""
    from src.config import PROJECT_ROOT

    path = PROJECT_ROOT / 'assets' / 'labels-vendors' / 'default-vendor-maps.json'
    try:
        entries = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ()
    return tuple((str(item['canonical']), str(item.get('color') or '#6F42C1'), tuple(str(alias) for alias in item.get('aliases') or []))
                 for item in entries if isinstance(item, dict) and str(item.get('canonical') or '').strip())


# The row counts of the datasets per profile (see Repository.profile_row_count), shared by every Repository.
_PROFILE_ROW_COUNTS: dict[tuple[Any, ...], int] = {}
_PROFILE_ROW_COUNTS_LOCK = Lock()


# The connection each thread keeps per workspace database between its uses (see Repository.connection).
_POOL = threading_local()


def _database_file(db_path: Any) -> tuple[str, int | None]:
    key = str(db_path)
    try:
        return key, os.stat(key).st_ino
    except OSError:
        return key, None


def _pooled_connection(db_path: Any) -> sqlite3.Connection | None:
    """The thread's connection to a database when it has one free (and the file is still the same: a restore replaces
    it), else None; it is marked in use."""
    key, inode = _database_file(db_path)
    entries = getattr(_POOL, 'entries', None)
    entry = entries.get(key) if entries else None
    if entry is None or entry['busy']:
        return None
    if entry['inode'] != inode:
        entries.pop(key, None)
        with suppress(sqlite3.Error):
            entry['connection'].close()
        return None
    try:
        entry['connection'].total_changes  # (Raises when it was closed.)
    except sqlite3.ProgrammingError:
        entries.pop(key, None)
        return None
    entry['busy'] = True
    return entry['connection']


def _reset_connection(conn: sqlite3.Connection, busy_timeout: float) -> bool:
    """Put back what a use may have changed on a connection kept for the next one (its progress handler, authorizer,
    busy timeout, row factory, the CDR tables it may write and the TEMP tables given to its SQL); False when it cannot
    be kept."""
    try:
        conn.close_cursors()
        if conn.in_transaction:
            conn.rollback()
        conn.set_progress_handler(None, 0)
        conn.set_authorizer(conn._authorize_statement)
        conn.row_factory = sqlite3.Row
        conn._shadow_ids = None
        conn._forget_given_tables()
        sqlite3.Connection.execute(conn, f"PRAGMA busy_timeout = {int(busy_timeout * 1000)}")
        conn._release_workspace_lock()
        return True
    except (sqlite3.Error, AttributeError):
        return False


def _return_pooled_connection(db_path: Any, conn: sqlite3.Connection) -> None:
    entry = (getattr(_POOL, 'entries', None) or {}).get(str(db_path))
    if entry is None or entry['connection'] is not conn:
        return
    if _reset_connection(conn, entry['timeout']):
        entry['busy'] = False
    else:
        _POOL.entries.pop(str(db_path), None)
        with suppress(sqlite3.Error):
            conn.close()


def _keep_or_close_connection(db_path: Any, conn: sqlite3.Connection, busy_timeout: float) -> None:
    """Keep a connection opened by a thread without one for the database (the first, not a nested one), else close it."""
    key, inode = _database_file(db_path)
    entries = getattr(_POOL, 'entries', None)
    if entries is None:
        entries = _POOL.entries = {}
    if key not in entries and inode is not None and _reset_connection(conn, busy_timeout):
        entries[key] = {'connection': conn, 'busy': False, 'inode': inode, 'timeout': busy_timeout}
        return
    conn.close()


def close_pooled_connections(db_path: Any = None) -> None:
    """Close the connections this thread keeps (to one database, or to all): before its file is replaced or removed."""
    entries = getattr(_POOL, 'entries', None) or {}
    for key in [key for key in entries if db_path is None or key == str(db_path)]:
        entry = entries.pop(key)
        with suppress(sqlite3.Error):
            entry['connection'].close()


class Repository:
    def __init__(self, db_path: Path, global_db_path: Path | None = None, workspace_registry_db_path: Path | None = None) -> None:
        self.db_path = db_path
        self.global_db_path = global_db_path or db_path
        self.workspace_registry_db_path = workspace_registry_db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.global_db_path.parent.mkdir(parents=True, exist_ok=True)

    # How long a connection waits for another process writing the database. Dataset worker processes,
    # which run in parallel and each write their whole dataset at once, wait much longer.
    busy_timeout_seconds = 30.0

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=self.busy_timeout_seconds, factory=_CoordinatedConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_seconds * 1000)}")
        conn.configure_workspace_write_coordinator(self.db_path)
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        shared = (_SHARED_CONNECTIONS.get() or {}).get(str(self.db_path))
        if shared is not None:
            yield shared
            return
        if workspace_store.in_postgresql(self.db_path):
            # (A workspace moved to PostgreSQL: the same queries through a sqlite3-compatible connection, see
            # workspace_store.)
            with workspace_store.connection(self.db_path, busy_seconds=self.busy_timeout_seconds) as portable:
                yield portable
            return
        # Each thread keeps one connection per database between its uses: opening one reads the whole schema of the
        # workspace (about 30 ms with the 1,800 indexes of the CDR tables of UK), and the requests open dozens, so the
        # server spent its CPU opening connections (2026-12-01). A nested use (the thread's connection is in use) opens
        # one of its own, as before.
        pooled = _pooled_connection(self.db_path)
        conn = pooled if pooled is not None else self._open_connection()
        try:
            yield conn
            conn.commit()
        except BaseException:
            if pooled is not None:
                with suppress(sqlite3.Error):
                    conn.rollback()
            raise
        finally:
            if pooled is not None:
                _return_pooled_connection(self.db_path, conn)
            else:
                _keep_or_close_connection(self.db_path, conn, self.busy_timeout_seconds)

    @contextmanager
    def shared_connection(self) -> Iterator[None]:
        """Let every connection() of this workspace in the block (this request's thread) reuse one connection.

        Opening a connection parses the whole schema of the workspace, a few milliseconds with hundreds of CDR tables,
        so reads that open many in a row (checking whether a selection is a Saved Scoring opens over a hundred) share
        one. Meant for reads: the block's writes are committed together when it ends.
        """
        shared = _SHARED_CONNECTIONS.get() or {}
        if str(self.db_path) in shared:
            yield
            return
        with self.connection() as conn:
            token = _SHARED_CONNECTIONS.set({**shared, str(self.db_path): conn})
            try:
                yield
            finally:
                _SHARED_CONNECTIONS.reset(token)

    def control_state_in_postgresql(self) -> bool:
        """Whether the control state of this application database lives in PostgreSQL (control_store): only the file
        that was moved there says so, never a copy of it (the preview of an import works on its own copy)."""
        if not control_store.marker_path(Path(self.global_db_path)).is_file():
            return False
        if not control_store.active():
            raise RuntimeError('The control state of the application lives in PostgreSQL, which is not configured or '
                               'does not answer (DATABASE_URL).')
        return True

    @contextmanager
    def global_connection(self) -> Iterator[sqlite3.Connection]:
        if self.control_state_in_postgresql():
            # (A sqlite3-compatible connection to PostgreSQL, see portable_db.)
            with control_store.connection() as portable:
                yield portable
            return
        conn = sqlite3.connect(self.global_db_path, timeout=30.0, factory=_CoordinatedConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.configure_workspace_write_coordinator(self.global_db_path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def set_global_database(self, path: Path) -> None:
        self.global_db_path = path
        self.global_db_path.parent.mkdir(parents=True, exist_ok=True)

    def set_workspace_registry_database(self, path: Path) -> None:
        self.workspace_registry_db_path = path
        self.workspace_registry_db_path.parent.mkdir(parents=True, exist_ok=True)

    def list_query_builder_queries(self) -> list[sqlite3.Row]:
        with self.connection() as conn:
            return conn.execute(
                'SELECT * FROM saved_query_builder_queries ORDER BY updated_at DESC, name COLLATE NOCASE'
            ).fetchall()

    def save_query_builder_query(self, name: str, description: str, query_sql: str, dataset_ids: list[int], username: str) -> None:
        with self.connection() as conn:
            conn.execute(
                '''INSERT INTO saved_query_builder_queries (name, description, query_sql, dataset_ids_json, created_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET description=excluded.description, query_sql=excluded.query_sql,
                       dataset_ids_json=excluded.dataset_ids_json, created_by=excluded.created_by, updated_at=excluded.updated_at''',
                (name, description, query_sql, json.dumps(dataset_ids), username, local_now_iso(), local_now_iso()),
            )

    def get_query_builder_query(self, query_id: int) -> sqlite3.Row | None:
        with self.connection() as conn:
            return conn.execute('SELECT * FROM saved_query_builder_queries WHERE id = ?', (query_id,)).fetchone()

    def delete_query_builder_query(self, query_id: int) -> bool:
        with self.connection() as conn:
            result = conn.execute('DELETE FROM saved_query_builder_queries WHERE id = ?', (query_id,))
            return result.rowcount == 1

    def set_query_builder_query_sql(self, query_id: int, query_sql: str) -> None:
        """Change only the SQL of a saved query (a renamed column), keeping who saved it."""
        with self.connection() as conn:
            conn.execute('UPDATE saved_query_builder_queries SET query_sql = ?, updated_at = ? WHERE id = ?',
                         (query_sql, local_now_iso(), query_id))

    def update_query_builder_query(self, query_id: int, name: str, description: str, query_sql: str, dataset_ids: list[int], username: str) -> bool:
        with self.connection() as conn:
            result = conn.execute(
                '''UPDATE saved_query_builder_queries
                   SET name = ?, description = ?, query_sql = ?, dataset_ids_json = ?, created_by = ?, updated_at = ?
                   WHERE id = ?''',
                (name, description, query_sql, json.dumps(dataset_ids), username, local_now_iso(), query_id),
            )
            return result.rowcount == 1

    @contextmanager
    def workspace_registry_connection(self) -> Iterator[sqlite3.Connection]:
        if self.workspace_registry_db_path is None:
            raise ValueError('The workspace registry database is not available.')
        if workspace_store.in_postgresql(self.workspace_registry_db_path):
            # (The registry moved to PostgreSQL with the workspaces: see WorkspaceRegistry.move_to_postgresql.)
            with workspace_store.connection(self.workspace_registry_db_path) as portable:
                yield portable
            return
        conn = sqlite3.connect(
            self.workspace_registry_db_path, timeout=30.0, factory=_CoordinatedConnection,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.configure_workspace_write_coordinator(self.workspace_registry_db_path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def replace_global_database_snapshot(self, snapshot_path: Path) -> None:
        """Replace the global database while preserving local transfer state."""
        source = Path(snapshot_path)
        if not source.is_file():
            raise ValueError('The configuration archive does not contain application.db.')
        try:
            with closing(sqlite3.connect(f'file:{source}?mode=ro', uri=True)) as conn, conn:
                users_table = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'"
                ).fetchone()
        except sqlite3.DatabaseError as exc:
            raise ValueError('The configuration archive contains an invalid application.db.') from exc
        if not users_table:
            raise ValueError('The configuration archive application.db does not contain the users table.')
        destination = self.global_db_path
        temporary = destination.with_name(f'.{destination.name}.importing')
        in_postgresql = self.control_state_in_postgresql()
        with workspace_write_lock(destination):
            local_transfer_offers: list[tuple[str, str, float]] = []
            if in_postgresql:
                with self.global_connection() as current:
                    local_transfer_offers = [tuple(row) for row in current.execute(
                        "SELECT id, payload_json, updated_at FROM transfer_offers").fetchall()]
            elif destination.is_file():
                with closing(sqlite3.connect(destination)) as current:
                    has_transfer_offers = current.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'transfer_offers'"
                    ).fetchone()
                    if has_transfer_offers:
                        local_transfer_offers = current.execute(
                            "SELECT id, payload_json, updated_at FROM transfer_offers"
                        ).fetchall()
            try:
                shutil.copy2(source, temporary)
                with closing(sqlite3.connect(temporary)) as imported, imported:
                    imported.row_factory = sqlite3.Row
                    self._migrate_user_roles(imported)
                    # A database of an earlier version gets the tables and columns of this one before it is used: the
                    # sign-in reads them at once.
                    self._ensure_user_access_schema(imported)
                    imported.execute(
                        """
                        CREATE TABLE IF NOT EXISTS transfer_offers (
                            id TEXT PRIMARY KEY,
                            payload_json TEXT NOT NULL,
                            updated_at REAL NOT NULL
                        )
                        """
                    )
                    imported.execute("DELETE FROM transfer_offers")
                    imported.executemany(
                        "INSERT INTO transfer_offers (id, payload_json, updated_at) VALUES (?, ?, ?)",
                        local_transfer_offers,
                    )
                if in_postgresql:
                    # The control state lives in PostgreSQL: the snapshot replaces its rows there (control_store).
                    control_store.load_sqlite(temporary)
                else:
                    for suffix in ('-wal', '-shm'):
                        Path(f'{destination}{suffix}').unlink(missing_ok=True)
                    temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)

    def remove_legacy_global_tables(self) -> list[str]:
        """Remove global-only tables left inside an old workspace database.

        Users and workspace access are owned only
        by ``config/application.db``.  Old workspace copies must never be
        available to confuse manual inspection or a future code path.
        """
        if self.db_path.resolve() == self.global_db_path.resolve() or not workspace_store.exists(self.db_path):
            return []
        removed: list[str] = []
        with self.connection() as conn:
            for table_name in ('user_workspace_access', 'users'):
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
                ).fetchone()
                if exists:
                    conn.execute(f'DROP TABLE {self._quote_identifier(table_name)}')
                    removed.append(table_name)
        return removed

    @staticmethod
    def _migrate_calculated_dimensions_table(conn: sqlite3.Connection) -> None:
        """Rename the former table without losing existing field definitions."""
        tables = {
            str(row[0]) for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('calculated_dimensions', 'autocalculated_fields')"
            )
        }
        if 'calculated_dimensions' not in tables:
            return
        if 'autocalculated_fields' not in tables:
            conn.execute('ALTER TABLE calculated_dimensions RENAME TO autocalculated_fields')
            return
        conn.execute(
            """INSERT OR REPLACE INTO autocalculated_fields (name, definition_json, position, updated_at)
               SELECT name, definition_json, position, updated_at FROM calculated_dimensions"""
        )
        conn.execute('DROP TABLE calculated_dimensions')

    @staticmethod
    def _ensure_design_filter_selection_columns(conn: sqlite3.Connection) -> None:
        columns = {str(row['name']) for row in conn.execute('PRAGMA table_info(design_filter_selections)').fetchall()}
        if 'options_json' not in columns:
            conn.execute("ALTER TABLE design_filter_selections ADD COLUMN options_json TEXT NOT NULL DEFAULT '{}'")
        if 'row_counts_json' not in columns:
            conn.execute("ALTER TABLE design_filter_selections ADD COLUMN row_counts_json TEXT NOT NULL DEFAULT '{}'")
        if 'universe_row_counts_json' not in columns:
            conn.execute("ALTER TABLE design_filter_selections ADD COLUMN universe_row_counts_json TEXT NOT NULL DEFAULT '{}'")

    @staticmethod
    def _remove_legacy_design_selection_rows(conn: sqlite3.Connection) -> None:
        """Remove the unused row-key cache retained by older workspaces."""
        conn.execute('DROP TABLE IF EXISTS design_filter_selection_rows')
        columns = {str(row['name']) for row in conn.execute('PRAGMA table_info(design_filter_selections)').fetchall()}
        if 'materialized' in columns:
            conn.execute('ALTER TABLE design_filter_selections DROP COLUMN materialized')

    def initialize(self) -> None:
        self.remove_legacy_global_tables()
        with self.connection() as conn:
            self._configure_database_journal(conn)
            self._migrate_calculated_dimensions_table(conn)
            self._rename_earlier_saved_scorings_table(conn)
            conn.executescript(SCHEMA)
            self._ensure_saved_scoring_columns(conn)
            self._large_saved_scoring_columns_last(conn)
            self._convert_scoring_jobs(conn)
            self._ensure_chart_mapping_groups(conn)
            self._ensure_design_filter_selection_columns(conn)
            self._remove_legacy_design_selection_rows(conn)
            # Functional indexes are created when reporting rows are imported
            # or refreshed. Building every newly introduced index over all
            # legacy CDR tables here can block application startup for minutes
            # on large workspaces.
            self._ensure_report_template_columns(conn)
            self._ensure_dataset_profile_columns(conn)
            self._ensure_cdr_catalogue_columns(conn)
            # Normalised inventory snapshots (built from the inventory datasets; see network_inventory).
            from src.modules.network.network_inventory import ensure_inventory_schema
            ensure_inventory_schema(conn)
            # The sessions of the Layer3 Logs datasets (see l3_dt_logs).
            from src.modules.cdr.l3_dt_logs import ensure_workspace_schema as ensure_l3_dt_logs_schema
            ensure_l3_dt_logs_schema(conn)
            self._drop_retired_report_jobs(conn)
            self._cleanup_duplicate_datasets(conn)
            self._migrate_legacy_vendor_mapping_profiles(conn)
            self._migrate_vendor_field_names(conn)
            self._refresh_vendor_filter_options(conn)
            self._rename_mixed_vendor_labels(conn)
            if 'origin' not in {str(row[1]) for row in conn.execute('PRAGMA table_info(audit_logs)')}:
                # Where each event ran (Executed by); the events of earlier versions take it from their action.
                conn.execute("ALTER TABLE audit_logs ADD COLUMN origin TEXT NOT NULL DEFAULT ''")
            self._migrate_process_event_users(conn)
            self._rename_bugs_report_events(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO dataset_profiles (dataset_id, status, progress, updated_at)
                SELECT id, 'queued', 0, ? FROM datasets
                """,
                (local_now_iso(),),
            )
        with self.global_connection() as conn:
            self._configure_database_journal(conn)
            self._rename_bugs_report_identifiers(conn)
            # PPT Designer was PPT Dashboards: its module key in the profiles, the tickets and the backup settings.
            migrate_ppt_designer_application_database(conn)
            conn.executescript(GLOBAL_SCHEMA)
            self._migrate_user_roles(conn)
            self._ensure_user_access_schema(conn)
            self._ensure_ticket_columns(conn)
            # Seed the three local accounts exactly once, for a brand-new
            # empty application database.  Later starts must never recreate
            # deleted or renamed accounts, nor reset roles or passwords.
            bootstrap_done = conn.execute(
                "SELECT 1 FROM application_state WHERE key = 'bootstrap_users_created'"
            ).fetchone()
            has_users = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            if not bootstrap_done and not has_users:
                for username, password, role in (
                    ('super', 'super123', 'super-admin'),
                    ('admin', 'admin123', 'admin'),
                    ('demo', 'demo123', 'user-viewer'),
                ):
                    conn.execute(
                        "INSERT INTO users (username, password_hash, role, active, created_at) VALUES (?, ?, ?, 1, ?)",
                        (username, hash_password(password), role, local_now_iso()),
                    )

            if not bootstrap_done:
                conn.execute(
                    "INSERT INTO application_state (key, value) VALUES ('bootstrap_users_created', '1')"
                )
            # The three shipped accounts are intended to be usable immediately
            # in the bootstrap workspace. Add the membership idempotently.
            for username in ('super', 'admin', 'demo'):
                row = conn.execute(
                    'SELECT id, workspace_ids_json FROM users WHERE username COLLATE NOCASE = ?',
                    (username,),
                ).fetchone()
                if not row:
                    continue
                workspace_ids = self._workspace_ids_from_json(row['workspace_ids_json'])
                if 'default' not in workspace_ids:
                    workspace_ids.append('default')
                    conn.execute(
                        'UPDATE users SET workspace_ids_json = ? WHERE id = ?',
                        (self._workspace_ids_json(workspace_ids), int(row['id'])),
                    )

    @staticmethod
    def _rename_bugs_report_identifiers(conn: sqlite3.Connection) -> None:
        """Ticket Center was Bugs Report: its tables, the module key in the Modules Profiles and Interface Settings, and
        the notices told to the super-admins take their Ticket Center names, keeping every ticket and setting."""
        tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        for former, current in (('bug_reports', 'tickets'), ('bug_report_comments', 'ticket_comments'),
                                ('bug_report_attachments', 'ticket_attachments')):
            if former not in tables:
                continue
            if current in tables and not conn.execute(f'SELECT 1 FROM {current} LIMIT 1').fetchone():
                conn.execute(f'DROP TABLE {current}')
                tables.discard(current)
            if current not in tables:
                conn.execute(f'ALTER TABLE {former} RENAME TO {current}')
                tables.add(current)
        for table in ('ticket_comments', 'ticket_attachments'):
            if table in tables and 'bug_id' in {str(row[1]) for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}:
                conn.execute(f'ALTER TABLE {table} RENAME COLUMN bug_id TO ticket_id')
        conn.execute('DROP INDEX IF EXISTS idx_bug_report_comments_bug')
        conn.execute('DROP INDEX IF EXISTS idx_bug_report_attachments_bug')
        if 'admin_notices_seen' in tables:
            conn.execute("UPDATE admin_notices_seen SET kind = 'ticket' WHERE kind = 'bug_report'")
        if 'modules_profiles' in tables:
            for row in conn.execute('SELECT id, modules_json FROM modules_profiles WHERE modules_json LIKE ?', ('%"bugs-report"%',)).fetchall():
                conn.execute('UPDATE modules_profiles SET modules_json = ? WHERE id = ?',
                             (str(row[1]).replace('"bugs-report"', '"ticket-center"'), int(row[0])))
        if 'application_state' in tables:
            conn.execute('UPDATE application_state SET value = replace(value, ?, ?) WHERE key = ?',
                         ('"bugs-report"', '"ticket-center"', MODULES_ADDED_TO_PROFILES_STATE_KEY))
            row = conn.execute('SELECT value FROM application_state WHERE key = ?', (MODULE_LABELS_STATE_KEY,)).fetchone()
            try:
                labels = json.loads(row[0]) if row else {}
            except (TypeError, ValueError):
                labels = {}
            if isinstance(labels, dict) and 'bugs-report' in labels:
                entry = labels.pop('bugs-report')
                if isinstance(entry, dict) and entry.get('tab_icon') == 'bugs-report':
                    entry['tab_icon'] = 'ticket-center'
                labels.setdefault('ticket-center', entry)
                conn.execute('UPDATE application_state SET value = ? WHERE key = ?', (json.dumps(labels, sort_keys=True), MODULE_LABELS_STATE_KEY))

    @staticmethod
    def _rename_bugs_report_events(conn: sqlite3.Connection) -> None:
        """The App Events of Bugs Report, as Ticket Center was called, take the Ticket Center actions and pages."""
        conn.execute("UPDATE audit_logs SET action = 'ticket_' || substr(action, 12), details = replace(details, ?, ?) "
                     "WHERE action LIKE 'bug\\_report\\_%' ESCAPE '\\'", ('"bug_id"', '"ticket_id"'))
        conn.execute("UPDATE audit_logs SET details = replace(details, ?, ?) WHERE action = 'admin_notices_seen' AND details LIKE ?",
                     ('"bug_reports"', '"tickets"', '%"bug_reports"%'))
        conn.execute("UPDATE audit_logs SET origin = 'module:ticket-center' WHERE origin = 'module:bugs-report'")
        conn.execute("UPDATE audit_logs SET origin = 'public:ticket-center' WHERE origin = 'public:bug-report'")

    @staticmethod
    def _ensure_ticket_columns(conn: sqlite3.Connection) -> None:
        """The type of each ticket of Ticket Center: the tickets of before the types are bugs."""
        if 'ticket_type' not in {str(row[1]) for row in conn.execute('PRAGMA table_info(tickets)').fetchall()}:
            conn.execute("ALTER TABLE tickets ADD COLUMN ticket_type TEXT NOT NULL DEFAULT 'bug'")

    @staticmethod
    def _migrate_user_roles(conn: sqlite3.Connection) -> None:
        """Rename the legacy user role while preserving existing accounts."""
        columns = {str(row[1]) for row in conn.execute('PRAGMA table_info(users)').fetchall()}
        if 'role' in columns:
            conn.execute("UPDATE users SET role = 'user-viewer' WHERE role = 'user'")

    @staticmethod
    def _ensure_chart_mapping_role_column(conn: sqlite3.Connection) -> None:
        """The Role (Focus or Exclude) and the NR Modes of each label, also in a workspace database written before them
        (another workspace than the open one, such as one exported or transferred)."""
        columns = {str(row[1]) for row in conn.execute('PRAGMA table_info(chart_mapping_groups)').fetchall()}
        if 'role' not in columns:
            conn.execute("ALTER TABLE chart_mapping_groups ADD COLUMN role TEXT NOT NULL DEFAULT ''")
        if 'nr_modes' not in columns:
            conn.execute("ALTER TABLE chart_mapping_groups ADD COLUMN nr_modes TEXT NOT NULL DEFAULT ''")

    @staticmethod
    def _check_operator_roles(conn: sqlite3.Connection, mapping_type: str) -> None:
        """At least one Operator label is not excluded: every analysis would have no operator otherwise (the change is
        then undone)."""
        if mapping_type != 'operator':
            return
        try:
            roles = [normalize_mapping_role(row[0]) for row in conn.execute(
                "SELECT role FROM chart_mapping_groups WHERE mapping_type = 'operator'").fetchall()]
        except sqlite3.OperationalError:
            # A workspace database written before the Roles: no label is excluded.
            return
        if roles and all(role == 'exclude' for role in roles):
            raise ValueError('At least one Operator label must not be excluded: every analysis, filter and report '
                             'would be left without operators.')

    @staticmethod
    def _ensure_chart_mapping_groups(conn: sqlite3.Connection) -> None:
        """Migrate the former hardcoded chart order and colours into workspace data."""
        Repository._ensure_chart_mapping_role_column(conn)
        defaults = {
            # A new workspace has no Operator Maps: those of the country chosen for it are added when
            # it is created (assets/labels-operators, see workspace_countries).
            'operator': (),
            # The Vendor Maps a new workspace starts with: assets/labels-vendors/default-vendor-maps.json.
            'vendor': _default_vendor_maps(),
        }
        defaults_seeded = conn.execute(
            "SELECT 1 FROM workspace_state WHERE key = 'chart_mapping_defaults_v1'"
        ).fetchone()
        for mapping_type, entries in defaults.items():
            alias_table = f'{mapping_type}_mappings'
            if not defaults_seeded:
                for position, (canonical, color, aliases) in enumerate(entries):
                    conn.execute(
                        'INSERT OR IGNORE INTO chart_mapping_groups '
                        '(mapping_type, canonical_value, position, color) VALUES (?, ?, ?, ?)',
                        (mapping_type, canonical, position, color),
                    )
                    conn.executemany(
                        f'INSERT OR IGNORE INTO {alias_table} (source_value, canonical_value) VALUES (?, ?)',
                        [(source, canonical) for source in (canonical, *aliases)],
                    )
            existing = conn.execute(
                f'SELECT DISTINCT canonical_value FROM {alias_table} ORDER BY canonical_value COLLATE NOCASE'
            ).fetchall()
            next_position = int(conn.execute(
                'SELECT COALESCE(MAX(position), -1) + 1 FROM chart_mapping_groups WHERE mapping_type = ?',
                (mapping_type,),
            ).fetchone()[0])
            for row in existing:
                canonical = str(row['canonical_value']).strip()
                inserted = conn.execute(
                    'INSERT OR IGNORE INTO chart_mapping_groups '
                    '(mapping_type, canonical_value, position, color) VALUES (?, ?, ?, ?)',
                    (mapping_type, canonical, next_position, '#6F42C1'),
                )
                if inserted.rowcount:
                    next_position += 1
        if not defaults_seeded:
            conn.execute(
                "INSERT INTO workspace_state (key, value) VALUES ('chart_mapping_defaults_v1', '1')"
            )
        # Workspaces seeded before the unified Vodafone/Three vendor rule also
        # receive its Ericsson (Mixed) and Mixed (non-Ericsson) groups, once.
        if not conn.execute("SELECT 1 FROM workspace_state WHERE key = 'vendor_mixed_groups_v2'").fetchone():
            mixed_groups = ('Ericsson (Mixed)', 'Mixed (non-Ericsson)')
            for canonical, color, aliases in [entry for entry in defaults['vendor'] if entry[0] in mixed_groups]:
                position = int(conn.execute(
                    "SELECT COALESCE(MAX(position), -1) + 1 FROM chart_mapping_groups WHERE mapping_type = 'vendor'"
                ).fetchone()[0])
                conn.execute(
                    'INSERT OR IGNORE INTO chart_mapping_groups (mapping_type, canonical_value, position, color) VALUES (?, ?, ?, ?)',
                    ('vendor', canonical, position, color),
                )
                conn.executemany(
                    'INSERT OR IGNORE INTO vendor_mappings (source_value, canonical_value) VALUES (?, ?)',
                    [(source, canonical) for source in (canonical, *aliases)],
                )
            conn.execute("INSERT INTO workspace_state (key, value) VALUES ('vendor_mixed_groups_v2', '1')")
    @staticmethod
    def _configure_database_journal(conn: sqlite3.Connection) -> None:
        """Enable concurrent readers once, outside request-time connections.

        Changing ``synchronous`` on every connection can itself fail while a
        background writer owns the database.  WAL is persistent, so database
        initialization is the appropriate place to select it; NORMAL then
        applies to the initialization and migration work performed by this
        connection without turning ordinary reads into configuration writes.
        """
        current_mode = str(conn.execute('PRAGMA journal_mode').fetchone()[0]).casefold()
        if current_mode != 'wal':
            selected_mode = str(conn.execute('PRAGMA journal_mode=WAL').fetchone()[0]).casefold()
            if selected_mode != 'wal':
                raise sqlite3.OperationalError(f'Unable to enable WAL journal mode (selected {selected_mode}).')
        conn.execute('PRAGMA synchronous=NORMAL')

    @staticmethod
    def _workspace_ids_from_json(value: object) -> list[str]:
        try:
            values = json.loads(str(value or '[]'))
        except (TypeError, ValueError):
            values = []
        if not isinstance(values, list):
            return []
        return sorted({str(item).strip() for item in values if str(item).strip()})

    @classmethod
    def _workspace_ids_json(cls, workspace_ids: list[str]) -> str:
        return json.dumps(sorted({str(item).strip() for item in workspace_ids if str(item).strip()}))

    # The tables and columns of the accounts are checked in full when the database is opened (and an imported one before
    # it is used); a read of the accounts checks them again at most once a minute in a process: Super Admin checked them
    # once per user, and the background tasks of every open page once a second (ticket #244).
    USER_ACCESS_SCHEMA_SECONDS = 60.0
    _user_access_schema_checked: dict[str, float] = {}

    def _ensure_user_access_schema_once(self, conn: sqlite3.Connection) -> None:
        """_ensure_user_access_schema, but its tables and columns only once a minute in this process."""
        key = str(self.global_db_path)
        if monotonic() - Repository._user_access_schema_checked.get(key, -self.USER_ACCESS_SCHEMA_SECONDS) \
                < self.USER_ACCESS_SCHEMA_SECONDS:
            # (The tables and columns are there: only what a read mends at once.)
            self._repair_user_access_rows(conn)
            return
        self._ensure_user_access_schema(conn)
        Repository._user_access_schema_checked[key] = monotonic()

    def _ensure_user_access_schema(self, conn: sqlite3.Connection) -> None:
        """Create the user access tables and columns, and move the access saved by earlier versions to them."""
        # Modules Profiles were first stored as module_profiles, with users.module_profile_id.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'module_profiles'").fetchone():
            renamed = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'modules_profiles'").fetchone()
            if renamed and not conn.execute('SELECT 1 FROM modules_profiles LIMIT 1').fetchone():
                conn.execute('DROP TABLE modules_profiles')
                renamed = None
            if not renamed:
                conn.execute('DROP INDEX IF EXISTS idx_module_profiles_name_nocase')
                conn.execute('ALTER TABLE module_profiles RENAME TO modules_profiles')
        former_columns = {str(row['name']) for row in conn.execute('PRAGMA table_info(users)').fetchall()}
        if 'module_profile_id' in former_columns and 'modules_profile_id' not in former_columns:
            conn.execute('ALTER TABLE users RENAME COLUMN module_profile_id TO modules_profile_id')
        conn.executescript(GLOBAL_SCHEMA)
        user_columns = {str(row['name']) for row in conn.execute('PRAGMA table_info(users)').fetchall()}
        if 'workspace_ids_json' not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN workspace_ids_json TEXT NOT NULL DEFAULT '[]'")
        if 'modules_profile_id' not in user_columns:
            conn.execute('ALTER TABLE users ADD COLUMN modules_profile_id INTEGER')
        for column in ('first_name', 'last_name'):
            if column not in user_columns:
                conn.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if 'access_requested_at' not in user_columns:
            # Inactive editors and viewers of earlier versions are taken as access requests waiting since they were created.
            conn.execute("ALTER TABLE users ADD COLUMN access_requested_at TEXT NOT NULL DEFAULT ''")
            conn.execute("UPDATE users SET access_requested_at = created_at WHERE active = 0 AND role IN ('user-viewer', 'user-editor')")
        if 'last_login_at' not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN last_login_at TEXT NOT NULL DEFAULT ''")
        if 'email' not in user_columns:
            # The accounts of earlier versions get first.last@ericsson.com from their names, which their users and the
            # administrators can change; an address two accounts would share is left empty.
            conn.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
            derived = {int(row['id']): derived_email(row['first_name'], row['last_name'])
                       for row in conn.execute('SELECT id, first_name, last_name FROM users').fetchall()}
            counts: dict[str, int] = {}
            for address in derived.values():
                counts[address] = counts.get(address, 0) + 1
            conn.executemany('UPDATE users SET email = ? WHERE id = ?',
                             [(address, user_id) for user_id, address in derived.items() if address and counts[address] == 1])
        # How often each user is emailed of the NQ calls (ticket #194): empty is the default (a daily summary).
        if 'nq_email_frequency' not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN nq_email_frequency TEXT NOT NULL DEFAULT ''")
        if 'nq_email_own_changes' not in user_columns:
            conn.execute('ALTER TABLE users ADD COLUMN nq_email_own_changes INTEGER NOT NULL DEFAULT 0')
        # And of its tickets: empty is the default (at once).
        if 'ticket_email_frequency' not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN ticket_email_frequency TEXT NOT NULL DEFAULT ''")
        # The modules an account sees besides those of its Modules Profile.
        if 'extra_modules_json' not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN extra_modules_json TEXT NOT NULL DEFAULT '[]'")
        # The identity of each account, Modules Profile and Workspace Group, which never changes: a Users & Access import
        # finds them again by it after a rename.
        for table in ('users', 'modules_profiles', 'workspace_groups'):
            if 'uid' not in {str(row['name']) for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN uid TEXT NOT NULL DEFAULT ''")
        old_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'user_workspace_access'"
        ).fetchone()
        if old_table:
            for row in conn.execute(
                'SELECT user_id, workspace_id FROM user_workspace_access ORDER BY user_id, workspace_id'
            ).fetchall():
                current = conn.execute(
                    'SELECT workspace_ids_json FROM users WHERE id = ?', (int(row['user_id']),)
                ).fetchone()
                if not current:
                    continue
                workspace_ids = self._workspace_ids_from_json(current['workspace_ids_json'])
                workspace_ids.append(str(row['workspace_id']))
                conn.execute(
                    'UPDATE users SET workspace_ids_json = ? WHERE id = ?',
                    (self._workspace_ids_json(workspace_ids), int(row['user_id'])),
                )
            conn.execute('DROP TABLE user_workspace_access')
        self._migrate_user_groups(conn)
        self._repair_user_access_rows(conn)

    def _repair_user_access_rows(self, conn: sqlite3.Connection) -> None:
        """What every read of the accounts mends at once: an identity for the accounts, Modules Profiles and Workspace
        Groups written without one, and the Modules Profiles of the accounts."""
        for table in ('users', 'modules_profiles', 'workspace_groups'):
            # (Looked at first: a write takes the write lock of the database, which every read of the accounts would wait for.)
            if conn.execute(f"SELECT 1 FROM {table} WHERE uid = '' LIMIT 1").fetchone():
                conn.execute(f"UPDATE {table} SET uid = lower(hex(randomblob(16))) WHERE uid = ''")
        self._ensure_modules_profiles(conn)

    def _registered_workspace_ids(self) -> set[str] | None:
        """The workspace ids of the registry, or None when it cannot be read."""
        if self.workspace_registry_db_path is None or not workspace_store.exists(self.workspace_registry_db_path):
            return None
        try:
            with closing(workspace_store.connect(f'file:{self.workspace_registry_db_path}?mode=ro', uri=True, timeout=5)) as registry:
                return {str(row[0]) for row in registry.execute('SELECT id FROM workspaces')}
        except sqlite3.Error:
            return None

    def _migrate_user_groups(self, conn: sqlite3.Connection) -> None:
        """Split the former user groups, used both for workspaces and for modules, into Modules Profiles and Workspace Groups.

        A group named in a Features Activation rule becomes a Modules Profile with the modules it gave; the other groups,
        and module groups that also opened workspaces, become Workspace Groups with the workspaces Workspace Access
        granted to them, with the same members. Every account but the super-admins gets the profile of its module group,
        a profile with every module of its module groups when it had several, or else a profile with the modules it saw.
        The workspaces granted to a role become grants of its accounts.
        """

        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'user_groups'").fetchone():
            return
        state = {str(row['key']): str(row['value']) for row in conn.execute(
            f"SELECT key, value FROM application_state WHERE key IN ({', '.join('?' for _ in LEGACY_ACCESS_STATE_KEYS)})",
            LEGACY_ACCESS_STATE_KEYS,
        )}

        def stored(key: str) -> dict[str, Any]:
            try:
                value = json.loads(state.get(key) or '{}')
            except (TypeError, ValueError):
                value = {}
            return value if isinstance(value, dict) else {}

        def numbers(values: object) -> set[int]:
            return {int(value) for value in values if str(value).isdigit()} if isinstance(values, list) else set()

        module_keys = [key for key, _name in MAIN_MODULES]
        rules: dict[str, dict[str, Any]] = {}
        for raw_key, raw in stored(LEGACY_FEATURE_ACTIVATION_KEY).items():
            key = FORMER_MODULE_KEYS.get(str(raw_key), str(raw_key))
            if key not in module_keys or not isinstance(raw, dict):
                continue
            if 'mode' in raw and 'default' not in raw:
                raw = {'default': 'all' if raw.get('mode') == 'all' else 'none',
                       'allow': {kind: raw.get(kind) or [] for kind in ('roles', 'groups', 'users')}}
            principals = {}
            for kind in ('allow', 'deny'):
                value = raw.get(kind) if isinstance(raw.get(kind), dict) else {}
                roles = value.get('roles') if isinstance(value.get('roles'), list) else []
                principals[kind] = ({str(role) for role in roles}, numbers(value.get('groups')), numbers(value.get('users')))
            rules[key] = {'default': 'none' if raw.get('default') == 'none' else 'all', **principals}

        def modules_of(role: str, user_id: int | None, group_ids: set[int]) -> list[str]:
            """The modules the former rules gave: Forbidden first, then Allowed, then the default."""
            given = []
            for key in module_keys:
                rule = rules.get(key)
                if rule is None:
                    allowed = True
                else:
                    allowed = rule['default'] == 'all'
                    for kind, result in (('deny', False), ('allow', True)):
                        roles, groups, users = rule[kind]
                        if role in roles or groups & group_ids or user_id in users:
                            allowed = result
                            break
                if allowed:
                    given.append(key)
            return given

        groups = conn.execute('SELECT id, name, description FROM user_groups ORDER BY id').fetchall()
        members: dict[int, set[int]] = {}
        for row in conn.execute('SELECT group_id, user_id FROM user_group_members').fetchall():
            members.setdefault(int(row['group_id']), set()).add(int(row['user_id']))
        module_group_ids = {group_id for rule in rules.values() for kind in ('allow', 'deny') for group_id in rule[kind][1]}
        registered = self._registered_workspace_ids()
        profile_modules: dict[int, list[str]] = {}

        def add_profile(name: str, description: str, modules: list[str]) -> int:
            unique_name, suffix = name.strip() or 'Profile', 2
            while conn.execute('SELECT 1 FROM modules_profiles WHERE name = ? COLLATE NOCASE', (unique_name,)).fetchone():
                unique_name, suffix = f'{name.strip() or "Profile"} ({suffix})', suffix + 1
            profile_id = int(conn.execute(
                'INSERT INTO modules_profiles (name, description, modules_json, color, is_default, created_at) VALUES (?, ?, ?, ?, 0, ?)',
                (unique_name, description, json.dumps(modules), suggested_profile_color(modules), local_now_iso()),
            ).lastrowid)
            profile_modules[profile_id] = modules
            return profile_id

        def profile_for(modules: list[str], name: str) -> int:
            return next((profile_id for profile_id, given in profile_modules.items() if given == modules), None) or add_profile(name, '', modules)

        group_profiles = {
            int(group['id']): add_profile(str(group['name']), str(group['description'] or ''), modules_of('', None, {int(group['id'])}))
            for group in groups if int(group['id']) in module_group_ids
        }
        names = {int(group['id']): str(group['name']) for group in groups}
        users = conn.execute('SELECT id, username, role, workspace_ids_json FROM users ORDER BY id').fetchall()
        for user in users:
            if str(user['role']) == 'super-admin':
                continue
            user_id = int(user['id'])
            user_groups = {group_id for group_id, member_ids in members.items() if user_id in member_ids}
            chosen = sorted(group_id for group_id in user_groups if group_id in group_profiles)
            if len(chosen) == 1:
                profile_id = group_profiles[chosen[0]]
            elif chosen:
                given = {key for group_id in chosen for key in profile_modules[group_profiles[group_id]]}
                profile_id = profile_for([key for key in module_keys if key in given], ' + '.join(names[group_id] for group_id in chosen))
            else:
                profile_id = profile_for(modules_of(str(user['role']), user_id, user_groups), f"Modules of {user['username']}")
            conn.execute('UPDATE users SET modules_profile_id = ? WHERE id = ?', (profile_id, user_id))
        default_id = profile_for(modules_of('', None, set()), 'Default')
        conn.execute('UPDATE modules_profiles SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END', (default_id,))

        workspace_rules = {str(workspace_id): rule for workspace_id, rule in stored(LEGACY_WORKSPACE_ACCESS_RULES_KEY).items()
                           if isinstance(rule, dict) and (registered is None or str(workspace_id) in registered)}
        for group in groups:
            group_id = int(group['id'])
            workspace_ids = sorted(workspace_id for workspace_id, rule in workspace_rules.items() if group_id in numbers(rule.get('groups')))
            if group_id in module_group_ids and not workspace_ids:
                continue
            new_id = int(conn.execute(
                'INSERT INTO workspace_groups (name, description, workspace_ids_json, created_at) VALUES (?, ?, ?, ?)',
                (str(group['name']), str(group['description'] or ''), json.dumps(workspace_ids), local_now_iso()),
            ).lastrowid)
            conn.executemany('INSERT OR IGNORE INTO workspace_group_members (group_id, user_id) VALUES (?, ?)',
                             [(new_id, user_id) for user_id in sorted(members.get(group_id, set()))])
        for user in users:
            granted = [workspace_id for workspace_id, rule in workspace_rules.items()
                       if str(user['role']) != 'super-admin' and isinstance(rule.get('roles'), list) and str(user['role']) in rule['roles']]
            if granted:
                conn.execute('UPDATE users SET workspace_ids_json = ? WHERE id = ?', (
                    self._workspace_ids_json(self._workspace_ids_from_json(user['workspace_ids_json']) + granted), int(user['id'])))
        conn.execute('DROP TABLE user_group_members')
        conn.execute('DROP TABLE user_groups')
        conn.execute(f"DELETE FROM application_state WHERE key IN ({', '.join('?' for _ in LEGACY_ACCESS_STATE_KEYS)})",
                     LEGACY_ACCESS_STATE_KEYS)

    @staticmethod
    def _ensure_modules_profiles(conn: sqlite3.Connection) -> None:
        """Create the Modules Profiles of a new deployment, keep exactly one default profile and give a colour to the
        profiles without one."""
        if 'color' not in {str(row['name']) for row in conn.execute('PRAGMA table_info(modules_profiles)').fetchall()}:
            conn.execute("ALTER TABLE modules_profiles ADD COLUMN color TEXT NOT NULL DEFAULT ''")
        rows = conn.execute('SELECT id, name, is_default, modules_json, color FROM modules_profiles ORDER BY id').fetchall()
        recorded = conn.execute('SELECT value FROM application_state WHERE key = ?', (MODULES_ADDED_TO_PROFILES_STATE_KEY,)).fetchone()
        try:
            added = set(json.loads(recorded['value'])) if recorded else set()
        except (TypeError, ValueError):
            added = set()
        if set(MODULES_ADDED_TO_EVERY_PROFILE) - added:
            for row in rows:
                modules = json.loads(row['modules_json'] or '[]')
                modules = modules if isinstance(modules, list) else []
                missing = [module for module in MODULES_ADDED_TO_EVERY_PROFILE if module not in added and module not in modules]
                if missing:
                    conn.execute('UPDATE modules_profiles SET modules_json = ? WHERE id = ?', (json.dumps([*modules, *missing]), int(row['id'])))
            conn.execute('INSERT OR REPLACE INTO application_state (key, value) VALUES (?, ?)',
                         (MODULES_ADDED_TO_PROFILES_STATE_KEY, json.dumps(sorted(added | set(MODULES_ADDED_TO_EVERY_PROFILE)))))
        if not rows:
            for name, description, modules, color, default in DEFAULT_MODULES_PROFILES:
                conn.execute(
                    'INSERT INTO modules_profiles (name, description, modules_json, color, is_default, created_at) VALUES (?, ?, ?, ?, ?, ?)',
                    (name, description, json.dumps(list(modules)), color, int(default), local_now_iso()),
                )
            conn.execute('INSERT OR REPLACE INTO application_state (key, value) VALUES (?, ?)',
                         (PROFILES_ADDED_TO_DEPLOYMENTS_STATE_KEY, json.dumps(sorted(PROFILES_ADDED_TO_EVERY_DEPLOYMENT))))
            return
        recorded = conn.execute('SELECT value FROM application_state WHERE key = ?', (PROFILES_ADDED_TO_DEPLOYMENTS_STATE_KEY,)).fetchone()
        try:
            added_profiles = set(json.loads(recorded['value'])) if recorded else set()
        except (TypeError, ValueError):
            added_profiles = set()
        if set(PROFILES_ADDED_TO_EVERY_DEPLOYMENT) - added_profiles:
            existing = {str(row['name']).casefold() for row in rows}
            for name, description, modules, color, _default in DEFAULT_MODULES_PROFILES:
                if name in PROFILES_ADDED_TO_EVERY_DEPLOYMENT and name not in added_profiles and name.casefold() not in existing:
                    conn.execute(
                        'INSERT INTO modules_profiles (name, description, modules_json, color, is_default, created_at) VALUES (?, ?, ?, ?, 0, ?)',
                        (name, description, json.dumps(list(modules)), color, local_now_iso()),
                    )
            conn.execute('INSERT OR REPLACE INTO application_state (key, value) VALUES (?, ?)',
                         (PROFILES_ADDED_TO_DEPLOYMENTS_STATE_KEY, json.dumps(sorted(added_profiles | set(PROFILES_ADDED_TO_EVERY_DEPLOYMENT)))))
        for row in rows:
            if not row['color']:
                modules = json.loads(row['modules_json'] or '[]')
                conn.execute('UPDATE modules_profiles SET color = ? WHERE id = ?',
                             (suggested_profile_color(modules if isinstance(modules, list) else []), int(row['id'])))
        defaults = [row for row in rows if row['is_default']]
        if len(defaults) != 1:
            kept = defaults[0] if defaults else next((row for row in rows if str(row['name']).casefold() == 'all modules'), rows[0])
            conn.execute('UPDATE modules_profiles SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END', (int(kept['id']),))

    def list_user_workspace_ids(self, user_id: int) -> list[str]:
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            row = conn.execute('SELECT workspace_ids_json FROM users WHERE id = ?', (user_id,)).fetchone()
            return self._workspace_ids_from_json(row['workspace_ids_json']) if row else []

    @staticmethod
    def _profile_modules(value: object) -> list[str]:
        """The modules of a stored profile, in the order of the main tabs."""
        try:
            stored = json.loads(str(value or '[]'))
        except (TypeError, ValueError):
            stored = []
        chosen = {FORMER_MODULE_KEYS.get(str(item), str(item)) for item in stored} if isinstance(stored, list) else set()
        return [key for key, _name in MAIN_MODULES if key in chosen]

    def list_modules_profiles(self) -> list[dict[str, Any]]:
        """Modules Profiles ordered by name, with their modules in tab order and their accounts.

        An account without a profile, or with a deleted one, has the default profile. A super-admin sees every
        module unless it is given a profile, so only the super-admins with one belong to a profile.
        """
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            rows = conn.execute(
                'SELECT id, name, description, modules_json, color, is_default, created_at FROM modules_profiles '
                'ORDER BY name COLLATE NOCASE, id'
            ).fetchall()
            users = conn.execute('SELECT id, role, modules_profile_id FROM users ORDER BY id').fetchall()
        profile_ids = {int(row['id']) for row in rows}
        default_id = next((int(row['id']) for row in rows if row['is_default']), None)
        member_ids: dict[int | None, list[int]] = {}
        for user in users:
            profile_id = user['modules_profile_id']
            profile_id = int(profile_id) if profile_id is not None and int(profile_id) in profile_ids else None
            if profile_id is None and str(user['role']) == 'super-admin':
                continue
            member_ids.setdefault(default_id if profile_id is None else profile_id, []).append(int(user['id']))
        return [
            {'id': int(row['id']), 'name': str(row['name']), 'description': str(row['description'] or ''),
             'modules': self._profile_modules(row['modules_json']),
             'color': profile_color(row['color'], self._profile_modules(row['modules_json'])), 'is_default': bool(row['is_default']),
             'created_at': str(row['created_at'] or ''), 'member_ids': member_ids.get(int(row['id']), [])}
            for row in rows
        ]

    def save_modules_profile(self, profile_id: int | None, name: str, description: str, modules: Iterable[str],
                             color: str | None = None) -> int:
        """Create (profile_id None) or update a Modules Profile; returns its ID. A colour of None keeps the colour of
        the profile (a new one gets the suggested colour of its modules)."""
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError('Profile name cannot be empty.')
        chosen = {str(module) for module in modules}
        selected = [key for key, _name in MAIN_MODULES if key in chosen]
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            duplicate = conn.execute('SELECT id FROM modules_profiles WHERE name = ? COLLATE NOCASE', (normalized_name,)).fetchone()
            if duplicate and (profile_id is None or int(duplicate['id']) != int(profile_id)):
                raise ValueError(f'A profile named {normalized_name} already exists.')
            if profile_id is None:
                return int(conn.execute(
                    'INSERT INTO modules_profiles (name, description, modules_json, color, is_default, created_at) VALUES (?, ?, ?, ?, 0, ?)',
                    (normalized_name, description.strip(), json.dumps(selected), profile_color(color, selected), local_now_iso()),
                ).lastrowid)
            if conn.execute(
                'UPDATE modules_profiles SET name = ?, description = ?, modules_json = ? WHERE id = ?',
                (normalized_name, description.strip(), json.dumps(selected), int(profile_id)),
            ).rowcount == 0:
                raise ValueError('Profile not found.')
            if color is not None:
                conn.execute('UPDATE modules_profiles SET color = ? WHERE id = ?', (profile_color(color, selected), int(profile_id)))
        return int(profile_id)

    def set_default_modules_profile(self, profile_id: int) -> None:
        """The profile of the accounts without one."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            if not conn.execute('SELECT 1 FROM modules_profiles WHERE id = ?', (int(profile_id),)).fetchone():
                raise ValueError('Profile not found.')
            conn.execute('UPDATE modules_profiles SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END', (int(profile_id),))

    def delete_modules_profile(self, profile_id: int) -> None:
        """Delete a profile; its accounts get the default profile."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            row = conn.execute('SELECT is_default FROM modules_profiles WHERE id = ?', (int(profile_id),)).fetchone()
            if not row:
                raise ValueError('Profile not found.')
            if row['is_default']:
                raise ValueError('The default profile cannot be deleted: make another profile the default first.')
            conn.execute('DELETE FROM modules_profiles WHERE id = ?', (int(profile_id),))
            conn.execute('UPDATE users SET modules_profile_id = NULL WHERE modules_profile_id = ?', (int(profile_id),))

    def set_users_modules_profile(self, user_ids: Iterable[int], profile_id: int | None) -> None:
        """Give some accounts a profile; None gives them the default profile, and every module to super-admins."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            if profile_id is not None and not conn.execute('SELECT 1 FROM modules_profiles WHERE id = ?', (int(profile_id),)).fetchone():
                raise ValueError('Profile not found.')
            conn.executemany('UPDATE users SET modules_profile_id = ? WHERE id = ?',
                             [(profile_id, int(user_id)) for user_id in dict.fromkeys(user_ids)])

    def set_user_extra_modules(self, user_id: int, modules: Iterable[str]) -> list[str]:
        """The modules an account sees besides those of its Modules Profile (in tab order). Returns them."""
        chosen = {str(module) for module in modules}
        selected = [key for key, _name in MAIN_MODULES if key in chosen]
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            if conn.execute('UPDATE users SET extra_modules_json = ? WHERE id = ?', (json.dumps(selected), int(user_id))).rowcount == 0:
                raise ValueError('User not found.')
        return selected

    def user_modules(self) -> dict[str, Any]:
        """The modules of every account by username: those of the other accounts, those of the super-admins with a
        profile (the others see every module), and those of the default profile. The extra modules of an account are
        added to those of its profile."""
        profiles = self.list_modules_profiles()
        default = next((set(profile['modules']) for profile in profiles if profile['is_default']), set())
        modules_by_user = {user_id: set(profile['modules']) for profile in profiles for user_id in profile['member_ids']}
        profile_by_user = {user_id: profile for profile in profiles for user_id in profile['member_ids']}
        users = self.list_users()
        default_profile = next((profile for profile in profiles if profile['is_default']), None)
        return {
            'default': default,
            'default_profile': {'name': default_profile['name'], 'color': default_profile['color']} if default_profile else None,
            # The name and colour of the profile of every account but the super-admins without one.
            'profiles': {str(row['username']).casefold(): {'name': profile_by_user[int(row['id'])]['name'], 'color': profile_by_user[int(row['id'])]['color']}
                         for row in users if int(row['id']) in profile_by_user},
            'users': {str(row['username']).casefold(): set(modules_by_user.get(int(row['id']), default)) | set(self._profile_modules(row['extra_modules_json']))
                      for row in users if str(row['role']) != 'super-admin'},
            'super_admins': {str(row['username']).casefold(): set(modules_by_user[int(row['id'])]) | set(self._profile_modules(row['extra_modules_json']))
                             for row in users if str(row['role']) == 'super-admin' and int(row['id']) in modules_by_user},
            # The extra modules of each account, for the Users table and the header.
            'extra': {str(row['username']).casefold(): self._profile_modules(row['extra_modules_json']) for row in users},
        }

    def list_workspace_groups(self) -> list[dict[str, Any]]:
        """Workspace Groups ordered by name, with their workspaces and members. Super-admins open every workspace, so
        they are never members."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            rows = conn.execute(
                'SELECT id, name, description, workspace_ids_json, created_at FROM workspace_groups ORDER BY name COLLATE NOCASE, id'
            ).fetchall()
            members = conn.execute(
                "SELECT m.group_id, m.user_id FROM workspace_group_members m JOIN users u ON u.id = m.user_id "
                "WHERE u.role != 'super-admin' ORDER BY m.user_id"
            ).fetchall()
        member_ids: dict[int, list[int]] = {}
        for row in members:
            member_ids.setdefault(int(row['group_id']), []).append(int(row['user_id']))
        return [
            {'id': int(row['id']), 'name': str(row['name']), 'description': str(row['description'] or ''),
             'workspace_ids': self._workspace_ids_from_json(row['workspace_ids_json']),
             'created_at': str(row['created_at'] or ''), 'member_ids': member_ids.get(int(row['id']), [])}
            for row in rows
        ]

    def save_workspace_group(self, group_id: int | None, name: str, description: str, workspace_ids: Iterable[str]) -> int:
        """Create (group_id None) or update a Workspace Group with the workspaces it opens; returns its ID."""
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError('Group name cannot be empty.')
        workspaces_json = self._workspace_ids_json(list(workspace_ids))
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            duplicate = conn.execute('SELECT id FROM workspace_groups WHERE name = ? COLLATE NOCASE', (normalized_name,)).fetchone()
            if duplicate and (group_id is None or int(duplicate['id']) != int(group_id)):
                raise ValueError(f'A group named {normalized_name} already exists.')
            if group_id is None:
                return int(conn.execute(
                    'INSERT INTO workspace_groups (name, description, workspace_ids_json, created_at) VALUES (?, ?, ?, ?)',
                    (normalized_name, description.strip(), workspaces_json, local_now_iso()),
                ).lastrowid)
            if conn.execute(
                'UPDATE workspace_groups SET name = ?, description = ?, workspace_ids_json = ? WHERE id = ?',
                (normalized_name, description.strip(), workspaces_json, int(group_id)),
            ).rowcount == 0:
                raise ValueError('Group not found.')
        return int(group_id)

    def delete_workspace_group(self, group_id: int) -> None:
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            if conn.execute('DELETE FROM workspace_groups WHERE id = ?', (int(group_id),)).rowcount == 0:
                raise ValueError('Group not found.')
            conn.execute('DELETE FROM workspace_group_members WHERE group_id = ?', (int(group_id),))

    def set_user_workspace_groups(self, user_id: int, group_ids: Iterable[int]) -> None:
        """Replace the Workspace Groups an account belongs to."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            known = {int(row['id']) for row in conn.execute('SELECT id FROM workspace_groups').fetchall()}
            conn.execute('DELETE FROM workspace_group_members WHERE user_id = ?', (int(user_id),))
            conn.executemany(
                'INSERT OR IGNORE INTO workspace_group_members (group_id, user_id) VALUES (?, ?)',
                [(int(group_id), int(user_id)) for group_id in dict.fromkeys(group_ids) if int(group_id) in known],
            )

    def change_workspace_group_members(self, group_id: int, *, add: Iterable[int] = (), remove: Iterable[int] = ()) -> None:
        """Add accounts to a Workspace Group and remove others from it."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            if not conn.execute('SELECT 1 FROM workspace_groups WHERE id = ?', (int(group_id),)).fetchone():
                raise ValueError('Group not found.')
            known = {int(row['id']) for row in conn.execute('SELECT id FROM users').fetchall()}
            conn.executemany('DELETE FROM workspace_group_members WHERE group_id = ? AND user_id = ?',
                             [(int(group_id), int(user_id)) for user_id in dict.fromkeys(remove)])
            conn.executemany('INSERT OR IGNORE INTO workspace_group_members (group_id, user_id) VALUES (?, ?)',
                             [(int(group_id), int(user_id)) for user_id in dict.fromkeys(add) if int(user_id) in known])

    def set_workspace_groups_of_workspace(self, workspace_id: str, group_ids: Iterable[int]) -> None:
        """Make a workspace part of exactly the given Workspace Groups."""
        selected = {int(group_id) for group_id in group_ids}
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            for row in conn.execute('SELECT id, workspace_ids_json FROM workspace_groups').fetchall():
                workspace_ids = [item for item in self._workspace_ids_from_json(row['workspace_ids_json']) if item != str(workspace_id)]
                if int(row['id']) in selected:
                    workspace_ids.append(str(workspace_id))
                conn.execute('UPDATE workspace_groups SET workspace_ids_json = ? WHERE id = ?',
                             (self._workspace_ids_json(workspace_ids), int(row['id'])))

    def user_has_workspace_access(self, username: str, workspace_id: str) -> bool:
        """A user opens a workspace granted to them or to one of their Workspace Groups."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            row = conn.execute(
                'SELECT id, workspace_ids_json FROM users WHERE username COLLATE NOCASE = ?',
                (username.strip(),),
            ).fetchone()
            if not row:
                return False
            if str(workspace_id) in self._workspace_ids_from_json(row['workspace_ids_json']):
                return True
            groups = conn.execute(
                'SELECT g.workspace_ids_json FROM workspace_groups g JOIN workspace_group_members m ON m.group_id = g.id '
                'WHERE m.user_id = ?', (int(row['id']),),
            ).fetchall()
        return any(str(workspace_id) in self._workspace_ids_from_json(group['workspace_ids_json']) for group in groups)

    def users_with_workspace_access(self, workspace_id: str) -> set[str]:
        """The usernames (casefolded) that open a workspace granted to them or to one of their Workspace Groups: what
        ``user_has_workspace_access`` tells of each user, for every user in two reads (a list of users asked it of each one,
        two reads per user, ticket #244)."""
        wanted = str(workspace_id)
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            users = conn.execute('SELECT id, username, workspace_ids_json FROM users').fetchall()
            groups = conn.execute(
                'SELECT m.user_id, g.workspace_ids_json FROM workspace_groups g '
                'JOIN workspace_group_members m ON m.group_id = g.id').fetchall()
        by_group = {int(row['user_id']) for row in groups
                    if wanted in self._workspace_ids_from_json(row['workspace_ids_json'])}
        return {str(row['username']).strip().casefold() for row in users
                if int(row['id']) in by_group or wanted in self._workspace_ids_from_json(row['workspace_ids_json'])}

    def set_user_workspace_access(self, user_id: int, workspace_ids: list[str]) -> None:
        unique_ids = sorted({str(item).strip() for item in workspace_ids if str(item).strip()})
        with self.global_connection() as conn:
            conn.executescript(GLOBAL_SCHEMA)
            self._ensure_user_access_schema_once(conn)
            user = conn.execute('SELECT username FROM users WHERE id = ?', (user_id,)).fetchone()
            if user and str(user['username']).casefold() in {'super', 'admin', 'demo'} and 'default' not in unique_ids:
                unique_ids.append('default')
                unique_ids.sort()
            conn.execute('UPDATE users SET workspace_ids_json = ? WHERE id = ?', (json.dumps(unique_ids), user_id))

    def set_workspace_user_access(self, workspace_id: str, usernames: list[str]) -> None:
        """Replace one workspace's membership using current, case-insensitive usernames."""
        normalized_workspace_id = str(workspace_id).strip()
        selected_usernames = {str(username).strip().casefold() for username in usernames if str(username).strip()}
        if normalized_workspace_id == 'default':
            selected_usernames.update({'super', 'admin', 'demo'})
        with self.global_connection() as conn:
            conn.executescript(GLOBAL_SCHEMA)
            self._ensure_user_access_schema_once(conn)
            for row in conn.execute('SELECT id, username, workspace_ids_json FROM users').fetchall():
                workspace_ids = self._workspace_ids_from_json(row['workspace_ids_json'])
                workspace_ids = [item for item in workspace_ids if item != normalized_workspace_id]
                if str(row['username']).casefold() in selected_usernames:
                    workspace_ids.append(normalized_workspace_id)
                conn.execute(
                    'UPDATE users SET workspace_ids_json = ? WHERE id = ?',
                    (self._workspace_ids_json(workspace_ids), int(row['id'])),
                )

    def grant_all_workspace_access(self, workspace_id: str) -> None:
        with self.global_connection() as conn:
            conn.executescript(GLOBAL_SCHEMA)
            self._ensure_user_access_schema_once(conn)
            for row in conn.execute('SELECT id, workspace_ids_json FROM users').fetchall():
                workspace_ids = self._workspace_ids_from_json(row['workspace_ids_json'])
                workspace_ids.append(str(workspace_id))
                conn.execute('UPDATE users SET workspace_ids_json = ? WHERE id = ?', (self._workspace_ids_json(workspace_ids), int(row['id'])))

    def has_workspace_access_entries(self) -> bool:
        with self.global_connection() as conn:
            conn.executescript(GLOBAL_SCHEMA)
            self._ensure_user_access_schema_once(conn)
            return any(self._workspace_ids_from_json(row['workspace_ids_json']) for row in conn.execute('SELECT workspace_ids_json FROM users'))

    def _ensure_cdr_catalogue_columns(self, conn: sqlite3.Connection) -> None:
        existing_columns = {row['name'] for row in conn.execute("PRAGMA table_info(cdr_catalogues)").fetchall()}
        if existing_columns and 'campaigns_json' not in existing_columns:
            # NULL marks catalogues whose Campaigns have not been read yet.
            conn.execute("ALTER TABLE cdr_catalogues ADD COLUMN campaigns_json TEXT")
        if existing_columns and 'operators_json' not in existing_columns:
            conn.execute("ALTER TABLE cdr_catalogues ADD COLUMN operators_json TEXT")
        for column in ('vendors_only_json', 'g_level_1_json', 'g_level_2_json', 'clusters_json'):
            if existing_columns and column not in existing_columns:
                conn.execute(f"ALTER TABLE cdr_catalogues ADD COLUMN {column} TEXT")

    def _ensure_dataset_profile_columns(self, conn: sqlite3.Connection) -> None:
        existing_columns = {row['name'] for row in conn.execute("PRAGMA table_info(dataset_profiles)").fetchall()}
        if 'normalization_version' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN normalization_version INTEGER NOT NULL DEFAULT 1")
        if 'vendor_mapping_applied' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN vendor_mapping_applied INTEGER NOT NULL DEFAULT 0")
        if 'vendor_values_complete' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN vendor_values_complete INTEGER NOT NULL DEFAULT 0")
        if 'region_mapping_applied' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN region_mapping_applied INTEGER NOT NULL DEFAULT 0")
        if 'region_mapping_dataset_id' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN region_mapping_dataset_id INTEGER")
        if 'cluster_mapping_applied' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN cluster_mapping_applied INTEGER NOT NULL DEFAULT 0")
        if 'cluster_mapping_dataset_id' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN cluster_mapping_dataset_id INTEGER")
        if 'processing_started_at' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN processing_started_at TEXT")
        if 'processing_queued_at' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN processing_queued_at TEXT")
        if 'processing_options_json' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN processing_options_json TEXT NOT NULL DEFAULT '{}'")
        if 'processing_step' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN processing_step TEXT NOT NULL DEFAULT ''")
        if 'nr_mode' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN nr_mode TEXT")
        if 'cdr_stage' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN cdr_stage TEXT")
            # The CDRs uploaded before Daily CDRs existed are Final CDRs.
            kinds = tuple(sorted(CDR_STAGE_KINDS))
            conn.execute(
                f"UPDATE dataset_profiles SET cdr_stage = 'final' "
                f"WHERE LOWER(COALESCE(dataset_kind, '')) IN ({', '.join('?' for _ in kinds)})", kinds,
            )
        if 'in_combined' not in existing_columns:
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN in_combined TEXT NOT NULL DEFAULT 'auto'")
        if 'combined_mode' in existing_columns:
            # The choice was first saved as combined_mode (include/exclude); it is now Active? (yes/no).
            conn.execute("ALTER TABLE dataset_profiles DROP COLUMN combined_mode")
        if 'polygon_operator' in existing_columns and 'dataset_operator' not in existing_columns:
            # The Operator column first held only the Operator of Vendor polygons.
            conn.execute("ALTER TABLE dataset_profiles RENAME COLUMN polygon_operator TO dataset_operator")
        elif 'dataset_operator' not in existing_columns:
            # The Operator of a reference dataset: Vendor polygons and Network Inventories.
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN dataset_operator TEXT")
        if 'mapping_operators' not in existing_columns:
            # The Operators a Multivendor Mapping applies to, as a JSON list (NULL: read from its cells once processed).
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN mapping_operators TEXT")
        if 'snapshot_date' not in existing_columns:
            # The date of the network an inventory describes (empty: the date in its name or its upload date).
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN snapshot_date TEXT")
        if 'campaign' not in existing_columns:
            # The Campaign of a CDR chosen by the user (NULL: suggested from its file name and NR Mode).
            conn.execute("ALTER TABLE dataset_profiles ADD COLUMN campaign TEXT")
        # Region polygons were first the "mapping_region" kind; they are now Regions, like Clusters.
        conn.execute("UPDATE dataset_profiles SET dataset_kind = 'regions' WHERE dataset_kind = 'mapping_region'")
        self._backfill_dataset_nr_modes(conn)

    @staticmethod
    def _backfill_dataset_nr_modes(conn: sqlite3.Connection, dataset_id: int | None = None) -> None:
        """Suggest a missing CDR NR Mode and stage (Final, Weekly or Daily) from its file name and clear them for other files."""
        kinds = tuple(sorted(NR_MODE_DATASET_KINDS))
        placeholders = ', '.join('?' for _ in kinds)
        scope = ' AND d.id = ?' if dataset_id is not None else ''
        scope_parameters = (dataset_id,) if dataset_id is not None else ()
        rows = conn.execute(
            f"""
            SELECT d.id, d.file_name FROM datasets d
            JOIN dataset_profiles p ON p.dataset_id = d.id
            WHERE LOWER(COALESCE(p.dataset_kind, '')) IN ({placeholders})
              AND COALESCE(p.nr_mode, '') NOT IN ('NSA', 'SA'){scope}
            """,
            (*kinds, *scope_parameters),
        ).fetchall()
        conn.executemany(
            'UPDATE dataset_profiles SET nr_mode = ? WHERE dataset_id = ?',
            [(infer_nr_mode(row['file_name']), int(row['id'])) for row in rows],
        )
        conn.execute(
            f"""
            UPDATE dataset_profiles SET nr_mode = NULL
            WHERE nr_mode IS NOT NULL AND LOWER(COALESCE(dataset_kind, '')) NOT IN ({placeholders})
            """ + (' AND dataset_id = ?' if dataset_id is not None else ''),
            (*kinds, *scope_parameters),
        )
        stage_rows = conn.execute(
            f"""
            SELECT d.id, d.file_name FROM datasets d
            JOIN dataset_profiles p ON p.dataset_id = d.id
            WHERE LOWER(COALESCE(p.dataset_kind, '')) IN ({placeholders})
              AND COALESCE(p.cdr_stage, '') NOT IN ('final', 'weekly', 'daily'){scope}
            """,
            (*kinds, *scope_parameters),
        ).fetchall()
        conn.executemany(
            'UPDATE dataset_profiles SET cdr_stage = ? WHERE dataset_id = ?',
            [(infer_cdr_stage(row['file_name']), int(row['id'])) for row in stage_rows],
        )
        conn.execute(
            f"""
            UPDATE dataset_profiles SET cdr_stage = NULL
            WHERE cdr_stage IS NOT NULL AND LOWER(COALESCE(dataset_kind, '')) NOT IN ({placeholders})
            """ + (' AND dataset_id = ?' if dataset_id is not None else ''),
            (*kinds, *scope_parameters),
        )

    @staticmethod
    def _catalogue_json(values: Iterable[str]) -> str:
        return json.dumps(sorted({str(value).strip() for value in values if str(value).strip()}, key=str.casefold))

    def replace_cdr_catalogue(
        self, dataset_id: int, *, vendors: Iterable[str], regions: Iterable[str], cities: Iterable[str],
        campaigns: Iterable[str] | None = None, operators: Iterable[str] | None = None,
        vendors_only: Iterable[str] | None = None,
        g_level_1: Iterable[str] | None = None, g_level_2: Iterable[str] | None = None,
        clusters: Iterable[str] | None = None,
    ) -> None:
        """Persist the lightweight universe catalogues derived from one CDR.

        Optional catalogue fields preserve their cached values when omitted.
        """
        normalized = self._catalogue_json
        vendors_only_json = None if vendors_only is None else normalized(vendors_only)
        campaigns_json = None if campaigns is None else normalized(campaigns)
        operators_json = None if operators is None else normalized(operators)
        g_level_1_json = None if g_level_1 is None else normalized(g_level_1)
        g_level_2_json = None if g_level_2 is None else normalized(g_level_2)
        clusters_json = None if clusters is None else normalized(clusters)
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO cdr_catalogues (dataset_id, vendors_json, vendors_only_json, regions_json, cities_json, campaigns_json, operators_json, g_level_1_json, g_level_2_json, clusters_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dataset_id) DO UPDATE SET
                    vendors_json = excluded.vendors_json,
                    vendors_only_json = COALESCE(excluded.vendors_only_json, cdr_catalogues.vendors_only_json),
                    regions_json = excluded.regions_json,
                    cities_json = excluded.cities_json,
                    campaigns_json = COALESCE(excluded.campaigns_json, cdr_catalogues.campaigns_json),
                    operators_json = COALESCE(excluded.operators_json, cdr_catalogues.operators_json),
                    g_level_1_json = COALESCE(excluded.g_level_1_json, cdr_catalogues.g_level_1_json),
                    g_level_2_json = COALESCE(excluded.g_level_2_json, cdr_catalogues.g_level_2_json),
                    clusters_json = COALESCE(excluded.clusters_json, cdr_catalogues.clusters_json),
                    updated_at = excluded.updated_at
                """,
                (dataset_id, normalized(vendors), vendors_only_json, normalized(regions), normalized(cities), campaigns_json, operators_json, g_level_1_json, g_level_2_json, clusters_json, local_now_iso()),
            )

    def missing_cdr_source_level_ids(self, dataset_ids: Iterable[int]) -> list[int]:
        """Return CDRs whose environment source levels have not been cached."""
        ids = list(dict.fromkeys(int(value) for value in dataset_ids))
        if not ids:
            return []
        with self.connection() as conn:
            rows = conn.execute(
                f"SELECT dataset_id FROM cdr_catalogues WHERE dataset_id IN ({','.join('?' for _ in ids)}) "
                "AND g_level_1_json IS NOT NULL AND g_level_2_json IS NOT NULL", ids,
            ).fetchall()
        cached = {int(row['dataset_id']) for row in rows}
        return [value for value in ids if value not in cached]

    def set_cdr_source_levels(self, dataset_id: int, g_level_1: Iterable[str], g_level_2: Iterable[str]) -> None:
        """Cache source levels independently without replacing other catalogue fields."""
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO cdr_catalogues (dataset_id, g_level_1_json, g_level_2_json, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(dataset_id) DO UPDATE SET "
                "g_level_1_json = excluded.g_level_1_json, g_level_2_json = excluded.g_level_2_json, "
                "updated_at = excluded.updated_at",
                (dataset_id, self._catalogue_json(g_level_1), self._catalogue_json(g_level_2), local_now_iso()),
            )

    def cdr_source_level_values(self, dataset_ids: Iterable[int]) -> dict[str, list[str]]:
        """Read distinct environment selector choices from lightweight CDR caches."""
        ids = list(dict.fromkeys(int(value) for value in dataset_ids))
        values: dict[str, set[str]] = {'G_Level_1': set(), 'G_Level_2': set()}
        if ids:
            with self.connection() as conn:
                rows = conn.execute(
                    f"SELECT g_level_1_json, g_level_2_json FROM cdr_catalogues "
                    f"WHERE dataset_id IN ({','.join('?' for _ in ids)})", ids,
                ).fetchall()
            for row in rows:
                for field in values:
                    values[field].update(json.loads(row[f'{field.lower()}_json'] or '[]'))
        return {field: sorted(items, key=str.casefold) for field, items in values.items()}

    def set_cdr_catalogue_campaigns(self, dataset_id: int, campaigns: Iterable[str]) -> None:
        """Store the Campaigns read once from a CDR catalogued before they were cached."""
        with self.connection() as conn:
            conn.execute(
                'UPDATE cdr_catalogues SET campaigns_json = ?, updated_at = ? WHERE dataset_id = ?',
                (self._catalogue_json(campaigns), local_now_iso(), int(dataset_id)),
            )

    def missing_cdr_campaign_ids(self, dataset_ids: Iterable[int]) -> list[int]:
        """Identify catalogued CDRs whose Campaigns have not been read yet."""
        ids = [int(dataset_id) for dataset_id in dataset_ids]
        if not ids:
            return []
        with self.connection() as conn:
            rows = conn.execute(
                f"SELECT dataset_id FROM cdr_catalogues WHERE campaigns_json IS NULL AND dataset_id IN ({','.join('?' for _ in ids)})",
                ids,
            ).fetchall()
        missing = {int(row['dataset_id']) for row in rows}
        return [dataset_id for dataset_id in ids if dataset_id in missing]

    def cdr_catalogues_by_dataset(self, dataset_ids: Iterable[int]) -> dict[int, dict[str, list[str]]]:
        """Read lightweight cached universes in one query, never materialized CDR rows."""
        ids = list(dict.fromkeys(int(value) for value in dataset_ids))
        if not ids:
            return {}
        fields = ('vendors', 'vendors_only', 'regions', 'clusters', 'cities', 'campaigns', 'operators')
        with self.connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM cdr_catalogues WHERE dataset_id IN ({','.join('?' for _ in ids)})", ids,
            ).fetchall()
        catalogues = {value: {field: [] for field in fields} for value in ids}
        for row in rows:
            for field in fields:
                try:
                    values = json.loads(row[f'{field}_json'] or '[]')
                    catalogues[int(row['dataset_id'])][field] = sorted(
                        {str(value).strip() for value in values if str(value).strip()}, key=str.casefold,
                    )
                except (TypeError, json.JSONDecodeError):
                    continue
        # Vendor_Operator: the Operator_Vendor values the other way round, split at a known Operator.
        from src.modules.mapping.mapping_order import swap_operator_vendors

        operator_groups = self.list_operator_mapping_groups()
        for catalogue in catalogues.values():
            groups = [*operator_groups, *({'canonical': name} for name in catalogue['operators'])]
            catalogue['vendor_operators'] = sorted(
                set(swap_operator_vendors(catalogue['vendors'], groups)), key=str.casefold,
            )
        return catalogues

    def cdr_catalogue_values(self, dataset_ids: Iterable[int] | None = None) -> dict[str, list[str]]:
        """Return de-duplicated cached CDR universes, preserving the all-CDR default."""
        dataset_ids = list(dataset_ids) if dataset_ids is not None else []
        if not dataset_ids:
            with self.connection() as conn:
                dataset_ids = [int(row[0]) for row in conn.execute('SELECT dataset_id FROM cdr_catalogues')]
        catalogues = self.cdr_catalogues_by_dataset(dataset_ids)
        return {field: sorted({value for catalogue in catalogues.values() for value in catalogue[field]}, key=str.casefold)
                for field in ('vendors', 'vendors_only', 'vendor_operators', 'regions', 'clusters', 'cities', 'campaigns', 'operators')}

    def missing_cdr_vendor_only_ids(self, dataset_ids: Iterable[int]) -> list[int]:
        """Identify CDRs whose Vendor_Only cache has not been populated."""
        ids = list(dict.fromkeys(int(value) for value in dataset_ids))
        if not ids:
            return []
        with self.connection() as conn:
            cached = {int(row[0]) for row in conn.execute(
                f"SELECT dataset_id FROM cdr_catalogues WHERE vendors_only_json IS NOT NULL AND dataset_id IN ({','.join('?' for _ in ids)})", ids,
            )}
        return [dataset_id for dataset_id in ids if dataset_id not in cached]

    def missing_cdr_cluster_ids(self, dataset_ids: Iterable[int]) -> list[int]:
        """Identify CDRs whose Cluster catalogue has not been read yet."""
        ids = list(dict.fromkeys(int(value) for value in dataset_ids))
        if not ids:
            return []
        with self.connection() as conn:
            cached = {int(row[0]) for row in conn.execute(
                f"SELECT dataset_id FROM cdr_catalogues WHERE clusters_json IS NOT NULL AND dataset_id IN ({','.join('?' for _ in ids)})", ids,
            )}
        return [dataset_id for dataset_id in ids if dataset_id not in cached]

    def set_cdr_catalogue_clusters(self, dataset_id: int, clusters: Iterable[str]) -> None:
        """Cache the Clusters of one CDR, including an intentionally empty universe."""
        with self.connection() as conn:
            conn.execute(
                'INSERT INTO cdr_catalogues (dataset_id, clusters_json, updated_at) VALUES (?, ?, ?) '
                'ON CONFLICT(dataset_id) DO UPDATE SET clusters_json = excluded.clusters_json, updated_at = excluded.updated_at',
                (dataset_id, self._catalogue_json(clusters), local_now_iso()),
            )

    def set_cdr_catalogue_vendor_only(self, dataset_id: int, vendors: Iterable[str]) -> None:
        """Cache Vendor_Only independently, including an intentionally empty universe."""
        with self.connection() as conn:
            conn.execute(
                'INSERT INTO cdr_catalogues (dataset_id, vendors_only_json, updated_at) VALUES (?, ?, ?) '
                'ON CONFLICT(dataset_id) DO UPDATE SET vendors_only_json = excluded.vendors_only_json, updated_at = excluded.updated_at',
                (dataset_id, self._catalogue_json(vendors), local_now_iso()),
            )

    def missing_cdr_operator_ids(self, dataset_ids: Iterable[int]) -> list[int]:
        """Identify legacy catalogue rows that need a one-time Operator backfill."""
        ids = list(dict.fromkeys(int(value) for value in dataset_ids))
        if not ids:
            return []
        with self.connection() as conn:
            return [int(row[0]) for row in conn.execute(
                f"SELECT dataset_id FROM cdr_catalogues WHERE operators_json IS NULL AND dataset_id IN ({','.join('?' for _ in ids)})", ids,
            )]

    def set_cdr_catalogue_operators(self, dataset_id: int, operators: Iterable[str]) -> None:
        """Persist a one-time Operator backfill without changing other dimensions."""
        with self.connection() as conn:
            conn.execute('UPDATE cdr_catalogues SET operators_json = ?, updated_at = ? WHERE dataset_id = ?',
                         (self._catalogue_json(operators), local_now_iso(), int(dataset_id)))

    def missing_cdr_catalogue_ids(self, dataset_ids: Iterable[int]) -> list[int]:
        """CDRs without a complete catalogue: none at all, or a partial row.

        Single-universe backfills (Vendor, Cluster, Campaign…) can create a row
        before the full catalogue exists; only a full catalogue stores Operators.
        """
        ids = [int(dataset_id) for dataset_id in dataset_ids]
        if not ids:
            return []
        with self.connection() as conn:
            rows = conn.execute(
                f"SELECT dataset_id FROM cdr_catalogues WHERE operators_json IS NOT NULL "
                f"AND dataset_id IN ({','.join('?' for _ in ids)})",
                ids,
            ).fetchall()
        known = {int(row['dataset_id']) for row in rows}
        return [dataset_id for dataset_id in ids if dataset_id not in known]

    def _migrate_legacy_vendor_mapping_profiles(self, conn: sqlite3.Connection) -> None:
        """Mark pre-profile mappings once, without reopening source CDR files."""
        candidates = conn.execute(
            """
            SELECT p.dataset_id
            FROM dataset_profiles p
            WHERE p.status = 'ready'
              AND p.dataset_kind IN ('data', 'voice', 'speech')
              AND COALESCE(p.vendor_mapping_applied, 0) = 0
            """
        ).fetchall()
        for candidate in candidates:
            dataset_id = int(candidate['dataset_id'])
            table_name = self.dataset_rows_table_name(dataset_id)
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            if not exists:
                continue
            columns = [row['name'] for row in conn.execute(f"PRAGMA table_info({self._quote_identifier(table_name)})").fetchall()]
            vendor_column = next((column for column in columns if column == 'vendor'), None)
            if not vendor_column:
                continue
            quoted_table = self._quote_identifier(table_name)
            quoted_vendor = self._quote_identifier(vendor_column)
            mapped = conn.execute(
                f"""
                SELECT 1 FROM {quoted_table}
                WHERE LOWER(TRIM(CAST({quoted_vendor} AS TEXT))) LIKE 'vodafone_%'
                   OR LOWER(TRIM(CAST({quoted_vendor} AS TEXT))) LIKE '3_%'
                LIMIT 1
                """
            ).fetchone()
            if mapped:
                conn.execute(
                    "UPDATE dataset_profiles SET vendor_mapping_applied = 1 WHERE dataset_id = ?",
                    (dataset_id,),
                )

    VENDOR_FIELDS_MIGRATION_KEY = 'cdr_vendor_fields_operator_vendor_v1'

    def _migrate_vendor_field_names(self, conn: sqlite3.Connection) -> None:
        """Rename the CDR Vendor to Operator_Vendor and Vendor_Only to Vendor, once per workspace.

        Operators without a vendor, stored as their Operator name, become
        "<Operator> - All" in Operator_Vendor as in Vendor. Vendor inventories
        keep their source columns.
        """
        if conn.execute('SELECT 1 FROM workspace_state WHERE key = ?', (self.VENDOR_FIELDS_MIGRATION_KEY,)).fetchone():
            return
        dataset_ids = [int(row['dataset_id']) for row in conn.execute(
            "SELECT dataset_id FROM dataset_profiles WHERE dataset_kind IN ('data', 'voice', 'speech')"
        ).fetchall()]
        tables = [self.dataset_rows_table_name(dataset_id) for dataset_id in dataset_ids]
        tables += [self.reporting_rows_table_name(kind) for kind in ('data', 'voice', 'speech')]
        for table in tables:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
                self._rename_vendor_fields(conn, table)
        if dataset_ids:
            marks = ', '.join('?' for _ in dataset_ids)
            # Catalogues, cached selections and analyses are rebuilt from the renamed fields.
            conn.execute(f'DELETE FROM cdr_catalogues WHERE dataset_id IN ({marks})', dataset_ids)
            conn.execute(f'UPDATE dataset_profiles SET updated_at = ? WHERE dataset_id IN ({marks})', [local_now_iso(), *dataset_ids])
            conn.execute('DELETE FROM design_filter_selections')
        conn.execute('INSERT OR REPLACE INTO workspace_state (key, value) VALUES (?, ?)', (self.VENDOR_FIELDS_MIGRATION_KEY, '1'))

    MIXED_VENDOR_LABELS_MIGRATION_KEY = 'vendor_mixed_labels_v3'
    # Former labels of the mixed Vendor groups; the one containing the other goes first.
    MIXED_VENDOR_LABEL_RENAMES = (('Non-Ericsson_Mixed', 'Mixed (non-Ericsson)'), ('Ericsson_Mixed', 'Ericsson (Mixed)'))

    @staticmethod
    def _migrate_process_event_users(conn: sqlite3.Connection) -> None:
        """The App Events the application recorded under the name of a process (such as ``import``) belong to
        ``system``, with which process it was in their details; the migration is recorded in App Events."""
        moved: dict[str, int] = {}
        for (username, action), details in PROCESS_EVENT_DETAILS.items():
            count = conn.execute(
                "UPDATE audit_logs SET username = 'system', details = ? WHERE username = ? AND action = ?",
                (details, username, action),
            ).rowcount
            if count:
                moved[username] = moved.get(username, 0) + count
        if moved:
            conn.execute(
                "INSERT INTO audit_logs (username, action, details, created_at) VALUES ('system', ?, ?, ?)",
                ('migrate_app_event_users', json.dumps({'events': sum(moved.values()), 'users': sorted(moved)}),
                 local_now_iso()),
            )

    def _rename_mixed_vendor_labels(self, conn: sqlite3.Connection) -> None:
        """Store the mixed Vendor groups with the labels shown in the interface, once per workspace.

        CDR rows, Vendor Maps, report templates, saved queries, filters and every other stored
        setting replace ``Non-Ericsson_Mixed`` with ``Mixed (non-Ericsson)`` and ``Ericsson_Mixed``
        with ``Ericsson (Mixed)``. The audit log keeps its history.
        """
        if conn.execute('SELECT 1 FROM workspace_state WHERE key = ?', (self.MIXED_VENDOR_LABELS_MIGRATION_KEY,)).fetchone():
            return

        def renamed(value):
            if isinstance(value, bytes):
                for old, new in self.MIXED_VENDOR_LABEL_RENAMES:
                    value = value.replace(old.encode(), new.encode())
                return value
            for old, new in self.MIXED_VENDOR_LABEL_RENAMES:
                value = value.replace(old, new)
            return value

        tables = [str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name <> 'audit_logs'"
        ).fetchall()]
        for table in tables:
            quoted_table = self._quote_identifier(table)
            columns = [str(row['name']) for row in conn.execute(f'PRAGMA table_info({quoted_table})')]
            if table.startswith(('dataset_rows_', 'reporting_rows_')):
                # CDR rows hold the mixed groups in their vendor fields only, renamed in one pass per table.
                assignments, matches = [], []
                for column in [column for column in columns if 'vendor' in column.casefold()]:
                    quoted_column = self._quote_identifier(column)
                    expression = quoted_column
                    for old, new in self.MIXED_VENDOR_LABEL_RENAMES:
                        expression = f"REPLACE({expression}, '{old}', '{new}')"
                    found = f"(typeof({quoted_column}) = 'text' AND instr({quoted_column}, 'Ericsson_Mixed') > 0)"
                    assignments.append(f'{quoted_column} = CASE WHEN {found} THEN {expression} ELSE {quoted_column} END')
                    matches.append(found)
                if assignments:
                    conn.execute(f"UPDATE {quoted_table} SET {', '.join(assignments)} WHERE {' OR '.join(matches)}")
                continue
            matches = ' OR '.join(
                f"instr(CAST({self._quote_identifier(column)} AS TEXT), 'Ericsson_Mixed') > 0" for column in columns
            )
            if not matches:
                continue
            for row in conn.execute(f'SELECT rowid AS row_id, * FROM {quoted_table} WHERE {matches}').fetchall():
                changes = {
                    column: renamed(row[column]) for column in columns
                    if isinstance(row[column], (str, bytes)) and renamed(row[column]) != row[column]
                }
                if not changes:
                    continue
                assignments = ', '.join(f'{self._quote_identifier(column)} = ?' for column in changes)
                values = [sqlite3.Binary(value) if isinstance(value, bytes) else value for value in changes.values()]
                conn.execute(f'UPDATE OR IGNORE {quoted_table} SET {assignments} WHERE rowid = ?', [*values, row['row_id']])
        # A renamed Vendor Maps label that already existed keeps the existing row.
        conn.execute("DELETE FROM vendor_mappings WHERE instr(source_value, 'Ericsson_Mixed') > 0 OR instr(canonical_value, 'Ericsson_Mixed') > 0")
        conn.execute("DELETE FROM chart_mapping_groups WHERE instr(canonical_value, 'Ericsson_Mixed') > 0")
        # Cached selections are rebuilt from the renamed values.
        conn.execute('DELETE FROM design_filter_selections')
        conn.execute('INSERT OR REPLACE INTO workspace_state (key, value) VALUES (?, ?)', (self.MIXED_VENDOR_LABELS_MIGRATION_KEY, '1'))

    VENDOR_FILTER_OPTIONS_MIGRATION_KEY = 'dataset_filter_options_vendor_fields_v1'

    def _refresh_vendor_filter_options(self, conn: sqlite3.Connection) -> None:
        """Rebuild the stored Operator_Vendor, Vendor and Cluster filter values of processed CDRs, once per workspace.

        Profiles keep the filter values found while processing, so the values
        stored before the vendor fields were renamed still list the composite
        under Vendor and have neither Operator_Vendor nor Cluster.
        """
        if conn.execute('SELECT 1 FROM workspace_state WHERE key = ?', (self.VENDOR_FILTER_OPTIONS_MIGRATION_KEY,)).fetchone():
            return
        profiles = conn.execute(
            "SELECT dataset_id, filter_options_json FROM dataset_profiles WHERE dataset_kind IN ('data', 'voice', 'speech')"
        ).fetchall()
        for profile in profiles:
            table = self.dataset_rows_table_name(int(profile['dataset_id']))
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
                continue
            try:
                stored = json.loads(profile['filter_options_json'] or '{}')
            except (TypeError, json.JSONDecodeError):
                stored = {}
            if not isinstance(stored, dict) or not stored:
                continue
            quoted_table = self._quote_identifier(table)
            columns = {str(row['name']).lower(): str(row['name']) for row in conn.execute(f'PRAGMA table_info({quoted_table})')}
            fresh = {}
            for dimension in ('operator_vendor', 'vendor', 'cluster'):
                column = columns.get(dimension)
                if not column:
                    continue
                value = f'TRIM(CAST({self._quote_identifier(column)} AS TEXT))'
                fresh[dimension] = [str(row[0]) for row in conn.execute(
                    f"SELECT DISTINCT {value} FROM {quoted_table} WHERE {value} <> '' ORDER BY LOWER({value})"
                )]
            # Operator_Vendor goes before Vendor and Cluster after Region, as in the filter panels.
            order: list[str] = []
            for key in stored:
                if key == 'vendor':
                    order += ['operator_vendor', 'vendor']
                elif key not in fresh and key not in {'operator_vendor', 'cluster', 'vendor_only'}:
                    order.append(key)
                    if key == 'region':
                        order.append('cluster')
            order += [key for key in fresh if key not in order]
            options = {key: values for key in order if (values := fresh[key] if key in fresh else stored.get(key))}
            conn.execute(
                'UPDATE dataset_profiles SET filter_options_json = ?, available_aggregations_json = ? WHERE dataset_id = ?',
                (json.dumps(options), json.dumps([key for key, values in options.items() if len(values) > 1]), profile['dataset_id']),
            )
        conn.execute('INSERT OR REPLACE INTO workspace_state (key, value) VALUES (?, ?)', (self.VENDOR_FILTER_OPTIONS_MIGRATION_KEY, '1'))

    def _rename_vendor_fields(self, conn: sqlite3.Connection, table: str) -> None:
        quoted_table = self._quote_identifier(table)
        lookup = {column_identity(row['name']): str(row['name'])
                  for row in conn.execute(f'PRAGMA table_info({quoted_table})').fetchall()}
        if 'operatorvendor' in lookup:
            return
        vendor, vendor_only, operator = lookup.get('vendor'), lookup.get('vendoronly'), lookup.get('operator')
        if not vendor:
            return
        quote = self._quote_identifier
        stale_index = self._index_name(table, 'vendor', 'norm')
        conn.execute(f'DROP INDEX IF EXISTS {quote(stale_index)}')
        conn.execute(f'ALTER TABLE {quoted_table} RENAME COLUMN {quote(vendor)} TO {quote(OPERATOR_VENDOR_FIELD)}')
        if vendor_only:
            conn.execute(f'ALTER TABLE {quoted_table} RENAME COLUMN {quote(vendor_only)} TO {quote(VENDOR_FIELD)}')
        else:
            conn.create_function('migrated_vendor', 2, lambda value, op: mapped_vendor_only_value(
                operator_vendor_value(value, op), op), deterministic=True)
            conn.execute(f'ALTER TABLE {quoted_table} ADD COLUMN {quote(VENDOR_FIELD)} TEXT')
            operator_expression = quote(operator) if operator else "''"
            conn.execute(f'UPDATE {quoted_table} SET {quote(VENDOR_FIELD)} = migrated_vendor({quote(OPERATOR_VENDOR_FIELD)}, {operator_expression})')
        if operator:
            composite, op = quote(OPERATOR_VENDOR_FIELD), quote(operator)
            conn.execute(
                f"UPDATE {quoted_table} SET {composite} = TRIM(CAST({op} AS TEXT)) || ' - All' "
                f"WHERE TRIM(COALESCE(CAST({op} AS TEXT), '')) <> '' AND ("
                f"TRIM(COALESCE(CAST({composite} AS TEXT), '')) = '' "
                f"OR LOWER(TRIM(CAST({composite} AS TEXT))) = LOWER(TRIM(CAST({op} AS TEXT))))"
            )

    @staticmethod
    def _drop_retired_report_jobs(conn: sqlite3.Connection) -> None:
        """Drop the job tables of PPT Reporting (old), a module the tool no longer has: its PowerPoint reports and Chart
        Sets jobs (generated_jobs, and report_runs and report_chart_jobs before them). The documents those jobs wrote stay
        in the output folder of the workspace. App Events records the jobs each table held (retired_report_jobs_dropped)."""
        tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        dropped = {table: int(conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0])
                   for table in ('generated_jobs', 'report_runs', 'report_chart_jobs') if table in tables}
        for table in dropped:
            conn.execute(f'DROP TABLE {table}')
        if dropped and 'audit_logs' in tables:
            conn.execute('INSERT INTO audit_logs (username, action, details, created_at) VALUES (?, ?, ?, ?)', (
                'system', 'retired_report_jobs_dropped', json.dumps({'tables': dropped, 'executed_by': 'system'}), local_now_iso()))

    @staticmethod
    def _rename_earlier_saved_scorings_table(conn: sqlite3.Connection) -> None:
        """Keep the Saved Scorings of a workspace opened while they were called Saved Filters (until v0.12.7) or Previous
        Filters."""
        tables = {str(row['name']) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        earlier = next((name for name in ('saved_filters', 'scoring_previous_filters') if name in tables), None)
        if earlier is None or 'saved_scorings' in tables:
            return
        # (Its indexes go with it under their earlier names: those of the schema are built again on it.)
        for suffix in ('order', 'finished'):
            conn.execute(f'DROP INDEX IF EXISTS idx_{earlier}_{suffix}')
        conn.execute(f'ALTER TABLE {earlier} RENAME TO saved_scorings')
        columns = {str(row['name']) for row in conn.execute('PRAGMA table_info(saved_scorings)').fetchall()}
        if 'filter_key' in columns:
            conn.execute('ALTER TABLE saved_scorings RENAME COLUMN filter_key TO selection_key')

    @staticmethod
    def _large_saved_scoring_columns_last(conn: sqlite3.Connection) -> bool:
        """Rebuild the table of the Saved Scorings with its large columns (SAVED_SCORING_LARGE_COLUMNS) last, as the
        schema has them, when they are not (a workspace of an earlier version, or a column added since); whether it did.
        Its rows, ids and indexes stay as they are."""
        names = [str(row[1]) for row in conn.execute('PRAGMA table_info(saved_scorings)').fetchall()]
        large = [name for name in SAVED_SCORING_LARGE_COLUMNS if name in names]
        if not names or names[len(names) - len(large):] == large:
            return False
        match = re.search(r'CREATE TABLE IF NOT EXISTS saved_scorings \((.*?)\n\);', SCHEMA, re.DOTALL)
        definition = f'CREATE TABLE saved_scorings_reordered ({match.group(1)}\n)' if match else ''
        if not definition:
            return False
        # (All of it or nothing: a savepoint works in or out of the transaction of the connection.)
        conn.execute('SAVEPOINT large_saved_scoring_columns_last')
        try:
            conn.execute('DROP TABLE IF EXISTS saved_scorings_reordered')
            conn.execute(definition)
            new_names = [str(row[1]) for row in conn.execute('PRAGMA table_info(saved_scorings_reordered)').fetchall()]
            if not set(names) <= set(new_names):
                # (A column the schema does not know: the table is left as it is rather than losing it.)
                conn.execute('ROLLBACK TO large_saved_scoring_columns_last')
                return False
            sequence = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'saved_scorings'").fetchone()
            columns = ', '.join(f'"{name}"' for name in names)
            conn.execute(f'INSERT INTO saved_scorings_reordered ({columns}) SELECT {columns} FROM saved_scorings')
            conn.execute('DROP TABLE saved_scorings')
            conn.execute('ALTER TABLE saved_scorings_reordered RENAME TO saved_scorings')
            if sequence is not None:
                conn.execute("UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'saved_scorings'", (int(sequence[0]),))
            for statement in re.findall(r'CREATE INDEX IF NOT EXISTS idx_saved_scorings_\w+\s+ON saved_scorings\([^)]*\);', SCHEMA):
                conn.execute(statement)
        except BaseException:
            conn.execute('ROLLBACK TO large_saved_scoring_columns_last')
            raise
        finally:
            conn.execute('RELEASE large_saved_scoring_columns_last')
        return True

    @staticmethod
    def _ensure_saved_scoring_columns(conn: sqlite3.Connection) -> None:
        """Add how many times each Saved Scoring has been calculated (once for those with a result) and the place of the
        starred ones in their list."""
        columns = {str(row['name']) for row in conn.execute('PRAGMA table_info(saved_scorings)').fetchall()}
        if 'calculation_count' not in columns:
            conn.execute('ALTER TABLE saved_scorings ADD COLUMN calculation_count INTEGER NOT NULL DEFAULT 0')
            conn.execute("UPDATE saved_scorings SET calculation_count = 1 WHERE status = 'completed'")
        if 'position' not in columns:
            # The starred Saved Scorings keep their place in the list (moved by dragging them): they start in the order
            # they were shown, the latest used first.
            conn.execute('ALTER TABLE saved_scorings ADD COLUMN position INTEGER')
            starred = conn.execute(
                'SELECT id FROM saved_scorings WHERE pinned = 1 ORDER BY julianday(last_used_at) DESC, id DESC').fetchall()
            conn.executemany('UPDATE saved_scorings SET position = ? WHERE id = ?',
                             [(index, int(row['id'])) for index, row in enumerate(starred, start=1)])

    @staticmethod
    def _convert_scoring_jobs(conn: sqlite3.Connection) -> None:
        """Turn the Scoring Jobs saved by earlier versions into Saved Scorings."""
        from src.modules.scoring.saved_scorings import convert_scoring_jobs
        convert_scoring_jobs(conn)

    def _merge_report_template_nr_modes(self, conn: sqlite3.Connection) -> None:
        """Move the templates kept per NR Mode (NSA and SA libraries) into one library, once per workspace.

        Each NSA and SA copy of the same template becomes one template naming the mode with tokens (see
        report_template_modes); the Designs take their NR Mode as part of their selection and follow their template,
        and so do the PPT jobs that named it. The workspace keeps how the templates of before are
        known now, for the packages and backups of before.
        """
        columns = {row['name'] for row in conn.execute("PRAGMA table_info(report_templates)").fetchall()}
        if 'technology' not in columns:
            return
        from src.modules.reporting.report_template_modes import (
            TEMPLATE_MODE_MERGE_STATE_KEY, merge_mode_templates, merge_state, migrate_designs_state)

        rows = [dict(row) for row in conn.execute('SELECT * FROM report_templates').fetchall()]
        merge = merge_mode_templates(rows)
        conn.execute('DROP TABLE IF EXISTS report_templates_merged')
        conn.execute(REPORT_TEMPLATES_TABLE_SQL.format(table='report_templates_merged'))
        for template in merge.templates:
            conn.execute(
                'INSERT INTO report_templates_merged (name, content, is_default, created_at, updated_at, updated_by, created_by, uid) '
                'VALUES (?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP), COALESCE(?, CURRENT_TIMESTAMP), ?, ?, ?)',
                (template['name'], sqlite3.Binary(template['content']), int(template['is_default']), template['created_at'],
                 template['updated_at'] or None, template['updated_by'], template['created_by'], template['uid']),
            )
        conn.execute('DROP TABLE report_templates')
        conn.execute('ALTER TABLE report_templates_merged RENAME TO report_templates')
        conn.execute('CREATE TABLE IF NOT EXISTS workspace_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        previous = conn.execute('SELECT value FROM workspace_state WHERE key = ?', (TEMPLATE_MODE_MERGE_STATE_KEY,)).fetchone()
        state = merge.state()
        if previous:
            try:
                renames, uids = merge_state(json.loads(previous['value']))
                state['renames'] = {**{f'{technology}|{name}': new for (technology, name), new in renames.items()}, **state['renames']}
                state['uids'] = {**uids, **state['uids']}
            except (TypeError, ValueError):
                pass
        conn.execute('INSERT OR REPLACE INTO workspace_state (key, value) VALUES (?, ?)',
                     (TEMPLATE_MODE_MERGE_STATE_KEY, json.dumps(state, ensure_ascii=False)))
        designs_row = conn.execute("SELECT value FROM workspace_state WHERE key = 'ppt_designs_v2'").fetchone()
        renamed_designs = 0
        if designs_row:
            try:
                designs = json.loads(designs_row['value'])
            except (TypeError, ValueError):
                designs = None
            if isinstance(designs, dict):
                migrated, changed = migrate_designs_state(designs, merge.renames, merge.uids)
                renamed_designs = sum(1 for key, value in migrated.items() if isinstance(value, dict)
                                         and isinstance(designs.get(key), dict) and value.get('name') != designs[key].get('name'))
                if changed:
                    conn.execute("UPDATE workspace_state SET value = ? WHERE key = 'ppt_designs_v2'",
                                 (json.dumps(migrated, ensure_ascii=False),))
        tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for (technology, old_name), new_name in merge.renames.items():
            if 'design_ppt_jobs' in tables:
                conn.execute('UPDATE design_ppt_jobs SET template_name = ? WHERE template_name = ? AND LOWER(nr_mode) = ?',
                             (new_name, old_name, technology))
        if 'audit_logs' in tables:
            conn.execute(
                'INSERT INTO audit_logs (username, action, details, created_at, origin) VALUES (?, ?, ?, ?, ?)',
                ('system', 'report_templates_nr_mode_merged', json.dumps({
                    'templates_before': len(rows), 'templates_after': len(merge.templates),
                    'merged': [{'nsa': nsa, 'sa': sa, 'name': name} for nsa, sa, name in merge.merged],
                    'renamed': {f'{technology.upper()} {old}': new for (technology, old), new in merge.renames.items()
                                if not any(old in pair[:2] for pair in merge.merged)},
                    'renamed_designs': renamed_designs, 'executed_by': 'system',
                }, ensure_ascii=False), local_now_iso(), current_app_event_origin()),
            )

    def _ensure_report_template_columns(self, conn: sqlite3.Connection) -> None:
        """Keep template storage complete, in one library without NR Mode and with one promoted template."""
        self._merge_report_template_nr_modes(conn)
        columns = {row['name'] for row in conn.execute("PRAGMA table_info(report_templates)").fetchall()}
        if 'content' not in columns:
            conn.execute("ALTER TABLE report_templates ADD COLUMN content BLOB NOT NULL DEFAULT X''")
        if 'created_at' not in columns:
            conn.execute("ALTER TABLE report_templates ADD COLUMN created_at TEXT")
        if 'updated_at' not in columns:
            conn.execute("ALTER TABLE report_templates ADD COLUMN updated_at TEXT")
        if 'updated_by' not in columns:
            conn.execute("ALTER TABLE report_templates ADD COLUMN updated_by TEXT NOT NULL DEFAULT ''")
        # Who created each template: only they, admins and super-admins delete it (none for those of before).
        if 'created_by' not in columns:
            conn.execute("ALTER TABLE report_templates ADD COLUMN created_by TEXT NOT NULL DEFAULT ''")
        # The identity of each template, which never changes: the Designs refer to their template by it, and an import
        # finds it again after a rename (see transfer_identities).
        if 'uid' not in columns:
            conn.execute("ALTER TABLE report_templates ADD COLUMN uid TEXT NOT NULL DEFAULT ''")
        for row in conn.execute("SELECT name FROM report_templates WHERE uid = ''").fetchall():
            conn.execute("UPDATE report_templates SET uid = ? WHERE name = ?", (uuid4().hex, row['name']))
        # The place of each template in the library, once its editors drag them (none: after them, by name).
        if 'position' not in columns:
            conn.execute("ALTER TABLE report_templates ADD COLUMN position INTEGER")
        # Templates written before Operator_Vendor are converted once per workspace.
        conn.execute('CREATE TABLE IF NOT EXISTS workspace_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        rename_vendor_fields = not conn.execute(
            "SELECT 1 FROM workspace_state WHERE key = 'report_template_vendor_fields_v1'"
        ).fetchone()
        for row in conn.execute("SELECT name, content FROM report_templates").fetchall():
            content = bytes(row['content'] or b'')
            normalized = normalize_catalog_layouts(content)
            if rename_vendor_fields:
                normalized = rename_template_vendor_fields(normalized)
            if normalized != content:
                conn.execute("UPDATE report_templates SET content = ? WHERE name = ?", (sqlite3.Binary(normalized), row['name']))
        if rename_vendor_fields:
            conn.execute("INSERT OR REPLACE INTO workspace_state (key, value) VALUES ('report_template_vendor_fields_v1', '1')")
        now = local_now_iso()
        if conn.execute("SELECT 1 FROM report_templates WHERE created_at IS NULL LIMIT 1").fetchone():
            conn.execute("UPDATE report_templates SET created_at = ? WHERE created_at IS NULL", (now,))
        if conn.execute("SELECT 1 FROM report_templates WHERE updated_at IS NULL LIMIT 1").fetchone():
            conn.execute(
                "UPDATE report_templates SET updated_at = COALESCE(created_at, ?) WHERE updated_at IS NULL",
                (now,),
            )
        defaults = conn.execute("SELECT name FROM report_templates WHERE is_default = 1 ORDER BY name").fetchall()
        for row in defaults[1:]:
            conn.execute("UPDATE report_templates SET is_default = 0 WHERE name = ?", (row['name'],))

    def initialize_template_registry(self) -> None:
        """Prepare template metadata without scanning datasets or global users."""
        with self.connection() as conn:
            conn.executescript(TEMPLATE_SCHEMA)
            self._ensure_report_template_columns(conn)

    def list_report_templates(self) -> list[sqlite3.Row]:
        """The templates in the order of the library: the one its editors gave them, then by name."""
        with self.connection() as conn:
            return conn.execute(
                "SELECT name, content, is_default, created_at, updated_at, updated_by, created_by, uid, position FROM report_templates "
                "ORDER BY position IS NULL, position, name COLLATE NOCASE",
            ).fetchall()

    # ``updated_by`` records the user behind a template change. ``None`` keeps
    # the previous value for system updates (migrations, synchronizations).
    def add_report_template(
        self, name: str, content: bytes = b'', *, is_default: bool = False, updated_by: str | None = None,
    ) -> None:
        with self.connection() as conn:
            if is_default:
                conn.execute("UPDATE report_templates SET is_default = 0")
            now = local_now_iso()
            # A new template goes to the end of a library its editors ordered.
            conn.execute(
                "INSERT INTO report_templates (name, content, is_default, created_at, updated_at, updated_by, created_by, uid, position) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, (SELECT MAX(position) + 1 FROM report_templates))",
                (name, sqlite3.Binary(csv_with_slide_ids(normalize_catalog_layouts(content))), int(is_default), now, now, updated_by or '', updated_by or '', uuid4().hex),
            )

    def set_report_template_content(self, name: str, content: bytes, *, updated_by: str | None = None) -> None:
        with self.connection() as conn:
            result = conn.execute(
                "UPDATE report_templates SET content = ?, updated_at = ?, updated_by = COALESCE(?, updated_by) WHERE name = ?",
                (sqlite3.Binary(csv_with_slide_ids(normalize_catalog_layouts(content))), local_now_iso(), updated_by, name),
            )
            if not result.rowcount:
                raise ValueError('Report Template was not found.')

    def report_template_content(self, name: str) -> bytes:
        with self.connection() as conn:
            row = conn.execute("SELECT content FROM report_templates WHERE name = ?", (name,)).fetchone()
        if not row:
            raise ValueError('Report Template was not found.')
        return bytes(row['content'] or b'')

    def set_default_report_template(self, name: str, *, updated_by: str | None = None) -> None:
        with self.connection() as conn:
            template = conn.execute("SELECT is_default FROM report_templates WHERE name = ?", (name,)).fetchone()
            if not template:
                raise ValueError('Report Template was not found.')
            defaults = conn.execute("SELECT name FROM report_templates WHERE is_default = 1").fetchall()
            if bool(template['is_default']) and len(defaults) == 1:
                return
            now = local_now_iso()
            conn.execute("UPDATE report_templates SET is_default = 0, updated_at = ?", (now,))
            conn.execute(
                "UPDATE report_templates SET is_default = 1, updated_at = ?, updated_by = COALESCE(?, updated_by) WHERE name = ?",
                (now, updated_by, name),
            )

    def rename_report_template(self, name: str, new_name: str, *, updated_by: str | None = None) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE report_templates SET name = ?, updated_at = ?, updated_by = COALESCE(?, updated_by) WHERE name = ?",
                (new_name, local_now_iso(), updated_by, name),
            )

    def touch_report_template(self, name: str, *, updated_by: str | None = None) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE report_templates SET updated_at = ?, updated_by = COALESCE(?, updated_by) WHERE name = ?",
                (local_now_iso(), updated_by, name),
            )

    def reorder_report_templates(self, names: list[str]) -> list[str]:
        """Put the templates in the order of ``names``; those it does not name follow in their current order. Returns the
        new order."""
        with self.connection() as conn:
            current = [str(row['name']) for row in conn.execute(
                "SELECT name FROM report_templates ORDER BY position IS NULL, position, name COLLATE NOCASE").fetchall()]
            chosen = [name for name in dict.fromkeys(str(value) for value in names) if name in current]
            order = chosen + [name for name in current if name not in chosen]
            conn.executemany("UPDATE report_templates SET position = ? WHERE name = ?",
                             [(index, name) for index, name in enumerate(order, 1)])
        return order

    def report_template_uids(self) -> dict[str, str]:
        """The identity of each template by name, giving one to those that have none."""
        with self.connection() as conn:
            for row in conn.execute("SELECT name FROM report_templates WHERE uid = ''").fetchall():
                conn.execute("UPDATE report_templates SET uid = ? WHERE name = ?", (uuid4().hex, row['name']))
            return {str(row['name']): str(row['uid']) for row in conn.execute("SELECT name, uid FROM report_templates").fetchall()}

    def set_report_template_identity(self, name: str, *, uid: str = '', created_by: str = '') -> None:
        """Give a template the identity and the creator an import decides (empty values keep its own)."""
        with self.connection() as conn:
            conn.execute(
                "UPDATE report_templates SET uid = CASE WHEN ? <> '' THEN ? ELSE uid END, "
                "created_by = CASE WHEN ? <> '' THEN ? ELSE created_by END WHERE name = ?",
                (uid, uid, created_by, created_by, name),
            )

    def report_template_merge_state(self) -> tuple[dict[tuple[str, str], str], dict[str, str]]:
        """How the templates of each NR Mode of before are known since they were merged: (technology, name) -> name and
        old uid -> uid (see report_template_modes)."""
        from src.modules.reporting.report_template_modes import TEMPLATE_MODE_MERGE_STATE_KEY, merge_state
        try:
            return merge_state(json.loads(self.get_workspace_state(TEMPLATE_MODE_MERGE_STATE_KEY) or '{}'))
        except (TypeError, ValueError):
            return {}, {}

    def delete_report_template(self, name: str) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM report_templates WHERE name = ?", (name,))

    def dataset_rows_table_name(self, dataset_id: int) -> str:
        return f'dataset_rows_{int(dataset_id)}'

    def _quote_identifier(self, identifier: str) -> str:
        return '"' + str(identifier).replace('"', '""') + '"'

    def _table_connection(self, table_name: str):
        """Select the owning database for workspace and global tables."""
        if table_name == 'report_templates':
            return self.connection
        if table_name == WORKSPACE_REGISTRY_TABLE:
            return self.workspace_registry_connection
        return self.global_connection if table_name in self.list_global_database_tables() else self.connection

    @staticmethod
    def _physical_database_table_name(table_name: str) -> str:
        """Map the Database Management registry alias to its real SQLite table."""
        return 'workspaces' if table_name == WORKSPACE_REGISTRY_TABLE else table_name

    def list_global_database_tables(self) -> list[str]:
        """Return every user table physically stored in application.db."""
        with self.global_connection() as conn:
            rows = conn.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                ORDER BY name COLLATE NOCASE
                """
            ).fetchall()
        return [str(row['name']) for row in rows]

    def list_database_tables(self) -> list[str]:
        """Return the editable user tables in the currently configured workspace database."""
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                ORDER BY name COLLATE NOCASE
                """
            ).fetchall()
        names = [str(row['name']) for row in rows]
        # Discover every real global configuration table instead of maintaining
        # a partial UI whitelist. This keeps Database Management aligned with
        # schema additions such as persisted transfer offers.
        for name in self.list_global_database_tables():
            if name not in names:
                names.append(name)
        if self.workspace_registry_db_path is not None and workspace_store.exists(self.workspace_registry_db_path):
            names.append(WORKSPACE_REGISTRY_TABLE)
        return sorted(names, key=str.casefold)

    def remove_orphaned_dataset_row_tables(self) -> list[str]:
        """Remove legacy materialised tables whose dataset record no longer exists."""
        with self.connection() as conn:
            dataset_ids = {int(row['id']) for row in conn.execute('SELECT id FROM datasets').fetchall()}
            table_names = [
                str(row['name'])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'dataset_rows_%'"
                ).fetchall()
            ]
            orphaned = [
                table_name for table_name in table_names
                if table_name.removeprefix('dataset_rows_').isdigit()
                and int(table_name.removeprefix('dataset_rows_')) not in dataset_ids
            ]
            for table_name in orphaned:
                conn.execute(f'DROP TABLE {self._quote_identifier(table_name)}')
            # The normalised inventory cells of deleted inventories (see network_inventory).
            for table_name in ('inventory_cells', 'inventory_snapshots', 'multivendor_mapping_cells', 'multivendor_mapping_snapshots'):
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)).fetchone():
                    # (The datasets the table holds, read from its index, instead of a look at every row for each one.)
                    held = {int(row[0]) for row in conn.execute(f'SELECT DISTINCT dataset_id FROM {table_name}') if row[0] is not None}
                    for dataset_id in sorted(held - dataset_ids):
                        conn.execute(f'DELETE FROM {table_name} WHERE dataset_id = ?', (dataset_id,))
        return orphaned

    def remove_orphaned_reporting_rows(self) -> int:
        """Remove combined CDR rows whose source dataset is no longer registered."""
        deleted_rows = 0
        with self.connection() as conn:
            for dataset_kind in ('data', 'voice', 'speech'):
                table_name = self.reporting_rows_table_name(dataset_kind)
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
                ).fetchone()
                if not exists:
                    continue
                if self._combined_in_copies(dataset_kind):
                    from src.modules.cdr import cdr_store

                    deleted_rows += max(0, cdr_store.unmap_cdr_rows(conn, dataset_kind, orphans=True))
                    continue
                result = conn.execute(
                    f"DELETE FROM {self._quote_identifier(table_name)} "
                    "WHERE dataset_id IS NULL OR dataset_id NOT IN (SELECT id FROM datasets)"
                )
                deleted_rows += max(0, int(result.rowcount))
        return deleted_rows

    def _database_table_metadata(self, conn: sqlite3.Connection, table_name: str) -> list[sqlite3.Row]:
        return conn.execute(f"PRAGMA table_info({self._quote_identifier(table_name)})").fetchall()

    def _database_table_has_rowid(self, conn: sqlite3.Connection, table_name: str) -> bool:
        if getattr(conn, 'dialect', '') == 'postgresql':
            # (In PostgreSQL, a table whose id it numbers: that id stands for the rowid, see portable_db.)
            return conn.identity_id(table_name)
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,),
        ).fetchone()
        return bool(row) and not re.search(r'\bWITHOUT\s+ROWID\b', str(row['sql'] or ''), flags=re.I)

    def _database_filter_clause(
        self,
        metadata: list[sqlite3.Row],
        filters: dict[str, list[str]] | None,
    ) -> tuple[str, list[str]]:
        known_columns = {str(row['name']) for row in metadata}
        clauses: list[str] = []
        parameters: list[str] = []
        for column, raw_values in (filters or {}).items():
            if column not in known_columns:
                raise ValueError('The filter contains an unknown column.')
            if not isinstance(raw_values, list):
                raise ValueError('Each database filter must contain a list of values.')
            values = list(dict.fromkeys(str(value) for value in raw_values))
            if not values:
                continue
            quoted_column = self._quote_identifier(column)
            has_blank = DATABASE_BLANK_FILTER in values
            concrete_values = [value for value in values if value != DATABASE_BLANK_FILTER]
            alternatives: list[str] = []
            if concrete_values:
                alternatives.append(f"CAST({quoted_column} AS TEXT) IN ({', '.join('?' for _ in concrete_values)})")
                parameters.extend(concrete_values)
            if has_blank:
                alternatives.append(f"({quoted_column} IS NULL OR TRIM(CAST({quoted_column} AS TEXT)) = '')")
            clauses.append(f"({' OR '.join(alternatives)})")
        return (' WHERE ' + ' AND '.join(clauses)) if clauses else '', parameters

    def _emptied_cdr_table(self, table_name: str) -> int | None:
        """The CDR of a table of rows that is empty, its columnar copy holding its rows (see cdr_store)."""
        from src.modules.cdr import cdr_store

        match = re.fullmatch(r'dataset_rows_(\d+)', str(table_name))
        return int(match.group(1)) if match and int(match.group(1)) in cdr_store.shadow_ids(self.db_path) else None

    def _rows_in_copies(self, table_name: str) -> bool:
        """Whether the rows of a table are in the columnar copies of the CDRs: the emptied table of a CDR, or an emptied
        combined table (Database Management shows them read-only)."""
        combined = re.fullmatch(r'reporting_rows_(data|voice|speech)', str(table_name))
        return self._emptied_cdr_table(table_name) is not None or bool(combined and self._combined_in_copies(combined.group(1)))

    def _emptied_cdr_rows(self, conn: sqlite3.Connection, dataset_id: int, columns: list[str], filtered: list[str],
                          query: str, parameters: Any) -> list[dict[str, Any]]:
        """The rows ``query`` (``SELECT rowid FROM <table> ...``) chooses in the empty table of a CDR, with ``columns``
        as SQLite gives them (``__database_rowid__`` their row id): the ``filtered`` columns its conditions read are
        given from the copy to choose them, and the rows chosen are read from the copy."""
        from src.modules.cdr import cdr_store

        rowids = [int(row[0]) for row in conn.execute(query, parameters).fetchall()]
        kind = str(conn.execute('SELECT dataset_kind FROM dataset_profiles WHERE dataset_id = ?', (dataset_id,)).fetchone()[0]).casefold()
        found = cdr_store.rows_by_rowid(self.db_path, kind, dataset_id, columns, rowids)
        return [{'__database_rowid__': rowid, **dict(zip(columns, found[rowid]))} for rowid in rowids if rowid in found]

    def database_table_page(
        self,
        table_name: str,
        *,
        limit: int = 100,
        offset: int = 0,
        filters: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        """Return one bounded page, including tables that deliberately omit rowid."""
        if table_name not in self.list_database_tables():
            raise ValueError('The selected table does not exist in the active workspace database.')
        page_size = max(1, min(int(limit), 250))
        page_offset = max(0, int(offset))
        physical_table_name = self._physical_database_table_name(table_name)
        quoted_table = self._quote_identifier(physical_table_name)
        rows_in_copies = self._rows_in_copies(physical_table_name)
        with self._table_connection(table_name)() as conn:
            column_rows = self._database_table_metadata(conn, physical_table_name)
            has_rowid = self._database_table_has_rowid(conn, physical_table_name)
            where_clause, parameters = self._database_filter_clause(column_rows, filters)
            columns = [
                {
                    'name': str(row['name']),
                    'type': str(row['type'] or ''),
                    # Workspace registry paths and identifiers are maintained
                    # atomically by Workspace Management; Database Management
                    # exposes the table for inspection only.
                    'primary_key': bool(row['pk']) or table_name == WORKSPACE_REGISTRY_TABLE,
                    'not_null': bool(row['notnull']),
                }
                for row in column_rows
            ]
            primary_key_columns = [
                str(row['name']) for row in sorted(column_rows, key=lambda item: int(item['pk']) or 10_000)
                if int(row['pk']) > 0
            ]
            emptied = self._emptied_cdr_table(physical_table_name)
            if emptied is not None:
                # The rows of a CDR in its columnar copy: its filtered columns choose the rows of the page, read whole
                # from the copy (see _emptied_cdr_rows).
                rows = self._emptied_cdr_rows(
                    conn, emptied, [str(row['name']) for row in column_rows], list(filters or {}),
                    f"SELECT rowid FROM {quoted_table}{where_clause} ORDER BY rowid DESC LIMIT ? OFFSET ?",
                    (*parameters, page_size, page_offset),
                )
                rows = [{key: self._database_viewer_value(value) for key, value in row.items()} for row in rows]
                select_query = None
            elif has_rowid:
                select_query = (
                    f"SELECT rowid AS __database_rowid__, * FROM {quoted_table}{where_clause} "
                    "ORDER BY rowid DESC LIMIT ? OFFSET ?"
                )
            else:
                order_columns = primary_key_columns or [str(row['name']) for row in column_rows]
                order_clause = ', '.join(
                    f'{self._quote_identifier(column)} DESC' for column in order_columns
                )
                select_query = (
                    f"SELECT * FROM {quoted_table}{where_clause} ORDER BY {order_clause} LIMIT ? OFFSET ?"
                )
            if select_query is not None:
                rows = [
                    {key: self._database_viewer_value(value) for key, value in dict(row).items()}
                    for row in conn.execute(
                        select_query,
                        (*parameters, page_size, page_offset),
                    ).fetchall()
                ]
            if not has_rowid:
                for index, row in enumerate(rows, start=page_offset):
                    row['__database_rowid__'] = f'read-only-{index}'
            total_rows = int(conn.execute(f"SELECT COUNT(*) AS total FROM {quoted_table}{where_clause}", parameters).fetchone()['total'])
            all_rows = total_rows if not where_clause else int(
                conn.execute(f"SELECT COUNT(*) AS total FROM {quoted_table}").fetchone()['total']
            )
        return {
            'columns': columns,
            'rows': rows,
            'total_rows': total_rows,
            'all_rows': all_rows,
            'limit': page_size,
            'offset': page_offset,
            'editable': has_rowid and table_name != WORKSPACE_REGISTRY_TABLE and not rows_in_copies,
            'read_only_reason': CDR_ROWS_IN_COPY_MESSAGE if rows_in_copies else '',
        }

    def database_table_distinct_values(
        self,
        table_name: str,
        column_name: str,
        *,
        filters: dict[str, list[str]] | None = None,
        search: str = '',
        limit: int = 200,
    ) -> dict[str, Any]:
        """Return globally distinct values for an Excel-like server-side filter."""
        if table_name not in self.list_database_tables():
            raise ValueError('The selected table does not exist in the active workspace database.')
        physical_table_name = self._physical_database_table_name(table_name)
        quoted_table = self._quote_identifier(physical_table_name)
        result_limit = max(1, min(int(limit), 500))
        with self._table_connection(table_name)() as conn:
            metadata = self._database_table_metadata(conn, physical_table_name)
            if column_name not in {str(row['name']) for row in metadata}:
                raise ValueError('The selected filter column does not exist in the active workspace database.')
            where_clause, parameters = self._database_filter_clause(metadata, filters)
            quoted_column = self._quote_identifier(column_name)
            normalized_search = str(search or '').strip()
            if normalized_search:
                search_clause = f"LOWER(CAST({quoted_column} AS TEXT)) LIKE LOWER(?)"
                where_clause = f"{where_clause} AND {search_clause}" if where_clause else f" WHERE {search_clause}"
                parameters.append(f'%{normalized_search}%')
            rows = conn.execute(
                f"SELECT {quoted_column} AS value FROM {quoted_table}{where_clause} GROUP BY {quoted_column} ORDER BY CAST({quoted_column} AS TEXT) COLLATE NOCASE LIMIT ?",
                (*parameters, result_limit + 1),
            ).fetchall()
        has_more = len(rows) > result_limit
        values = [DATABASE_BLANK_FILTER if row['value'] is None or str(row['value']).strip() == '' else str(row['value']) for row in rows[:result_limit]]
        return {'values': values, 'has_more': has_more}

    @staticmethod
    def _database_viewer_value(value: Any) -> Any:
        """A cell as the Database Viewer shows it: text as it is, and binary data (such as screenshots) as its size."""
        if not isinstance(value, (bytes, memoryview)):
            return value
        data = bytes(value)
        try:
            return data.decode('utf-8')
        except UnicodeDecodeError:
            return f'[binary data, {len(data):,} bytes]'

    def update_database_table_row(self, table_name: str, rowid: int, updates: dict[str, Any]) -> dict[str, Any]:
        """Persist safe, non-key cell edits made by an administrator; returns the values the cells had."""
        if table_name not in self.list_database_tables():
            raise ValueError('The selected table does not exist in the active workspace database.')
        if table_name == WORKSPACE_REGISTRY_TABLE:
            raise ValueError('Use Workspace Management to change workspace registry records.')
        if not isinstance(updates, dict) or not updates:
            raise ValueError('Enter at least one changed value before saving.')
        if self._rows_in_copies(table_name):
            raise ValueError(CDR_ROWS_IN_COPY_MESSAGE)
        quoted_table = self._quote_identifier(table_name)
        with self._holding_cdr_table(table_name), self._table_connection(table_name)() as conn:
            if not self._database_table_has_rowid(conn, table_name):
                raise ValueError('This internal table is read-only because it does not have SQLite row identifiers.')
            metadata = conn.execute(f"PRAGMA table_info({quoted_table})").fetchall()
            columns = {str(row['name']): row for row in metadata}
            unknown_columns = set(updates) - set(columns)
            if unknown_columns:
                raise ValueError('The update contains an unknown column.')
            protected_columns = {str(row['name']) for row in metadata if row['pk']}
            if protected_columns.intersection(updates):
                raise ValueError('Primary-key values cannot be edited in Database Management.')
            stored = conn.execute(
                f"SELECT {', '.join(f'typeof({self._quote_identifier(column)}) AS {self._quote_identifier(column)}' for column in updates)} "
                f"FROM {quoted_table} WHERE rowid = ?", (int(rowid),),
            ).fetchone()
            if stored and any(str(stored[column]) == 'blob' for column in updates):
                raise ValueError('Binary values, such as screenshots, cannot be edited in Database Management.')
            previous = conn.execute(
                f"SELECT {', '.join(self._quote_identifier(column) for column in updates)} FROM {quoted_table} WHERE rowid = ?",
                (int(rowid),),
            ).fetchone()
            assignments = ', '.join(f"{self._quote_identifier(column)} = ?" for column in updates)
            values = [updates[column] for column in updates]
            result = conn.execute(
                f"UPDATE {quoted_table} SET {assignments} WHERE rowid = ?",
                (*values, int(rowid)),
            )
            if result.rowcount != 1:
                raise ValueError('The row no longer exists. Refresh the table and try again.')
            self._touch_dataset_rows_revision(conn, table_name)
        return {column: previous[column] for column in updates} if previous else {}

    def delete_database_table_row(self, table_name: str, rowid: int) -> dict[str, Any]:
        """Delete one row selected in Database Management by its SQLite rowid; returns the row it was."""
        if table_name not in self.list_database_tables():
            raise ValueError('The selected table does not exist in the active workspace database.')
        if table_name == WORKSPACE_REGISTRY_TABLE:
            raise ValueError('Use Workspace Management to remove workspace registry records.')
        if self._rows_in_copies(table_name):
            raise ValueError(CDR_ROWS_IN_COPY_MESSAGE)
        quoted_table = self._quote_identifier(table_name)
        with self._holding_cdr_table(table_name), self._table_connection(table_name)() as conn:
            if not self._database_table_has_rowid(conn, table_name):
                raise ValueError('This internal table is read-only because it does not have SQLite row identifiers.')
            deleted = conn.execute(f"SELECT * FROM {quoted_table} WHERE rowid = ?", (int(rowid),)).fetchone()
            result = conn.execute(f"DELETE FROM {quoted_table} WHERE rowid = ?", (int(rowid),))
            if result.rowcount != 1:
                raise ValueError('The row no longer exists. Refresh the table and try again.')
            self._touch_dataset_rows_revision(conn, table_name)
        return {key: deleted[key] for key in deleted.keys()} if deleted else {}

    @staticmethod
    def _touch_dataset_rows_revision(conn: sqlite3.Connection, table_name: str) -> None:
        """Invalidate derived caches after supported Database Management edits."""
        match = re.fullmatch(r'dataset_rows_(\d+)', str(table_name))
        if not match:
            return
        conn.execute(
            'UPDATE dataset_profiles SET updated_at = ? WHERE dataset_id = ?',
            (local_now_iso(), int(match.group(1))),
        )

    def _index_name(self, table_name: str, column_name: str, suffix: str) -> str:
        return f'idx_{table_name}_{column_name}_{suffix}'

    def _sqlite_safe_frame(self, df: pd.DataFrame) -> pd.DataFrame:
        positions: dict[str, list[int]] = {}
        original_names = [str(column).strip() or 'Column' for column in df.columns]
        names = [clean_column_name(column) for column in original_names]
        for index, name in enumerate(names):
            positions.setdefault(name.casefold(), []).append(index)
        if all(len(indices) == 1 for indices in positions.values()) and names == list(df.columns):
            return df
        selected_indices: list[int] = []
        selected_names: list[str] = []
        for normalized, indices in positions.items():
            # Vendor and a lower-case vendor helper share one SQLite column; Vendor wins.
            selected_index = (
                next((index for index in indices if original_names[index] == VENDOR_FIELD), indices[0])
                if normalized == 'vendor' else indices[0]
            )
            selected_indices.append(selected_index)
            selected_names.append('Vendor' if normalized == 'vendor' else names[indices[0]])
        ordered = sorted(zip(selected_indices, selected_names, strict=False), key=lambda item: item[0])
        safe_df = df.iloc[:, [index for index, _name in ordered]].copy()
        safe_df.columns = [name for _index, name in ordered]
        return safe_df

    def _cleanup_duplicate_datasets(self, conn: sqlite3.Connection) -> None:
        duplicate_groups = conn.execute(
            """
            SELECT stored_path
            FROM datasets
            GROUP BY stored_path
            HAVING COUNT(*) > 1
            """
        ).fetchall()
        for group in duplicate_groups:
            stored_path = group['stored_path']
            ids = [
                row['id'] for row in conn.execute(
                    "SELECT id FROM datasets WHERE stored_path = ? ORDER BY uploaded_at DESC, id DESC",
                    (stored_path,),
                ).fetchall()
            ]
            # Keep the newest row for this stored file and remove the rest.
            stale_ids = ids[1:]
            if stale_ids:
                placeholders = ','.join('?' for _ in stale_ids)
                conn.execute(f"DELETE FROM dataset_profiles WHERE dataset_id IN ({placeholders})", stale_ids)
                conn.execute(f"DELETE FROM datasets WHERE id IN ({placeholders})", stale_ids)

    def get_user(self, username: str) -> UserRecord | None:
        with self.global_connection() as conn:
            row = conn.execute(
                "SELECT username, password_hash, role, active, email FROM users WHERE username COLLATE NOCASE = ?",
                (username.strip(),),
            ).fetchone()
        if not row:
            return None
        return UserRecord(row['username'], row['password_hash'], row['role'], bool(row['active']), str(row['email'] or ''))

    def get_user_by_id(self, user_id: int) -> sqlite3.Row | None:
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            return conn.execute(
                "SELECT id, username, role, active, created_at, first_name, last_name, email, access_requested_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()

    def create_user(self, username: str, password: str, role: str, *, active: bool = True,
                    first_name: str = '', last_name: str = '', email: str = '') -> int:
        """Create a user (inactive until an administrator activates it with ``active=False``); returns its ID."""
        normalized_username = username.strip()
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            duplicate = conn.execute(
                "SELECT id FROM users WHERE username COLLATE NOCASE = ?",
                (normalized_username,),
            ).fetchone()
            if duplicate:
                raise ValueError('A user with that username already exists.')
            user_id = int(conn.execute(
                "INSERT INTO users (username, password_hash, role, active, created_at, first_name, last_name, email) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (normalized_username, hash_password(password), role, int(active), local_now_iso(), first_name.strip(), last_name.strip(),
                 email.strip()),
            ).lastrowid)
        # Every account enters DT Analyzer, as before the access per tool (ticket #247); an access request for other tools
        # only takes it away again.
        from src.modules.integration import tool_access
        tool_access.grant(self, normalized_username, tool_access.DT_ANALYZER, '', 'system')
        from src.modules.feedback import user_feedback
        user_feedback.start_from_zero(self, normalized_username)
        return user_id

    def update_user(self, user_id: int, username: str, role: str, active: bool, password: str | None = None, *,
                    first_name: str | None = None, last_name: str | None = None, email: str | None = None) -> None:
        """Update an account; a first or last name or an email of None is kept. Activating it ends its pending access
        request."""
        normalized_username = username.strip()
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            existing = conn.execute("SELECT id, active FROM users WHERE id = ?", (user_id,)).fetchone()
            if not existing:
                raise ValueError("User not found")
            duplicate = conn.execute(
                "SELECT id FROM users WHERE username COLLATE NOCASE = ?",
                (normalized_username,),
            ).fetchone()
            if duplicate and int(duplicate['id']) != int(user_id):
                raise ValueError('A user with that username already exists.')
            if password:
                conn.execute(
                    "UPDATE users SET username = ?, password_hash = ?, role = ?, active = ? WHERE id = ?",
                    (normalized_username, hash_password(password), role, int(active), user_id),
                )
            else:
                conn.execute(
                    "UPDATE users SET username = ?, role = ?, active = ? WHERE id = ?",
                    (normalized_username, role, int(active), user_id),
                )
            for column, value in (('first_name', first_name), ('last_name', last_name), ('email', email)):
                if value is not None:
                    conn.execute(f'UPDATE users SET {column} = ? WHERE id = ?', (value.strip(), user_id))
            if active:
                conn.execute("UPDATE users SET access_requested_at = '' WHERE id = ?", (user_id,))
        if active and not existing['active']:
            from src.modules.feedback import user_feedback
            user_feedback.activated(self, normalized_username)

    def set_access_requested(self, user_id: int, requested_at: str) -> None:
        """Record that an inactive account waits for activation after an access request made at ``requested_at``."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            conn.execute('UPDATE users SET access_requested_at = ? WHERE id = ? AND active = 0', (requested_at, user_id))

    def set_user_email(self, username: str, email: str) -> None:
        """The address the emails of the tool (Ticket Center, access requests, password resets) send to the user."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            if conn.execute('UPDATE users SET email = ? WHERE username COLLATE NOCASE = ?',
                            (email.strip(), username.strip())).rowcount != 1:
                raise ValueError('User not found')

    def email_preferences(self, usernames: Iterable[str] | None = None) -> dict[str, dict[str, Any]]:
        """How often each user is emailed of the NQ calls and whether of its own changes too, and how often of its tickets
        (ticket #194), by username in lower case: ``nq_frequency`` and ``ticket_frequency`` are empty for the default."""
        wanted = None if usernames is None else {str(name).strip().casefold() for name in usernames if str(name or '').strip()}
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            rows = conn.execute('SELECT username, nq_email_frequency, nq_email_own_changes, ticket_email_frequency FROM users').fetchall()
        return {str(row['username']).casefold(): {'nq_frequency': str(row['nq_email_frequency'] or ''),
                                                  'nq_own_changes': bool(row['nq_email_own_changes']),
                                                  'ticket_frequency': str(row['ticket_email_frequency'] or '')}
                for row in rows if wanted is None or str(row['username']).casefold() in wanted}

    def set_email_preferences(self, username: str, *, nq_frequency: str | None = None, nq_own_changes: bool | None = None,
                              ticket_frequency: str | None = None) -> None:
        """Each user chooses how often it is emailed of the NQ calls and of its tickets (ticket #194); None keeps a value."""
        values = {'nq_email_frequency': nq_frequency, 'nq_email_own_changes': None if nq_own_changes is None else int(bool(nq_own_changes)),
                  'ticket_email_frequency': ticket_frequency}
        values = {column: value for column, value in values.items() if value is not None}
        if not values:
            return
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            if conn.execute(f"UPDATE users SET {', '.join(f'{column} = ?' for column in values)} WHERE username COLLATE NOCASE = ?",
                            (*values.values(), username.strip())).rowcount != 1:
                raise ValueError('User not found')

    def user_emails(self, usernames: Iterable[str]) -> dict[str, str]:
        """The addresses of the active accounts among ``usernames`` that have one, by username in lower case."""
        wanted = {str(name).strip().casefold() for name in usernames if str(name or '').strip()}
        if not wanted:
            return {}
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            rows = conn.execute("SELECT username, email FROM users WHERE active = 1 AND email <> ''").fetchall()
        return {str(row['username']).casefold(): str(row['email']) for row in rows if str(row['username']).casefold() in wanted}

    def update_password(self, username: str, password: str) -> None:
        with self.global_connection() as conn:
            result = conn.execute(
                "UPDATE users SET password_hash = ? WHERE username COLLATE NOCASE = ?",
                (hash_password(password), username.strip()),
            )
            if result.rowcount != 1:
                raise ValueError('User not found')

    def save_login_session(self, token_hash: str, username: str, session_marker: str, created_at: str, expires_at: str) -> None:
        """Keep a login session (only the hash of its token), so it outlives a restart; those that expired go."""
        with self.global_connection() as conn:
            conn.execute('DELETE FROM user_login_sessions WHERE expires_at <= ?', (created_at,))
            conn.execute('INSERT OR REPLACE INTO user_login_sessions (token_hash, username, session_marker, created_at, expires_at) '
                         'VALUES (?, ?, ?, ?, ?)', (token_hash, username, session_marker, created_at, expires_at))

    def login_session(self, token_hash: str) -> sqlite3.Row | None:
        with self.global_connection() as conn:
            return conn.execute('SELECT * FROM user_login_sessions WHERE token_hash = ?', (token_hash,)).fetchone()

    def extend_login_session(self, token_hash: str, expires_at: str) -> None:
        """Move the expiry of a login session (its activity, for sessions with an idle timeout)."""
        with self.global_connection() as conn:
            conn.execute('UPDATE user_login_sessions SET expires_at = ? WHERE token_hash = ?', (expires_at, token_hash))

    def end_login_session(self, token_hash: str) -> None:
        with self.global_connection() as conn:
            conn.execute('DELETE FROM user_login_sessions WHERE token_hash = ?', (token_hash,))

    def login_session_usernames(self, now: str) -> list[str]:
        """The users with a login session that has not expired (Demo Mode signs out those without access)."""
        with self.global_connection() as conn:
            return [str(row['username']) for row in conn.execute(
                'SELECT DISTINCT username FROM user_login_sessions WHERE expires_at > ?', (now,)).fetchall()]

    def end_user_login_sessions(self, username: str, keep_token_hash: str = '') -> None:
        """End the login sessions of a user (all but the one given)."""
        with self.global_connection() as conn:
            conn.execute('DELETE FROM user_login_sessions WHERE username COLLATE NOCASE = ? AND token_hash <> ?',
                         (username.strip(), keep_token_hash))

    def delete_user(self, user_id: int) -> None:
        with self.global_connection() as conn:
            conn.executescript(GLOBAL_SCHEMA)
            cursor = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            if cursor.rowcount == 0:
                raise ValueError("User not found")
            conn.execute("DELETE FROM workspace_group_members WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM admin_notices_seen WHERE user_id = ?", (user_id,))

    def list_users(self) -> list[sqlite3.Row]:
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            return list(conn.execute(
                "SELECT id, username, role, active, created_at, first_name, last_name, access_requested_at, last_login_at, email, "
                "extra_modules_json FROM users ORDER BY id ASC"
            ).fetchall())

    def record_user_login(self, username: str) -> None:
        """Keep the time of the last sign-in of an account, shown in the Users table."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            conn.execute('UPDATE users SET last_login_at = ? WHERE username = ?', (local_now_iso(), username))

    def fill_user_last_logins(self, last_logins: dict[str, str]) -> None:
        """Give the accounts without a last sign-in the one found in the App Events (username → ISO timestamp)."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            conn.executemany(
                "UPDATE users SET last_login_at = ? WHERE username COLLATE NOCASE = ? AND last_login_at = ''",
                [(timestamp, username) for username, timestamp in last_logins.items()],
            )

    def count_active_admin_users(self) -> int:
        with self.global_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM users WHERE role IN ('admin', 'super-admin') AND active = 1",
            ).fetchone()
        return int(row['total']) if row else 0

    def count_super_admin_users(self, *, active_only: bool = False) -> int:
        query = "SELECT COUNT(*) AS total FROM users WHERE role = 'super-admin'"
        if active_only:
            query += ' AND active = 1'
        with self.global_connection() as conn:
            row = conn.execute(query).fetchone()
        return int(row['total']) if row else 0

    def remove_workspace_access(self, workspace_id: str) -> None:
        """Remove a workspace from the accounts and Workspace Groups that open it."""
        self.remap_workspace_access({}, drop=[workspace_id])

    def remap_workspace_access(self, workspace_id_map: dict[str, str], *, drop: Iterable[str] = ()) -> None:
        """Translate imported workspace grants and Workspace Groups from source ids to local ids.

        Every id is translated at once, so a source id that is also a different local id
        is never translated twice. Grants of the ``drop`` ids are removed.
        """
        normalized = {
            str(source).strip(): str(destination).strip()
            for source, destination in workspace_id_map.items()
            if str(source).strip() and str(destination).strip()
        }
        dropped = {str(workspace_id).strip() for workspace_id in drop} - set(normalized)
        if not normalized and not dropped:
            return
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            for table in ('users', 'workspace_groups'):
                for row in conn.execute(f'SELECT id, workspace_ids_json FROM {table}').fetchall():
                    workspace_ids = [
                        normalized.get(workspace_id, workspace_id)
                        for workspace_id in self._workspace_ids_from_json(row['workspace_ids_json'])
                        if workspace_id not in dropped
                    ]
                    conn.execute(
                        f'UPDATE {table} SET workspace_ids_json = ? WHERE id = ?',
                        (self._workspace_ids_json(workspace_ids), int(row['id'])),
                    )

    def workspace_access_snapshot(self, workspace_ids: Iterable[str]) -> dict[str, Any]:
        """The accounts and Workspace Groups that open some workspaces, to re-apply after replacing this database."""
        selected = {str(workspace_id).strip() for workspace_id in workspace_ids if str(workspace_id).strip()}
        snapshot: dict[str, dict[str, list[str]]] = {'users': {}, 'groups': {}}
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            for table, kind, key in (('users', 'users', 'username'), ('workspace_groups', 'groups', 'name')):
                for row in conn.execute(f'SELECT {key}, workspace_ids_json FROM {table}').fetchall():
                    granted = [workspace_id for workspace_id in self._workspace_ids_from_json(row['workspace_ids_json']) if workspace_id in selected]
                    if granted:
                        snapshot[kind][str(row[key]).casefold()] = granted
        return snapshot

    def restore_workspace_access(self, snapshot: dict[str, Any]) -> None:
        """Re-apply a ``workspace_access_snapshot`` to the accounts and Workspace Groups that still exist."""
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            for table, kind, key in (('users', 'users', 'username'), ('workspace_groups', 'groups', 'name')):
                granted_by_name = snapshot.get(kind) or {}
                if not granted_by_name:
                    continue
                for row in conn.execute(f'SELECT id, {key}, workspace_ids_json FROM {table}').fetchall():
                    granted = granted_by_name.get(str(row[key]).casefold())
                    if granted:
                        conn.execute(
                            f'UPDATE {table} SET workspace_ids_json = ? WHERE id = ?',
                            (self._workspace_ids_json(self._workspace_ids_from_json(row['workspace_ids_json']) + list(granted)), int(row['id'])),
                        )

    def users_access_payload(self, workspace_names: dict[str, str], workspace_uids: dict[str, str] | None = None) -> dict[str, Any]:
        """Every account with its password, role, Modules Profile and workspaces, plus the Modules Profiles and
        Workspace Groups, each with its identity. Workspaces are named, with the identity of each one
        (``workspace_identities``), so another server finds them also after a rename."""
        def names(workspace_ids: Iterable[str]) -> list[str]:
            return sorted({workspace_names[item] for item in workspace_ids if item in workspace_names}, key=str.casefold)

        profiles = self.list_modules_profiles()
        groups = self.list_workspace_groups()
        profile_by_user = {user_id: profile['name'] for profile in profiles for user_id in profile['member_ids']}
        groups_by_user: dict[int, list[str]] = {}
        for group in groups:
            for user_id in group['member_ids']:
                groups_by_user.setdefault(user_id, []).append(group['name'])
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            users = conn.execute(
                'SELECT id, uid, username, password_hash, role, active, created_at, workspace_ids_json, first_name, last_name, access_requested_at, '
                'email, last_login_at, nq_email_frequency, nq_email_own_changes, ticket_email_frequency, extra_modules_json FROM users ORDER BY id'
            ).fetchall()
            profile_uids = {int(row['id']): str(row['uid']) for row in conn.execute('SELECT id, uid FROM modules_profiles').fetchall()}
            group_uids = {int(row['id']): str(row['uid']) for row in conn.execute('SELECT id, uid FROM workspace_groups').fetchall()}
        return {
            'workspace_identities': {workspace_names[workspace_id]: uid for workspace_id, uid in (workspace_uids or {}).items()
                                     if workspace_id in workspace_names and uid},
            'modules_profiles': [{'uid': profile_uids.get(int(profile['id']), ''), 'name': profile['name'],
                                  'description': profile['description'], 'modules': profile['modules'],
                                  'color': profile['color'], 'default': profile['is_default']} for profile in profiles],
            'workspace_groups': [{'uid': group_uids.get(int(group['id']), ''), 'name': group['name'], 'description': group['description'],
                                  'workspaces': names(group['workspace_ids'])} for group in groups],
            'users': [{'uid': str(row['uid']), 'username': str(row['username']), 'first_name': str(row['first_name'] or ''),
                       'last_name': str(row['last_name'] or ''), 'email': str(row['email'] or ''),
                       'password_hash': str(row['password_hash']), 'role': str(row['role']),
                       'active': bool(row['active']), 'created_at': str(row['created_at'] or ''),
                       'access_requested_at': str(row['access_requested_at'] or '') if not row['active'] else '',
                       'last_login_at': str(row['last_login_at'] or ''),
                       'nq_email_frequency': str(row['nq_email_frequency'] or ''),
                       'nq_email_own_changes': bool(row['nq_email_own_changes']),
                       'ticket_email_frequency': str(row['ticket_email_frequency'] or ''),
                       'modules_profile': profile_by_user.get(int(row['id'])),
                       'extra_modules': self._profile_modules(row['extra_modules_json']),
                       'workspace_groups': sorted(groups_by_user.get(int(row['id']), []), key=str.casefold),
                       'workspaces': names(self._workspace_ids_from_json(row['workspace_ids_json']))} for row in users],
        }

    def merge_users_access(
        self, payload: object, workspace_ids_by_name: dict[str, str], *,
        source_workspace_names: Iterable[str] | None = None, protected_username: str = '',
        workspace_ids_by_uid: dict[str, str] | None = None, source_workspace_uids: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Add or update the accounts, Modules Profiles and Workspace Groups of a ``users_access_payload``.

        Accounts, profiles and groups are found by their identity, then by their username or name, without case
        differences; one renamed on the other server takes its new name here (an account whose new username another
        account has keeps its own; a new one with a taken username is left out). Those the payload does not have are
        kept, and so are the memberships of groups it does not have. Workspaces are found by their identity, then by
        their name: those missing here are left out and reported, and a group or account keeps the workspaces only this
        server has when the payload names the workspaces of its server. The importing account keeps its username, role,
        active status and password, and at least one active super-admin must remain.
        """
        from src.modules.core.transfer_identities import ItemMatcher

        if not isinstance(payload, dict) or not all(isinstance(payload.get(key), list) for key in ('modules_profiles', 'workspace_groups', 'users')):
            raise ValueError('The Users & Access file is not valid.')
        local_ids = {str(name).casefold(): str(workspace_id) for name, workspace_id in workspace_ids_by_name.items()}
        local_names = {workspace_id: name for name, workspace_id in local_ids.items()}
        by_uid = {str(uid): str(workspace_id) for uid, workspace_id in (workspace_ids_by_uid or {}).items() if str(uid)}
        local_uids = {workspace_id: uid for uid, workspace_id in by_uid.items()}
        identities = payload.get('workspace_identities') if isinstance(payload.get('workspace_identities'), dict) else {}
        source = {str(name).casefold() for name in source_workspace_names} if source_workspace_names is not None else None
        source_uids = {str(uid) for uid in source_workspace_uids or () if str(uid)}
        missing: set[str] = set()

        def resolve(names: object, current: Iterable[str] = ()) -> list[str]:
            resolved = []
            for name in names if isinstance(names, list) else []:
                local = by_uid.get(str(identities.get(str(name)) or '')) or local_ids.get(str(name).casefold())
                if local:
                    resolved.append(local)
                else:
                    missing.add(str(name))
            # The workspaces only this server has: neither their identity nor their name is one of the other server.
            local_only = [item for item in current if source is not None and local_names.get(item, '') not in source
                          and local_uids.get(item, '') not in source_uids]
            return list(dict.fromkeys([*resolved, *local_only]))

        summary: dict[str, Any] = {'users_created': 0, 'users_updated': 0, 'modules_profiles': 0, 'workspace_groups': 0,
                                   'renamed': []}
        with self.global_connection() as conn:
            self._ensure_user_access_schema_once(conn)
            profile_matcher = ItemMatcher([(int(row['id']), str(row['name']), str(row['uid'])) for row in
                                           conn.execute('SELECT id, name, uid FROM modules_profiles').fetchall()])
            profile_ids: dict[str, int] = {}
            default_name = ''
            for profile in payload['modules_profiles']:
                name = str(profile.get('name') or '').strip() if isinstance(profile, dict) else ''
                if not name:
                    continue
                # A package of before names a module by its former key (PPT Dashboards for PPT Designer).
                chosen = ({FORMER_MODULE_KEYS.get(str(module), str(module)) for module in profile.get('modules') or []}
                          if isinstance(profile.get('modules'), list) else set())
                selected = [key for key, _name in MAIN_MODULES if key in chosen]
                modules, color = json.dumps(selected), profile_color(profile.get('color'), selected)
                uid = str(profile.get('uid') or '').strip()
                target, final = profile_matcher.match(uid, name)
                if target is not None:
                    conn.execute('UPDATE modules_profiles SET name = ?, description = ?, modules_json = ?, color = ?, '
                                 "uid = CASE WHEN ? <> '' THEN ? ELSE uid END WHERE id = ?",
                                 (final, str(profile.get('description') or ''), modules, color, uid, uid, int(target)))
                    profile_ids[name.casefold()] = int(target)
                else:
                    profile_ids[name.casefold()] = int(conn.execute(
                        'INSERT INTO modules_profiles (name, description, modules_json, color, is_default, created_at, uid) '
                        "VALUES (?, ?, ?, ?, 0, ?, CASE WHEN ? <> '' THEN ? ELSE lower(hex(randomblob(16))) END)",
                        (final, str(profile.get('description') or ''), modules, color, local_now_iso(), uid, uid),
                    ).lastrowid)
                default_name = name.casefold() if profile.get('default') else default_name
                summary['modules_profiles'] += 1
            if default_name:
                conn.execute('UPDATE modules_profiles SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END', (profile_ids[default_name],))
            summary['renamed'] += [f'Modules Profile {line}' for line in profile_matcher.summary()]
            group_rows = {int(row['id']): row for row in conn.execute('SELECT id, name, uid, workspace_ids_json FROM workspace_groups').fetchall()}
            group_matcher = ItemMatcher([(group_id, str(row['name']), str(row['uid'])) for group_id, row in group_rows.items()])
            group_ids: dict[str, int] = {}
            for group in payload['workspace_groups']:
                name = str(group.get('name') or '').strip() if isinstance(group, dict) else ''
                if not name:
                    continue
                uid = str(group.get('uid') or '').strip()
                target, final = group_matcher.match(uid, name)
                row = group_rows.get(int(target)) if target is not None else None
                workspaces = self._workspace_ids_json(resolve(group.get('workspaces'), self._workspace_ids_from_json(row['workspace_ids_json']) if row else []))
                if row:
                    conn.execute('UPDATE workspace_groups SET name = ?, description = ?, workspace_ids_json = ?, '
                                 "uid = CASE WHEN ? <> '' THEN ? ELSE uid END WHERE id = ?",
                                 (final, str(group.get('description') or ''), workspaces, uid, uid, int(row['id'])))
                    group_ids[name.casefold()] = int(row['id'])
                else:
                    group_ids[name.casefold()] = int(conn.execute(
                        'INSERT INTO workspace_groups (name, description, workspace_ids_json, created_at, uid) '
                        "VALUES (?, ?, ?, ?, CASE WHEN ? <> '' THEN ? ELSE lower(hex(randomblob(16))) END)",
                        (final, str(group.get('description') or ''), workspaces, local_now_iso(), uid, uid),
                    ).lastrowid)
                summary['workspace_groups'] += 1
            summary['renamed'] += [f'Workspace Group {line}' for line in group_matcher.summary()]
            user_rows = {int(row['id']): row for row in conn.execute(
                'SELECT id, uid, username, role, active, password_hash, workspace_ids_json, access_requested_at, email, last_login_at, '
                'nq_email_frequency, nq_email_own_changes, ticket_email_frequency, extra_modules_json FROM users').fetchall()}
            user_matcher = ItemMatcher([(user_id, str(row['username']), str(row['uid'])) for user_id, row in user_rows.items()])
            for account in payload['users']:
                if not isinstance(account, dict):
                    continue
                username, role = str(account.get('username') or '').strip(), str(account.get('role') or '')
                password_hash = str(account.get('password_hash') or '')
                if not username or not password_hash or role not in USER_ROLES:
                    continue
                profile_name = str(account.get('modules_profile') or '').casefold()
                profile_id = profile_ids.get(profile_name)
                if profile_id is None and profile_name:
                    local_profile = conn.execute('SELECT id FROM modules_profiles WHERE name = ? COLLATE NOCASE', (profile_name,)).fetchone()
                    profile_id = int(local_profile['id']) if local_profile else None
                uid = str(account.get('uid') or '').strip()
                target, final = user_matcher.match(uid, username)
                row = user_rows.get(int(target)) if target is not None else None
                if final != username and row is None:
                    # A username is how its user signs in: a new account whose username another account has is left out.
                    summary['renamed'].append(f'user "{username}" left out because another user has that username')
                    continue
                active = bool(account.get('active', True))
                first_name, last_name = str(account.get('first_name') or '').strip(), str(account.get('last_name') or '').strip()
                # The pending access request of an inactive account (packages of earlier versions keep the local one).
                requested_at = str(account.get('access_requested_at') or '') if 'access_requested_at' in account else (
                    str(row['access_requested_at'] or '') if row else '')
                # Its email (packages of earlier versions keep the local one, or derive it from the names).
                email = str(account.get('email') or '').strip() if 'email' in account else (
                    str(row['email'] or '') if row else derived_email(first_name, last_name))
                # Each server records the sign-ins it receives: the account keeps the most recent of both (packages of
                # earlier versions carry none, so the local one stays).
                last_login = later_timestamp(account.get('last_login_at'), row['last_login_at'] if row else '')
                # How often it is emailed of the NQ calls (packages of earlier versions keep the local choice, ticket #194).
                nq_frequency = str(account.get('nq_email_frequency') or '') if 'nq_email_frequency' in account else (
                    str(row['nq_email_frequency'] or '') if row else '')
                nq_own = int(bool(account.get('nq_email_own_changes'))) if 'nq_email_own_changes' in account else (
                    int(row['nq_email_own_changes'] or 0) if row else 0)
                ticket_frequency = str(account.get('ticket_email_frequency') or '') if 'ticket_email_frequency' in account else (
                    str(row['ticket_email_frequency'] or '') if row else '')
                # The modules it sees besides those of its profile (packages of earlier versions keep the local ones).
                extra_modules = json.dumps(self._profile_modules(json.dumps(account.get('extra_modules'))
                                                                 if isinstance(account.get('extra_modules'), list) else '[]')) \
                    if 'extra_modules' in account else (str(row['extra_modules_json'] or '[]') if row else '[]')
                if row:
                    user_id = int(row['id'])
                    new_username = final
                    protected = str(row['username']).casefold() == protected_username.strip().casefold()
                    if protected or final != username:
                        # The importing account, and one whose new username another account has, keep their username.
                        new_username = str(row['username'])
                    if protected:
                        role, active, password_hash = str(row['role']), bool(row['active']), str(row['password_hash'])
                    if new_username != str(row['username']):
                        summary['renamed'].append(f'user "{row["username"]}" renamed "{new_username}"')
                    conn.execute(
                        'UPDATE users SET username = ?, role = ?, active = ?, password_hash = ?, workspace_ids_json = ?, modules_profile_id = ?, '
                        "first_name = ?, last_name = ?, access_requested_at = ?, email = ?, last_login_at = ?, "
                        "nq_email_frequency = ?, nq_email_own_changes = ?, ticket_email_frequency = ?, extra_modules_json = ?, "
                        "uid = CASE WHEN ? <> '' THEN ? ELSE uid END WHERE id = ?",
                        (new_username, role, int(active), password_hash,
                         self._workspace_ids_json(resolve(account.get('workspaces'), self._workspace_ids_from_json(row['workspace_ids_json']))),
                         profile_id, first_name, last_name, '' if active else requested_at, email, last_login, nq_frequency, nq_own,
                         ticket_frequency, extra_modules, uid, uid, user_id),
                    )
                    summary['users_updated'] += 1
                else:
                    user_id = int(conn.execute(
                        'INSERT INTO users (username, password_hash, role, active, created_at, workspace_ids_json, modules_profile_id, '
                        "first_name, last_name, access_requested_at, email, last_login_at, nq_email_frequency, nq_email_own_changes, "
                        "ticket_email_frequency, extra_modules_json, uid) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CASE WHEN ? <> '' THEN ? ELSE lower(hex(randomblob(16))) END)",
                        (username, password_hash, role, int(active), str(account.get('created_at') or '') or local_now_iso(),
                         self._workspace_ids_json(resolve(account.get('workspaces'))), profile_id, first_name, last_name,
                         '' if active else requested_at, email, last_login, nq_frequency, nq_own, ticket_frequency, extra_modules, uid, uid),
                    ).lastrowid)
                    summary['users_created'] += 1
                conn.executemany('DELETE FROM workspace_group_members WHERE group_id = ? AND user_id = ?',
                                 [(group_id, user_id) for group_id in group_ids.values()])
                chosen_groups = account.get('workspace_groups') if isinstance(account.get('workspace_groups'), list) else []
                conn.executemany('INSERT OR IGNORE INTO workspace_group_members (group_id, user_id) VALUES (?, ?)',
                                 [(group_ids[str(name).casefold()], user_id) for name in chosen_groups if str(name).casefold() in group_ids])
            if not conn.execute("SELECT 1 FROM users WHERE role = 'super-admin' AND active = 1").fetchone():
                raise ValueError('The Users & Access file would leave no active super-admin, so nothing was imported.')
        return {**summary, 'missing_workspaces': sorted(missing, key=str.casefold)}

    def list_active_users_by_usernames(self, usernames: list[str]) -> list[str]:
        normalized = [username.strip() for username in usernames if username and username.strip()]
        if not normalized:
            return []
        placeholders = ','.join('?' for _ in normalized)
        with self.global_connection() as conn:
            rows = conn.execute(
                f"SELECT username FROM users WHERE active = 1 AND username COLLATE NOCASE IN ({placeholders})",
                normalized,
            ).fetchall()
        existing = {str(row['username']).casefold() for row in rows}
        return [username for username in normalized if username.casefold() in existing]

    def add_dataset(self, file_name: str, stored_path: str, uploaded_by: str) -> tuple[int, bool]:
        with self.connection() as conn:
            existing = conn.execute(
                "SELECT id FROM datasets WHERE stored_path = ? ORDER BY uploaded_at DESC, id DESC LIMIT 1",
                (stored_path,),
            ).fetchone()
            if existing:
                dataset_id = int(existing['id'])
                conn.execute(
                    """
                    UPDATE datasets
                    SET file_name = ?
                    WHERE id = ?
                    """,
                    (file_name, dataset_id),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO dataset_profiles (dataset_id, status, progress, updated_at) VALUES (?, 'queued', 0, ?)
                    """,
                    (dataset_id, local_now_iso()),
                )
                return dataset_id, False
            cursor = conn.execute(
                "INSERT INTO datasets (file_name, stored_path, uploaded_by, uploaded_at) VALUES (?, ?, ?, ?)",
                (file_name, stored_path, uploaded_by, local_now_iso()),
            )
            dataset_id = int(cursor.lastrowid)
            conn.execute(
                "INSERT INTO dataset_profiles (dataset_id, status, progress, updated_at) VALUES (?, 'queued', 0, ?)",
                (dataset_id, local_now_iso()),
            )
            return dataset_id, True

    def rename_dataset_file(self, dataset_id: int, file_name: str, stored_path: str) -> sqlite3.Row:
        """Update a dataset's source metadata and all materialised source-file labels: those of the rows of a CDR whose
        columnar copy is its only store in the copy (its ``source_file`` column alone rewritten, see cdr_store.change_cdr),
        and none of an emptied combined table, whose rows read them from the copies."""
        from src.modules.cdr import cdr_store

        table_name = self.dataset_rows_table_name(dataset_id)
        with self.connection() as conn:
            dataset = conn.execute(
                "SELECT id, file_name, stored_path FROM datasets WHERE id = ?", (dataset_id,)
            ).fetchone()
            if not dataset:
                raise ValueError('Dataset not found.')
            duplicate = conn.execute(
                "SELECT id FROM datasets WHERE stored_path = ? AND id != ?", (stored_path, dataset_id)
            ).fetchone()
            if duplicate:
                raise ValueError('Another dataset already uses that file path.')

        def source_column(columns: Iterable[str]) -> str | None:
            return next((column for column in columns if column.casefold() == 'source_file'), None)

        def update_source_file(conn: sqlite3.Connection, table: str, *, scoped_to_dataset: bool) -> None:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
            ).fetchone()
            if not exists:
                return
            column = source_column(self._table_columns(conn, table))
            if not column:
                return
            where_clause = ' WHERE dataset_id = ?' if scoped_to_dataset else ''
            parameters: tuple[Any, ...] = (file_name, dataset_id) if scoped_to_dataset else (file_name,)
            conn.execute(
                f"UPDATE {self._quote_identifier(table)} "
                f"SET {self._quote_identifier(column)} = ?{where_clause}",
                parameters,
            )

        def rename(*, rows_in_table: bool) -> None:
            with self.connection() as conn:
                conn.execute(
                    "UPDATE datasets SET file_name = ?, stored_path = ? WHERE id = ?",
                    (file_name, stored_path, dataset_id),
                )
                if rows_in_table:
                    update_source_file(conn, table_name, scoped_to_dataset=False)
                for dataset_kind in ('data', 'voice', 'speech'):
                    if not self._combined_in_copies(dataset_kind):
                        update_source_file(conn, self.reporting_rows_table_name(dataset_kind), scoped_to_dataset=True)

        def in_copy() -> bool | None:
            if int(dataset_id) not in cdr_store.shadow_ids(self.db_path):
                return None
            column = source_column(self.list_dataset_row_columns(dataset_id))
            if column and not cdr_store.change_copy_columns(self, dataset_id, constants={column: file_name}):
                return None
            rename(rows_in_table=False)
            return True

        def in_table() -> bool:
            rename(rows_in_table=True)
            return True

        cdr_store.change_cdr(self, dataset_id, in_copy, in_table)
        return dataset

    def get_workspace_state(self, key: str) -> str | None:
        with self.connection() as conn:
            row = conn.execute('SELECT value FROM workspace_state WHERE key = ?', (key,)).fetchone()
            return str(row['value']) if row else None

    def set_workspace_state(self, key: str, value: str) -> None:
        with self.connection() as conn:
            conn.execute(
                'INSERT INTO workspace_state (key, value) VALUES (?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                (key, value),
            )

    def list_main_cities(self) -> list[str]:
        """Return the configured Main Cities for this workspace."""
        raw = self.get_workspace_state(MAIN_CITIES_STATE_KEY)
        try:
            values = json.loads(raw) if raw else []
        except (TypeError, json.JSONDecodeError):
            return []
        if not isinstance(values, list):
            return []
        result: list[str] = []
        seen: set[str] = set()
        for value in values:
            city = str(value).strip()
            key = city.casefold()
            if city and key not in seen:
                result.append(city)
                seen.add(key)
        return result

    def set_main_cities(self, cities: Iterable[object]) -> list[str]:
        """Persist a de-duplicated, ordered Main Cities selection."""
        result: list[str] = []
        seen: set[str] = set()
        for value in cities:
            city = str(value).strip()
            key = city.casefold()
            if city and key not in seen:
                result.append(city)
                seen.add(key)
        self.set_workspace_state(MAIN_CITIES_STATE_KEY, json.dumps(result, ensure_ascii=False))
        return result

    def get_scoring_configuration(self) -> dict[str, Any]:
        """Return the active validated scoring configuration in this workspace."""
        profile_state = self.get_scoring_profiles()
        active_id = profile_state['active_profile_id']
        return next(profile['configuration'] for profile in profile_state['profiles']
                    if profile['id'] == active_id)

    def get_scoring_profiles(self) -> dict[str, Any]:
        """Return all named scoring profiles, migrating a legacy single config in memory."""
        from src.modules.scoring.scoring_config import (
            default_scoring_profile,
            migrate_known_legacy_2026_profiles,
            validate_scoring_configuration,
            validate_scoring_profiles,
        )

        raw = self.get_workspace_state(SCORING_CONFIGURATION_STATE_KEY)
        if raw is None or not raw.strip():
            raise ValueError('Import the Scoring & GAP Analysis Methodologies before calculating scoring.')
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict) and 'profiles' in payload:
                profiles = validate_scoring_profiles(payload)
                return migrate_known_legacy_2026_profiles(profiles)
            profile = default_scoring_profile(validate_scoring_configuration(payload))
            profiles = validate_scoring_profiles({
                'active_profile_id': profile['id'],
                'profiles': [profile],
            })
            return migrate_known_legacy_2026_profiles(profiles)
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise ValueError(f'Stored workspace scoring configuration is invalid: {error}') from error

    def get_scoring_profile(self, profile_id: str | None = None) -> dict[str, Any]:
        """Return the active scoring profile or a selected profile by id."""
        profiles = self.get_scoring_profiles()
        selected_id = profile_id or profiles['active_profile_id']
        profile = next((item for item in profiles['profiles'] if item['id'] == selected_id), None)
        if profile is None:
            raise ValueError(f'Scoring methodology {selected_id} was not found.')
        return profile

    def replace_scoring_profiles(self, payload: object) -> dict[str, Any]:
        """Validate and persist a complete named scoring profile collection."""
        from src.modules.scoring.scoring_config import validate_scoring_profiles
        from src.modules.scoring.scoring_methodologies import check_campaign_overlaps

        profiles = validate_scoring_profiles(payload)
        # Saved methodologies cannot share a campaign (those saved before are still read).
        check_campaign_overlaps(profiles['profiles'])
        self.set_workspace_state(
            SCORING_CONFIGURATION_STATE_KEY,
            json.dumps(profiles, ensure_ascii=False, separators=(',', ':')),
        )
        return profiles

    def replace_scoring_configuration(self, payload: object) -> dict[str, Any]:
        """Replace only the active profile's configuration, preserving other profiles."""
        from src.modules.scoring.scoring_config import (
            default_scoring_profile,
            validate_scoring_configuration,
            validate_scoring_profiles,
        )

        configuration = validate_scoring_configuration(payload)
        raw = self.get_workspace_state(SCORING_CONFIGURATION_STATE_KEY)
        try:
            if raw is None or not raw.strip():
                profile = default_scoring_profile(configuration)
                profiles = {'active_profile_id': profile['id'], 'profiles': [profile]}
            else:
                profiles = self.get_scoring_profiles()
                active = next(item for item in profiles['profiles']
                              if item['id'] == profiles['active_profile_id'])
                profiles = {
                    'active_profile_id': profiles['active_profile_id'],
                    'profiles': [
                        {**item, 'configuration': configuration}
                        if item['id'] == active['id'] else item
                        for item in profiles['profiles']
                    ],
                }
            profiles = validate_scoring_profiles(profiles)
            configuration = next(
                item['configuration'] for item in profiles['profiles']
                if item['id'] == profiles['active_profile_id']
            )
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise ValueError(f'Stored workspace scoring configuration is invalid: {error}') from error
        self.set_workspace_state(SCORING_CONFIGURATION_STATE_KEY,
                                 json.dumps(profiles, ensure_ascii=False, separators=(',', ':')))
        return configuration

    def try_set_workspace_state(self, key: str, value: str, *, timeout_seconds: float = 0.25) -> bool:
        """Best-effort state update that never waits behind a long Workspace writer."""
        try:
            with closing(workspace_store.connect(self.db_path, timeout=timeout_seconds)) as conn, conn:
                conn.execute(f"PRAGMA busy_timeout = {max(1, int(timeout_seconds * 1000))}")
                # Written outside the coordinated connections: counted here for the reads kept of the workspace.
                _count_workspace_write(str(Path(self.db_path).resolve()), ['workspace_state'])
                conn.execute(
                    'INSERT INTO workspace_state (key, value) VALUES (?, ?) '
                    'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                    (key, value),
                )
            return True
        except sqlite3.OperationalError:
            return False

    def get_application_state(self, key: str) -> str | None:
        with self.global_connection() as conn:
            conn.executescript(GLOBAL_SCHEMA)
            row = conn.execute('SELECT value FROM application_state WHERE key = ?', (key,)).fetchone()
            return str(row['value']) if row else None

    def set_application_state(self, key: str, value: str) -> None:
        with self.global_connection() as conn:
            conn.executescript(GLOBAL_SCHEMA)
            conn.execute(
                'INSERT INTO application_state (key, value) VALUES (?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                (key, value),
            )

    def delete_application_state(self, key: str) -> None:
        with self.global_connection() as conn:
            conn.executescript(GLOBAL_SCHEMA)
            conn.execute('DELETE FROM application_state WHERE key = ?', (key,))

    def list_calculated_dimensions(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                'SELECT name, definition_json, position, updated_at FROM autocalculated_fields ORDER BY position, name COLLATE NOCASE'
            ).fetchall()
        return [json.loads(str(row['definition_json'])) for row in rows]

    def list_operator_mappings(self) -> dict[str, str]:
        return self._list_chart_mappings('operator')

    def list_vendor_mappings(self) -> dict[str, str]:
        return self._list_chart_mappings('vendor')

    def _memoised_chart_mapping_read(self, name: str, mapping_type: str, read):
        key = (str(self.db_path), name, mapping_type)
        now = monotonic()
        with _chart_mapping_memo_lock:
            generation = _chart_mapping_generation
            cached = _chart_mapping_memo.get(key)
            if cached and cached[1] == generation and now - cached[0] < CHART_MAPPING_MEMO_SECONDS:
                return copy.deepcopy(cached[2])
        value = read()
        with _chart_mapping_memo_lock:
            if _chart_mapping_generation == generation:
                _chart_mapping_memo[key] = (now, generation, value)
        return copy.deepcopy(value)

    def _list_chart_mappings(self, mapping_type: str) -> dict[str, str]:
        table = self._chart_mapping_table(mapping_type)

        def read():
            with self.connection() as conn:
                rows = conn.execute(
                    f'SELECT source_value, canonical_value FROM {table} ORDER BY source_value COLLATE NOCASE'
                ).fetchall()
            return {str(row['source_value']).strip().casefold(): str(row['canonical_value']).strip() for row in rows}

        return self._memoised_chart_mapping_read('mappings', mapping_type, read)

    def list_operator_mapping_groups(self) -> list[dict[str, Any]]:
        return self._list_chart_mapping_groups('operator')

    def list_vendor_mapping_groups(self) -> list[dict[str, Any]]:
        return self._list_chart_mapping_groups('vendor')

    @staticmethod
    def _chart_mapping_table(mapping_type: str) -> str:
        if mapping_type not in {'operator', 'vendor'}:
            raise ValueError('Unknown chart mapping type.')
        return f'{mapping_type}_mappings'

    def _list_chart_mapping_groups(self, mapping_type: str) -> list[dict[str, Any]]:
        """Return editable aliases, colour and explicit chart order."""
        return self._memoised_chart_mapping_read('groups', mapping_type, lambda: self._read_chart_mapping_groups(mapping_type))

    def _read_chart_mapping_groups(self, mapping_type: str) -> list[dict[str, Any]]:
        table = self._chart_mapping_table(mapping_type)
        query = (f'SELECT m.source_value, m.canonical_value, g.position, g.color, {{role}}, {{nr_modes}} FROM {table} m '
                 'JOIN chart_mapping_groups g ON g.mapping_type = ? '
                 'AND g.canonical_value = m.canonical_value COLLATE NOCASE '
                 'ORDER BY g.position, g.canonical_value COLLATE NOCASE, m.source_value COLLATE NOCASE')
        with self.connection() as conn:
            try:
                rows = conn.execute(query.format(role='g.role', nr_modes='g.nr_modes'), (mapping_type,)).fetchall()
            except sqlite3.OperationalError as error:
                if 'role' not in str(error) and 'nr_modes' not in str(error):
                    raise
                # A workspace database written before the Roles or the NR Modes (not opened since): its labels have none.
                role = 'g.role' if 'role' not in str(error) else "'' AS role"
                try:
                    rows = conn.execute(query.format(role=role, nr_modes="'' AS nr_modes"), (mapping_type,)).fetchall()
                except sqlite3.OperationalError as older:
                    if 'role' not in str(older):
                        raise
                    rows = conn.execute(query.format(role="'' AS role", nr_modes="'' AS nr_modes"), (mapping_type,)).fetchall()
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            canonical = str(row['canonical_value']).strip()
            key = canonical.casefold()
            group = grouped.setdefault(key, {
                'canonical': canonical, 'aliases': [], 'position': int(row['position']),
                'color': str(row['color']),
            })
            # Only a label with a part (Focus or Exclude) carries it, so the labels of the workspaces that give none
            # (and the caches keyed by them) stay as they were.
            role = normalize_mapping_role(row['role'])
            if role:
                group['role'] = role
            # Likewise only a label with a network in one NR Mode alone carries its NR Modes.
            nr_modes = normalize_nr_modes(row['nr_modes'])
            if nr_modes:
                group['nr_modes'] = nr_modes
            source = str(row['source_value']).strip()
            if source.casefold() != key:
                group['aliases'].append(source)
        return list(grouped.values())

    def chart_mapping_settings(self) -> dict[str, Any]:
        from src.modules.mapping.campaign_maps import load_campaign_map

        return {
            'operator_mappings': self.list_operator_mappings(),
            'operator_mapping_groups': self.list_operator_mapping_groups(),
            'vendor_mappings': self.list_vendor_mappings(),
            'vendor_mapping_groups': self.list_vendor_mapping_groups(),
            # Part of the chart cache keys: a new Campaign Map repaints the cached charts.
            'campaign_map': load_campaign_map(self),
        }

    def map_area_source(self) -> dict[str, Any]:
        """Where a Filled Map reads the polygons of the Map Areas of this workspace, and when each country's were saved
        (``map_areas`` in the attrs of the CDRs of a chart, see chart_types)."""
        from src.modules.network.map_areas import TABLE

        try:
            with self.connection() as connection:
                rows = connection.execute(f'SELECT country_code, updated_at FROM {TABLE}').fetchall()
        except sqlite3.Error:
            rows = []
        return {'db': str(self.db_path), 'layers': {str(row[0]): str(row[1] or '') for row in rows}}

    def replace_operator_mapping_group(
        self, original_canonical: str | None, canonical_value: str, aliases: Iterable[object],
        color: str | None = None, role: str | None = None, nr_modes: Iterable[str] | str | None = None,
    ) -> None:
        self._replace_chart_mapping_group('operator', original_canonical, canonical_value, aliases, color, role, nr_modes)

    def replace_vendor_mapping_group(
        self, original_canonical: str | None, canonical_value: str, aliases: Iterable[object],
        color: str | None = None,
    ) -> None:
        self._replace_chart_mapping_group('vendor', original_canonical, canonical_value, aliases, color)

    @_invalidates_chart_mappings
    def _replace_chart_mapping_group(
        self, mapping_type: str, original_canonical: str | None, canonical_value: str,
        aliases: Iterable[object], color: str | None, role: str | None = None,
        nr_modes: Iterable[str] | str | None = None,
    ) -> None:
        """Create or replace one canonical chart identity and its aliases; ``role`` None keeps its part (Focus or
        Exclude) and ``nr_modes`` None its NR Modes."""
        table = self._chart_mapping_table(mapping_type)
        label = mapping_type.title()
        canonical = str(canonical_value).strip()
        if not canonical:
            raise ValueError(f'Canonical {label} is required.')
        normalized_color = str(color or '').strip().upper()
        if normalized_color and not re.fullmatch(r'#[0-9A-F]{6}', normalized_color):
            raise ValueError('Colour must use the #RRGGBB format.')
        original = str(original_canonical or '').strip()
        desired_sources: dict[str, str] = {canonical.casefold(): canonical}
        for raw_alias in aliases:
            alias = str(raw_alias).strip()
            if alias:
                desired_sources.setdefault(alias.casefold(), alias)

        with self.connection() as conn:
            self._ensure_chart_mapping_role_column(conn)
            rows = conn.execute(
                f'SELECT source_value, canonical_value FROM {table}'
            ).fetchall()
            if not original and any(
                str(row['canonical_value']).strip().casefold() == canonical.casefold() for row in rows
            ):
                original = canonical
            if original and not any(
                str(row['canonical_value']).strip().casefold() == original.casefold() for row in rows
            ):
                raise ValueError(f'The {label} Mapping group no longer exists.')
            if any(
                str(row['canonical_value']).strip().casefold() == canonical.casefold()
                and str(row['canonical_value']).strip().casefold() != original.casefold()
                for row in rows
            ):
                raise ValueError(f'Another {label} Mapping already uses this canonical label.')
            conflicts = sorted({
                str(row['source_value']).strip()
                for row in rows
                if str(row['source_value']).strip().casefold() in desired_sources
                and str(row['canonical_value']).strip().casefold() != original.casefold()
            }, key=str.casefold)
            if conflicts:
                raise ValueError(
                    f"These aliases already belong to another canonical {label}: {', '.join(conflicts)}."
                )
            previous = conn.execute(
                'SELECT position, color, role, nr_modes FROM chart_mapping_groups '
                'WHERE mapping_type = ? AND canonical_value = ? COLLATE NOCASE',
                (mapping_type, original or canonical),
            ).fetchone()
            position = int(previous['position']) if previous else int(conn.execute(
                'SELECT COALESCE(MAX(position), -1) + 1 FROM chart_mapping_groups WHERE mapping_type = ?',
                (mapping_type,),
            ).fetchone()[0])
            selected_color = normalized_color or (str(previous['color']) if previous else '#6F42C1')
            selected_role = normalize_mapping_role(previous['role'] if previous else '') if role is None else normalize_mapping_role(role)
            selected_nr_modes = ','.join(normalize_nr_modes(
                (previous['nr_modes'] if previous else '') if nr_modes is None or mapping_type != 'operator' else nr_modes))
            if original:
                conn.execute(
                    f'DELETE FROM {table} WHERE canonical_value = ? COLLATE NOCASE',
                    (original,),
                )
                conn.execute(
                    'DELETE FROM chart_mapping_groups WHERE mapping_type = ? AND canonical_value = ? COLLATE NOCASE',
                    (mapping_type, original),
                )
            conn.execute(
                'INSERT INTO chart_mapping_groups (mapping_type, canonical_value, position, color, role, nr_modes) '
                'VALUES (?, ?, ?, ?, ?, ?)',
                (mapping_type, canonical, position, selected_color, selected_role, selected_nr_modes),
            )
            conn.executemany(
                f'INSERT INTO {table} (source_value, canonical_value) VALUES (?, ?)',
                [(source, canonical) for source in desired_sources.values()],
            )
            self._check_operator_roles(conn, mapping_type)

    @_invalidates_chart_mappings
    def assign_chart_mapping_sources(self, mapping_type: str, assignments: Iterable[tuple[str, str]]) -> int:
        """Assign source values to labels: an existing group, or a new one at the end; returns how many changed.

        A value leaves the group it belonged to. The canonical label of a group stays in it (rename the
        group to change it), and a label that is a source value of another group cannot become a group.
        """
        table = self._chart_mapping_table(mapping_type)
        title = mapping_type.title()
        changed = 0
        with self.connection() as conn:
            for raw_source, raw_label in assignments:
                source, label = str(raw_source or '').strip(), str(raw_label or '').strip()
                if not source or not label:
                    continue
                current = conn.execute(f'SELECT canonical_value FROM {table} WHERE source_value = ? COLLATE NOCASE',
                                       (source,)).fetchone()
                current_label = str(current['canonical_value']).strip() if current else ''
                if current_label.casefold() == label.casefold():
                    continue
                if current_label.casefold() == source.casefold():
                    raise ValueError(f'{source} is also one of the {title} labels: rename that label to change it.')
                group = conn.execute('SELECT canonical_value FROM chart_mapping_groups WHERE mapping_type = ? '
                                     'AND canonical_value = ? COLLATE NOCASE', (mapping_type, label)).fetchone()
                if group is None:
                    owner = conn.execute(f'SELECT canonical_value FROM {table} WHERE source_value = ? COLLATE NOCASE',
                                         (label,)).fetchone()
                    if owner is not None and label.casefold() != source.casefold():
                        raise ValueError(f'{label} is a name of the CDRs shown as {owner["canonical_value"]}: '
                                         f'give {source} the label {owner["canonical_value"]} or another one.')
                conn.execute(f'DELETE FROM {table} WHERE source_value = ? COLLATE NOCASE', (source,))
                if group is None:
                    position = int(conn.execute('SELECT COALESCE(MAX(position), -1) + 1 FROM chart_mapping_groups '
                                                'WHERE mapping_type = ?', (mapping_type,)).fetchone()[0])
                    conn.execute('INSERT INTO chart_mapping_groups (mapping_type, canonical_value, position, color) '
                                 'VALUES (?, ?, ?, ?)', (mapping_type, label, position, '#6F42C1'))
                    conn.execute(f'INSERT OR IGNORE INTO {table} (source_value, canonical_value) VALUES (?, ?)', (label, label))
                    canonical = label
                else:
                    canonical = str(group['canonical_value'])
                conn.execute(f'INSERT OR REPLACE INTO {table} (source_value, canonical_value) VALUES (?, ?)', (source, canonical))
                changed += 1
        return changed

    def ready_cdr_dataset_names(self) -> dict[int, str]:
        """The file names of the ready CDRs (CDR-DATA, CDR-VOICE and CDR-SPEECH) of the workspace."""
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT d.id, d.file_name FROM datasets d JOIN dataset_profiles p ON p.dataset_id = d.id "
                "WHERE p.status = 'ready' AND LOWER(COALESCE(p.dataset_kind, '')) IN ('data', 'voice', 'speech')"
            ).fetchall()
        return {int(row['id']): str(row['file_name'] or '') for row in rows}

    def ready_cdr_nr_modes(self) -> dict[int, str | None]:
        """The NR Mode (NSA or SA) of the ready CDRs of the workspace."""
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT d.id, d.file_name, p.dataset_kind, p.nr_mode FROM datasets d JOIN dataset_profiles p ON p.dataset_id = d.id "
                "WHERE p.status = 'ready' AND LOWER(COALESCE(p.dataset_kind, '')) IN ('data', 'voice', 'speech')"
            ).fetchall()
        return {int(row['id']): dataset_nr_mode(row['dataset_kind'], row['nr_mode'], row['file_name']) for row in rows}

    def out_of_scope_condition(self, dataset_ids: Iterable[int], operator_sql: str,
                               dataset_sql: str | None = None) -> tuple[str, list[Any]]:
        """The SQL condition that leaves out the rows of some CDRs of the operators out of scope in their NR Mode (see
        ``operator_roles.out_of_scope_sql``); no parameters when none is."""
        from src.modules.mapping.operator_roles import out_of_scope_pairs, out_of_scope_sql

        try:
            groups = self.list_operator_mapping_groups()
        except sqlite3.OperationalError:
            # A workspace database without Operator Maps: no operator is out of scope.
            return '1', []
        if not out_of_scope_pairs(groups):
            return '1', []
        modes = self.ready_cdr_nr_modes()
        return out_of_scope_sql(groups, {int(dataset_id): modes.get(int(dataset_id)) for dataset_id in dataset_ids},
                                operator_sql, dataset_sql)

    def delete_operator_mapping_group(self, canonical_value: str) -> None:
        self._delete_chart_mapping_group('operator', canonical_value)

    def delete_vendor_mapping_group(self, canonical_value: str) -> None:
        self._delete_chart_mapping_group('vendor', canonical_value)

    @_invalidates_chart_mappings
    def _delete_chart_mapping_group(self, mapping_type: str, canonical_value: str) -> None:
        table = self._chart_mapping_table(mapping_type)
        canonical = str(canonical_value).strip()
        if not canonical:
            raise ValueError(f'Canonical {mapping_type.title()} is required.')
        with self.connection() as conn:
            result = conn.execute(
                f'DELETE FROM {table} WHERE canonical_value = ? COLLATE NOCASE',
                (canonical,),
            )
            if result.rowcount < 1:
                raise ValueError(f'The {mapping_type.title()} Mapping group no longer exists.')
            conn.execute(
                'DELETE FROM chart_mapping_groups WHERE mapping_type = ? AND canonical_value = ? COLLATE NOCASE',
                (mapping_type, canonical),
            )
            self._check_operator_roles(conn, mapping_type)
            self._compact_chart_mapping_positions(conn, mapping_type)

    @_invalidates_chart_mappings
    def move_chart_mapping_group(self, mapping_type: str, canonical_value: str, direction: str) -> None:
        if direction not in {'up', 'down'}:
            raise ValueError('Choose a valid mapping direction.')
        canonical = str(canonical_value).strip()
        with self.connection() as conn:
            groups = conn.execute(
                'SELECT canonical_value, position FROM chart_mapping_groups WHERE mapping_type = ? '
                'ORDER BY position, canonical_value COLLATE NOCASE',
                (mapping_type,),
            ).fetchall()
            index = next((i for i, row in enumerate(groups) if str(row['canonical_value']).casefold() == canonical.casefold()), None)
            if index is None:
                raise ValueError(f'The {mapping_type.title()} Mapping group no longer exists.')
            target = index - 1 if direction == 'up' else index + 1
            if target < 0 or target >= len(groups):
                return
            current_row, target_row = groups[index], groups[target]
            temporary_position = max(int(row['position']) for row in groups) + 1
            conn.execute(
                'UPDATE chart_mapping_groups SET position = ? WHERE mapping_type = ? AND canonical_value = ?',
                (temporary_position, mapping_type, current_row['canonical_value']),
            )
            conn.execute(
                'UPDATE chart_mapping_groups SET position = ? WHERE mapping_type = ? AND canonical_value = ?',
                (int(current_row['position']), mapping_type, target_row['canonical_value']),
            )
            conn.execute(
                'UPDATE chart_mapping_groups SET position = ? WHERE mapping_type = ? AND canonical_value = ?',
                (int(target_row['position']), mapping_type, current_row['canonical_value']),
            )

    @staticmethod
    def _compact_chart_mapping_positions(conn: sqlite3.Connection, mapping_type: str) -> None:
        rows = conn.execute(
            'SELECT canonical_value FROM chart_mapping_groups WHERE mapping_type = ? '
            'ORDER BY position, canonical_value COLLATE NOCASE',
            (mapping_type,),
        ).fetchall()
        for position, row in enumerate(rows):
            conn.execute(
                'UPDATE chart_mapping_groups SET position = ? WHERE mapping_type = ? AND canonical_value = ?',
                (position, mapping_type, row['canonical_value']),
            )

    def replace_operator_mapping_groups(self, groups: Iterable[dict[str, Any]]) -> None:
        self._replace_chart_mapping_groups('operator', groups)

    def replace_vendor_mapping_groups(self, groups: Iterable[dict[str, Any]]) -> None:
        self._replace_chart_mapping_groups('vendor', groups)

    @_invalidates_chart_mappings
    def _replace_chart_mapping_groups(self, mapping_type: str, groups: Iterable[dict[str, Any]]) -> None:
        """Replace every mapping group with one validated portable payload."""
        table = self._chart_mapping_table(mapping_type)
        label = mapping_type.title()
        rows: list[tuple[str, str]] = []
        group_rows: list[tuple[str, str, int, str, str, str]] = []
        assigned_sources: dict[str, str] = {}
        canonical_labels: set[str] = set()
        for position, group in enumerate(groups):
            if not isinstance(group, dict):
                raise ValueError(f'Each {label} Mapping group must be an object.')
            canonical = str(group.get('canonical') or '').strip()
            if not canonical:
                raise ValueError(f'Every {label} Mapping group requires a canonical label.')
            canonical_key = canonical.casefold()
            if canonical_key in canonical_labels:
                raise ValueError(f'Duplicate canonical {label} Mapping: {canonical}.')
            canonical_labels.add(canonical_key)
            aliases = group.get('aliases')
            if not isinstance(aliases, list):
                raise ValueError(f'{label} Mapping aliases for {canonical} must be a list.')
            color = str(group.get('color') or '#6F42C1').strip().upper()
            if not re.fullmatch(r'#[0-9A-F]{6}', color):
                raise ValueError(f'Colour for {canonical} must use the #RRGGBB format.')
            # A package exported before the NR Modes gives each label every NR Mode.
            group_rows.append((mapping_type, canonical, position, color, normalize_mapping_role(group.get('role')),
                               ','.join(normalize_nr_modes(group.get('nr_modes')) if mapping_type == 'operator' else [])))
            for source in [canonical, *(str(value).strip() for value in aliases)]:
                if not source:
                    continue
                source_key = source.casefold()
                previous = assigned_sources.get(source_key)
                if previous and previous.casefold() != canonical_key:
                    raise ValueError(f'{label} alias {source} belongs to more than one canonical label.')
                if previous:
                    continue
                assigned_sources[source_key] = canonical
                rows.append((source, canonical))
        with self.connection() as conn:
            self._ensure_chart_mapping_role_column(conn)
            conn.execute(f'DELETE FROM {table}')
            conn.execute('DELETE FROM chart_mapping_groups WHERE mapping_type = ?', (mapping_type,))
            conn.executemany(
                'INSERT INTO chart_mapping_groups (mapping_type, canonical_value, position, color, role, nr_modes) '
                'VALUES (?, ?, ?, ?, ?, ?)', group_rows,
            )
            conn.executemany(
                f'INSERT INTO {table} (source_value, canonical_value) VALUES (?, ?)', rows,
            )
            self._check_operator_roles(conn, mapping_type)

    def invalidate_cdr_normalization(self) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE dataset_profiles SET normalization_version = 0, updated_at = ? "
                "WHERE dataset_kind IN ('data', 'voice', 'speech') AND status = 'ready'",
                (local_now_iso(),),
            )

    def replace_calculated_dimensions(
        self, definitions: list[dict[str, Any]], *, materialization_state: str = '1',
    ) -> None:
        timestamp = local_now_iso()
        with self.connection() as conn:
            conn.execute('DELETE FROM autocalculated_fields')
            conn.executemany(
                'INSERT INTO autocalculated_fields (name, definition_json, position, updated_at) VALUES (?, ?, ?, ?)',
                [
                    (str(item['name']), json.dumps(item, ensure_ascii=False), position, timestamp)
                    for position, item in enumerate(definitions)
                ],
            )
            conn.execute(
                'INSERT INTO workspace_state (key, value) VALUES (?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                ('calculated_dimensions_initialized', '1'),
            )
            # Persist the requested materialization state in the same
            # transaction as the definitions. This keeps both deferred saves
            # and queued rebuilds crash-safe without a second Workspace write
            # racing a materialization worker.
            conn.execute(
                'INSERT INTO workspace_state (key, value) VALUES (?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                ('calculated_dimensions_need_materialization', materialization_state),
            )

    def drop_reporting_table(self, dataset_kind: str) -> None:
        from src.modules.cdr import cdr_store

        table_name = self.reporting_rows_table_name(dataset_kind)
        with self.connection() as conn:
            conn.execute(f'DROP TABLE IF EXISTS {self._quote_identifier(table_name)}')
            # An emptied combined table keeps its rows in its row map: they go with it, so that Recreate maps again only
            # the CDRs it includes (a Daily or Weekly CDR replaced by a newer one no longer counts).
            if self._combined_in_copies(dataset_kind):
                cdr_store.ensure_combined_tables(conn)
                conn.execute(f'DELETE FROM {cdr_store.COMBINED_ROWS_TABLE} WHERE kind = ?', (str(dataset_kind),))

    def replace_dataset_rows(self, dataset_id: int, df: pd.DataFrame) -> None:
        from src.modules.cdr import cdr_store

        table_name = self.dataset_rows_table_name(dataset_id)
        safe_df = self._sqlite_safe_frame(df)

        def make_table(connection: sqlite3.Connection, table: str, frame: pd.DataFrame) -> None:
            # The table, and its indexes, writing the rows makes.
            connection.execute(pd.io.sql.get_schema(frame, table, con=connection))
            self._create_dataset_row_indexes(connection, table, frame.columns.tolist())

        # A CDR whose columnar copy is its only store given its rows again with some columns changed (a mapping): only
        # those columns are rewritten in the copy, never the whole CDR through its table (see cdr_store).
        if cdr_store.replace_copy_rows(self, dataset_id, safe_df, make_table):
            return
        # The new table stays until its columnar copy holds it (see cdr_store.hold).
        with cdr_store.hold(self, dataset_id), self.connection() as conn:
            # The new rows replace the table as it is (an empty table of a CDR whose copy held its rows too).
            conn.write_cdr_tables()
            # Reserve the writer before dropping the old materialisation.  A
            # background refresh can otherwise create the same table during
            # pandas' replace path between its DROP and CREATE statements.
            conn.execute('BEGIN IMMEDIATE')
            conn.execute(f"DROP TABLE IF EXISTS {self._quote_identifier(table_name)}")
            # The table has just been removed under the writer lock.  Appending
            # makes pandas create it without issuing a second DROP/commit,
            # leaving no window for another connection to recreate it first.
            safe_df.to_sql(table_name, conn, if_exists='append', index=False)
            self._create_dataset_row_indexes(conn, table_name, safe_df.columns.tolist())
            # The table holds the rows of the CDR again.
            cdr_store.forget_shadow(conn, dataset_id)
        cdr_store.filled(self.db_path, dataset_id)

    @contextmanager
    def _holding_cdr_table(self, table_name: str) -> Iterator[None]:
        """Hold the CDR of a table of rows while SQL changes its table (see cdr_store.hold); any other table as it is.
        Where the columnar copy of the CDR is its only store its rows are not in the table: ValueError (they are changed
        in the copy, see cdr_store.change_cdr)."""
        match = re.fullmatch(r'dataset_rows_(\d+)', str(table_name))
        if not match:
            yield
            return
        from src.modules.cdr import cdr_store

        with cdr_store.hold(self, int(match.group(1))) as table_holds_rows:
            if not table_holds_rows:
                raise ValueError(CDR_ROWS_IN_COPY_MESSAGE)
            yield

    def reporting_rows_table_name(self, dataset_kind: str) -> str:
        if dataset_kind not in {'data', 'voice', 'speech'}:
            raise ValueError('A reporting table is only available for CDR Data, Voice or Speech.')
        return f'reporting_rows_{dataset_kind}'

    def _table_columns(self, conn: sqlite3.Connection, table_name: str) -> list[str]:
        return [row['name'] for row in conn.execute(f"PRAGMA table_info({self._quote_identifier(table_name)})").fetchall()]

    @staticmethod
    def _column_identity(column: str) -> str:
        """Match CDR headings regardless of case or harmless separators.

        NetCheck exports use both forms such as ``G_Level_4`` and
        ``G Level 4``.  Reporting templates use the readable form, while the
        shared reporting table must retain the physical source name.
        """
        return column_identity(column)

    REPORTING_CORE_COLUMNS = (
        'source_sheet', *MAIN_CDR_FIELDS, 'Sample_RAT_A',
        'technology_primary', 'L1_Call_Mode_A', 'L2_Call_Mode_A', 'Session_Type',
        'session_type', 'Type_of_Test', 'Test_Name', 'test_name', 'Test_Type', 'test_type', NR_MODE_FIELD,
    )

    def _reporting_nr_mode(self, conn: sqlite3.Connection, dataset_id: int, dataset_kind: str) -> str | None:
        """The NR Mode of a CDR that its combined rows keep in NR_Mode."""
        try:
            row = conn.execute(
                'SELECT d.file_name, p.nr_mode FROM datasets d LEFT JOIN dataset_profiles p ON p.dataset_id = d.id WHERE d.id = ?',
                (int(dataset_id),),
            ).fetchone()
        except sqlite3.OperationalError:
            # Combined tables without the dataset registry beside them have no NR Mode to give.
            return None
        return dataset_nr_mode(dataset_kind, row['nr_mode'], row['file_name']) if row else None

    def _ensure_reporting_nr_mode_column(
        self, conn: sqlite3.Connection, table_name: str, target_columns: list[str],
    ) -> tuple[list[str], str]:
        """The combined table with its NR_Mode column (the NR Mode of the CDR of each row), added when missing."""
        current = next((column for column in target_columns if self._column_identity(column) == self._column_identity(NR_MODE_FIELD)), None)
        if current:
            return target_columns, current
        try:
            conn.execute(f"ALTER TABLE {self._quote_identifier(table_name)} ADD COLUMN {self._quote_identifier(NR_MODE_FIELD)}")
        except sqlite3.OperationalError as exc:
            if 'duplicate column name' not in str(exc).casefold():
                raise
            target_columns = self._table_columns(conn, table_name)
            return target_columns, next(column for column in target_columns if column.casefold() == NR_MODE_FIELD.casefold())
        return [*target_columns, NR_MODE_FIELD], NR_MODE_FIELD

    def set_reporting_nr_mode(self, dataset_id: int, dataset_kind: str) -> bool:
        """The combined rows of a CDR take its NR Mode after it changed; whether any row changed."""
        if dataset_kind not in {'data', 'voice', 'speech'}:
            return False
        table_name = self.reporting_rows_table_name(dataset_kind)
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)).fetchone():
                return False
            column = next((column for column in self._table_columns(conn, table_name)
                           if self._column_identity(column) == self._column_identity(NR_MODE_FIELD)), None)
            if not column:
                return False
            if self._combined_in_copies(dataset_kind):
                from src.modules.cdr import cdr_store

                # Its rows read the NR Mode of the CDR as it is now.
                return int(dataset_id) in cdr_store.mapped_cdrs(conn, dataset_kind)
            nr_mode = self._reporting_nr_mode(conn, dataset_id, dataset_kind)
            changed = conn.execute(
                f"UPDATE {self._quote_identifier(table_name)} SET {self._quote_identifier(column)} = ? "
                f"WHERE dataset_id = ? AND {self._quote_identifier(column)} IS NOT ?",
                (nr_mode, int(dataset_id), nr_mode),
            ).rowcount
            return bool(changed)

    def _ensure_reporting_table(self, conn: sqlite3.Connection, dataset_kind: str) -> tuple[str, list[str]]:
        table_name = self.reporting_rows_table_name(dataset_kind)
        quoted_table = self._quote_identifier(table_name)
        conn.execute(f"CREATE TABLE IF NOT EXISTS {quoted_table} (dataset_id INTEGER NOT NULL, source_row_id INTEGER NOT NULL)")
        columns = self._table_columns(conn, table_name)
        # Discard the short-lived first implementation, which copied every raw
        # column and did not have a stable source-row key for incremental fills.
        if 'source_row_id' not in columns:
            conn.execute(f"DROP TABLE {quoted_table}")
            conn.execute(f"CREATE TABLE {quoted_table} (dataset_id INTEGER NOT NULL, source_row_id INTEGER NOT NULL)")
            columns = self._table_columns(conn, table_name)
        return table_name, columns

    @staticmethod
    def _on_postgresql(conn: Any) -> bool:
        from src.modules.core.portable_db import PortableConnection
        return isinstance(conn, PortableConnection)

    @staticmethod
    def _frame_types(frame: pd.DataFrame) -> dict[str, str]:
        """The type of PostgreSQL of each column of a frame, as SQLite keeps its values: integers, reals or text."""
        types = {}
        for column in frame.columns:
            dtype = frame[column].dtype
            types[str(column)] = ('BIGINT' if pd.api.types.is_integer_dtype(dtype) or pd.api.types.is_bool_dtype(dtype)
                                  else 'DOUBLE PRECISION' if pd.api.types.is_float_dtype(dtype) else 'TEXT')
        return types

    def _source_types(self, conn: Any, table_name: str) -> dict[str, str]:
        return {str(row['name']): str(row['type'] or 'TEXT').upper() for row in conn.execute(
            f"PRAGMA table_info({self._quote_identifier(table_name)})").fetchall()}

    def _widen_reporting_columns(self, conn: Any, table_name: str, types: dict[str, str]) -> None:
        """On PostgreSQL, a combined column whose values the rows of a CDR do not fit (a real in a column of integers, a
        text in a column of numbers) takes a type wide enough for both, as an untyped column of SQLite holds them."""
        if not self._on_postgresql(conn):
            return
        rank = {'BIGINT': 1, 'INTEGER': 1, 'SMALLINT': 1, 'DOUBLE PRECISION': 2, 'REAL': 2, 'NUMERIC': 2}
        current = self._source_types(conn, table_name)
        for column, wanted in types.items():
            have = current.get(column)
            if have is None or column in {'dataset_id', 'source_row_id'}:
                continue
            have_rank, wanted_rank = rank.get(have, 3), rank.get(wanted.upper(), 3)
            if wanted_rank > have_rank:
                target = 'TEXT' if wanted_rank == 3 else 'DOUBLE PRECISION'
                conn.execute(f'ALTER TABLE {self._quote_identifier(table_name)} ALTER COLUMN {self._quote_identifier(column)} '
                             f'TYPE {target} USING {self._quote_identifier(column)}::{target.lower()}')

    def _ensure_reporting_columns(
        self, conn: sqlite3.Connection, table_name: str, source_columns: list[str], requested_columns: list[str],
        types: dict[str, str] | None = None,
    ) -> list[str]:
        """The combined columns of the requested CDR columns (untyped in SQLite, which keeps each value with its type; on
        PostgreSQL with the type of the values of ``types``)."""
        target_columns = self._table_columns(conn, table_name)
        target_lookup = {self._column_identity(column): column for column in target_columns}
        # SQLite itself compares identifiers case-insensitively. Keep that
        # guard in addition to the semantic identity map: a source can retain
        # punctuation that distinguishes two logical aliases while still
        # colliding with a physical column name already created by an earlier
        # dataset.
        target_sql_names = {str(column).casefold() for column in target_columns}
        source_lookup = {self._column_identity(column): column for column in source_columns}
        for requested in requested_columns:
            source = source_lookup.get(self._column_identity(requested))
            source_key = self._column_identity(source) if source else ''
            if (not source or source_key in {'datasetid', 'sourcerowid'}
                    or source_key in target_lookup or str(source).casefold() in target_sql_names):
                continue
            # A reporting projection can be requested by concurrent preview
            # preparations. Refresh the physical schema immediately before
            # adding a column because SQLite treats names case-insensitively.
            # This also covers legacy tables containing an equivalent heading
            # with a different case or separator.
            current_columns = self._table_columns(conn, table_name)
            current_sql_names = {str(column).casefold() for column in current_columns}
            current_lookup = {self._column_identity(column): column for column in current_columns}
            if source_key in current_lookup or str(source).casefold() in current_sql_names:
                target_columns = current_columns
                target_lookup = current_lookup
                target_sql_names = current_sql_names
                continue
            typed = f" {(types or {}).get(source, 'TEXT')}" if self._on_postgresql(conn) else ''
            try:
                conn.execute(f"ALTER TABLE {self._quote_identifier(table_name)} ADD COLUMN {self._quote_identifier(source)}{typed}")
            except sqlite3.OperationalError as exc:
                # Another preview or materialization can add this projection
                # after the schema probe above. SQLite then rejects the same
                # ALTER TABLE; refresh the physical metadata and continue.
                if 'duplicate column name' not in str(exc).casefold():
                    raise
                target_columns = self._table_columns(conn, table_name)
                target_lookup = {self._column_identity(column): column for column in target_columns}
                target_sql_names = {str(column).casefold() for column in target_columns}
            else:
                target_columns.append(source)
                target_lookup[source_key] = source
                target_sql_names.add(str(source).casefold())
        return target_columns

    def replace_reporting_rows(self, dataset_id: int, dataset_kind: str, df: pd.DataFrame) -> None:
        """Replace one CDR's rows in the shared, queryable reporting table.

        Only core reporting fields are stored at ingestion. Template-specific
        columns are materialised on demand from the individual CDR table.
        """
        table_name = self.reporting_rows_table_name(dataset_kind)
        safe_df = self._sqlite_safe_frame(df)
        with self.connection() as conn:
            # A combined-table recreation may run concurrently with dataset
            # ingestion. Hold the writer lock while this operation creates or
            # extends its reporting table, so a DROP TABLE cannot land between
            # the schema probe and a following ALTER or INSERT.
            conn.execute('BEGIN IMMEDIATE')
            table_name, existing = self._ensure_reporting_table(conn, dataset_kind)
            quoted_table = self._quote_identifier(table_name)
            existing = self._ensure_reporting_columns(conn, table_name, safe_df.columns.tolist(), list(self.REPORTING_CORE_COLUMNS),
                                                      self._frame_types(safe_df))
            source_lookup = {self._column_identity(str(column)): str(column) for column in safe_df.columns}
            nr_mode_column = None
            if self._column_identity(NR_MODE_FIELD) not in source_lookup:
                existing, nr_mode_column = self._ensure_reporting_nr_mode_column(conn, table_name, existing)
            if self._combined_in_copies(dataset_kind):
                from src.modules.cdr import cdr_store

                # An emptied combined table holds the rows of the CDR, numbered as its new table numbers them.
                self._create_reporting_row_indexes(conn, table_name, existing)
                cdr_store.ensure_combined_tables(conn)
                cdr_store.map_cdr_rows(conn, dataset_kind, dataset_id, list(range(1, len(safe_df) + 1)))
                return
            conn.execute(f"DELETE FROM {quoted_table} WHERE dataset_id = ?", (dataset_id,))
            payload_columns: dict[str, Any] = {'dataset_id': int(dataset_id), 'source_row_id': range(1, len(safe_df) + 1)}
            for target in existing:
                if target in {'dataset_id', 'source_row_id'}:
                    continue
                source = source_lookup.get(self._column_identity(target))
                payload_columns[target] = safe_df[source] if source else None
            if nr_mode_column:
                payload_columns[nr_mode_column] = self._reporting_nr_mode(conn, dataset_id, dataset_kind)
            payload = pd.DataFrame(payload_columns, index=safe_df.index)
            self._widen_reporting_columns(conn, table_name, self._frame_types(payload))
            payload.to_sql(table_name, conn, if_exists='append', index=False)
            self._create_reporting_row_indexes(conn, table_name, existing)

    def _create_reporting_row_indexes(self, conn: sqlite3.Connection, table_name: str, columns: list[str]) -> None:
        quoted_table = self._quote_identifier(table_name)
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS {self._quote_identifier(self._index_name(table_name, 'dataset_id', 'rows'))} "
            f"ON {quoted_table} (dataset_id)"
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS {self._quote_identifier(self._index_name(table_name, 'dataset_source_row', 'lookup'))} "
            f"ON {quoted_table} (dataset_id, source_row_id)"
        )
        self._create_dataset_row_indexes(conn, table_name, columns)
        event_time_column = self._resolve_dataset_row_column_name(set(columns), 'event_start_time')
        if event_time_column:
            quoted_column = self._quote_identifier(event_time_column)
            quoted_index = self._quote_identifier(self._index_name(table_name, 'dataset_event_time', 'date'))
            # Design cache validation obtains the oldest and newest date
            # for a selected Dataset Universe.  Keeping dataset_id first lets
            # SQLite restrict that MIN/MAX query to the selected CDRs.
            conn.execute(
                f"CREATE INDEX IF NOT EXISTS {quoted_index} "
                f"ON {quoted_table} (dataset_id, date(CAST({quoted_column} AS TEXT)))"
            )

    def drop_reporting_rows(self, dataset_id: int, dataset_kind: str | None = None) -> None:
        from src.modules.cdr import cdr_store

        kinds = [dataset_kind] if dataset_kind in {'data', 'voice', 'speech'} else ['data', 'voice', 'speech']
        with self.connection() as conn:
            for kind in kinds:
                table_name = self.reporting_rows_table_name(kind)
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
                ).fetchone()
                if exists and self._combined_in_copies(kind):
                    # A batch of rows per transaction (see cdr_store.MAPPING_BATCH).
                    cdr_store.unmap_cdr_rows_in_batches(conn, kind, [dataset_id])
                elif exists:
                    conn.execute(f"DELETE FROM {self._quote_identifier(table_name)} WHERE dataset_id = ?", (dataset_id,))

    def list_reporting_row_columns(self, dataset_kind: str) -> list[str]:
        table_name = self.reporting_rows_table_name(dataset_kind)
        with self.connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
            ).fetchone()
            return self._table_columns(conn, table_name) if exists else []

    def ensure_vendor_column(self, dataset_id: int) -> None:
        """Materialize a missing Vendor (the vendor alone) for CDRs and vendor inventories (in the columnar copy of a CDR
        that is its only store, see cdr_store.change_cdr)."""
        from src.modules.cdr import cdr_store

        columns = self.list_dataset_row_columns(dataset_id)
        lookup = {column_identity(column): column for column in columns}
        if 'vendor' in lookup:
            return
        source = next((lookup[key] for key in ('operatorvendor', 'vendorv3', 'opvendor', 'vendoronly') if key in lookup), None)
        if not source:
            return
        operators = [value for group in self.list_operator_mapping_groups()
                     for value in [group.get('canonical'), *(group.get('aliases') or [])] if value]
        operator_names = {str(name).casefold() for name in operators}
        operator_column = lookup.get('operator')
        operator_expression = self._quote_identifier(operator_column) if operator_column else "''"
        table = self._quote_identifier(self.dataset_rows_table_name(dataset_id))

        def vendor_identity(value: Any, operator: Any) -> Any:
            return mapped_vendor_only_value(vendor_filter_value(value, [*operators, operator]), operator or (
                str(value).strip() if str(value).strip().casefold() in operator_names else ''))

        def count_columns(connection: sqlite3.Connection) -> None:
            connection.execute('UPDATE dataset_profiles SET column_count = ?, updated_at = ? WHERE dataset_id = ?',
                               (len(columns) + 1, local_now_iso(), int(dataset_id)))

        def in_copy() -> bool | None:
            if int(dataset_id) not in cdr_store.shadow_ids(self.db_path):
                return None
            kind = str(self.get_dataset(dataset_id)['dataset_kind'] or '').casefold()
            values = cdr_store.cdr_columns(self.db_path, kind, dataset_id, [cdr_store.ROWID, source, *filter(None, [operator_column])])
            operator_values = values[operator_column] if operator_column else [''] * len(values[source])
            vendors = pd.DataFrame({cdr_store.ROWID: values[cdr_store.ROWID],
                                    VENDOR_FIELD: [vendor_identity(value, operator) for value, operator in zip(values[source], operator_values)]})
            if not cdr_store.change_copy_columns(self, dataset_id, vendors):
                return None
            with self.connection() as connection:
                count_columns(connection)
            return True

        def in_table() -> None:
            with self.connection() as connection:
                connection.execute('BEGIN IMMEDIATE')
                current_columns = connection.execute(f'PRAGMA table_info({table})').fetchall()
                if any(column_identity(row['name']) == 'vendor' for row in current_columns):
                    return
                connection.create_function('vendor_filter_identity', 2, vendor_identity)
                connection.execute(f'ALTER TABLE {table} ADD COLUMN "{VENDOR_FIELD}" TEXT')
                connection.execute(f'UPDATE {table} SET "{VENDOR_FIELD}" = vendor_filter_identity({self._quote_identifier(source)}, {operator_expression})')
                count_columns(connection)

        cdr_store.change_cdr(self, dataset_id, in_copy, in_table)

    def profile_row_count(self, row: Any) -> int:
        """The materialized rows of a dataset (a row of list_datasets), counted once per profile of the dataset: they
        change only with it (processed_at and updated_at, normalization and mappings), and a COUNT(*) of millions of
        rows made every Reporting editor, automatic CDR choice and Scoring history check slow."""
        key = (str(self.db_path), int(row['id']), str(row['processed_at'] or ''), str(row['updated_at'] or ''),
               int(row['normalization_version'] or 1), int(row['vendor_mapping_applied'] or 0),
               int(row['region_mapping_applied'] or 0))
        with _PROFILE_ROW_COUNTS_LOCK:
            if key in _PROFILE_ROW_COUNTS:
                return _PROFILE_ROW_COUNTS[key]
        count = self.dataset_row_count(int(row['id']))
        with _PROFILE_ROW_COUNTS_LOCK:
            _PROFILE_ROW_COUNTS[key] = count
        return count

    def dataset_has_rows(self, dataset_id: int) -> bool:
        """Whether the materialized rows of a dataset hold at least one row (without counting millions of them)."""
        table_name = self.dataset_rows_table_name(dataset_id)
        with self.connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
            ).fetchone()
            if not exists:
                return False
            return conn.execute(f"SELECT 1 FROM {self._quote_identifier(table_name)} LIMIT 1").fetchone() is not None

    def dataset_row_count(self, dataset_id: int) -> int:
        table_name = self.dataset_rows_table_name(dataset_id)
        if self._emptied_cdr_table(table_name) is not None:
            from src.modules.cdr import cdr_store

            # The rows of the CDR are in its columnar copy.
            return cdr_store.copied_rows(self.db_path, dataset_id)
        with self.connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
            ).fetchone()
            if not exists:
                return 0
            return int(conn.execute(
                f"SELECT COUNT(*) AS count FROM {self._quote_identifier(table_name)}"
            ).fetchone()['count'] or 0)

    def resolve_reporting_row_column_name(self, dataset_kind: str, requested: str) -> str | None:
        columns = set(self.list_reporting_row_columns(dataset_kind))
        return self._resolve_dataset_row_column_name(columns, requested) if columns else None

    def list_distinct_reporting_row_values(
        self, dataset_kind: str, column: str, limit: int = 200,
    ) -> list[str]:
        table_name = self.reporting_rows_table_name(dataset_kind)
        resolved = self.resolve_reporting_row_column_name(dataset_kind, column)
        if not resolved:
            return []
        quoted_column = self._quote_identifier(resolved)
        with self.connection() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT TRIM(CAST({quoted_column} AS TEXT)) AS value "
                f"FROM {self._quote_identifier(table_name)} "
                f"WHERE {quoted_column} IS NOT NULL AND TRIM(CAST({quoted_column} AS TEXT)) <> '' "
                "ORDER BY LOWER(TRIM(CAST(value AS TEXT))) LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [str(row['value']).strip() for row in rows if str(row['value']).strip()]

    def load_reporting_preview_rows(
        self, dataset_kind: str, columns: list[str], filters: dict[str, Any], row_limit: int,
    ) -> pd.DataFrame:
        table_name = self.reporting_rows_table_name(dataset_kind)
        existing_columns = set(self.list_reporting_row_columns(dataset_kind))
        selected_columns: list[tuple[str, str]] = []
        for column in columns:
            resolved = self._resolve_dataset_row_column_name(existing_columns, column)
            if resolved:
                selected_columns.append((column, resolved))
        if not selected_columns:
            return pd.DataFrame()
        where_clauses: list[str] = []
        params: list[Any] = []
        for key, value in filters.items():
            resolved = self._resolve_dataset_row_column_name(existing_columns, key)
            values = value if isinstance(value, (list, tuple, set)) else [value]
            normalized = [str(item).strip().lower() for item in values if str(item).strip()]
            if not resolved or not normalized:
                continue
            placeholders = ', '.join('?' for _value in normalized)
            where_clauses.append(
                f"LOWER(TRIM(CAST({self._quote_identifier(resolved)} AS TEXT))) IN ({placeholders})"
            )
            params.extend(normalized)
        select_clause = ', '.join(
            f"{self._quote_identifier(actual)} AS {self._quote_identifier(requested)}"
            if actual != requested else self._quote_identifier(actual)
            for requested, actual in selected_columns
        )
        query = f"SELECT {select_clause} FROM {self._quote_identifier(table_name)}"
        if where_clauses:
            query += f" WHERE {' AND '.join(where_clauses)}"
        query += " LIMIT ?"
        params.append(max(1, int(row_limit)))
        with self.connection() as conn:
            return pd.read_sql_query(query, conn, params=params)

    def _load_table_preview_page(
        self, table_name: str, existing_columns: set[str], columns: list[str],
        filters: dict[str, list[str]], page: int, page_size: int,
        filter_column: str | None = None, constants: dict[str, str] | None = None,
    ) -> tuple[pd.DataFrame, int, list[str] | None]:
        selected_columns: list[tuple[str, str]] = []
        # The values every row shows without the table keeping them (the NR Mode of a CDR), by field identity.
        constant_columns: list[tuple[str, str]] = []
        for column in columns:
            resolved = self._resolve_dataset_row_column_name(existing_columns, column)
            if resolved:
                selected_columns.append((column, resolved))
            elif self._column_identity(column) in (constants or {}):
                constant_columns.append((column, constants[self._column_identity(column)]))
        if not selected_columns:
            return pd.DataFrame(), 0, [] if filter_column else None
        constant_filters = {key: values for key, values in filters.items()
                            if not self._resolve_dataset_row_column_name(existing_columns, vendor_filter_column(key))
                            and self._column_identity(key) in (constants or {})}

        mappings = self.list_operator_mappings() if any(vendor_filter_column(key) in {VENDOR_FIELD, OPERATOR_VENDOR_FIELD} for key in filters) else {}
        operators = mappings
        where_clauses: list[str] = []
        params: list[Any] = []
        for key, raw_values in filters.items():
            resolved = self._resolve_dataset_row_column_name(existing_columns, vendor_filter_column(key))
            if not resolved:
                continue
            values = [str(value).strip().lower() for value in vendor_match_values(key, raw_values, operators)]
            if not values:
                where_clauses.append('0 = 1')
                continue
            placeholders = ', '.join('?' for _ in values)
            where_clauses.append(
                f"LOWER(COALESCE(TRIM(CAST({self._quote_identifier(resolved)} AS TEXT)), '')) IN ({placeholders})"
            )
            params.extend(values)

        for key, raw_values in constant_filters.items():
            # A constant keeps every row when it is one of the values chosen, and none otherwise.
            if str(constants[self._column_identity(key)]).strip().lower() not in {str(value).strip().lower() for value in raw_values}:
                where_clauses.append('0 = 1')
        quoted_table = self._quote_identifier(table_name)
        where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ''
        emptied = self._emptied_cdr_table(table_name)
        combined = re.fullmatch(r'reporting_rows_(data|voice|speech)', str(table_name))
        combined = combined.group(1) if combined and self._combined_in_copies(combined.group(1)) else None
        matching: list[int] | None = None
        with self.connection() as conn:
            if combined and not where_sql:
                # An emptied combined table without filters: its rows are those of its row map.
                total = self.reporting_row_count(combined)
            elif combined:
                # An emptied combined table with filters: its filtered columns are given once, for the count and the page.
                matching = [int(row[0]) for row in conn.execute(f"SELECT rowid FROM {quoted_table}{where_sql} ORDER BY rowid", params)]
                total = len(matching)
            else:
                total = int(conn.execute(
                    f"SELECT COUNT(*) AS count FROM {quoted_table}{where_sql}", params,
                ).fetchone()['count'] or 0)
            select_clause = ', '.join(
                f"{self._quote_identifier(actual)} AS {self._quote_identifier(requested)}"
                if actual != requested else self._quote_identifier(actual)
                for requested, actual in selected_columns
            )
            query_params = [*params, max(1, int(page_size)), max(0, int(page)) * max(1, int(page_size))]
            if combined:
                from src.modules.cdr import cdr_store

                # An emptied combined table: its filtered columns (or its row map) choose the rows of the page, given
                # alone to the query.
                first = query_params[-1]
                rowids = matching[first:first + query_params[-2]] if matching is not None else [int(row[0]) for row in conn.execute(
                    f'SELECT row_id FROM {cdr_store.COMBINED_ROWS_TABLE} WHERE kind = ? ORDER BY row_id LIMIT ? OFFSET ?',
                    (combined, *query_params[-2:])).fetchall()]
                with cdr_store.combined_rows(rowids):
                    frame = pd.read_sql_query(
                        f"SELECT {select_clause} FROM {quoted_table}{where_sql} AND rowid IN ({', '.join('?' for _ in rowids) or 'NULL'}) "
                        f"ORDER BY rowid LIMIT ? OFFSET 0" if where_sql else
                        f"SELECT {select_clause} FROM {quoted_table} WHERE rowid IN ({', '.join('?' for _ in rowids) or 'NULL'}) "
                        f"ORDER BY rowid LIMIT ? OFFSET 0",
                        conn, params=[*params, *rowids, max(1, int(page_size))])
            elif emptied is not None:
                from src.modules.cdr import cdr_store

                # The rows of a CDR in its columnar copy: its filtered columns choose the rows of the page, read from
                # the copy as SQLite gives them.
                rowids = [int(row[0]) for row in conn.execute(
                    f"SELECT rowid FROM {quoted_table}{where_sql} ORDER BY rowid LIMIT ? OFFSET ?", query_params).fetchall()]
                kind = str(conn.execute('SELECT dataset_kind FROM dataset_profiles WHERE dataset_id = ?',
                                        (emptied,)).fetchone()[0]).casefold()
                read = cdr_store.read_cdr(self.db_path, kind, emptied, list(dict.fromkeys(actual for _requested, actual in selected_columns)),
                                          rowids=rowids)
                frame = pd.DataFrame({requested: read[actual] for requested, actual in selected_columns},
                                     columns=[requested for requested, _actual in selected_columns])
            else:
                frame = pd.read_sql_query(
                    f"SELECT {select_clause} FROM {quoted_table}{where_sql} ORDER BY rowid LIMIT ? OFFSET ?",
                    conn,
                    params=query_params,
                )
            filter_values: list[str] | None = None
            resolved_filter_column = (
                self._resolve_dataset_row_column_name(existing_columns, vendor_filter_column(filter_column))
                if filter_column else None
            )
            if filter_column and not resolved_filter_column and self._column_identity(filter_column) in (constants or {}):
                filter_values = [str(constants[self._column_identity(filter_column)])]
            elif resolved_filter_column:
                quoted_column = self._quote_identifier(resolved_filter_column)
                facet_clauses: list[str] = []
                facet_params: list[Any] = []
                for key, raw_values in filters.items():
                    resolved = self._resolve_dataset_row_column_name(existing_columns, vendor_filter_column(key))
                    if not resolved or resolved == resolved_filter_column:
                        continue
                    values = [str(value).strip().lower() for value in vendor_match_values(key, raw_values, operators)]
                    if not values:
                        facet_clauses.append('0 = 1')
                        continue
                    placeholders = ', '.join('?' for _ in values)
                    facet_clauses.append(
                        f"LOWER(COALESCE(TRIM(CAST({self._quote_identifier(resolved)} AS TEXT)), '')) "
                        f"IN ({placeholders})"
                    )
                    facet_params.extend(values)
                facet_where = f" WHERE {' AND '.join(facet_clauses)}" if facet_clauses else ''
                from src.modules.cdr import cdr_store

                # Each distinct row of an emptied combined table once (see cdr_store.distinct_rows).
                with cdr_store.distinct_rows() if combined else nullcontext():
                    rows = conn.execute(
                        f"SELECT DISTINCT COALESCE(TRIM(CAST({quoted_column} AS TEXT)), '') AS value "
                        f"FROM {quoted_table}{facet_where} ORDER BY value COLLATE NOCASE",
                        facet_params,
                    ).fetchall()
                filter_values = [str(row['value'] or '') for row in rows]
            elif filter_column:
                filter_values = []
        if constant_columns:
            frame = frame.copy()
            for column, value in constant_columns:
                frame[column] = value
            frame = frame[[column for column in columns if column in frame.columns]]
        return frame, total, filter_values

    def load_dataset_preview_page(
        self, dataset_id: int, columns: list[str], filters: dict[str, list[str]],
        page: int, page_size: int, filter_column: str | None = None,
    ) -> tuple[pd.DataFrame, int, list[str] | None]:
        if any(vendor_filter_column(field) == VENDOR_FIELD for field in [*filters, filter_column or '']):
            self.ensure_vendor_column(dataset_id)
        return self._load_table_preview_page(
            self.dataset_rows_table_name(dataset_id), set(self.list_dataset_row_columns(dataset_id)),
            columns, filters, page, page_size, filter_column, self.dataset_preview_constants(dataset_id),
        )

    def load_reporting_preview_page(
        self, dataset_kind: str, columns: list[str], filters: dict[str, list[str]],
        page: int, page_size: int, filter_column: str | None = None,
    ) -> tuple[pd.DataFrame, int, list[str] | None]:
        return self._load_table_preview_page(
            self.reporting_rows_table_name(dataset_kind), set(self.list_reporting_row_columns(dataset_kind)),
            columns, filters, page, page_size, filter_column,
        )

    def _stream_table_preview_csv(
        self, table_name: str, existing_columns: set[str], columns: list[str],
        filters: dict[str, list[str]], constants: dict[str, str] | None = None,
    ) -> Iterator[str]:
        """Stream all preview rows as CSV without materializing the dataset in memory."""
        selected_columns = [
            (column, self._resolve_dataset_row_column_name(existing_columns, column))
            for column in columns
        ]
        where_clauses: list[str] = []
        params: list[Any] = []
        constants = constants or {}
        for key, raw_values in filters.items():
            resolved = self._resolve_dataset_row_column_name(existing_columns, key)
            if not resolved:
                # A constant (the NR Mode of a CDR) keeps every row when it is one of the values chosen, none otherwise.
                if self._column_identity(key) in constants and str(constants[self._column_identity(key)]).strip().lower() not in {
                        str(value).strip().lower() for value in raw_values}:
                    where_clauses.append('0 = 1')
                continue
            values = [str(value).strip().lower() for value in raw_values]
            if not values:
                where_clauses.append('0 = 1')
                continue
            placeholders = ', '.join('?' for _ in values)
            where_clauses.append(
                f"LOWER(COALESCE(TRIM(CAST({self._quote_identifier(resolved)} AS TEXT)), '')) IN ({placeholders})"
            )
            params.extend(values)

        def constant(requested: str) -> str:
            value = str(constants.get(self._column_identity(requested), '')).replace("'", "''")
            return f"'{value}' AS {self._quote_identifier(requested)}"
        select_clause = ', '.join(
            f"{self._quote_identifier(actual)} AS {self._quote_identifier(requested)}"
            if actual else constant(requested)
            for requested, actual in selected_columns
        )
        where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ''
        output = io.StringIO(newline='')
        writer = csv.writer(output)
        writer.writerow(columns)
        yield output.getvalue()
        output.seek(0)
        output.truncate(0)
        with self.connection() as conn:
            cursor = conn.execute(
                f"SELECT {select_clause} FROM {self._quote_identifier(table_name)}{where_sql} ORDER BY rowid",
                params,
            )
            while rows := cursor.fetchmany(1000):
                writer.writerows(tuple('' if value is None else value for value in row) for row in rows)
                yield output.getvalue()
                output.seek(0)
                output.truncate(0)

    def stream_dataset_preview_csv(
        self, dataset_id: int, columns: list[str], filters: dict[str, list[str]],
    ) -> Iterator[str]:
        return self._stream_table_preview_csv(
            self.dataset_rows_table_name(dataset_id), set(self.list_dataset_row_columns(dataset_id)), columns, filters,
            self.dataset_preview_constants(dataset_id),
        )

    def dataset_preview_constants(self, dataset_id: int) -> dict[str, str]:
        """The values every row of a CDR shows without keeping them, by field identity: its NR Mode (NR_Mode)."""
        with self.connection() as conn:
            row = conn.execute('SELECT dataset_kind FROM dataset_profiles WHERE dataset_id = ?', (int(dataset_id),)).fetchone()
            mode = self._reporting_nr_mode(conn, int(dataset_id), str(row['dataset_kind'] or '') if row else '')
        return {self._column_identity(NR_MODE_FIELD): mode} if mode else {}

    def stream_reporting_preview_csv(
        self, dataset_kind: str, columns: list[str], filters: dict[str, list[str]],
    ) -> Iterator[str]:
        return self._stream_table_preview_csv(
            self.reporting_rows_table_name(dataset_kind), set(self.list_reporting_row_columns(dataset_kind)), columns, filters,
        )

    def reporting_rows_exist_for_dataset(self, dataset_id: int, dataset_kind: str) -> bool:
        table_name = self.reporting_rows_table_name(dataset_kind)
        with self.connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
            ).fetchone()
            if not exists:
                return False
            return conn.execute(
                f"SELECT 1 FROM {self._quote_identifier(table_name)} WHERE dataset_id = ? LIMIT 1", (dataset_id,)
            ).fetchone() is not None

    def reporting_row_count(self, dataset_kind: str, dataset_id: int | None = None) -> int:
        table_name = self.reporting_rows_table_name(dataset_kind)
        with self.connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
            ).fetchone()
            if not exists:
                return 0
            if self._combined_in_copies(dataset_kind):
                from src.modules.cdr import cdr_store

                # An emptied combined table: its rows are those of its row map.
                return int(conn.execute(
                    f'SELECT COUNT(*) FROM {cdr_store.COMBINED_ROWS_TABLE} WHERE kind = ?'
                    + (' AND dataset_id = ?' if dataset_id is not None else ''),
                    (dataset_kind, *([int(dataset_id)] if dataset_id is not None else ()))).fetchone()[0] or 0)
            if dataset_id is None:
                row = conn.execute(
                    f"SELECT COUNT(*) AS count FROM {self._quote_identifier(table_name)}"
                ).fetchone()
            else:
                row = conn.execute(
                    f"SELECT COUNT(*) AS count FROM {self._quote_identifier(table_name)} WHERE dataset_id = ?",
                    (int(dataset_id),),
                ).fetchone()
            return int(row['count'] or 0)

    def copy_dataset_rows_to_reporting(
        self, dataset_id: int, dataset_kind: str, columns: list[str] | None = None,
    ) -> Literal['rows', 'columns', False]:
        """Backfill a shared table entirely inside SQLite, without pandas RAM use.

        Returns ``'rows'`` when the dataset's rows were (re)inserted,
        ``'columns'`` when only newly requested or empty columns were filled on
        existing rows, and ``False`` when nothing changed.
        """
        source_table = self.dataset_rows_table_name(dataset_id)
        target_table = self.reporting_rows_table_name(dataset_kind)
        if self._combined_in_copies(dataset_kind):
            return self._map_dataset_rows_to_reporting(dataset_id, dataset_kind, columns)
        with self.connection() as conn:
            # See replace_reporting_rows: the complete schema-and-copy step
            # must be atomic relative to a background combined-table rebuild.
            conn.execute('BEGIN IMMEDIATE')
            source_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (source_table,)
            ).fetchone()
            if not source_exists:
                return False
            target_table, target_columns = self._ensure_reporting_table(conn, dataset_kind)
            quoted_target = self._quote_identifier(target_table)
            source_columns = self._table_columns(conn, source_table)
            desired = list(dict.fromkeys([*self.REPORTING_CORE_COLUMNS, *(columns or [])]))
            previous_columns = {self._column_identity(column) for column in target_columns}
            source_lookup = {self._column_identity(column): column for column in source_columns}
            source_types = self._source_types(conn, source_table) if self._on_postgresql(conn) else None
            target_columns = self._ensure_reporting_columns(conn, target_table, source_columns, desired, source_types)
            if source_types:
                identities = {self._column_identity(column): column for column in source_types}
                self._widen_reporting_columns(conn, target_table, {
                    column: source_types[identities[self._column_identity(column)]] for column in target_columns
                    if self._column_identity(column) in identities})
            # Every row keeps the NR Mode of its CDR (unless the CDR has an NR Mode column of its own).
            nr_mode_column = None
            nr_mode = None
            if self._column_identity(NR_MODE_FIELD) not in source_lookup:
                target_columns, nr_mode_column = self._ensure_reporting_nr_mode_column(conn, target_table, target_columns)
                nr_mode = self._reporting_nr_mode(conn, dataset_id, dataset_kind)
            # Schema changes need the writer reservation above, but the
            # following presence checks can scan hundreds of thousands of
            # rows. Release the writer before those read-only scans so other
            # background jobs can record progress and interactive writes do
            # not queue behind the complete validation pass.
            conn.commit()
            existing_rows = conn.execute(
                f"SELECT 1 FROM {quoted_target} WHERE dataset_id = ? LIMIT 1", (dataset_id,)
            ).fetchone()
            # A column can already exist in the shared table because another
            # dataset introduced it, while this dataset's older cached rows
            # still contain only NULL for that column. Validate every field
            # requested by the chart, not just derived dimensions.
            target_lookup = {self._column_identity(column): column for column in target_columns}
            columns_to_refresh: list[tuple[str, str]] = []
            if existing_rows:
                existing_pairs: list[tuple[str, str]] = []
                for requested in desired:
                    identity = self._column_identity(requested)
                    if identity not in source_lookup or identity not in target_lookup:
                        continue
                    source = source_lookup[identity]
                    target = target_lookup[identity]
                    if identity not in previous_columns:
                        columns_to_refresh.append((target, source))
                        continue
                    existing_pairs.append((target, source))
                # Checking each requested field separately made an all-NULL
                # field scan the same large CDR once per column. Inspect every
                # existing field in one pass through the selected dataset and,
                # only when needed, one pass through its source table.
                if existing_pairs:
                    # EXISTS stops at the first non-NULL value, so populated
                    # fields cost one indexed lookup instead of a full scan.
                    target_presence = conn.execute(
                        f"SELECT {', '.join(f'EXISTS(SELECT 1 FROM {quoted_target} WHERE dataset_id = ? AND {self._quote_identifier(target)} IS NOT NULL) AS present_{index}' for index, (target, _source) in enumerate(existing_pairs))}",
                        (dataset_id,) * len(existing_pairs),
                    ).fetchone()
                    missing_pairs = [
                        pair for index, pair in enumerate(existing_pairs)
                        if not int(target_presence[f'present_{index}'] or 0)
                    ]
                    if missing_pairs:
                        source_presence = conn.execute(
                            f"SELECT {', '.join(f'EXISTS(SELECT 1 FROM {self._quote_identifier(source_table)} WHERE {self._quote_identifier(source)} IS NOT NULL) AS present_{index}' for index, (_target, source) in enumerate(missing_pairs))}"
                        ).fetchone()
                        columns_to_refresh.extend(
                            pair for index, pair in enumerate(missing_pairs)
                            if int(source_presence[f'present_{index}'] or 0)
                        )
                # The rows of a CDR share its NR Mode: one row tells whether they have it.
                refresh_nr_mode = False
                if nr_mode_column:
                    current_mode = conn.execute(
                        f"SELECT {self._quote_identifier(nr_mode_column)} AS mode FROM {quoted_target} WHERE dataset_id = ? LIMIT 1",
                        (dataset_id,),
                    ).fetchone()
                    refresh_nr_mode = current_mode is not None and current_mode['mode'] != nr_mode
                if not columns_to_refresh and not refresh_nr_mode:
                    return False
                # Adding a template field used to delete and recreate every
                # shared CDR row, including columns that were already ready.
                # Fill only the newly required or incomplete columns by their
                # stable source-row id, keeping large design preparations
                # proportional to the added data rather than table width.
                conn.execute('BEGIN IMMEDIATE')
                for target, source in dict.fromkeys(columns_to_refresh):
                    conn.execute(
                        f"UPDATE {quoted_target} SET {self._quote_identifier(target)} = "
                        f"(SELECT {self._quote_identifier(source)} FROM {self._quote_identifier(source_table)} "
                        f"WHERE {self._quote_identifier(source_table)}.rowid = {quoted_target}.source_row_id) "
                        "WHERE dataset_id = ?",
                        (dataset_id,),
                    )
                if refresh_nr_mode:
                    conn.execute(
                        f"UPDATE {quoted_target} SET {self._quote_identifier(nr_mode_column)} = ? WHERE dataset_id = ?",
                        (nr_mode, dataset_id),
                    )
                self._create_reporting_row_indexes(conn, target_table, target_columns)
                return 'columns'
            conn.execute('BEGIN IMMEDIATE')
            conn.execute(f"DELETE FROM {quoted_target} WHERE dataset_id = ?", (dataset_id,))
            insert_columns = ['dataset_id', 'source_row_id', *(column for column in target_columns if column not in {'dataset_id', 'source_row_id'})]
            select_columns = ['?', 'rowid']
            parameters: list[Any] = [dataset_id]
            for target in insert_columns[1:]:
                if target == 'source_row_id':
                    continue
                if target == nr_mode_column:
                    select_columns.append('?')
                    parameters.append(nr_mode)
                    continue
                source = source_lookup.get(self._column_identity(target))
                select_columns.append(self._quote_identifier(source) if source else 'NULL')
            conn.execute(
                f"INSERT INTO {quoted_target} ({', '.join(self._quote_identifier(column) for column in insert_columns)}) "
                f"SELECT {', '.join(select_columns)} FROM {self._quote_identifier(source_table)}",
                parameters,
            )
            self._create_reporting_row_indexes(conn, target_table, target_columns)
            return 'rows'

    def _combined_in_copies(self, dataset_kind: str) -> bool:
        """Whether the combined table of a CDR type is empty, the columnar copies of its CDRs holding its rows."""
        from src.modules.cdr import cdr_store

        return str(dataset_kind) in cdr_store.combined_shadow_kinds(self.db_path)

    def _map_dataset_rows_to_reporting(self, dataset_id: int, dataset_kind: str, columns: list[str] | None) -> Literal['rows', 'columns', False]:
        """copy_dataset_rows_to_reporting for an emptied combined table: its columns are added as always, and the rows of
        the CDR are put in it once (their values are those of the CDR, see cdr_store.provide_combined_rows)."""
        from src.modules.cdr import cdr_store

        source_table = self.dataset_rows_table_name(dataset_id)
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (source_table,)).fetchone():
                return False
            target_table, target_columns = self._ensure_reporting_table(conn, dataset_kind)
            before = set(target_columns)
            source_columns = self._table_columns(conn, source_table)
            desired = list(dict.fromkeys([*self.REPORTING_CORE_COLUMNS, *(columns or [])]))
            target_columns = self._ensure_reporting_columns(conn, target_table, source_columns, desired,
                                                            self._source_types(conn, source_table) if self._on_postgresql(conn) else None)
            if self._column_identity(NR_MODE_FIELD) not in {self._column_identity(column) for column in source_columns}:
                target_columns, _nr_mode_column = self._ensure_reporting_nr_mode_column(conn, target_table, target_columns)
            self._create_reporting_row_indexes(conn, target_table, target_columns)
            cdr_store.ensure_combined_tables(conn)
            if int(dataset_id) in cdr_store.mapped_cdrs(conn, dataset_kind):
                return 'columns' if set(target_columns) != before else False
            rowids = cdr_store.cdr_rowids(conn, dataset_kind, dataset_id)
            # The columns are committed first; the rows follow a batch per transaction, so the other writers of the
            # workspace never wait for the whole CDR (see cdr_store.MAPPING_BATCH).
            conn.commit()
            cdr_store.map_cdr_rows_in_batches(conn, dataset_kind, dataset_id, rowids)
            return 'rows'

    def reporting_dataset_ids(self, dataset_kind: str) -> set[int]:
        """The CDRs whose rows the combined table of a CDR type holds."""
        from src.modules.cdr import cdr_store

        table_name = self.reporting_rows_table_name(dataset_kind)
        with self.connection() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)).fetchone():
                return set()
            if self._combined_in_copies(dataset_kind):
                return cdr_store.mapped_cdrs(conn, dataset_kind)
            return {int(row[0]) for row in conn.execute(f'SELECT DISTINCT dataset_id FROM {self._quote_identifier(table_name)}')}

    def load_reporting_rows(self, dataset_kind: str, dataset_ids: list[int], columns: list[str], *,
                            in_scope_only: bool = False) -> pd.DataFrame:
        """The rows of some CDRs of one type from their combined table; with ``in_scope_only`` without those of the
        operators out of scope in the NR Mode of each CDR."""
        if not dataset_ids:
            return pd.DataFrame()
        table_name = self.reporting_rows_table_name(dataset_kind)
        existing_columns = set(self.list_reporting_row_columns(dataset_kind))
        selected_columns: list[tuple[str, str]] = []
        for column in columns:
            resolved = self._resolve_dataset_row_column_name(existing_columns, column)
            if resolved:
                selected_columns.append((column, resolved))
        if not selected_columns:
            return pd.DataFrame()
        placeholders = ', '.join('?' for _ in dataset_ids)
        select_clause = ', '.join(
            f"{self._quote_identifier(actual)} AS {self._quote_identifier(requested)}"
            if actual != requested else self._quote_identifier(actual)
            for requested, actual in selected_columns
        )
        query = f"SELECT {select_clause} FROM {self._quote_identifier(table_name)} WHERE dataset_id IN ({placeholders})"
        params: list[Any] = [int(dataset_id) for dataset_id in dataset_ids]
        resolved_operator = self._resolve_dataset_row_column_name(existing_columns, 'Operator') if in_scope_only else None
        if resolved_operator:
            clause, clause_params = self.out_of_scope_condition(dataset_ids, self._quote_identifier(resolved_operator), 'dataset_id')
            if clause_params:
                query += f' AND {clause}'
                params += clause_params
        from src.modules.cdr import cdr_store

        # The query reads the rows of these CDRs only (an emptied combined table is given them alone).
        with cdr_store.combined_scope(dataset_ids), self.connection() as conn:
            return pd.read_sql_query(query, conn, params=params)

    def load_filtered_reporting_rows(
        self, dataset_kind: str, columns: list[str], where_sql: str, parameters: list[Any],
    ) -> pd.DataFrame:
        """Load a SQL-filtered projection from one combined CDR table."""
        table_name = self.reporting_rows_table_name(dataset_kind)
        existing_columns = set(self.list_reporting_row_columns(dataset_kind))
        selected_columns: list[tuple[str, str]] = []
        for column in columns:
            resolved = self._resolve_dataset_row_column_name(existing_columns, column)
            if resolved and all(actual != resolved for _requested, actual in selected_columns):
                selected_columns.append((column, resolved))
        if not selected_columns:
            return pd.DataFrame()
        select_clause = ', '.join(
            f"{self._quote_identifier(actual)} AS {self._quote_identifier(requested)}"
            if actual != requested else self._quote_identifier(actual)
            for requested, actual in selected_columns
        )
        query = f"SELECT {select_clause} FROM {self._quote_identifier(table_name)} WHERE {where_sql}"
        with self.connection() as conn:
            return pd.read_sql_query(query, conn, params=parameters)

    def _create_dataset_row_indexes(self, conn: sqlite3.Connection, table_name: str, columns: list[str]) -> None:
        indexed_dimensions = [
            'market', 'period', 'operator', 'operator_vendor', 'vendor', 'test_name', 'region', 'city',
            'g_level_2', 'g_level_4', 'campaign', 'rat', 'rat_a', 'sample_rat_a',
            'session_type', 'direction', 'technology_primary', 'source_sheet',
            'call_status', 'status',
        ]
        for requested_name in indexed_dimensions:
            actual_name = self._resolve_dataset_row_column_name(set(columns), requested_name)
            if not actual_name:
                continue
            quoted_table = self._quote_identifier(table_name)
            quoted_column = self._quote_identifier(actual_name)
            quoted_index = self._quote_identifier(self._index_name(table_name, requested_name, 'norm'))
            conn.execute(
                f"""
                CREATE INDEX IF NOT EXISTS {quoted_index}
                ON {quoted_table} (LOWER(TRIM(CAST({quoted_column} AS TEXT))))
                """
            )

        event_time_column = self._resolve_dataset_row_column_name(set(columns), 'event_start_time')
        if event_time_column:
            quoted_table = self._quote_identifier(table_name)
            quoted_column = self._quote_identifier(event_time_column)
            quoted_index = self._quote_identifier(self._index_name(table_name, 'event_start_time', 'date'))
            conn.execute(
                f"""
                CREATE INDEX IF NOT EXISTS {quoted_index}
                ON {quoted_table} (date(CAST({quoted_column} AS TEXT)))
                """
            )

    def ensure_dataset_row_indexes(self, dataset_id: int) -> None:
        table_name = self.dataset_rows_table_name(dataset_id)
        columns = self.list_dataset_row_columns(dataset_id)
        if not columns:
            return
        with self.connection() as conn:
            self._create_dataset_row_indexes(conn, table_name, columns)

    def drop_dataset_rows(self, dataset_id: int) -> None:
        from src.modules.cdr import cdr_store

        table_name = self.dataset_rows_table_name(dataset_id)
        with self.connection() as conn:
            conn.execute(f"DROP TABLE IF EXISTS {self._quote_identifier(table_name)}")
            cdr_store.forget_shadow(conn, dataset_id)
        cdr_store.filled(self.db_path, dataset_id)

    def dataset_rows_table_exists(self, dataset_id: int) -> bool:
        table_name = self.dataset_rows_table_name(dataset_id)
        with self.connection() as conn:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
        return row is not None

    def list_dataset_row_columns(self, dataset_id: int) -> list[str]:
        table_name = self.dataset_rows_table_name(dataset_id)
        with self.connection() as conn:
            rows = conn.execute(f"PRAGMA table_info({self._quote_identifier(table_name)})").fetchall()
        return [row['name'] for row in rows]

    def _resolve_dataset_row_column_name(self, existing_columns: set[str], requested: str) -> str | None:
        if requested in existing_columns:
            return requested

        lowered = str(requested).strip().lower()
        requested_identity = self._column_identity(requested)
        case_matches = [column for column in existing_columns if str(column).strip().lower() == lowered]
        if case_matches:
            exact_lowercase = next((column for column in case_matches if column == lowered), None)
            return exact_lowercase or sorted(case_matches)[0]
        normalized_matches = [
            column for column in existing_columns
            if self._column_identity(column) == requested_identity
        ]
        if normalized_matches:
            return sorted(normalized_matches)[0]
        return None

    def resolve_dataset_row_column_name(self, dataset_id: int, requested: str) -> str | None:
        existing_columns = set(self.list_dataset_row_columns(dataset_id))
        if not existing_columns:
            return None
        return self._resolve_dataset_row_column_name(existing_columns, requested)

    def list_distinct_dataset_row_values(self, dataset_id: int, column: str, limit: int | None = 200) -> list[str]:
        table_name = self.dataset_rows_table_name(dataset_id)
        existing_columns = set(self.list_dataset_row_columns(dataset_id))
        resolved = self._resolve_dataset_row_column_name(existing_columns, column)
        if not resolved:
            return []
        quoted_table = self._quote_identifier(table_name)
        quoted_column = self._quote_identifier(resolved)
        query = f"""
            SELECT DISTINCT TRIM(CAST({quoted_column} AS TEXT)) AS value
            FROM {quoted_table}
            WHERE {quoted_column} IS NOT NULL AND TRIM(CAST({quoted_column} AS TEXT)) <> ''
            ORDER BY LOWER(TRIM(CAST({quoted_column} AS TEXT)))
        """
        params: tuple[int, ...] = ()
        if limit is not None:
            query += ' LIMIT ?'
            params = (int(limit),)
        if self._emptied_cdr_table(table_name) is not None:
            return self._distinct_copy_values(int(dataset_id), resolved, query.replace(quoted_table, '"distinct_values"', 1), params)
        with self.connection() as conn:
            rows = conn.execute(query, params).fetchall()
        return [str(row['value']).strip() for row in rows if str(row['value']).strip()]

    def _distinct_copy_values(self, dataset_id: int, column: str, query: str, params: tuple[int, ...]) -> list[str]:
        """``query`` (the SQL of list_distinct_dataset_row_values) on a CDR whose rows are in its columnar copy only: it runs
        on each distinct value of the column once, kept with its type, instead of on a copy of every row, so SQLite gives
        the same text, order and limit."""
        from src.modules.cdr import cdr_store

        with self.connection() as conn:
            kind = str(conn.execute('SELECT dataset_kind FROM dataset_profiles WHERE dataset_id = ?', (dataset_id,)).fetchone()[0]).casefold()
        values = cdr_store.cdr_columns(self.db_path, kind, dataset_id, [column])[column]
        # Each value once, in the order of its first row (1 and 1.0 stay apart: SQLite writes them differently).
        distinct = [value for _type, value in dict.fromkeys(zip(map(type, values), values)) if value is not None]
        distinct = [value.item() if hasattr(value, 'item') and not isinstance(value, (str, bytes)) else value for value in distinct]
        with closing(sqlite3.connect(':memory:')) as memory:
            # A column without a declared type keeps each value as it is (no affinity converts it).
            memory.execute(f'CREATE TABLE "distinct_values" ({self._quote_identifier(column)})')
            memory.executemany('INSERT INTO "distinct_values" VALUES (?)', [(value,) for value in distinct])
            rows = memory.execute(query, params).fetchall()
        return [str(row[0]).strip() for row in rows if str(row[0]).strip()]

    def refresh_dataset_row_normalized_dimensions(self, dataset_id: int) -> bool:
        table_name = self.dataset_rows_table_name(dataset_id)
        existing_columns = set(self.list_dataset_row_columns(dataset_id))
        normalised_sources = {
            'operator': ['Operator_A', 'Operator', 'Home_Operator_A', 'Home_Operator'],
            'session_type': ['Session_Type_A', 'Session_Type', 'Type_of_Test'],
            'test_name': ['Test_Name', 'Session_Type_A', 'Session_Type', 'Type_of_Test'],
            'direction': ['Direction_A', 'Direction', 'Call_Direction'],
            'status': ['Call_Status_A', 'Call_Status', 'Test_Result', 'Test_Status'],
            'technology_primary': ['RAT_A', 'RAT', 'L2_call_Mode_A', 'Playing_Technology'],
        }
        quoted_table = self._quote_identifier(table_name)
        updates: list[tuple[str, list[str]]] = []
        for target, candidates in normalised_sources.items():
            target_column = self._resolve_dataset_row_column_name(existing_columns, target)
            if not target_column:
                continue
            sources: list[str] = []
            for candidate in candidates:
                source = self._resolve_dataset_row_column_name(existing_columns, candidate)
                if source and source != target_column and source not in sources:
                    sources.append(source)
            if sources:
                updates.append((target_column, sources))

        if not updates:
            return False

        with self._holding_cdr_table(table_name), self.connection() as conn:
            for target_column, sources in updates:
                coalesce_expression = ', '.join(
                    f"NULLIF(TRIM(CAST({self._quote_identifier(column)} AS TEXT)), '')"
                    for column in sources
                )
                quoted_target = self._quote_identifier(target_column)
                conn.execute(
                    f"""
                    UPDATE {quoted_table}
                    SET {quoted_target} = COALESCE(
                        NULLIF(TRIM(CAST({quoted_target} AS TEXT)), ''),
                        {coalesce_expression}
                    )
                    """
                )
        return True

    def refresh_dataset_row_technology_primary(self, dataset_id: int) -> bool:
        """Backward-compatible alias for callers before dimension backfill v5."""
        return self.refresh_dataset_row_normalized_dimensions(dataset_id)

    def _values_condition(self, column: str, values: list[str]) -> tuple[str, list[str]]:
        """The SQL condition that a column holds one of some lower-case values, among which patterns (VF*, -Lebara; see
        value_patterns)."""
        from src.modules.cdr.value_patterns import sql_condition

        return sql_condition(f"LOWER(TRIM(CAST({self._quote_identifier(column)} AS TEXT)))", values)

    def load_dataset_rows(self, dataset_id: int, columns: list[str], filters: dict[str, Any], *,
                          excluded_call_lists: Iterable[int] = (), in_scope_only: bool = False,
                          after_day: str | None = None) -> pd.DataFrame:
        """The rows of a dataset with the filters, without the calls of the Scoring Excluded Calls lists given and, with
        ``in_scope_only`` (an analysis, never a rewrite of the rows), without those of the operators out of scope in its
        NR Mode (see ``operator_roles.out_of_scope_sql``); with ``after_day``, only the tests that start after that day
        (a Daily CDR read with the Weekly CDR before it, see cdr_stage.row_windows)."""
        plan = self.dataset_rows_plan(dataset_id, columns, filters, excluded_call_lists=excluded_call_lists,
                                      in_scope_only=in_scope_only, after_day=after_day)
        if plan is None:
            return pd.DataFrame()
        selected_columns, where_clauses, params, filter_columns = plan
        table_name = self.dataset_rows_table_name(dataset_id)

        # A CDR whose columnar copy holds its rows as they are now is read from it (the same rows, in the same order).
        from src.modules.cdr import cdr_store
        if kind := cdr_store.fresh_kind(self.db_path, dataset_id):
            frame = cdr_store.query_cdr(self.db_path, kind, dataset_id, selected_columns, ' AND '.join(where_clauses),
                                        params, filter_columns)
            if frame is not None:
                return frame

        select_clause = ', '.join(
            f"{self._quote_identifier(actual_column)} AS {self._quote_identifier(requested_column)}"
            if actual_column != requested_column else self._quote_identifier(actual_column)
            for requested_column, actual_column in selected_columns
        )
        query = f"SELECT {select_clause} FROM {self._quote_identifier(table_name)}"
        if where_clauses:
            query += " WHERE " + " AND ".join(where_clauses)

        with self.connection() as conn:
            return pd.read_sql_query(query, conn, params=params)

    def dataset_rows_plan(self, dataset_id: int, columns: list[str], filters: dict[str, Any], *,
                          excluded_call_lists: Iterable[int] = (), in_scope_only: bool = False, after_day: str | None = None,
                          ) -> tuple[list[tuple[str, str]], list[str], list[Any], list[str]] | None:
        """What load_dataset_rows reads: the columns (requested, resolved), the WHERE clauses and their parameters, and
        the columns the WHERE reads; None when the dataset has none of the columns."""
        existing_columns = set(self.list_dataset_row_columns(dataset_id))
        selected_columns: list[tuple[str, str]] = []
        for column in columns:
            resolved = self._resolve_dataset_row_column_name(existing_columns, column)
            if resolved:
                selected_columns.append((column, resolved))
        if not selected_columns:
            return None

        where_clauses: list[str] = []
        params: list[Any] = []
        # The columns the WHERE reads, for a read of the columnar copy of the CDR.
        filter_columns: list[str] = []
        for key, value in filters.items():
            if str(key).startswith(COMBINED_FILTER_PREFIX):
                # Values of several columns joined (Test Type › Test Name): a value of the first column alone when the
                # others are empty.
                names = [self._resolve_dataset_row_column_name(existing_columns, name)
                         for name in str(key)[len(COMBINED_FILTER_PREFIX):].split('|')]
                values = value if isinstance(value, (list, tuple, set)) else [value]
                normalized_values = [str(item).strip().lower() for item in values if str(item).strip()]
                if not names or names[0] is None or not normalized_values:
                    continue
                parts = [f"LOWER(TRIM(COALESCE(CAST({self._quote_identifier(name)} AS TEXT), '')))" for name in names if name]
                expression = parts[0] + ''.join(
                    f" || CASE WHEN {part} = '' THEN '' ELSE '{COMBINED_FILTER_SEPARATOR}' || {part} END" for part in parts[1:])
                clause, clause_params = sql_condition(f'({expression})', normalized_values)
                where_clauses.append(clause)
                params.extend(clause_params)
                filter_columns.extend(name for name in names if name)
                continue
            resolved_key = self._resolve_dataset_row_column_name(existing_columns, vendor_filter_column(key))
            if key in {'aggregation', 'extra_filters', 'date_from', 'date_to'} or value in (None, '') or not resolved_key:
                continue
            values = value if isinstance(value, (list, tuple, set)) else [value]
            if vendor_filter_column(key) in {VENDOR_FIELD, OPERATOR_VENDOR_FIELD}:
                values = vendor_match_values(key, values, self.list_operator_mappings())
            if str(key).casefold() == 'gcid':
                integer_values: list[int] = []
                for item in values:
                    try:
                        numeric_value = float(str(item).strip())
                    except (TypeError, ValueError):
                        continue
                    if numeric_value.is_integer():
                        integer_values.append(int(numeric_value))
                if integer_values:
                    placeholders = ', '.join('?' for _ in integer_values)
                    where_clauses.append(f"CAST({self._quote_identifier(resolved_key)} AS INTEGER) IN ({placeholders})")
                    params.extend(integer_values)
                    filter_columns.append(resolved_key)
                continue
            normalized_values = [str(item).strip().lower() for item in values if str(item).strip()]
            if not normalized_values:
                continue
            clause, clause_params = self._values_condition(resolved_key, normalized_values)
            where_clauses.append(clause)
            params.extend(clause_params)
            filter_columns.append(resolved_key)

        resolved_event_time = self._resolve_dataset_row_column_name(existing_columns, 'event_start_time')
        if resolved_event_time and not ignore_event_time_filtering():
            date_from = filters.get('date_from')
            date_to = filters.get('date_to')
            if date_from:
                where_clauses.append(f"date(CAST({self._quote_identifier(resolved_event_time)} AS TEXT)) >= date(?)")
                params.append(str(date_from))
            if date_to:
                where_clauses.append(f"date(CAST({self._quote_identifier(resolved_event_time)} AS TEXT)) <= date(?)")
                params.append(str(date_to))
            if date_from or date_to:
                filter_columns.append(resolved_event_time)

        for key, value in (filters.get('extra_filters') or {}).items():
            resolved_key = self._resolve_dataset_row_column_name(existing_columns, key)
            if value in (None, '') or not resolved_key:
                continue
            values = value if isinstance(value, (list, tuple, set)) else [value]
            normalized_values = [str(item).strip().lower() for item in values if str(item).strip()]
            if not normalized_values:
                continue
            clause, clause_params = self._values_condition(resolved_key, normalized_values)
            where_clauses.append(clause)
            params.extend(clause_params)
            filter_columns.append(resolved_key)

        excluded_call_lists = list(excluded_call_lists)
        resolved_join_id = self._resolve_dataset_row_column_name(existing_columns, 'JOIN_ID') if excluded_call_lists else None
        if resolved_join_id:
            from src.modules.scoring.scoring_exclusions import row_condition

            clause, clause_params = row_condition(self._quote_identifier(resolved_join_id), excluded_call_lists)
            where_clauses.append(clause)
            params.extend(clause_params)
            filter_columns.append(resolved_join_id)

        resolved_operator = self._resolve_dataset_row_column_name(existing_columns, 'Operator') if in_scope_only else None
        if resolved_operator:
            clause, clause_params = self.out_of_scope_condition({int(dataset_id)}, self._quote_identifier(resolved_operator))
            if clause_params:
                where_clauses.append(clause)
                params.extend(clause_params)
                filter_columns.append(resolved_operator)

        if after_day:
            from src.modules.cdr.cdr_stage import START_COLUMNS

            resolved_start = next((resolved for name in START_COLUMNS
                                   if (resolved := self._resolve_dataset_row_column_name(existing_columns, name))), None)
            if resolved_start:
                where_clauses.append(f"substr(CAST({self._quote_identifier(resolved_start)} AS TEXT), 1, 10) > ?")
                params.append(str(after_day)[:10])
                filter_columns.append(resolved_start)
        return selected_columns, where_clauses, params, filter_columns

    def list_metrics_with_non_null_data(self, dataset_id: int, metrics: list[str]) -> list[str]:
        """Return the metrics with at least one value in the stored rows of a dataset.

        Scanning a large CDR for every metric takes seconds, so the answer of each
        metric is kept in the workspace state until the dataset or its columns change.
        """
        table_name = self.dataset_rows_table_name(dataset_id)
        columns = self.list_dataset_row_columns(dataset_id)
        existing_columns = set(columns)
        selected_metrics = [metric for metric in metrics if metric in existing_columns]
        if not selected_metrics:
            return []

        dataset = self.get_dataset(dataset_id)
        signature = json.dumps([
            str(dataset['updated_at'] or dataset['uploaded_at'] or '') if dataset else '',
            int(dataset['row_count'] or 0) if dataset else 0,
            hashlib.sha1('\x1f'.join(columns).encode('utf-8')).hexdigest(),
        ])
        state_key = f'metric_non_null_{int(dataset_id)}'
        try:
            cached = json.loads(self.get_workspace_state(state_key) or '{}')
        except (TypeError, json.JSONDecodeError):
            cached = {}
        known: dict[str, bool] = cached.get('metrics', {}) if cached.get('signature') == signature else {}
        missing = [metric for metric in selected_metrics if metric not in known]
        if missing:
            aliases = [f"metric_count_{index}" for index, _ in enumerate(missing)]
            count_expressions = ", ".join(
                f"SUM(CASE WHEN {self._quote_identifier(metric)} IS NOT NULL "
                f"AND TRIM(CAST({self._quote_identifier(metric)} AS TEXT)) != '' "
                f"THEN 1 ELSE 0 END) AS {self._quote_identifier(alias)}"
                for metric, alias in zip(missing, aliases, strict=False)
            )
            query = f"SELECT {count_expressions} FROM {self._quote_identifier(table_name)}"
            with self.connection() as conn:
                row = conn.execute(query).fetchone()
            for metric, alias in zip(missing, aliases, strict=False):
                known[metric] = bool(row and int(row[alias] or 0) > 0)
            self.set_workspace_state(state_key, json.dumps({'signature': signature, 'metrics': known}))
        return [metric for metric in selected_metrics if known.get(metric)]

    def update_dataset_profile(self, dataset_id: int, **fields: Any) -> None:
        if not fields:
            return
        progress_only = (
            'progress' in fields and 'status' not in fields
            and fields['progress'] is not None and int(fields['progress']) < 100
        )
        completing = fields.get('status') == 'ready'
        if 'nr_mode' in fields:
            fields['nr_mode'] = normalize_nr_mode(fields['nr_mode'])
        if 'cdr_stage' in fields:
            fields['cdr_stage'] = normalize_cdr_stage(fields['cdr_stage'])
        if 'in_combined' in fields:
            fields['in_combined'] = normalize_in_combined(fields['in_combined']) or 'auto'
        assignments = ', '.join(f"{column} = ?" for column in fields)
        values = list(fields.values())
        assignments += ', updated_at = ?'
        values.append(local_now_iso())
        with self.connection() as conn:
            conn.execute(
                f"UPDATE dataset_profiles SET {assignments} WHERE dataset_id = ?"
                + (" AND status IN ('queued', 'processing')" if progress_only else '')
                + (" AND status <> 'stopped'" if completing else ''),
                (*values, dataset_id),
            )
            if 'dataset_kind' in fields or 'nr_mode' in fields or 'cdr_stage' in fields:
                # Every CDR has an NR Mode and a stage; other dataset types never do.
                self._backfill_dataset_nr_modes(conn, dataset_id)

    def replace_dataset_source_columns(self, dataset_id: int, columns: Iterable[object]) -> None:
        """Persist the physical source headers captured during dataset ingestion."""
        unique_columns = list(dict.fromkeys(str(column) for column in columns))
        with self.connection() as conn:
            conn.execute('DELETE FROM dataset_source_columns WHERE dataset_id = ?', (dataset_id,))
            conn.executemany(
                """
                INSERT INTO dataset_source_columns (dataset_id, position, column_name, column_identity)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (dataset_id, position, column, self._column_identity(column))
                    for position, column in enumerate(unique_columns)
                ],
            )

    def list_dataset_source_columns(self, dataset_id: int) -> list[str]:
        """Return physical source headers without reopening the uploaded file."""
        with self.connection() as conn:
            rows = conn.execute(
                'SELECT column_name FROM dataset_source_columns WHERE dataset_id = ? ORDER BY position',
                (dataset_id,),
            ).fetchall()
        return [str(row['column_name']) for row in rows]

    def get_dataset(self, dataset_id: int) -> sqlite3.Row | None:
        with self.connection() as conn:
            return conn.execute(
                """
                SELECT d.id, d.file_name, d.stored_path, d.uploaded_by, d.uploaded_at,
                       p.status, p.progress, p.processing_step, p.normalization_version, p.vendor_mapping_applied, p.vendor_values_complete, p.region_mapping_applied, p.region_mapping_dataset_id, p.cluster_mapping_applied, p.cluster_mapping_dataset_id, p.dataset_kind, p.nr_mode, p.cdr_stage, p.in_combined, p.dataset_operator, p.mapping_operators, p.snapshot_date, p.campaign, p.row_count, p.column_count,
                       p.default_metric, p.default_aggregation, p.available_metrics_json,
                       p.available_aggregations_json, p.filter_options_json, p.summary_json,
                       p.kpis_json, p.last_error, p.processing_started_at, p.processed_at,
                       p.processing_options_json, p.updated_at
                FROM datasets d
                LEFT JOIN dataset_profiles p ON p.dataset_id = d.id
                WHERE d.id = ?
                """,
                (dataset_id,),
            ).fetchone()

    def list_datasets(self) -> list[sqlite3.Row]:
        with self.connection() as conn:
            return list(
                conn.execute(
                    """
                    SELECT d.id, d.file_name, d.stored_path, d.uploaded_by, d.uploaded_at,
                           p.status, p.progress, p.processing_step, p.normalization_version, p.vendor_mapping_applied, p.vendor_values_complete, p.region_mapping_applied, p.region_mapping_dataset_id, p.cluster_mapping_applied, p.cluster_mapping_dataset_id, p.dataset_kind, p.nr_mode, p.cdr_stage, p.in_combined, p.dataset_operator, p.mapping_operators, p.snapshot_date, p.campaign, p.row_count, p.column_count,
                           p.default_metric, p.default_aggregation, p.available_metrics_json,
                           p.available_aggregations_json, p.filter_options_json, p.summary_json,
                           p.kpis_json, p.last_error, p.processing_started_at, p.processed_at,
                           p.processing_options_json, p.updated_at
                    FROM datasets d
                    LEFT JOIN dataset_profiles p ON p.dataset_id = d.id
                    ORDER BY d.uploaded_at DESC, d.id DESC
                    """
                ).fetchall()
            )

    @staticmethod
    def _remap_dataset_ids_in_json(value: Any, id_mapping: dict[int, int], *, dataset_scope: bool = False) -> Any:
        """Rewrite dataset identifiers in persisted JSON without touching unrelated numbers."""
        if isinstance(value, dict):
            remapped: dict[str, Any] = {}
            for key, child in value.items():
                normalized_key = str(key).casefold()
                child_scope = dataset_scope or normalized_key in {
                    'dataset_id', 'dataset_ids', 'dataset_ids_by_source', 'datasets',
                    'data_dataset_id', 'voice_dataset_id', 'speech_dataset_id',
                    'mapping_dataset_id', 'vodafone_mapping_dataset_id', 'three_mapping_dataset_id',
                } or normalized_key.endswith('_dataset_id')
                remapped[key] = Repository._remap_dataset_ids_in_json(
                    child, id_mapping, dataset_scope=child_scope,
                )
            return remapped
        if isinstance(value, list):
            return [
                Repository._remap_dataset_ids_in_json(item, id_mapping, dataset_scope=dataset_scope)
                for item in value
            ]
        if not dataset_scope or isinstance(value, bool):
            return value
        if isinstance(value, int):
            return id_mapping.get(value, value)
        if isinstance(value, str) and value.strip().isdigit():
            mapped = id_mapping.get(int(value.strip()))
            return str(mapped) if mapped is not None else value
        return value

    def reorder_dataset_ids(self, ordered_dataset_ids: list[int]) -> dict[int, int]:
        """Renumber datasets to match the requested order and propagate every persisted reference."""
        requested_ids = [int(value) for value in ordered_dataset_ids]
        if len(requested_ids) != len(set(requested_ids)):
            raise ValueError('Dataset order contains duplicate IDs.')

        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            current_rows = conn.execute('SELECT id FROM datasets ORDER BY id').fetchall()
            current_ids = [int(row['id']) for row in current_rows]
            if set(requested_ids) != set(current_ids) or len(requested_ids) != len(current_ids):
                raise ValueError('Dataset order must contain every current dataset exactly once.')
            if not current_ids:
                return {}
            busy = conn.execute(
                "SELECT 1 FROM dataset_profiles WHERE status IN ('queued', 'processing') LIMIT 1"
            ).fetchone()
            if busy:
                raise ValueError('Stop or wait for every queued or processing dataset before reordering IDs.')

            id_mapping = {old_id: position for position, old_id in enumerate(requested_ids, start=1)}
            changed_mapping = {
                old_id: new_id for old_id, new_id in id_mapping.items() if old_id != new_id
            }
            if not changed_mapping:
                return id_mapping

            max_id = max(current_ids)
            temporary_ids = {
                old_id: -(max_id + position)
                for position, old_id in enumerate(changed_mapping, start=1)
            }
            conn.execute('PRAGMA defer_foreign_keys = ON')

            table_names = [
                str(row['name']) for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            ]
            dataset_row_tables = {
                int(table_name.removeprefix('dataset_rows_')): table_name
                for table_name in table_names
                if table_name.removeprefix('dataset_rows_').isdigit()
                and int(table_name.removeprefix('dataset_rows_')) in changed_mapping
            }
            temporary_table_names: dict[int, str] = {}
            for old_id, table_name in dataset_row_tables.items():
                temporary_name = f'__dataset_rows_reorder_{old_id}'
                conn.execute(f'DROP TABLE IF EXISTS {self._quote_identifier(temporary_name)}')
                conn.execute(
                    f'ALTER TABLE {self._quote_identifier(table_name)} '
                    f'RENAME TO {self._quote_identifier(temporary_name)}'
                )
                temporary_table_names[old_id] = temporary_name

            reference_columns: list[tuple[str, str, bool]] = []
            for table_name in table_names:
                if table_name == 'datasets' or table_name in dataset_row_tables.values():
                    continue
                metadata = conn.execute(
                    f'PRAGMA table_info({self._quote_identifier(table_name)})'
                ).fetchall()
                unique_columns: set[str] = {
                    str(column['name']) for column in metadata if int(column['pk']) > 0
                }
                for index in conn.execute(
                    f'PRAGMA index_list({self._quote_identifier(table_name)})'
                ).fetchall():
                    if not int(index['unique']):
                        continue
                    unique_columns.update(
                        str(column['name']) for column in conn.execute(
                            f'PRAGMA index_info({self._quote_identifier(str(index["name"]))})'
                        ).fetchall()
                        if column['name'] is not None
                    )
                for column in metadata:
                    column_name = str(column['name'])
                    normalized = column_name.casefold()
                    if normalized == 'dataset_id' or normalized.endswith('_dataset_id'):
                        reference_columns.append((table_name, column_name, column_name in unique_columns))

            for table_name, column_name, requires_temporary_id in reference_columns:
                if not requires_temporary_id:
                    continue
                quoted_table = self._quote_identifier(table_name)
                quoted_column = self._quote_identifier(column_name)
                for old_id, temporary_id in temporary_ids.items():
                    conn.execute(
                        f'UPDATE {quoted_table} SET {quoted_column} = ? WHERE {quoted_column} = ?',
                        (temporary_id, old_id),
                    )
            for table_name, column_name, requires_temporary_id in reference_columns:
                if requires_temporary_id:
                    continue
                quoted_table = self._quote_identifier(table_name)
                quoted_column = self._quote_identifier(column_name)
                cases = ' '.join('WHEN ? THEN ?' for _ in changed_mapping)
                placeholders = ', '.join('?' for _ in changed_mapping)
                case_parameters = [
                    value
                    for old_id, new_id in changed_mapping.items()
                    for value in (old_id, new_id)
                ]
                conn.execute(
                    f'UPDATE {quoted_table} SET {quoted_column} = '
                    f'CASE {quoted_column} {cases} ELSE {quoted_column} END '
                    f'WHERE {quoted_column} IN ({placeholders})',
                    (*case_parameters, *changed_mapping.keys()),
                )
            for old_id, temporary_id in temporary_ids.items():
                conn.execute('UPDATE datasets SET id = ? WHERE id = ?', (temporary_id, old_id))
            for old_id, new_id in changed_mapping.items():
                conn.execute('UPDATE datasets SET id = ? WHERE id = ?', (new_id, temporary_ids[old_id]))
            for table_name, column_name, requires_temporary_id in reference_columns:
                if not requires_temporary_id:
                    continue
                quoted_table = self._quote_identifier(table_name)
                quoted_column = self._quote_identifier(column_name)
                for old_id, new_id in changed_mapping.items():
                    conn.execute(
                        f'UPDATE {quoted_table} SET {quoted_column} = ? WHERE {quoted_column} = ?',
                        (new_id, temporary_ids[old_id]),
                    )

            for old_id, temporary_name in temporary_table_names.items():
                new_name = self.dataset_rows_table_name(id_mapping[old_id])
                conn.execute(
                    f'ALTER TABLE {self._quote_identifier(temporary_name)} '
                    f'RENAME TO {self._quote_identifier(new_name)}'
                )

            json_columns = {
                'dataset_profiles': [('processing_options_json', False)],
                'saved_scorings': [('dataset_ids_json', True), ('source_metadata_json', False)],
                'audit_logs': [('details', False)],
                'workspace_state': [('value', False)],
            }
            for table_name, columns in json_columns.items():
                if table_name not in table_names:
                    continue
                available_columns = {
                    str(column['name']) for column in conn.execute(
                        f'PRAGMA table_info({self._quote_identifier(table_name)})'
                    ).fetchall()
                }
                for column_name, dataset_scope in columns:
                    if column_name not in available_columns:
                        continue
                    rows = conn.execute(
                        f'SELECT rowid AS __rowid__, {self._quote_identifier(column_name)} AS payload '
                        f'FROM {self._quote_identifier(table_name)}'
                    ).fetchall()
                    for row in rows:
                        try:
                            payload = json.loads(str(row['payload'] or ''))
                        except (TypeError, ValueError):
                            continue
                        remapped = self._remap_dataset_ids_in_json(
                            payload, changed_mapping, dataset_scope=dataset_scope,
                        )
                        if remapped != payload:
                            conn.execute(
                                f'UPDATE {self._quote_identifier(table_name)} '
                                f'SET {self._quote_identifier(column_name)} = ? WHERE rowid = ?',
                                (json.dumps(remapped, ensure_ascii=False), int(row['__rowid__'])),
                            )

            if 'design_filter_selections' in table_names:
                conn.execute('DELETE FROM design_filter_selections')
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'datasets'")
            conn.execute("INSERT INTO sqlite_sequence(name, seq) VALUES ('datasets', ?)", (len(current_ids),))
            foreign_key_errors = conn.execute('PRAGMA foreign_key_check').fetchall()
            if foreign_key_errors:
                raise ValueError('Dataset IDs could not be reordered without breaking database references.')
            return id_mapping

    def delete_dataset(self, dataset_id: int) -> sqlite3.Row | None:
        with self.connection() as conn:
            dataset = conn.execute(
                "SELECT id, file_name, stored_path, uploaded_by, uploaded_at FROM datasets WHERE id = ?",
                (dataset_id,),
            ).fetchone()
            if not dataset:
                return None
            conn.execute("DELETE FROM datasets WHERE id = ?", (dataset_id,))
            return dataset

    def add_log(self, username: str, action: str, details: str) -> None:
        # (With PostgreSQL, through its inbox: it never waits for the workspace, see app_event_inbox.)
        username, details = _app_event_author(username, details)
        created_at, origin = local_now_iso(), current_app_event_origin()
        if app_event_inbox.add(self.db_path, username, action, details, created_at, origin):
            return
        # (Not a change for the reads kept of the workspace, which never read the App Events: see workspace_data_stamp.)
        with uncounted_workspace_writes(), self.connection() as conn:
            conn.execute(
                "INSERT INTO audit_logs (username, action, details, created_at, origin) VALUES (?, ?, ?, ?, ?)",
                (username, action, details, created_at, origin),
            )

    def try_add_log(self, username: str, action: str, details: str, *, timeout_seconds: float = 0.25) -> bool:
        """Write non-critical diagnostics without waiting behind a long-running writer (with PostgreSQL, through its
        inbox, which never waits for the workspace and loses nothing, see app_event_inbox)."""
        username, details = _app_event_author(username, details)
        if app_event_inbox.add(self.db_path, username, action, details, local_now_iso(), current_app_event_origin()):
            return True
        try:
            with uncounted_workspace_writes(), closing(workspace_store.connect(self.db_path, timeout=timeout_seconds)) as conn, conn:
                conn.execute(f"PRAGMA busy_timeout = {max(1, int(timeout_seconds * 1000))}")
                conn.execute(
                    "INSERT INTO audit_logs (username, action, details, created_at, origin) VALUES (?, ?, ?, ?, ?)",
                    (username, action, details, local_now_iso(), current_app_event_origin()),
                )
            return True
        except sqlite3.OperationalError:
            return False

    def fail_interrupted_background_jobs(self, *, fail_datasets: bool = True) -> list[int]:
        """Fail jobs left running when the application process stopped.

        In-process workers cannot survive an application restart.  Persisted
        queued/processing rows must therefore become retryable failures rather
        than looking like live work forever.
        """
        message = 'Interrupted because the application restarted. Retry the job to run it again.'
        now = local_now_iso()
        with self.connection() as conn:
            tables = {str(row['name']) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
            dataset_rows = conn.execute(
                "SELECT dataset_id FROM dataset_profiles WHERE status IN ('queued', 'processing')"
            ).fetchall() if 'dataset_profiles' in tables else []
            scoring_rows = conn.execute(
                "SELECT id FROM saved_scorings WHERE status IN ('queued', 'processing')"
            ).fetchall() if 'saved_scorings' in tables else []
            dataset_ids = [int(row['dataset_id']) for row in dataset_rows] if fail_datasets else []
            if dataset_ids:
                placeholders = ','.join('?' for _ in dataset_ids)
                conn.execute(
                    f"UPDATE dataset_profiles SET status = 'failed', last_error = ?, processed_at = ?, updated_at = ? "
                    f"WHERE dataset_id IN ({placeholders})",
                    (message, now, now, *dataset_ids),
                )
            scoring_ids = [int(row['id']) for row in scoring_rows]
            if scoring_ids:
                placeholders = ','.join('?' for _ in scoring_ids)
                conn.execute(
                    f"UPDATE saved_scorings SET status = 'failed', last_error = ?, message = ?, updated_at = ?, finished_at = ? "
                    f"WHERE id IN ({placeholders})",
                    (message, message, now, now, *scoring_ids),
                )
        return dataset_ids

    def fail_inconsistent_ready_datasets(self) -> list[int]:
        """Make incomplete ready profiles retryable instead of displaying false success."""
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT dataset_id FROM dataset_profiles WHERE status = 'ready' AND progress < 100"
            ).fetchall()
            dataset_ids = [int(row['dataset_id']) for row in rows]
            if dataset_ids:
                conn.execute(
                    "UPDATE dataset_profiles SET status = 'failed', "
                    "last_error = 'Processing state was inconsistent after an interrupted worker. Retry this dataset.', "
                    "updated_at = ? WHERE status = 'ready' AND progress < 100",
                    (local_now_iso(),),
                )
        return dataset_ids

    def save_transfer_offer(self, offer: dict[str, Any]) -> None:
        """Persist destination transfer handshake state in the global DB."""
        offer_id = str(offer['id'])
        updated_at = float(offer.get('updated_at') or offer.get('created_at') or 0)
        with self.global_connection() as conn:
            self._ensure_transfer_offers_table(conn)
            conn.execute(
                """
                INSERT INTO transfer_offers (id, payload_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (offer_id, json.dumps(offer, sort_keys=True, default=str), updated_at),
            )

    def replace_pending_transfer_offers(self, offer: dict[str, Any]) -> list[str]:
        """Atomically supersede same-source pending offers and insert a new one."""
        source_address = str(offer.get('source_address') or '')
        now = float(offer.get('created_at') or datetime.now().timestamp())
        superseded: list[str] = []
        with self.global_connection() as conn:
            self._ensure_transfer_offers_table(conn)
            conn.commit()
            conn.execute('BEGIN IMMEDIATE')
            rows = conn.execute("SELECT id, payload_json FROM transfer_offers").fetchall()
            for row in rows:
                try:
                    existing = json.loads(row['payload_json'])
                except (TypeError, json.JSONDecodeError):
                    continue
                if (
                    not isinstance(existing, dict)
                    or existing.get('status') != 'pending'
                    or str(existing.get('source_address') or '') != source_address
                ):
                    continue
                existing.update({
                    'status': 'cancelled',
                    'phase': 'superseded by newer request',
                    'error': 'This transfer offer was replaced by a newer request from the same server.',
                    'finished_at': now,
                    'updated_at': now,
                })
                existing_id = str(row['id'])
                conn.execute(
                    "UPDATE transfer_offers SET payload_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(existing, sort_keys=True, default=str), now, existing_id),
                )
                superseded.append(existing_id)
            conn.execute(
                "INSERT OR REPLACE INTO transfer_offers (id, payload_json, updated_at) VALUES (?, ?, ?)",
                (str(offer['id']), json.dumps(offer, sort_keys=True, default=str), now),
            )
        return superseded

    def list_transfer_offers(self) -> list[dict[str, Any]]:
        with self.global_connection() as conn:
            self._ensure_transfer_offers_table(conn)
            rows = conn.execute(
                "SELECT payload_json FROM transfer_offers ORDER BY updated_at"
            ).fetchall()
        offers: list[dict[str, Any]] = []
        for row in rows:
            try:
                payload = json.loads(row['payload_json'])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(payload, dict) and payload.get('id'):
                offers.append(payload)
        return offers

    def delete_transfer_offer(self, offer_id: str) -> None:
        with self.global_connection() as conn:
            self._ensure_transfer_offers_table(conn)
            conn.execute("DELETE FROM transfer_offers WHERE id = ?", (str(offer_id),))

    def _ensure_transfer_offers_table(self, conn: sqlite3.Connection) -> None:
        """Repair pre-migration persistent application databases on demand."""
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS transfer_offers (
                id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )

    def flush_app_events(self, wait_seconds: float = app_event_inbox.READ_WAIT_SECONDS) -> int:
        """Move into ``audit_logs`` the App Events of the workspace still in the PostgreSQL inbox (before they are read);
        how many."""
        return app_event_inbox.flush(self.db_path, wait_seconds)

    def list_logs(self, limit: int | None = APP_EVENTS_LIMIT, *, by_time: bool = False) -> list[sqlite3.Row]:
        """The App Events of the workspace, the newest first: by their id, or by their time (``by_time``), which also
        places the events imported from another workspace among the others."""
        self.flush_app_events()
        order = 'julianday(created_at) DESC, id DESC' if by_time else 'id DESC'
        with self.connection() as conn:
            # (Its julianday orders the events by their time as the query does, also when App Events adds new ones.)
            columns = 'id, username, action, details, created_at, origin, julianday(created_at) AS moment'
            if limit is None:
                return list(conn.execute(f"SELECT {columns} FROM audit_logs ORDER BY {order}").fetchall())
            return list(conn.execute(
                f"SELECT {columns} FROM audit_logs ORDER BY {order} LIMIT ?",
                (limit,),
            ).fetchall())

    def list_logs_after(self, last_id: int) -> list[sqlite3.Row]:
        """The App Events added after the event ``last_id`` (the newest first by time), with their julianday."""
        self.flush_app_events()
        with self.connection() as conn:
            return list(conn.execute(
                'SELECT id, username, action, details, created_at, origin, julianday(created_at) AS moment FROM audit_logs '
                'WHERE id > ? ORDER BY julianday(created_at) DESC, id DESC', (int(last_id),)).fetchall())

    def logs_signature(self) -> str:
        """A token that changes whenever an App Event is added, imported, edited or deleted (cheap to read)."""
        self.flush_app_events()
        with self.connection() as conn:
            count, last_id, ids, sizes = conn.execute(
                'SELECT COUNT(*), MAX(id), TOTAL(id), TOTAL(LENGTH(details)) FROM audit_logs').fetchone()
        return f'{count}:{last_id or 0}:{int(ids)}:{int(sizes)}'

    @staticmethod
    def _merged_log_key(event: Any) -> tuple[str, ...] | None:
        """The identity of an App Event of a package as the workspace keeps it (events of a process, such as
        ``import``, as ``system``'s), or None for an event that is not merged."""
        if not isinstance(event, dict):
            return None
        key = tuple(str(event.get(field) or '') for field in ('username', 'action', 'details', 'created_at'))
        if key[:2] in PROCESS_EVENT_DETAILS:
            key = ('system', key[1], PROCESS_EVENT_DETAILS[key[:2]], key[3])
        return key if key[0] and key[1] and key[3] else None

    def count_new_logs(self, events: Iterable[dict[str, Any]]) -> int:
        """How many App Events of a package ``merge_logs`` would add (without adding them)."""
        self.flush_app_events()
        with self.connection() as conn:
            existing = {tuple(row) for row in conn.execute('SELECT username, action, details, created_at FROM audit_logs').fetchall()}
        return len({key for key in map(self._merged_log_key, events) if key and key not in existing})

    def merge_logs(self, events: Iterable[dict[str, Any]]) -> int:
        """Add the App Events of a package that the workspace does not have (the same user, action, details and time);
        returns how many were added. Nothing is replaced or deleted. Events of a process (such as ``import``) come in
        as ``system``'s, as the workspace keeps them."""
        self.flush_app_events()
        added = 0
        with self.connection() as conn:
            existing = {tuple(row) for row in conn.execute('SELECT username, action, details, created_at FROM audit_logs').fetchall()}
            for event in events:
                key = self._merged_log_key(event)
                if not key or key in existing:
                    continue
                # Where it ran, when the package records it (packages of earlier versions do not).
                conn.execute('INSERT INTO audit_logs (username, action, details, created_at, origin) VALUES (?, ?, ?, ?, ?)',
                             (*key, str(event.get('origin') or '')))
                existing.add(key)
                added += 1
        return added

    def list_workspace_logs(self, dataset_id: int | None = None, limit: int = 120) -> list[dict[str, Any]]:
        workspace_actions = {
            'upload_dataset',
            'reprocess_dataset',
            'process_dataset',
            'process_dataset_failed',
            'analyze_dataset_warning',
            'analyze_dataset_failed',
            'retry_dataset',
            'queue_vendor_mapping',
            'recover_vendor_mapping_dataset',
            'vendor_mapping_skipped',
            'map_dataset_vendors',
            'map_dataset_vendors_failed',
            'queue_vendor_clearing',
            'clear_dataset_vendors',
            'clear_dataset_vendors_failed',
            'stop_vendor_mapping',
            'stop_vendor_clearing',
            'stop_dataset',
            'stop_dataset_requested',
            'delete_dataset',
            'analyze_dataset',
            'export_word',
            'export_powerpoint',
        }
        self.flush_app_events()
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT id, username, action, details, created_at FROM audit_logs ORDER BY id DESC LIMIT ?",
                (max(limit * 3, limit),),
            ).fetchall()

        logs: list[dict[str, Any]] = []
        for row in rows:
            action = row['action']
            if action not in workspace_actions:
                continue
            details_raw = row['details']
            parsed_details: Any = details_raw
            related_dataset_id: int | None = None
            try:
                parsed_details = json.loads(details_raw)
                if isinstance(parsed_details, dict):
                    raw_dataset_id = parsed_details.get('dataset_id')
                    if raw_dataset_id not in (None, ''):
                        related_dataset_id = int(raw_dataset_id)
            except (TypeError, ValueError, json.JSONDecodeError):
                parsed_details = details_raw

            if dataset_id is not None and related_dataset_id not in {None, dataset_id}:
                continue

            logs.append({
                'id': row['id'],
                'username': row['username'],
                'action': action,
                'details': parsed_details,
                'details_text': details_raw,
                'created_at': row['created_at'],
                'dataset_id': related_dataset_id,
            })
            if len(logs) >= limit:
                break

        return logs
