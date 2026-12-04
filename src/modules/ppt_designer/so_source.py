"""The Smart Orchestrator Logs source of PPT Designer: each second of radio logs with the fields of its CDR test.

Its rows are those of the datasets of Smart Orchestrator Logs (one per second of a capacity test, ``smart_orchestrator.logs``)
joined, by JOIN_ID, to the rows of the Data CDRs of the Design read as the CDR-Data source reads them: so the CDRs, the
filters, the NR Mode and the Operator Maps of the Design (and the fields of the test: Campaign, Operator, Region…) work on
it as on any source. A test in several of those datasets takes its seconds from the newest one.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from src.modules.cdr.column_names import column_identity
from src.modules.smart_orchestrator import logs as so_logs

SOURCE_KIND = 'so'
SOURCE = 'cdr-so'
CATEGORY = so_logs.LABEL
JOIN_COLUMN = 'JOIN_ID'
PREFIX = 'SO_'
_COLUMN_CACHE: dict[tuple[str, float], list[tuple[str, str]]] = {}


def _schema(path: Path) -> list[tuple[str, str, str]]:
    """(field, type, physical column) of a dataset: a carrier column of a dataset made before the fields of Smart
    Orchestrator took the SO_ prefix (LTE_RSRP_01) is read as its SO_ field (SO_LTE_RSRP_01)."""
    key = (str(path), path.stat().st_mtime)
    if key not in _COLUMN_CACHE:
        with duckdb.connect() as duck:
            rows = duck.execute(f'DESCRIBE SELECT * FROM read_parquet({so_logs.sql_text(path)})').fetchall()
        _COLUMN_CACHE[key] = [(name if name == JOIN_COLUMN or name.startswith(PREFIX) else f'{PREFIX}{name}', str(kind), name)
                              for name, kind in ((str(row[0]), row[1]) for row in rows)]
    return _COLUMN_CACHE[key]


def sources(repository: Any) -> list[tuple[int, Path]]:
    return so_logs.ready_sources(repository)


def columns(repository: Any) -> list[str]:
    """The fields of the ready datasets of Smart Orchestrator Logs, without the JOIN_ID (that of the CDR test)."""
    seen: dict[str, None] = {}
    for _dataset_id, path in sources(repository):
        for name, _kind, _physical in _schema(path):
            if name != JOIN_COLUMN:
                seen.setdefault(name)
    return list(seen)


def column_types(repository: Any) -> dict[str, str]:
    """number or text, by field identity."""
    types: dict[str, str] = {}
    for _dataset_id, path in sources(repository):
        for name, kind, _physical in _schema(path):
            numeric = kind.split('(')[0] in {'DOUBLE', 'FLOAT', 'BIGINT', 'INTEGER', 'DECIMAL', 'HUGEINT', 'SMALLINT'}
            types[column_identity(name)] = 'text' if types.get(column_identity(name)) == 'text' else ('number' if numeric else 'text')
    return types


def revision(repository: Any) -> list[list[Any]]:
    """What the rows of the source depend on, besides the CDRs: each dataset and the time its rows were written."""
    return [[dataset_id, path.stat().st_mtime] for dataset_id, path in sources(repository)]


def _quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def join_frame(repository: Any, data_frame: pd.DataFrame, requested: list[str]) -> pd.DataFrame:
    """The seconds of the tests of ``data_frame`` (the rows of the Data CDRs, with their JOIN_ID) with the fields of
    Smart Orchestrator ``requested`` and every column of their test."""
    datasets = sources(repository)
    available = {name: None for _dataset_id, path in datasets for name, _kind, _physical in _schema(path)}
    lookup = {column_identity(name): name for name in available if name != JOIN_COLUMN}
    wanted = list(dict.fromkeys(lookup[column_identity(name)] for name in requested if column_identity(name) in lookup))
    data_join = next((name for name in data_frame.columns if column_identity(name) == column_identity(JOIN_COLUMN)), None)
    if not datasets or data_join is None or data_frame.empty:
        return pd.DataFrame(columns=[*wanted, *data_frame.columns])
    branches = []
    for dataset_id, path in datasets:
        present = {name: physical for name, _kind, physical in _schema(path)}
        if JOIN_COLUMN not in present:
            continue
        projection = ', '.join(f'{_quote(present[name])} AS {_quote(name)}' if name in present else f'NULL AS {_quote(name)}'
                               for name in wanted)
        time = '"SO_Time"' if 'SO_Time' in present else 'NULL'
        branches.append(f'SELECT {_quote(JOIN_COLUMN)} AS "__join", {int(dataset_id)} AS "__so_dataset", {time} AS "__time"'
                        + (f', {projection}' if projection else '') + f' FROM read_parquet({so_logs.sql_text(path)})')
    if not branches:
        return pd.DataFrame(columns=[*wanted, *data_frame.columns])
    # (The Data CDRs keep the summary per test of the same fields: in this source each one is that of its second.)
    shadowed = {column_identity(name) for name in wanted}
    tests = data_frame.drop(columns=[name for name in data_frame.columns if column_identity(name) in shadowed]).copy()
    tests['__join'] = tests[data_join].astype('string').str.strip()
    tests = tests[tests['__join'].notna() & tests['__join'].ne('')].drop_duplicates('__join')
    with duckdb.connect() as duck:
        duck.execute('SET threads TO 2')
        duck.register('tests', tests)
        selected = ', '.join(f's.{_quote(name)}' for name in wanted)
        frame = duck.execute(
            f'WITH seconds AS ({" UNION ALL BY NAME ".join(branches)}), '
            'newest AS (SELECT * FROM seconds QUALIFY "__so_dataset" = max("__so_dataset") OVER (PARTITION BY "__join")) '
            f'SELECT {selected + ", " if selected else ""}t.* EXCLUDE ("__join") FROM newest s '
            'JOIN tests t ON s."__join" = t."__join" ORDER BY s."__join", s."__time"'
        ).df()
    return frame
