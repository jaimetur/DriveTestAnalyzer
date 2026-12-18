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

import contextvars
import re
import sqlite3
import time
import uuid
import warnings
from contextlib import contextmanager
from functools import lru_cache
from threading import Lock
from typing import Any, Iterable, Iterator, Sequence

# pandas reads the queries of a portable connection as those of a sqlite3 connection (its cursor answers the same).
warnings.filterwarnings('ignore', message='pandas only supports SQLAlchemy connectable', category=UserWarning)

# Functions of SQLite that PostgreSQL has not, made in each schema.
# Raised with any change of the functions: a schema that has those of another version gets them all again.
SCHEMA_FUNCTIONS_VERSION = 5
SCHEMA_FUNCTIONS = (
    # julianday(): NULL for a text that is no date (as SQLite), 'now' for now.
    "CREATE OR REPLACE FUNCTION sqlite_julianday(value TEXT) RETURNS DOUBLE PRECISION LANGUAGE plpgsql STABLE AS $$ "
    "BEGIN IF value IS NULL OR btrim(value) = '' THEN RETURN NULL; END IF; "
    "IF lower(btrim(value)) = 'now' THEN RETURN EXTRACT(EPOCH FROM now()) / 86400.0 + 2440587.5; END IF; "
    "RETURN EXTRACT(EPOCH FROM CAST(value AS TIMESTAMPTZ)) / 86400.0 + 2440587.5; "
    "EXCEPTION WHEN others THEN RETURN NULL; END $$",
    # SQLite's datetime(x): 'YYYY-MM-DD HH:MM:SS' in UTC (a time with its zone, +01:00 or Z, is turned to UTC; one
    # without, as it is), NULL for what is not a date.
    "CREATE OR REPLACE FUNCTION sqlite_datetime(value TEXT) RETURNS TEXT LANGUAGE plpgsql STABLE AS $$ "
    "BEGIN IF value IS NULL OR btrim(value) = '' THEN RETURN NULL; END IF; "
    "IF lower(btrim(value)) = 'now' THEN RETURN to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'); END IF; "
    # (Only the forms SQLite reads: YYYY-MM-DD, then [T ]HH:MM[:SS[.fff]], then a zone; PostgreSQL would read more.)
    "IF btrim(value) !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\\.[0-9]+)?)?)?([Zz]|[+-][0-9]{2}:[0-9]{2})?$' "
    "THEN RETURN NULL; END IF; "
    "IF btrim(value) ~ '[T ][0-9]{2}:[0-9]{2}.*([Zz]|[+-][0-9]{2}(:?[0-9]{2})?)$' THEN "
    "RETURN to_char(CAST(btrim(value) AS TIMESTAMPTZ) AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'); END IF; "
    "RETURN to_char(CAST(btrim(value) AS TIMESTAMP), 'YYYY-MM-DD HH24:MI:SS'); "
    "EXCEPTION WHEN others THEN RETURN NULL; END $$",
    # The JSON functions of SQLite on documents kept as text: a path ($.key, $."key", $[0]) as the keys of PostgreSQL.
    "CREATE OR REPLACE FUNCTION sqlite_json_path(path TEXT) RETURNS TEXT[] LANGUAGE plpgsql IMMUTABLE AS $$ "
    "DECLARE parts TEXT[] := '{}'; rest TEXT := path; found TEXT[]; "
    "BEGIN IF rest IS NULL THEN RETURN NULL; END IF; IF left(rest, 1) = '$' THEN rest := substr(rest, 2); END IF; "
    "WHILE rest <> '' LOOP "
    "IF left(rest, 2) = '.\"' THEN found := regexp_match(rest, '^\\.\"([^\"]*)\"'); "
    "IF found IS NULL THEN RETURN NULL; END IF; parts := parts || found[1]; rest := substr(rest, length(found[1]) + 4); "
    "ELSIF left(rest, 1) = '.' THEN found := regexp_match(rest, '^\\.([^.\\[]*)'); "
    "parts := parts || found[1]; rest := substr(rest, length(found[1]) + 2); "
    "ELSIF left(rest, 1) = '[' THEN found := regexp_match(rest, '^\\[([0-9]+)\\]'); "
    "IF found IS NULL THEN RETURN NULL; END IF; parts := parts || found[1]; rest := substr(rest, length(found[1]) + 3); "
    "ELSE RETURN NULL; END IF; END LOOP; RETURN parts; END $$",
    "CREATE OR REPLACE FUNCTION sqlite_json_extract(document TEXT, path TEXT) RETURNS TEXT LANGUAGE sql IMMUTABLE AS $$ "
    "SELECT CASE WHEN document IS NULL OR path IS NULL THEN NULL WHEN path = '$' THEN document "
    "ELSE CAST(document AS jsonb) #>> sqlite_json_path(path) END $$",
    # (The same of a document already read, kept as jsonb: see jsonb() in _translate_json.)
    "CREATE OR REPLACE FUNCTION sqlite_json_extract(document JSONB, path TEXT) RETURNS TEXT LANGUAGE sql IMMUTABLE AS $$ "
    "SELECT CASE WHEN path = '$' THEN CAST(document AS TEXT) ELSE document #>> sqlite_json_path(path) END $$",
    "CREATE OR REPLACE FUNCTION sqlite_json_each(document TEXT) RETURNS TABLE(key TEXT, value TEXT) LANGUAGE sql IMMUTABLE AS $$ "
    "SELECT e.key, e.value FROM jsonb_each_text(CASE WHEN jsonb_typeof(CAST(document AS jsonb)) = 'object' "
    "THEN CAST(document AS jsonb) END) e UNION ALL SELECT CAST(a.n - 1 AS TEXT), a.value "
    "FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(CAST(document AS jsonb)) = 'array' THEN CAST(document AS jsonb) END) "
    "WITH ORDINALITY AS a(value, n) $$",
    "CREATE OR REPLACE FUNCTION sqlite_json_remove(document TEXT, VARIADIC paths TEXT[]) RETURNS TEXT LANGUAGE plpgsql IMMUTABLE AS $$ "
    "DECLARE result jsonb; path TEXT; BEGIN IF document IS NULL THEN RETURN NULL; END IF; result := CAST(document AS jsonb); "
    "FOREACH path IN ARRAY paths LOOP result := result #- sqlite_json_path(path); END LOOP; RETURN CAST(result AS TEXT); END $$",
    # (json_patch: the merge patch of RFC 7396, as SQLite applies it.)
    "CREATE OR REPLACE FUNCTION sqlite_json_merge(target jsonb, patch jsonb) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $$ "
    "DECLARE item_key TEXT; item jsonb; result jsonb; BEGIN IF patch IS NULL THEN RETURN target; END IF; "
    "IF jsonb_typeof(patch) <> 'object' THEN RETURN patch; END IF; "
    "result := CASE WHEN jsonb_typeof(target) = 'object' THEN target ELSE '{}'::jsonb END; "
    "FOR item_key, item IN SELECT * FROM jsonb_each(patch) LOOP "
    "IF jsonb_typeof(item) = 'null' THEN result := result - item_key; "
    "ELSE result := jsonb_set(result, ARRAY[item_key], sqlite_json_merge(result -> item_key, item), true); END IF; "
    "END LOOP; RETURN result; END $$",
    "CREATE OR REPLACE FUNCTION sqlite_json_patch(target TEXT, patch TEXT) RETURNS TEXT LANGUAGE sql IMMUTABLE AS $$ "
    "SELECT CASE WHEN target IS NULL OR patch IS NULL THEN NULL "
    "ELSE CAST(sqlite_json_merge(CAST(target AS jsonb), CAST(patch AS jsonb)) AS TEXT) END $$",
    # (Which of them the schema has: made again when this number changes.)
    "CREATE OR REPLACE FUNCTION sqlite_functions_version() RETURNS INTEGER LANGUAGE sql IMMUTABLE AS $$ "
    f"SELECT {SCHEMA_FUNCTIONS_VERSION} $$",
)
NOCASE_COLLATION = ("CREATE COLLATION IF NOT EXISTS nocase "
                    "(provider = icu, locale = 'und-u-ks-level2', deterministic = false)")
# The columns and primary key of each table, by schema (cleared by DDL), and the schemas ready (collation made).
_TABLES: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
# What stands for the rowid of each table, by schema (cleared by DDL).
_ROWIDS: dict[tuple[str, str, str], str | None] = {}
# The rows of PRAGMA table_info of each table, with the version of the schema they were read in.
_TABLE_INFOS: dict[tuple[str, str], tuple[Any, list[Any]]] = {}
# The tables and indexes of each schema this process knows are there (cleared by its DDL).
_RELATIONS: dict[str, set[str]] = {}
_CREATE_IF_MISSING_SQL = re.compile(r'^\s*CREATE\s+(?:UNIQUE\s+)?(TABLE|INDEX)\s+IF\s+NOT\s+EXISTS\s+(?:main\.)?["`]?([\w$]+)["`]?',
                                    re.IGNORECASE)
_READY_SCHEMAS: set[str] = set()
_CATALOG_GUARD = Lock()
_TRANSACTION = re.compile(r'^\s*(BEGIN(\s+(DEFERRED|IMMEDIATE|EXCLUSIVE))?(\s+TRANSACTION)?|COMMIT|END|ROLLBACK)\s*;?\s*$', re.IGNORECASE)
_SAVEPOINT = re.compile(r'^\s*(SAVEPOINT|RELEASE|ROLLBACK\s+TO)\b', re.IGNORECASE)


@lru_cache(maxsize=4096)
def _name_index(names: tuple[str, ...]) -> dict[str, int]:
    """The position of each column by its name ignoring case (the first of the same name), shared by every row of the
    same columns: built once instead of for each of the rows of a large read (3 s for 200,000 rows)."""
    index = {name.casefold(): position for position, name in reversed(list(enumerate(names)))}
    # (Each name as it is written too: found at once, without folding its case for every value read.)
    for name in names:
        index.setdefault(name, index[name.casefold()])
    return index


class PortableRow:
    """A row that reads like ``sqlite3.Row``: by position, by column name (ignoring case), ``keys()``, ``dict(row)``."""
    __slots__ = ('_names', '_values', '_index')

    def __init__(self, names: Sequence[str], values: Sequence[Any]) -> None:
        self._names = names if type(names) is tuple else tuple(names)
        self._values = values if type(values) is tuple else tuple(values)
        self._index = _name_index(self._names)

    def __getitem__(self, key: Any) -> Any:
        # (Read millions of times by a panel over every call of a workspace: the name as written first.)
        if type(key) is str:
            position = self._index.get(key)
            if position is not None:
                return self._values[position]
        elif isinstance(key, (int, slice)):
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
        # (The rows given are read from this position on: taking the first of a list moved every other row, and reading
        # 150,000 rows one by one took 26 s.)
        self._next = 0
        self._rowcount = rowcount
        self._description = description
        self._names: tuple[str, ...] | None = None

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount if self._cursor is not None else self._rowcount

    @property
    def description(self) -> Any:
        return self._cursor.description if self._cursor is not None else self._description

    def _column_names(self) -> tuple[str, ...]:
        if self._names is None:
            self._names = tuple(column.name for column in self._cursor.description)
        return self._names

    def _wrap(self, values: Any) -> PortableRow | None:
        if values is None:
            return None
        return PortableRow(self._column_names(), values)

    def fetchone(self) -> PortableRow | None:
        if self._rows is not None:
            if self._next >= len(self._rows):
                return None
            row = self._rows[self._next]
            self._next += 1
            return row
        if self._cursor is None or self._cursor.description is None:
            return None
        return self._wrap(self._cursor.fetchone())

    def fetchall(self) -> list[PortableRow]:
        if self._rows is not None:
            rows = self._rows[self._next:] if self._next else self._rows
            self._rows, self._next = [], 0
            return rows
        if self._cursor is None or self._cursor.description is None:
            return []
        names = self._column_names()
        return [PortableRow(names, values) for values in self._cursor.fetchall()]

    def fetchmany(self, size: int = 1) -> list[PortableRow]:
        if self._rows is not None:
            rows = self._rows[self._next:self._next + size]
            self._next += len(rows)
            return rows
        if self._cursor is None or self._cursor.description is None:
            return []
        names = self._column_names()
        return [PortableRow(names, values) for values in self._cursor.fetchmany(size)]

    def __iter__(self) -> Iterator[PortableRow]:
        while (row := self.fetchone()) is not None:
            yield row

    def close(self) -> None:
        if self._cursor is not None:
            self._cursor.close()


class _PrefetchedCursor(PortableCursor):
    """A cursor whose first rows were read already (too many to keep for the request, see request_reads)."""

    def __init__(self, head: list[PortableRow], rest: PortableCursor) -> None:
        super().__init__()
        self._head, self._rest = head, rest

    @property
    def rowcount(self) -> int:
        return self._rest.rowcount

    @property
    def description(self) -> Any:
        return self._rest.description

    def fetchone(self) -> PortableRow | None:
        if self._next < len(self._head):
            row = self._head[self._next]
            self._next += 1
            return row
        return self._rest.fetchone()

    def fetchall(self) -> list[PortableRow]:
        head, self._head, self._next = self._head[self._next:], [], 0
        return head + self._rest.fetchall()

    def fetchmany(self, size: int = 1) -> list[PortableRow]:
        taken = self._head[self._next:self._next + size]
        self._next += len(taken)
        return taken + self._rest.fetchmany(size - len(taken)) if len(taken) < size else taken

    def close(self) -> None:
        self._rest.close()


