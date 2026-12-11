"""The caches of Network Insights in Redis too, and their answers counted (ticket #244, phase 6)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import src.DriveTestAnalyzer as app_module
from src.modules.core import cache_stats, shared_cache
from src.modules.network_insights import insights_cache
from src.modules.network_insights import network_insights as ni
from tests.network_insights.test_inventory_insights import _dataset, _inventory_rows
from tests.network_insights.test_network_insights import _add_ready_dataset, _data_rows, _login


class FakeRedis:
    """Redis as Network Insights sees it: a dictionary. Only insights_cache is given it, so the other caches of the
    application (and the notices between processes) go on without Redis, as in every other test."""

    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}

    def configured(self) -> bool:
        return True

    def available(self) -> bool:
        return True

    def get_bytes(self, key: str) -> bytes | None:
        return self.values.get(key)

    def set_bytes(self, key: str, value: bytes, ttl_seconds: float) -> bool:
        assert ttl_seconds == insights_cache.REDIS_SECONDS
        if len(value) > shared_cache.MAX_BYTES:
            return False
        self.values[key] = bytes(value)
        return True

    def get_json(self, key: str):
        return json.loads(self.values[key]) if key in self.values else None

    def set_json(self, key: str, value, ttl_seconds: float) -> bool:
        assert ttl_seconds == insights_cache.REDIS_SECONDS
        self.values[key] = json.dumps(value).encode('utf-8')
        return True

    def delete(self, *keys: str) -> bool:
        for key in keys:
            self.values.pop(key, None)
        return True

    def named(self, prefix: str) -> dict[str, bytes]:
        """The values kept under ``prefix`` (ni-cache: or ni-ms:) by the file name they stand for."""
        return {key.rsplit(':', 1)[1]: value for key, value in self.values.items() if key.startswith(prefix)}


@pytest.fixture()
def counted(monkeypatch):
    """The answers of the caches of this test only, counted by this process (no Redis to add them to)."""
    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)
    cache_stats.reset()
    # (As a process that starts again: nothing of the tests before is kept in memory.)
    insights_cache.forget_memory()
    yield
    cache_stats.reset()
    insights_cache.forget_memory()


def answers(kind: str) -> dict:
    """The answers of the cache ``kind``: from memory, Redis, the folder, worked out, and the time saved."""
    found = next((item for item in cache_stats.summary(5, top=1000)['top'] if item['kind'] == kind), None)
    return found or {'memory': 0, 'redis': 0, 'disk': 0, 'worked_out': 0, 'saved_ms': 0}


def cache_folder() -> Path:
    return Path(app_module.repository.db_path).resolve().parent / '.cache' / 'network-insights'


def test_without_redis_the_caches_keep_their_files_as_before_and_count_their_answers(client, tmp_path, monkeypatch, counted):
    asked = []
    for name in ('get_bytes', 'set_bytes', 'get_json', 'set_json', 'delete'):
        original = getattr(shared_cache, name)

        def recorded(*args, _name=name, _original=original, **kwargs):
            if any(str(argument).startswith(('ni-cache:', 'ni-ms:')) for argument in args):
                asked.append(_name)
            return _original(*args, **kwargs)
        monkeypatch.setattr(shared_cache, name, recorded)
    _login(client)
    cdr = _add_ready_dataset(tmp_path, 'CDR_Data_NSA_2026-Q1.xlsx', 'data', _data_rows('2026-Q1'))
    selection = {'datasets': {'data': [cdr]}, 'technology': 'lte'}

    first = client.post('/api/network-insights/analysis', json=selection)
    assert first.status_code == 200, first.text
    # The files of the cache folder are those of before: the analysis as served, the samples of the CDR.
    stored = sorted(path.name for path in cache_folder().iterdir())
    assert len(stored) == 2 and stored[0].startswith('analysis-') and stored[1].startswith('samples-cdr-')
    assert (cache_folder() / stored[0]).read_bytes() == first.content
    assert answers(insights_cache.ANALYSIS)['worked_out'] == 1
    assert answers(insights_cache.SAMPLES)['worked_out'] == 1 and answers(insights_cache.CDR_SAMPLES)['worked_out'] == 1

    # Asked again: from the memory of the process, the time it took to build saved.
    assert client.post('/api/network-insights/analysis', json=selection).content == first.content
    analysis = answers(insights_cache.ANALYSIS)
    assert analysis['memory'] == 1 and analysis['worked_out'] == 1 and analysis['saved_ms'] > 0

    # After a restart: from the folder (the time it took is not known there without Redis).
    insights_cache.forget_memory()
    assert client.post('/api/network-insights/analysis', json=selection).content == first.content
    assert answers(insights_cache.ANALYSIS)['disk'] == 1 and answers(insights_cache.ANALYSIS)['worked_out'] == 1
    assert sorted(path.name for path in cache_folder().iterdir()) == stored
    # Redis was never asked.
    assert asked == []


def test_analyses_come_from_redis_once_this_process_and_the_folder_forget_them(client, tmp_path, monkeypatch, counted):
    redis = FakeRedis()
    monkeypatch.setattr(insights_cache, 'shared_cache', redis)
    _login(client)
    cdr = _add_ready_dataset(tmp_path, 'CDR_Data_NSA_2026-Q1.xlsx', 'data', _data_rows('2026-Q1'))
    selection = {'datasets': {'data': [cdr]}, 'technology': 'lte'}

    first = client.post('/api/network-insights/analysis', json=selection)
    assert first.status_code == 200, first.text
    stored = next(cache_folder().glob('analysis-*.json'))
    # Redis keeps the exact bytes of the file of the analysis, and the time it took to build beside it; the samples of
    # the CDR (a pickle) only the time they took to read.
    assert redis.named('ni-cache:') == {stored.name: stored.read_bytes()}
    timings = redis.named('ni-ms:')
    assert json.loads(timings[stored.name]) > 0
    assert any(name.startswith('samples-cdr-') and name.endswith('.pkl') for name in timings)

    # Another process (or this one after a restart), with the file gone from its folder: from Redis, saving the time
    # the analysis took to build.
    aside = tmp_path / 'aside.json'
    stored.replace(aside)
    insights_cache.forget_memory()
    calls = []
    original = ni.normalise_samples
    monkeypatch.setattr(ni, 'normalise_samples', lambda *args, **kwargs: calls.append(1) or original(*args, **kwargs))
    assert client.post('/api/network-insights/analysis', json=selection).content == first.content
    analysis = answers(insights_cache.ANALYSIS)
    assert calls == [] and analysis['redis'] == 1 and analysis['worked_out'] == 1 and analysis['saved_ms'] > 0

    # Redis lost it (restarted): from the folder, and back in Redis.
    aside.replace(stored)
    redis.values.clear()
    insights_cache.forget_memory()
    assert client.post('/api/network-insights/analysis', json=selection).content == first.content
    assert answers(insights_cache.ANALYSIS)['disk'] == 1 and calls == []
    assert redis.named('ni-cache:') == {stored.name: stored.read_bytes()}

    # A file the folder no longer keeps is forgotten in Redis too.
    monkeypatch.setattr(ni, 'ANALYSES_KEPT', 1)
    other = client.post('/api/network-insights/analysis', json={**selection, 'group': 'region'})
    assert other.status_code == 200, other.text
    newest = sorted(cache_folder().glob('analysis-*.json'))
    assert len(newest) == 1 and newest[0].name != stored.name
    assert set(redis.named('ni-cache:')) == {newest[0].name} and stored.name not in redis.named('ni-ms:')


def test_snapshot_panels_come_from_redis_and_inventory_cells_never_go_there(client, tmp_path, monkeypatch, counted):
    from tests.network_insights.test_inventory_insights import login

    redis = FakeRedis()
    monkeypatch.setattr(insights_cache, 'shared_cache', redis)
    login(client)
    _dataset(tmp_path, '260917_Cell_Config.zip', 'network_inventory', _inventory_rows())

    first = client.post('/api/network-insights/snapshot', json={'group': 'vendor'})
    assert first.status_code == 200, first.text
    panels = {path.name: path.read_bytes() for path in cache_folder().glob('snapshot-*.json')}
    # The panels of the snapshot (the grouped one and what every grouping shares) as their files hold them; the cells of
    # the snapshot are a pickle: only the time they took to read.
    assert len(panels) == 2 and redis.named('ni-cache:') == panels
    assert not any(name.endswith('.pkl') for name in redis.named('ni-cache:'))
    assert any(name.startswith('cells-') for name in redis.named('ni-ms:'))
    assert answers(insights_cache.SNAPSHOT)['worked_out'] == 1 and answers(insights_cache.SNAPSHOT_BASE)['worked_out'] == 1
    assert answers(insights_cache.SNAPSHOT_CELLS)['worked_out'] == 1

    # Without its files and its memory: from Redis, without reading the cells again.
    for name in panels:
        (cache_folder() / name).unlink()
    insights_cache.forget_memory()
    assert client.post('/api/network-insights/snapshot', json={'group': 'vendor'}).json() == first.json()
    snapshot = answers(insights_cache.SNAPSHOT)
    assert snapshot['redis'] == 1 and snapshot['saved_ms'] > 0
    assert answers(insights_cache.CELLS)['worked_out'] == 1 and answers(insights_cache.SNAPSHOT_CELLS)['worked_out'] == 1

    # Another grouping shares what does not depend on it: from Redis too.
    assert client.post('/api/network-insights/snapshot', json={'group': 'band'}).status_code == 200
    assert answers(insights_cache.SNAPSHOT_BASE)['redis'] == 1 and answers(insights_cache.SNAPSHOT)['worked_out'] == 2
    # (The cells of the snapshot from the folder this time, saving the time they took to read, kept in Redis.)
    cells = answers(insights_cache.SNAPSHOT_CELLS)
    assert cells['disk'] == 1 and cells['saved_ms'] > 0
