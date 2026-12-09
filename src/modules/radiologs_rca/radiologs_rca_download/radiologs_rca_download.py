"""Download of the drive test logs for the RadioLogs RCA runner, by FTP or SFTP.

Based on sftp_download_simplev2.py of the team: the server holds one folder per day under a base folder
(/CDR/2026-09-01/...), every file below the folder of a day is downloaded, and FTP is tried first with SFTP when FTP
fails. The runner calls it with a job file:

  python radiologs_rca_download.py --job download_job.json

  {
    "protocol": "ftp_then_sftp",            ftp_then_sftp, sftp or ftp
    "host": "logs.example.net", "ftp_port": 21, "sftp_port": 22, "username": "rca",
    "password_env": "RADIOLOGS_RCA_DOWNLOAD_PASSWORD",   the password is in this environment variable, never in the file
    "key_file": "",                          optional private key for SFTP
    "remote_base": "/CDR",                   the folder holding the day folders
    "days": ["2026-11-18", "2026-11-19"],    the day folders to download
    "wanted": {"2026-11-19": ["2026-11-19-09-01-14-0000-0006-0595-9511-A.mf"]},   optional, per day: the log files of
                                             its failed calls; only the .sqc logfiles holding them are downloaded
    "local_dir": "D:/RadioLogsRCA/data/LOGFILES", each day goes to <local_dir>/<day>/ (sub folders kept)
    "cdr": {"remote_dir": "", "pattern": "*.csv", "local_dir": "..."},   optional: CDR files of a folder
    "result_file": "D:/RadioLogsRCA/data/work/download_result.json",
    "timeout_s": 60
  }

Each file is written as <name>.part and renamed once complete and of the expected size, so the runner never reads half a
file; a file already downloaded with the same size is skipped. When FTP fails for a day, what it fetched of that day is
removed and the day is downloaded by SFTP. The result file says, for each day, the protocol used, the files and bytes
downloaded, or that its folder does not exist on the server (the runner tries again later).

Exit code: 0 every day downloaded or missing on the server, 1 job problem, 2 no connection, 3 some days failed.
"""
from __future__ import annotations

import argparse
import fnmatch
import ftplib
import json
import os
import posixpath
import re
import socket
import stat
import sys
import time
from pathlib import Path
from typing import Any, Callable


class MissingFolder(Exception):
    """The folder of the day does not exist on the server."""


def log(text: str) -> None:
    print(text, flush=True)


# --- writing a file safely ---------------------------------------------------------------------------------------------

def _fetch_to(target: Path, size: int | None, mtime: float | None, fetch: Callable[[Path], None]) -> bool:
    """Download through <name>.part; False when the file was already there with the same size."""
    if target.is_file() and size is not None and target.stat().st_size == size:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + '.part')
    try:
        fetch(part)
        if size is not None and part.stat().st_size != size:
            raise OSError(f'{target.name}: {part.stat().st_size} bytes instead of {size}')
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    if mtime:
        os.utime(target, (mtime, mtime))
    return True


# --- FTP -------------------------------------------------------------------------------------------------------------

def _ftp_connect(job: dict[str, Any], password: str) -> ftplib.FTP:
    ftp = ftplib.FTP()
    ftp.connect(job['host'], int(job.get('ftp_port') or 21), timeout=float(job.get('timeout_s') or 60))
    ftp.login(job['username'], password)
    ftp.set_pasv(True)
    return ftp


def _ftp_entries(ftp: ftplib.FTP, folder: str) -> list[tuple[str, bool, int | None, float | None]]:
    """(name, is folder, size, time) of a folder: MLSD when the server has it, else NLST and a CWD test."""
    try:
        entries = []
        for name, facts in ftp.mlsd(folder, facts=['type', 'size', 'modify']):
            if name in ('.', '..') or facts.get('type') in ('cdir', 'pdir'):
                continue
            modify = facts.get('modify')
            mtime = time.mktime(time.strptime(modify[:14], '%Y%m%d%H%M%S')) - time.timezone if modify else None
            entries.append((name, facts.get('type') == 'dir', int(facts['size']) if facts.get('size') else None, mtime))
        return entries
    except ftplib.error_perm:
        pass
    entries = []
    for raw in ftp.nlst(folder):
        name = posixpath.basename(raw.rstrip('/'))
        if name in ('', '.', '..'):
            continue
        path = posixpath.join(folder, name)
        try:
            ftp.cwd(path)
            entries.append((name, True, None, None))
        except ftplib.error_perm:
            try:
                size = ftp.size(path)
            except ftplib.error_perm:
                size = None
            entries.append((name, False, size, None))
    return entries


