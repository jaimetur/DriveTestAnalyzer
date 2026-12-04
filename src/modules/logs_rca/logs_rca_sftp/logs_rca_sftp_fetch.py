"""Reference SFTP download for the Logs RCA runner (to be replaced by the team's download script).

  python logs_rca_sftp_fetch.py --job sftp_job.json

The job file (written by the runner before each cycle):
  {
    "host": "sftp.example.net", "port": 22, "username": "rca",
    "password_env": "LOGS_RCA_SFTP_PASSWORD",        the password is in this environment variable, never in the file
    "key_file": "",                                   optional private key instead of the password
    "jobs": [
      {"kind": "logs", "remote_dir": "/campaign/logs", "pattern": "*.sqc", "local_dir": "D:/LogsRCA/data/LOGFILES"},
      {"kind": "cdr",  "remote_dir": "/campaign/cdr",  "pattern": "*.csv", "local_dir": "D:/LogsRCA/data/CDR"}
    ],
    "delete_after_download": false,
    "state_file": "D:/LogsRCA/data/work/sftp_downloaded.json"
  }

What it does: downloads, one by one, the files of each remote folder matching the pattern that were not downloaded
yet (or changed: other size or time), to <name>.part first and renamed once complete and of the right size, so the
runner never reads half a file. Exit code 0 when every file was downloaded, 1 job problem, 2 connection problem,
3 some files failed (the others are kept).
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import stat
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description='Download new files from SFTP (Logs RCA reference download).')
    parser.add_argument('--job', required=True)
    args = parser.parse_args()
    try:
        job = json.loads(Path(args.job).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        print(f'Job file not readable: {exc}')
        return 1
    try:
        import paramiko
    except ImportError:
        print('paramiko is not installed (pip install paramiko).')
        return 1
    state_file = Path(job.get('state_file') or 'sftp_downloaded.json')
    state = json.loads(state_file.read_text(encoding='utf-8')) if state_file.is_file() else {}
    try:
        transport = paramiko.Transport((job['host'], int(job.get('port') or 22)))
        key = None
        if job.get('key_file'):
            key = paramiko.RSAKey.from_private_key_file(job['key_file'])
        transport.connect(username=job['username'], password=os.environ.get(job.get('password_env') or '', '') or None, pkey=key)
        sftp = paramiko.SFTPClient.from_transport(transport)
    except Exception as exc:  # noqa: BLE001
        print(f'Could not connect to {job.get("host")}: {exc}')
        return 2
    failed = downloaded = 0
    try:
        for item in job.get('jobs', []):
            local = Path(item['local_dir'])
            local.mkdir(parents=True, exist_ok=True)
            for entry in sftp.listdir_attr(item['remote_dir']):
                if stat.S_ISDIR(entry.st_mode or 0) or not fnmatch.fnmatch(entry.filename, item.get('pattern') or '*'):
                    continue
                remote = f"{item['remote_dir'].rstrip('/')}/{entry.filename}"
                mark = f'{entry.st_size}|{entry.st_mtime}'
                target = local / entry.filename
                if state.get(remote) == mark and target.is_file():
                    continue
                part = target.with_name(target.name + '.part')
                try:
                    sftp.get(remote, str(part))
                    if part.stat().st_size != entry.st_size:
                        raise OSError(f'size {part.stat().st_size} instead of {entry.st_size}')
                    os.replace(part, target)
                    if entry.st_mtime:
                        os.utime(target, (entry.st_mtime, entry.st_mtime))
                    state[remote] = mark
                    downloaded += 1
                    print(f'Downloaded {remote} ({entry.st_size} bytes)')
                    if job.get('delete_after_download'):
                        sftp.remove(remote)
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    part.unlink(missing_ok=True)
                    print(f'FAILED {remote}: {exc}')
                state_file.parent.mkdir(parents=True, exist_ok=True)
                state_file.write_text(json.dumps(state, indent=1), encoding='utf-8')
    finally:
        sftp.close()
        transport.close()
    print(f'{downloaded} files downloaded, {failed} failed.')
    return 3 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