# ---------------------------------------------------------------------------------------------------------------------
# Reads answered once per web request

# A page asks for the same setting, user, table or column list many times (hundreds of statements per page), each one
# a round trip to PostgreSQL where SQLite read its file in the process. Within one web request (request_reads), the same
# read of the same schema is answered once: a write of the request forgets what was read, a connection with writes not
# yet committed neither uses nor keeps reads, and nothing is kept longer than READ_MEMO_SECONDS (a request that waits
# for something sees it change). Large results (over READ_MEMO_ROWS rows) are not kept.
_REQUEST_READS: contextvars.ContextVar[dict | None] = contextvars.ContextVar('dta_request_reads', default=None)
READ_MEMO_SECONDS = 0.5
READ_MEMO_ROWS = 500
_MEMO_READ = re.compile(
    r'^\s*(?:SELECT\b|PRAGMA\s+(?:main\.)?(?:table_info|table_xinfo|index_list|index_info|foreign_key_list)\b)', re.IGNORECASE)
_VOLATILE_READ = re.compile(
    r'\b(?:random|randomblob|changes|total_changes|last_insert_rowid|nextval|setval|currval|pg_\w*advisory\w*|'
    r'pg_sleep|txid_current|clock_timestamp)\s*\(', re.IGNORECASE)


_PRAGMA_ANY = re.compile(r'^\s*PRAGMA\b', re.IGNORECASE)


@contextmanager
def request_reads() -> Iterator[None]:
    """The reads of PostgreSQL within this block (one web request) answered once each (see above)."""
    token = _REQUEST_READS.set({})
    try:
        yield
    finally:
        _REQUEST_READS.reset(token)


# Whether the table of the schema named has an index on its rowid column.
ROWID_INDEXED = ("SELECT EXISTS (SELECT 1 FROM pg_index x JOIN pg_class t ON t.oid = x.indrelid "
                 "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = x.indkey[0] "
                 "WHERE t.relnamespace = to_regnamespace(current_schema()) AND t.relname = %s AND a.attname = 'rowid')")
# The tables of the schema with a rowid column and no index on it (made before ROWID_INDEX_PREFIX), largest first.
ROWID_UNINDEXED = ("SELECT t.relname FROM pg_class t JOIN pg_attribute a ON a.attrelid = t.oid AND a.attname = 'rowid' "
                   "AND NOT a.attisdropped WHERE t.relnamespace = to_regnamespace(current_schema()) AND t.relkind = 'r' "
                   "AND NOT EXISTS (SELECT 1 FROM pg_index x WHERE x.indrelid = t.oid AND x.indkey[0] = a.attnum AND x.indisvalid) "
                   "ORDER BY t.reltuples DESC")


def _forget_request_reads() -> None:
    memo = _REQUEST_READS.get()
    if memo:
        memo.clear()


def _memo_key(connection: Any, sql: str, parameters: Any) -> Any:
    if isinstance(parameters, dict):
        return (type(connection).__name__, connection._schema, sql, tuple(sorted(parameters.items())))
    return (type(connection).__name__, connection._schema, sql, tuple(parameters or ()))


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


# A condition of SQLite that is the number 0 or 1 (WHERE 0, … AND 1), where PostgreSQL wants a truth value.
_NUMBER_CONDITION = re.compile(r'\b(WHERE|AND|OR|ON|HAVING|WHEN|NOT)(\s+)([01])\b(?=\s*(?:$|\)|;|AND\b|OR\b|GROUP\b|ORDER\b|LIMIT\b|'
                               r'THEN\b|UNION\b|EXCEPT\b|INTERSECT\b))', re.IGNORECASE)
_CONDITION_WORDS = re.compile(r"(?:<>|!=|<=|>=|=|<|>|\bIS\b|\bIN\b|\bLIKE\b|\bILIKE\b|\bBETWEEN\b|\bAND\b|\bOR\b|\bNOT\b|\bEXISTS\b)",
                              re.IGNORECASE)


def _is_condition(expression: str) -> bool:
    """Whether an expression is a condition (SQLite gives it as 1 or 0): a comparison or a logical operator outside
    its parentheses, and no CASE."""
    flat, depth = [], 0
    for character in expression:
        if character == '(':
            depth += 1
            flat.append(' ')
        elif character == ')':
            depth -= 1
            flat.append(' ')
        else:
            flat.append(character if depth == 0 else ' ')
    top = ''.join(flat)
    if not top.strip():
        # (A condition in parentheses: what they hold.)
        inner = expression.strip()
        # (A subquery in parentheses gives what it selects, not a condition.)
        return (inner.startswith('(') and inner.endswith(')') and not re.match(r'\(\s*(SELECT|WITH|VALUES)\b', inner, re.IGNORECASE)
                and _is_condition(inner[1:-1]))
    if re.match(r'\s*(DISTINCT|CASE)\b', top, re.IGNORECASE):
        return False
    if _CONDITION_WORDS.search(top) is not None:
        return True
    coalesced = re.fullmatch(r'\s*COALESCE\s*\((.*)\)\s*', expression, re.IGNORECASE | re.DOTALL)
    if coalesced:
        parts = _split_arguments(coalesced.group(1))
        return len(parts) == 2 and parts[1].strip() in ('0', '1', 'false', 'true') and _is_condition(parts[0])
    return False


def _translate_truth(text: str) -> str:
    """Conditions SQLite takes as numbers: 0 and 1 as conditions, and conditions added up or compared (SUM(a = 1))."""
    text = _NUMBER_CONDITION.sub(lambda match: f"{match.group(1)}{match.group(2)}{'true' if match.group(3) == '1' else 'false'}", text)
    text = re.sub(r'\b(WHERE|AND|OR|ON|HAVING|WHEN|NOT)(\s*)((?:\(\s*)+)([01])((?:\s*\))+)',
                  lambda match: f"{match.group(1)}{match.group(2)}{match.group(3)}{'true' if match.group(4) == '1' else 'false'}{match.group(5)}",
                  text, flags=re.IGNORECASE)
    # A condition taken as false (or true) when it is NULL: COALESCE(<condition>, 0).
    def coalesced(arguments: str) -> str:
        parts = _split_arguments(arguments)
        if len(parts) == 2 and parts[1].strip() in ('0', '1') and _is_condition(parts[0]):
            return f"COALESCE({parts[0]}, {'true' if parts[1].strip() == '1' else 'false'})"
        return f'COALESCE({arguments})'
    if re.search(r'\bCOALESCE\s*\(', text, re.IGNORECASE):
        text = _replace_calls(text, 'COALESCE', coalesced)
    # (SQLite reads CROSS JOIN … ON as a join in that order: PostgreSQL wants JOIN … ON.)
    text = re.sub(r'\bCROSS\s+JOIN\b(?=\s+(?:"(?:[^"]|"")+"|\x00\d+\x00|[\w.$]+)(?:\s+(?:AS\s+)?(?!ON\b)(?:\x00\d+\x00|\w+))?\s+ON\b)',
                  'JOIN', text, flags=re.IGNORECASE)

    def aggregate(name: str) -> Any:
        def rewrite(arguments: str) -> str:
            if _is_condition(arguments):
                return f'{name}(CAST(({arguments}) AS INT))'
            return f'{name}({arguments})'
        return rewrite
    for name in ('SUM', 'AVG'):
        if re.search(rf'\b{name}\s*\(', text, re.IGNORECASE):
            text = _replace_calls(text, name, aggregate(name))
    # A condition the statement gives (SELECT a = b, INSERT … SELECT EXISTS (…)): its number, as SQLite gives it (only
    # what leaves the statement: a condition a subquery selects may be read as one outside).
    head = re.match(r'^(\s*(?:INSERT\s+INTO\s+(?:"(?:[^"]|"")+"|\x00\d+\x00|\w+)(?:\.(?:"(?:[^"]|"")+"|\x00\d+\x00|\w+))?\s*(?:\([^)]*\))?\s*)?SELECT\s+(?:DISTINCT\s+)?)',
                    text, re.IGNORECASE)
    if head:
        rest = text[head.end():]
        depth, end = 0, len(rest)
        for match in re.finditer(r'[()]|\b(?:FROM|WHERE|GROUP|ORDER|LIMIT|UNION|EXCEPT|INTERSECT|HAVING|WINDOW)\b', rest, re.IGNORECASE):
            if match.group(0) == '(':
                depth += 1
            elif match.group(0) == ')':
                depth -= 1
            elif depth == 0:
                end = match.start()
                break
        items = []
        for item in _split_arguments(rest[:end]):
            aliased = re.match(r'^(.*?)(\s+AS\s+(?:\x00\d+\x00|\w+))\s*$', item, re.IGNORECASE | re.DOTALL)
            expression, alias = (aliased.group(1), aliased.group(2)) if aliased else (item, '')
            if expression.strip() and _is_condition(expression):
                item = f'CAST(({expression.strip()}) AS INT){alias}'
            items.append(item)
        if items and any(item.strip() for item in items):
            text = head.group(1) + ', '.join(items) + (' ' + rest[end:] if end < len(rest) else '')
    # A condition assigned to a column (SET flag = EXISTS (…)): its number, as SQLite stores it.
    update = re.match(r'^(\s*UPDATE\s+.*?\bSET\s+)', text, re.IGNORECASE | re.DOTALL)
    if update:
        rest = text[update.end():]
        depth, end = 0, len(rest)
        for match in re.finditer(r'[()]|\b(?:WHERE|FROM|RETURNING)\b', rest, re.IGNORECASE):
            if match.group(0) == '(':
                depth += 1
            elif match.group(0) == ')':
                depth -= 1
            elif depth == 0:
                end = match.start()
                break
        assignments = []
        for assignment in _split_arguments(rest[:end]):
            target, equals, value = assignment.partition('=')
            if equals and _is_condition(value):
                assignment = f'{target.rstrip()} = CAST(({value.strip()}) AS INT)'
            assignments.append(assignment)
        text = update.group(1) + ', '.join(assignments) + (' ' + rest[end:] if end < len(rest) else '')
    return text


_AGGREGATE = re.compile(r'\b(COUNT|SUM|MIN|MAX|AVG|TOTAL|GROUP_CONCAT|string_agg|json_agg|json_object_agg|jsonb_agg|array_agg|'
                        r'bool_and|bool_or|any_value|every)\s*\(|\bOVER\b', re.IGNORECASE)
_SET_OPERATORS = re.compile(r'\b(UNION(?:\s+ALL)?|EXCEPT|INTERSECT)\b', re.IGNORECASE)


def _top_level(text: str, pattern: str) -> list[re.Match]:
    """The matches of ``pattern`` outside parentheses."""
    found, depth = [], 0
    for match in re.finditer(r'[()]|' + pattern, text, re.IGNORECASE):
        if match.group(0) == '(':
            depth += 1
        elif match.group(0) == ')':
            depth -= 1
        elif depth == 0:
            found.append(match)
    return found


