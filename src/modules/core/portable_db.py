"""A sqlite3-compatible connection to PostgreSQL, so the state of the application moves to PostgreSQL without its
hundreds of queries being written twice (ticket #244, phase 2 of the high-concurrency architecture).

The application speaks the SQL of SQLite through ``sqlite3`` connections: ``?`` parameters, ``row['name']`` and
``row[0]``, ``INSERT OR IGNORE``, ``COLLATE NOCASE``, ``PRAGMA table_info``, ``sqlite_master``, ``lastrowid``,
``executescript`` with its DDL, and ``except sqlite3.IntegrityError``. ``PortableConnection`` takes the same calls
and runs them on PostgreSQL:

- **Parameters** are written into the statement as quoted literals of no type, which PostgreSQL turns into the type
  of the column they meet, as SQLite does with its loose types (a number compared with a TEXT column, a text
  written into an INTEGER one).
- **Statements** are translated: ``INSERT OR IGNORE`` → ``ON CONFLICT DO NOTHING``; ``INSERT OR REPLACE`` →
  ``ON CONFLICT (primary key) DO UPDATE``; ``LIKE`` → ``ILIKE`` (SQLite's LIKE ignores case); ``IFNULL``,
  ``GROUP_CONCAT``, ``julianday`` and ``datetime('now')`` → their PostgreSQL forms; ``sqlite_master`` and
  ``PRAGMA table_info`` → the catalog of the schema; other PRAGMAs do nothing; ``lastrowid`` comes from ``RETURNING
  id``.
- **DDL** of ``executescript`` and ``CREATE``/``ALTER`` is translated too (INTEGER → BIGINT, REAL → DOUBLE
  PRECISION, BLOB → BYTEA, an INTEGER PRIMARY KEY → an identity, CURRENT_TIMESTAMP defaults → text as SQLite writes
  them), so the schema is created and upgraded by the same code that does it in SQLite.
- ``COLLATE NOCASE`` is the case-insensitive ICU collation ``nocase`` of the schema, used in expressions and
  indexes only (columns keep the default one, so ILIKE keeps working).
- **Errors** of PostgreSQL are raised as those of ``sqlite3`` (IntegrityError, OperationalError, DatabaseError).

Each connection works in one schema (``search_path``), set again at the start of each transaction. Each statement
runs in a savepoint of the transaction: one that fails leaves the others as they were, as in SQLite, where code may
catch the error of a statement and go on.
"""
from __future__ import annotations

import re
import sqlite3
from threading import Lock
from typing import Any, Iterable, Iterator, Sequence

NOCASE_COLLATION = ("CREATE COLLATION IF NOT EXISTS nocase "
                    "(provider = icu, locale = 'und-u-ks-level2', deterministic = false)")
# The columns and primary key of each table, by schema (cleared by DDL), and the schemas ready (collation made).
_TABLES: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
_READY_SCHEMAS: set[str] = set()
_CATALOG_GUARD = Lock()
_TRANSACTION = re.compile(r'^\s*(BEGIN(\s+(DEFERRED|IMMEDIATE|EXCLUSIVE))?(\s+TRANSACTION)?|COMMIT|END|ROLLBACK)\s*;?\s*$', re.IGNORECASE)
_SAVEPOINT = re.compile(r'^\s*(SAVEPOINT|RELEASE|ROLLBACK\s+TO)\b', re.IGNORECASE)


class PortableRow:
    """A row that reads like ``sqlite3.Row``: by position, by column name (ignoring case), ``keys()``, ``dict(row)``."""
    __slots__ = ('_names', '_values', '_index')

    def __init__(self, names: Sequence[str], values: Sequence[Any]) -> None:
        self._names = tuple(names)
        self._values = tuple(values)
        self._index = {name.casefold(): position for position, name in reversed(list(enumerate(self._names)))}

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, (int, slice)):
            return self._values[key]
        try:
            return self._values[self._index[str(key).casefold()]]
        except KeyError:
            raise IndexError('No item with that key') from None

    def keys(self) -> list[str]:
        return list(self._names)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, PortableRow):
            return self._names == other._names and self._values == other._values
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self._names, self._values))

    def __repr__(self) -> str:
        return f'PortableRow({dict(zip(self._names, self._values))!r})'


