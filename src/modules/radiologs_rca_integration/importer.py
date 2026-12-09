"""Import of a RadioLogs RCA run into a workspace.

- **RadioLogs RCA results** (Non-Qualified Calls): ``RCA_Summary.csv`` of the run through ``import_rca_results`` without
  replacing the others, so each JOIN_ID takes the result of its latest run.
- **Layer3 Logs**: the rows of ``Consolidated_Dataset*.csv`` join the Layer3 Logs of every day imported so far
  (``<input>/.radiologs-rca/RadioLogs RCA - Layer3 Logs (all days).parquet``), replacing the rows it had of the same campaign and
  day. All of them are then written as one delivery (``<input>/RadioLogs RCA - Layer3 Logs.csv``) processed again as the
  Layer3 Logs dataset of each campaign (the same datasets every time). The delivery is removed by its processing (its
  rows go to one file per campaign), so the days imported are kept apart, never read back from the delivery.

Only the campaigns the workspace chose are taken (all when none is chosen).
"""
from __future__ import annotations

import csv
import shutil
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

LAYER3_DELIVERY = 'RadioLogs RCA - Layer3 Logs.csv'
LAYER3_STORE = Path('.radiologs-rca') / 'RadioLogs RCA - Layer3 Logs (all days).parquet'
LAYER3_DATASETS = 'RadioLogs RCA - Layer3 Logs - *.parquet'
IMPORTED_BY = 'RadioLogs RCA'
csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))


def filter_campaigns(sources: Iterable[Path], target: Path, campaigns: list[str]) -> int:
    """The rows of the files (one header, the union of their columns) of the chosen campaigns into one CSV."""
    wanted = {item.casefold() for item in campaigns}
    files = [path for path in sources if path and Path(path).is_file()]
    header: list[str] = []
    for path in files:
        with Path(path).open(newline='', encoding='utf-8-sig') as handle:
            for name in next(csv.reader(handle), []):
                if name not in header:
                    header.append(name)
    if not header:
        return 0
    count = 0
    with target.open('w', newline='', encoding='utf-8') as out:
        writer = csv.DictWriter(out, fieldnames=header, extrasaction='ignore')
        writer.writeheader()
        for path in files:
            with Path(path).open(newline='', encoding='utf-8-sig') as handle:
                for row in csv.DictReader(handle):
                    if wanted and str(row.get('Campaign') or '').casefold() not in wanted:
                        continue
                    writer.writerow(row)
                    count += 1
    return count


def merge_layer3_delivery(delivery: Path, new_rows: Path) -> int:
    """The delivery with the rows of ``new_rows`` in place of those it had of the same Campaign and Log_Day."""
    import duckdb

    delivery.parent.mkdir(parents=True, exist_ok=True)
    if not delivery.is_file():
        shutil.copyfile(new_rows, delivery)
        return _rows(delivery)
    tmp = delivery.with_name(delivery.name + '.tmp')
    con = duckdb.connect()
    try:
        con.execute(f"CREATE VIEW old AS SELECT * FROM read_csv('{_sql_path(delivery)}', header=true, all_varchar=true)")
        con.execute(f"CREATE VIEW new AS SELECT * FROM read_csv('{_sql_path(new_rows)}', header=true, all_varchar=true)")
        day = 'Log_Day' if 'Log_Day' in [row[0] for row in con.execute('DESCRIBE new').fetchall()] else None
        key = f'COALESCE(Campaign, \'\'), COALESCE({day}, \'\')' if day else "COALESCE(Campaign, '')"
        con.execute(f"""COPY (
            SELECT * FROM old WHERE ({key}) NOT IN (SELECT DISTINCT {key} FROM new)
            UNION ALL BY NAME SELECT * FROM new
        ) TO '{_sql_path(tmp)}' (HEADER, DELIMITER ',')""")
    finally:
        con.close()
    tmp.replace(delivery)
    return _rows(delivery)


def run_file_name(run_id: str) -> str:
    """The name the RadioLogs RCA results of a run are imported under in Non-Qualified Calls."""
    return f'RadioLogs RCA run {run_id}.csv'


def delete_days(task_repository: Any, input_dir: Path, days: list[str], runs: list[dict[str, Any]],
                register_layer3: Callable[[Path], Any], username: str) -> dict[str, int]:
    """Take the imported data of these days out of a workspace: the RadioLogs RCA results of their runs (a run of several days
    only when all of them are deleted) and their rows of the Layer3 Logs delivery (by Log_Day)."""
    import duckdb
    from src.modules.nq import non_qualified_calls as nq

    chosen = set(days)
    files = [run_file_name(run['run_id']) for run in runs if run.get('days') and set(run['days']) <= chosen]
    out = {'rca_rows': nq.delete_rca_results_of_files(task_repository, files, username), 'layer3_rows': 0}
    store = layer3_store(input_dir)
    if chosen and seed_layer3_store(input_dir):
        tmp = store.with_name(store.name + '.tmp')
        con = duckdb.connect()
        try:
            con.execute(f"CREATE VIEW old AS SELECT * FROM read_parquet('{_sql_path(store)}')")
            before = int(con.execute('SELECT COUNT(*) FROM old').fetchone()[0])
            if 'Log_Day' in [row[0] for row in con.execute('DESCRIBE old').fetchall()]:
                listed = ', '.join("'" + day.replace("'", "''") + "'" for day in sorted(chosen))
                con.execute(f"COPY (SELECT * FROM old WHERE COALESCE(Log_Day, '') NOT IN ({listed})) "
                            f"TO '{_sql_path(tmp)}' (FORMAT parquet, COMPRESSION zstd)")
        finally:
            con.close()
        if tmp.is_file():
            tmp.replace(store)
            rows = write_layer3_delivery(input_dir)
            out['layer3_rows'] = before - rows
            if out['layer3_rows'] and rows:
                register_layer3(Path(input_dir) / LAYER3_DELIVERY)
    return out


