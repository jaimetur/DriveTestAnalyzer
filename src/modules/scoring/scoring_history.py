"""Scoring History: the components of every scoring KPI of every CDR, per day and area.

Each ready Data, Voice and Speech CDR is read once (in the background, when the server is idle) and its tests are
grouped by day, campaign, operator, vendor, environment selectors, Region, Cluster and City. For every group and every
KPI of the workspace methodologies the history keeps what the KPI needs to be calculated again over any set of
groups: the sums and counts of its ratio terms and averages, and a mergeable sketch of the values of its medians and
90th percentiles (approximate, within 0.25 %). A scoring calculation over the indexed CDRs then adds the groups of its
period, areas and split instead of reading the CDR rows, and scores the KPI values with the thresholds of its
methodology, so any methodology, period (days, weeks, months, quarters, campaigns, years) and area can be scored
from the same history.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Iterable, NamedTuple

import pandas as pd

from src.modules.cdr.cdr_stage import dataset_cdr_stage
from src.modules.cdr.column_names import column_identity, resolve_column_name, vendor_match_values
from src.modules.cdr.enrichment_fields import is_enrichment_field
from src.modules.cdr.nr_mode import NR_MODE_COLUMN, NR_MODES, campaign_with_nr_mode, dataset_nr_mode
from src.modules.mapping.operator_roles import out_of_scope_operators
from src.modules.scoring.scoring import (
    START_TIME_COLUMNS, _FIELDS, _LEVEL_SOURCE_ALIASES, _SHARED, _condition, _filter, _is_condition_expression,
    _key_name, _numeric, finish_scoring, normalize_time_split, period_labels, required_input_columns, window_of_days,
)
from src.modules.scoring.scoring_config import validate_scoring_configuration
from src.modules.scoring.scoring_exclusions import ExclusionScope, has_pending as exclusions_pending
from src.modules.scoring.scoring_kpi_exclusions import EXCLUDED_FLAG, EXCLUDED_TESTS, day_excluded, exclusion_windows
from src.modules.scoring.scoring_exclusions import load_scope as load_exclusions, match_pending as match_exclusions
from src.modules.scoring.scoring_vendors import scoring_vendor_group, scoring_vendor_name

HISTORY_TABLE = 'scoring_history'
# The step of a sync that finds the calls of the Excluded Calls lists in the CDRs, before they are indexed.
EXCLUSIONS_STEP = 'Finding the Excluded Calls in '
HISTORY_SOURCES_TABLE = 'scoring_history_sources'
HISTORY_FILES_TABLE = 'scoring_history_files'
# Bumped when the components change: every CDR is indexed again.
HISTORY_VERSION = 1
CDR_KINDS = ('data', 'voice', 'speech')
# The dimensions of a history group, in their table order.
DIMENSIONS = ('day', 'campaign', 'operator', 'vendor', 'operator_vendor', 'g_level_1', 'g_level_2', 'region',
              'cluster', 'city')
# The source column of each dimension (the first one a CDR has).
DIMENSION_SOURCES = {
    'campaign': ('Campaign',), 'operator': ('Operator',), 'vendor': ('Vendor',), 'operator_vendor': ('Operator_Vendor',),
    'g_level_1': ('G_Level_1',), 'g_level_2': ('G_Level_2',), 'region': _LEVEL_SOURCE_ALIASES['Region'],
    'cluster': _LEVEL_SOURCE_ALIASES['Cluster'], 'city': _LEVEL_SOURCE_ALIASES['City'],
}
# The levels and context filters a calculation from the history supports, and the dimension of each.
LEVEL_DIMENSIONS = {'Operator': 'operator', 'Vendor': 'vendor', 'Region': 'region', 'Cluster': 'cluster',
                    'City': 'city', 'Campaign': 'campaign', 'Dataset Type': None}
FILTER_DIMENSIONS = {'Region': 'region', 'Cluster': 'cluster', 'City': 'city', 'Operator': 'operator',
                     'Operator_Vendor': 'operator_vendor', 'Vendor_Operator': 'operator_vendor', 'Vendor': 'vendor',
                     'Campaign': 'campaign'}
# The relative accuracy of the sketches of medians and percentiles.
SKETCH_ACCURACY = 0.0025
_GAMMA = (1 + SKETCH_ACCURACY) / (1 - SKETCH_ACCURACY)
_LOG_GAMMA = math.log(_GAMMA)
_PACKET_FORMULA = '100 * SUM(totalpacketlost) / SUM(Packets_Sent)'
_PACKET_FIELDS = ('Packets_Lost', 'Packets_Discarded', 'Packets_Corrupted', 'Packets_Not_Sent')

# A source of the history is a CDR file as processed: the SHA-256 of the whole file (whatever its name, ID or
# workspace) and the signature of its processing (normalization, Vendor, Region and Cluster mappings, rows and columns).
# The history of a deleted CDR is kept; a CDR processed again replaces the history of its former processing.
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {HISTORY_FILES_TABLE} (
    dataset_id INTEGER PRIMARY KEY,
    stored_path TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    file_mtime REAL NOT NULL DEFAULT 0,
    file_sha256 TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS {HISTORY_SOURCES_TABLE} (
    source_key TEXT PRIMARY KEY,
    file_sha256 TEXT NOT NULL DEFAULT '',
    dataset_id INTEGER,
    kind TEXT NOT NULL,
    nr_mode TEXT NOT NULL DEFAULT '',
    cdr_stage TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    campaigns_json TEXT NOT NULL DEFAULT '[]',
    metrics_json TEXT NOT NULL DEFAULT '{{}}',
    columns_json TEXT NOT NULL DEFAULT '[]',
    row_count INTEGER NOT NULL DEFAULT 0,
    group_count INTEGER NOT NULL DEFAULT 0,
    first_day TEXT NOT NULL DEFAULT '',
    last_day TEXT NOT NULL DEFAULT '',
    indexed_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
    source_key TEXT NOT NULL,
    day TEXT,
    campaign TEXT,
    operator TEXT,
    vendor TEXT,
    operator_vendor TEXT,
    g_level_1 TEXT,
    g_level_2 TEXT,
    region TEXT,
    cluster TEXT,
    city TEXT,
    row_count INTEGER NOT NULL DEFAULT 0,
    components_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_{HISTORY_TABLE}_source ON {HISTORY_TABLE}(source_key);
CREATE INDEX IF NOT EXISTS idx_{HISTORY_SOURCES_TABLE}_file ON {HISTORY_SOURCES_TABLE}(file_sha256);
CREATE INDEX IF NOT EXISTS idx_{HISTORY_TABLE}_day ON {HISTORY_TABLE}(day);
"""


class HistoryUnavailable(Exception):
    """The history cannot answer a calculation: it reads the CDR rows instead."""


# The tables and indexes of the Scoring History, checked before creating them.
_SCHEMA_OBJECTS = {(kind.lower(), name) for kind, name in re.findall(r'CREATE (TABLE|INDEX) IF NOT EXISTS (\w+)', SCHEMA)}


def ensure_history_tables(repository: Any) -> None:
    # Creating them takes the write lock of the workspace: when they exist, a calculation does not wait for it.
    with repository.connection() as connection:
        present = {(str(row[0]), str(row[1])) for row in connection.execute(
            "SELECT type, name FROM sqlite_master WHERE type IN ('table', 'index')").fetchall()}
        if _SCHEMA_OBJECTS <= present:
            return
        connection.executescript(SCHEMA)


# ---------------------------------------------------------------------------------------------------------------------
# Metrics and their components