def _translate_grouping(text: str, literals: Sequence[str] = ()) -> str:
    """The columns SQLite lets a GROUP BY select without grouping them (it gives the value of one row of the group):
    any_value() in PostgreSQL, in every SELECT of the statement."""
    if not re.search(r'\bGROUP\s+BY\b', text, re.IGNORECASE):
        return text

    def plain(expression: str) -> str:
        return re.sub(r'\s+', ' ', _unmask(expression, list(literals))).strip().casefold()

    def subqueries(segment: str) -> str:
        out, position, depth, start = [], 0, 0, -1
        for index, character in enumerate(segment):
            if character == '(':
                if depth == 0:
                    start = index
                depth += 1
            elif character == ')':
                depth -= 1
                if depth == 0 and start >= 0:
                    inner = segment[start + 1:index]
                    if re.match(r'\s*(SELECT|WITH)\b', inner, re.IGNORECASE):
                        out.append(segment[position:start + 1])
                        out.append(whole(inner))
                        position = index
                    start = -1
        out.append(segment[position:])
        return ''.join(out)

    def one_select(part: str) -> str:
        select = _top_level(part, r'\bSELECT\b')
        group = _top_level(part, r'\bGROUP\s+BY\b')
        if not select or not group:
            return part
        head_end = select[0].end()
        distinct = re.match(r'\s*(DISTINCT|ALL)\s+', part[head_end:], re.IGNORECASE)
        if distinct:
            head_end += distinct.end()
        after = part[head_end:]
        ends = _top_level(after, r'\bFROM\b')
        if not ends:
            return part
        items_text = after[:ends[0].start()]
        group_start = group[0].end()
        group_ends = _top_level(part[group_start:], r'\b(HAVING|ORDER|LIMIT|WINDOW)\b')
        groups = _split_arguments(part[group_start:group_start + (group_ends[0].start() if group_ends else len(part) - group_start)])
        grouped = {plain(expression) for expression in groups}
        # (With a min() or max() it selects, SQLite gives the columns of the row that has that value.)
        chooser = None
        for item in _split_arguments(items_text):
            found = re.search(r'\b(min|max)\s*\(', item, re.IGNORECASE)
            if found:
                depth, end = 1, found.end()
                while end < len(item) and depth:
                    depth += {'(': 1, ')': -1}.get(item[end], 0)
                    end += 1
                argument = item[found.end():end - 1]
                if len(_split_arguments(argument)) == 1:
                    chooser = (argument.strip(), 'DESC' if found.group(1).lower() == 'max' else 'ASC')
                break
        changed = []
        for position, item in enumerate(_split_arguments(items_text), start=1):
            aliased = re.match(r'^(.*?)\s+AS\s+(\x00\d+\x00|\w+)\s*$', item, re.IGNORECASE | re.DOTALL)
            expression, alias = (aliased.group(1).strip(), aliased.group(2)) if aliased else (item.strip(), None)
            column = re.fullmatch(r'(?:(?:\x00\d+\x00|\w+)\.)?(\x00\d+\x00|\w+)', expression)
            if (not expression or _AGGREGATE.search(expression) or str(position) in grouped
                    or plain(expression) in grouped or (alias and plain(alias) in grouped)
                    or (column and plain(column.group(1)) in grouped and '.' not in expression)
                    or re.fullmatch(r"\*|\w+\.\*|\x00\d+\x00|-?\d+(\.\d+)?|\?|NULL|TRUE|FALSE", expression, re.IGNORECASE)):
                changed.append(item)
                continue
            name = alias or (column.group(1) if column else None)
            value = (f'(array_agg({expression} ORDER BY {chooser[0]} {chooser[1]} NULLS LAST))[1]' if chooser
                     else f'any_value({expression})')
            changed.append(value + (f' AS {name}' if name else ''))
        return part[:head_end] + ' ' + ', '.join(changed) + ' ' + after[ends[0].start():]

    def whole(segment: str) -> str:
        segment = subqueries(segment)
        operators = _top_level(segment, _SET_OPERATORS.pattern)
        if not operators:
            return one_select(segment)
        pieces, position = [], 0
        for match in operators:
            pieces.append(one_select(segment[position:match.start()]))
            pieces.append(match.group(0))
            position = match.end()
        pieces.append(one_select(segment[position:]))
        return ' '.join(piece.strip() for piece in pieces)

    return whole(text)


def _replace_aggregate(text: str, name: str, aggregate: str, empty: str) -> str:
    """An aggregate of JSON of SQLite (with its FILTER (WHERE …) when it has one) as PostgreSQL's, as text, and the
    empty document SQLite gives for no row."""
    pattern = re.compile(rf'\b{name}\s*\(', re.IGNORECASE)
    out, position = [], 0
    while (match := pattern.search(text, position)) is not None:
        depth, end = 1, match.end()
        while end < len(text) and depth:
            depth += {'(': 1, ')': -1}.get(text[end], 0)
            end += 1
        arguments, after = text[match.end():end - 1], end
        clause = ''
        given = re.match(r'\s*FILTER\s*\(', text[end:], re.IGNORECASE)
        if given:
            depth, after = 1, end + given.end()
            while after < len(text) and depth:
                depth += {'(': 1, ')': -1}.get(text[after], 0)
                after += 1
            clause = ' ' + text[end:after].strip()
        out.append(text[position:match.start()])
        out.append(f'COALESCE(CAST({aggregate}({arguments}){clause} AS TEXT), {empty})')
        position = after
    out.append(text[position:])
    return ''.join(out)


def _translate_json(text: str) -> str:
    """The JSON functions of SQLite (documents kept as text) on PostgreSQL's, giving the same values and texts."""
    if 'json' not in text.lower():
        return text

    def json_set(arguments: str) -> str:
        parts = _split_arguments(arguments)
        document = f'CAST({parts[0]} AS jsonb)'
        for path, value in zip(parts[1::2], parts[2::2]):
            given = re.fullmatch(r'json\s*\((.*)\)', value.strip(), re.IGNORECASE | re.DOTALL)
            if given:
                value = f'CAST({given.group(1)} AS jsonb)'
            elif re.fullmatch(r'-?\d+(\.\d+)?', value.strip()):
                value = f'to_jsonb({value.strip()})'
            elif value.strip().upper() == 'NULL':
                value = "'null'::jsonb"
            else:
                value = f'to_jsonb(CAST({value} AS TEXT))'
            document = f'jsonb_set({document}, sqlite_json_path(CAST({path} AS TEXT)), {value}, true)'
        return f'CAST({document} AS TEXT)'
    text = _replace_calls(text, 'json_set', json_set)
    # A column whose name ends in _jsonb holds documents already read (jsonb() of both databases): several values are taken
    # from each without reading its text again.
    def json_extract(arguments: str) -> str:
        document, path = _split_arguments(arguments)[:2]
        read = re.fullmatch(r'\s*(?:\w+\.)?\w+_jsonb\s*', document) is not None
        return f"sqlite_json_extract({document if read else f'CAST({document} AS TEXT)'}, CAST({path} AS TEXT))"
    text = _replace_calls(text, 'jsonb', lambda arguments: f'CAST({arguments} AS jsonb)')
    text = _replace_calls(text, 'json_extract', json_extract)
    # (A number when the key is missing: the text SQLite compares it as, PostgreSQL's value being a text.)
    text = re.sub(r'(COALESCE\s*\(\s*sqlite_json_extract\((?:[^()]|\([^()]*\))*\)\s*,\s*)(-?\d+(?:\.\d+)?)(\s*\))',
                  r"\1'\2'\3", text, flags=re.IGNORECASE)
    text = _replace_calls(text, 'json_each', lambda arguments: f'sqlite_json_each(CAST({arguments} AS TEXT))')
    text = _replace_calls(text, 'json_remove', lambda arguments: (
        'sqlite_json_remove(' + ', '.join(f'CAST({part} AS TEXT)' for part in _split_arguments(arguments)) + ')'))
    text = _replace_calls(text, 'json_patch', lambda arguments: (
        'sqlite_json_patch(' + ', '.join(f'CAST({part} AS TEXT)' for part in _split_arguments(arguments)) + ')'))
    text = _replace_calls(text, 'json_object', lambda arguments: f'CAST(json_build_object({arguments}) AS TEXT)')
    text = _replace_aggregate(text, 'json_group_array', 'json_agg', "'[]'")
    text = _replace_aggregate(text, 'json_group_object', 'json_object_agg', "'{}'")
    text = _replace_calls(text, 'json', lambda arguments: f'CAST(CAST({arguments} AS jsonb) AS TEXT)')
    return text


def _with_text_literal(name: str, literals: Sequence[str]) -> Any:
    """COALESCE or NULLIF with a text literal among its arguments (COALESCE(points, '')): the others as text, so that a
    column of numbers meets the text as SQLite lets it (a column of text is unchanged)."""
    def rewrite(arguments: str) -> str:
        parts = _split_arguments(arguments)
        texts = [part for part in parts if (token := re.fullmatch(r'\x00(\d+)\x00', part.strip()))
                 and literals[int(token.group(1))].startswith("'")]
        if not texts or len(texts) == len(parts):
            return f'{name}({arguments})'
        return f'{name}(' + ', '.join(part if part in texts or re.fullmatch(r'(?i)NULL', part.strip())
                                       else f'CAST({part} AS TEXT)' for part in parts) + ')'
    return rewrite


def _translate_functions(text: str, literals: Sequence[str] = ()) -> str:
    text = re.sub(r'\bIFNULL\s*\(', 'COALESCE(', text, flags=re.IGNORECASE)
    if literals and re.search(r'\b(COALESCE|NULLIF)\s*\(', text, re.IGNORECASE):
        text = _replace_calls(text, 'COALESCE', _with_text_literal('COALESCE', literals))
        text = _replace_calls(text, 'NULLIF', _with_text_literal('NULLIF', literals))
    text = re.sub(r'(?<!\bNOT)\s+LIKE\s+', ' ILIKE ', text, flags=re.IGNORECASE)
    text = re.sub(r'\bNOT\s+LIKE\s+', 'NOT ILIKE ', text, flags=re.IGNORECASE)
    # (A pattern with the plain collation: see instr below.)
    text = re.sub(r'\bILIKE\s+(\?|\x00\d+\x00)', r'ILIKE \1 COLLATE "default"', text, flags=re.IGNORECASE)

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
    def julianday(arguments: str) -> str:
        parts = _split_arguments(arguments)
        # (Modifiers such as 'localtime' change nothing PostgreSQL needs: its timestamps keep their zone.)
        return f'sqlite_julianday(CAST({parts[0]} AS TEXT))'
    text = _replace_calls(text, 'julianday', julianday)
    # (Substring searches with the plain collation: a column COLLATE NOCASE has a nondeterministic one, which
    # PostgreSQL does not search in.)
    def instr(arguments: str) -> str:
        parts = _split_arguments(arguments)
        if len(parts) != 2:
            return f'strpos({arguments})'
        return f'strpos(CAST({parts[0]} AS TEXT) COLLATE "default", CAST({parts[1]} AS TEXT))'
    text = _replace_calls(text, 'instr', instr)

    def substr(arguments: str) -> str:
        parts = _split_arguments(arguments)
        if len(parts) == 2 and parts[1].strip().startswith('-'):
            return f'right(CAST({parts[0]} AS TEXT), {parts[1].strip()[1:]})'
        return f'substr({arguments})'
    text = _replace_calls(text, 'substr', substr)
    text = _replace_calls(text, 'TOTAL', lambda arguments: f'CAST(COALESCE(SUM({arguments}), 0) AS DOUBLE PRECISION)')
    text = _translate_json(text)
    text = _translate_truth(text)
    # The storage class of a value, from its type in PostgreSQL (each column holds one).
    text = _replace_calls(text, 'typeof', lambda arguments: (
        f"(CASE WHEN ({arguments}) IS NULL THEN 'null' "
        f"WHEN pg_typeof({arguments})::text IN ('bigint', 'integer', 'smallint', 'boolean') THEN 'integer' "
        f"WHEN pg_typeof({arguments})::text IN ('double precision', 'real', 'numeric') THEN 'real' "
        f"WHEN pg_typeof({arguments})::text = 'bytea' THEN 'blob' ELSE 'text' END)"))

    def scalar(name: str, many: str) -> Any:
        def rewrite(arguments: str) -> str:
            return f'{many}({arguments})' if len(_split_arguments(arguments)) > 1 else f'{name}({arguments})'
        return rewrite
    text = _replace_calls(text, 'max', scalar('max', 'GREATEST'))
    text = _replace_calls(text, 'min', scalar('min', 'LEAST'))
    text = re.sub(r'\bIS\s+NOT\s+\?', 'IS DISTINCT FROM ?', text, flags=re.IGNORECASE)
    text = re.sub(r'\bIS\s+\?', 'IS NOT DISTINCT FROM ?', text, flags=re.IGNORECASE)
    text = re.sub(r'\bLIMIT\s+-1\b', 'LIMIT ALL', text, flags=re.IGNORECASE)
    text = re.sub(r'\bNOT\s+INDEXED\b|\bINDEXED\s+BY\s+(?:\x00\d+\x00|\w+)', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\bAS\s+INTEGER\s*\)', 'AS BIGINT)', text, flags=re.IGNORECASE)
    text = re.sub(r'\bAS\s+REAL\s*\)', 'AS DOUBLE PRECISION)', text, flags=re.IGNORECASE)
    text = re.sub(r'\bUPDATE\s+OR\s+IGNORE\b', 'UPDATE', text, flags=re.IGNORECASE)

    def date(arguments: str) -> str:
        parts = _split_arguments(arguments)
        return f'left(CAST({parts[0]} AS TEXT), 10)' if len(parts) == 1 else f'date({arguments})'
    text = _replace_calls(text, 'date', date)

    def datetime_(arguments: str) -> str:
        parts = _split_arguments(arguments)
        if len(parts) == 1 and not re.fullmatch(r'\s*\x00\d+\x00\s*', parts[0]):
            # (SQLite's datetime(x): 'YYYY-MM-DD HH:MM:SS' in UTC, see sqlite_datetime.)
            return f'sqlite_datetime(CAST({parts[0]} AS TEXT))'
        return f'datetime({arguments})'
    text = _replace_calls(text, 'datetime', datetime_)
    return text


_CONSTRAINT_WORDS = r'(?:NOT|NULL|DEFAULT|PRIMARY|UNIQUE|CHECK|REFERENCES|COLLATE|CONSTRAINT|GENERATED)'
_TABLE_CONSTRAINT = re.compile(r'^\s*(PRIMARY|UNIQUE|FOREIGN|CHECK|CONSTRAINT)\b', re.IGNORECASE)
_UNTYPED_COLUMN = re.compile(rf'^(\s*(?:\x00\d+\x00|\w+))(\s*$|\s+{_CONSTRAINT_WORDS}\b)', re.IGNORECASE)


