"""Where the control state of the application lives: users, access, Ticket Center, notifications, settings (ticket
#244, phase 2.5 of the high-concurrency architecture).

Without PostgreSQL it is ``config/application.db``, as before. With PostgreSQL (``DATABASE_URL``), the first start
copies every table of ``application.db`` into the schema ``control`` (its tables made from their own DDL, translated
by portable_db; every row kept, ids included; the copy checked table by table), records the move, and from then on
every process reads and writes the control state there through ``connection()``: the same queries, through a
sqlite3-compatible connection. ``application.db`` is left as it was, as a copy of the state of that moment, beside a
marker that says where the state is now.

The packages keep their format: what takes ``application.db`` (backups, Application Config exports, the preview of
an import) takes a snapshot written from PostgreSQL (``sqlite_snapshot``), and what brings one (restores, imports)
loads it into PostgreSQL (``load_sqlite``).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Iterator

from src.modules.core import app_database
from src.modules.core.portable_db import PortableConnection

LOGGER = logging.getLogger(__name__)

SCHEMA_ENV = 'DTA_CONTROL_SCHEMA'
DEFAULT_SCHEMA = 'control'
META_TABLE = '_control_store'
MARKER_SUFFIX = '.in-postgresql.json'
COPY_BATCH = 2000

_state: dict[str, Any] = {'active': None, 'checked_at': 0.0}
_state_guard = Lock()


def schema() -> str:
    return os.environ.get(SCHEMA_ENV, '').strip() or DEFAULT_SCHEMA


def marker_path(sqlite_path: Path) -> Path:
    return sqlite_path.with_name(sqlite_path.name + MARKER_SUFFIX)


@contextmanager
def connection() -> Iterator[PortableConnection]:
    """A connection to the control state in PostgreSQL, committed at the end of the block (rolled back on an error)."""
    with app_database.session('control', timeout=app_database.CONNECTION_TIMEOUT_SECONDS * 5) as raw:
        portable = PortableConnection(raw, schema())
        try:
            yield portable
            portable.commit()
        except BaseException:
            portable.rollback()
            raise


def active() -> bool:
    """Whether the control state lives in PostgreSQL (asked once per process: the move happens at a start)."""
    with _state_guard:
        if _state['active'] is not None:
            return bool(_state['active'])
    found = False
    if app_database.configured():
        try:
            with connection() as conn:
                found = bool(conn.execute("SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() "
                                          f"AND table_name = '{META_TABLE}'").fetchone()) \
                    and bool(conn.execute(f"SELECT 1 FROM {META_TABLE} WHERE key = 'moved_at'").fetchone())
        except Exception:  # noqa: BLE001 - not reachable: decided again at the next call
            LOGGER.warning('The control store in PostgreSQL could not be checked.', exc_info=True)
            return False
    with _state_guard:
        _state['active'] = found
    return found


def forget() -> None:
    """Ask again where the control state lives (after a move, or in tests)."""
    with _state_guard:
        _state['active'] = None


# ---------------------------------------------------------------------------------------------------------------------
# SQLite → PostgreSQL

def _sqlite_objects(source: sqlite3.Connection) -> tuple[list[tuple[str, str]], list[str]]:
    tables = [(str(name), str(sql)) for name, sql in source.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL "
        # (In the order they were made: a table referred to by a foreign key comes before those referring to it.)
        "ORDER BY rowid")]
    indexes = [str(sql) for (sql,) in source.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL AND name NOT LIKE 'sqlite_%'")]
    return tables, indexes


def _columns(conn: Any, table: str) -> list[str]:
    return [str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]


def _checksum(rows: list[tuple]) -> str:
    digest = hashlib.sha256()
    for row in sorted(json.dumps([_comparable(value) for value in row], default=str) for row in rows):
        digest.update(row.encode('utf-8'))
    return digest.hexdigest()


def _comparable(value: Any) -> Any:
    """A value as both databases give it back (SQLite's loose types: numbers in text columns, 0/1 flags)."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return None if value is None else str(value)


def _copy_tables(source: sqlite3.Connection, target: PortableConnection, *, replace: bool) -> dict[str, int]:
    """Make each table of the SQLite file in the schema (its DDL translated, in the order they were made) and copy its
    rows; with ``replace``, the rows the schema had go first (those referring to others first). Returns the rows per
    table."""
    tables, indexes = _sqlite_objects(source)
    for table, ddl in tables:
        target.execute(ddl.replace('CREATE TABLE ', 'CREATE TABLE IF NOT EXISTS ', 1) if 'IF NOT EXISTS' not in ddl.upper() else ddl)
        present = set(_columns(target, table))
        for column in _columns(source, table):
            if column not in present:
                declared = next((row[2] for row in source.execute(f'PRAGMA table_info("{table}")') if row[1] == column), 'TEXT')
                target.execute(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {declared or "TEXT"}')
    if replace:
        # (All of them taken at once, in one order: nothing writes them meanwhile, and no two replaces wait for each other.)
        target.execute('LOCK TABLE ' + ', '.join(f'"{table}"' for table, _ddl in tables) + ' IN ACCESS EXCLUSIVE MODE')
        for table, _ddl in reversed(tables):
            target.execute(f'DELETE FROM "{table}"')
    counts: dict[str, int] = {}
    for table, _ddl in tables:
        columns = [column for column in _columns(source, table) if column in set(_columns(target, table))]
        quoted = ', '.join(f'"{column}"' for column in columns)
        marks = ', '.join('?' for _ in columns)
        cursor = source.execute(f'SELECT {quoted} FROM "{table}"')
        total = 0
        # (A table with files in it, a row at a time: Ticket Center keeps screenshots of up to 100 MB.)
        blobs = any(str(row[2]).upper() == 'BLOB' for row in source.execute(f'PRAGMA table_info("{table}")'))
        while batch := cursor.fetchmany(1 if blobs else COPY_BATCH):
            target.executemany(f'INSERT INTO "{table}" ({quoted}) VALUES ({marks})', [tuple(row) for row in batch])
            total += len(batch)
        counts[table] = total
        identity = target.execute("SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
                                  "AND table_name = ? AND column_name = 'id' AND is_identity = 'YES'", (table,)).fetchone()
        if identity:
            target.execute(f"SELECT setval(pg_get_serial_sequence('\"{table}\"', 'id'), "
                           f'GREATEST((SELECT COALESCE(MAX(id), 0) FROM "{table}"), 1), '
                           f'(SELECT COUNT(*) > 0 FROM "{table}"))')
    for ddl in indexes:
        try:
            target.execute(ddl.replace('CREATE INDEX ', 'CREATE INDEX IF NOT EXISTS ', 1)
                           .replace('CREATE UNIQUE INDEX ', 'CREATE UNIQUE INDEX IF NOT EXISTS ', 1)
                           if 'IF NOT EXISTS' not in ddl.upper() else ddl)
        except sqlite3.Error:
            LOGGER.warning('An index of the control database could not be made in PostgreSQL: %s', ddl)
    return counts


def _verify(source: sqlite3.Connection, target: PortableConnection, counts: dict[str, int]) -> dict[str, Any]:
    """The same rows on both sides, table by table (count and checksum of their values)."""
    report: dict[str, Any] = {}
    for table, count in counts.items():
        columns = [column for column in _columns(source, table) if column in set(_columns(target, table))]
        quoted = ', '.join(f'"{column}"' for column in columns)
        mine = [tuple(row) for row in source.execute(f'SELECT {quoted} FROM "{table}"')]
        theirs = [tuple(row) for row in target.execute(f'SELECT {quoted} FROM "{table}"').fetchall()]
        same = len(mine) == len(theirs) == count and _checksum(mine) == _checksum(theirs)
        report[table] = {'rows': count, 'same': same}
        if not same:
            raise RuntimeError(f'The copy of table {table} into PostgreSQL does not match application.db.')
    return report


# The move is asked for by the deployment (with PostgreSQL configured): DTA_CONTROL_IN_POSTGRESQL=1.
ENABLE_ENV = 'DTA_CONTROL_IN_POSTGRESQL'


def wanted() -> bool:
    return app_database.configured() and os.environ.get(ENABLE_ENV, '').strip().lower() in {'1', 'true', 'yes'}


def unwanted() -> bool:
    """Whether the deployment asks for the control state back in SQLite: DTA_CONTROL_IN_POSTGRESQL=0 (without the
    setting nothing moves either way, so a .env that lost it never brings it back by mistake)."""
    return app_database.configured() and os.environ.get(ENABLE_ENV, '').strip().lower() in {'0', 'false', 'no'}


def move_back_to_sqlite(sqlite_path: Path) -> dict[str, Any] | None:
    """Once: write the control state from PostgreSQL into ``application.db`` again, check it table by table and remove
    the marker, so the application reads the file from then on (None when it is there already, or the deployment does
    not ask for it: see unwanted). A check that fails leaves it in PostgreSQL, as it was."""
    if not unwanted() or not marker_path(sqlite_path).is_file():
        return None
    started = time.monotonic()
    kept = sqlite_path.with_name(sqlite_path.name + f'.before-back-to-sqlite-{int(time.time())}')
    if sqlite_path.exists():
        sqlite_path.replace(kept)
    for suffix in ('-wal', '-shm'):
        Path(f'{sqlite_path}{suffix}').unlink(missing_ok=True)
    try:
        sqlite_snapshot(sqlite_path)
        with closing(sqlite3.connect(f'file:{sqlite_path}?mode=ro', uri=True, timeout=60)) as source, connection() as target:
            tables, _indexes = _sqlite_objects(source)
            counts = {name: int(source.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]) for name, _ddl in tables
                      if name != META_TABLE}
            report = _verify(source, target, counts)
            # (No longer moved: DTA_CONTROL_IN_POSTGRESQL=1 would move it again, replacing what is there.)
            target.execute(f'DELETE FROM {META_TABLE}')
    except BaseException:
        sqlite_path.unlink(missing_ok=True)
        if kept.exists():
            kept.replace(sqlite_path)
        raise
    marker_path(sqlite_path).unlink(missing_ok=True)
    forget()
    return {'moved_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'target': str(sqlite_path),
            'tables': len(counts), 'rows': sum(counts.values()), 'seconds': round(time.monotonic() - started, 1),
            'checked': all(item['same'] for item in report.values())}


def drop() -> None:
    """Delete the control state kept in PostgreSQL (a reset of the application)."""
    with app_database.pool().connection(timeout=app_database.POOL_TIMEOUT_SECONDS) as raw:
        raw.execute(f'DROP SCHEMA IF EXISTS "{schema()}" CASCADE')
    from src.modules.core.portable_db import forget_schema
    forget_schema(schema())
    app_database.forget_lingering('control')
    forget()


def move_from_sqlite(sqlite_path: Path) -> dict[str, Any] | None:
    """Once: copy ``application.db`` into PostgreSQL, check it and record the move (None when it has moved already, or
    when the deployment does not ask for it: see wanted). Everything in one transaction: a copy that fails leaves
    nothing behind."""
    if not wanted():
        return None
    forget()
    if active():
        return None
    started = time.monotonic()
    with connection() as target:
        target.execute(f'CREATE TABLE IF NOT EXISTS {META_TABLE} (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        if sqlite_path.is_file():
            with closing(sqlite3.connect(f'file:{sqlite_path}?mode=ro', uri=True, timeout=60)) as source:
                counts = _copy_tables(source, target, replace=True)
                report = _verify(source, target, counts)
        else:
            counts, report = {}, {}
        moved = {'moved_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'source': str(sqlite_path),
                 'tables': len(counts), 'rows': sum(counts.values()), 'seconds': round(time.monotonic() - started, 1)}
        target.executemany(f'INSERT OR REPLACE INTO {META_TABLE} (key, value) VALUES (?, ?)',
                           [('moved_at', moved['moved_at']), ('move_report', json.dumps({**moved, 'checked': report}))])
    if sqlite_path.parent.is_dir():
        marker_path(sqlite_path).write_text(json.dumps({**moved, 'schema': schema(),
                                                         'note': 'The control state lives in PostgreSQL since then; '
                                                                 'this file is its copy of that moment.'}, indent=2))
    forget()
    return moved


# ---------------------------------------------------------------------------------------------------------------------
# PostgreSQL → SQLite (snapshots for the packages)

_SQLITE_TYPES = {'bigint': 'INTEGER', 'integer': 'INTEGER', 'smallint': 'INTEGER', 'double precision': 'REAL',
                 'real': 'REAL', 'numeric': 'REAL', 'bytea': 'BLOB', 'boolean': 'INTEGER'}


def _sqlite_table_ddl(conn: PortableConnection, table: str) -> str:
    rows = conn.execute(
        "SELECT column_name, data_type, is_nullable, column_default, is_identity FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = ? AND column_name <> 'rowid' ORDER BY ordinal_position",
        (table,)).fetchall()
    key = [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall() if row[5]]
    parts = []
    for name, data_type, nullable, default, identity in rows:
        if identity == 'YES' and key == [name]:
            parts.append(f'"{name}" INTEGER PRIMARY KEY AUTOINCREMENT')
            continue
        definition = f'"{name}" {_SQLITE_TYPES.get(str(data_type), "TEXT")}'
        if nullable == 'NO':
            definition += ' NOT NULL'
        if default is not None and 'nextval' not in str(default):
            text = str(default)
            if 'now()' in text:
                definition += ' DEFAULT CURRENT_TIMESTAMP'
            else:
                definition += f' DEFAULT {text.split("::")[0]}'
        parts.append(definition)
    if key and not any('PRIMARY KEY' in part for part in parts):
        parts.append(f'PRIMARY KEY ({", ".join(chr(34) + column + chr(34) for column in key)})')
    return f'CREATE TABLE "{table}" ({", ".join(parts)})'


def sqlite_snapshot(target_path: Path) -> Path:
    """Write the control state of PostgreSQL into a new SQLite file, as ``application.db`` holds it (its tables,
    unique indexes and rows), for the packages and backups that carry that file."""
    target_path.unlink(missing_ok=True)
    with connection() as source, closing(sqlite3.connect(target_path)) as target, target:
        tables = [str(row[0]) for row in source.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name <> ? ORDER BY name", (META_TABLE,)).fetchall()]
        for table in tables:
            target.execute(_sqlite_table_ddl(source, table))
            # (The rowid of each row, where PostgreSQL keeps it in a column, as SQLite keeps it.)
            columns = (['rowid'] if source.rowid_column(table) == 'rowid' else []) + _columns(source, table)
            quoted = ', '.join('rowid' if column == 'rowid' else f'"{column}"' for column in columns)
            marks = ', '.join('?' for _ in columns)
            rows = source.execute(f'SELECT {", ".join(chr(34) + column + chr(34) for column in columns)} FROM "{table}"').fetchall()
            target.executemany(f'INSERT INTO "{table}" ({quoted}) VALUES ({marks})',
                               [tuple(bytes(value) if isinstance(value, memoryview) else value for value in row) for row in rows])
        for (definition,) in source.execute(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() AND indexdef ILIKE 'CREATE UNIQUE INDEX%' "
                "AND indexname NOT ILIKE '%_pkey'").fetchall():
            text = str(definition).replace(f'{schema()}.', '').replace(' USING btree', '').replace('COLLATE nocase', 'COLLATE NOCASE')
            try:
                target.execute(text.replace('CREATE UNIQUE INDEX ', 'CREATE UNIQUE INDEX IF NOT EXISTS ', 1))
            except sqlite3.Error:
                LOGGER.debug('Index left out of the snapshot: %s', text)
    return target_path


def load_sqlite(source_path: Path) -> dict[str, int]:
    """Replace the control state of PostgreSQL with that of a SQLite file (a restore or an import of the application
    database), in one transaction. Returns the rows per table."""
    with closing(sqlite3.connect(f'file:{source_path}?mode=ro', uri=True, timeout=60)) as source, connection() as target:
        counts = _copy_tables(source, target, replace=True)
        _verify(source, target, counts)
    return counts


def database_size() -> int:
    """The size of the control state in PostgreSQL (its tables and indexes)."""
    with connection() as conn:
        conn._ensure_schema()
        row = conn._connection.execute(
            "SELECT COALESCE(SUM(pg_total_relation_size(c.oid)), 0) FROM pg_class c "
            "WHERE c.relnamespace = to_regnamespace(current_schema()) AND c.relkind IN ('r', 'p', 'm')").fetchone()
    return int(row[0] or 0)


def back_to_sqlite(sqlite_path: Path) -> Path:
    """Undo the move: write the control state of PostgreSQL into ``application.db`` (the copy of the move kept aside)
    and remove the marker, so the application reads it there again. Run with the application stopped:
    ``python -m src.modules.core.control_store back-to-sqlite <path of application.db>``."""
    kept = sqlite_path.with_name(sqlite_path.name + f'.before-back-to-sqlite-{int(time.time())}')
    if sqlite_path.exists():
        sqlite_path.replace(kept)
    for suffix in ('-wal', '-shm'):
        Path(f'{sqlite_path}{suffix}').unlink(missing_ok=True)
    sqlite_snapshot(sqlite_path)
    marker_path(sqlite_path).unlink(missing_ok=True)
    with connection() as conn:
        conn.execute(f'DELETE FROM {META_TABLE}')
    forget()
    return sqlite_path


if __name__ == '__main__':
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == 'back-to-sqlite':
        print(back_to_sqlite(Path(sys.argv[2]).resolve()))
    else:
        print('Usage: python -m src.modules.core.control_store back-to-sqlite <path of application.db>')
        sys.exit(2)