def _ftp_day(ftp: ftplib.FTP, remote: str, local: Path, files: list[Path], wanted: set[str] | None = None) -> int:
    try:
        ftp.cwd(remote)
    except ftplib.error_perm:
        raise MissingFolder(remote)
    total = 0
    entries = _ftp_entries(ftp, remote)
    chosen = pick([name for name, is_dir, _s, _m in entries if not is_dir], wanted)
    for name, is_dir, size, mtime in entries:
        path = posixpath.join(remote, name)
        if is_dir:
            total += _ftp_day(ftp, path, local / name, files, wanted)
            continue
        if name not in chosen:
            continue
        target = local / name
        files.append(target)
        if _fetch_to(target, size, mtime, lambda part: _ftp_retr(ftp, path, part)):
            total += target.stat().st_size
            log(f'  [FTP] {path}')
    return total


def _ftp_retr(ftp: ftplib.FTP, path: str, part: Path) -> None:
    ftp.voidcmd('TYPE I')
    with part.open('wb') as handle:
        ftp.retrbinary(f'RETR {path}', handle.write)


# --- SFTP ------------------------------------------------------------------------------------------------------------

def _sftp_connect(job: dict[str, Any], password: str) -> tuple[Any, Any]:
    import paramiko

    transport = paramiko.Transport((job['host'], int(job.get('sftp_port') or 22)))
    transport.banner_timeout = float(job.get('timeout_s') or 60)
    key = None
    if job.get('key_file'):
        key = paramiko.PKey.from_path(job['key_file']) if hasattr(paramiko.PKey, 'from_path') else \
            paramiko.RSAKey.from_private_key_file(job['key_file'])
    transport.connect(username=job['username'], password=password or None, pkey=key)
    return transport, paramiko.SFTPClient.from_transport(transport)


def _sftp_day(sftp: Any, remote: str, local: Path, files: list[Path], wanted: set[str] | None = None) -> int:
    try:
        entries = sftp.listdir_attr(remote)
    except FileNotFoundError:
        raise MissingFolder(remote)
    total = 0
    chosen = pick([entry.filename for entry in entries if not stat.S_ISDIR(entry.st_mode or 0)], wanted)
    for entry in entries:
        path = posixpath.join(remote, entry.filename)
        if stat.S_ISDIR(entry.st_mode or 0):
            total += _sftp_day(sftp, path, local / entry.filename, files, wanted)
            continue
        if entry.filename not in chosen:
            continue
        target = local / entry.filename
        files.append(target)
        if _fetch_to(target, entry.st_size, entry.st_mtime, lambda part: sftp.get(path, str(part))):
            total += target.stat().st_size
            log(f'  [SFTP] {path}')
    return total


# --- the logfiles of the failed calls ---------------------------------------------------------------------------------

# BM06-2026-11-19-09-01-04-0000-0006-0000-0000.sqc: the archive of a measurement box from its start time; the log file of
# a call in it, 2026-11-19-09-01-14-0000-0006-0595-9511-A.mf, carries the same box (0000-0006) and its own start time.
SQC_NAME = re.compile(r'(\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2})-(\d{4}-\d{4})-\d{4}-\d{4}\.sqc$', re.IGNORECASE)
MF_NAME = re.compile(r'(\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2})-(\d{4}-\d{4})-')


def pick(names: list[str], wanted: set[str] | None) -> set[str]:
    """The files of a folder to download: every file without ``wanted``; else only the .sqc holding those log files
    (of the same box, the last one started at or before each log file), every .sqc whose name cannot be read, and
    every file when none of the wanted names can be read."""
    if not wanted:
        return set(names)
    calls: dict[str, list[str]] = {}
    for name in wanted:
        match = MF_NAME.search(name)
        if match:
            calls.setdefault(match[2], []).append(match[1])
    if not calls:
        return set(names)
    keep: set[str] = set()
    archives: dict[str, list[tuple[str, str]]] = {}
    for name in names:
        if not name.lower().endswith('.sqc'):
            continue
        match = SQC_NAME.search(name)
        if match:
            archives.setdefault(match[2], []).append((match[1], name))
        else:
            keep.add(name)
    for box, starts in calls.items():
        found = sorted(archives.get(box, []))
        for start in starts:
            before = [name for began, name in found if began <= start]
            if before:
                keep.add(before[-1])
            elif found:
                keep.add(found[0][1])
    return keep


# --- days ------------------------------------------------------------------------------------------------------------

DAY_FOLDER = re.compile(r'\d{4}-\d{2}-\d{2}')