ROWID_COLUMN = '"rowid"'
# The index of that rowid column (a lookup by rowid is a seek in SQLite, a scan of the table without it). It is the
# application's own: SQLite has none, so sqlite_master, PRAGMA index_list and the packages do not show it.
ROWID_INDEX_PREFIX = 'dta_rowid_'
_CREATE_TABLE = re.compile(r'^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?("(?:[^"]|"")+"|[\w.]+)', re.IGNORECASE)
# A plain INSERT of placeholders, which executemany sends with COPY when it has at least FAST_INSERT_ROWS rows.
_PLAIN_INSERT = re.compile(r'^\s*INSERT\s+INTO\s+((?:"(?:[^"]|"")+"|\w+)(?:\.(?:"(?:[^"]|"")+"|\w+))?)\s*\(([^)]*)\)\s*VALUES\s*\(\s*\?(?:\s*,\s*\?)*\s*\)\s*;?\s*$',
                           re.IGNORECASE)
FAST_INSERT_ROWS = 20
# A CREATE TABLE … AS SELECT, which gets its rowid column after it is made.
_CREATE_AS = re.compile(r'^\s*CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?("[^"]+"|[\w.]+)\s+AS\b', re.IGNORECASE)

# A temporary table whose name ends so is read once and never by rowid: it gets none, which would write it again.
READ_ONCE_SUFFIX = '_once'


def _has_rowid_alias(definitions: list[str], literals: Sequence[str] = ()) -> bool:
    """Whether a table has its own rowid: an INTEGER PRIMARY KEY of one column (or a rowid column already)."""
    for definition in definitions:
        if re.match(r'^\s*(?:\x00\d+\x00|\w+)\s+INTEGER\s+PRIMARY\s+KEY\b', definition, re.IGNORECASE):
            return True
        if re.match(r'^\s*"?rowid"?\s', _unmask(definition, list(literals)), re.IGNORECASE):
            return True
    table_key = next((re.match(r'^\s*PRIMARY\s+KEY\s*\((.*)\)', definition, re.IGNORECASE) for definition in definitions
                      if re.match(r'^\s*PRIMARY\s+KEY\s*\(', definition, re.IGNORECASE)), None)
    if table_key and len(_split_arguments(table_key.group(1))) == 1:
        name = table_key.group(1).strip()
        return any(re.match(rf'^\s*{re.escape(name)}\s+INTEGER\b', definition, re.IGNORECASE) for definition in definitions)
    return False


def _typed_columns(text: str, literals: Sequence[str] = ()) -> str:
    """The columns SQLite keeps without a type (any value in them) as TEXT columns: PostgreSQL wants a type."""
    create = re.match(r'^(\s*CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:\x00\d+\x00|[\w.]+)\s*\()(.*)(\)[^)]*)$',
                      text, re.IGNORECASE | re.DOTALL)
    if create:
        definitions = _split_arguments(create.group(2))
        fixed = [definition if _TABLE_CONSTRAINT.match(definition) else _UNTYPED_COLUMN.sub(r'\1 TEXT\2', definition, count=1)
                 for definition in definitions]
        if not _has_rowid_alias(fixed, literals):
            # (SQLite numbers the rows of a table without an INTEGER PRIMARY KEY of its own: its rowid, kept here.)
            fixed.append(f'{ROWID_COLUMN} BIGINT GENERATED BY DEFAULT AS IDENTITY')
        return create.group(1) + ', '.join(part.strip() for part in fixed) + create.group(3)
    added = re.match(r'^(\s*ALTER\s+TABLE\s+(?:\x00\d+\x00|[\w.]+)\s+ADD\s+(?:COLUMN\s+)?)(.*)$', text, re.IGNORECASE | re.DOTALL)
    if added:
        return added.group(1) + _UNTYPED_COLUMN.sub(r'\1 TEXT\2', added.group(2), count=1)
    return text


def _top_level_order_by(text: str) -> int:
    """Where the ORDER BY of the statement itself starts (not one inside parentheses), or -1."""
    depth, found = 0, -1
    for match in re.finditer(r'[()]|\bORDER\s+BY\b', text, re.IGNORECASE):
        token = match.group(0)
        if token == '(':
            depth += 1
        elif token == ')':
            depth -= 1
        elif depth == 0:
            found = match.start()
    return found


def _distinct_with_collated_order(text: str, literals: Sequence[str] = ()) -> str:
    """``SELECT DISTINCT … ORDER BY x COLLATE NOCASE``: PostgreSQL orders a DISTINCT only by what it selects, so the
    DISTINCT is made inside and ordered outside (column names without their table)."""
    if not re.match(r'^\s*SELECT\s+DISTINCT\b', text, re.IGNORECASE):
        return text
    at = _top_level_order_by(text)
    if at < 0:
        return text
    order = text[at:]
    if not re.search(r'\bCOLLATE\b|\(', order, re.IGNORECASE):
        return text
    limit = re.search(r'\b(LIMIT|OFFSET)\b', order, re.IGNORECASE)
    tail = order[limit.start():] if limit else ''
    order = order[:limit.start()] if limit else order
    inner = text[:at].rstrip()
    # What it orders by, said with the names of what it selects (an expression it selects, by its name outside).
    head = re.match(r'^\s*SELECT\s+DISTINCT\s+', inner, re.IGNORECASE)
    depth, end = 0, -1
    for match in re.finditer(r'[()]|\bFROM\b', inner[head.end():], re.IGNORECASE):
        if match.group(0) == '(':
            depth += 1
        elif match.group(0) == ')':
            depth -= 1
        elif depth == 0:
            end = head.end() + match.start()
            break
    if end > 0:
        items, named = _split_arguments(inner[head.end():end]), []
        for index, item in enumerate(items):
            aliased = re.match(r'^(.*?)\s+AS\s+(\x00\d+\x00|\w+)\s*$', item, re.IGNORECASE | re.DOTALL)
            if aliased:
                named.append((aliased.group(1).strip(), aliased.group(2)))
            elif not re.fullmatch(r'(?:\w+\.)?(?:\x00\d+\x00|\w+)|\*|\w+\.\*', item.strip()):
                alias = f'__distinct_{index + 1}'
                items[index] = f'{item} AS {alias}'
                named.append((item.strip(), alias))
        inner = inner[:head.end()] + ', '.join(items) + ' ' + inner[end:]
        # (Compared as written: each quoted name is a token of its own in the masked text.)
        plain = _unmask(order, list(literals))
        for expression, alias in sorted(named, key=lambda pair: len(pair[0]), reverse=True):
            plain = plain.replace(_unmask(expression, list(literals)), _unmask(alias, list(literals)))
        order, _order_literals = _mask(plain)
        order = re.sub(r'\x00(\d+)\x00', lambda match: _order_literals[int(match.group(1))], order) if '\x00' in order else order
    order = re.sub(r'\b\w+\.(?=(?:\x00\d+\x00|\w))', '', order)
    return f'SELECT * FROM ({inner}) AS _distinct_rows {order.strip()} {tail}'.rstrip()


def _translate_ddl(text: str, literals: Sequence[str] = ()) -> str:
    text = _typed_columns(text, literals)
    text = re.sub(r'\bINTEGER\s+PRIMARY\s+KEY(\s+AUTOINCREMENT)?', 'BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY',
                  text, flags=re.IGNORECASE)
    text = re.sub(r'\bINTEGER\b', 'BIGINT', text, flags=re.IGNORECASE)
    text = re.sub(r'\bREAL\b', 'DOUBLE PRECISION', text, flags=re.IGNORECASE)
    text = re.sub(r'\bBLOB\b', 'BYTEA', text, flags=re.IGNORECASE)
    text = re.sub(r'\bDEFAULT\s+CURRENT_TIMESTAMP\b', f'DEFAULT ({_SQLITE_NOW_TEXT})', text, flags=re.IGNORECASE)
    text = re.sub(r'\)\s*WITHOUT\s+ROWID', ')', text, flags=re.IGNORECASE)
    # (Foreign keys checked as SQLite checks them, and deferred to the commit as PRAGMA defer_foreign_keys does.)
    text = re.sub(r'(\bREFERENCES\s+(?:"(?:[^"]|"")+"|\x00\d+\x00|[\w.]+)\s*(?:\([^)]*\))?'
                  r'(?:\s+ON\s+(?:DELETE|UPDATE)\s+(?:CASCADE|SET\s+NULL|SET\s+DEFAULT|RESTRICT|NO\s+ACTION))*)'
                  r'(?!\s+(?:NOT\s+)?DEFERRABLE)', r'\1 DEFERRABLE INITIALLY IMMEDIATE', text, flags=re.IGNORECASE)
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
_PRAGMA_TABLE_INFO = re.compile(r'^\s*PRAGMA\s+(?:(\w+)\.)?table_info\s*\(\s*(?:"((?:[^"]|"")+)"|\'([^\']+)\'|([\w ]+?))\s*\)\s*;?\s*$', re.IGNORECASE)
_PRAGMA = re.compile(r'^\s*PRAGMA\b', re.IGNORECASE)
_INSERT_OR = re.compile(r'^\s*INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO\s+((?:"(?:[^"]|"")+"|\w+)(?:\.(?:"(?:[^"]|"")+"|\w+))?)\s*(\(([^)]*)\))?', re.IGNORECASE)
_DDL = re.compile(r'^\s*(CREATE|ALTER|DROP)\b', re.IGNORECASE)

# (The catalog of PostgreSQL itself, not information_schema: its views read every schema and are slow with many.)
# (relname as it is, not cast: a condition on the name of a table reaches the index of the catalog.)
_MASTER_TABLES = ("SELECT 'table' AS type, c.relname AS name, c.relname AS tbl_name, NULL::text AS sql "
                  "FROM pg_class c WHERE c.relnamespace = to_regnamespace(current_schema()) AND c.relkind IN ('r', 'p') "
                  "AND c.relname NOT IN ('_workspace_store', '_sqlite_ddl', '_control_store')")
_MASTER_VIEWS = ("SELECT 'view', c.relname, c.relname, NULL FROM pg_class c "
                 "WHERE c.relnamespace = to_regnamespace(current_schema()) AND c.relkind = 'v'")
# (The index of a PRIMARY KEY or UNIQUE constraint as SQLite lists it: sqlite_autoindex_<table>_<n>, without sql. One
# join with the constraints, not a search of them for each index: a large workspace has 1,800 indexes.)
def _master_indexes(with_sql: bool) -> str:
    return ("SELECT 'index'::text AS type, CASE WHEN i.made THEN 'sqlite_autoindex_' || i.tbl_name || '_' || i.made_number::text "
            "ELSE i.name END AS name, i.tbl_name, " + ("CASE WHEN i.made THEN NULL ELSE pg_get_indexdef(i.oid) END" if with_sql
                                                       else "NULL::text") + " AS sql FROM (SELECT ic.oid, ic.relname::text AS name, "
            "tc.relname::text AS tbl_name, (x.indisprimary OR con.oid IS NOT NULL) AS made, "
            "count(*) FILTER (WHERE x.indisprimary OR con.oid IS NOT NULL) OVER (PARTITION BY x.indrelid ORDER BY x.indexrelid) "
            "AS made_number FROM pg_index x JOIN pg_class ic ON ic.oid = x.indexrelid JOIN pg_class tc ON tc.oid = x.indrelid "
            "LEFT JOIN pg_constraint con ON con.conindid = x.indexrelid AND con.contype = 'u' "
            "WHERE tc.relnamespace = to_regnamespace(current_schema()) "
            f"AND ic.relname NOT LIKE '{ROWID_INDEX_PREFIX}%') AS i")


_MASTER_INDEXES = _master_indexes(True)
SQLITE_MASTER = (f"(SELECT type, name::text AS name, tbl_name::text AS tbl_name, sql FROM ({_MASTER_TABLES} UNION ALL "
                 f"{_MASTER_VIEWS}) AS objects UNION ALL {_MASTER_INDEXES}) AS sqlite_master")
# Only its tables (and views), or only its indexes, when the SQL asks for one type of object.
SQLITE_MASTER_TABLES = f"({_MASTER_TABLES} UNION ALL {_MASTER_VIEWS}) AS sqlite_master"
SQLITE_MASTER_INDEXES = f"({_MASTER_INDEXES}) AS sqlite_master"
# (Without the CREATE INDEX of each index when the SQL does not read it.)
_MASTER_INDEXES_NO_SQL = _master_indexes(False)
SQLITE_MASTER_NO_SQL = (f"(SELECT type, name::text AS name, tbl_name::text AS tbl_name, sql FROM ({_MASTER_TABLES} UNION ALL "
                        f"{_MASTER_VIEWS}) AS objects UNION ALL {_MASTER_INDEXES_NO_SQL}) AS sqlite_master")
SQLITE_MASTER_INDEXES_NO_SQL = f"({_MASTER_INDEXES_NO_SQL}) AS sqlite_master"


