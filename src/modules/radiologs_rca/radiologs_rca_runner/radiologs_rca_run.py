"""RadioLogs RCA runner: downloads the logs, runs the RadioLogs RCA pipeline day by day, merges and publishes the results.

It does not hold any RCA logic: it calls the scripts of the radiologs_rca/ folder (maintained apart) through their
command line, with the settings of radiologs_rca_settings.json.

  python radiologs_rca_run.py --once                      one cycle: download, process the days that are ready, publish
  python radiologs_rca_run.py --watch                     keep running with the schedule of the settings (nightly or watch)
  python radiologs_rca_run.py --once --days 2026-11-18,2026-11-19 --force --no-fetch
  python radiologs_rca_run.py --check                     check the settings, the pipeline, SFTP and the database
  python radiologs_rca_run.py --status                    days and runs known so far
  python radiologs_rca_run.py --publish RUN_ID            write a finished run to the database again

A cycle, day by day (a day = the date in the names of the .sqc logfiles):
  1. The days to process: those with failed calls in the CDR files (of the last max_days_back days), never processed or
     whose CDR rows, logfiles or RCA rules changed.
  2. With the download on, one day at a time (oldest first, as the CDRs of the latest days may not be complete yet): only the logfiles holding its failed calls are downloaded
     (FTP/SFTP, external download script), the day is processed in a run of its own and its logfiles deleted.
     Without it, a day is ready when its logfiles did not change for settle_minutes.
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
import radiologs_rca_settings as S  # noqa: E402

RUNNER_VERSION = '1.0'
DAY_RE = re.compile(r'(\d{4})-(\d{2})-(\d{2})')
CDR_DATE_COLUMNS = ('Call_Start_Time', 'Test_Start_Time')
log = logging.getLogger('radiologs_rca_runner')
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
    'script' mode, when the runner runs inside RadioLogsRCA), else the Python of the package or the one running this."""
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
    if not any(getattr(h, '_radiologs_rca', False) for h in root.handlers):
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        console._radiologs_rca = True  # type: ignore[attr-defined]
        rotating = logging.handlers.RotatingFileHandler(work_dir / 'logs' / 'radiologs_rca_runner.log', maxBytes=5_000_000,
                                                        backupCount=5, encoding='utf-8')
        rotating.setFormatter(fmt)
        rotating._radiologs_rca = True  # type: ignore[attr-defined]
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
    conn = sqlite3.connect(work_dir / 'radiologs_rca_state.sqlite', timeout=30)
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
    handle = open(work_dir / 'radiologs_rca.lock', 'a+')
    try:
        if os.name == 'nt':
            import msvcrt
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise RunnerError('Another RadioLogs RCA run is going on in this work folder.', 2)
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise RunnerError('Another RadioLogs RCA run is going on in this work folder.', 2)
        handle.seek(0)
        handle.truncate()
        handle.write(f'{os.getpid()} {now_iso()}\n')
        handle.flush()
        yield
    finally:
        handle.close()


def write_status(work_dir: Path, **values: Any) -> None:
    file = work_dir / 'radiologs_rca_status.json'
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


def _failed_rows(header: list[str], data: bool) -> tuple[int | None, set[str]]:
    """The status column and the values of the calls or sessions the pipeline analyses (as stage 1 reads them)."""
    column, values = ('Test_Result', {'failed', 'cutoff'}) if data else ('Call_Status', {'failed', 'dropped'})
    return (header.index(column) if column in header else None), values


