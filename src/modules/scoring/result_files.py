"""The results of the Saved Scorings in files of their own (ticket #244, phase 2 of the high-concurrency architecture).

A result is the JSON of its scores, GAP analysis, trends and maps: 25 MB on average and up to 70 MB in UK, 1.8 GB for its
72 Saved Scorings. Kept in ``saved_scorings.result_json``, each calculation wrote it into the workspace database while
it held its write lock, and every backup carried all of them. Now a result is written once into a file named by the
SHA-256 of its JSON, compressed with Zstandard, and ``result_json`` keeps only its reference (``file:sha256:<hash>``).
The same result shares one file.

The files live in the folder of the columnar copies of the workspace (``.cdr-store/scoring-results``), so they go
wherever the copies go: the snapshot of a backup or an export takes the files its Saved Scorings refer to
(cdr_store.snapshot_copies), a restore or an import puts them in place with the copies (cdr_store.replace_copies), and
a duplicated workspace gets them too. A result kept in ``result_json`` itself (before this change, or brought by a
package of an earlier version) is read as before and moved into its file in the background (``move_results``).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from compression import zstd

from src.modules.core import workspace_store
from src.modules.cdr import cdr_store

LOGGER = logging.getLogger(__name__)

MARKER = 'file:sha256:'
FOLDER = 'scoring-results'
SUFFIX = '.json.zst'
LEVEL = 3
# A file no Saved Scoring refers to is removed after this long (one being written meanwhile is not referred to yet).
KEEP_UNREFERENCED_SECONDS = 3600
# The table and column of the results (saved_scorings.SAVED_SCORINGS_TABLE, which imports this module).
TABLE = 'saved_scorings'


class ResultFileMissing(LookupError):
    """The file a Saved Scoring refers to is not there (a restore without the copies of the CDRs): it is calculated
    again."""


def is_reference(raw: Any) -> bool:
    return isinstance(raw, str) and raw.startswith(MARKER)


def folder(database_path: Any) -> Path:
    return cdr_store.store_root(database_path) / FOLDER


def relative_path(digest: str) -> str:
    """Where the file of a result is, within the folder of the copies."""
    return f'{FOLDER}/{digest[:2]}/{digest}{SUFFIX}'


def file_of(database_path: Any, reference: str) -> Path:
    return cdr_store.store_root(database_path) / relative_path(reference[len(MARKER):])


def store_text(database_path: Any, text: str) -> str:
    """Keep the JSON of a result in its file (once: the same result is the same file); its reference."""
    data = text.encode('utf-8')
    digest = hashlib.sha256(data).hexdigest()
    target = cdr_store.store_root(database_path) / relative_path(digest)
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.writing-', delete=False) as handle:
            handle.write(zstd.compress(data, LEVEL))
        os.replace(handle.name, target)
    return MARKER + digest


def store(database_path: Any, value: Any) -> Any:
    """What ``result_json`` keeps for a result: the reference of its file (``value`` is its JSON, or the result itself);
    an empty value or a reference stays as it is."""
    if value is None or value == '' or is_reference(value):
        return value
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return store_text(database_path, text)


def load_text(database_path: Any, raw: Any) -> str | None:
    """The JSON of a result as ``result_json`` keeps it (its reference, or the JSON itself)."""
    if not raw:
        return None
    if not is_reference(raw):
        return str(raw)
    if database_path is None:
        raise ValueError('The database of a Saved Scoring is needed to read its result.')
    try:
        return zstd.decompress(file_of(database_path, raw).read_bytes()).decode('utf-8')
    except FileNotFoundError as exc:
        raise ResultFileMissing(f'The result file {raw[len(MARKER):]} is missing.') from exc


def load(database_path: Any, raw: Any, default: Any = None) -> Any:
    """A result as ``result_json`` keeps it, decoded (``default`` when there is none, or it cannot be read)."""
    try:
        text = load_text(database_path, raw)
        return default if text is None else json.loads(text)
    except (ResultFileMissing, ValueError, OSError, zstd.ZstdError):
        LOGGER.warning('The result of a Saved Scoring could not be read.', exc_info=True)
        return default


def referenced(connection: sqlite3.Connection) -> set[str]:
    """The files the Saved Scorings of a database refer to, as their paths within the folder of the copies."""
    try:
        # (octet_length reads only the size of a value: the results still kept whole are not read.)
        rows = connection.execute(f'SELECT result_json FROM {TABLE} WHERE octet_length(result_json) < 128 '
                                  f"AND result_json LIKE '{MARKER}%'").fetchall()
    except sqlite3.Error:
        return set()
    return {relative_path(str(row[0])[len(MARKER):]) for row in rows}


def collect(database_path: Any) -> int:
    """Remove the files no Saved Scoring of the workspace refers to any longer (written over an hour ago); how many."""
    root = folder(database_path)
    if not root.is_dir():
        return 0
    removed = 0
    with cdr_store.copies_lock(cdr_store.store_root(database_path)):
        with closing(workspace_store.connect(f'file:{Path(str(database_path)).resolve()}?mode=ro', uri=True, timeout=30)) as connection:
            kept = referenced(connection)
        store_root = cdr_store.store_root(database_path)
        cutoff = time.time() - KEEP_UNREFERENCED_SECONDS
        for path in root.glob(f'*/*{SUFFIX}'):
            if path.relative_to(store_root).as_posix() in kept:
                continue
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
    return removed


def move_results(database_path: Any, limit: int | None = None, should_stop: Any = None) -> int:
    """Move the results still kept whole in ``result_json`` into their files, one Saved Scoring at a time (each a short
    write of its row); how many. One changed meanwhile (calculated again) is left as it is now."""
    database = Path(str(database_path)).resolve()
    moved = 0
    with closing(workspace_store.connect(f'file:{database}?mode=ro', uri=True, timeout=30)) as reader:
        try:
            ids = [int(row[0]) for row in reader.execute(
                f'SELECT id FROM {TABLE} WHERE octet_length(result_json) > 0 AND NOT '
                f"(octet_length(result_json) < 128 AND result_json LIKE '{MARKER}%') ORDER BY id").fetchall()]
        except sqlite3.Error:
            return 0
    for filter_id in ids[:limit] if limit else ids:
        if should_stop is not None and should_stop():
            break
        with closing(workspace_store.connect(f'file:{database}?mode=ro', uri=True, timeout=30)) as reader:
            row = reader.execute(f'SELECT result_json, updated_at FROM {TABLE} WHERE id = ?', (filter_id,)).fetchone()
        if row is None or not row[0] or is_reference(row[0]):
            continue
        reference = store_text(database, str(row[0]))
        with closing(workspace_store.connect(database, timeout=30)) as writer, writer:
            writer.execute('PRAGMA busy_timeout = 30000')
            changed = writer.execute(
                f'UPDATE {TABLE} SET result_json = ? WHERE id = ? AND updated_at IS ? AND octet_length(result_json) = ?',
                (reference, filter_id, row[1], len(str(row[0]).encode('utf-8')))).rowcount
        moved += int(changed)
    return moved