def _master_for(sql: str) -> str:
    """The catalog a statement on sqlite_master needs: its tables only (type = 'table'), its indexes only, or all."""
    wants_tables = re.search(r"\btype\s*(=\s*'table'|IN\s*\(\s*'table'\s*(,\s*'view'\s*)?\))", sql, re.IGNORECASE)
    wants_indexes = re.search(r"\btype\s*=\s*'index'", sql, re.IGNORECASE)
    reads_sql = re.search(r'\bsql\b|\*', sql.split('sqlite_master', 1)[0], re.IGNORECASE) or re.search(
        r'\bsql\b', sql.split('sqlite_master', 1)[-1], re.IGNORECASE)
    if wants_tables and "'index'" not in sql.lower():
        return SQLITE_MASTER_TABLES
    if wants_indexes and "'table'" not in sql.lower():
        return SQLITE_MASTER_INDEXES if reads_sql else SQLITE_MASTER_INDEXES_NO_SQL
    return SQLITE_MASTER if reads_sql else SQLITE_MASTER_NO_SQL


def regclass(table: str, temporary: bool = False) -> str:
    """The relation a name means, as SQLite resolves it (a TEMP table of the connection first), as SQL."""
    name = '"' + table.strip('"').replace('"', '""') + '"'
    target = f'pg_temp.{name}' if temporary else name
    return "to_regclass('" + target.replace("'", "''") + "')"


def index_list_query(table: str) -> str:
    """``PRAGMA index_list(table)``: seq, name, unique, origin, partial."""
    # (The index of a PRIMARY KEY or UNIQUE constraint named as SQLite names it, sqlite_autoindex_<table>_<n>.)
    return ("SELECT (row_number() OVER (ORDER BY ic.relname)) - 1 AS seq, "
            "CASE WHEN x.indisprimary OR con.oid IS NOT NULL THEN 'sqlite_autoindex_' || tc.relname || '_' || "
            "(row_number() OVER (PARTITION BY (x.indisprimary OR con.oid IS NOT NULL) ORDER BY x.indexrelid))::text "
            "ELSE ic.relname::text END AS name, "
            "CASE WHEN x.indisunique THEN 1 ELSE 0 END AS \"unique\", "
            "CASE WHEN x.indisprimary THEN 'pk' WHEN con.oid IS NOT NULL THEN 'u' ELSE 'c' END AS origin, "
            "CASE WHEN x.indpred IS NOT NULL THEN 1 ELSE 0 END AS partial FROM pg_index x "
            "JOIN pg_class ic ON ic.oid = x.indexrelid JOIN pg_class tc ON tc.oid = x.indrelid "
            "LEFT JOIN pg_constraint con ON con.conindid = x.indexrelid "
            f"AND con.contype = 'u' WHERE x.indrelid = {regclass(table)} AND ic.relname NOT LIKE '{ROWID_INDEX_PREFIX}%' "
            "ORDER BY ic.relname")


def index_info_query(index: str) -> str:
    """``PRAGMA index_info(index)``: seqno, cid, name (sqlite_autoindex_<table>_<n>: the n-th index of a constraint of
    the table, as index_list names it)."""
    automatic = re.fullmatch(r'sqlite_autoindex_(.+)_(\d+)', index)
    chosen = (f"(SELECT x2.indexrelid FROM pg_index x2 WHERE x2.indrelid = {regclass(automatic.group(1))} AND (x2.indisprimary "
              "OR EXISTS (SELECT 1 FROM pg_constraint con WHERE con.conindid = x2.indexrelid AND con.contype = 'u')) "
              f"ORDER BY x2.indexrelid LIMIT 1 OFFSET {int(automatic.group(2)) - 1})") if automatic else regclass(index)
    return ("SELECT (k.ord - 1)::int AS seqno, (a.attnum - 1)::int AS cid, a.attname::text AS name FROM pg_index x "
            "CROSS JOIN LATERAL unnest(x.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord) "
            "LEFT JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = k.attnum "
            f"WHERE x.indexrelid = {chosen} ORDER BY k.ord")


_PRAGMA_INDEXES = re.compile(r'^\s*PRAGMA\s+(?:\w+\.)?(index_list|index_info|index_xinfo)\s*\(\s*(?:"((?:[^"]|"")+)"|\'([^\']+)\'|([\w ]+?))\s*\)\s*;?\s*$', re.IGNORECASE)
_PRAGMA_DEFER = re.compile(r'^\s*PRAGMA\s+defer_foreign_keys\s*=\s*(\w+)\s*;?\s*$', re.IGNORECASE)
_PRAGMA_FOREIGN_KEY_CHECK = re.compile(r'^\s*PRAGMA\s+(?:\w+\.)?foreign_key_check\b', re.IGNORECASE)
# What the code of SQLite does with sqlite_sequence (the numbers of the AUTOINCREMENT ids), on the identity sequences.
_SEQUENCE_READ = re.compile(r"^\s*SELECT\s+seq\s+FROM\s+sqlite_sequence\s+WHERE\s+name\s*=\s*(?:'([^']+)'|\?)\s*;?\s*$", re.IGNORECASE)
_SEQUENCE_RAISE = re.compile(r"^\s*UPDATE\s+sqlite_sequence\s+SET\s+seq\s*=\s*MAX\s*\(\s*seq\s*,\s*\?\s*\)\s+WHERE\s+name\s*=\s*'([^']+)'\s*;?\s*$", re.IGNORECASE)
_SEQUENCE_DELETE = re.compile(r"^\s*DELETE\s+FROM\s+sqlite_sequence\b", re.IGNORECASE)
_SEQUENCE_SET = re.compile(r"^\s*INSERT\s+(?:OR\s+REPLACE\s+)?INTO\s+sqlite_sequence\s*\(\s*name\s*,\s*seq\s*\)\s*VALUES\s*\(\s*'([^']+)'\s*,\s*\?\s*\)\s*;?\s*$", re.IGNORECASE)


def forget_schema(schema: str) -> None:
    """Forget what this process knows of a schema (made, its tables): it was dropped."""
    with _CATALOG_GUARD:
        _READY_SCHEMAS.discard(schema)
        for key in [key for key in _TABLES if key[0] == schema]:
            _TABLES.pop(key, None)
        for key in [key for key in _ROWIDS if key[0] == schema]:
            _ROWIDS.pop(key, None)
        for key in [key for key in _TABLE_INFOS if key[0] == schema]:
            _TABLE_INFOS.pop(key, None)
        _RELATIONS.pop(schema, None)


def table_info_query(table: str, temporary: bool = False) -> str:
    """``PRAGMA table_info(table)`` as a query of the catalog: cid, name, type, notnull, dflt_value, pk (not the rowid
    column, which SQLite does not list)."""
    return ("SELECT (row_number() OVER (ORDER BY a.attnum)) - 1 AS cid, a.attname::text AS name, "
            "upper(format_type(a.atttypid, NULL)) AS type, CASE WHEN a.attnotnull THEN 1 ELSE 0 END AS notnull, "
            "pg_get_expr(d.adbin, d.adrelid) AS dflt_value, COALESCE(array_position(i.indkey::int2[], a.attnum) + 1 - array_lower(i.indkey::int2[], 1), 0) AS pk "
            "FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
            "LEFT JOIN pg_index i ON i.indrelid = a.attrelid AND i.indisprimary "
            f"WHERE a.attrelid = {regclass(table, temporary)} AND a.attnum > 0 AND NOT a.attisdropped "
            "AND a.attname <> 'rowid' ORDER BY a.attnum")


_NUMBER_TYPES = frozenset({'bigint', 'integer', 'smallint', 'double precision', 'real', 'numeric'})


def fit_value(value: Any, kind: str) -> Any:
    """A value as SQLite takes it in a column of PostgreSQL type ``kind``, for COPY: a whole float in a column of
    integers as an integer, an empty text in a column of numbers as NULL, NaN as NULL."""
    if value is None:
        return None
    if isinstance(value, float) and value != value:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, memoryview):
        return bytes(value)
    if kind in _NUMBER_TYPES:
        if isinstance(value, str) and not value.strip():
            return None
        if kind in ('bigint', 'integer', 'smallint') and isinstance(value, float) and value.is_integer():
            return int(value)
    return value


def _mask(sql: str) -> tuple[str, list[str]]:
    """The statement with each quoted literal or identifier replaced by a token, so translations never touch them."""
    literals: list[str] = []

    def token(match: Any) -> str:
        literals.append(match.group(0))
        return f'\x00{len(literals) - 1}\x00'
    return _QUOTED.sub(token, sql), literals


def _unmask(text: str, literals: list[str]) -> str:
    return re.sub(r'\x00(\d+)\x00', lambda match: literals[int(match.group(1))], text)


@lru_cache(maxsize=8192)
def translate(sql: str) -> str:
    """A statement of SQLite in the SQL of PostgreSQL (parameters left as ``?``; see PortableConnection)."""
    if match := _PRAGMA_TABLE_INFO.match(sql):
        name = (match.group(2) or '').replace('""', '"') or match.group(3) or (match.group(4) or '').strip()
        return table_info_query(name, temporary=str(match.group(1) or '').lower() == 'temp')
    if _PRAGMA.match(sql):
        return ''
    text, literals = _mask(sql)
    text = _translate_functions(text, literals)
    text = _translate_grouping(text, literals)
    text = re.sub(r'\bdatetime\s*\(\s*\x00(\d+)\x00\s*\)',
                  lambda match: _SQLITE_NOW_TEXT if literals[int(match.group(1))].lower() == "'now'"
                  else f"replace(left({literals[int(match.group(1))]}, 19), 'T', ' ')", text, flags=re.IGNORECASE)
    if not _DDL.match(text):
        # (CURRENT_TIMESTAMP outside a DEFAULT: the text SQLite writes, as the columns keep it.)
        text = re.sub(r'\bCURRENT_TIMESTAMP\b', _SQLITE_NOW_TEXT, text, flags=re.IGNORECASE)
    text = _distinct_with_collated_order(text, literals)
    if re.search(r'\bsqlite_master\b', text, re.IGNORECASE):
        master = _master_for(sql)
        text = re.sub(r'\bsqlite_master\b', lambda _match: master, text, flags=re.IGNORECASE)
    # Blob literals (X'00ff') are bytes, not the bit strings PostgreSQL reads in them.
    text = re.sub(r"(?<![\w\x00])[xX]\x00(\d+)\x00", lambda match: f"decode({literals[int(match.group(1))]}, 'hex')", text)
    if _DDL.match(text):
        text = _translate_ddl(text, literals)
    return _unmask(text, literals)


# ---------------------------------------------------------------------------------------------------------------------

