"""Where DT-Analyzer reads the finished runs of RadioLogs RCA: the output folder of the pipeline run on this server
(``runs/<run>/run.json`` and ``merged/``) or the SQL Server database another server writes to (``radiologs_rca_runs`` and a
table per merged file). A run is read only once it is complete (or partial: some days failed, the others are good).
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any, Iterable

READY = ('complete', 'partial')
csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))


# --- this server -----------------------------------------------------------------------------------------------------

def folder_runs(output_dir: Path) -> list[dict[str, Any]]:
    runs = []
    for run_json in sorted((output_dir / 'runs').glob('*/run.json'), reverse=True):
        try:
            info = json.loads(run_json.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if info.get('status') in READY and (run_json.parent / 'merged').is_dir():
            runs.append(_summary(info))
    return runs


def folder_files(output_dir: Path, run_id: str) -> dict[str, Any]:
    merged = output_dir / 'runs' / run_id / 'merged'
    summary = merged / 'RCA_Summary.csv'
    return {'summary': summary if summary.is_file() else None,
            'consolidated': sorted(merged.glob('Consolidated_Dataset*.csv'))}


def _summary(info: dict[str, Any]) -> dict[str, Any]:
    files = info.get('files') or {}
    return {'run_id': str(info.get('run_id') or ''), 'status': info.get('status'), 'finished_at': info.get('finished_at'),
            'days': info.get('days') or [], 'campaigns': info.get('campaigns') or [],
            'calls': files.get('Matched_Calls_Summary.csv'), 'summary_rows': files.get('RCA_Summary.csv'),
            'layer3_rows': sum(rows for name, rows in files.items() if name.startswith('Consolidated_Dataset')),
            'package_version': info.get('package_version')}


# --- SQL Server ------------------------------------------------------------------------------------------------------

def _connection_settings(remote: dict[str, Any], password: str) -> Any:
    from src.modules.smart_orchestrator.connector import ConnectionSettings
    return ConnectionSettings(host=remote['host'], database=remote['database'], username=remote['username'],
                              password=password, port=int(remote.get('port') or 1433),
                              encrypt=remote.get('encrypt') or 'mandatory',
                              trust_server_certificate=bool(remote.get('trust_server_certificate', True)),
                              login_timeout=int(remote.get('login_timeout_s') or 15), query_timeout=3600, name='RadioLogs RCA')


def _connect(remote: dict[str, Any], password: str) -> Any:
    from src.modules.smart_orchestrator.connector import connect
    return connect(_connection_settings(remote, password))


def database_runs(remote: dict[str, Any], password: str) -> list[dict[str, Any]]:
    with _connect(remote, password) as conn:
        cur = conn.cursor()
        cur.execute("SELECT run_json FROM radiologs_rca_runs WHERE status = 'complete' ORDER BY run_id DESC")
        runs = []
        for (run_json,) in cur.fetchall():
            try:
                runs.append(_summary(json.loads(run_json or '{}')))
            except ValueError:
                continue
        return runs


def database_check(remote: dict[str, Any], password: str) -> str:
    """A line on the database: its runs, the latest, or what failed."""
    runs = database_runs(remote, password)
    latest = runs[0] if runs else None
    return (f'Connected to {remote["database"]}: {len(runs)} complete runs'
            + (f', the latest {latest["run_id"]} ({", ".join(latest["days"])}).' if latest else '.'))


def database_files(remote: dict[str, Any], password: str, run_id: str, work_dir: Path) -> dict[str, Any]:
    """The rows of a run written to CSV files as the folder holds them (RCA_Summary.csv, Consolidated_Dataset.csv)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, Any] = {'summary': None, 'consolidated': []}
    with _connect(remote, password) as conn:
        cur = conn.cursor()
        for table, name in (('radiologs_rca_summary', 'RCA_Summary.csv'), ('radiologs_rca_consolidated_dataset', 'Consolidated_Dataset.csv')):
            cur.execute('SELECT OBJECT_ID(%s)', (table,))
            if cur.fetchone()[0] is None:
                continue
            cur.execute(f'SELECT * FROM [{table}] WHERE run_id = %s', (run_id,))
            columns = [item[0] for item in cur.description][1:]
            target = work_dir / name
            count = _write_csv(target, columns, (row[1:] for row in cur))
            if count:
                if name == 'RCA_Summary.csv':
                    out['summary'] = target
                else:
                    out['consolidated'] = [target]
    return out


def _write_csv(path: Path, columns: list[str], rows: Iterable[tuple[Any, ...]]) -> int:
    count = 0
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for row in rows:
            writer.writerow(['' if value is None else value for value in row])
            count += 1
    return count
