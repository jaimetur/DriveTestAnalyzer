"""Entry point of the RadioLogs RCA executable (Windows, Linux and macOS) and of the package run from source.

  RadioLogsRCA                      the settings and runs window
  RadioLogsRCA run --once           the runner (every option of radiologs_rca_run.py: --watch, --check, --status, ...)
  RadioLogsRCA script <file.py> ... run a Python script with the Python inside the executable: this is how the runner
                                runs the scripts of radiologs_rca/ and radiologs_rca_download/, which stay outside the executable so
                                they can be changed without building it again.

The executable holds Python and every package the pipeline and the runner use; their scripts (radiologs_rca/,
radiologs_rca_runner/, radiologs_rca_download/) are read from the folders next to it. Only a new package needed by a newer version
of the scripts calls for building it again (deploy/build_exe.py).
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

if getattr(sys, 'frozen', False):
    # The executable holds Python and the packages only: the runner, like the pipeline, is read from its folder next
    # to the executable, so a change of the scripts never needs a new build.
    RUNNER_DIR = Path(sys.executable).resolve().parent / 'radiologs_rca_runner'
    if not (RUNNER_DIR / 'radiologs_rca_run.py').is_file():
        sys.exit(f'The folder radiologs_rca_runner was not found next to {Path(sys.executable).name} ({RUNNER_DIR}).')
else:
    RUNNER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(RUNNER_DIR))


def run_script(path: str, args: list[str]) -> int:
    script = Path(path).resolve()
    sys.argv = [str(script), *args]
    sys.path.insert(0, str(script.parent))
    os.chdir(script.parent)
    try:
        runpy.run_path(str(script), run_name='__main__')
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    return 0


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ['script'] and len(args) >= 2:
        return run_script(args[1], args[2:])
    if args[:1] == ['run']:
        import radiologs_rca_run
        return radiologs_rca_run.main(args[1:])
    if args[:1] in (['-h'], ['--help']):
        print(__doc__)
        return 0
    import radiologs_rca_gui
    radiologs_rca_gui.main()
    return 0


if __name__ == '__main__':
    sys.exit(main())