def _raise_as_sqlite(exc: Exception) -> None:
    import psycopg
    message = str(exc).strip().split('\n')[0]
    if isinstance(exc, psycopg.IntegrityError):
        raise sqlite3.IntegrityError(message) from exc
    if isinstance(exc, psycopg.errors.QueryCanceled) and 'user request' in message:
        raise sqlite3.OperationalError('interrupted') from exc
    if isinstance(exc, (psycopg.errors.LockNotAvailable, psycopg.errors.DeadlockDetected)):
        # (As SQLite says it when its writer does not finish in time: the code that waits and tries again knows it.)
        raise sqlite3.OperationalError('database is locked') from exc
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
        _numbers_as_sqlite(connection)
        self._schema_set = False
        # (Read by the code of SQLite; rows are always PortableRow.)
        self.row_factory = None
        self.isolation_level = ''

    # -- what sqlite3 code calls -----------------------------------------------------------------------------------
    def configure_workspace_write_coordinator(self, *_args: Any) -> None:
        """(The coordination of the writers of a SQLite file: PostgreSQL needs none.)"""

    def create_function(self, *_args: Any, **_kwargs: Any) -> None:
        raise sqlite3.NotSupportedError('Functions written in Python run only on SQLite.')

    def set_progress_handler(self, handler: Any, _instructions: int = 0) -> None:
        """As SQLite's: a statement stops (``interrupted``) once ``handler`` answers true, asked every quarter of a
        second while it runs."""
        self._progress_handler = handler

    def _watch_progress(self) -> Any:
        handler = getattr(self, '_progress_handler', None)
        if handler is None:
            return None
        import threading
        stop = threading.Event()
        connection = self._connection

        def watch() -> None:
            while not stop.wait(0.25):
                try:
                    if handler():
                        connection.cancel()
                        return
                except Exception:  # noqa: BLE001 - a handler that fails stops nothing
                    return
        threading.Thread(target=watch, name='portable-progress', daemon=True).start()
        return stop

    def execute(self, sql: str, parameters: Any = ()) -> PortableCursor:
        memo = _REQUEST_READS.get()
        if memo is None:
            return self._run(sql, parameters)
        if not _MEMO_READ.match(sql):
            if _PRAGMA_ANY.match(sql) or self._creates_what_is_there(sql):
                # (The settings of a connection, or a table or index made if missing that is there: nothing the request
                # read changes.)
                return self._run(sql, parameters)
            # (A write, or a statement that may be one: what the request read may have changed.)
            self._dirty = True
            memo.clear()
            return self._run(sql, parameters)
        if getattr(self, '_dirty', False) or _VOLATILE_READ.search(sql):
            return self._run(sql, parameters)
        try:
            key = _memo_key(self, sql, parameters)
            hit = memo.get(key)
        except TypeError:  # (a parameter that cannot be a key: read as it is)
            return self._run(sql, parameters)
        now = time.monotonic()
        if hit is not None and now - hit[0] < READ_MEMO_SECONDS:
            return PortableCursor(rows=list(hit[1]), rowcount=hit[2], description=hit[3])
        cursor = self._run(sql, parameters)
        head = cursor.fetchmany(READ_MEMO_ROWS + 1)
        if len(head) > READ_MEMO_ROWS:
            return _PrefetchedCursor(head, cursor)
        memo[key] = (now, tuple(head), cursor.rowcount, cursor.description)
        return PortableCursor(rows=head, rowcount=cursor.rowcount, description=cursor.description)

    def _index_rowid(self, table: str) -> None:
        """The index of the rowid column of a table just made (see ROWID_INDEX_PREFIX), unless it has one."""
        name = table.strip('"').split('.')[-1].replace('""', '"')
        with self._connection.transaction():
            if not self._connection.execute(ROWID_INDEXED, (name,)).fetchone()[0]:
                self._connection.execute(f'CREATE INDEX "{ROWID_INDEX_PREFIX}{uuid.uuid4().hex[:20]}" '
                                         f'ON {table} ({ROWID_COLUMN})')

    def _creates_what_is_there(self, sql: str) -> bool:
        missing = _CREATE_IF_MISSING_SQL.match(sql)
        if missing is None:
            return False
        with _CATALOG_GUARD:
            known = _RELATIONS.get(self._schema)
        return known is not None and missing.group(2).casefold() in known

    def _ended_writes(self) -> None:
        """(Its writes committed or rolled back: the reads of the request made meanwhile are forgotten.)"""
        if getattr(self, '_dirty', False):
            self._dirty = False
            _forget_request_reads()

    def executemany(self, sql: str, seq_of_parameters: Iterable[Any]) -> PortableCursor:
        if _REQUEST_READS.get() is not None:
            self._dirty = True
            _forget_request_reads()
        rows = seq_of_parameters if isinstance(seq_of_parameters, list) else list(seq_of_parameters)
        plain = _PLAIN_INSERT.match(sql)
        if plain and len(rows) >= FAST_INSERT_ROWS and self._fast_insert_allowed(sql):
            copied = self._copy_insert(plain.group(1), [column.strip() for column in _split_arguments(plain.group(2))], rows)
            if copied is not None:
                return PortableCursor(rowcount=copied)
        count = 0
        for parameters in rows:
            cursor = self._run(sql, parameters)
            count += max(0, cursor.rowcount)
        return PortableCursor(rowcount=count)

    def _fast_insert_allowed(self, _sql: str) -> bool:
        return True

    def _column_types(self, table: str) -> dict[str, str]:
        name = table.strip('"').split('.')[-1]
        rows = self._connection.execute(
            f"SELECT a.attname::text, format_type(a.atttypid, NULL) FROM pg_attribute a "
            f"WHERE a.attrelid = {regclass(name)} AND a.attnum > 0 AND NOT a.attisdropped").fetchall()
        return {str(row[0]): str(row[1]) for row in rows}

    def _copy_insert(self, table: str, columns: list[str], rows: list[Any]) -> int | None:
        """Many rows of a plain INSERT at once (COPY), their values as SQLite takes them in its columns (a whole
        float in a column of numbers, an empty text there as NULL, NaN as NULL); None when PostgreSQL refuses one of
        them, so they go one by one."""
        self._ensure_schema()
        names = [column.strip('"').replace('""', '"') for column in columns]
        types = self._column_types(table)
        kinds = [types.get(name, 'text') for name in names]
        fit = fit_value
        quoted = ', '.join('"' + name.replace('"', '""') + '"' for name in names)
        target = table if table.startswith('"') or '.' in table else '"' + table + '"'
        try:
            with self._connection.transaction():
                with self._connection.cursor() as cursor, cursor.copy(f'COPY {target} ({quoted}) FROM STDIN') as copy:
                    for row in rows:
                        values = list(row.values()) if isinstance(row, dict) else list(row)
                        copy.write_row([fit(value, kind) for value, kind in zip(values, kinds)])
        except Exception:  # noqa: BLE001 - one by one, as before, each value as PostgreSQL takes it
            return None
        rowid = self.rowid_column(table)
        if rowid and rowid.casefold() in {name.casefold() for name in names}:
            self._follow_sequence(table, rowid)
        return len(rows)

    def executescript(self, script: str) -> PortableCursor:
        statements = split_statements(script)
        if _REQUEST_READS.get() is not None and not all(self._creates_what_is_there(item) for item in statements):
            self._dirty = True
            _forget_request_reads()
        for statement in statements:
            if type(self) is PortableConnection and self._creates_what_is_there(statement):
                # (The control state makes its tables if missing before each use: those there need no round trip.)
                continue
            self._run(statement, ())
        return PortableCursor(rowcount=0)

    def cursor(self, *_args: Any) -> PortableCursorProxy:
        """A cursor as sqlite3 gives one (pandas and code that executes on a cursor read its rows from it)."""
        return PortableCursorProxy(self)

    def _statement_scope(self) -> Any:
        """Where a statement runs: a savepoint of the transaction of the connection (one that fails leaves it as it was,
        as in SQLite)."""
        return self._connection.transaction()

    def commit(self) -> None:
        try:
            self._connection.commit()
        except Exception as exc:  # noqa: BLE001 - raised as sqlite3's
            _raise_as_sqlite(exc)
        finally:
            self._schema_set = False
            self._ended_writes()

    def rollback(self) -> None:
        try:
            self._connection.rollback()
        finally:
            self._schema_set = False
            self._ended_writes()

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
                    # (One process makes them, the others find them made: see sqlite_functions_version.)
                    self._connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (f'schema-functions:{self._schema}',))
                    version = self._connection.execute(
                        "SELECT CASE WHEN to_regprocedure(%s) IS NOT NULL THEN 1 END", (f'{quoted}.sqlite_functions_version()',)).fetchone()
                    if version[0] is not None:
                        version = self._connection.execute(f'SELECT {quoted}.sqlite_functions_version()').fetchone()
                    if version[0] != SCHEMA_FUNCTIONS_VERSION:
                        self._connection.execute(NOCASE_COLLATION)
                        for function in SCHEMA_FUNCTIONS:
                            self._connection.execute(function)
                with _CATALOG_GUARD:
                    _READY_SCHEMAS.add(self._schema)
            # (Opens the transaction of the connection, its statements each in a savepoint: see _run. Texts of dates
            # without a zone are UTC, as SQLite reads them.)
            # (A statement waits for a lock at most as long as SQLite waits for its writer, never for ever.)
            waits = int(getattr(self, 'lock_wait_ms', 30000))
            cursor = self._connection.execute(f"SET LOCAL search_path TO {quoted}, public; SET LOCAL TimeZone TO 'UTC'; "
                                              f"SET LOCAL lock_timeout = '{waits}ms'; SELECT current_schema()")
            while cursor.description is None and cursor.nextset():
                pass
            if (cursor.fetchone() or [None])[0] != self._schema:
                # A schema dropped since this process made it (another process, an import): made again, so that nothing
                # this connection writes ever lands in another schema.
                forget_schema(self._schema)
                self._connection.rollback()
                return self._ensure_schema()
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
            _RELATIONS.pop(self._schema, None)
            for key in [key for key in _TABLES if key[0] == self._schema]:
                _TABLES.pop(key, None)
            for key in [key for key in _TABLE_INFOS if key[0] == self._schema]:
                _TABLE_INFOS.pop(key, None)
            for key in [key for key in _ROWIDS if key[0] == self._schema]:
                _ROWIDS.pop(key, None)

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

    def rowid_column(self, table: str) -> str | None:
        """What stands for SQLite's rowid of a table: its rowid column, or its INTEGER PRIMARY KEY of one column."""
        name = table.strip('"').split('.')[-1]
        key = (self._schema, '#rowid', name)
        with _CATALOG_GUARD:
            if key in _ROWIDS:
                return _ROWIDS[key]
        rows = self._connection.execute(
            f"SELECT a.attname::text, format_type(a.atttypid, NULL), a.attidentity FROM pg_attribute a "
            f"WHERE a.attrelid = {regclass(name)} AND a.attnum > 0 AND NOT a.attisdropped").fetchall()
        columns = {str(row[0]): (str(row[1]), str(row[2])) for row in rows}
        found = None
        if 'rowid' in columns:
            found = 'rowid'
        else:
            _all, pk = self._table(name)
            if len(pk) == 1 and columns.get(pk[0], ('',))[0] in ('bigint', 'integer', 'smallint'):
                found = pk[0]
        if rows:
            with _CATALOG_GUARD:
                _ROWIDS[key] = found
        return found

    def identity_id(self, table: str) -> bool:
        """Whether the table has a column that stands for SQLite's rowid (Database Management)."""
        return self.rowid_column(table) is not None

    def _rowid(self, statement: str) -> str:
        """SQLite's ``rowid`` as what stands for it in the table the statement reads or writes."""
        masked, literals = _mask(statement)
        if not re.search(r'\browid\b', masked, re.IGNORECASE):
            return statement
        # Each table the statement names, and the alias it gives it: alias.rowid is what stands for the rowid of that
        # table; a bare rowid, that of the first table.
        named = re.finditer(r'\b(?:FROM|JOIN|UPDATE|INTO)\s+(\x00\d+\x00|[\w.$]+)(?:\s+(?:AS\s+)?(?!(?:ON|WHERE|SET|JOIN|LEFT|INNER|CROSS|'
                            r'NATURAL|USING|GROUP|ORDER|LIMIT|VALUES|SELECT|UNION|EXCEPT|INTERSECT|RETURNING|DEFAULT)\b)(\x00\d+\x00|\w+))?',
                            masked, re.IGNORECASE)
        tables: dict[str, str] = {}
        first = None
        for match in named:
            table = _unmask(match.group(1), literals)
            first = first or table
            bare = table.strip('"').split('.')[-1].strip('"')
            tables.setdefault(bare.casefold(), table)
            if match.group(2):
                tables[_unmask(match.group(2), literals).strip('"').casefold()] = table
        if first is None:
            return statement
        known: dict[str, str | None] = {}

        def stands_for(table: str) -> str | None:
            if table not in known:
                known[table] = self.rowid_column(table)
            return known[table]

        def qualified(match: re.Match) -> str:
            alias = _unmask(match.group(1), literals).strip('"')
            table = tables.get(alias.casefold())
            column = stands_for(table) if table else None
            return f'{match.group(1)}."{column}"' if column and column != 'rowid' else match.group(0)
        masked = re.sub(r'(\x00\d+\x00|\b\w+)\.rowid\b', qualified, masked, flags=re.IGNORECASE)
        column = stands_for(first)
        if column and column != 'rowid':
            masked = re.sub(r'(?<![.\w])rowid\b', f'"{column}"', masked, flags=re.IGNORECASE)
        return _unmask(masked, literals)

    def _insert_or(self, statement: str) -> tuple[str, str | None]:
        """``INSERT OR IGNORE/REPLACE`` as ``INSERT … ON CONFLICT``; with the table written into."""
        match = _INSERT_OR.match(statement)
        if not match:
            return statement, None
        kind, table, columns = match.group(1).upper(), match.group(2), match.group(4)
        rest = statement[match.end():]
        head = f'INSERT INTO {table}' + (f' ({columns})' if columns is not None else '')
        body = head + ' ' + rest.strip().rstrip(';')
        returning = re.search(r'\bRETURNING\b', body, re.IGNORECASE)
        clause = ' ON CONFLICT DO NOTHING'
        if kind == 'REPLACE':
            all_columns, key = self._table(table)
            written = [column.strip().strip('"') for column in columns.split(',')] if columns else all_columns
            updates = [column for column in written if column not in key]
            # (SQLite replaces the whole row: the columns not written take their defaults again.)
            given = {column.casefold() for column in written}
            reset = [column for column in all_columns if column.casefold() not in given and column not in key and column != 'rowid']
            if key:
                assignments = ', '.join([*(f'"{column}" = EXCLUDED."{column}"' for column in updates),
                                         *(f'"{column}" = DEFAULT' for column in reset)])
                clause = f' ON CONFLICT ({", ".join(chr(34) + column + chr(34) for column in key)}) ' + (
                    f'DO UPDATE SET {assignments}' if assignments else 'DO NOTHING')
        if returning:
            body = body[:returning.start()] + clause + ' ' + body[returning.start():]
        else:
            body += clause
        return body, table

    def _names_as_held(self, statement: str, exc: Exception) -> str | None:
        """A statement PostgreSQL refused for a column it does not find with that case (SQLite finds names ignoring
        case): the same with the name as a table of the statement holds it; None for any other failure."""
        found = re.search(r'column "((?:[^"]|"")+)"(?: of relation "[^"]+")? does not exist', str(exc))
        if not found:
            return None
        wanted = found.group(1).replace('""', '"')
        masked, literals = _mask(statement)
        names = {word.casefold() for word in re.findall(r'[A-Za-z_][\w$]*', masked)}
        names |= {literal[1:-1].replace('""', '"').casefold() for literal in literals if literal.startswith('"')}
        rows = self._connection.execute(
            "SELECT DISTINCT a.attname::text FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
            "WHERE (c.relnamespace = to_regnamespace(current_schema()) OR c.relnamespace = pg_my_temp_schema()) "
            "AND c.relkind IN ('r', 'p', 'v') AND lower(c.relname) = ANY(%s) AND a.attnum > 0 AND NOT a.attisdropped "
            "AND lower(a.attname) = lower(%s)", (sorted(names), wanted)).fetchall()
        held = [str(row[0]) for row in rows if str(row[0]) != wanted]
        if len(held) != 1:
            return None
        quoted = '"' + held[0].replace('"', '""') + '"'
        # The name, written quoted or not in any case, becomes the one held (quoted).
        fixed = [literal if not (literal.startswith('"') and literal[1:-1].replace('""', '"').casefold() == wanted.casefold())
                 else quoted for literal in literals]
        masked = re.sub(rf'(?<![\w$"\x00]){re.escape(wanted)}(?![\w$])', lambda _match: quoted, masked,
                        flags=re.IGNORECASE)
        rebuilt = _unmask(masked, fixed)
        return rebuilt if rebuilt != statement else None

    def _in_rowid_order(self, statement: str) -> str:
        """A query of one table with no order of its own gives its rows in rowid order, as SQLite reads them (PostgreSQL
        gives them in the order they lie, which an UPDATE changes)."""
        if not re.match(r'^\s*SELECT\b', statement, re.IGNORECASE):
            return statement
        masked, literals = _mask(statement)
        if re.search(r'\b(JOIN|UNION|EXCEPT|INTERSECT|GROUP\s+BY|DISTINCT|OVER|ORDER\s+BY|FOR\s+UPDATE)\b', masked, re.IGNORECASE):
            return statement
        if _AGGREGATE.search(masked) or masked.count('(SELECT') or re.search(r'\(\s*SELECT\b', masked, re.IGNORECASE):
            return statement
        found = re.search(r'\bFROM\s+(\x00\d+\x00|[\w$]+)(?:\s+(?:AS\s+)?(?!(?:WHERE|LIMIT|OFFSET)\b)(\x00\d+\x00|\w+))?\s*'
                          r'(?=$|\bWHERE\b|\bLIMIT\b|\bOFFSET\b|;)', masked, re.IGNORECASE)
        if not found or ',' in masked[found.end():].split('WHERE', 1)[0]:
            return statement
        table = _unmask(found.group(1), literals)
        if table.strip('"').lower().startswith(('pg_', 'sqlite_')):
            return statement
        column = self.rowid_column(table)
        if not column:
            return statement
        reference = _unmask(found.group(2), literals) if found.group(2) else table
        order = f' ORDER BY {reference}."{column}"'
        tail = re.search(r'\b(LIMIT|OFFSET)\b', masked[found.end():], re.IGNORECASE)
        if tail:
            at = found.end() + tail.start()
            return _unmask(masked[:at].rstrip() + order + ' ' + masked[at:], literals)
        return _unmask(masked.rstrip().rstrip(';') + order, literals)

    def _qualify_upsert(self, statement: str) -> str:
        """In ``ON CONFLICT … DO UPDATE SET``, a column named alone is the one of the row there (SQLite); PostgreSQL
        wants it named with its table (``excluded.`` names the new row)."""
        if not re.search(r'\bDO\s+UPDATE\s+SET\b', statement, re.IGNORECASE):
            return statement
        target = re.match(r'^\s*INSERT\s+INTO\s+((?:"(?:[^"]|"")+"|\w+)(?:\.(?:"(?:[^"]|"")+"|\w+))?)', statement, re.IGNORECASE)
        if not target:
            return statement
        table = target.group(1)
        columns = {column.casefold() for column in self._table(table)[0]}
        if not columns:
            return statement
        masked, literals = _mask(statement)
        set_at = re.search(r'\bDO\s+UPDATE\s+SET\b', masked, re.IGNORECASE)
        rest = masked[set_at.end():]
        ends = [match for match in re.finditer(r'[()]|\b(?:WHERE|RETURNING)\b', rest, re.IGNORECASE)]
        depth, end = 0, len(rest)
        for match in ends:
            if match.group(0) == '(':
                depth += 1
            elif match.group(0) == ')':
                depth -= 1
            elif depth == 0:
                end = match.start()
                break

        def qualify(expression: str) -> str:
            def name(match: re.Match) -> str:
                word = match.group(0)
                if word.startswith('\x00'):
                    literal = literals[int(word.strip('\x00'))]
                    bare = literal[1:-1].replace('""', '"') if literal.startswith('"') else None
                    return f'{table}.{word}' if bare is not None and bare.casefold() in columns else word
                return f'{table}.{word}' if word.casefold() in columns else word
            return re.sub(r'(?<![\w.$])(?:\x00\d+\x00|[A-Za-z_][\w$]*)(?![\w$]*\s*\(|[\w$.]|\x00)', name, expression)
        assignments = []
        for assignment in _split_arguments(rest[:end]):
            column, equals, value = assignment.partition('=')
            assignments.append(f'{column.strip()} = {qualify(value).strip()}' if equals else assignment)
        rebuilt = masked[:set_at.end()] + ' ' + ', '.join(assignments) + (' ' + rest[end:] if end < len(rest) else '')
        return _unmask(rebuilt, literals)

    def _relation_known(self, name: str) -> bool:
        """Whether this process knows the schema has that table or index (read once, then followed by its DDL)."""
        with _CATALOG_GUARD:
            known = _RELATIONS.get(self._schema)
        if known is None:
            known = {str(row[0]).casefold() for row in self._connection.execute(
                "SELECT relname FROM pg_class WHERE relnamespace = to_regnamespace(current_schema()) "
                "AND relkind IN ('r', 'p', 'i', 'v')").fetchall()}
            with _CATALOG_GUARD:
                _RELATIONS[self._schema] = known
        return name.casefold() in known

    def _schema_version(self) -> Any:
        """What changes whenever the tables of the schema change. The control state: its tables change only with the
        DDL of this process (each process brings them up to date as it starts), which forgets what was kept."""
        return 0

    def _kept_table_info(self, info: re.Match) -> list[PortableRow] | None:
        version = self._schema_version()
        if version is None or str(info.group(1) or '').lower() == 'temp':
            return None
        name = (info.group(2) or '').replace('""', '"') or info.group(3) or (info.group(4) or '').strip()
        with _CATALOG_GUARD:
            kept = _TABLE_INFOS.get((self._schema, name.casefold()))
        return kept[1] if kept and kept[0] == version else None

    def _keep_table_info(self, info: re.Match, rows: list[PortableRow]) -> None:
        version = self._schema_version()
        if version is None or str(info.group(1) or '').lower() == 'temp' or not rows:
            return
        name = (info.group(2) or '').replace('""', '"') or info.group(3) or (info.group(4) or '').strip()
        with _CATALOG_GUARD:
            _TABLE_INFOS[(self._schema, name.casefold())] = (version, rows)

    def _follow_sequence(self, table: str, column: str) -> None:
        """After rows given their ids: the next id follows the largest one, as SQLite's next rowid does."""
        name = table.strip('"').split('.')[-1].replace('"', '""')
        quoted = '"' + column.replace('"', '""') + '"'
        with self._connection.transaction():
            self._connection.execute(
                f"SELECT setval(s, m) FROM (SELECT pg_get_serial_sequence('\"{name}\"', %s)::regclass AS s, "
                f'(SELECT MAX({quoted}) FROM "{name}") AS m) x '
                'WHERE s IS NOT NULL AND m IS NOT NULL AND m > COALESCE(pg_sequence_last_value(s), 0)', (column,))

    def _sequence_of(self, table: str) -> str | None:
        column = self.rowid_column(table)
        if not column:
            return None
        row = self._connection.execute(f"SELECT pg_get_serial_sequence('\"{table.replace(chr(34), chr(34) * 2)}\"', %s)",
                                       (column,)).fetchone()
        return str(row[0]) if row and row[0] else None

    def _sqlite_special(self, sql: str, parameters: Any) -> PortableCursor | None:
        """What SQLite answers itself (indexes and foreign keys in PRAGMAs, sqlite_sequence), on PostgreSQL; None for
        every other statement."""
        if 'pragma' not in sql[:20].lower() and 'sqlite_sequence' not in sql.lower():
            return None
        values = list(parameters or ())
        if match := _PRAGMA_INDEXES.match(sql):
            self._ensure_schema()
            name = (match.group(2) or '').replace('""', '"') or match.group(3) or (match.group(4) or '').strip()
            query = index_list_query(name) if match.group(1).lower() == 'index_list' else index_info_query(name)
            cursor = self._connection.execute(query)
            names = [column.name for column in cursor.description]
            return PortableCursor(rows=[PortableRow(names, row) for row in cursor.fetchall()], rowcount=0)
        if match := _PRAGMA_DEFER.match(sql):
            self._ensure_schema()
            on = match.group(1).lower() in ('on', '1', 'true', 'yes')
            self._connection.execute('SET CONSTRAINTS ALL DEFERRED' if on else 'SET CONSTRAINTS ALL IMMEDIATE')
            return PortableCursor(rowcount=0)
        if _PRAGMA_FOREIGN_KEY_CHECK.match(sql):
            # The deferred foreign keys checked now: a row for the first one broken (none when all hold).
            self._ensure_schema()
            import psycopg
            try:
                with self._connection.transaction():
                    self._connection.execute('SET CONSTRAINTS ALL IMMEDIATE')
            except psycopg.errors.ForeignKeyViolation as exc:
                table = getattr(exc.diag, 'table_name', None) or ''
                return PortableCursor(rows=[PortableRow(['table', 'rowid', 'parent', 'fkid'], (table, None, '', 0))], rowcount=0)
            self._connection.execute('SET CONSTRAINTS ALL DEFERRED')
            return PortableCursor(rows=[], rowcount=0)
        if match := _SEQUENCE_READ.match(sql):
            self._ensure_schema()
            table = match.group(1) or str(values[0])
            sequence = self._sequence_of(table)
            if not sequence:
                return PortableCursor(rows=[], rowcount=0)
            row = self._connection.execute('SELECT pg_sequence_last_value(%s::regclass)', (sequence,)).fetchone()
            return PortableCursor(rows=[PortableRow(['seq'], (int(row[0]),))] if row and row[0] is not None else [], rowcount=0)
        if match := (_SEQUENCE_RAISE.match(sql) or _SEQUENCE_SET.match(sql)):
            self._ensure_schema()
            sequence = self._sequence_of(match.group(1))
            if sequence and values:
                with self._connection.transaction():
                    if _SEQUENCE_RAISE.match(sql):
                        self._connection.execute('SELECT setval(%s::regclass, GREATEST(%s, COALESCE(pg_sequence_last_value(%s::regclass), 0), 1), '
                                                 'GREATEST(%s, COALESCE(pg_sequence_last_value(%s::regclass), 0)) > 0)',
                                                 (sequence, int(values[0]), sequence, int(values[0]), sequence))
                    else:
                        self._connection.execute('SELECT setval(%s::regclass, GREATEST(%s, 1), %s > 0)',
                                                 (sequence, int(values[0]), int(values[0])))
            return PortableCursor(rowcount=1)
        if _SEQUENCE_DELETE.match(sql):
            return PortableCursor(rowcount=0)
        return None

    def _run(self, sql: str, parameters: Any) -> PortableCursor:
        if match := _TRANSACTION.match(sql):
            # (Every statement already runs in the transaction of the connection.)
            word = match.group(1).split()[0].upper()
            if word in ('COMMIT', 'END'):
                self.commit()
            elif word == 'ROLLBACK':
                self.rollback()
            return PortableCursor(rowcount=0)
        if special := self._sqlite_special(sql, parameters):
            return special
        if (match := _PRAGMA_READ.match(sql)) and not _PRAGMA_TABLE_INFO.match(sql):
            value = _PRAGMA_VALUES.get(match.group(1).lower())
            if value is None or (match.group(2) and match.group(1).lower() != 'wal_checkpoint'):
                return PortableCursor(rows=[], rowcount=0)
            values = value if isinstance(value, tuple) else (value,)
            names = [match.group(1).lower()] if len(values) == 1 else ['busy', 'log', 'checkpointed']
            return PortableCursor(rows=[PortableRow(names, values)], rowcount=0)
        try:
            self._ensure_schema()
            if (missing := _CREATE_IF_MISSING_SQL.match(sql)) and self._relation_known(missing.group(2)):
                # (Creating what is there: nothing to send, as SQLite does nothing for it.)
                return PortableCursor(rowcount=0)
            if (info := _PRAGMA_TABLE_INFO.match(sql)) and (kept := self._kept_table_info(info)) is not None:
                return PortableCursor(rows=list(kept), rowcount=0)
            translated = translate(sql)
            if re.match(r'^\s*CREATE\s+(TEMP|TEMPORARY)\b', translated, re.IGNORECASE):
                # (The pool removes its TEMP tables when it takes the connection back: see app_database.)
                self._connection._dta_temporary = True
            if not translated.strip():
                return PortableCursor(rowcount=0)
            if _SAVEPOINT.match(translated):
                return PortableCursor(self._connection.execute(*self._bind(translated, parameters)))
            translated, table = self._insert_or(translated)
            translated = self._qualify_upsert(translated)
            translated = self._rowid(translated)
            translated = self._in_rowid_order(translated)
            lastrowid = None
            insert = re.match(r'^\s*INSERT\s+INTO\s+((?:"(?:[^"]|"")+"|\w+)(?:\.(?:"(?:[^"]|"")+"|\w+))?)', translated, re.IGNORECASE)
            returned = (self.rowid_column(table or insert.group(1)) if insert is not None
                        and not re.search(r'\bRETURNING\b', translated, re.IGNORECASE) else None)
            wants_id = returned is not None
            if wants_id:
                translated = translated.rstrip().rstrip(';') + f' RETURNING "{returned}"'
            statement, binary = self._bind(translated, parameters)
            if re.search(r'\bSET\b', statement[:4000], re.IGNORECASE):
                statement = _last_assignments(statement)
            ddl = bool(_DDL.match(statement))
            # (In a savepoint: a statement that fails leaves the transaction as it was, as in SQLite.)
            watching = self._watch_progress()
            try:
                try:
                    with self._statement_scope():
                        cursor = self._connection.execute(statement, binary)
                except Exception as exc:  # noqa: BLE001 - retried below when SQLite would have run it
                    retried = _values_of_any_type(statement, exc) or self._names_as_held(statement, exc)
                    if retried is None:
                        raise
                    statement = retried
                    for attempt in range(8):
                        try:
                            with self._statement_scope():
                                cursor = self._connection.execute(statement, binary)
                            break
                        except Exception as again:  # noqa: BLE001 - another name of another case, or the failure itself
                            retried = (_values_of_any_type(statement, again) or self._names_as_held(statement, again)
                                       if attempt < 7 else None)
                            if retried is None:
                                raise
                            statement = retried
                found = cursor.fetchone() if wants_id and cursor.description is not None else None
                if (info := _PRAGMA_TABLE_INFO.match(sql)) and cursor.description is not None and not wants_id:
                    names = [column.name for column in cursor.description]
                    rows = [PortableRow(names, values) for values in cursor.fetchall()]
                    self._keep_table_info(info, rows)
                    return PortableCursor(rows=list(rows), rowcount=cursor.rowcount, description=cursor.description)
                if cursor.description is not None and not wants_id:
                    names = [column.name for column in cursor.description]
                    hidden = _hidden_rowids(translated, names)
                    if hidden:
                        kept = [index for index in range(len(names)) if index not in hidden]
                        rows = [PortableRow([names[index] for index in kept], [values[index] for index in kept])
                                for values in cursor.fetchall()]
                        description = [cursor.description[index] for index in kept]
                    else:
                        rows = [PortableRow(names, values) for values in cursor.fetchall()]
                        description = cursor.description
                    return PortableCursor(rows=rows, rowcount=cursor.rowcount, lastrowid=None, description=description)
            finally:
                if watching is not None:
                    watching.set()
            if ddl:
                self._forget_tables()
            if (created_as := _CREATE_AS.match(translated)) and not created_as.group(1).strip('"').endswith(READ_ONCE_SUFFIX):
                # (A table made from a SELECT gets the rowid SQLite gives its rows.)
                with self._connection.transaction():
                    self._connection.execute(f'ALTER TABLE {created_as.group(1)} ADD COLUMN IF NOT EXISTS {ROWID_COLUMN} '
                                             'BIGINT GENERATED BY DEFAULT AS IDENTITY')
                self._forget_tables()
                self._index_rowid(created_as.group(1))
            elif ROWID_COLUMN in translated and (created := _CREATE_TABLE.match(translated)):
                self._index_rowid(created.group(1))
            if insert is not None and returned and _names_column(translated, returned):
                self._follow_sequence(table or insert.group(1), returned)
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


