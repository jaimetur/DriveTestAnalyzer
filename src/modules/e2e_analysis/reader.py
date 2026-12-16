"""The tests of the Data CDRs as E2E Analysis reads them: which tests a selection has, and only their fields it needs.

Two steps, so a change of a filter never reads a whole CDR:

- **The index** of each CDR: the value of every filter field of each test, as a number, and its radio limits and date. It
  is worked out once for a copy of a CDR and kept in the cache folder of the workspace, where every web process of the
  server opens it without reading it whole (memory-mapped), also after a restart. Only a CDR that changes is indexed again.
- **The fields** of the tests chosen, read from the copy of each CDR (several at once) by DuckDB: the KPIs as numbers, the
  text without a Python string for each test.

A CDR without a copy yet (just processed) is read from its table, as a whole."""
from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from typing import Any, Iterable
from uuid import uuid4

import numpy as np
import pandas as pd

from src.modules.cdr import cdr_store
from src.modules.cdr.column_names import column_identity
from src.modules.core.workspace_cache import E2E_ANALYSIS, of_database

# (Changed with what the index of a CDR holds: the kept ones are made again.)
INDEX_VERSION = 1
# The numbers the index keeps as they are, to compare them with a limit.
LIMITS = ('NR_PCell_SINR_Avg', 'TMA_AMF_Handovers')
DATE = 'Test_Start_Time'
CDRS_AT_ONCE = 4
DUCK_THREADS = 4


def resolver(columns: Iterable[str]):
    """``resolve_column_name`` for many fields of the same columns, which are gone through once."""
    names = [str(column) for column in columns]
    exact, folded, identities = set(names), {}, {}
    for name in names:
        folded.setdefault(name.strip().casefold(), name)
        identities.setdefault(column_identity(name), name)

    def resolve(field: str) -> str | None:
        text = str(field or '').strip()
        if not text:
            return None
        return text if text in exact else folded.get(text.casefold()) or identities.get(column_identity(text))
    return resolve


def _numbers(values: Any) -> np.ndarray:
    return pd.to_numeric(pd.Series(values), errors='coerce').to_numpy(dtype='float64', na_value=np.nan)


class CdrTests:
    """The tests of a CDR, by their position in it (in row id order)."""

    def __init__(self, repository: Any, cdr: dict[str, Any]):
        self.repository, self.cdr = repository, cdr
        self.root = cdr_store.store_root(repository.db_path)
        path = cdr_store.manifest_file(self.root, cdr['kind'], cdr['id'])
        self.manifest = cdr_store.read_manifest(path) or {}
        self.types = dict(self.manifest.get('columns') or [])
        self.in_copy = bool(self.types)
        self.columns = list(self.types) if self.in_copy else list(repository.list_dataset_row_columns(cdr['id']))
        self.resolve = resolver(self.columns)
        self.revision = ''
        if self.in_copy:
            side = cdr_store.side_folder(self.root, cdr['kind'], cdr['id'])
            files = [path, *(sorted(side.iterdir()) if side.is_dir() else [])]
            stats = [(str(file), file.stat().st_mtime_ns, file.stat().st_size) for file in files]
            self.revision = hashlib.sha1(json.dumps([INDEX_VERSION, stats]).encode('utf-8')).hexdigest()[:16]
        self._table: dict[str, Any] = {}

    def _from_table(self, columns: list[str]) -> dict[str, pd.Series]:
        missing = [column for column in dict.fromkeys(columns) if column not in self._table]
        if missing:
            frame = self.repository.load_dataset_rows(self.cdr['id'], missing, {}).reset_index(drop=True)
            self._table.update({column: frame[column] for column in missing})
        return self._table

    def read(self, fields: Iterable[str], numeric: Iterable[str], rowids: np.ndarray | None, positions: np.ndarray | None) -> dict[str, Any]:
        """Some fields (those the CDR has) of the tests at ``positions``, whose row ids are ``rowids`` (every test without
        them): those in ``numeric`` as float64 with NaN for no number, the others as pandas reads them."""
        numeric = set(numeric)
        present = {field: column for field in dict.fromkeys(fields) if (column := self.resolve(field))}
        if not self.in_copy:
            found, table = {}, self._from_table(list(present.values()))
            for field, column in present.items():
                values = table[column]
                values = values if positions is None else values.iloc[positions]
                found[field] = _numbers(values) if field in numeric else values.to_numpy(copy=True)
            return found
        return _read_copy(self, present, numeric, rowids)