class PortableCursor:
    """The cursor of a statement run by a PortableConnection, as ``sqlite3.Cursor`` reads."""

    def __init__(self, cursor: Any = None, lastrowid: int | None = None, rows: list[PortableRow] | None = None,
                 rowcount: int = -1, description: Any = None) -> None:
        self._cursor = cursor
        self.lastrowid = lastrowid
        self._rows = rows
        self._rowcount = rowcount
        self._description = description

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount if self._cursor is not None else self._rowcount

    @property
    def description(self) -> Any:
        return self._cursor.description if self._cursor is not None else self._description

    def _wrap(self, values: Any) -> PortableRow | None:
        if values is None:
            return None
        return PortableRow([column.name for column in self._cursor.description], values)

    def fetchone(self) -> PortableRow | None:
        if self._rows is not None:
            return self._rows.pop(0) if self._rows else None
        if self._cursor is None or self._cursor.description is None:
            return None
        return self._wrap(self._cursor.fetchone())

    def fetchall(self) -> list[PortableRow]:
        if self._rows is not None:
            rows, self._rows = self._rows, []
            return rows
        if self._cursor is None or self._cursor.description is None:
            return []
        return [self._wrap(values) for values in self._cursor.fetchall()]

    def fetchmany(self, size: int = 1) -> list[PortableRow]:
        if self._rows is not None:
            rows, self._rows = self._rows[:size], self._rows[size:]
            return rows
        if self._cursor is None or self._cursor.description is None:
            return []
        return [self._wrap(values) for values in self._cursor.fetchmany(size)]

    def __iter__(self) -> Iterator[PortableRow]:
        while (row := self.fetchone()) is not None:
            yield row

    def close(self) -> None:
        if self._cursor is not None:
            self._cursor.close()


# ---------------------------------------------------------------------------------------------------------------------
# Translation of the SQL of SQLite

_QUOTED = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"")


def _split_literals(sql: str) -> list[tuple[bool, str]]:
    """The statement as (is a quoted literal or identifier, text) pieces, so translations touch only the SQL."""
    pieces, position = [], 0
    for match in _QUOTED.finditer(sql):
        if match.start() > position:
            pieces.append((False, sql[position:match.start()]))
        pieces.append((True, match.group(0)))
        position = match.end()
    if position < len(sql):
        pieces.append((False, sql[position:]))
    return pieces


def _outside_literals(sql: str, change: Any) -> str:
    return ''.join(text if quoted else change(text) for quoted, text in _split_literals(sql))


def _replace_calls(sql: str, name: str, rewrite: Any) -> str:
    """Rewrite every call ``name(args)`` (case-insensitive, balanced parentheses) with ``rewrite(args)``."""
    pattern = re.compile(rf'\b{name}\s*\(', re.IGNORECASE)
    out, position = [], 0
    while (match := pattern.search(sql, position)) is not None:
        depth, end = 1, match.end()
        while end < len(sql) and depth:
            depth += {'(': 1, ')': -1}.get(sql[end], 0)
            end += 1
        out.append(sql[position:match.start()])
        out.append(rewrite(sql[match.end():end - 1]))
        position = end
    out.append(sql[position:])
    return ''.join(out)


def _split_arguments(arguments: str) -> list[str]:
    parts, depth, current = [], 0, []
    for character in arguments:
        if character == ',' and depth == 0:
            parts.append(''.join(current).strip())
            current = []
            continue
        depth += {'(': 1, ')': -1}.get(character, 0)
        current.append(character)
    parts.append(''.join(current).strip())
    return parts


