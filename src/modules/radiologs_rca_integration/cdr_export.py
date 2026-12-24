"""The CDRs the pipeline of this server reads, exported from the CDR datasets of the tool (Workspace Config → RadioLogs RCA, In this
server): nobody puts CDR files in by hand.

From each workspace that imports the RadioLogs RCA runs (Workspace Config → RadioLogs RCA), of its chosen campaigns, the failed
calls of its Voice CDRs (Call_Status Failed or Dropped) and the failed sessions of its Data CDRs (Test_Result Failed or
Cutoff), with their original column names. Only the CDRs the tool combines are read (a Final replaces the Daily and
Weekly CDRs of its days); a JOIN_ID is kept once, from its Final CDR before its Weekly and Daily ones. The rows go to
two files of the CDR folder of the pipeline, ``DT-Analyzer Voice CDR.csv`` and ``DT-Analyzer Data CDR.csv`` (the word
Data tells the pipeline they are data sessions), written again only when their rows change.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

VOICE_FILE = 'DT-Analyzer Voice CDR.csv'
DATA_FILE = 'DT-Analyzer Data CDR.csv'
# Changed when the same CDRs are written in another way, so they are written again.
EXPORT_VERSION = 2
STAGE_RANK = {'final': 0, 'weekly': 1, 'daily': 2}
VOICE = {
    'status': 'Call_Status', 'failed': {'failed', 'dropped'},
    'required': ('Call_Status', 'JOIN_ID', 'Session_Type', 'Operator', 'Campaign', 'File_Name_A', 'File_Name_B',
                 'Call_Start_Time', 'Call_End_Time', 'IMSI_A', 'IMSI_B', 'Failure_Phase', 'Failure_Category',
                 'Failure_Subcategory'),
    'optional': ('Vendor_B_Area', 'Call_Start_Latitude_A', 'Call_Start_Longitude_A', 'Call_End_Latitude_A',
                 'Call_End_Longitude_A', 'Call_Start_Latitude_B', 'Call_Start_Longitude_B', 'Call_End_Latitude_B',
                 'Call_End_Longitude_B'),
}
DATA = {
    'status': 'Test_Result', 'failed': {'failed', 'cutoff'},
    'required': ('Test_Result', 'JOIN_ID', 'Type_of_Test', 'Test_Name', 'IMSI', 'Test_Start_Time', 'Test_Duration',
                 'File_Name'),
    'optional': ('Test_End_Time', 'Operator', 'Campaign', 'Vendor_B_Area', 'Test_Start_Latitude', 'Test_Start_Longitude'),
}


def _rows(task_repository: Any, dataset_id: int, kind: str, spec: dict[str, Any], campaigns: set[str]) -> pd.DataFrame | None:
    """The failed rows of a CDR with the columns of the pipeline (their original names), or None when it lacks one."""
    from src.modules.cdr import cdr_store
    from src.modules.cdr.column_names import resolve_column_name

    root = cdr_store.store_root(task_repository.db_path)
    manifest = cdr_store.read_manifest(cdr_store.manifest_file(root, kind, dataset_id)) or {}
    columns = [str(item[0]) for item in manifest.get('columns') or []]
    in_copy = bool(columns)
    if not in_copy:
        columns = list(task_repository.list_dataset_row_columns(dataset_id))
    wanted: dict[str, str] = {}
    for name in spec['required']:
        physical = resolve_column_name(columns, name)
        if not physical:
            return None
        wanted[name] = physical
    for name in spec['optional']:
        physical = resolve_column_name(columns, name)
        if physical:
            wanted[name] = physical
    physical = list(dict.fromkeys(wanted.values()))
    frame = (cdr_store.read_cdr(task_repository.db_path, kind, dataset_id, physical) if in_copy
             else task_repository.load_dataset_rows(dataset_id, physical, {}))
    frame = frame.rename(columns={value: key for key, value in wanted.items()})[list(wanted)]
    frame = frame[frame[spec['status']].astype(str).str.strip().str.casefold().isin(spec['failed'])]
    if campaigns and 'Campaign' in frame.columns:
        frame = frame[frame['Campaign'].astype(str).str.casefold().isin(campaigns)]
    return _whole_imsis(_uniform_times(frame))


TIME_COLUMNS = ('Call_Start_Time', 'Call_End_Time', 'Test_Start_Time', 'Test_End_Time')


def _uniform_times(frame: pd.DataFrame) -> pd.DataFrame:
    """The times in one format (``YYYY-MM-DD HH:MM:SS.mmm``): the pipeline parses each column with the format of its
    first value, so a time without milliseconds after one with them stopped the whole day."""
    frame = frame.copy()
    for name in TIME_COLUMNS:
        if name in frame.columns:
            values = pd.to_datetime(frame[name].astype('string').str.strip(), format='mixed', errors='coerce')
            frame[name] = values.dt.strftime('%Y-%m-%d %H:%M:%S.%f').str[:-3].fillna('')
    return frame


def _whole_imsis(frame: pd.DataFrame) -> pd.DataFrame:
    """The IMSIs as whole numbers: a CDR keeping them as decimals wrote 234…0.0, which no logfile has, so its sessions
    were left without their log (ticket #308)."""
    for name in ('IMSI', 'IMSI_A', 'IMSI_B'):
        if name in frame.columns:
            values = frame[name]
            if pd.api.types.is_float_dtype(values):
                values = values.astype('Int64')
            frame[name] = values.astype('string').str.strip().str.replace(r'\.0+$', '', regex=True).fillna('')
    return frame


def signature(task_repository: Any, campaigns: Iterable[str] = ()) -> str:
    """What the failed calls depend on: the combined Voice and Data CDRs, their copies and the chosen campaigns."""
    from src.modules.cdr import cdr_store
    from src.modules.cdr.cdr_stage import combined_dataset_ids

    root = cdr_store.store_root(task_repository.db_path)
    combined = combined_dataset_ids(task_repository)
    parts: list[Any] = [EXPORT_VERSION, sorted({str(item).casefold() for item in campaigns if str(item).strip()})]
    for row in task_repository.list_datasets():
        kind = str(row['dataset_kind'] or '').casefold()
        if kind not in ('voice', 'data') or row['status'] != 'ready' or int(row['id']) not in combined:
            continue
        try:
            copy = cdr_store.manifest_file(root, kind, int(row['id'])).stat()
            stamp = [copy.st_mtime_ns, copy.st_size]
        except OSError:
            stamp = []
        parts.append([int(row['id']), kind, str(row['cdr_stage'] or ''), str(row['processed_at'] or ''), stamp])
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def export_when_changed(cdr_dir: Path, work_dir: Path, task_repository: Any, campaigns: Iterable[str]) -> dict[str, int]:
    """``export`` for one workspace, only when its CDRs or campaigns changed since the last one: every CDR was read
    again at each check to write the same files."""
    campaigns = list(campaigns)
    record = Path(work_dir) / 'cdr_export.json'
    current = signature(task_repository, campaigns)
    try:
        last = json.loads(record.read_text(encoding='utf-8'))
        counts = {kind: int(last['counts'][kind]) for kind in ('voice', 'data')}
        files = {'voice': cdr_dir / VOICE_FILE, 'data': cdr_dir / DATA_FILE}
        if last['signature'] == current and all(files[kind].is_file() == bool(count) for kind, count in counts.items()):
            return counts
    except (OSError, ValueError, KeyError, TypeError):
        pass
    counts = export(cdr_dir, [(task_repository, campaigns)])
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({'signature': current, 'counts': counts}), encoding='utf-8')
    return counts