def _read_copy(tests: CdrTests, present: dict[str, str], numeric: set[str], rowids: np.ndarray | None) -> dict[str, Any]:
    import duckdb

    types, quote = tests.types, cdr_store.quote
    direct, enums, other = {}, [], []
    for field, column in present.items():
        kind = types[column]
        if field in numeric and kind in ('BIGINT', 'DOUBLE'):
            direct[column] = f'CAST({quote(column)} AS DOUBLE)'
        elif field in numeric and kind == 'DOUBLE:I':
            direct[column] = f'COALESCE(CAST({quote(cdr_store.INT_PREFIX + column)} AS DOUBLE), {quote(column)})'
        elif kind == 'VARCHAR' and field not in numeric:
            enums.append(column)
        else:
            other.append(column)
    enums = list(dict.fromkeys(enums))
    values: dict[str, Any] = {}
    wanted = [*direct, *enums]
    if wanted:
        rowid = quote(cdr_store.ROWID)
        source = cdr_store.copy_relation(tests.root, tests.cdr['kind'], tests.cdr['id'], tests.manifest, wanted)
        with duckdb.connect(config={'threads': DUCK_THREADS}) as duck:
            where = ''
            if rowids is not None and len(rowids) <= 50:
                where = f'WHERE {rowid} IN ({", ".join(str(int(value)) for value in rowids) or "NULL"})'
            elif rowids is not None:
                duck.register('chosen', pd.DataFrame({'rowid': rowids}))
                where = f'WHERE {rowid} IN (SELECT rowid FROM chosen)'
            listed = [f'{expression} AS {quote(column)}' for column, expression in direct.items()] + [quote(column) for column in enums]
            duck.execute(f'CREATE TEMP TABLE tests AS SELECT {rowid}, {", ".join(listed)} FROM {source} {where}')
            selected, plain = [quote(column) for column in direct], set()
            size = duck.execute('SELECT count(*) FROM tests').fetchone()[0]
            for index, column in enumerate(enums):
                count = duck.execute(f'SELECT approx_count_distinct({quote(column)}) FROM tests').fetchone()[0] if size > 1000 else size
                if count > max(1000, size // 20) or not count or size <= 1000:
                    plain.add(column)
                    selected.append(quote(column))
                    continue
                duck.execute(f'CREATE TYPE "__text_{index}" AS ENUM (SELECT DISTINCT {quote(column)} FROM tests WHERE {quote(column)} IS NOT NULL ORDER BY 1)')
                selected.append(f'CAST({quote(column)} AS "__text_{index}") AS {quote(column)}')
            frame = duck.execute(f'SELECT {", ".join(selected)} FROM tests ORDER BY {rowid}').df()
        for column in direct:
            values[column] = frame[column].to_numpy(dtype='float64', na_value=np.nan)
        for column in enums:
            if column in plain:
                text = frame[column].astype(object).to_numpy(copy=True)
                text[pd.isna(text)] = None
            else:
                # (A shared string for each value, None for no value.)
                names = np.append(np.asarray(frame[column].cat.categories, dtype=object), None)
                text = names[frame[column].cat.codes.to_numpy()]
            values[column] = text
    if other:
        frame = cdr_store.read_cdr(tests.repository.db_path, tests.cdr['kind'], tests.cdr['id'], list(dict.fromkeys(other)),
                                   rowids=None if rowids is None else rowids.tolist())
        values.update({column: frame[column].to_numpy(copy=True) for column in frame})
    return {field: _numbers(values[column]) if field in numeric and column not in direct else values[column]
            for field, column in present.items()}


class CdrIndex:
    """The filter fields of the tests of a CDR: for each field the number of its value in ``names`` (-1 for none)."""

    def __init__(self, names: dict[str, np.ndarray], codes: np.ndarray, limits: dict[str, np.ndarray], rowids: np.ndarray, size: int):
        self.names, self.limits, self.rowids, self.size = names, limits, rowids, size
        self.codes = {field: codes[position] for position, field in enumerate(names)}

    def has(self, field: str, values: Iterable[str], names: np.ndarray | None = None) -> np.ndarray:
        """Which tests have one of ``values`` in a field (``names``: its values by another name)."""
        wanted = set(values)
        table = np.fromiter((name in wanted for name in (self.names[field] if names is None else names)), dtype=bool,
                            count=len(self.names[field]))
        return np.append(table, False)[self.codes[field]]

    def present(self, field: str, mask: np.ndarray | None) -> np.ndarray:
        """The numbers of the values a field has among some tests (all without ``mask``)."""
        codes = self.codes[field] if mask is None else self.codes[field][mask]
        return np.flatnonzero(np.bincount(np.asarray(codes, dtype=np.int64) + 1, minlength=len(self.names[field]) + 1)[1:])


def _folder(repository: Any) -> Path:
    return of_database(repository.db_path, E2E_ANALYSIS)


def _build(tests: CdrTests, fields: Iterable[str]) -> tuple[dict[str, np.ndarray], np.ndarray, dict[str, np.ndarray], np.ndarray, int]:
    found = tests.read([*fields, DATE], (), None, None)
    numbers = tests.read(LIMITS, LIMITS, None, None)
    if tests.in_copy:
        rowids = cdr_store._raw(tests.repository.db_path, tests.cdr['kind'], tests.cdr['id'], [cdr_store.ROWID])[0][cdr_store.ROWID][1].to_numpy(dtype='int64')
        size = len(rowids)
    else:
        size = len(next(iter(found.values()))) if found else 0
        rowids = np.arange(size, dtype='int64')
    names, codes = {}, []
    for field in fields:
        if field not in found:
            continue
        # The values as text, as the lists of the filters show them.
        numbered, values = pd.factorize(np.asarray(found[field]), use_na_sentinel=True)
        texts = pd.Series(values, dtype=found[field].dtype).astype('string') if len(values) else pd.Series([], dtype='string')
        merged = pd.Categorical(texts)
        names[field] = np.asarray(merged.categories, dtype=object)
        codes.append(np.append(merged.codes.astype('int32'), np.int32(-1))[numbered])
    largest = max((len(values) for values in names.values()), default=0)
    matrix = np.vstack(codes).astype('int16' if largest < 32000 else 'int32') if codes else np.empty((0, size), dtype='int16')
    limits = dict(numbers)
    if DATE in found:
        days = pd.to_datetime(pd.Series(found[DATE]), errors='coerce').to_numpy(dtype='datetime64[D]')
        limits['date'] = days
    return names, matrix, limits, rowids, size


def _open(folder: Path, stem: str) -> CdrIndex | None:
    try:
        about = json.loads((folder / f'{stem}.json').read_text(encoding='utf-8'))
        codes = np.load(folder / f'{stem}.codes.npy', mmap_mode='r')
        limits = {name: np.load(folder / f'{stem}.{name}.npy', mmap_mode='r') for name in about['limits']}
        rowids = np.load(folder / f'{stem}.rowids.npy', mmap_mode='r')
        return CdrIndex({field: np.asarray(values, dtype=object) for field, values in about['names']}, codes, limits, rowids, int(about['size']))
    except (OSError, ValueError, KeyError):
        return None


def _keep(folder: Path, stem: str, names, matrix, limits, rowids, size) -> None:
    """Write the index of a CDR (its description the last, so half an index is never opened) and drop its older ones."""
    folder.mkdir(parents=True, exist_ok=True)
    own = f'.{uuid4().hex}.tmp'
    for name, values in {'codes': matrix, 'rowids': rowids, **limits}.items():
        with open(folder / (stem + own), 'wb') as file:
            np.save(file, values)
        os.replace(folder / (stem + own), folder / f'{stem}.{name}.npy')
    (folder / (stem + own)).write_text(json.dumps({'names': [[field, values.tolist()] for field, values in names.items()],
                                                   'limits': list(limits), 'size': size}, ensure_ascii=False), encoding='utf-8')
    os.replace(folder / (stem + own), folder / f'{stem}.json')
    for file in folder.glob(f"{stem.split('-')[0]}-*"):
        if not file.name.startswith(stem):
            file.unlink(missing_ok=True)


_opened: dict[tuple[str, str], CdrIndex] = {}
_opened_lock = Lock()


def index(tests: CdrTests, fields: Iterable[str]) -> CdrIndex:
    """The index of a CDR: opened before in this process, kept in the workspace, or worked out now."""
    fields = list(fields)
    if not tests.in_copy:
        return CdrIndex(*_build(tests, fields))
    folder, stem = _folder(tests.repository), f"{tests.cdr['id']}-{tests.revision}"
    with _opened_lock:
        found = _opened.get((str(folder), stem))
    if found is None:
        found = _open(folder, stem)
        if found is None:
            built = _build(tests, fields)
            try:
                _keep(folder, stem, *built)
                found = _open(folder, stem)
            except OSError:
                found = None  # (Without room on the disk it stays in this process.)
            found = found or CdrIndex(*built)
        with _opened_lock:
            for key in [key for key in _opened if key[0] == str(folder) and key[1].split('-')[0] == str(tests.cdr['id'])]:
                del _opened[key]
            _opened[str(folder), stem] = found
    return found


def several(work, items: list[Any]) -> list[Any]:
    """``work`` on each item, a few at once, in their order."""
    if len(items) < 2:
        return [work(item) for item in items]
    with ThreadPoolExecutor(max_workers=min(CDRS_AT_ONCE, len(items)), thread_name_prefix='e2e-tests') as pool:
        return list(pool.map(work, items))