def _numbers_as_sqlite(connection: Any) -> None:
    """The numbers PostgreSQL gives as NUMERIC (SUM of integers, AVG) as SQLite gives them: an integer when it has no
    decimals written, else a real, never a Decimal."""
    if getattr(connection, '_sqlite_numbers', False):
        return
    from psycopg.adapt import Loader

    class SQLiteNumber(Loader):
        def load(self, data: Any) -> Any:
            text = bytes(data).decode()
            if text in ('NaN', 'Infinity', '-Infinity'):
                return float(text)
            return float(text) if '.' in text or 'e' in text.lower() else int(text)
    connection.adapters.register_loader('numeric', SQLiteNumber)
    connection._sqlite_numbers = True


def _last_assignments(statement: str) -> str:
    """An UPDATE (or ON CONFLICT … DO UPDATE) that assigns a column twice: only its last assignment, as SQLite keeps it
    (PostgreSQL refuses the statement). On the statement with its values written in (no parameter moves)."""
    masked, literals = _mask(statement)
    head = re.search(r'\bSET\b', masked, re.IGNORECASE) if re.match(r'^\s*UPDATE\b', masked, re.IGNORECASE) else \
        re.search(r'\bDO\s+UPDATE\s+SET\b', masked, re.IGNORECASE)
    if not head:
        return statement
    rest = masked[head.end():]
    depth, end = 0, len(rest)
    for match in re.finditer(r'[()]|\b(?:WHERE|FROM|RETURNING)\b', rest, re.IGNORECASE):
        if match.group(0) == '(':
            depth += 1
        elif match.group(0) == ')':
            depth -= 1
        elif depth == 0:
            end = match.start()
            break
    parts = _split_arguments(rest[:end])
    keys = []
    for position, part in enumerate(parts):
        target, equals, _value = part.partition('=')
        name = target.strip()
        if name.startswith('\x00'):
            name = literals[int(name.strip('\x00'))]
        keys.append(name.strip('"').casefold() if equals and '%b' not in part else f'#{position}')
    if len(set(keys)) == len(keys):
        return statement
    kept = [part for position, part in enumerate(parts) if keys[position] not in keys[position + 1:]]
    return _unmask(masked[:head.end()] + ' ' + ', '.join(part.strip() for part in kept) + (' ' + rest[end:] if end < len(rest) else ''), literals)


