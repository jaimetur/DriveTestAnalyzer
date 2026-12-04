"""Logs RCA runner: downloads the logs, runs the Logs RCA pipeline day by day, merges and publishes the results.

It does not hold any RCA logic: it calls the scripts of the logs_rca/ folder (maintained apart) through their
command line, with the settings of logs_rca_settings.json.

  python logs_rca_run.py --once                      one cycle: download, process the days that are ready, publish
  python logs_rca_run.py --watch                     keep running with the schedule of the settings (nightly or watch)
  python logs_rca_run.py --once --days 2026-11-18,2026-11-19 --force --no-fetch
  python logs_rca_run.py --check                     check the settings, the pipeline, SFTP and the database
  python logs_rca_run.py --status                    days and runs known so far
  python logs_rca_run.py --publish RUN_ID            write a finished run to the database again

A cycle, day by day (a day = the date in the names of the .sqc logfiles):
  1. SFTP download (optional) with the external download script.
  2. A day is ready when its logfiles did not change for settle_minutes and the CDR files hold calls of that day.
     It is processed again when its logfiles, its CDR rows or the RCA rules change.
  3. For each ready day: its logfiles are staged in work/stage/<day>, then stage 1 and stage 2 of the pipeline write
     OUTPUT/runs/<run_id>/days/<day>.
  4. The merge script joins the days of the run in OUTPUT/runs/<run_id>/merged (Log_Day and Run_Folder added); the KMZ
     files are built again from the merged data when the pipeline left none (rebuild_kmz auto).
  5. OUTPUT/days/<day> keeps the latest result of each day and OUTPUT/_MERGED all the days (merge_all_days).
  6. The merged files go to SQL Server when the database output is on.
  7. OUTPUT/runs/<run_id>/run.json is written last: a run exists for DT-Analyzer only once it is there.

Exit code: 0 success or nothing to do, 1 settings problem, 2 another run is going on, 3 a day or the publishing failed.
"""
from __future__ import annotations

import argparse
import csv
import fnmatch
import hashlib
import json
import logging
import logging.handlers
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import logs_rca_settings as S  # noqa: E402

RUNNER_VERSION = '1.0'
DAY_RE = re.compile(r'(\d{4})-(\d{2})-(\d{2})')
CDR_DATE_COLUMNS = ('Call_Start_Time', 'Test_Start_Time')
log = logging.getLogger('logs_rca_runner')
csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))


class RunnerError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


# --- small helpers ---------------------------------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def day_of(name: str) -> str | None:
    """The day of a logfile, from the last YYYY-MM-DD in its name (as the pipeline reads it)."""
    found = DAY_RE.findall(name)
    if not found:
        return None
    year, month, day = found[0]
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return None