def scan_cdrs(cdr_dir: Path) -> dict[str, dict[str, Any]]:
    """For each day: the CDR files holding failed calls or sessions of that day and a signature of those rows.

    Only the rows the pipeline analyses count (Voice: Failed or Dropped; Data, a file with 'Data' in its name: Failed or
    Cutoff). The day of a row is the date in its log file name (File_Name_A, File_Name_B, File_Name, as the logs are
    kept on the server by that date), else the date of its start time. When several files of the same kind hold the
    same day, only the most recently changed one is used for that day (a FINAL CDR replacing the DAILY ones).
    """
    found: dict[str, dict[str, Any]] = {}
    if not cdr_dir.is_dir():
        return found
    per_file: list[tuple[Path, str, float, dict[str, Any], dict[str, int], dict[str, set[str]]]] = []
    for path in sorted(cdr_dir.rglob('*.csv')):
        if path.name.startswith('._'):
            continue
        kind = 'data' if 'Data' in path.name else 'voice'
        digests: dict[str, Any] = {}
        counts: dict[str, int] = {}
        logfiles: dict[str, set[str]] = {}
        for encoding in ('utf-8-sig', 'cp1252'):
            try:
                digests, counts, logfiles = {}, {}, {}
                with path.open(newline='', encoding=encoding) as handle:
                    reader = csv.reader(handle)
                    header = [name.strip() for name in next(reader, [])]
                    start = next((header.index(name) for name in CDR_DATE_COLUMNS if name in header), None)
                    names = [header.index(name) for name in ('File_Name_A', 'File_Name_B', 'File_Name') if name in header]
                    status, failed = _failed_rows(header, kind == 'data')
                    if start is None and not names:
                        log.warning('CDR %s has no Call_Start_Time, Test_Start_Time or File_Name column; it is ignored.', path.name)
                        break
                    for row in reader:
                        if status is not None and (status >= len(row) or row[status].strip().lower() not in failed):
                            continue
                        day = next((day_of(row[i]) for i in names if i < len(row) and day_of(row[i])), None)
                        if not day and start is not None and start < len(row):
                            day = cdr_day(row[start])
                        if day:
                            digests.setdefault(day, hashlib.sha256()).update(('\x1f'.join(row) + '\n').encode())
                            counts[day] = counts.get(day, 0) + 1
                            logfiles.setdefault(day, set()).update(
                                Path(row[i].strip().replace('\\', '/')).name for i in names if i < len(row) and row[i].strip())
                break
            except UnicodeDecodeError:
                continue
        per_file.append((path, kind, path.stat().st_mtime, digests, counts, logfiles))
    for path, kind, mtime, digests, counts, logfiles in per_file:
        for day, digest in digests.items():
            entry = found.setdefault(day, {'files': {}, 'rows': 0})
            current = entry['files'].get(kind)
            if current is None or mtime > current[1]:
                entry['files'][kind] = (path, mtime, digest.hexdigest(), counts[day], sorted(logfiles.get(day, ())))
    for day, entry in found.items():
        entry['rows'] = sum(item[3] for item in entry['files'].values())
        entry['sig'] = hashlib.sha256('|'.join(f'{kind}:{item[2]}' for kind, item in sorted(entry['files'].items()))
                                      .encode()).hexdigest()
        entry['paths'] = [item[0] for _kind, item in sorted(entry['files'].items())]
        # The log file names (.mf) of the failed calls: the download fetches only the logfiles holding them.
        entry['logfiles'] = sorted({name for item in entry['files'].values() for name in item[4]})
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