def _values_of_any_type(statement: str, exc: Exception) -> str | None:
    """A statement PostgreSQL refused because a COALESCE, IFNULL or CASE mixes values of different types (SQLite gives
    each with its own): the same with the values of those as text; None for any other failure."""
    message = str(exc)
    if 'cannot be matched' not in message or 'types' not in message:
        return None
    masked, literals = _mask(statement)
    if message.lstrip().startswith('CASE'):
        rewritten = _case_as_text(masked, getattr(getattr(exc, 'diag', None), 'statement_position', None), statement)
    else:
        # (The COALESCE that mixes them: the one at the position PostgreSQL gives, as text.)
        position = getattr(getattr(exc, 'diag', None), 'statement_position', None)
        at = len(_mask(statement[:int(position) - 1])[0]) if position else -1
        starts = [match.start() for match in re.finditer(r'\bCOALESCE\s*\(', masked, re.IGNORECASE) if match.start() <= at]
        if not starts:
            return None
        start = starts[-1]
        opening = masked.index('(', start)
        depth, end = 1, opening + 1
        while end < len(masked) and depth:
            depth += {'(': 1, ')': -1}.get(masked[end], 0)
            end += 1
        arguments = masked[opening + 1:end - 1]
        rewritten = masked[:start] + 'COALESCE(' + ', '.join(
            part if re.match(r'(?i)CAST\(.*\s+AS\s+TEXT\)$', part.strip()) else f'CAST({part} AS TEXT)'
            for part in _split_arguments(arguments)) + ')' + masked[end:]
    return _unmask(rewritten, literals) if rewritten != masked else None


def _case_as_text(masked: str, position: Any, statement: str) -> str:
    """The CASE expression where PostgreSQL found branches of different types (``position``: where in ``statement``,
    counted from 1), each of its results as text."""
    if not position:
        return masked
    # (The masked text keeps the statement up to its literals: the position is found again by the text before it.)
    before = statement[:int(position) - 1]
    at = len(_mask(before)[0])
    starts = [match.start() for match in re.finditer(r'\bCASE\b', masked[:at + 1], re.IGNORECASE)]
    for start in reversed(starts):
        depth, index, end, cuts = 0, start, None, []
        for match in re.finditer(r'\bCASE\b|\bEND\b|\bTHEN\b|\bELSE\b|\bWHEN\b|[()]', masked[start:], re.IGNORECASE):
            word = match.group(0).upper()
            index = start + match.start()
            if word in ('(', 'CASE'):
                depth += 1
            elif word in (')', 'END'):
                depth -= 1
                if depth == 0:
                    end = index
                    break
            if depth == 1 and word in ('THEN', 'ELSE', 'WHEN') or (word == 'END' and depth == 0):
                cuts.append((word, index, start + match.end()))
        if end is None or end < at:
            continue
        cuts.append(('END', end, end))
        pieces, last = [], start
        for (word, begin, after), following in zip(cuts, cuts[1:]):
            if word in ('THEN', 'ELSE'):
                pieces.append(masked[last:after])
                pieces.append(f' CAST(({masked[after:following[1]].strip()}) AS TEXT) ')
                last = following[1]
        pieces.append(masked[last:])
        return masked[:start] + ''.join(pieces)
    return masked


def _names_column(insert: str, column: str) -> bool:
    """Whether an INSERT gives the column a value of its own (it names it in its list of columns)."""
    masked, literals = _mask(insert)
    listed = re.match(r'^\s*INSERT\s+INTO\s+(?:"(?:[^"]|"")+"|\x00\d+\x00|\w+)(?:\.(?:"(?:[^"]|"")+"|\x00\d+\x00|\w+))?\s*\(([^)]*)\)', masked, re.IGNORECASE)
    if not listed:
        return False
    names = [_unmask(name.strip(), literals).strip('"').replace('""', '"').casefold() for name in listed.group(1).split(',')]
    return column.casefold() in names


def _hidden_rowids(statement: str, names: list[str]) -> set[int]:
    """The rowid columns a ``*`` of the statement brought in (SQLite's ``*`` never gives the rowid): their positions.
    A rowid the statement names itself is kept (the first of the result)."""
    positions = [index for index, name in enumerate(names) if name == 'rowid']
    if not positions:
        return set()
    masked, _literals = _mask(statement)
    head = re.split(r'\bFROM\b', masked, maxsplit=1, flags=re.IGNORECASE)[0]
    if not re.search(r'(^|[\s,(.])\*', head):
        return set()
    named = re.search(r'\browid\b(?!\s+AS\b)', head, re.IGNORECASE) is not None
    return set(positions[1:] if named else positions)


class PortableCursorProxy:
    """The cursor of a PortableConnection: ``execute`` on it and read its rows (fetchone/fetchmany/fetchall,
    iteration, description, rowcount, lastrowid), as on a sqlite3 cursor."""

    arraysize = 1

    def __init__(self, connection: PortableConnection) -> None:
        self.connection = connection
        self._result: PortableCursor | None = None

    def execute(self, sql: str, parameters: Any = ()) -> PortableCursorProxy:
        self._result = self.connection.execute(sql, parameters)
        return self

    def executemany(self, sql: str, seq_of_parameters: Iterable[Any]) -> PortableCursorProxy:
        self._result = self.connection.executemany(sql, seq_of_parameters)
        return self

    def executescript(self, script: str) -> PortableCursorProxy:
        self._result = self.connection.executescript(script)
        return self

    def fetchone(self) -> Any:
        return self._result.fetchone() if self._result is not None else None

    def fetchmany(self, size: int | None = None) -> list[Any]:
        return self._result.fetchmany(size or self.arraysize) if self._result is not None else []

    def fetchall(self) -> list[Any]:
        return self._result.fetchall() if self._result is not None else []

    def __iter__(self) -> Iterator[Any]:
        return iter(self.fetchall())

    @property
    def description(self) -> Any:
        return self._result.description if self._result is not None else None

    @property
    def rowcount(self) -> int:
        return self._result.rowcount if self._result is not None else -1

    @property
    def lastrowid(self) -> Any:
        return self._result.lastrowid if self._result is not None else None

    def close(self) -> None:
        self._result = None

    def __enter__(self) -> PortableCursorProxy:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


def split_statements(script: str) -> list[str]:
    """The statements of a script, separated by ``;`` outside literals and identifiers, without their comments
    (``--`` to the end of the line and ``/* */``; quotes inside a comment are part of it)."""
    statements: list[str] = []
    current: list[str] = []
    index, length = 0, len(script)
    while index < length:
        char = script[index]
        if char in ("'", '"'):
            end = index + 1
            while end < length:
                if script[end] == char:
                    if end + 1 < length and script[end + 1] == char:
                        end += 2
                        continue
                    break
                end += 1
            current.append(script[index:end + 1])
            index = end + 1
        elif script.startswith('--', index):
            end = script.find('\n', index)
            index = length if end < 0 else end
        elif script.startswith('/*', index):
            end = script.find('*/', index + 2)
            index = length if end < 0 else end + 2
        elif char == ';':
            statements.append(''.join(current))
            current = []
            index += 1
        else:
            current.append(char)
            index += 1
    statements.append(''.join(current))
    return [statement.strip() for statement in statements if statement.strip()]