def cdr_day(value: str) -> str | None:
    value = (value or '').strip()
    match = re.match(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', value)
    if match:
        year, month, day = match.groups()
    else:
        match = re.match(r'(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})', value)
        if not match:
            return None
        day, month, year = match.groups()
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return None


def package_version(settings: dict[str, Any]) -> str:
    file = S.resolve(settings, settings['pipeline']['dir']) / 'VERSION'
    return file.read_text(encoding='utf-8').strip() if file.is_file() else ''


def python_command(settings: dict[str, Any]) -> list[str]:
    """How to run a Python script of the pipeline: the Python of the settings, else the executable itself (its
    'script' mode, when the runner runs inside LogsRCA), else the Python of the package or the one running this."""
    if settings['pipeline'].get('python'):
        return [settings['pipeline']['python']]
    if getattr(sys, 'frozen', False):
        return [S.console_executable(), 'script']
    return [S.package_python() or sys.executable]


def setup_logging(work_dir: Path, verbose: bool) -> None:
    (work_dir / 'logs').mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter('%(asctime)s %(levelname)-7s %(message)s', '%Y-%m-%d %H:%M:%S')
    if not any(getattr(h, '_logs_rca', False) for h in root.handlers):
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        console._logs_rca = True  # type: ignore[attr-defined]
        rotating = logging.handlers.RotatingFileHandler(work_dir / 'logs' / 'logs_rca_runner.log', maxBytes=5_000_000,
                                                        backupCount=5, encoding='utf-8')
        rotating.setFormatter(fmt)
        rotating._logs_rca = True  # type: ignore[attr-defined]
        root.addHandler(console)
        root.addHandler(rotating)
        logging.getLogger('pytds').setLevel(logging.WARNING)
        logging.getLogger('paramiko').setLevel(logging.WARNING)


# --- state -----------------------------------------------------------------------------------------------------------

STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS days (
    day TEXT PRIMARY KEY, status TEXT NOT NULL, logs_sig TEXT, cdr_sig TEXT, config_sig TEXT,
    logfiles INTEGER, cdr_rows INTEGER, calls INTEGER, last_run_id TEXT, message TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, status TEXT NOT NULL, days TEXT, started_at TEXT, finished_at TEXT,
    db_status TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


@contextmanager
def state_db(work_dir: Path) -> Iterator[sqlite3.Connection]:
    work_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(work_dir / 'logs_rca_state.sqlite', timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(STATE_SCHEMA)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


@contextmanager
def run_lock(work_dir: Path) -> Iterator[None]:
    """One cycle at a time on a work folder (also between the scheduled task and the settings window)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    handle = open(work_dir / 'logs_rca.lock', 'a+')
    try:
        if os.name == 'nt':
            import msvcrt
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise RunnerError('Another Logs RCA run is going on in this work folder.', 2)
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise RunnerError('Another Logs RCA run is going on in this work folder.', 2)
        handle.seek(0)
        handle.truncate()
        handle.write(f'{os.getpid()} {now_iso()}\n')
        handle.flush()
        yield
    finally:
        handle.close()


def write_status(work_dir: Path, **values: Any) -> None:
    file = work_dir / 'logs_rca_status.json'
    current = {}
    if file.is_file():
        try:
            current = json.loads(file.read_text(encoding='utf-8'))
        except ValueError:
            current = {}
    current.update(values, updated_at=now_iso(), pid=os.getpid())
    tmp = file.with_suffix('.tmp')
    tmp.write_text(json.dumps(current, indent=2), encoding='utf-8')
    os.replace(tmp, file)


# --- inputs ----------------------------------------------------------------------------------------------------------

def scan_logs(logs_dir: Path) -> dict[str, list[Path]]:
    """The .sqc logfiles of each day (sub folders included)."""
    days: dict[str, list[Path]] = {}
    if not logs_dir.is_dir():
        return days
    for path in logs_dir.rglob('*'):
        if path.suffix.lower() != '.sqc' or not path.is_file() or any(part.startswith('_temp') for part in path.parts):
            continue
        day = day_of(path.name)
        if day:
            days.setdefault(day, []).append(path)
    return days


def logs_signature(files: list[Path]) -> tuple[str, float]:
    """A signature of the logfiles of a day (names, sizes, times) and the time of the newest change."""
    digest = hashlib.sha256()
    newest = 0.0
    for path in sorted(files, key=lambda item: item.name):
        stat = path.stat()
        newest = max(newest, stat.st_mtime)
        digest.update(f'{path.name}|{stat.st_size}|{int(stat.st_mtime)}\n'.encode())
    return digest.hexdigest(), newest


def scan_cdrs(cdr_dir: Path) -> dict[str, dict[str, Any]]:
    """For each day: the CDR files holding calls or sessions of that day and a signature of those rows.

    When several files of the same kind (Voice or Data: 'Data' in the file name, as the pipeline reads them) hold the
    same day, only the most recently changed one is used for that day (a FINAL CDR replacing the DAILY ones).
    """
    found: dict[str, dict[str, Any]] = {}
    if not cdr_dir.is_dir():
        return found
    per_file: list[tuple[Path, str, float, dict[str, hashlib._Hash], dict[str, int]]] = []
    for path in sorted(cdr_dir.rglob('*.csv')):
        kind = 'data' if 'Data' in path.name else 'voice'
        digests: dict[str, Any] = {}
        counts: dict[str, int] = {}
        for encoding in ('utf-8-sig', 'cp1252'):
            try:
                digests, counts = {}, {}
                with path.open(newline='', encoding=encoding) as handle:
                    reader = csv.reader(handle)
                    header = next(reader, [])
                    column = next((header.index(name) for name in CDR_DATE_COLUMNS if name in header), None)
                    if column is None:
                        log.warning('CDR %s has no Call_Start_Time or Test_Start_Time column; it is ignored.', path.name)
                        break
                    for row in reader:
                        day = cdr_day(row[column]) if column < len(row) else None
                        if day:
                            digests.setdefault(day, hashlib.sha256()).update(('\x1f'.join(row) + '\n').encode())
                            counts[day] = counts.get(day, 0) + 1
                break
            except UnicodeDecodeError:
                continue
        per_file.append((path, kind, path.stat().st_mtime, digests, counts))
    for path, kind, mtime, digests, counts in per_file:
        for day, digest in digests.items():
            entry = found.setdefault(day, {'files': {}, 'rows': 0})
            current = entry['files'].get(kind)
            if current is None or mtime > current[1]:
                entry['files'][kind] = (path, mtime, digest.hexdigest(), counts[day])
    for day, entry in found.items():
        entry['rows'] = sum(item[3] for item in entry['files'].values())
        entry['sig'] = hashlib.sha256('|'.join(f'{kind}:{item[2]}' for kind, item in sorted(entry['files'].items()))
                                      .encode()).hexdigest()
        entry['paths'] = [item[0] for _kind, item in sorted(entry['files'].items())]
    return found


# --- steps -----------------------------------------------------------------------------------------------------------

def run_step(command: list[str], log_file: Path | None, *, cwd: Path | None = None, env: dict[str, str] | None = None,
             timeout_s: float | None = None) -> int:
    """Run a step, its output into its log file (and the runner log at debug level). Returns its exit code."""
    log.info('  $ %s', ' '.join(f'"{part}"' if ' ' in part else part for part in command))
    full_env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1', **(env or {}))
    handle = log_file.open('a', encoding='utf-8') if log_file else None
    try:
        process = subprocess.Popen(command, cwd=cwd, env=full_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding='utf-8', errors='replace')
        started = time.monotonic()
        assert process.stdout is not None
        for line in process.stdout:
            if handle:
                handle.write(line)
            log.debug('    %s', line.rstrip())
            if timeout_s and time.monotonic() - started > timeout_s:
                process.kill()
                raise RunnerError(f'Step stopped after {timeout_s / 60:.0f} minutes: {command[1] if len(command) > 1 else command[0]}', 3)
        return process.wait()
    finally:
        if handle:
            handle.close()


def fetch(settings: dict[str, Any], work_dir: Path) -> None:
    """Run the SFTP download script with a job file (connection, folders, patterns); the password goes in its
    environment, never on its command line."""
    sftp = settings['sftp']
    jobs = [{'kind': 'logs', 'remote_dir': sftp['remote_logs_dir'], 'pattern': sftp['logs_pattern'],
             'local_dir': str(S.resolve(settings, settings['paths']['logs_dir']))}]
    if sftp.get('remote_cdr_dir'):
        jobs.append({'kind': 'cdr', 'remote_dir': sftp['remote_cdr_dir'], 'pattern': sftp['cdr_pattern'],
                     'local_dir': str(S.resolve(settings, settings['paths']['cdr_dir']))})
    job = {
        'host': sftp['host'], 'port': int(sftp.get('port') or 22), 'username': sftp['username'],
        'password_env': 'LOGS_RCA_SFTP_PASSWORD', 'key_file': str(S.resolve(settings, sftp['key_file'])) if sftp.get('key_file') else '',
        'jobs': jobs, 'delete_after_download': bool(sftp.get('delete_after_download')),
        'state_file': str(work_dir / 'sftp_downloaded.json'),
    }
    job_file = work_dir / 'sftp_job.json'
    job_file.write_text(json.dumps(job, indent=2), encoding='utf-8')
    values = {'package': str(S.PACKAGE_ROOT), 'job_file': str(job_file)}
    command: list[str] = []
    for part in sftp['command']:
        command += python_command(settings) if part == '{python}' else [str(part).format(**values)]
    for item in jobs:
        Path(item['local_dir']).mkdir(parents=True, exist_ok=True)
    log.info('SFTP download from %s', sftp['host'])
    code = run_step(command, work_dir / 'logs' / 'sftp_fetch.log', cwd=S.PACKAGE_ROOT,
                    env={'LOGS_RCA_SFTP_PASSWORD': S.get_secret(settings, 'sftp')},
                    timeout_s=float(sftp.get('timeout_minutes') or 120) * 60)
    if code != 0:
        raise RunnerError(f'The SFTP download failed (exit code {code}); see work/logs/sftp_fetch.log.', 3)


def stage_logs(files: list[Path], stage: Path) -> None:
    """The logfiles of a day in a folder of their own (the pipeline reads a folder that holds only .sqc files)."""
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    for path in files:
        target = stage / path.name
        try:
            os.link(path, target)
        except OSError:
            shutil.copy2(path, target)


def csv_rows(path: Path) -> int:
    if not path.is_file():
        return 0
    with path.open('rb') as handle:
        return max(sum(1 for _ in handle) - 1, 0)


def process_day(settings: dict[str, Any], day: str, files: list[Path], cdrs: list[Path], work_dir: Path,
                day_out: Path) -> dict[str, Any]:
    pipeline_dir = S.resolve(settings, settings['pipeline']['dir'])
    config = S.resolve(settings, settings['pipeline']['config'])
    python = python_command(settings)
    stage = work_dir / 'stage' / day
    stage_logs(files, stage)
    day_out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    log.info('Day %s: %d logfiles, CDR %s', day, len(files), ', '.join(path.name for path in cdrs))
    code = run_step([*python, str(pipeline_dir / 'logs_rca_cdr_pipeline.py'), '--cdr-path', *map(str, cdrs),
                     '--logfiles-dir', str(stage), '--output-dir', str(day_out), '--config', str(config)],
                    day_out / 'stage1.log', cwd=pipeline_dir)
    consolidated = day_out / 'Consolidated_Dataset.csv'
    rows = csv_rows(consolidated)
    matched = csv_rows(day_out / 'Matched_Calls_Summary.csv')
    if not consolidated.is_file():
        return {'status': 'failed', 'message': f'Stage 1 wrote no Consolidated_Dataset.csv (exit code {code}).'}
    if rows == 0:
        return {'status': 'done', 'calls': matched, 'message': 'No failed call of the CDR matched a logfile of this day.'}
    code = run_step([*python, str(pipeline_dir / 'logs_rca_aggregation.py'), '--input', str(consolidated),
                     '--config', str(config), '--output-dir', str(day_out)], day_out / 'stage2.log', cwd=pipeline_dir)
    if not (day_out / 'RCA_Summary.csv').is_file():
        return {'status': 'failed', 'message': f'Stage 2 wrote no RCA_Summary.csv (exit code {code}).'}
    warnings = []
    stage2_log = (day_out / 'stage2.log').read_text(encoding='utf-8', errors='replace')
    for line in stage2_log.splitlines():
        if 'auto-run failed' in line:
            warnings.append(line.split(' - ', 1)[-1].strip())
    shutil.rmtree(stage, ignore_errors=True)
    return {'status': 'done', 'calls': matched, 'rows': rows, 'warnings': warnings,
            'minutes': round((time.monotonic() - started) / 60, 1)}


def merge(settings: dict[str, Any], days_dir: Path, merged: Path, log_file: Path) -> None:
    pipeline_dir = S.resolve(settings, settings['pipeline']['dir'])
    code = run_step([*python_command(settings), str(pipeline_dir / 'logs_rca_merge_outputs.py'), '--input', str(days_dir),
                     '--output', str(merged)], log_file, cwd=pipeline_dir)
    if code != 0:
        raise RunnerError(f'The merge failed (exit code {code}); see {log_file}.', 3)


def rebuild_kmz(settings: dict[str, Any], merged: Path, log_file: Path) -> bool:
    mode = settings['pipeline'].get('rebuild_kmz', 'auto')
    has_kmz = any((merged / 'KMZ_EXPORT').glob('*.kmz')) if (merged / 'KMZ_EXPORT').is_dir() else False
    has_data = any(merged.glob('Consolidated_Dataset*.csv'))
    if mode == 'never' or not has_data or (mode == 'auto' and has_kmz):
        return False
    pipeline_dir = S.resolve(settings, settings['pipeline']['dir'])
    code = run_step([*python_command(settings), str(pipeline_dir / 'logs_rca_merged_to_kmz.py'), '--input', str(merged),
                     '--pipeline-dir', str(pipeline_dir), '--config', str(S.resolve(settings, settings['pipeline']['config'])),
                     '--clean'], log_file, cwd=pipeline_dir)
    if code != 0:
        log.warning('KMZ rebuild ended with exit code %s; see %s.', code, log_file)
    return code == 0


def campaigns_of(merged: Path) -> list[str]:
    file = merged / 'RCA_Summary.csv'
    if not file.is_file():
        return []
    with file.open(newline='', encoding='utf-8-sig') as handle:
        return sorted({row.get('Campaign', '') for row in csv.DictReader(handle) if row.get('Campaign')})


def publish_db(settings: dict[str, Any], run_dir: Path) -> dict[str, int]:
    import logs_rca_db
    info = json.loads((run_dir / 'run.json').read_text(encoding='utf-8')) if (run_dir / 'run.json').is_file() else {}
    password = S.get_secret(settings, 'database')
    log.info('Publishing run %s to %s/%s', run_dir.name, settings['database']['host'], settings['database']['database'])
    return logs_rca_db.publish(settings, password, run_dir.name, run_dir / 'merged', info, log=log.info)


def write_run_json(run_dir: Path, info: dict[str, Any]) -> None:
    tmp = run_dir / 'run.json.tmp'
    tmp.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, run_dir / 'run.json')


def prune(settings: dict[str, Any], output_dir: Path) -> None:
    keep = int(settings['output'].get('keep_runs') or 0)
    runs = sorted((path for path in (output_dir / 'runs').glob('*') if path.is_dir()), key=lambda item: item.name)
    if keep > 0:
        for path in runs[:-keep]:
            shutil.rmtree(path, ignore_errors=True)


# --- the cycle -------------------------------------------------------------------------------------------------------

def cycle(settings: dict[str, Any], *, fetch_logs: bool = True, only_days: set[str] | None = None, force: bool = False,
          retry_failed: bool = False, output: str | None = None) -> int:
    paths = settings['paths']
    work_dir, output_dir = S.resolve(settings, paths['work_dir']), S.resolve(settings, paths['output_dir'])
    logs_dir, cdr_dir = S.resolve(settings, paths['logs_dir']), S.resolve(settings, paths['cdr_dir'])
    to_folder = settings['output']['folder'] if output is None else output in ('folder', 'both')
    to_db = settings['database']['enabled'] if output is None else output in ('db', 'both')
    with run_lock(work_dir):
        write_status(work_dir, state='running', step='starting')
        try:
            if fetch_logs and settings['sftp']['enabled']:
                write_status(work_dir, step='SFTP download')
                fetch(settings, work_dir)
            write_status(work_dir, step='reading logfiles and CDRs')
            logs = scan_logs(logs_dir)
            cdrs = scan_cdrs(cdr_dir)
            config_sig = sha256_file(S.resolve(settings, settings['pipeline']['config']))
            settle = float(settings['schedule'].get('settle_minutes') or 0) * 60
            ready: list[tuple[str, list[Path], dict[str, Any], str]] = []
            with state_db(work_dir) as db:
                known = {row['day']: dict(row) for row in db.execute('SELECT * FROM days')}
                for day in sorted(logs):
                    if only_days and day not in only_days:
                        continue
                    sig, newest = logs_signature(logs[day])
                    cdr = cdrs.get(day)
                    before = known.get(day, {})
                    values = {'logs_sig': sig, 'cdr_sig': cdr['sig'] if cdr else None, 'config_sig': config_sig,
                              'logfiles': len(logs[day]), 'cdr_rows': cdr['rows'] if cdr else 0}
                    if time.time() - newest < settle and not force:
                        status, message = 'settling', 'Logfiles still arriving.'
                    elif not cdr:
                        status, message = 'waiting_cdr', 'No CDR rows for this day yet.'
                    else:
                        changed = any(before.get(key) != values[key] for key in ('logs_sig', 'cdr_sig', 'config_sig'))
                        if not settings['schedule'].get('reprocess_on_change', True) and before.get('status') == 'done':
                            changed = False
                        failed_again = retry_failed and before.get('status') == 'failed'
                        if force or failed_again or before.get('status') not in ('done', 'failed') or \
                                (changed and before.get('status') in ('done', 'failed')):
                            ready.append((day, logs[day], cdr, sig))
                            continue
                        status, message = before.get('status'), before.get('message')
                    db.execute("""INSERT INTO days (day, status, logs_sig, cdr_sig, config_sig, logfiles, cdr_rows, message, updated_at)
                                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(day) DO UPDATE SET status = excluded.status,
                                  logfiles = excluded.logfiles, cdr_rows = excluded.cdr_rows, message = excluded.message,
                                  updated_at = excluded.updated_at""",
                               (day, status, None, None, None, values['logfiles'], values['cdr_rows'], message, now_iso()))
            pending_db = _pending_db_runs(work_dir) if to_db else []
            if not ready:
                log.info('No day to process (%d days known).', len(logs))
                code = _republish(settings, output_dir, work_dir, pending_db)
                write_status(work_dir, state='idle', step='', last_cycle=now_iso())
                return code
            return _run(settings, ready, config_sig, work_dir, output_dir, to_folder, to_db, pending_db)
        except Exception:
            write_status(work_dir, state='idle', step='', last_cycle=now_iso(), last_error=str(sys.exc_info()[1]))
            raise


def _pending_db_runs(work_dir: Path) -> list[str]:
    with state_db(work_dir) as db:
        return [row['run_id'] for row in db.execute(
            "SELECT run_id FROM runs WHERE status IN ('complete', 'partial') AND db_status = 'failed' ORDER BY run_id")]


def _republish(settings: dict[str, Any], output_dir: Path, work_dir: Path, run_ids: list[str]) -> int:
    code = 0
    for run_id in run_ids:
        run_dir = output_dir / 'runs' / run_id
        try:
            publish_db(settings, run_dir)
            status = 'published'
        except Exception as exc:  # noqa: BLE001 - kept for the next cycle
            log.error('Run %s could not be published to the database: %s', run_id, exc)
            status, code = 'failed', 3
        with state_db(work_dir) as db:
            db.execute('UPDATE runs SET db_status = ? WHERE run_id = ?', (status, run_id))
    return code


def _run(settings: dict[str, Any], ready: list[tuple[str, list[Path], dict[str, Any], str]], config_sig: str,
         work_dir: Path, output_dir: Path, to_folder: bool, to_db: bool, pending_db: list[str]) -> int:
    run_id = datetime.now().strftime('%Y%m%d-%H%M%S')
    run_dir = output_dir / 'runs' / run_id
    days_dir = run_dir / 'days'
    info: dict[str, Any] = {
        'run_id': run_id, 'status': 'running', 'contract_version': S.CONTRACT_VERSION, 'runner_version': RUNNER_VERSION,
        'package_version': package_version(settings), 'config_sha256': config_sig, 'started_at': now_iso(),
        'days': [], 'day_results': {}, 'files': {}, 'warnings': [], 'campaigns': [],
    }
    with state_db(work_dir) as db:
        db.execute('INSERT OR REPLACE INTO runs (run_id, status, days, started_at) VALUES (?, ?, ?, ?)',
                   (run_id, 'running', json.dumps([item[0] for item in ready]), info['started_at']))
    log.info('Run %s: %d days to process (%s)', run_id, len(ready), ', '.join(item[0] for item in ready))
    for day, files, cdr, sig in ready:
        write_status(work_dir, step=f'processing {day}', run_id=run_id)
        try:
            result = process_day(settings, day, files, cdr['paths'], work_dir, days_dir / day)
        except RunnerError as exc:
            result = {'status': 'failed', 'message': str(exc)}
        info['day_results'][day] = result
        info['warnings'] += [f'{day}: {text}' for text in result.get('warnings', [])]
        if result['status'] == 'done':
            info['days'].append(day)
        else:
            log.error('Day %s failed: %s', day, result.get('message'))
        with state_db(work_dir) as db:
            db.execute("""INSERT INTO days (day, status, logs_sig, cdr_sig, config_sig, logfiles, cdr_rows, calls, last_run_id, message, updated_at)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(day) DO UPDATE SET status = excluded.status,
                          logs_sig = excluded.logs_sig, cdr_sig = excluded.cdr_sig, config_sig = excluded.config_sig,
                          logfiles = excluded.logfiles, cdr_rows = excluded.cdr_rows, calls = excluded.calls,
                          last_run_id = excluded.last_run_id, message = excluded.message, updated_at = excluded.updated_at""",
                       (day, result['status'], sig, cdr['sig'], config_sig, len(files), cdr['rows'], result.get('calls'),
                        run_id, result.get('message') or '; '.join(result.get('warnings', [])), now_iso()))
    code = 0
    if info['days']:
        write_status(work_dir, step='merging')
        for day in list(info['day_results']):
            if day not in info['days']:
                shutil.rmtree(days_dir / day, ignore_errors=True)
        merged = run_dir / 'merged'
        merge(settings, days_dir, merged, run_dir / 'merge.log')
        info['kmz_rebuilt'] = rebuild_kmz(settings, merged, run_dir / 'kmz.log')
        info['files'] = {path.name: csv_rows(path) for path in sorted(merged.glob('*.csv'))}
        info['campaigns'] = campaigns_of(merged)
        for day in info['days']:
            target = output_dir / 'days' / day
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(days_dir / day, target)
        if settings['pipeline'].get('merge_all_days', True):
            write_status(work_dir, step='merging every day')
            merge(settings, output_dir / 'days', output_dir / '_MERGED', output_dir / 'merge_all.log')
            if (merged / 'KMZ_EXPORT').is_dir():
                shutil.copytree(merged / 'KMZ_EXPORT', output_dir / '_MERGED' / 'KMZ_EXPORT', dirs_exist_ok=True)
    failed = [day for day, result in info['day_results'].items() if result['status'] != 'done']
    info['status'] = 'failed' if not info['days'] else ('partial' if failed else 'complete')
    info['finished_at'] = now_iso()
    write_run_json(run_dir, info)
    db_status = None
    if to_db and info['days']:
        write_status(work_dir, step='publishing to the database')
        try:
            info['database'] = publish_db(settings, run_dir)
            db_status = 'published'
        except Exception as exc:  # noqa: BLE001 - retried by the next cycle
            log.error('The run could not be published to the database (retried next cycle): %s', exc)
            info['database_error'] = str(exc)
            db_status, code = 'failed', 3
        write_run_json(run_dir, info)
    code = max(code, _republish(settings, output_dir, work_dir, pending_db))
    if not to_folder and db_status == 'published':
        for child in run_dir.iterdir():
            if child.name not in ('run.json', 'merge.log'):
                shutil.rmtree(child, ignore_errors=True) if child.is_dir() else child.unlink()
    with state_db(work_dir) as db:
        db.execute('UPDATE runs SET status = ?, finished_at = ?, db_status = ?, message = ? WHERE run_id = ?',
                   (info['status'], info['finished_at'], db_status, '; '.join(failed), run_id))
    prune(settings, output_dir)
    write_status(work_dir, state='idle', step='', last_cycle=now_iso(), last_run=run_id, last_run_status=info['status'])
    log.info('Run %s %s: %d days done, %d failed.', run_id, info['status'], len(info['days']), len(failed))
    return 3 if failed or code else 0


# --- watch, check, status --------------------------------------------------------------------------------------------

def next_nightly(at: str, after: datetime) -> datetime:
    hour, minute = (int(part) for part in (at or '02:00').split(':')[:2])
    moment = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return moment if moment > after else moment + timedelta(days=1)


def watch(settings_file: str | None, args: argparse.Namespace) -> int:
    """Run cycles for ever with the schedule of the settings (read again before each cycle)."""
    settings = S.load_settings(settings_file)
    work_dir = S.resolve(settings, settings['paths']['work_dir'])
    nightly = next_nightly(settings['schedule'].get('nightly_at', '02:00'), datetime.now())
    log.info('Watching (%s). Stop with Ctrl+C or by stopping the scheduled task.', settings['schedule']['mode'])
    first = True
    while True:
        settings = S.load_settings(settings_file)
        mode = settings['schedule']['mode']
        now = datetime.now()
        is_nightly = now >= nightly
        if mode == 'watch' or (mode == 'nightly' and is_nightly):
            try:
                cycle(settings, fetch_logs=not args.no_fetch, retry_failed=is_nightly, output=args.output)
            except RunnerError as exc:
                log.error('%s', exc)
            except Exception:  # noqa: BLE001 - the watch keeps going
                log.exception('The cycle failed; the next one runs as planned.')
        if is_nightly:
            nightly = next_nightly(settings['schedule'].get('nightly_at', '02:00'), datetime.now())
        first = False
        poll = max(float(settings['schedule'].get('poll_minutes') or 15), 1) * 60
        wait_until = datetime.now() + timedelta(seconds=poll) if mode == 'watch' else nightly
        wait_until = min(wait_until, nightly)
        write_status(work_dir, state='watching', mode=mode, next_check=wait_until.replace(microsecond=0).isoformat())
        while datetime.now() < wait_until:
            if (work_dir / 'logs_rca.stop').is_file():
                (work_dir / 'logs_rca.stop').unlink(missing_ok=True)
                write_status(work_dir, state='stopped', next_check='')
                log.info('Stop requested; watch ended.')
                return 0
            time.sleep(min(10.0, max((wait_until - datetime.now()).total_seconds(), 0.1)))


def check(settings: dict[str, Any]) -> int:
    problems = S.validate(settings)
    for line in problems:
        print('PROBLEM ', line)
    probe = S.PACKAGE_ROOT / 'logs_rca_runner' / 'logs_rca_probe.py'
    result = subprocess.run([*python_command(settings), str(probe)], capture_output=True, text=True)
    print('OK      ' if result.returncode == 0 else 'PROBLEM ', 'Pipeline packages:',
          (result.stdout or result.stderr).strip().splitlines()[-1] if (result.stdout or result.stderr) else '')
    problems += [] if result.returncode == 0 else ['pipeline packages']
    for name, key in (('Logfiles', 'logs_dir'), ('CDR', 'cdr_dir')):
        folder = S.resolve(settings, settings['paths'][key])
        print('OK      ' if folder.is_dir() else 'NOTE    ', f'{name} folder: {folder}', '' if folder.is_dir() else '(created on the first run)')
    if settings['sftp']['enabled']:
        script = str(settings['sftp']['command'])
        print('OK      ' if S.has_secret(settings, 'sftp') or settings['sftp'].get('key_file') else 'NOTE    ',
              'SFTP: password or key', 'set' if S.has_secret(settings, 'sftp') or settings['sftp'].get('key_file') else 'not set')
        fetcher = S.PACKAGE_ROOT / 'logs_rca_sftp' / 'logs_rca_sftp_fetch.py'
        if '{package}/logs_rca_sftp/logs_rca_sftp_fetch.py' in script and not fetcher.is_file():
            print('PROBLEM  SFTP download script not installed: put it in logs_rca_sftp/ (see its README).')
            problems.append('sftp script')
    if settings['database']['enabled']:
        try:
            import logs_rca_db
            print('OK      ', logs_rca_db.check(settings, S.get_secret(settings, 'database')))
        except Exception as exc:  # noqa: BLE001
            print('PROBLEM  Database:', exc)
            problems.append('database')
    return 1 if problems else 0


def status(settings: dict[str, Any]) -> int:
    work_dir = S.resolve(settings, settings['paths']['work_dir'])
    with state_db(work_dir) as db:
        print(f'{"Day":<12}{"Status":<13}{"Logs":>6}{"CDR rows":>10}{"Calls":>7}  Run              Message')
        for row in db.execute('SELECT * FROM days ORDER BY day'):
            print(f'{row["day"]:<12}{row["status"]:<13}{row["logfiles"] or 0:>6}{row["cdr_rows"] or 0:>10}'
                  f'{row["calls"] if row["calls"] is not None else "":>7}  {row["last_run_id"] or "":<16} {row["message"] or ""}')
        print()
        for row in db.execute('SELECT * FROM runs ORDER BY run_id DESC LIMIT 15'):
            print(f'Run {row["run_id"]}  {row["status"]:<9} database: {row["db_status"] or "-":<10} days {row["days"]}')
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Logs RCA runner: download, process, merge and publish.')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--once', action='store_true', help='run one cycle')
    mode.add_argument('--watch', action='store_true', help='keep running with the schedule of the settings')
    mode.add_argument('--check', action='store_true', help='check the settings, pipeline, SFTP and database')
    mode.add_argument('--status', action='store_true', help='show the days and runs')
    mode.add_argument('--publish', metavar='RUN_ID', help='write a finished run to the database again')
    parser.add_argument('--settings', help='settings file (default: logs_rca_settings.json of the package)')
    parser.add_argument('--days', help='only these days, comma separated (YYYY-MM-DD)')
    parser.add_argument('--force', action='store_true', help='process the days even if nothing changed')
    parser.add_argument('--no-fetch', action='store_true', help='do not download from SFTP')
    parser.add_argument('--output', choices=('folder', 'db', 'both'), help='override the outputs of the settings')
    parser.add_argument('--version', action='version', version=f'Logs RCA runner {RUNNER_VERSION}')
    parser.add_argument('-v', '--verbose', action='store_true')
    args = parser.parse_args(argv)
    settings = S.load_settings(args.settings)
    setup_logging(S.resolve(settings, settings['paths']['work_dir']), args.verbose)
    try:
        if args.check:
            return check(settings)
        if args.status:
            return status(settings)
        problems = S.validate(settings)
        if problems:
            raise RunnerError(' '.join(problems), 1)
        if args.publish:
            run_dir = S.resolve(settings, settings['paths']['output_dir']) / 'runs' / args.publish
            if not (run_dir / 'merged').is_dir():
                raise RunnerError(f'Run {args.publish} has no merged folder in {run_dir}.', 1)
            publish_db(settings, run_dir)
            return 0
        if args.watch:
            return watch(args.settings, args)
        days = {item.strip() for item in args.days.split(',')} if args.days else None
        return cycle(settings, fetch_logs=not args.no_fetch, only_days=days, force=args.force, output=args.output)
    except RunnerError as exc:
        log.error('%s', exc)
        return exc.code
    except KeyboardInterrupt:
        log.info('Stopped.')
        return 0


if __name__ == '__main__':
    sys.exit(main())