def download_days(settings: dict[str, Any], work_dir: Path, days: list[str],
                  wanted: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """Run the download script for these day folders (and the CDR folder, if set) with a job file; the password goes in
    its environment, never on its command line. ``wanted`` gives, per day, the log file names (.mf) of its failed calls:
    only the logfiles holding them are downloaded (every logfile of the day when off or when they cannot be told).
    Returns its result per day (downloaded, missing or failed)."""
    download = settings['download']
    logs_dir = S.resolve(settings, settings['paths']['logs_dir'])
    result_file = work_dir / 'download_result.json'
    result_file.unlink(missing_ok=True)
    job = {
        'protocol': download['protocol'], 'host': download['host'], 'ftp_port': int(download.get('ftp_port') or 21),
        'sftp_port': int(download.get('sftp_port') or 22), 'username': download['username'],
        'password_env': 'RADIOLOGS_RCA_DOWNLOAD_PASSWORD',
        'key_file': str(S.resolve(settings, download['key_file'])) if download.get('key_file') else '',
        'remote_base': download.get('remote_base') or '/', 'days': days, 'local_dir': str(logs_dir),
        'wanted': (wanted or {}) if download.get('only_failed_call_logs', True) else {},
        'cdr': {'remote_dir': download.get('remote_cdr_dir') or '', 'pattern': download.get('cdr_pattern') or '*.csv',
                'local_dir': str(S.resolve(settings, settings['paths']['cdr_dir']))},
        'result_file': str(result_file),
    }
    job_file = work_dir / 'download_job.json'
    job_file.write_text(json.dumps(job, indent=2), encoding='utf-8')
    values = {'package': str(S.PACKAGE_ROOT), 'job_file': str(job_file)}
    command: list[str] = []
    for part in download['command']:
        command += python_command(settings) if part == '{python}' else [str(part).format(**values)]
    logs_dir.mkdir(parents=True, exist_ok=True)
    log.info('Download from %s (%s): %s', download['host'], download['protocol'], ', '.join(days) or 'CDR folder only')
    code = run_step(command, work_dir / 'logs' / 'download.log', cwd=S.PACKAGE_ROOT,
                    env={'RADIOLOGS_RCA_DOWNLOAD_PASSWORD': S.get_secret(settings, 'download')},
                    timeout_s=float(download.get('timeout_minutes') or 180) * 60)
    results = json.loads(result_file.read_text(encoding='utf-8')) if result_file.is_file() else {}
    if code in (1, 2) or not result_file.is_file():
        raise RunnerError(f'The download failed (exit code {code}); see work/logs/download.log.', 3)
    for day, item in results.items():
        if not day.startswith('_') and item.get('status') == 'failed':
            log.warning('Download of %s failed: %s', day, item.get('error'))
    return results


def delete_downloaded_logs(settings: dict[str, Any], day: str) -> None:
    """The folders of a day the download wrote (<campaign>/<day>; logs put in the logfiles folder another way are not
    touched)."""
    logs_dir = S.resolve(settings, settings['paths']['logs_dir'])
    folders = [folder for folder in (logs_dir / day, *logs_dir.glob(f'*/{day}')) if folder.is_dir()]
    for folder in folders:
        shutil.rmtree(folder, ignore_errors=True)
    if folders:
        log.info('Day %s: downloaded logs deleted.', day)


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
    code = run_step([*python, str(pipeline_dir / 'radiologs_rca_cdr_pipeline.py'), '--cdr-path', *map(str, cdrs),
                     '--logfiles-dir', str(stage), '--output-dir', str(day_out), '--config', str(config)],
                    day_out / 'stage1.log', cwd=pipeline_dir)
    consolidated = day_out / 'Consolidated_Dataset.csv'
    rows = csv_rows(consolidated)
    matched = csv_rows(day_out / 'Matched_Calls_Summary.csv')
    if not consolidated.is_file():
        return {'status': 'failed', 'message': f'Stage 1 wrote no Consolidated_Dataset.csv (exit code {code}).'}
    if rows == 0:
        return {'status': 'done', 'calls': matched, 'message': 'No failed call of the CDR matched a logfile of this day.'}
    code = run_step([*python, str(pipeline_dir / 'radiologs_rca_aggregation.py'), '--input', str(consolidated),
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
    code = run_step([*python_command(settings), str(pipeline_dir / 'radiologs_rca_merge_outputs.py'), '--input', str(days_dir),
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
    code = run_step([*python_command(settings), str(pipeline_dir / 'radiologs_rca_merged_to_kmz.py'), '--input', str(merged),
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
    import radiologs_rca_db
    info = json.loads((run_dir / 'run.json').read_text(encoding='utf-8')) if (run_dir / 'run.json').is_file() else {}
    password = S.get_secret(settings, 'database')
    log.info('Publishing run %s to %s/%s', run_dir.name, settings['database']['host'], settings['database']['database'])
    return radiologs_rca_db.publish(settings, password, run_dir.name, run_dir / 'merged', info, log=log.info)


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
          retry_failed: bool | str = False, output: str | None = None, max_days: int = 0) -> int:
    """One cycle. ``retry_failed``: True processes again every failed day, a time (ISO) only those that failed before
    it (so a day retried and failed again waits for the next retry). ``max_days``: at most that many days processed
    (0: every pending day), so several workspaces can take turns on one server."""
    paths = settings['paths']
    work_dir, output_dir = S.resolve(settings, paths['work_dir']), S.resolve(settings, paths['output_dir'])
    logs_dir, cdr_dir = S.resolve(settings, paths['logs_dir']), S.resolve(settings, paths['cdr_dir'])
    to_folder = settings['output']['folder'] if output is None else output in ('folder', 'both')
    to_db = settings['database']['enabled'] if output is None else output in ('db', 'both')
    download_on = fetch_logs and settings['download']['enabled']
    with run_lock(work_dir):
        write_status(work_dir, state='running', step='starting')
        try:
            _recover_interrupted(work_dir)
            if download_on and settings['download'].get('remote_cdr_dir'):
                write_status(work_dir, step='downloading the CDR files')
                download_days(settings, work_dir, [])
            write_status(work_dir, step='reading logfiles and CDRs')
            cdrs = scan_cdrs(cdr_dir)
            logs = scan_logs(logs_dir)
            config_sig = sha256_file(S.resolve(settings, settings['pipeline']['config']))
            with state_db(work_dir) as db:
                known = {row['day']: dict(row) for row in db.execute('SELECT * FROM days')}
            notes: dict[str, tuple[str, str]] = {}
            pending = _pending_days(settings, cdrs, logs, known, config_sig, only_days, force, retry_failed, notes)
            pending_db = _pending_db_runs(work_dir) if to_db else []
            if download_on:
                return _download_and_run(settings, pending, cdrs, notes, config_sig, work_dir, output_dir, to_folder,
                                         to_db, pending_db, max_days)
            settle = float(settings['schedule'].get('settle_minutes') or 0) * 60
            ready: list[tuple[str, list[Path], dict[str, Any], str]] = []
            for day in pending:
                if day in notes:
                    continue
                if not logs.get(day):
                    notes[day] = ('no_logs', 'No logfiles for this day in the logfiles folder.')
                    continue
                sig, newest = logs_signature(logs[day])
                if time.time() - newest < settle and not force:
                    notes[day] = ('settling', 'Logfiles still arriving.')
                    continue
                ready.append((day, logs[day], cdrs[day], sig))
            if max_days:
                ready = ready[:max_days]
            _write_notes(work_dir, notes, cdrs, logs)
            if not ready:
                log.info('No day to process (%d days with failed calls, %d waiting).', len(cdrs), len(notes))
                code = _republish(settings, output_dir, work_dir, pending_db)
                write_status(work_dir, state='idle', step='', last_cycle=now_iso())
                return code
            return _run(settings, ready, config_sig, work_dir, output_dir, to_folder, to_db, pending_db)
        except Exception:
            write_status(work_dir, state='idle', step='', last_cycle=now_iso(), last_error=str(sys.exc_info()[1]))
            raise


def _recover_interrupted(work_dir: Path) -> None:
    """A run still 'running' while this cycle holds the lock was cut off (the machine or the tool restarted before its
    run.json was written): it is never imported, so its days are processed again."""
    with state_db(work_dir) as db:
        for row in db.execute("SELECT run_id FROM runs WHERE status = 'running'").fetchall():
            db.execute("UPDATE days SET status = 'interrupted', message = ? WHERE last_run_id = ? AND status = 'done'",
                       ('Its run was interrupted before it ended; processed again.', row['run_id']))
            db.execute("UPDATE runs SET status = 'interrupted' WHERE run_id = ?", (row['run_id'],))
            log.warning('Run %s was interrupted; its days are processed again.', row['run_id'])


def _write_notes(work_dir: Path, notes: dict[str, tuple[str, str]], cdrs: dict[str, Any],
                 logs: dict[str, list[Path]]) -> None:
    with state_db(work_dir) as db:
        for day, (status, message) in notes.items():
            cdr = cdrs.get(day)
            db.execute("""INSERT INTO days (day, status, logfiles, cdr_rows, message, updated_at)
                          VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(day) DO UPDATE SET status = excluded.status,
                          logfiles = excluded.logfiles, cdr_rows = excluded.cdr_rows, message = excluded.message,
                          updated_at = excluded.updated_at""",
                       (day, status, len(logs.get(day, [])), cdr['rows'] if cdr else 0, message, now_iso()))


def _download_and_run(settings: dict[str, Any], pending: list[str], cdrs: dict[str, Any],
                      notes: dict[str, tuple[str, str]], config_sig: str, work_dir: Path, output_dir: Path,
                      to_folder: bool, to_db: bool, pending_db: list[str], max_days: int = 0) -> int:
    """With the download on, one day at a time, the oldest first (the CDRs of the latest days may not be complete yet): download the logfiles of its failed calls, process
    it (a run of its own, imported as soon as it ends), delete its logfiles and go on with the next day. The disk only
    ever holds the logfiles of one day. When the server cannot be reached, the other days wait for the next cycle."""
    logs_dir = S.resolve(settings, settings['paths']['logs_dir'])
    code, runs = 0, 0
    days = sorted(day for day in pending if day not in notes)
    for index, day in enumerate(days):
        if max_days and runs >= max_days:
            break
        write_status(work_dir, step=f'downloading {day} ({index + 1} of {len(days)})')
        try:
            item = download_days(settings, work_dir, [day], {day: cdrs[day].get('logfiles', [])}).get(day, {})
        except RunnerError as exc:
            notes[day] = ('download_failed', str(exc))
            code = max(code, exc.code)
            break
        if item.get('status') == 'missing':
            notes[day] = ('not_on_server', f"No folder {item.get('remote', day)} on the server yet.")
            continue
        if item.get('status') != 'downloaded':
            notes[day] = ('download_failed', item.get('error') or 'Download failed.')
            continue
        files = scan_logs(logs_dir).get(day, [])
        if not files:
            notes[day] = ('no_logs', 'No logfile of its failed calls on the server.')
            continue
        code = max(code, _run(settings, [(day, files, cdrs[day], logs_signature(files)[0])], config_sig, work_dir,
                              output_dir, to_folder, to_db, pending_db if runs == 0 else []))
        runs += 1
    _write_notes(work_dir, notes, cdrs, {})
    if not runs:
        log.info('No day processed (%d days with failed calls, %d waiting).', len(cdrs), len(notes))
        code = max(code, _republish(settings, output_dir, work_dir, pending_db))
    write_status(work_dir, state='idle', step='', last_cycle=now_iso())
    return code


def _pending_days(settings: dict[str, Any], cdrs: dict[str, Any], logs: dict[str, list[Path]], known: dict[str, Any],
                  config_sig: str, only_days: set[str] | None, force: bool, retry_failed: bool | str,
                  notes: dict[str, tuple[str, str]]) -> list[str]:
    """The days to process now (to download first when the download is on), of the last max_days_back days. A day
    needs failed calls in the CDR; it
    is processed when it never was, when it failed (at the nightly retry), or, when processing again on change is on,
    when its CDR rows, the RCA rules or its logfiles (while they are still in the logfiles folder) changed."""
    pending = []
    again_on_change = settings['schedule'].get('reprocess_on_change', True)
    # Days older than max_days_back (0: no limit) are left out, unless asked for by name.
    days_back = int(settings['schedule'].get('max_days_back') or 0)
    oldest = (date.today() - timedelta(days=days_back)).isoformat() if days_back else ''
    for day in sorted(set(cdrs) | set(logs)):
        if only_days and day not in only_days:
            continue
        if oldest and day < oldest and not only_days:
            continue
        before = known.get(day, {})
        cdr = cdrs.get(day)
        if not cdr:
            notes[day] = ('waiting_cdr', 'No failed call of this day in the CDR yet.')
            continue
        status = before.get('status')
        if status == 'deleted' and not force:  # deleted by hand: processed again only when asked (requested)
            continue
        retry = retry_failed is True or (bool(retry_failed) and str(before.get('updated_at') or '') < str(retry_failed))
        if force or status not in ('done', 'failed') or (retry and status == 'failed'):
            pending.append(day)
            continue
        changed = before.get('cdr_sig') != cdr['sig'] or before.get('config_sig') != config_sig
        if logs.get(day):
            changed = changed or before.get('logs_sig') != logs_signature(logs[day])[0]
        if again_on_change and changed:
            pending.append(day)
    return pending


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
    while (output_dir / 'runs' / run_id).exists():  # runs of one day each can start within a second
        time.sleep(1)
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
            # The links of the day staged for the pipeline (the stage of a day processed well is removed by it).
            shutil.rmtree(work_dir / 'stage' / day, ignore_errors=True)
        # Done or failed, the downloaded logs of the day are deleted: a failed day is downloaded again when it is tried
        # again, so the logs of failed days never fill the disk (a whole day is many GB).
        if settings['download']['enabled'] and settings['download'].get('delete_logs_after_processing', True):
            delete_downloaded_logs(settings, day)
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
            if (work_dir / 'radiologs_rca.stop').is_file():
                (work_dir / 'radiologs_rca.stop').unlink(missing_ok=True)
                write_status(work_dir, state='stopped', next_check='')
                log.info('Stop requested; watch ended.')
                return 0
            time.sleep(min(10.0, max((wait_until - datetime.now()).total_seconds(), 0.1)))


def check(settings: dict[str, Any]) -> int:
    problems = S.validate(settings)
    for line in problems:
        print('PROBLEM ', line)
    probe = S.PACKAGE_ROOT / 'radiologs_rca_runner' / 'radiologs_rca_probe.py'
    result = subprocess.run([*python_command(settings), str(probe)], capture_output=True, text=True)
    print('OK      ' if result.returncode == 0 else 'PROBLEM ', 'Pipeline packages:',
          (result.stdout or result.stderr).strip().splitlines()[-1] if (result.stdout or result.stderr) else '')
    problems += [] if result.returncode == 0 else ['pipeline packages']
    for name, key in (('Logfiles', 'logs_dir'), ('CDR', 'cdr_dir')):
        folder = S.resolve(settings, settings['paths'][key])
        print('OK      ' if folder.is_dir() else 'NOTE    ', f'{name} folder: {folder}', '' if folder.is_dir() else '(created on the first run)')
    if settings['download']['enabled']:
        download = settings['download']
        script = S.PACKAGE_ROOT / 'radiologs_rca_download' / 'radiologs_rca_download.py'
        if '{package}/radiologs_rca_download/radiologs_rca_download.py' in download['command'] and not script.is_file():
            print('PROBLEM  Download script not found: radiologs_rca_download/radiologs_rca_download.py')
            problems.append('download script')
        elif not (S.has_secret(settings, 'download') or download.get('key_file')):
            print('PROBLEM  Download: no password or key set.')
            problems.append('download password')
        else:
            text = check_download(settings)
            print('OK      ' if ' ok,' in text else 'PROBLEM ', text)
            if ' ok,' not in text:
                problems.append('download server')
    if settings['database']['enabled']:
        try:
            import radiologs_rca_db
            print('OK      ', radiologs_rca_db.check(settings, S.get_secret(settings, 'database')))
        except Exception as exc:  # noqa: BLE001
            print('PROBLEM  Database:', exc)
            problems.append('database')
    return 1 if problems else 0


def check_download(settings: dict[str, Any]) -> str:
    """Signs in to the download server with each protocol of the settings and lists the base folder."""
    sys.path.insert(0, str(S.PACKAGE_ROOT / 'radiologs_rca_download'))
    import radiologs_rca_download as D
    download = settings['download']
    job = {**download, 'timeout_s': 20}
    password = S.get_secret(settings, 'download')
    order = {'ftp_then_sftp': ['ftp', 'sftp'], 'sftp': ['sftp'], 'ftp': ['ftp']}[download['protocol']]
    lines = []
    base = download.get('remote_base') or '/'
    for kind in order:
        try:
            if kind == 'ftp':
                conn: Any = D._ftp_connect(job, password)
                root = D.absolute('ftp', conn, base)
            else:
                conn = D._sftp_connect(job, password)
                root = D.absolute('sftp', conn, base)
            days = D.discover(kind, conn, root)
            if kind == 'ftp':
                conn.quit()
            else:
                conn[1].close()
                conn[0].close()
            campaigns = sorted({campaign for places in days.values() for campaign, _r in places})
            lines.append(f'{kind.upper()} ok, {len(days)} days of logs in {len(campaigns)} campaigns'
                         + (f' ({sorted(days)[0]} to {sorted(days)[-1]}; {", ".join(campaigns[:6])}{"…" if len(campaigns) > 6 else ""})' if days else ''))
        except Exception as exc:  # noqa: BLE001
            lines.append(f'{kind.upper()} failed: {exc}')
    return 'Download server ' + download['host'] + ': ' + '; '.join(lines)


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
    parser = argparse.ArgumentParser(description='RadioLogs RCA runner: download, process, merge and publish.')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--once', action='store_true', help='run one cycle')
    mode.add_argument('--watch', action='store_true', help='keep running with the schedule of the settings')
    mode.add_argument('--check', action='store_true', help='check the settings, pipeline, SFTP and database')
    mode.add_argument('--status', action='store_true', help='show the days and runs')
    mode.add_argument('--publish', metavar='RUN_ID', help='write a finished run to the database again')
    parser.add_argument('--settings', help='settings file (default: radiologs_rca_settings.json of the package)')
    parser.add_argument('--days', help='only these days, comma separated (YYYY-MM-DD)')
    parser.add_argument('--force', action='store_true', help='process the days even if nothing changed')
    parser.add_argument('--retry-failed', action='store_true', help='process again the days that failed')
    parser.add_argument('--retry-failed-before', metavar='TIME',
                        help='process again the days that failed before this time (ISO, YYYY-MM-DDTHH:MM:SS)')
    parser.add_argument('--max-days', type=int, default=0, help='process at most this many days in this cycle')
    parser.add_argument('--no-fetch', action='store_true', help='do not download from SFTP')
    parser.add_argument('--output', choices=('folder', 'db', 'both'), help='override the outputs of the settings')
    parser.add_argument('--version', action='version', version=f'RadioLogs RCA runner {RUNNER_VERSION}')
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
        return cycle(settings, fetch_logs=not args.no_fetch, only_days=days, force=args.force,
                     retry_failed=args.retry_failed_before or args.retry_failed, output=args.output,
                     max_days=max(args.max_days, 0))
    except RunnerError as exc:
        log.error('%s', exc)
        return exc.code
    except KeyboardInterrupt:
        log.info('Stopped.')
        return 0


if __name__ == '__main__':
    sys.exit(main())