def failed_calls(task_repository: Any, campaigns: Iterable[str] = ()) -> dict[str, pd.DataFrame]:
    """The failed calls (voice) and sessions (data) of the combined CDRs of a workspace."""
    from src.modules.cdr.cdr_stage import combined_dataset_ids, dataset_cdr_stage

    wanted = {str(item).casefold() for item in campaigns if str(item).strip()}
    out: dict[str, list[pd.DataFrame]] = {'voice': [], 'data': []}
    combined = combined_dataset_ids(task_repository)
    for row in task_repository.list_datasets():
        kind = str(row['dataset_kind'] or '').casefold()
        if kind not in out or row['status'] != 'ready' or int(row['id']) not in combined:
            continue
        frame = _rows(task_repository, int(row['id']), kind, VOICE if kind == 'voice' else DATA, wanted)
        if frame is None or frame.empty:
            continue
        stage = dataset_cdr_stage(kind, row['cdr_stage'], row['file_name']) or 'final'
        out[kind].append(frame.assign(__stage=STAGE_RANK.get(str(stage).casefold(), 0)))
    return {kind: _dedupe(frames) for kind, frames in out.items()}


def _dedupe(frames: list[pd.DataFrame]) -> pd.DataFrame:
    if not frames:
        return pd.DataFrame()
    frame = pd.concat(frames, ignore_index=True, sort=False)
    frame = frame.sort_values('__stage', kind='stable').drop_duplicates('JOIN_ID', keep='first')
    return frame.drop(columns='__stage')


def export(cdr_dir: Path, workspaces: Iterable[tuple[Any, Iterable[str]]]) -> dict[str, int]:
    """Write the failed calls and sessions of these workspaces (repository, campaigns) to the CDR folder of the pipeline.
    A file is written again only when its rows change, so the pipeline processes again only the days that changed."""
    found: dict[str, list[pd.DataFrame]] = {'voice': [], 'data': []}
    for task_repository, campaigns in workspaces:
        for kind, frame in failed_calls(task_repository, campaigns).items():
            if not frame.empty:
                found[kind].append(frame.assign(__stage=0))
    cdr_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    for kind, name in (('voice', VOICE_FILE), ('data', DATA_FILE)):
        frame = _dedupe(found[kind])
        target = cdr_dir / name
        counts[kind] = len(frame)
        if frame.empty:
            target.unlink(missing_ok=True)
            continue
        text = frame.to_csv(index=False)
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == hashlib.sha256(text.encode()).hexdigest():
            continue
        tmp = target.with_name(target.name + '.tmp')
        tmp.write_text(text, encoding='utf-8')
        tmp.replace(target)
    return counts
