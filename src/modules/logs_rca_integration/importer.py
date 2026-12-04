"""Import of a Logs RCA run into a workspace.

- **Logs RCA results** (Non-Qualified Calls): ``RCA_Summary.csv`` of the run through ``import_rca_results`` without
  replacing the others, so each JOIN_ID takes the result of its latest run.
- **Layer3 Logs**: the rows of ``Consolidated_Dataset*.csv`` join one delivery of the workspace
  (``<input>/Logs RCA - Layer3 Logs.csv``), replacing the rows it had of the same campaign and day; the delivery is then
  processed again as the Layer3 Logs dataset of each campaign (the same datasets every time).

Only the campaigns the workspace chose are taken (all when none is chosen).
"""
from __future__ import annotations

import csv
import shutil
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

LAYER3_DELIVERY = 'Logs RCA - Layer3 Logs.csv'
IMPORTED_BY = 'Logs RCA'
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
                              'rca_rows': 0, 'rca_matched': 0, 'layer3_rows': 0}
    if workspace_settings.get('rca', True) and files.get('summary'):
        summary = work_dir / 'RCA_Summary.csv'
        if filter_campaigns([files['summary']], summary, campaigns):
            outcome = nq.import_rca_results(task_repository, summary.read_bytes(), f'Logs RCA run {run["run_id"]}.csv',
                                            IMPORTED_BY, replace=False)
            result['rca_rows'] = int(outcome.get('imported') or outcome.get('rows') or 0)
            result['rca_matched'] = int(outcome.get('matched') or 0)
    if workspace_settings.get('layer3', True) and files.get('consolidated'):
        rows = work_dir / 'Consolidated_Dataset.csv'
        count = filter_campaigns(files['consolidated'], rows, campaigns)
        if count:
            delivery = Path(input_dir) / LAYER3_DELIVERY
            merge_layer3_delivery(delivery, rows)
            register_layer3(delivery)
            result['layer3_rows'] = count
    if not result['rca_rows'] and not result['layer3_rows']:
        result['status'] = 'nothing for this workspace'
    shutil.rmtree(work_dir, ignore_errors=True)
    return result
