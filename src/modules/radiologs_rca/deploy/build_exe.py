"""Builds the RadioLogs RCA executable for the system it runs on (Windows, Linux or macOS) with PyInstaller.

  python deploy/build_exe.py

Run it with the same Python as DT-Analyzer (3.15) on each system, or let .github/workflows/build_radiologs_rca.yml build the
three. It installs the packages of radiologs_rca/requirements.txt and radiologs_rca_runner/requirements.txt, finds every module
the scripts of radiologs_rca/, radiologs_rca_runner/ and radiologs_rca_download/ import (so the executable can run them although they
stay outside it: changing them needs no new build) and writes, in the package folder:
  Windows: RadioLogsRCA.exe (window) and RadioLogsRCA_cli.exe (command line, scheduled task)
  Linux and macOS: RadioLogsRCA (window with no arguments, command line with 'run ...')
"""
from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Common modules of the Python standard library, always inside the executable so a script can start using one without a
# new build (only a package from outside the standard library needs one).
STDLIB = {'argparse', 'ast', 'base64', 'bisect', 'bz2', 'calendar', 'collections', 'concurrent.futures', 'configparser',
          'contextlib', 'copy', 'csv', 'ctypes', 'ctypes.wintypes', 'dataclasses', 'datetime', 'decimal', 'difflib',
          'email', 'enum', 'fcntl', 'fnmatch', 'fractions', 'ftplib', 'functools', 'glob', 'gzip', 'hashlib', 'heapq',
          'hmac', 'html', 'http.client', 'io', 'ipaddress', 'itertools', 'json', 'locale', 'logging', 'logging.handlers',
          'lzma', 'math', 'mimetypes', 'msvcrt', 'multiprocessing', 'operator', 'os', 'pathlib', 'pickle', 'platform',
          'pprint', 'queue', 'random', 're', 'runpy', 'secrets', 'select', 'shlex', 'shutil', 'signal', 'smtplib',
          'socket', 'sqlite3', 'ssl', 'stat', 'statistics', 'string', 'struct', 'subprocess', 'tarfile', 'tempfile',
          'textwrap', 'threading', 'time', 'tkinter', 'tkinter.filedialog', 'tkinter.messagebox', 'tkinter.ttk',
          'traceback', 'typing', 'unicodedata', 'urllib.parse', 'urllib.request', 'uuid', 'warnings', 'xml.dom.minidom',
          'xml.etree.ElementTree', 'zipfile', 'zlib'}
COLLECT = ('pycrate_asn1dir', 'pycrate_asn1rt', 'pycrate_core', 'pycrate_mobile', 'pycrate_csn1', 'pptx', 'shapely',
           'pytds', 'paramiko', 'certifi', 'openpyxl', 'PIL')


def latest_logic() -> Path:
    """The highest version of the RCA logic (radiologs_rca/V1.2…): its requirements are those of the executable."""
    import re
    versions = [path for path in (ROOT / 'radiologs_rca').iterdir() if (path / 'radiologs_rca_cdr_pipeline.py').is_file()]
    return max(versions, key=lambda path: tuple(int(part) for part in re.findall(r'\d+', path.name)))


def imported_modules() -> set[str]:
    local = {path.stem for folder in ('radiologs_rca', 'radiologs_rca_download', 'radiologs_rca_runner') for path in (ROOT / folder).rglob('*.py')}
    found: set[str] = set()
    for folder in ('radiologs_rca', 'radiologs_rca_download', 'radiologs_rca_runner'):
        for path in (ROOT / folder).rglob('*.py'):
            if path.name.startswith('._'):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8', errors='replace'))):
                if isinstance(node, ast.Import):
                    found |= {alias.name for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    found.add(node.module)
    return {name for name in found if name.split('.')[0] not in local}


def main() -> int:
    pip = [sys.executable, '-m', 'pip', 'install', '--upgrade']
    subprocess.check_call([*pip, '-r', str(latest_logic() / 'requirements.txt'),
                           '-r', str(ROOT / 'radiologs_rca_runner' / 'requirements.txt'), 'pyinstaller'])
    work = ROOT / 'data' / 'work' / 'pyinstaller'
    shutil.rmtree(work, ignore_errors=True)
    hidden = sorted(imported_modules() | STDLIB)
    runner = sorted(path.stem for path in (ROOT / 'radiologs_rca_runner').glob('*.py') if path.stem != 'radiologs_rca_app')
    common = ['--noconfirm', '--onefile', '--distpath', str(ROOT), '--workpath', str(work), '--specpath', str(work),
              '--paths', str(ROOT / 'radiologs_rca_runner')]
    common += [arg for name in hidden for arg in ('--hidden-import', name)]
    common += [arg for name in COLLECT for arg in ('--collect-all', name)]
    # The runner's own modules stay out of the executable: it reads them from radiologs_rca_runner/.
    common += [arg for name in runner for arg in ('--exclude-module', name)]
    entry = str(ROOT / 'radiologs_rca_runner' / 'radiologs_rca_app.py')
    builds = [('RadioLogsRCA', ['--windowed']), ('RadioLogsRCA_cli', ['--console'])] if sys.platform == 'win32' else [('RadioLogsRCA', ['--console'])]
    for name, mode in builds:
        print(f'Building {name} ...')
        subprocess.check_call([sys.executable, '-m', 'PyInstaller', *common, *mode, '--name', name, entry])
    shutil.rmtree(work, ignore_errors=True)
    for name, _mode in builds:
        print('Built', ROOT / (name + ('.exe' if sys.platform == 'win32' else '')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