_SQLITE_NOW_TEXT = "to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS')"


def _translate_functions(text: str) -> str:
    text = re.sub(r'\bIFNULL\s*\(', 'COALESCE(', text, flags=re.IGNORECASE)
    text = re.sub(r'(?<!\bNOT)\s+LIKE\s+', ' ILIKE ', text, flags=re.IGNORECASE)
    text = re.sub(r'\bNOT\s+LIKE\s+', 'NOT ILIKE ', text, flags=re.IGNORECASE)

    def group_concat(arguments: str) -> str:
        parts = _split_arguments(arguments)
        separator = parts[1] if len(parts) > 1 else "','"
        distinct = re.match(r'\s*DISTINCT\s+', parts[0], re.IGNORECASE)
        value = parts[0][distinct.end():] if distinct else parts[0]
        return f"string_agg({'DISTINCT ' if distinct else ''}CAST({value} AS TEXT), {separator})"
    text = _replace_calls(text, 'GROUP_CONCAT', group_concat)
    # Random identifiers: lower(hex(randomblob(16))) is 32 hexadecimal digits, as two random UUIDs give them.
    text = re.sub(r'\blower\s*\(\s*hex\s*\(\s*randomblob\s*\(\s*(\d+)\s*\)\s*\)\s*\)',
                  lambda match: f"substr(replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''), 1, {2 * int(match.group(1))})",
                  text, flags=re.IGNORECASE)
    text = _replace_calls(text, 'randomblob', lambda arguments: (
        f"decode(substr(replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''), 1, 2 * ({arguments})), 'hex')"))
    text = _replace_calls(text, 'hex', lambda arguments: f"upper(encode(CAST({arguments} AS BYTEA), 'hex'))")
    text = _replace_calls(text, 'julianday',
                          lambda arguments: f'(EXTRACT(EPOCH FROM CAST({arguments} AS TIMESTAMPTZ)) / 86400.0 + 2440587.5)')
    return text


def _translate_ddl(text: str) -> str:
    text = re.sub(r'\bINTEGER\s+PRIMARY\s+KEY(\s+AUTOINCREMENT)?', 'BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY',
                  text, flags=re.IGNORECASE)
    text = re.sub(r'\bINTEGER\b', 'BIGINT', text, flags=re.IGNORECASE)
    text = re.sub(r'\bREAL\b', 'DOUBLE PRECISION', text, flags=re.IGNORECASE)
    text = re.sub(r'\bBLOB\b', 'BYTEA', text, flags=re.IGNORECASE)
    text = re.sub(r'\bDEFAULT\s+CURRENT_TIMESTAMP\b', f'DEFAULT ({_SQLITE_NOW_TEXT})', text, flags=re.IGNORECASE)
    text = re.sub(r'\)\s*WITHOUT\s+ROWID', ')', text, flags=re.IGNORECASE)
    # (SQLite drops a table that foreign keys refer to; PostgreSQL drops those constraints with it.)
    if re.match(r'^\s*DROP\s+TABLE\b', text, re.IGNORECASE) and not re.search(r'\bCASCADE\s*;?\s*$', text, re.IGNORECASE):
        text = text.rstrip().rstrip(';') + ' CASCADE'
    return text


# What the PRAGMAs read by the code of SQLite answer on PostgreSQL (those that set something do nothing; the lists,
# index_list, index_info, foreign_key_check, nothing): the database behaves as a WAL database with no free pages.
_PRAGMA_VALUES = {'journal_mode': 'wal', 'busy_timeout': 30000, 'foreign_keys': 1, 'synchronous': 1,
                  'freelist_count': 0, 'page_count': 0, 'page_size': 8192, 'defer_foreign_keys': 0,
                  'wal_checkpoint': (0, 0, 0)}