def layer3_store(input_dir: Path) -> Path:
    return Path(input_dir) / LAYER3_STORE


def seed_layer3_store(input_dir: Path) -> bool:
    """The first time: the Layer3 Logs kept so far (the delivery if it is still there, else the files of the campaign
    datasets it was processed into) become the store of every day imported. Returns whether there was any."""
    import duckdb

    store = layer3_store(input_dir)
    if store.is_file():
        return True
    delivery = Path(input_dir) / LAYER3_DELIVERY
    datasets = sorted(Path(input_dir).glob(LAYER3_DATASETS))
    if delivery.is_file():
        source = f"read_csv('{_sql_path(delivery)}', header=true, all_varchar=true)"
    elif datasets:
        source = 'read_parquet([' + ', '.join(f"'{_sql_path(path)}'" for path in datasets) + '], union_by_name=true)'
    else:
        return False
    store.parent.mkdir(parents=True, exist_ok=True)
    tmp = store.with_name(store.name + '.tmp')
    con = duckdb.connect()
    try:
        con.execute(f"COPY (SELECT * FROM {source}) TO '{_sql_path(tmp)}' (FORMAT parquet, COMPRESSION zstd)")
    finally:
        con.close()
    tmp.replace(store)
    return True


def merge_layer3_store(input_dir: Path, new_rows: Path) -> int:
    """The rows of ``new_rows`` (CSV) join the store, in place of those it had of the same Campaign and Log_Day; then
    the whole store is written as the delivery to process. Returns the rows of the delivery."""
    import duckdb

    store = layer3_store(input_dir)
    store.parent.mkdir(parents=True, exist_ok=True)
    tmp = store.with_name(store.name + '.tmp')
    con = duckdb.connect()
    try:
        con.execute(f"CREATE VIEW new AS SELECT * FROM read_csv('{_sql_path(new_rows)}', header=true, all_varchar=true)")
        if store.is_file():
            con.execute(f"CREATE VIEW old AS SELECT * FROM read_parquet('{_sql_path(store)}')")
            day = 'Log_Day' if 'Log_Day' in [row[0] for row in con.execute('DESCRIBE new').fetchall()] else None
            key = f"COALESCE(Campaign, ''), COALESCE({day}, '')" if day else "COALESCE(Campaign, '')"
            query = (f'SELECT * FROM old WHERE ({key}) NOT IN (SELECT DISTINCT {key} FROM new) '
                     'UNION ALL BY NAME SELECT * FROM new')
        else:
            query = 'SELECT * FROM new'
        con.execute(f"COPY ({query}) TO '{_sql_path(tmp)}' (FORMAT parquet, COMPRESSION zstd)")
    finally:
        con.close()
    tmp.replace(store)
    return write_layer3_delivery(input_dir)


def write_layer3_delivery(input_dir: Path) -> int:
    """Every day of the store as the delivery to process (CSV, every value as text). Returns its rows."""
    import duckdb

    store = layer3_store(input_dir)
    delivery = Path(input_dir) / LAYER3_DELIVERY
    tmp = delivery.with_name('.' + delivery.name + '.tmp')
    con = duckdb.connect()
    try:
        con.execute(f"COPY (SELECT * FROM read_parquet('{_sql_path(store)}')) TO '{_sql_path(tmp)}' (HEADER, DELIMITER ',')")
        rows = int(con.execute(f"SELECT COUNT(*) FROM read_parquet('{_sql_path(store)}')").fetchone()[0])
    finally:
        con.close()
    tmp.replace(delivery)
    return rows


def _sql_path(path: Path) -> str:
    return str(path).replace("'", "''")


def _rows(path: Path) -> int:
    with path.open('rb') as handle:
        return max(sum(1 for _ in handle) - 1, 0)


def import_run(task_repository: Any, input_dir: Path, run: dict[str, Any], files: dict[str, Any],
               workspace_settings: dict[str, Any], work_dir: Path,
               register_layer3: Callable[[Path], Any]) -> dict[str, Any]:
    """Import one run into a workspace. Returns what was imported, for the list of runs of the workspace."""
    from src.modules.nq import non_qualified_calls as nq

    work_dir.mkdir(parents=True, exist_ok=True)
    campaigns = list(workspace_settings.get('campaigns') or [])
    result: dict[str, Any] = {'run_id': run['run_id'], 'days': run.get('days') or [], 'status': 'imported',
                              'logic_version': run.get('package_version') or '',
                              'rca_rows': 0, 'rca_matched': 0, 'layer3_rows': 0}
    if workspace_settings.get('rca', True) and files.get('summary'):
        summary = work_dir / 'RCA_Summary.csv'
        if filter_campaigns([files['summary']], summary, campaigns):
            outcome = nq.import_rca_results(task_repository, summary.read_bytes(), run_file_name(run['run_id']),
                                            IMPORTED_BY, replace=False)
            result['rca_rows'] = int(outcome.get('imported') or outcome.get('rows') or 0)
            result['rca_matched'] = int(outcome.get('matched') or 0)
    if workspace_settings.get('layer3', True) and files.get('consolidated'):
        rows = work_dir / 'Consolidated_Dataset.csv'
        count = filter_campaigns(files['consolidated'], rows, campaigns)
        if count:
            seed_layer3_store(input_dir)
            merge_layer3_store(Path(input_dir), rows)
            register_layer3(Path(input_dir) / LAYER3_DELIVERY)
            result['layer3_rows'] = count
    if not result['rca_rows'] and not result['layer3_rows']:
        result['status'] = 'nothing for this workspace'
    shutil.rmtree(work_dir, ignore_errors=True)
    return result
