"""The CPU, memory and disk the application uses and what the server has (ticket #246), for the status bar of the
header: sampled in the background every few seconds by the web process (never per request), kept in Redis so every
process and replica of the server reads the same figures, and in this process without Redis.

- CPU: the processes of the application (this one and every process it started: the worker processes, the dataset
  workers, the browsers that draw charts) as a share of the whole machine, the machine's own use and its load.
- Memory: the resident memory of those processes, the memory the machine has free and its total.
- Disk: the volume of the data folder (total, used, free) and what the application keeps there (its data, the
  backups, the PostgreSQL database), the sizes worked out every few minutes in their own thread.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

LOGGER = logging.getLogger(__name__)
SAMPLE_SECONDS = 3.0
# The folder sizes need a walk of the data folder (hundreds of thousands of files): every few minutes only.
SIZES_SECONDS = 600.0
SERVICES_SECONDS = 30.0
CACHE_KEY = 'server-metrics'

_latest: dict[str, Any] | None = None
_latest_guard = threading.Lock()
_started = False
_processes: dict[int, Any] = {}
_sizes: dict[str, Any] = {}
_services: dict[str, Any] = {}


def _tree() -> list[Any]:
    """This process and every process it started (the processes of the application)."""
    import psutil
    root = psutil.Process(os.getpid())
    try:
        found = [root, *root.children(recursive=True)]
    except psutil.Error:
        found = [root]
    # (A process keeps its object, so that its CPU share is measured since the last sample.)
    alive = {process.pid for process in found}
    for pid in list(_processes):
        if pid not in alive:
            _processes.pop(pid, None)
    tree = []
    for process in found:
        kept = _processes.get(process.pid)
        if kept is None:
            _processes[process.pid] = kept = process
        tree.append(kept)
    return tree


def _folder_size(path: Path) -> int:
    total = 0
    stack = [path]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _sample_sizes(data_dir: Path, backups_dir: Path | None, database_size: Callable[[], int] | None) -> None:
    """What the application keeps on the disk, by part (minutes apart, in its own thread)."""
    started = time.monotonic()
    backups = _folder_size(backups_dir) if backups_dir and backups_dir.is_dir() else 0
    data = max(0, _folder_size(data_dir) - (backups if backups_dir and data_dir in backups_dir.parents else 0))
    postgresql = 0
    if database_size is not None:
        try:
            postgresql = int(database_size())
        except Exception:  # noqa: BLE001 - shown without it
            postgresql = 0
    _sizes.update({'data': data, 'backups': backups, 'postgresql': postgresql, 'measured_at': time.time(),
                   'seconds': round(time.monotonic() - started, 1)})


def sample(data_dir: Path, *, services: Callable[[], dict[str, Any]] | None = None) -> dict[str, Any]:
    """One sample of the figures (the CPU share since the sample before)."""
    import psutil
    cores = psutil.cpu_count() or 1
    tool_cpu = 0.0
    tool_memory = 0
    count = 0
    for process in _tree():
        try:
            # (A process that ended and was not collected yet does nothing: it is not counted.)
            if process.status() == psutil.STATUS_ZOMBIE:
                continue
            tool_cpu += process.cpu_percent(None)
            tool_memory += process.memory_info().rss
            count += 1
        except psutil.Error:
            continue
    memory = psutil.virtual_memory()
    try:
        disk = shutil.disk_usage(data_dir)
        disk_figures = {'total': disk.total, 'used': disk.used, 'free': disk.free,
                        'percent': round(disk.used / disk.total * 100, 1) if disk.total else 0.0}
    except OSError:
        disk_figures = {'total': 0, 'used': 0, 'free': 0, 'percent': 0.0}
    try:
        load = [round(value, 2) for value in os.getloadavg()]
    except OSError:
        load = []
    machine_cpu = psutil.cpu_percent(None)
    return {
        'sampled_at': time.time(),
        'cpu': {'tool_percent': round(min(100.0, tool_cpu / cores), 1), 'machine_percent': round(machine_cpu, 1),
                'cores': cores, 'load': load, 'processes': count},
        'memory': {'tool': tool_memory, 'total': memory.total, 'available': memory.available,
                   'used': memory.total - memory.available,
                   'tool_percent': round(tool_memory / memory.total * 100, 1) if memory.total else 0.0,
                   'machine_percent': round(memory.percent, 1)},
        'disk': {**disk_figures, 'path': str(data_dir), **{key: _sizes.get(key) for key in ('data', 'backups', 'postgresql')},
                 'sizes_measured_at': _sizes.get('measured_at')},
        'services': dict(_services),
    }


def start(data_dir: Path, *, backups_dir: Callable[[], Path | None] | None = None,
          database_size: Callable[[], int] | None = None, services: Callable[[], dict[str, Any]] | None = None) -> None:
    """Sample in the background from now on (once per process: the web process)."""
    global _started
    if _started:
        return
    try:
        import psutil  # noqa: F401
    except ImportError:
        LOGGER.warning('psutil is not installed: the status bar shows the background tasks only.')
        return
    _started = True
    from src.modules.core import shared_cache

    def sizes_loop() -> None:
        while True:
            try:
                _sample_sizes(Path(data_dir), backups_dir() if backups_dir else None, database_size)
            except Exception:  # noqa: BLE001 - tried again later
                LOGGER.warning('The sizes of the data folder could not be measured.', exc_info=True)
            time.sleep(SIZES_SECONDS)

    def loop() -> None:
        global _latest
        last_services = 0.0
        while True:
            try:
                if services is not None and time.monotonic() - last_services >= SERVICES_SECONDS:
                    last_services = time.monotonic()
                    try:
                        _services.clear()
                        _services.update(services())
                    except Exception:  # noqa: BLE001 - shown without them
                        pass
                figures = sample(Path(data_dir))
                with _latest_guard:
                    _latest = figures
                shared_cache.set_json(CACHE_KEY, figures, SAMPLE_SECONDS * 5)
            except Exception:  # noqa: BLE001 - tried again at the next sample
                LOGGER.warning('The server figures could not be sampled.', exc_info=True)
            time.sleep(SAMPLE_SECONDS)

    threading.Thread(target=sizes_loop, name='server-metrics-sizes', daemon=True).start()
    threading.Thread(target=loop, name='server-metrics', daemon=True).start()


def latest(data_dir: Path) -> dict[str, Any]:
    """The last sample: of this process, else the one another process keeps in Redis, else one taken now."""
    with _latest_guard:
        if _latest is not None:
            return _latest
    from src.modules.core import shared_cache
    kept = shared_cache.get_json(CACHE_KEY)
    if isinstance(kept, dict):
        return kept
    try:
        return sample(Path(data_dir))
    except Exception:  # noqa: BLE001 - nothing to show
        return {}
