"""Short-lived CSV jobs shared by web replicas through the application data volume."""
import hashlib
import json
import re
import shutil
import sqlite3
import time
from pathlib import Path
from threading import BoundedSemaphore, Thread
from uuid import uuid4

from src.modules.builders.query_builder import iter_query_csv
from src.modules.core import job_times

_slots = BoundedSemaphore(2)
TTL = 1800


def cleanup(root: Path):
    cutoff = time.time() - TTL
    for folder in root.glob('[0-9a-f]*'):
        if not re.fullmatch('[a-f0-9]{64}', folder.name):
            continue
        try:
            if folder.stat().st_mtime < cutoff:
                shutil.rmtree(folder)
        except OSError:
            continue


def location(root, workspace, user, token):
    if not re.fullmatch('[a-f0-9]{32}', token):
        raise FileNotFoundError
    identity = json.dumps([workspace.id, user.username, user.session_marker, token])
    return root / hashlib.sha256(identity.encode()).hexdigest()


def publish(folder, status, rows=0, detail=''):
    pending = folder / 'status.tmp'
    pending.write_text(json.dumps(dict(status=status, rows=rows, detail=detail)), encoding='utf-8')
    pending.replace(folder / 'status.json')


def start(root, workspace, user, datasets, sql, filters, expected, log):
    if not _slots.acquire(blocking=False):
        raise RuntimeError('CSV export workers are busy. Try again shortly.')
    try:
        token = uuid4().hex
        folder = location(root, workspace, user, token)
        folder.mkdir(parents=True, mode=0o700)
        publish(folder, 'running')
        Thread(target=job_times.bind(_write), args=(folder, workspace.database_path, datasets, sql, filters, expected, log),
               daemon=True, name='query-csv').start()
        return token
    except Exception:
        _slots.release()
        raise


def _write(folder, database, datasets, sql, filters, expected, log):
    started = time.monotonic()
    path = folder / 'results.csv'
    stop = folder / 'cancel'
    rows = 0
    last_update = last_check = 0
    state, detail, error = 'failed', '', ''
    size = 0

    def cancelled():
        nonlocal last_check
        now = time.monotonic()
        if now - last_check < .2:
            return False
        last_check = now
        return stop.exists() or not folder.exists()

    def progress(count):
        nonlocal rows, last_update
        rows = count
        if cancelled():
            raise InterruptedError
        if time.monotonic() - last_update >= .5:
            publish(folder, 'running', rows)
            last_update = time.monotonic()

    try:
        with path.open('w', encoding='utf-8', newline='') as output:
            for chunk in iter_query_csv(database, datasets, sql, column_filters=filters,
                                        progress=progress, cancelled=cancelled):
                output.write(chunk)
        size = path.stat().st_size
        if stop.exists():
            raise InterruptedError
        if rows != expected:
            raise ValueError(f'Export returned {rows:,} rows instead of {expected:,}. Run the query again before exporting.')
        state = 'ready'
    except Exception as exc:
        error = repr(exc)
        if stop.exists():
            state, detail = 'cancelled', 'CSV export cancelled.'
        else:
            detail = str(exc) if isinstance(exc, (ValueError, sqlite3.Error)) else 'CSV export failed. See App Events.'
    finally:
        try:
            if state != 'ready':
                path.unlink(missing_ok=True)
            publish(folder, state, rows, detail)
            log(state, dict(rows=rows, expected=expected, bytes=size, error=error,
                            duration_seconds=round(time.monotonic() - started, 2)))
        finally:
            _slots.release()
