"""Output of the RadioLogs RCA runner to SQL Server (python-tds).

Tables (created when missing, a column added when a new CSV column appears):
  radiologs_rca_runs       one row per run; status 'loading' while its rows are written, 'complete' once all of them are
                      (DT-Analyzer reads only complete runs).
  radiologs_rca_<file>     one table per merged CSV of a run: RCA_Summary.csv -> radiologs_rca_summary,
                      Consolidated_Dataset*.csv -> radiologs_rca_consolidated_dataset, L3_Messages_Detail.csv ->
                      radiologs_rca_l3_messages_detail, RCA_Aggr_Metrics_PCell.csv -> radiologs_rca_aggr_metrics_pcell, ...
                      Columns: run_id, then the CSV columns as they are, as text (NVARCHAR(MAX)).
Publishing a run again replaces its rows.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

RUNS_TABLE = 'radiologs_rca_runs'
csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))


def table_for(csv_name: str) -> str:
    stem = re.sub(r'_\d+$', '', Path(csv_name).stem)
    stem = re.sub(r'^RCA_', '', stem, flags=re.I)
    return 'radiologs_rca_' + re.sub(r'[^a-z0-9_]+', '_', stem.lower()).strip('_')


_TRUST_SERVER_CERTIFICATE = '<trust-server-certificate>'


def _patch_tls() -> None:
    """pytds checks the server certificate against a CA file; 'Trust server certificate' accepts any (as SSMS does)."""
    from pytds import tls as pytds_tls
    if getattr(pytds_tls, '_radiologs_rca_patched', False):
        return
    import OpenSSL
    original = pytds_tls.create_context

    def create_context(cafile: str) -> Any:
        if cafile != _TRUST_SERVER_CERTIFICATE:
            return original(cafile)
        context = OpenSSL.SSL.Context(OpenSSL.SSL.TLS_CLIENT_METHOD)
        context.set_options(OpenSSL.SSL.OP_NO_SSLv2 | OpenSSL.SSL.OP_NO_SSLv3)
        context.set_verify(OpenSSL.SSL.VERIFY_NONE, lambda *_args: True)
        return context

    pytds_tls.create_context = create_context
    pytds_tls._radiologs_rca_patched = True


def connect(settings: dict[str, Any], password: str) -> Any:
    import pytds

    db = settings['database']
    encrypt = str(db.get('encrypt') or 'mandatory').lower()
    trust = bool(db.get('trust_server_certificate', True))
    kwargs: dict[str, Any] = {}
    if encrypt in ('mandatory', 'optional'):
        _patch_tls()
        import certifi
        kwargs = {'cafile': _TRUST_SERVER_CERTIFICATE if trust else certifi.where(), 'validate_host': not trust,
                  'enc_login_only': encrypt == 'optional'}
    return pytds.connect(server=db['host'], port=int(db.get('port') or 1433), database=db['database'],
                         user=db['username'], password=password, autocommit=False, appname='RadioLogs RCA runner',
                         login_timeout=float(db.get('login_timeout_s') or 15), as_dict=False,
                         disable_connect_retry=True, **kwargs)


def check(settings: dict[str, Any], password: str) -> str:
    """A line on the connection, for --check and the settings window."""
    with connect(settings, password) as conn:
        cur = conn.cursor()
        cur.execute('SELECT @@VERSION, DB_NAME()')
        version, name = cur.fetchone()
        ensure_runs_table(cur)
        conn.commit()
        cur.execute(f"SELECT COUNT(*) FROM {RUNS_TABLE} WHERE status = 'complete'")
        runs = cur.fetchone()[0]
    return f'Connected to {name} ({str(version).splitlines()[0].strip()}); {runs} complete runs stored.'


def ensure_runs_table(cur: Any) -> None:
    cur.execute(f"""IF OBJECT_ID(N'{RUNS_TABLE}', N'U') IS NULL
        CREATE TABLE {RUNS_TABLE} (
            run_id NVARCHAR(40) NOT NULL PRIMARY KEY,
            status NVARCHAR(20) NOT NULL,
            package_version NVARCHAR(40) NULL,
            contract_version INT NULL,
            started_at DATETIME2 NULL,
            finished_at DATETIME2 NULL,
            published_at DATETIME2 NULL,
            log_days NVARCHAR(MAX) NULL,
            campaigns NVARCHAR(MAX) NULL,
            config_sha256 NVARCHAR(64) NULL,
            run_json NVARCHAR(MAX) NULL
        )""")


def _columns(cur: Any, table: str) -> list[str]:
    cur.execute('SELECT name FROM sys.columns WHERE object_id = OBJECT_ID(%s) ORDER BY column_id', (table,))
    return [row[0] for row in cur.fetchall()]


def _q(name: str) -> str:
    return '[' + name.replace(']', ']]') + ']'


def _ensure_table(cur: Any, table: str, header: list[str]) -> None:
    existing = _columns(cur, table)
    if not existing:
        columns = ', '.join(f'{_q(name)} NVARCHAR(MAX) NULL' for name in header)
        cur.execute(f'CREATE TABLE {_q(table)} (run_id NVARCHAR(40) NOT NULL, {columns})')
        cur.execute(f'CREATE INDEX {_q("ix_" + table + "_run")} ON {_q(table)} (run_id)')
        return
    known = {name.lower() for name in existing}
    for name in header:
        if name.lower() not in known:
            cur.execute(f'ALTER TABLE {_q(table)} ADD {_q(name)} NVARCHAR(MAX) NULL')
            known.add(name.lower())


def _rows(file: Path, header: list[str], run_id: str) -> Iterator[tuple[Any, ...]]:
    with file.open(newline='', encoding='utf-8-sig') as handle:
        reader = csv.reader(handle)
        next(reader, None)
        width = len(header)
        for row in reader:
            row = (row + [''] * width)[:width]
            yield (run_id, *[value if value != '' else None for value in row])


def publish(settings: dict[str, Any], password: str, run_id: str, merged_dir: Path, run_info: dict[str, Any],
            log: Callable[[str], None] = print) -> dict[str, int]:
    """Write the merged CSV files of a run and mark it complete. Returns the rows written per table."""
    files = sorted(merged_dir.glob('*.csv'))
    written: dict[str, int] = {}
    with connect(settings, password) as conn:
        cur = conn.cursor()
        ensure_runs_table(cur)
        now = datetime.now().replace(microsecond=0)
        cur.execute(f'DELETE FROM {RUNS_TABLE} WHERE run_id = %s', (run_id,))
        cur.execute(f"""INSERT INTO {RUNS_TABLE} (run_id, status, package_version, contract_version, started_at, finished_at,
                        log_days, campaigns, config_sha256, run_json) VALUES (%s, 'loading', %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (run_id, run_info.get('package_version'), run_info.get('contract_version'),
                     _dt(run_info.get('started_at')), _dt(run_info.get('finished_at')), json.dumps(run_info.get('days', [])),
                     json.dumps(run_info.get('campaigns', [])), run_info.get('config_sha256'), json.dumps(run_info)))
        conn.commit()
        cleared: set[str] = set()
        for file in files:
            table = table_for(file.name)
            with file.open(newline='', encoding='utf-8-sig') as handle:
                header = next(csv.reader(handle), [])
            if not header:
                continue
            header = _unique(header)
            _ensure_table(cur, table, header)
            if table not in cleared:
                cur.execute(f'DELETE FROM {_q(table)} WHERE run_id = %s', (run_id,))
                cleared.add(table)
            count = 0
            batch: list[tuple[Any, ...]] = []
            size = int(settings['database'].get('batch_rows') or 5000)
            for row in _rows(file, header, run_id):
                batch.append(row)
                if len(batch) >= size:
                    count += _bulk(cur, table, header, batch)
                    batch = []
            if batch:
                count += _bulk(cur, table, header, batch)
            conn.commit()
            written[table] = written.get(table, 0) + count
            log(f'  {file.name} -> {table}: {count} rows')
        cur.execute(f"UPDATE {RUNS_TABLE} SET status = 'complete', published_at = %s WHERE run_id = %s", (now, run_id))
        conn.commit()
    return written


def _bulk(cur: Any, table: str, header: list[str], batch: list[tuple[Any, ...]]) -> int:
    from pytds import tds_base, tds_types
    column = tds_base.Column
    columns = [column(name='run_id', type=tds_types.NVarCharType(size=40), flags=0)]
    columns += [column(name=name, type=tds_types.NVarCharMaxType(), flags=column.fNullable) for name in header]
    cur.copy_to(table_or_view=table, columns=columns, data=batch, keep_nulls=True)
    return len(batch)


def _unique(header: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for name in header:
        name = (name or 'column').strip() or 'column'
        key = name.lower()
        if key in seen:
            seen[key] += 1
            name = f'{name}_{seen[key]}'
        else:
            seen[key] = 1
        out.append(name)
    return out


def _dt(value: Any) -> Any:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except ValueError:
        return None
