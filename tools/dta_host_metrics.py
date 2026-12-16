"""Publish aggregate resource counters for the production Docker stack (Linux cgroup v2)."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

ROOT = Path('/data/drivetest-analyzer')
OUTPUT = ROOT / 'config' / 'host-metrics.json'
# What each container of the stack is, by its name (see docker-compose.yml; CONTAINER_NAME is dta).
GROUPS = {'tool': r'-(?:caddy-proxy-lb|web-\d\d-(?:control|worker)|bg-\d\d-worker(?:-general|-interactive)?)', 'postgresql': '-postgresql-db',
          'redis': '-redis-cache'}

# The same containers one by one, as the panel of the server counts them.
ROLES = {'control': r'-web-\d\d-control', 'web': r'-web-\d\d-worker', 'background': r'-bg-\d\d-worker(?:-general|-interactive)?',
         'balancer': '-caddy-proxy-lb', 'database': '-postgresql-db', 'cache': '-redis-cache'}


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, timeout=10)


def containers():
    """The running containers of the stack (what each is, by its identifier), and how many of each role."""
    result, roles = {}, dict.fromkeys(ROLES, 0)
    for line in docker('ps', '--no-trunc', '--format', '{{.Names}} {{.ID}}').splitlines():
        name, identifier = line.split()
        for key, suffix in GROUPS.items():
            if re.fullmatch('dta' + suffix, name):
                result[identifier] = key
        for role, suffix in ROLES.items():
            roles[role] += bool(re.fullmatch('dta' + suffix, name))
    return result, roles


def storage(groups):
    sizes = {}
    for identifier, key in groups.items():
        if key == 'tool':
            continue
        mounts = json.loads(docker('inspect', '--format', '{{json .Mounts}}', identifier))
        for mount in mounts:
            if mount['Destination'] != {'postgresql': '/var/lib/postgresql/data', 'redis': '/data'}[key]:
                continue
            path = Path(mount['Source'])
            if path.stat().st_dev == (ROOT / 'data').stat().st_dev:
                sizes[key] = int(subprocess.check_output(['du', '-sx', '-B1', '--', str(path)], timeout=90).split()[0])
    return sizes


def counters():
    with open('/proc/stat') as stream:
        ticks = list(map(int, stream.readline().split()[1:9]))
    return sum(ticks), sum(ticks) - ticks[3] - ticks[4]


def collect():
    previous = {}
    last_total, last_busy = counters()
    next_scan = next_storage = 0
    while True:
        if time.monotonic() >= next_scan:
            groups, roles = containers()
            next_scan = time.monotonic() + 30
        if time.monotonic() >= next_storage:
            disk = storage(groups)
            next_storage = time.monotonic() + 600
        total, busy = counters()
        current, cpu, memory = {}, {}, {}
        for identifier, key in groups.items():
            folder = Path('/sys/fs/cgroup/system.slice') / f'docker-{identifier}.scope'
            usage = int((folder / 'cpu.stat').read_text().splitlines()[0].split()[1])
            stats = dict(line.split() for line in (folder / 'memory.stat').read_text().splitlines())
            memory[key] = memory.get(key, 0) + int(stats['anon']) + int(stats['shmem'])
            current[identifier] = usage
            if identifier in previous and total > last_total:
                cpu[key] = cpu.get(key, 0) + (usage - previous[identifier]) * os.sysconf('SC_CLK_TCK') / (10000 * (total - last_total))
        if previous and total > last_total:
            with tempfile.NamedTemporaryFile(dir=OUTPUT.parent, mode='w', delete=False) as stream:
                json.dump(dict(at=time.time(), cpu=cpu, memory=memory, disk=disk, processes=roles,
                               busy=100 * (busy - last_busy) / (total - last_total)), stream)
                os.fchmod(stream.fileno(), 0o644)
            os.replace(stream.name, OUTPUT)
        previous, last_total, last_busy = current, total, busy
        time.sleep(3)


if __name__ == '__main__':
    collect()