_PRAGMA_READ = re.compile(r'^\s*PRAGMA\s+(?:\w+\.)?(\w+)\s*(\(\s*\w*\s*\))?\s*;?\s*$', re.IGNORECASE)
_PRAGMA_TABLE_INFO = re.compile(r'^\s*PRAGMA\s+(?:\w+\.)?table_info\s*\(\s*["\']?([\w ]+?)["\']?\s*\)\s*;?\s*$', re.IGNORECASE)
_PRAGMA = re.compile(r'^\s*PRAGMA\b', re.IGNORECASE)
_INSERT_OR = re.compile(r'^\s*INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO\s+("?[\w.]+"?)\s*(\(([^)]*)\))?', re.IGNORECASE)
_DDL = re.compile(r'^\s*(CREATE|ALTER|DROP)\b', re.IGNORECASE)

SQLITE_MASTER = ("(SELECT 'table' AS type, table_name AS name, table_name AS tbl_name, NULL AS sql "
                 "FROM information_schema.tables WHERE table_schema = current_schema() "
                 "UNION ALL SELECT 'index', indexname, tablename, indexdef FROM pg_indexes "
                 "WHERE schemaname = current_schema()) AS sqlite_master")


def table_info_query(table: str) -> str:
    """``PRAGMA table_info(table)`` as a query of the catalog: cid, name, type, notnull, dflt_value, pk."""
    quoted = "'" + table.replace("'", "''") + "'"
    return ("SELECT c.ordinal_position - 1 AS cid, c.column_name AS name, upper(c.data_type) AS type, "
            "CASE WHEN c.is_nullable = 'NO' THEN 1 ELSE 0 END AS notnull, c.column_default AS dflt_value, "
            "COALESCE((SELECT k.ordinal_position FROM information_schema.table_constraints t "
            "JOIN information_schema.key_column_usage k ON k.constraint_name = t.constraint_name "
            "AND k.table_schema = t.table_schema WHERE t.table_schema = current_schema() AND t.table_name = c.table_name "
            "AND t.constraint_type = 'PRIMARY KEY' AND k.column_name = c.column_name), 0) AS pk "
            f"FROM information_schema.columns c WHERE c.table_schema = current_schema() AND c.table_name = {quoted} "
            "ORDER BY c.ordinal_position")


def _mask(sql: str) -> tuple[str, list[str]]:
    """The statement with each quoted literal or identifier replaced by a token, so translations never touch them."""
    literals: list[str] = []

    def token(match: Any) -> str:
        literals.append(match.group(0))
        return f'\x00{len(literals) - 1}\x00'
    return _QUOTED.sub(token, sql), literals


def _unmask(text: str, literals: list[str]) -> str:
    return re.sub(r'\x00(\d+)\x00', lambda match: literals[int(match.group(1))], text)


def translate(sql: str) -> str:
    """A statement of SQLite in the SQL of PostgreSQL (parameters left as ``?``; see PortableConnection)."""
    if match := _PRAGMA_TABLE_INFO.match(sql):
        return table_info_query(match.group(1).strip())
    if _PRAGMA.match(sql):
        return ''
    text, literals = _mask(sql)
    text = _translate_functions(text)
    text = re.sub(r'\bdatetime\s*\(\s*\x00(\d+)\x00\s*\)',
                  lambda match: _SQLITE_NOW_TEXT if literals[int(match.group(1))].lower() == "'now'" else match.group(0),
                  text, flags=re.IGNORECASE)
    text = re.sub(r'\bsqlite_master\b', lambda _match: SQLITE_MASTER, text, flags=re.IGNORECASE)
    if _DDL.match(text):
        text = _translate_ddl(text)
    return _unmask(text, literals)


# ---------------------------------------------------------------------------------------------------------------------