def safe_name(name: str) -> str:
    """A campaign folder name usable on Windows, Linux and macOS."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .') or 'logs'


def _entries(kind: str, conn: Any, path: str) -> list[tuple[str, bool]]:
    if kind == 'ftp':
        return [(name, is_dir) for name, is_dir, _size, _mtime in _ftp_entries(conn, path)]
    return [(entry.filename, stat.S_ISDIR(entry.st_mode or 0)) for entry in conn[1].listdir_attr(path)]


def discover(kind: str, conn: Any, base: str) -> dict[str, list[tuple[str, str]]]:
    """Where each day of logs is on the server: {day: [(campaign, folder of the day)]}.

    The server keeps a folder per campaign (``/2026 Q4``, ``/2026 London Flex``...) and, in it, a folder of logs with a
    folder per day whatever its name (``Logs``, ``Log Files``, ``Log Files Q3 26``), or the day folders directly. When
    the base folder itself holds day folders, it is the folder of logs of one campaign.
    """
    days: dict[str, list[tuple[str, str]]] = {}

    def add(campaign: str, folder: str, names: list[str]) -> None:
        for name in names:
            days.setdefault(name, []).append((campaign, posixpath.join(folder, name)))

    top = _entries(kind, conn, base)
    dated = [name for name, is_dir in top if is_dir and DAY_FOLDER.fullmatch(name)]
    if dated:
        parent = posixpath.basename(posixpath.dirname(base.rstrip('/'))) or posixpath.basename(base.rstrip('/')) or 'logs'
        add(parent, base, dated)
        return days
    for campaign, is_dir in top:
        if not is_dir:
            continue
        folder = posixpath.join(base, campaign)
        try:
            children = _entries(kind, conn, folder)
        except Exception:  # noqa: BLE001 - a folder the user cannot read
            continue
        add(campaign, folder, [name for name, child_dir in children if child_dir and DAY_FOLDER.fullmatch(name)])
        for child, child_dir in children:
            if not child_dir or DAY_FOLDER.fullmatch(child):
                continue
            try:
                grand = _entries(kind, conn, posixpath.join(folder, child))
            except Exception:  # noqa: BLE001
                continue
            add(campaign, posixpath.join(folder, child),
                [name for name, grand_dir in grand if grand_dir and DAY_FOLDER.fullmatch(name)])
    return days


def absolute(kind: str, conn: Any, path: str) -> str:
    """A remote folder as an absolute path: a relative one (CDR) is read from the folder the user starts in."""
    if path.startswith('/'):
        return path
    home = conn.pwd() if kind == 'ftp' else conn[1].normalize('.')
    return home if path in ('', '.') else posixpath.normpath(posixpath.join(home, path))


def _remove(files: list[Path], root: Path) -> None:
    """What a failed attempt left half written (files kept from an earlier complete download stay)."""
    for path in files:
        path.with_name(path.name + '.part').unlink(missing_ok=True)
    if root.is_dir():
        for folder in sorted((p for p in root.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            try:
                folder.rmdir()
            except OSError:
                pass


def download(job: dict[str, Any], password: str) -> dict[str, Any]:
    protocol = job.get('protocol') or 'ftp_then_sftp'
    order = {'ftp_then_sftp': ['ftp', 'sftp'], 'sftp': ['sftp'], 'ftp': ['ftp']}.get(protocol)
    if not order:
        raise ValueError(f'Unknown protocol {protocol!r} (ftp_then_sftp, sftp or ftp).')
    local_dir = Path(job['local_dir'])
    results: dict[str, Any] = {}
    connections: dict[str, Any] = {}
    homes: dict[str, str] = {}
    errors: dict[str, str] = {}

    def connection(kind: str) -> Any:
        if kind not in connections and kind not in errors:
            try:
                connections[kind] = _ftp_connect(job, password) if kind == 'ftp' else _sftp_connect(job, password)
                homes[kind] = absolute(kind, connections[kind], '.')
            except Exception as exc:  # noqa: BLE001 - the next protocol is tried
                errors[kind] = f'{type(exc).__name__}: {exc}'
                log(f'{kind.upper()} connection to {job["host"]} failed: {errors[kind]}')
        return connections.get(kind)

    base = job.get('remote_base') or '/'
    indexes: dict[str, dict[str, list[tuple[str, str]]]] = {}
    try:
        for day in job.get('days', []):
            result: dict[str, Any] = {'status': 'failed', 'error': 'no connection'}
            for kind in order:
                conn = connection(kind)
                if conn is None:
                    continue
                files: list[Path] = []
                started = time.monotonic()
                try:
                    if kind not in indexes:
                        root = base if base.startswith('/') else posixpath.normpath(posixpath.join(homes[kind], base))
                        indexes[kind] = discover(kind, conn, root)
                        log(f'{kind.upper()}: {len({c for places in indexes[kind].values() for c, _ in places})} campaigns, '
                            f'{len(indexes[kind])} days of logs found under {root}')
                    places = indexes[kind].get(day) or []
                    if not places:
                        result = {'status': 'missing', 'remote': f'{base} (no campaign has a folder {day})'}
                        log(f'{day}: no campaign of the server has a folder for this day')
                        break
                    downloaded = 0
                    wanted = set((job.get('wanted') or {}).get(day) or ()) or None
                    for campaign, remote in places:
                        target = local_dir / safe_name(campaign) / day
                        downloaded += (_ftp_day(conn, remote, target, files, wanted) if kind == 'ftp'
                                       else _sftp_day(conn[1], remote, target, files, wanted))
                    result = {'status': 'downloaded', 'protocol': kind.upper(), 'remote': ', '.join(remote for _c, remote in places),
                              'campaigns': [campaign for campaign, _r in places], 'files': len(files), 'bytes': downloaded,
                              'selected': bool(wanted),
                              'seconds': round(time.monotonic() - started, 1)}
                    log(f'{day}: {len(files)} files' + (' (those of its failed calls)' if wanted else '')
                        + f' ({downloaded / 1e6:.1f} MB new) by {kind.upper()} from '
                        + ', '.join(campaign for campaign, _r in places))
                    break
                except Exception as exc:  # noqa: BLE001 - the day is tried with the next protocol
                    for path in files:
                        path.with_name(path.name + '.part').unlink(missing_ok=True)
                    result = {'status': 'failed', 'error': f'{kind.upper()}: {exc}'}
                    log(f'{day}: {kind.upper()} failed ({exc})' + ('; trying SFTP' if kind == 'ftp' and 'sftp' in order else ''))
                    if kind == 'ftp':
                        try:
                            connections.pop('ftp').close()
                        except Exception:  # noqa: BLE001
                            pass
                        errors['ftp'] = str(exc)
            results[day] = result
        cdr = job.get('cdr') or {}
        if cdr.get('remote_dir'):
            results['_cdr'] = _download_folder(cdr, order, connection, homes)
    finally:
        for kind, conn in connections.items():
            try:
                if kind == 'ftp':
                    conn.quit()
                else:
                    conn[1].close()
                    conn[0].close()
            except Exception:  # noqa: BLE001
                pass
    if not connections and errors:
        results['_connection'] = errors
    return results


def _download_folder(cdr: dict[str, Any], order: list[str], connection: Callable[[str], Any],
                     homes: dict[str, str]) -> dict[str, Any]:
    """The CDR files of a folder (no sub folders) that match the pattern."""
    local = Path(cdr['local_dir'])
    pattern = cdr.get('pattern') or '*.csv'
    for kind in order:
        conn = connection(kind)
        if conn is None:
            continue
        count = 0
        try:
            folder = cdr['remote_dir'] if cdr['remote_dir'].startswith('/') else \
                posixpath.normpath(posixpath.join(homes.get(kind, '/'), cdr['remote_dir']))
            if kind == 'ftp':
                for name, is_dir, size, mtime in _ftp_entries(conn, folder):
                    if not is_dir and fnmatch.fnmatch(name, pattern):
                        path = posixpath.join(folder, name)
                        count += _fetch_to(local / name, size, mtime, lambda part, p=path: _ftp_retr(conn, p, part))
            else:
                for entry in conn[1].listdir_attr(folder):
                    if not stat.S_ISDIR(entry.st_mode or 0) and fnmatch.fnmatch(entry.filename, pattern):
                        path = posixpath.join(folder, entry.filename)
                        count += _fetch_to(local / entry.filename, entry.st_size, entry.st_mtime,
                                           lambda part, p=path: conn[1].get(p, str(part)))
            log(f'CDR: {count} new files by {kind.upper()}')
            return {'status': 'downloaded', 'protocol': kind.upper(), 'files': count}
        except Exception as exc:  # noqa: BLE001
            log(f'CDR: {kind.upper()} failed ({exc})')
    return {'status': 'failed'}


def main() -> int:
    parser = argparse.ArgumentParser(description='Download the day folders of the drive test logs by FTP or SFTP.')
    parser.add_argument('--job', required=True, help='job file written by the RadioLogs RCA runner')
    args = parser.parse_args()
    try:
        job = json.loads(Path(args.job).read_text(encoding='utf-8'))
        for key in ('host', 'username', 'local_dir'):
            if not job.get(key):
                raise ValueError(f'"{key}" is empty')
    except (OSError, ValueError) as exc:
        log(f'Job file not usable: {exc}')
        return 1
    socket.setdefaulttimeout(float(job.get('timeout_s') or 60))
    try:
        results = download(job, os.environ.get(job.get('password_env') or '', ''))
    except ValueError as exc:
        log(str(exc))
        return 1
    if job.get('result_file'):
        Path(job['result_file']).write_text(json.dumps(results, indent=2), encoding='utf-8')
    if '_connection' in results:
        return 2
    return 3 if any(isinstance(item, dict) and item.get('status') == 'failed' for item in results.values()) else 0


if __name__ == '__main__':
    sys.exit(main())