def metric_signature(metric: dict[str, Any]) -> str:
    """The identity of what a KPI measures: its source and calculation (not its thresholds or points)."""
    payload = json.dumps({'kind': metric['source_kind'], 'calculation': metric['calculation'], 'v': HISTORY_VERSION,
                          'sketch': SKETCH_ACCURACY}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(payload.encode('utf-8')).hexdigest()[:16]


def workspace_metrics(repository: Any) -> dict[str, dict[str, Any]]:
    """The KPIs of every methodology of the workspace, by signature."""
    metrics: dict[str, dict[str, Any]] = {}
    try:
        profiles = repository.get_scoring_profiles()['profiles']
    except (ValueError, KeyError, TypeError):
        return metrics
    for profile in profiles:
        try:
            configuration = validate_scoring_configuration(profile['configuration'])
        except (ValueError, KeyError, TypeError):
            continue
        for metric in configuration['metrics']:
            metrics.setdefault(metric_signature(metric), metric)
    return metrics


def _sketch_key(value: float) -> int:
    return math.ceil(math.log(value) / _LOG_GAMMA)


def _sketch_value(key: int) -> float:
    return 2 * _GAMMA ** key / (_GAMMA + 1)


def _sketch_keys(values: pd.Series) -> pd.Series:
    """The bucket of each value: positive ones by their logarithm, 'z' for zero and negative ones mirrored."""
    keys = pd.Series('z', index=values.index, dtype=object)
    positive = values > 0
    negative = values < 0
    if positive.any():
        keys[positive] = 'p' + (pd.Series(values[positive]).map(_sketch_key)).astype(str)
    if negative.any():
        keys[negative] = 'n' + (pd.Series(-values[negative]).map(_sketch_key)).astype(str)
    return keys


def _sketch_quantile(sketch: dict[str, int], quantile: float) -> float | None:
    """The value at ``quantile`` of a sketch, as pandas interpolates it (position quantile * (n - 1))."""
    count = sum(sketch.values())
    if not count:
        return None

    def order(key: str) -> tuple[int, float]:
        if key == 'z':
            return 1, 0.0
        if key.startswith('n'):
            return 0, -int(key[1:])
        return 2, int(key[1:])

    def value(key: str) -> float:
        if key == 'z':
            return 0.0
        return -_sketch_value(int(key[1:])) if key.startswith('n') else _sketch_value(int(key[1:]))

    position = quantile * (count - 1)
    lower, upper = math.floor(position), math.ceil(position)
    ordered = sorted(sketch.items(), key=lambda item: order(item[0]))
    found: dict[int, float] = {}
    seen = 0
    for key, amount in ordered:
        for rank in (lower, upper):
            if rank not in found and seen <= rank < seen + amount:
                found[rank] = value(key)
        seen += amount
    return found[lower] + (found[upper] - found[lower]) * (position - lower)


@lru_cache(maxsize=4096)
def _term_kind(operation: str, expression: str) -> str:
    if _is_condition_expression(expression.strip()):
        return 'condition'
    if operation == 'COUNT':
        return 'count'
    if operation in {'MEDIAN', 'PCT90'}:
        return 'sketch'
    return 'numeric'


@lru_cache(maxsize=4096)
def _parse_formula(formula: str) -> tuple[str, Any]:
    if formula == _PACKET_FORMULA:
        return 'packet', None
    ratio = re.fullmatch(r'(100 \* )?(SUM|COUNT)\((.+)\) / (SUM|COUNT)\((\w+)\)', formula)
    if ratio:
        return 'ratio', ratio.groups()
    aggregate = re.fullmatch(r'(AVG|MEDIAN|PCT90|SUM|COUNT)\((.+)\)', formula)
    if aggregate:
        return 'aggregate', aggregate.groups()
    raise ValueError(f'Unsupported scoring formula: {formula}')


def _term_frame(frame: pd.DataFrame, operation: str, expression: str, prefix: str) -> pd.DataFrame:
    """The per-row parts of a term, summed per group later: the sum and count, or the sketch bucket of each value."""
    expression = expression.strip()
    kind = _term_kind(operation, expression)
    if kind == 'condition':
        matches = _condition(frame, expression).astype(float)
        return pd.DataFrame({f'{prefix}s': matches, f'{prefix}c': matches})
    if kind == 'count':
        present = frame[expression].notna().astype(float)
        return pd.DataFrame({f'{prefix}s': present, f'{prefix}c': present})
    values = _numeric(frame, expression)
    if kind == 'sketch':
        return pd.DataFrame({f'{prefix}k': _sketch_keys(values).where(values.notna(), None),
                             f'{prefix}c': values.notna().astype(float)})
    return pd.DataFrame({f'{prefix}s': values, f'{prefix}c': values.notna().astype(float)})


def _metric_frame(frame: pd.DataFrame, metric: dict[str, Any]) -> pd.DataFrame:
    """The per-row components of a KPI over the rows its filters keep (the other rows are left out)."""
    calculation = metric['calculation']
    kept = _filter(frame, calculation['filters'])
    shape, parts = _parse_formula(calculation['formula'])
    if shape == 'packet':
        sent = _numeric(kept, 'Packets_Sent')
        lost = 0
        for field in _PACKET_FIELDS:
            values = _numeric(kept, field) if field in kept.columns else pd.Series(0.0, index=kept.index)
            values = values.fillna(0)
            lost = lost + (values.map(math.trunc) if field == 'Packets_Corrupted' else values)
        return pd.DataFrame({'ls': lost, 'ss': sent, 'sc': sent.notna().astype(float)}, index=kept.index)
    if shape == 'ratio':
        _multiplier, numerator_operation, expression, denominator_operation, denominator_field = parts
        return pd.concat([_term_frame(kept, numerator_operation, expression, 'n'),
                          _term_frame(kept, denominator_operation, denominator_field, 'd')], axis=1)
    operation, expression = parts
    return _term_frame(kept, operation, expression, 't')


def _clean_key(key: Any) -> tuple:
    """A group key with its empty values as None (pandas gives NaN, which never equals itself)."""
    key = key if isinstance(key, tuple) else (key,)
    return tuple(None if (value is None or (isinstance(value, float) and math.isnan(value))) else value for value in key)


def _group_components(parts: pd.DataFrame, group_keys: pd.DataFrame) -> dict[tuple, dict[str, Any]]:
    """The components of a KPI for each group: sums and counts, and the sketches of the bucketed values."""
    if parts.empty:
        return {}
    keys = group_keys.loc[parts.index]
    key_columns = list(keys.columns)
    combined = pd.concat([keys, parts], axis=1)
    sums = [column for column in parts.columns if not column.endswith('k')]
    result: dict[tuple, dict[str, Any]] = {}
    grouped = combined.groupby(key_columns, dropna=False, sort=False)
    totals = grouped[sums].sum(min_count=1) if sums else None
    if totals is not None:
        # (Read as arrays: the same values as row by row, much faster over many groups.)
        values = totals.to_numpy(dtype=float, na_value=float('nan'))
        for key, row in zip(totals.index, values.tolist()):
            result[_clean_key(key)] = {column: (None if value != value else float(value)) for column, value in zip(sums, row)}
    for column in (column for column in parts.columns if column.endswith('k')):
        buckets = combined[[*key_columns, column]].dropna(subset=[column])
        if buckets.empty:
            continue
        counts = buckets.groupby([*key_columns, column], dropna=False, sort=False).size()
        for index, amount in counts.items():
            key, bucket = _clean_key(tuple(index[:-1])), index[-1]
            result.setdefault(key, {}).setdefault(column, {})[str(bucket)] = int(amount)
    return result


def merge_components(target: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    """Add the components of a group to those of others: sums (None while none had a value), counts and sketches."""
    for name, value in source.items():
        if isinstance(value, dict):
            sketch = target.setdefault(name, {})
            for bucket, amount in value.items():
                sketch[bucket] = sketch.get(bucket, 0) + amount
        elif value is not None:
            current = target.get(name)
            target[name] = value if current is None else current + value
        else:
            target.setdefault(name, None)
    return target


def _term_value(components: dict[str, Any], operation: str, expression: str, prefix: str) -> tuple[float | None, int]:
    """A term's value and count, as the engine aggregates it (``scoring._aggregate_term``)."""
    kind = _term_kind(operation, expression)
    count = int(components.get(f'{prefix}c') or 0)
    if kind in {'condition', 'count'}:
        total = components.get(f'{prefix}s') or 0.0
        return float(total), int(total)
    if not count:
        return None, 0
    if kind == 'sketch':
        sketch = components.get(f'{prefix}k') or {}
        return _sketch_quantile(sketch, 0.5 if operation == 'MEDIAN' else 0.9), count
    total = components.get(f'{prefix}s')
    if total is None:
        return None, 0
    return (float(total) / count if operation == 'AVG' else float(total)), count


def metric_value(components: dict[str, Any] | None, metric: dict[str, Any]) -> tuple[float | None, int]:
    """A KPI's value and sample count from the components of its groups (``scoring._aggregate``)."""
    if not components:
        components = {}
    shape, parts = _parse_formula(metric['calculation']['formula'])
    if shape == 'packet':
        sent = components.get('ss')
        if sent is None or sent <= 0:
            return None, 0
        return float(100 * (components.get('ls') or 0.0) / sent), int(components.get('sc') or 0)
    if shape == 'ratio':
        multiplier, numerator_operation, expression, denominator_operation, denominator_field = parts
        numerator, _count = _term_value(components, numerator_operation, expression, 'n')
        denominator, count = _term_value(components, denominator_operation, denominator_field, 'd')
        if numerator is None or denominator is None or denominator == 0:
            return None, 0
        return float((100 if multiplier else 1) * numerator / denominator), count
    operation, expression = parts
    return _term_value(components, operation, expression, 't')


# ---------------------------------------------------------------------------------------------------------------------
# Indexing the CDRs

def file_sha256(repository: Any, row: Any) -> str:
    """The SHA-256 of the whole source file of a CDR (about half a second per GB), kept until the file changes. A file
    that only moved (a renamed or duplicated workspace), with the same size and modification time, keeps its hash."""
    dataset_id = int(row['id'])
    path = Path(str(row['stored_path'] or ''))
    try:
        stat = path.stat()
    except OSError:
        return ''
    with repository.connection() as connection:
        cached = connection.execute(f'SELECT * FROM {HISTORY_FILES_TABLE} WHERE dataset_id = ?', (dataset_id,)).fetchone()
    if (cached and int(cached['file_size']) == stat.st_size
            and float(cached['file_mtime']) == stat.st_mtime and cached['file_sha256']):
        if cached['stored_path'] != str(path):
            with repository.connection() as connection:
                connection.execute(f'UPDATE {HISTORY_FILES_TABLE} SET stored_path = ? WHERE dataset_id = ?', (str(path), dataset_id))
        return str(cached['file_sha256'])
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
    value = digest.hexdigest()
    with repository.connection() as connection:
        connection.execute(
            f'INSERT OR REPLACE INTO {HISTORY_FILES_TABLE} (dataset_id, stored_path, file_size, file_mtime, file_sha256) '
            'VALUES (?, ?, ?, ?, ?)', (dataset_id, str(path), stat.st_size, stat.st_mtime, value))
    return value


def source_key(repository: Any, row: Any, datasets: dict[int, Any] | None = None,
               exclusions: ExclusionScope | None = None, *, with_enrichment: bool = False) -> tuple[str, str]:
    """The key of a CDR as processed (the SHA-256 of its file and the signature of its processing) and the file hash.

    Without its source file (an input removed to save space), the CDR is identified by its name and processing. The
    Excluded Calls lists that leave calls of it out (``exclusions``, read when not given) are part of its processing.
    """
    dataset_id = int(row['id'])
    sha = file_sha256(repository, row)
    datasets = datasets if datasets is not None else {int(item['id']): item for item in repository.list_datasets()}
    exclusions = exclusions if exclusions is not None else load_exclusions(repository, datasets.values())

    def mapping_file(field: str) -> str:
        mapping = datasets.get(int(row[field])) if row[field] else None
        return file_sha256(repository, mapping) if mapping is not None else ''

    fields = {
        'v': HISTORY_VERSION, 'file': sha or str(row['file_name'] or ''), 'kind': str(row['dataset_kind'] or ''),
        'nr_mode': str(row['nr_mode'] or ''), 'processed_at': str(row['processed_at'] or ''),
        'updated_at': str(row['updated_at'] or ''), 'normalization_version': int(row['normalization_version'] or 1),
        'vendor_mapping_applied': int(row['vendor_mapping_applied'] or 0),
        'region_mapping': (int(row['region_mapping_applied'] or 0), mapping_file('region_mapping_dataset_id')),
        'cluster_mapping': (int(row['cluster_mapping_applied'] or 0), mapping_file('cluster_mapping_dataset_id')),
        'row_count': int(repository.profile_row_count(row)),
        # The map areas of the tests, kept in the rows in the background, do not change the components; nor do the
        # fields other sources add to its tests (``with_enrichment``: the key as it was before they were left out).
        'columns': sorted(str(column) for column in repository.list_dataset_row_columns(dataset_id)
                          if column not in {'Map_Area', 'Map_Area_Country'}
                          and (with_enrichment or not is_enrichment_field(column))),
    }
    if excluded_calls := exclusions.signature(dataset_id):
        fields['excluded_calls'] = excluded_calls
    signature = json.dumps(fields, sort_keys=True, ensure_ascii=False)
    return f"{sha[:24] or 'nofile'}:{hashlib.sha1(signature.encode('utf-8')).hexdigest()[:16]}", sha


def _ready_cdrs(repository: Any) -> dict[int, Any]:
    # The tables of rows of the workspace, read at once.
    with repository.connection() as connection:
        tables = {str(row[0]) for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'dataset_rows_%'")}
    return {
        int(row['id']): row for row in repository.list_datasets()
        if str(row['dataset_kind'] or '').casefold() in CDR_KINDS and str(row['status'] or '').casefold() == 'ready'
        and repository.dataset_rows_table_name(int(row['id'])) in tables
    }


def _rename_source(repository: Any, old: str, new: str) -> None:
    with repository.connection() as connection:
        if connection.execute(f'SELECT 1 FROM {HISTORY_SOURCES_TABLE} WHERE source_key = ?', (new,)).fetchone():
            return
        connection.execute(f'UPDATE {HISTORY_SOURCES_TABLE} SET source_key = ? WHERE source_key = ?', (new, old))
        connection.execute(f'UPDATE {HISTORY_TABLE} SET source_key = ? WHERE source_key = ?', (new, old))


def history_changes(repository: Any) -> tuple[list[tuple[Any, str, str]], dict[str, dict[str, Any]]]:
    """The CDRs to index (new, changed, or without a KPI of the workspace) with their source key and file hash, and
    the KPIs of the workspace."""
    ensure_history_tables(repository)
    metrics = workspace_metrics(repository)
    all_datasets = {int(row['id']): row for row in repository.list_datasets()}
    with repository.connection() as connection:
        indexed = {str(row['source_key']): set(json.loads(row['metrics_json'] or '{}')) for row in connection.execute(
            f'SELECT source_key, metrics_json FROM {HISTORY_SOURCES_TABLE}').fetchall()}
    exclusions = load_exclusions(repository, all_datasets.values())
    changed = []
    for row in _ready_cdrs(repository).values():
        # A CDR whose excluded calls are still being looked for is indexed once they are found.
        if exclusions.pending(int(row['id'])):
            continue
        key, sha = source_key(repository, row, all_datasets, exclusions)
        kind = str(row['dataset_kind']).casefold()
        wanted = {signature for signature, metric in metrics.items() if metric['source_kind'] == kind}
        if key not in indexed:
            # Indexed before the enrichment fields were left out of its key: the same components, under the new key.
            legacy, _sha = source_key(repository, row, all_datasets, exclusions, with_enrichment=True)
            if legacy != key and legacy in indexed:
                _rename_source(repository, legacy, key)
                indexed[key] = indexed.pop(legacy)
        if key not in indexed or not wanted <= indexed[key]:
            changed.append((row, key, sha))
    return changed, metrics


def _dataset_frame(repository: Any, dataset_id: int, kind: str,
                   excluded_call_lists: Iterable[int] = ()) -> tuple[pd.DataFrame, list[str]]:
    """The rows of a CDR with the scoring columns of its type under their canonical names, and the columns it has
    (without the calls of the Excluded Calls lists given)."""
    available = repository.list_dataset_row_columns(dataset_id)
    wanted = [*required_input_columns(kind), *(alias for aliases in DIMENSION_SOURCES.values() for alias in aliases),
              *START_TIME_COLUMNS]
    selected = list(dict.fromkeys(resolved for name in wanted if (resolved := resolve_column_name(available, name))))
    excluded_call_lists = list(excluded_call_lists)
    source = (repository.load_dataset_rows(dataset_id, selected, {},
                                           **({'excluded_call_lists': excluded_call_lists} if excluded_call_lists else {}))
              if selected else pd.DataFrame())
    frame = pd.DataFrame(index=source.index)
    present = []
    for field in required_input_columns(kind):
        if field in {'Operator', 'Campaign', 'G_Level_1', 'G_Level_2'}:
            continue
        column = resolve_column_name(source.columns, field)
        if column is not None:
            frame[field] = source[column]
            present.append(field)
        else:
            # A column the CDR lacks counts as empty, as in a calculation over several CDRs.
            frame[field] = pd.Series(float('nan'), index=source.index)
    for dimension, aliases in DIMENSION_SOURCES.items():
        column = next((resolved for alias in aliases if (resolved := resolve_column_name(source.columns, alias))), None)
        frame[dimension] = source[column] if column is not None else None
        if column is not None:
            present.append(dimension)
    start = next((column for name in START_TIME_COLUMNS if (column := resolve_column_name(source.columns, name))), None)
    if start is not None:
        frame['day'] = period_labels(source[start], 'Daily')
        present.append('day')
    else:
        frame['day'] = None
    return frame, present


def _missing_metric_columns(frame: pd.DataFrame, present: list[str], metric: dict[str, Any]) -> str | None:
    """The first column a KPI needs that the CDR lacks (its value is then missing, with a warning)."""
    calculation = metric['calculation']
    names = set(re.findall(r'\b([A-Za-z_][A-Za-z0-9_]*)\b', calculation['formula'])) | {
        str(field).removesuffix(' contains') for field in calculation['filters']}
    for name in sorted(names):
        if name in frame.columns and name not in present and name not in DIMENSIONS:
            return name
    return None


def index_dataset(repository: Any, row: Any, metrics: dict[str, dict[str, Any]], key: str = '',
                  sha: str = '') -> dict[str, Any]:
    """Read a CDR once and store the components of every KPI of its type for each of its day and area groups."""
    dataset_id = int(row['id'])
    exclusions = load_exclusions(repository)
    if not key:
        key, sha = source_key(repository, row, exclusions=exclusions)
    kind = str(row['dataset_kind']).casefold()
    frame, present = _dataset_frame(repository, dataset_id, kind, exclusions.list_ids_for(dataset_id))
    for dimension in DIMENSIONS:
        frame[dimension] = frame[dimension].map(lambda value: None if pd.isna(value) else str(value))
    group_keys = frame[list(DIMENSIONS)]
    groups: dict[tuple, dict[str, Any]] = {}
    row_counts = group_keys.groupby(list(DIMENSIONS), dropna=False, sort=False).size()
    for group_key, amount in row_counts.items():
        groups[_clean_key(group_key)] = {'rows': int(amount), 'metrics': {}}
    indexed_metrics: dict[str, str] = {}
    for signature, metric in metrics.items():
        if metric['source_kind'] != kind:
            continue
        # A column the CDR lacks is empty in its rows (as when several CDRs are scored together); the KPI is
        # missing, with a warning, only when every CDR of a calculation lacks it.
        indexed_metrics[signature] = _missing_metric_columns(frame, present, metric) or ''
        try:
            parts = _metric_frame(frame, metric)
        except KeyError as error:
            indexed_metrics[signature] = str(error.args[0])
            continue
        for group_key, components in _group_components(parts, group_keys).items():
            groups[group_key]['metrics'][signature] = components
    row_count = repository.dataset_row_count(dataset_id)
    days = sorted(group_key[0] for group_key in groups if group_key[0])
    campaigns = sorted({group_key[1] for group_key in groups if group_key[1]})
    stage = dataset_cdr_stage(kind, row['cdr_stage'] if 'cdr_stage' in row.keys() else None, row['file_name']) or ''
    with repository.connection() as connection:
        # The CDR processed again replaces the history of its former processing of the same file (the history of
        # another file, even of a deleted CDR whose ID was given to this one, is kept).
        stale = [str(item[0]) for item in connection.execute(
            f'SELECT source_key FROM {HISTORY_SOURCES_TABLE} WHERE source_key = ? OR (dataset_id = ? AND file_sha256 = ?)',
            (key, dataset_id, sha)).fetchall()]
        for stale_key in stale:
            connection.execute(f'DELETE FROM {HISTORY_TABLE} WHERE source_key = ?', (stale_key,))
            connection.execute(f'DELETE FROM {HISTORY_SOURCES_TABLE} WHERE source_key = ?', (stale_key,))
        connection.executemany(
            f"INSERT INTO {HISTORY_TABLE} (source_key, {', '.join(DIMENSIONS)}, row_count, components_json) "
            f"VALUES (?, {', '.join('?' for _ in DIMENSIONS)}, ?, ?)",
            [(key, *group_key, group['rows'], json.dumps(group['metrics'], separators=(',', ':')))
             for group_key, group in groups.items()],
        )
        connection.execute(
            f'INSERT INTO {HISTORY_SOURCES_TABLE} (source_key, file_sha256, dataset_id, kind, nr_mode, cdr_stage, name, '
            'campaigns_json, metrics_json, columns_json, row_count, group_count, first_day, last_day, indexed_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (key, sha, dataset_id, kind, str(row['nr_mode'] or ''), stage, str(row['file_name'] or ''),
             json.dumps(campaigns, ensure_ascii=False), json.dumps(indexed_metrics), json.dumps(present), row_count,
             len(groups), days[0] if days else '', days[-1] if days else '',
             pd.Timestamp.now().isoformat(timespec='seconds')),
        )
    return {'dataset_id': dataset_id, 'source_key': key, 'groups': len(groups), 'rows': row_count}


def sync_history(repository: Any, progress: Callable[[int, int, str], None] | None = None) -> dict[str, Any]:
    """Index the new or changed CDRs (the history of the deleted ones is kept), once the calls of the Excluded Calls
    lists are found in them."""
    match_exclusions(repository, (lambda done, total, name: progress(done, total, f'{EXCLUSIONS_STEP}{name}'))
                     if progress else None)
    changed, metrics = history_changes(repository)
    for index, (row, key, sha) in enumerate(changed):
        if progress:
            progress(index, len(changed), str(row['file_name'] or ''))
        index_dataset(repository, row, metrics, key, sha)
    return {'indexed': len(changed)}


def history_status(repository: Any) -> dict[str, Any]:
    changed, _metrics = history_changes(repository)
    with repository.connection() as connection:
        indexed, groups, last = connection.execute(
            f'SELECT COUNT(*), COALESCE(SUM(group_count), 0), MAX(indexed_at) FROM {HISTORY_SOURCES_TABLE}').fetchone()
    return {'indexed': int(indexed or 0), 'groups': int(groups or 0), 'indexed_at': last or '',
            'pending': len(changed)}


# ---------------------------------------------------------------------------------------------------------------------
# Scoring from the history

def history_covers(repository: Any, dataset_ids: Iterable[int], levels: Iterable[str],
                   configuration: dict[str, Any], context_filters: dict[str, list[str]] | None = None) -> bool:
    """Whether every CDR is indexed at its current revision with every KPI of the methodology, and the split and
    filters are dimensions of the history."""
    return not history_gap(repository, dataset_ids, levels, configuration, context_filters)


def history_gap(repository: Any, dataset_ids: Iterable[int], levels: Iterable[str],
                configuration: dict[str, Any], context_filters: dict[str, list[str]] | None = None) -> str:
    """Why a calculation cannot be done from the Scoring History, or '' when it can."""
    try:
        _dimensions(levels)
    except HistoryUnavailable:
        return 'the Scoring History does not keep this Break down by'
    if any(values and field not in FILTER_DIMENSIONS for field, values in (context_filters or {}).items()):
        return 'the Scoring History does not keep these filters'
    ensure_history_tables(repository)
    config = validate_scoring_configuration(configuration)
    ids = [int(value) for value in dataset_ids]
    # The CDRs of the workspace are read once for every selected CDR.
    ready = _ready_cdrs(repository)
    all_datasets = {int(row['id']): row for row in repository.list_datasets()}
    exclusions = load_exclusions(repository, all_datasets.values())
    waiting = sum(1 for dataset_id in ids if exclusions.pending(dataset_id))
    if waiting:
        return f'the Excluded Calls are still being found in {waiting} of its {len(ids)} CDRs'
    missing = 0
    for dataset_id in ids:
        try:
            _sources(repository, [dataset_id], config, ready=ready, all_datasets=all_datasets, exclusions=exclusions)
        except HistoryUnavailable:
            missing += 1
    if missing:
        return f'the Scoring History is still indexing {missing} of its {len(ids)} CDRs'
    return ''


def _dimensions(levels: Iterable[str]) -> list[str]:
    dimensions = []
    for level in levels:
        identity = column_identity(level)
        canonical = {'operator': 'Operator', 'region': 'Region', 'cluster': 'Cluster', 'city': 'City', 'vendor': 'Vendor',
                     'ranvendor': 'Vendor', 'campaign': 'Campaign', 'datasettype': 'Dataset Type',
                     'datasetkind': 'Dataset Type'}.get(identity)
        if canonical is None:
            raise HistoryUnavailable(f'Unsupported scoring level: {level}')
        if canonical not in dimensions:
            dimensions.append(canonical)
    if 'Operator' not in dimensions:
        dimensions.append('Operator')
    return dimensions


def _sources(repository: Any, dataset_ids: list[int], config: dict[str, Any], *, ready: dict[int, Any] | None = None,
             all_datasets: dict[int, Any] | None = None, exclusions: ExclusionScope | None = None) -> dict[int, Any]:
    """The history source of each selected CDR, at its current file and processing, with every KPI of the methodology
    (``ready``, ``all_datasets`` and ``exclusions``: the CDRs of the workspace and its Excluded Calls when they are
    already read)."""
    datasets = ready if ready is not None else _ready_cdrs(repository)
    all_datasets = all_datasets if all_datasets is not None else {int(row['id']): row for row in repository.list_datasets()}
    exclusions = exclusions if exclusions is not None else load_exclusions(repository, all_datasets.values())
    keys = {}
    for dataset_id in dataset_ids:
        row = datasets.get(int(dataset_id))
        if row is None:
            raise HistoryUnavailable(f'CDR {dataset_id} is not ready.')
        keys[int(dataset_id)] = source_key(repository, row, all_datasets, exclusions)[0]
        # (Indexed before the enrichment fields were left out of its key: renamed to the key it has now.)
        with repository.connection() as connection:
            known = connection.execute(f'SELECT 1 FROM {HISTORY_SOURCES_TABLE} WHERE source_key = ?',
                                       (keys[int(dataset_id)],)).fetchone()
        if known is None:
            legacy = source_key(repository, row, all_datasets, exclusions, with_enrichment=True)[0]
            if legacy != keys[int(dataset_id)]:
                _rename_source(repository, legacy, keys[int(dataset_id)])
    with repository.connection() as connection:
        indexed = {str(row['source_key']): row for row in connection.execute(
            f'SELECT * FROM {HISTORY_SOURCES_TABLE} WHERE source_key IN ({", ".join("?" for _ in keys) or "NULL"})',
            list(keys.values())).fetchall()}
    sources = {}
    for dataset_id, key in keys.items():
        source = indexed.get(key)
        if source is None:
            raise HistoryUnavailable(f'CDR {dataset_id} is not in the Scoring History at its current processing.')
        kind_signatures = {metric_signature(metric) for metric in config['metrics'] if metric['source_kind'] == source['kind']}
        if not kind_signatures <= set(json.loads(source['metrics_json'] or '{}')):
            raise HistoryUnavailable(f'CDR {dataset_id} has no history of every KPI of the methodology.')
        sources[dataset_id] = source
    return sources


_PERIODS: dict[tuple[str, str], str | None] = {}


def _period(day: str, time_split: str) -> str | None:
    """The period of a day, as the engine labels the start times (2026-W07, 2026-07, 2026-Q3...)."""
    key = (day, time_split)
    if key not in _PERIODS:
        _PERIODS[key] = period_labels(pd.Series([day]), time_split).iloc[0]
    return _PERIODS[key]


def _matcher(values: Iterable[str]) -> Any:
    """The values a filter keeps, trimmed and in lower case, among which patterns (VF*; see value_patterns)."""
    from src.modules.cdr.value_patterns import ValueSet
    return ValueSet(values, normalize=str.lower)


class _SourceRecords:
    """The groups of a history source as columns, read once and kept (see _source_records): the dimensions and rows of
    each group, and per KPI signature its sums and counts (NaN where a group has none) and the buckets of its sketches."""

    def __init__(self, records: list[Any]) -> None:
        self._load([{dimension: record[dimension] for dimension in DIMENSIONS} for record in records],
                   [int(record['row_count']) for record in records],
                   [json.loads(record['components_json']) for record in records])

    @classmethod
    def of_groups(cls, values: list[dict[str, Any]], rows: list[int], metrics: list[dict[str, Any]]) -> '_SourceRecords':
        """Groups worked out from rows (see calculate_scoring_from_frames) instead of read from the history."""
        found = cls.__new__(cls)
        found._load(values, rows, metrics)
        return found

    def _load(self, values: list[dict[str, Any]], rows: list[int], decoded: list[dict[str, Any]]) -> None:
        import numpy as np

        self.values = values
        self.rows = np.array(rows, dtype=np.int64)
        self.signatures: dict[str, dict[str, Any]] = {}
        self._held: dict[str, Any] = {}
        size = len(decoded)
        for index, metrics in enumerate(decoded):
            for signature, components in metrics.items():
                entry = self.signatures.get(signature)
                if entry is None:
                    entry = self.signatures[signature] = {'scalars': {}, 'sketches': {}}
                    self._held[signature] = np.zeros(size, dtype=bool)
                self._held[signature][index] = True
                for name, value in components.items():
                    if isinstance(value, dict):
                        sketch = entry['sketches'].setdefault(name, ([], [], []))
                        for bucket, amount in value.items():
                            sketch[0].append(index)
                            sketch[1].append(bucket)
                            sketch[2].append(amount)
                    else:
                        column = entry['scalars'].get(name)
                        if column is None:
                            column = entry['scalars'][name] = [np.full(size, np.nan), np.zeros(size, dtype=bool), True]
                        column[1][index] = True
                        if value is not None:
                            column[0][index] = value
                            if not isinstance(value, int) or isinstance(value, bool):
                                column[2] = False
        for entry in self.signatures.values():
            for name, (indexes, buckets, amounts) in list(entry['sketches'].items()):
                entry['sketches'][name] = (np.array(indexes, dtype=np.int64), np.array(buckets, dtype=object),
                                           np.array(amounts, dtype=np.int64))
        self.size = size

    def has(self, index: int, signature: str) -> bool:
        held = self._held.get(signature)
        return bool(held is not None and held[index])

    def components(self, index: int, signature: str) -> dict[str, Any]:
        """The components of one group for a KPI signature, as the history keeps them."""
        entry = self.signatures.get(signature)
        if entry is None or not self.has(index, signature):
            return {}
        found: dict[str, Any] = {}
        for name, (values, present, integer) in entry['scalars'].items():
            if present[index]:
                value = values[index]
                found[name] = None if value != value else (int(value) if integer else float(value))
        for name, (indexes, buckets, amounts) in entry['sketches'].items():
            chosen = indexes == index
            if chosen.any():
                found[name] = {str(bucket): int(amount) for bucket, amount in zip(buckets[chosen], amounts[chosen])}
        return found


class _RecordsView:
    """Groups of a _SourceRecords with other dimensions, each one group of it (``positions``), some of them several times:
    the same components added up under other values (see core node scoring)."""

    def __init__(self, base: _SourceRecords, positions: list[int], values: list[dict[str, Any]]) -> None:
        import numpy as np

        self.base, self.positions, self.values = base, positions, values
        self.rows = base.rows[np.asarray(positions, dtype=np.int64)] if positions else np.zeros(0, dtype=np.int64)


# The groups of the history sources read last, as columns (a source never changes: its key names its file and its
# processing), up to this many groups in all.
_RECORDS_KEPT_GROUPS = 400_000
_records_kept: dict[tuple[str, str], _SourceRecords] = {}
_records_guard = Lock()


def _source_records(repository: Any, key: str) -> _SourceRecords:
    """The groups of a history source as columns, kept between calculations."""
    cache_key = (str(Path(str(getattr(repository, 'db_path', ''))).resolve()), key)
    with _records_guard:
        found = _records_kept.pop(cache_key, None)
        if found is not None:
            _records_kept[cache_key] = found
            return found
    with repository.connection() as connection:
        rows = connection.execute(
            f"SELECT {', '.join(DIMENSIONS)}, row_count, components_json FROM {HISTORY_TABLE} WHERE source_key = ?",
            (key,)).fetchall()
    found = _SourceRecords(rows)
    with _records_guard:
        _records_kept[cache_key] = found
        while len(_records_kept) > 1 and sum(item.size for item in _records_kept.values()) > _RECORDS_KEPT_GROUPS:
            _records_kept.pop(next(iter(_records_kept)))
    return found


def warm_records(repository: Any, budget_seconds: float = 10.0) -> int:
    """Read into memory the history of the ready CDRs not kept yet, the newest first (while the server is idle, so the
    first scoring after a restart does not read it): for ``budget_seconds`` at most each time. Returns how many."""
    started = time.monotonic()
    try:
        config = validate_scoring_configuration(repository.get_scoring_configuration())
    except Exception:  # noqa: BLE001 - without a methodology there is nothing to score yet
        return 0
    ready = _ready_cdrs(repository)
    all_datasets = {int(row['id']): row for row in repository.list_datasets()}
    exclusions = load_exclusions(repository, all_datasets.values())
    workspace = str(Path(str(getattr(repository, 'db_path', ''))).resolve())
    loaded = 0
    for dataset_id in sorted(ready, reverse=True):
        with _records_guard:
            if sum(item.size for item in _records_kept.values()) >= _RECORDS_KEPT_GROUPS:
                break
        try:
            source = _sources(repository, [dataset_id], config, ready=ready, all_datasets=all_datasets,
                              exclusions=exclusions)[dataset_id]
        except HistoryUnavailable:
            continue
        with _records_guard:
            if (workspace, str(source['source_key'])) in _records_kept:
                continue
        _source_records(repository, str(source['source_key']))
        loaded += 1
        if time.monotonic() - started > budget_seconds:
            break
    return loaded


def _merged(entries: list[tuple[Any, int, int, frozenset]], slots: int) -> list[dict[str, dict[str, Any]]]:
    """The components of each group (slot) adding up the records of ``entries`` ((records, index, slot, signatures left
    out), in their order): as merge_components adds them record after record, sums in the same order."""
    import numpy as np

    merged: list[dict[str, dict[str, Any]]] = [{} for _ in range(slots)]
    if not entries:
        return merged
    # Runs of consecutive entries of the same source.
    runs: list[tuple[Any, list[int], list[int], list[frozenset]]] = []
    for records, index, slot, dropped in entries:
        if not runs or runs[-1][0] is not records:
            runs.append((records, [], [], []))
        runs[-1][1].append(index)
        runs[-1][2].append(slot)
        runs[-1][3].append(dropped)
    signatures = list(dict.fromkeys(signature for records, *_rest in runs for signature in records.signatures))
    for signature in signatures:
        totals: dict[str, Any] = {}
        sketch_parts: dict[str, list[Any]] = {}
        held_any = np.zeros(slots, dtype=bool)
        for records, indexes, run_slots, dropped in runs:
            entry = records.signatures.get(signature)
            if entry is None:
                continue
            indexes_array = np.asarray(indexes, dtype=np.int64)
            slots_array = np.asarray(run_slots, dtype=np.int64)
            keep = records._held[signature][indexes_array]
            if any(dropped):
                keep = keep & np.array([signature not in item for item in dropped], dtype=bool)
            if not keep.any():
                continue
            indexes_array, slots_array = indexes_array[keep], slots_array[keep]
            held_any[slots_array] = True
            for name, (values, present, integer) in entry['scalars'].items():
                total = totals.get(name)
                if total is None:
                    total = totals[name] = [np.zeros(slots), np.zeros(slots, dtype=np.int64),
                                            np.zeros(slots, dtype=bool), np.ones(slots, dtype=bool)]
                chosen = values[indexes_array]
                total[2][slots_array[present[indexes_array]]] = True
                valued = ~np.isnan(chosen)
                np.add.at(total[0], slots_array[valued], chosen[valued])
                np.add.at(total[1], slots_array[valued], 1)
                if not integer:
                    total[3][slots_array[valued]] = False
            if entry['sketches']:
                # (A record can add up in several groups, such as the groups of Regions that hold its Region.)
                pairs = pd.DataFrame({'record': indexes_array, 'slot': slots_array})
                for name, (sketch_indexes, buckets, amounts) in entry['sketches'].items():
                    joined = pd.DataFrame({'record': sketch_indexes, 'bucket': buckets, 'amount': amounts}).merge(
                        pairs, on='record', how='inner', sort=False)
                    if not joined.empty:
                        sketch_parts.setdefault(name, []).append((joined['slot'].to_numpy(), joined['bucket'].to_numpy(),
                                                                  joined['amount'].to_numpy()))
        for slot in np.flatnonzero(held_any):
            merged[int(slot)][signature] = {}
        for name, (sums, counts, present, integer) in totals.items():
            for slot in np.flatnonzero(present):
                components = merged[int(slot)].setdefault(signature, {})
                if counts[slot]:
                    components[name] = int(sums[slot]) if integer[slot] else float(sums[slot])
                else:
                    components.setdefault(name, None)
        for name, parts in sketch_parts.items():
            frame = pd.DataFrame({'slot': np.concatenate([part[0] for part in parts]),
                                  'bucket': np.concatenate([part[1] for part in parts]),
                                  'amount': np.concatenate([part[2] for part in parts])})
            for (slot, bucket), amount in frame.groupby(['slot', 'bucket'], sort=False)['amount'].sum().items():
                merged[int(slot)].setdefault(signature, {}).setdefault(name, {})[str(bucket)] = int(amount)
    return merged


class HistoryReads(NamedTuple):
    """What a calculation reads of the workspace, read once for every calculation of the same CDRs and methodology: with
    it a calculation reads nothing else, so it can be worked out in another process (see saved_scorings)."""
    sources: dict[int, Any]
    records: dict[int, Any]
    mapping_names: Any
    nr_modes: dict[int, str]
    out_of_scope: dict[str, set[str]]
    windows: dict[int, str]


def read_history(repository: Any, dataset_ids: Iterable[int], configuration: dict | None,
                 given: dict[int, tuple[dict[str, Any], Any]] | None = None) -> HistoryReads:
    """What calculate_scoring_from_history reads (``given``: the groups of each source worked out from rows)."""
    config = validate_scoring_configuration(configuration)
    dataset_ids = [int(value) for value in dataset_ids]
    sources = {key: item[0] for key, item in given.items()} if given is not None else _sources(repository, dataset_ids, config)
    # The NR Mode of each CDR now (Workspace can change it after the CDR was indexed): NSA vs SA names its campaigns with
    # it, and the operators out of scope in it (the NR Modes of the Operator Maps) are left out.
    chosen = set(dataset_ids)
    nr_modes = {int(row['id']): dataset_nr_mode(row['dataset_kind'], row['nr_mode'], row['file_name'])
                for row in repository.list_datasets() if int(row['id']) in chosen}
    # A Daily CDR read with the Weekly CDR before it gives only its days after the Weekly CDR (ticket #213).
    from src.modules.cdr.cdr_stage import row_windows
    return HistoryReads(
        sources, {key: item[1] for key, item in given.items()} if given is not None
        else {key: _source_records(repository, str(source['source_key'])) for key, source in sources.items()},
        repository.list_operator_mappings() if hasattr(repository, 'list_operator_mappings') else [], nr_modes,
        {mode: {name.casefold() for name in out_of_scope_operators(repository, mode)} for mode in NR_MODES},
        {} if given is not None else row_windows(repository, dataset_ids))


def calculate_scoring_from_history(
    repository: Any, dataset_ids: Iterable[int], levels: Iterable[str] = ('Operator',), *,
    baseline_operator: str = 'EE', configuration: dict | None = None, baseline_aliases: Iterable[str] = (),
    operator_mappings: dict[str, str] | None = None, context_filters: dict[str, list[str]] | None = None,
    time_split: str | None = None, cities: Iterable[str] | None = None, vendor_operators: Iterable[str] = (),
    nr_mode_campaigns: bool = False, region_groups: Iterable[dict[str, Any]] | None = None,
    given: dict[int, tuple[dict[str, Any], '_SourceRecords']] | None = None, reads: HistoryReads | None = None,
) -> dict[str, Any]:
    """The scoring of the CDRs at the split and filters, as ``scoring.calculate_scoring`` calculates it from their rows,
    from the Scoring History (without the points-lost map, which needs the rows of the tests).

    ``cities`` keeps the tests of those cities (the separate cities of a National & area summary); ``region_groups``
    ([{name, regions}]) keeps the tests of each group of Regions, their Region named after the group; ``vendor_operators``
    are the operator names the Vendor filter removes from vendor names, as when the CDR rows are loaded. ``reads``: what
    it reads of the workspace, already read (read_history). With
    ``nr_mode_campaigns`` (NSA vs SA) each campaign and period names the NR Mode of its CDR, as the rows are loaded then.
    """
    config = validate_scoring_configuration(configuration)
    dataset_ids = [int(value) for value in dataset_ids]
    dimensions = _dimensions(levels)
    # (``given``: the groups of each source worked out from rows, see calculate_scoring_from_frames.)
    sources, source_records, mapping_names, nr_modes, out_of_scope, windows = (
        reads if reads is not None else read_history(repository, dataset_ids, config, given))
    metrics = config['metrics']
    signatures = {metric['code']: metric_signature(metric) for metric in metrics}
    # The days whose tests the Excluded KPIs of the methodology leave out, by KPI.
    kpi_windows = exclusion_windows(config)
    baseline_aliases = list(dict.fromkeys(
        [str(baseline_operator), *(str(alias).strip() for alias in baseline_aliases if str(alias).strip())]))
    campaign_selected = 'Campaign' in dimensions
    time_split = normalize_time_split(time_split) if campaign_selected else None
    group_fields = list(dict.fromkeys(['Campaign', *dimensions, 'environment']))
    keys = [_key_name(field) for field in group_fields]
    normalized_operator_mappings = {
        str(alias).strip().casefold(): str(canonical).strip()
        for alias, canonical in (operator_mappings or {}).items() if str(alias).strip() and str(canonical).strip()
    }
    environments = config['scope']['environments']
    # The context filters, matched as the CDR rows are loaded: trimmed and whatever their case.
    filters: dict[str, set[str]] = {}
    for field, values in (context_filters or {}).items():
        values = [str(value) for value in values or [] if str(value).strip()]
        if not values:
            continue
        if field == 'Vendor':
            values = [scoring_vendor_name(value, vendor_operators) for value in values]
        if field in {'Vendor', 'Operator_Vendor', 'Vendor_Operator'}:
            values = vendor_match_values(field, values, mapping_names)
        filters[FILTER_DIMENSIONS[field]] = _matcher(values)
    city_filter = _matcher(cities) if cities is not None else None
    groups = [(str(group['name']), {str(region).strip().lower() for region in group.get('regions') or []})
              for group in region_groups or [] if isinstance(group, dict) and group.get('name')]

    # The groups of the selected CDRs, by type, that the filters keep.
    rows_by_kind: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    present_by_kind: dict[str, set[str]] = {}
    missing_by_kind: dict[str, dict[str, set[str]]] = {}
    campaign_values: dict[str, str] = {}
    warnings: list[str] = []
    # Whether each value of a dimension passes its filter, worked out once per value.
    known_values: dict[tuple[str, Any], bool] = {}

    def kept_value(dimension: str, value: Any) -> bool:
        found = known_values.get((dimension, value))
        if found is None:
            allowed = city_filter if dimension == '__city' else filters[dimension]
            found = known_values[(dimension, value)] = (value or '').strip().lower() in allowed
        return found
    for dataset_id in dataset_ids:
        left_out = out_of_scope.get(nr_modes.get(dataset_id)) or set()
        after_day = windows.get(int(dataset_id))
        source = sources[dataset_id]
        kind = str(source['kind'])
        present = set(json.loads(source['columns_json'] or '[]'))
        # A filter that only leaves values out (every operator but Lebara) keeps a CDR without its column.
        if any(dimension not in present and allowed.includes for dimension, allowed in filters.items()):
            if {'vendor', 'operator_vendor'} & (set(filters) - present):
                # Loading the rows adds the Vendor column a vendor filter needs: they are read instead.
                raise HistoryUnavailable(f'CDR {dataset_id} has no Vendor column in the Scoring History.')
            continue
        indexed_metrics = json.loads(source['metrics_json'] or '{}')
        missing_by_kind.setdefault(kind, {})
        for signature, missing in indexed_metrics.items():
            missing_by_kind[kind].setdefault(signature, set()).add(missing)
        records = source_records[dataset_id]
        kept = []
        for index, record_values in enumerate(records.values):
            values = dict(record_values)
            if left_out and (values['operator'] or '').strip().casefold() in left_out:
                continue
            if after_day and str(values['day'] or '')[:10] <= after_day:
                continue
            if any(not kept_value(dimension, values[dimension]) for dimension in filters):
                continue
            if city_filter is not None and not kept_value('__city', values['city']):
                continue
            if nr_mode_campaigns:
                values[NR_MODE_COLUMN] = nr_modes.get(dataset_id)
                values['campaign'] = campaign_with_nr_mode(values['campaign'], values[NR_MODE_COLUMN])
            group_data = {'rows': int(records.rows[index]),
                          'record': (records.base, records.positions[index]) if isinstance(records, _RecordsView) else (records, index)}
            if region_groups is not None:
                # Once in each group of Regions that holds its Region, named after the group.
                region = (values['region'] or '').strip().lower()
                kept.extend(({**values, 'region': name}, group_data) for name, members in groups if region in members)
                continue
            kept.append((values, group_data))
        if not kept:
            continue
        rows_by_kind.setdefault(kind, []).extend(kept)
        present_by_kind.setdefault(kind, set()).update(present)
        for values, _group in kept:
            if values['campaign'] and values['campaign'].strip():
                campaign_values.setdefault(values['campaign'].strip().casefold(), values['campaign'].strip())
    if any(allowed.includes for allowed in filters.values()) and city_filter is None and region_groups is None:
        # (A city of the National & area summary without measurements is left out of it, with a warning; filters that
        # only leave values out, such as the operators the Operator Maps exclude, choose no CDR type.)
        labels = {'data': 'Data', 'voice': 'Voice', 'speech': 'Speech'}
        missing_kinds = [kind for kind in CDR_KINDS if not rows_by_kind.get(kind)]
        if missing_kinds:
            raise ValueError('Scoring context filters leave no matching processed rows for every required CDR type. '
                             f"Missing: {', '.join(labels[kind] for kind in missing_kinds)}.")
    for missing_kind in set(_FIELDS) - set(rows_by_kind):
        warnings.append(f'{missing_kind.title()} source is missing; full benchmark coverage is unavailable.')

    rows: list[dict[str, Any]] = []
    global_kpis: list[dict[str, Any]] = []
    test_counts: list[dict[str, Any]] = []
    for kind, kind_rows in rows_by_kind.items():
        present = present_by_kind[kind]
        needed = {'Operator': 'operator', 'Campaign': 'campaign', 'G_Level_1': 'g_level_1', 'G_Level_2': 'g_level_2',
                  **{level: LEVEL_DIMENSIONS[level] for level in dimensions if level != 'Dataset Type'}}
        missing_group = [field for field, dimension in needed.items() if dimension not in present]
        if missing_group:
            warnings.append(f'{kind.title()}: missing grouping columns: {", ".join(missing_group)}; no scores calculated.')
            continue
        kind_metrics = [metric for metric in metrics if metric['source_kind'] == kind]
        # The Excluded KPIs of the methodology: the components of their tests on those days are left out (those of a
        # KPI whose components another KPI kept shares are kept).
        kind_windows = {metric['code']: kpi_windows[metric['code']] for metric in kind_metrics
                        if metric['code'] in kpi_windows}
        shared = {signatures[metric['code']] for metric in kind_metrics if metric['code'] not in kind_windows}
        excluded_by_day: dict[Any, dict[str, dict[str, Any]]] = {}
        # The tests each exclusion left out, by group and KPI code.
        left_out: dict[tuple, dict[str, int]] = {}
        # The KPIs whose excluded days each group has tests on (of any KPI), by group.
        excluded_days: dict[tuple, set[str]] = {}
        codes_by_day: dict[Any, frozenset[str]] = {}

        def codes_excluded_on(day: Any) -> frozenset[str]:
            if day not in codes_by_day:
                codes_by_day[day] = frozenset(code for code, code_windows in kind_windows.items()
                                              if day_excluded(day, code_windows))
            return codes_by_day[day]

        def excluded_on(day: Any) -> dict[str, dict[str, Any]]:
            if day not in excluded_by_day:
                excluded_by_day[day] = {signatures[code]: metric for metric in kind_metrics
                                        if (code := metric['code']) in kind_windows and signatures[code] not in shared
                                        and day_excluded(day, kind_windows[code])}
            return excluded_by_day[day]
        # The operators named in the Vendor values (and the mapped ones) are removed from them, as in the engine.
        vendor_names = [*normalized_operator_mappings, *normalized_operator_mappings.values(),
                        *{values['operator'] for values, _group in kind_rows if values['operator'] is not None}]
        vendor_labels: dict[str | None, str] = {}
        # The groups, in the order the records first reach them, and the records each one adds up (see _merged).
        group_slots: dict[tuple, int] = {}
        group_entries: list[tuple[Any, int, int, frozenset]] = []
        base_slots: dict[tuple, int] = {}
        base_entries: list[tuple[Any, int, int, frozenset]] = []
        environment_slots: dict[tuple, int] = {}
        environment_entries: list[tuple[Any, int, int, frozenset]] = []
        base_environments: dict[tuple, dict[str, int]] = {}
        tests: dict[tuple, int] = {}
        invalid = 0
        for values, group in kind_rows:
            operator = values['operator']
            if operator is not None and normalized_operator_mappings:
                operator = normalized_operator_mappings.get(operator.strip().casefold(), operator.strip())
            if not campaign_selected:
                campaign = None
            elif time_split:
                campaign = _period(values['day'], time_split) if values['day'] else None
                if nr_mode_campaigns:
                    campaign = campaign_with_nr_mode(campaign, values[NR_MODE_COLUMN])
            else:
                campaign = values['campaign']
            matched = [name for name, context in environments.items()
                       if values['g_level_1'] == context['source_filters']['G_Level_1']
                       and ('G_Level_2' not in context['source_filters']
                            or values['g_level_2'] == context['source_filters']['G_Level_2'])]
            environment = matched[-1] if matched else None
            dimension_values = {'Campaign': campaign, 'Operator': operator, 'Dataset Type': kind.title()}
            for level in dimensions:
                if level == 'Vendor':
                    raw = values['vendor']
                    if raw not in vendor_labels:
                        vendor_labels[raw] = 'All' if raw is None else scoring_vendor_group(raw, vendor_names)
                    dimension_values['Vendor'] = vendor_labels[raw]
                elif level in {'Region', 'Cluster', 'City'}:
                    dimension_values[level] = values[LEVEL_DIMENSIONS[level]]
            valid = environment is not None and operator is not None and (campaign is not None or not campaign_selected)
            if not valid:
                invalid += group['rows']
            base = tuple(dimension_values.get(field) for field in group_fields if field != 'environment')
            skipped = excluded_on(values['day']) if kind_windows else {}
            records, index = group['record']
            # The KPIs whose components the Excluded KPIs leave out of this record.
            dropped = frozenset(signature for signature in skipped if records.has(index, signature)) if skipped else frozenset()
            if valid:
                tests[(*base, environment)] = tests.get((*base, environment), 0) + int(group['rows'])
                slot = group_slots.setdefault((*base, environment), len(group_slots))
                group_entries.append((records, index, slot, dropped))
                if kind_windows and (codes := codes_excluded_on(values['day'])):
                    excluded_days.setdefault((*base, environment), set()).update(codes)
                for signature in dropped:
                    count = metric_value(records.components(index, signature), skipped[signature])[1]
                    if count:
                        counts = left_out.setdefault((*base, environment), {})
                        counts[skipped[signature]['code']] = counts.get(skipped[signature]['code'], 0) + count
            if matched and operator is not None and (campaign is not None or not campaign_selected):
                base_entries.append((records, index, base_slots.setdefault(base, len(base_slots)), dropped))
                named = base_environments.setdefault(base, {})
                for name in matched:
                    if name not in named:
                        named[name] = environment_slots.setdefault((base, name), len(environment_slots))
                    environment_entries.append((records, index, named[name], dropped))
        if invalid:
            context = 'environment, operator or campaign' if campaign_selected else 'environment or operator'
            warnings.append(f'{kind.title()}: {invalid} rows have unsupported or missing {context} and were excluded.')
        merged_groups = _merged(group_entries, len(group_slots))
        grouped = {key: merged_groups[slot] for key, slot in group_slots.items()}
        merged_bases = _merged(base_entries, len(base_slots))
        merged_environments = _merged(environment_entries, len(environment_slots))
        global_grouped = {base: {'all': merged_bases[slot], 'environments': {
            name: merged_environments[environment_slot] for name, environment_slot in base_environments[base].items()}}
            for base, slot in base_slots.items()}

        def value_of(components: dict[str, Any], metric: dict[str, Any]) -> tuple[float | None, int]:
            missing = missing_by_kind.get(kind, {}).get(signatures[metric['code']], set())
            if missing and all(missing):
                warnings.append(f'{kind.title()}: {metric["code"]} requires missing column {sorted(missing)[0]}.')
                return None, 0
            return metric_value(components.get(signatures[metric['code']]), metric)

        test_counts.extend({**dict(zip(keys, group_key)), 'kind': kind, 'tests': count} for group_key, count in tests.items())
        for group_key, components in grouped.items():
            metadata = dict(zip(keys, group_key))
            for metric in kind_metrics:
                value, count = value_of(components, metric)
                context = metric['contexts'][metadata['environment']]
                excluded = left_out.get(group_key, {}).get(metric['code'], 0)
                # Excluded there (no value left, with tests of the group on its excluded days): its points go to others.
                flagged = value is None and (excluded or metric['code'] in excluded_days.get(group_key, ()))
                rows.append({**metadata, 'kpi_code': metric['code'], 'kpi': metric['kpi'], 'category': metric['category'],
                             'dataset_type': kind.title(), 'kpi_type': metric.get('kpi_type'),
                             'unit': metric.get('unit'), 'value': value, 'sample_count': count, 'score': None,
                             'weighted_points': None, 'max_points': context['max_points'],
                             **({EXCLUDED_TESTS: excluded} if excluded else {}),
                             **({EXCLUDED_FLAG: True} if flagged else {})})
        global_keys = [_key_name(field) for field in group_fields if field != 'environment']
        for base, entry in global_grouped.items():
            metadata = dict(zip(global_keys, base))
            for metric in kind_metrics:
                value, count = value_of(entry['all'], metric)
                expected = [name for name in environments if name in metric['contexts']]
                covered = [name for name in expected
                           if value_of(entry['environments'].get(name, {}), metric)[0] is not None]
                missing_environments = [name for name in expected if name not in covered]
                global_kpis.append({**metadata, 'environment': 'All Environments', 'kpi_code': metric['code'],
                                    'kpi': metric['kpi'], 'category': metric['category'], 'dataset_type': kind.title(),
                                    'kpi_type': metric.get('kpi_type'), 'unit': metric.get('unit'), 'value': value,
                                    'sample_count': count,
                                    'complete_coverage': value is not None and not missing_environments,
                                    'missing_environments': missing_environments})
    result = finish_scoring(
        rows, global_kpis, keys=keys, dimensions=dimensions, config=config, baseline_operator=baseline_operator,
        baseline_aliases=baseline_aliases, warnings=warnings, campaigns=campaign_values.values(),
        points_loss_document=None,
    )
    result['source'] = 'history'
    window = window_of_days(values['day'] for kind_rows in rows_by_kind.values() for values, _group in kind_rows)
    if window:
        result['test_window'] = window
    result['test_counts'] = test_counts
    return result


def frame_groups(kind: str, source: pd.DataFrame, config: dict[str, Any], levels: Iterable[str] = (), *,
                 with_days: bool = False, extra_columns: Iterable[str] = ()) -> tuple[dict[str, Any], _SourceRecords]:
    """The rows of one CDR type grouped as the Scoring History groups them (its dimensions, the ``levels`` of a scoring
    read from their own columns, and ``extra_columns`` kept in the values of each group): the source the history
    calculation reads and the components of every KPI of each group."""
    import numpy as np

    kind = str(kind).casefold()
    level_columns = {LEVEL_DIMENSIONS[level]: level for level in levels if LEVEL_DIMENSIONS.get(level)}
    extra_columns = [column for column in extra_columns if column in source.columns]
    frame = pd.DataFrame(index=source.index)
    present = []
    for field in required_input_columns(kind):
        if field in {'Operator', 'Campaign', 'G_Level_1', 'G_Level_2'}:
            continue
        column = resolve_column_name(source.columns, field)
        frame[field] = source[column] if column is not None else pd.Series(float('nan'), index=source.index)
        if column is not None:
            present.append(field)
    for dimension in DIMENSIONS:
        if dimension == 'day':
            continue
        aliases = (level_columns[dimension],) if dimension in level_columns else DIMENSION_SOURCES.get(dimension, ())
        column = next((resolved for alias in aliases if (resolved := resolve_column_name(source.columns, alias))), None)
        frame[dimension] = source[column] if column is not None else None
        if column is not None:
            present.append(dimension)
    start = next((column for name in START_TIME_COLUMNS if (column := resolve_column_name(source.columns, name))), None)
    frame['day'] = period_labels(source[start], 'Daily') if with_days and start is not None else None
    if frame['day'].notna().any():
        present.append('day')
    keys = [*DIMENSIONS, *extra_columns]
    for dimension in keys:
        # (As text, empty values as None: str() of each value, worked out once per distinct value.)
        column = source[dimension] if dimension in extra_columns else frame[dimension]
        if column.isna().all():
            frame[dimension] = pd.Series([None] * len(frame), index=frame.index, dtype=object)
            continue
        codes, uniques = pd.factorize(column, use_na_sentinel=True)
        texts = np.array([str(value) for value in uniques] + [None], dtype=object)
        frame[dimension] = pd.Series(texts[codes], index=frame.index, dtype=object)
    group_keys = frame[keys]
    groups: dict[tuple, dict[str, Any]] = {
        _clean_key(key): {'rows': int(amount), 'metrics': {}}
        for key, amount in group_keys.groupby(keys, dropna=False, sort=False).size().items()}
    indexed: dict[str, str] = {}
    for metric in config['metrics']:
        if metric['source_kind'] != kind:
            continue
        signature = metric_signature(metric)
        indexed[signature] = _missing_metric_columns(frame, present, metric) or ''
        try:
            parts = _metric_frame(frame, metric)
        except KeyError as error:
            indexed[signature] = str(error.args[0])
            continue
        for key, components in _group_components(parts, group_keys).items():
            groups[key]['metrics'][signature] = components
    items = list(groups.items())
    records = _SourceRecords.of_groups([dict(zip(keys, key)) for key, _group in items], [group['rows'] for _key, group in items],
                                       [group['metrics'] for _key, group in items])
    return ({'kind': kind, 'columns_json': json.dumps(present), 'metrics_json': json.dumps(indexed),
             'source_key': f'rows-{kind}'}, records)


def calculate_scoring_from_groups(repository: Any, given: dict[int, tuple[dict[str, Any], Any]], levels: Iterable[str],
                                  *, configuration: dict | None = None, **options: Any) -> dict[str, Any]:
    """The scoring of groups worked out from rows (frame_groups, or views of them), as the history calculates it."""
    accepted = {'baseline_operator', 'baseline_aliases', 'operator_mappings', 'context_filters', 'time_split', 'cities',
                'vendor_operators', 'nr_mode_campaigns', 'region_groups'}
    options = {key: value for key, value in options.items() if key in accepted}
    result = calculate_scoring_from_history(repository, list(given), list(levels),
                                            configuration=validate_scoring_configuration(configuration), given=given, **options)
    result['source'] = 'rows-components'
    return result


def calculate_scoring_from_frames(
    repository: Any, frames: dict[str, pd.DataFrame], levels: Iterable[str] = ('Operator',), *,
    spread_level: str | None = None, configuration: dict | None = None, **options: Any,
) -> dict[str, Any]:
    """The scoring of rows already read, as the Scoring History calculates it (calculate_scoring_from_history): the rows
    of each CDR type grouped by their dimensions and the levels of the scoring (frame_groups), the components of every
    KPI of each group and the same merge. Medians and 90th percentiles are those of the sketches (within SKETCH_ACCURACY),
    as in every scoring from the history. ``spread_level``: the groups whose value of that level is SPREAD_VALUE are
    given to every other value of it of their CDR type (calculated once, see scoring._spread_rows)."""
    from src.modules.scoring.scoring import SPREAD_VALUE
    config = validate_scoring_configuration(configuration)
    levels = list(levels)
    with_days = bool(exclusion_windows(config)) or bool(options.get('time_split'))
    spread_column = LEVEL_DIMENSIONS.get(spread_level) if spread_level else None
    given: dict[int, tuple[dict[str, Any], Any]] = {}
    for position, (kind, source) in enumerate(frames.items()):
        if source is None or source.empty:
            continue
        found, records = frame_groups(kind, source, config, levels, with_days=with_days)
        if spread_column is not None:
            # The groups of SPREAD_VALUE given to every other value of the level, in their order of first appearance.
            targets = list(dict.fromkeys(values[spread_column] for values in records.values
                                         if values[spread_column] != SPREAD_VALUE))
            positions, values = [], []
            for index, item in enumerate(records.values):
                for target in ([item[spread_column]] if item[spread_column] != SPREAD_VALUE else targets):
                    positions.append(index)
                    values.append({**item, spread_column: target})
            records = _RecordsView(records, positions, values)
        given[-1 - position] = (found, records)
    return calculate_scoring_from_groups(repository, given, levels, configuration=config, **options)


# ---------------------------------------------------------------------------------------------------------------------
# Indexing in the background: the new, changed or removed CDRs of the active workspace are indexed once the server has
# been idle for a while, never while a page waits.
HISTORY_IDLE_SECONDS = 2 * 60
_history_jobs: dict[str, dict[str, Any]] = {}
_history_jobs_guard = Lock()


def _workspace_key(path: Any) -> str:
    return str(Path(str(path)).resolve())


def history_job(database_path: Any) -> dict[str, Any] | None:
    with _history_jobs_guard:
        job = _history_jobs.get(_workspace_key(database_path))
        return dict(job) if job else None


# How the queued indexing runs (sync_history), where the application runs it in a worker process (ticket #244).
SYNC: Callable[..., dict[str, Any]] | None = None


def start_history_sync(repository: Any, submit: Callable[..., Any]) -> dict[str, Any]:
    """Queue the indexing of the workspace's new or changed CDRs, unless it is already queued or running."""
    key = _workspace_key(repository.db_path)
    with _history_jobs_guard:
        current = _history_jobs.get(key)
        if current and current['status'] in {'queued', 'processing'}:
            return dict(current)
        job = {'status': 'queued', 'queued_at': time.time(), 'started_at': None, 'finished_at': None, 'error': '',
               'done': 0, 'total': 0, 'current': '', 'result': None}
        _history_jobs[key] = job

    def progress(done: int, total: int, name: str) -> None:
        with _history_jobs_guard:
            job.update(done=done, total=total, current=name)

    def run() -> None:
        with _history_jobs_guard:
            job.update(status='processing', started_at=time.time())
        try:
            result = (SYNC or sync_history)(repository, progress)
            # CDRs processed (or Excluded Calls lists changed) while it indexed are indexed too (a few rounds at most).
            for _round in range(2):
                if not history_changes(repository)[0] and not exclusions_pending(repository):
                    break
                more = (SYNC or sync_history)(repository, progress)
                result = {'indexed': result['indexed'] + more['indexed']}
        except Exception as exc:  # The next idle period tries again.
            with _history_jobs_guard:
                job.update(status='failed', error=str(exc), finished_at=time.time())
            return
        with _history_jobs_guard:
            job.update(status='ready', result=result, done=job['total'], finished_at=time.time())

    submit(run)
    with _history_jobs_guard:
        return dict(job)


HISTORY_SYNC_PRIORITY = (9, 0)


def queue_history_sync(repository: Any, scheduler: Any) -> dict[str, Any]:
    """Index the new or changed CDRs of a workspace as soon as possible, after the other background work: when a CDR
    finishes processing and when the workspace is first opened."""
    return start_history_sync(repository, lambda run: scheduler.submit_ordered(run, priority=HISTORY_SYNC_PRIORITY))


def install_scoring_history(core: Any) -> None:
    """Index the Scoring History when the server is idle, show it among the background tasks, and report its state."""
    from fastapi import Depends
    from fastapi.responses import JSONResponse

    def active_repository() -> Any | None:
        workspace = core.active_workspace
        if not workspace:
            return None
        return core.Repository(workspace.database_path, global_db_path=core.repository.global_db_path,
                               workspace_registry_db_path=core.workspace_registry.registry_path)

    def index_when_idle() -> None:
        repository = active_repository()
        if repository is None:
            return
        job = history_job(repository.db_path)
        if job and job['status'] in {'queued', 'processing'}:
            return
        changed, metrics = history_changes(repository)
        if (metrics and changed) or exclusions_pending(repository):
            start_history_sync(repository, core.submit_background_task)
            return
        # Indexed: its groups are read into memory, so a scoring never waits to read them (ticket #241).
        warm_records(repository)

    def history_tasks(workspace: Any) -> list[dict[str, Any]]:
        job = history_job(workspace.database_path)
        if not job or (job['status'] in {'ready', 'failed'} and time.time() - (job['finished_at'] or 0) > 5):
            return []
        # A check that finds nothing to index is not shown.
        if job['status'] != 'failed' and not job['total']:
            return []
        step = '' if str(job['current']).startswith(EXCLUSIONS_STEP) else 'Indexing '
        detail = job['error'] or (f"{step}{job['current']} ({job['done'] + 1} of {job['total']})" if job['current']
                                  else 'Indexing the KPIs of new or changed CDRs')
        return [{
            'id': f'scoring-history:{workspace.id}', 'label': 'Scoring History indexing', 'detail': detail,
            'status': job['status'],
            'progress': round(100 * job['done'] / job['total']) if job['total'] else None,
            'queued_at': job['queued_at'], 'started_at': job['started_at'], 'completed_at': job['finished_at'],
        }]

    @core.app.get('/api/scoring/history')
    def scoring_history_state(user=Depends(core.current_user)) -> JSONResponse:
        """How many CDRs the Scoring History holds, when it was last indexed and how many wait to be indexed."""
        repository = active_repository()
        if repository is None:
            return JSONResponse({'indexed': 0, 'groups': 0, 'indexed_at': '', 'pending': 0, 'indexing': False})
        job = history_job(repository.db_path)
        return JSONResponse({**history_status(repository),
                             'indexing': bool(job and job['status'] in {'queued', 'processing'})})

    core.register_idle_task(index_when_idle, HISTORY_IDLE_SECONDS)
    core.BACKGROUND_TASK_PROVIDERS.append(history_tasks)