def _raise_as_sqlite(exc: Exception) -> None:
    import psycopg
    message = str(exc).strip().split('\n')[0]
    if isinstance(exc, psycopg.IntegrityError):
        raise sqlite3.IntegrityError(message) from exc
    if isinstance(exc, (psycopg.OperationalError, psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable,
                        psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn, psycopg.errors.DuplicateTable,
                        psycopg.errors.DuplicateColumn, psycopg.errors.SyntaxError)):
        raise sqlite3.OperationalError(message) from exc
    if isinstance(exc, psycopg.DataError):
        raise sqlite3.DataError(message) from exc
    if isinstance(exc, psycopg.Error):
        raise sqlite3.DatabaseError(message) from exc
    raise exc


class PortableConnection:
    """A PostgreSQL connection (psycopg) that takes the calls of a ``sqlite3.Connection`` in the SQL of SQLite, in the
    schema ``schema`` (see the module docstring)."""

    dialect = 'postgresql'

    def __init__(self, connection: Any, schema: str) -> None:
        self._connection = connection
        self._schema = schema
        self._schema_set = False
        # (Read by the code of SQLite; rows are always PortableRow.)
        self.row_factory = None
        self.isolation_level = ''

    # -- what sqlite3 code calls -----------------------------------------------------------------------------------
    def configure_workspace_write_coordinator(self, *_args: Any) -> None:
        """(The coordination of the writers of a SQLite file: PostgreSQL needs none.)"""

    def create_function(self, *_args: Any, **_kwargs: Any) -> None:
        raise sqlite3.NotSupportedError('Functions written in Python run only on SQLite.')

    def execute(self, sql: str, parameters: Any = ()) -> PortableCursor:
        return self._run(sql, parameters)

    def executemany(self, sql: str, seq_of_parameters: Iterable[Any]) -> PortableCursor:
        count = 0
        for parameters in seq_of_parameters:
            cursor = self._run(sql, parameters)
            count += max(0, cursor.rowcount)
        return PortableCursor(rowcount=count)

    def executescript(self, script: str) -> PortableCursor:
        for statement in split_statements(script):
            self._run(statement, ())
        return PortableCursor(rowcount=0)

    def cursor(self) -> PortableConnection:
        return self

    def commit(self) -> None:
        try:
            self._connection.commit()
        except Exception as exc:  # noqa: BLE001 - raised as sqlite3's
            _raise_as_sqlite(exc)
        finally:
            self._schema_set = False

    def rollback(self) -> None:
        self._connection.rollback()
        self._schema_set = False

    def close(self) -> None:
        """(The pool takes the connection back: see app_database.)"""

    @property
    def in_transaction(self) -> bool:
        from psycopg.pq import TransactionStatus
        return self._connection.info.transaction_status != TransactionStatus.IDLE

    def __enter__(self) -> PortableConnection:
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()

    # -- the work ---------------------------------------------------------------------------------------------------
    def _ensure_schema(self) -> None:
        if not self._schema_set:
            quoted = '"' + self._schema.replace('"', '""') + '"'
            if self._schema not in _READY_SCHEMAS:
                with self._connection.transaction():
                    self._connection.execute(f'CREATE SCHEMA IF NOT EXISTS {quoted}')
                    self._connection.execute(f'SET LOCAL search_path TO {quoted}, public')
                    self._connection.execute(NOCASE_COLLATION)
                with _CATALOG_GUARD:
                    _READY_SCHEMAS.add(self._schema)
            # (Opens the transaction of the connection, its statements each in a savepoint: see _run.)
            self._connection.execute(f'SET LOCAL search_path TO {quoted}, public')
            self._schema_set = True

    def _table(self, table: str) -> tuple[list[str], list[str]]:
        """The columns and primary key of a table of the schema."""
        name = table.strip('"').split('.')[-1]
        key = (self._schema, name)
        with _CATALOG_GUARD:
            known = _TABLES.get(key)
        if known is None:
            rows = self._connection.execute(table_info_query(name)).fetchall()
            known = ([str(row[1]) for row in rows], [str(row[1]) for row in sorted(rows, key=lambda r: r[5]) if row[5]])
            if rows:
                with _CATALOG_GUARD:
                    _TABLES[key] = known
        return known

    def _forget_tables(self) -> None:
        with _CATALOG_GUARD:
            for key in [key for key in _TABLES if key[0] == self._schema]:
                _TABLES.pop(key, None)

    def _bind(self, sql: str, parameters: Any) -> tuple[str, list[bytes] | None]:
        """Write the parameters into the statement as literals of no type (see the module docstring); bytes go apart,
        as binary parameters (a screenshot of 100 MB is not written as text). Returns the statement and those."""
        from psycopg import sql as psql
        if parameters is None:
            parameters = ()
        binary: list[bytes] = []

        def literal(value: Any) -> str:
            if value is None:
                return 'NULL'
            if isinstance(value, bool):
                value = int(value)
            if isinstance(value, (bytes, bytearray, memoryview)):
                binary.append(bytes(value))
                return f'\x01{len(binary) - 1}\x01'
            return psql.Literal(str(value)).as_string(self._connection).removesuffix('::text')

        if isinstance(parameters, dict):
            def named(piece: str) -> str:
                return re.sub(r'(?<![:\w]):(\w+)', lambda match: literal(parameters[match.group(1)]), piece)
            bound = _outside_literals(sql, named)
        else:
            values = list(parameters)
            positions = iter(range(len(values)))

            def positional(piece: str) -> str:
                def replace(_match: Any) -> str:
                    index = next(positions, None)
                    if index is None:
                        raise sqlite3.ProgrammingError('Incorrect number of bindings supplied.')
                    return literal(values[index])
                return re.sub(r'\?', replace, piece)
            bound = _outside_literals(sql, positional)
            if next(positions, None) is not None:
                raise sqlite3.ProgrammingError('Incorrect number of bindings supplied.')
        if not binary:
            return bound, None
        # (With parameters, psycopg reads every % of the statement: the others are written %%.)
        return re.sub(r'\x01\d+\x01', '%b', bound.replace('%', '%%')), binary

    def identity_id(self, table: str) -> bool:
        """Whether the table has an ``id`` that PostgreSQL numbers, which stands for SQLite's rowid."""
        name = table.strip('"').split('.')[-1]
        row = self._connection.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = %s "
            "AND column_name = 'id' AND is_identity = 'YES'", (name,)).fetchone()
        return row is not None

    def _rowid(self, statement: str) -> str:
        """SQLite's ``rowid`` on a table whose ``id`` PostgreSQL numbers, as that ``id`` (Database Management)."""
        masked, literals = _mask(statement)
        if not re.search(r'\browid\b', masked, re.IGNORECASE):
            return statement
        found = re.search(r'\b(?:FROM|UPDATE|INTO)\s+(\x00\d+\x00|[\w.]+)', masked, re.IGNORECASE)
        if not found:
            return statement
        table = _unmask(found.group(1), literals)
        if not self.identity_id(table):
            return statement
        return _unmask(re.sub(r'\browid\b', '"id"', masked, flags=re.IGNORECASE), literals)

    def _insert_or(self, statement: str) -> tuple[str, str | None]:
        """``INSERT OR IGNORE/REPLACE`` as ``INSERT … ON CONFLICT``; with the table written into."""
        match = _INSERT_OR.match(statement)
        if not match:
            return statement, None
        kind, table, columns = match.group(1).upper(), match.group(2), match.group(4)
        rest = statement[match.end():]
        head = f'INSERT INTO {table}' + (f' ({columns})' if columns is not None else '')
        body = head + rest.rstrip().rstrip(';')
        returning = re.search(r'\bRETURNING\b', body, re.IGNORECASE)
        clause = ' ON CONFLICT DO NOTHING'
        if kind == 'REPLACE':
            all_columns, key = self._table(table)
            written = [column.strip().strip('"') for column in columns.split(',')] if columns else all_columns
            updates = [column for column in written if column not in key]
            if key:
                assignments = ', '.join(f'"{column}" = EXCLUDED."{column}"' for column in updates)
                clause = f' ON CONFLICT ({", ".join(chr(34) + column + chr(34) for column in key)}) ' + (
                    f'DO UPDATE SET {assignments}' if assignments else 'DO NOTHING')
        if returning:
            body = body[:returning.start()] + clause + ' ' + body[returning.start():]
        else:
            body += clause
        return body, table

    def _run(self, sql: str, parameters: Any) -> PortableCursor:
        if match := _TRANSACTION.match(sql):
            # (Every statement already runs in the transaction of the connection.)
            word = match.group(1).split()[0].upper()
            if word in ('COMMIT', 'END'):
                self.commit()
            elif word == 'ROLLBACK':
                self.rollback()
            return PortableCursor(rowcount=0)
        if (match := _PRAGMA_READ.match(sql)) and not _PRAGMA_TABLE_INFO.match(sql):
            value = _PRAGMA_VALUES.get(match.group(1).lower())
            if value is None or (match.group(2) and match.group(1).lower() != 'wal_checkpoint'):
                return PortableCursor(rows=[], rowcount=0)
            values = value if isinstance(value, tuple) else (value,)
            names = [match.group(1).lower()] if len(values) == 1 else ['busy', 'log', 'checkpointed']
            return PortableCursor(rows=[PortableRow(names, values)], rowcount=0)
        try:
            self._ensure_schema()
            translated = translate(sql)
            if not translated.strip():
                return PortableCursor(rowcount=0)
            if _SAVEPOINT.match(translated):
                return PortableCursor(self._connection.execute(*self._bind(translated, parameters)))
            translated, table = self._insert_or(translated)
            translated = self._rowid(translated)
            lastrowid = None
            insert = re.match(r'^\s*INSERT\s+INTO\s+("?[\w.]+"?)', translated, re.IGNORECASE)
            wants_id = (insert is not None and not re.search(r'\bRETURNING\b', translated, re.IGNORECASE)
                        and 'id' in self._table(table or insert.group(1))[0])
            if wants_id:
                translated = translated.rstrip().rstrip(';') + ' RETURNING id'
            statement, binary = self._bind(translated, parameters)
            ddl = bool(_DDL.match(statement))
            # (In a savepoint: a statement that fails leaves the transaction as it was, as in SQLite.)
            with self._connection.transaction():
                cursor = self._connection.execute(statement, binary)
                found = cursor.fetchone() if wants_id and cursor.description is not None else None
                if cursor.description is not None and not wants_id:
                    rows = [PortableRow([column.name for column in cursor.description], values) for values in cursor.fetchall()]
                    return PortableCursor(rows=rows, rowcount=cursor.rowcount, lastrowid=None, description=cursor.description)
            if ddl:
                self._forget_tables()
            if wants_id:
                # (Only a number is a rowid: a table whose id is a text gives none, as in SQLite.)
                lastrowid = int(found[0]) if found and isinstance(found[0], int) else None
                return PortableCursor(lastrowid=lastrowid, rows=[], rowcount=cursor.rowcount)
            return PortableCursor(rowcount=cursor.rowcount)
        except sqlite3.Error:
            raise
        except Exception as exc:  # noqa: BLE001 - raised as sqlite3's
            _raise_as_sqlite(exc)
            raise


def split_statements(script: str) -> list[str]:
    """The statements of a script (separated by ``;`` outside literals; comments dropped)."""
    without_comments = _outside_literals(script, lambda piece: re.sub(r'--[^\n]*', '', piece))
    statements, current = [], []
    for quoted, text in _split_literals(without_comments):
        if quoted:
            current.append(text)
            continue
        parts = text.split(';')
        for index, part in enumerate(parts):
            current.append(part)
            if index < len(parts) - 1:
                statements.append(''.join(current))
                current = []
    statements.append(''.join(current))
    return [statement.strip() for statement in statements if statement.strip()]
