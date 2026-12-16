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

import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path

from src.modules.core.disk_space import available_disk_space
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
PROCESS_ROLES = ('control', 'web', 'background', 'balancer', 'cache', 'database')
_process_counts: dict[str, int] = {}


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


def _host_metrics(path: Path | None) -> dict[str, Any]:
    """Accept only recent numeric counters from the optional Docker host collector."""
    if path is None:
        return {}
    try:
        raw = json.loads(path.read_text())
        if not 0 <= time.time() - raw['at'] <= 20 or not 0 <= raw['busy'] <= 100:
            return {}
        result = {'busy': raw['busy']}
        # (How many containers of each kind run; a collector of an earlier version does not say it.)
        result['processes'] = {role: int(count) for role, count in (raw.get('processes') or {}).items()
                               if role in PROCESS_ROLES and 0 <= count < 1000}
        for metric in ('cpu', 'memory', 'disk'):
            result[metric] = {key: value for key, value in raw[metric].items()
                              if key in ('tool', 'postgresql', 'redis') and 0 <= value < 2 ** 64}
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def split_usage(used: float, tool: float | None, postgresql: float | None, redis: float | None) -> dict:
    """Keep the bar within the measured total even when samples cover slightly different intervals."""
    parts = {'tool': tool, 'postgresql': postgresql, 'redis': redis}
    measured = sum(value or 0 for value in parts.values())
    if measured > used:
        parts = {key: value * used / measured if value is not None else None for key, value in parts.items()}
    return {**parts, 'other': max(0, used - measured)}


def sample(data_dir: Path, *, host_path: Path | None = None, services: Callable[[], dict[str, Any]] | None = None) -> dict[str, Any]:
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
        free = available_disk_space(data_dir)
        used = max(0, disk.total - free)
        disk_figures = {'total': disk.total, 'used': used, 'free': free,
                        'percent': used * 100 / disk.total if disk.total else 0.0}
    except OSError:
        disk_figures = {'total': 0, 'used': 0, 'free': 0, 'percent': 0.0}
    try:
        load = [round(value, 2) for value in os.getloadavg()]
    except OSError:
        load = []
    host = _host_metrics(host_path)
    machine_cpu = host.get('busy', psutil.cpu_percent(None))
    cpu_parts, ram_parts, disk_parts = (host.get(key, {}) for key in ('cpu', 'memory', 'disk'))
    data_size = _sizes.get('data')
    if data_size is not None:
        data_size += _sizes.get('backups', 0)
    breakdown = {
        'cpu': split_usage(machine_cpu, cpu_parts.get('tool', tool_cpu / cores), cpu_parts.get('postgresql'), cpu_parts.get('redis')),
        'memory': split_usage(memory.total - memory.available, ram_parts.get('tool', tool_memory),
                         ram_parts.get('postgresql'), ram_parts.get('redis')),
        'disk': split_usage(disk_figures['used'], data_size, disk_parts.get('postgresql', _sizes.get('postgresql')),
                       disk_parts.get('redis')),
    }
    return {
        'sampled_at': time.time(), 'breakdown': breakdown,
        'cpu': {'tool_percent': round(min(100.0, tool_cpu / cores), 1), 'machine_percent': round(machine_cpu, 1),
                'cores': cores, 'load': load, 'processes': count},
        'memory': {'tool': tool_memory, 'total': memory.total, 'available': memory.available,
                   'used': memory.total - memory.available,
                   'tool_percent': round(tool_memory / memory.total * 100, 1) if memory.total else 0.0,
                   'machine_percent': round(memory.percent, 1)},
        'disk': {**disk_figures, 'path': str(data_dir), **{key: _sizes.get(key) for key in ('data', 'backups', 'postgresql')},
                 'sizes_measured_at': _sizes.get('measured_at')},
        'services': dict(_services),
        # How many processes (containers, in Docker) of each kind run, as the host says, else as they say themselves.
        'processes': {**_process_counts, **host.get('processes', {})},
    }


def start(data_dir: Path, *, host_path: Path | None = None, backups_dir: Callable[[], Path | None] | None = None,
          database_size: Callable[[], int] | None = None, services: Callable[[], dict[str, Any]] | None = None,
          processes: Callable[[], dict[str, int]] | None = None) -> None:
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
                    try:
                        counts = processes() if processes is not None else {}
                        _process_counts.clear()
                        _process_counts.update(counts)
                    except Exception:  # noqa: BLE001 - shown as they were
                        pass
                figures = sample(Path(data_dir), host_path=host_path)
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
