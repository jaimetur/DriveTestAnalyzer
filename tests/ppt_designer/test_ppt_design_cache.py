import gzip
import json
import os
import shutil
import sqlite3
import time
import zlib
from collections import OrderedDict
from contextlib import closing
from pathlib import Path

from src.modules.core import cache_stats, shared_cache
from src.modules.ppt_designer import ppt_design_cache


def workspace_database(tmp_path: Path) -> Path:
    database = tmp_path / 'UK' / 'UK.db'
    database.parent.mkdir(parents=True)
    database.touch()
    return database


def test_a_value_is_written_whole_and_read_back_and_an_unreadable_file_is_deleted(tmp_path):
    database = workspace_database(tmp_path)
    path = ppt_design_cache.chart_path(database, 'ab' * 32)
    assert ppt_design_cache.read(path) is None and not ppt_design_cache.exists(path)

    assert ppt_design_cache.write(path, {'series': [1, 2, 3]})
    assert path.parent == database.parent / '.cache' / 'ppt-designer' / 'charts' / 'ab'
    assert ppt_design_cache.read(path) == {'series': [1, 2, 3]} and ppt_design_cache.exists(path)
    # Written under a temporary name and renamed: nothing else is left in the folder.
    assert [item.name for item in path.parent.iterdir()] == [path.name]

    # A file cut short (a crash, a full disk) is deleted and read as missing.
    path.write_bytes(path.read_bytes()[:-6])
    assert ppt_design_cache.read(path) is None and not path.exists()
    path.write_bytes(b'')
    assert ppt_design_cache.read(path) is None and not path.exists()
    with gzip.open(path, 'wb') as handle:
        handle.write(b'[1, 2]')
    assert ppt_design_cache.read(path) is None and not path.exists()


def test_the_least_recently_used_go_beyond_the_size_kept_and_the_unused_and_temporary_files_go(tmp_path, monkeypatch):
    database = workspace_database(tmp_path)
    paths = [ppt_design_cache.chart_path(database, f'{index:02d}' * 32) for index in range(6)]
    for age, path in enumerate(paths):
        assert ppt_design_cache.write(path, {'values': os.urandom(3000).hex()})
        os.utime(path, (time.time() - 3600 * (10 - age),) * 2)
    size = paths[0].stat().st_size
    root = ppt_design_cache.root_of(database)
    ppt_design_cache._indexes.pop(str(root), None)
    # The oldest is read again: it becomes the most recently used.
    assert ppt_design_cache.read(paths[0]) is not None

    monkeypatch.setenv('DRIVETEST_ANALYZER_PPT_CHART_CACHE_MB', str(size * 6.5 / 1024 ** 2))
    newest = ppt_design_cache.chart_path(database, 'ff' * 32)
    assert ppt_design_cache.write(newest, {'values': os.urandom(3000).hex()})
    # Over the size kept: the least recently used go, down to nine tenths of it.
    kept = [path for path in (*paths, newest) if path.exists()]
    assert paths[0] in kept and newest in kept and paths[1] not in kept
    files, total = ppt_design_cache.usage(database)
    assert files == len(kept) and total == sum(path.stat().st_size for path in kept) <= size * 6.5 * 0.9

    # Read again later: what nothing used for UNUSED_DAYS days goes, and the temporary files of writes cut short.
    stale = time.time() - (ppt_design_cache.UNUSED_DAYS + 1) * 86400
    os.utime(kept[0], (stale, stale))
    temporary = newest.with_name(f'.{newest.name}.1.2.tmp')
    temporary.write_bytes(b'cut')
    os.utime(temporary, (time.time() - 2 * 3600,) * 2)
    recent_temporary = newest.with_name(f'.{newest.name}.3.4.tmp')
    recent_temporary.write_bytes(b'being written')
    ppt_design_cache._indexes.pop(str(root), None)
    assert ppt_design_cache.usage(database)[0] == len(kept) - 1
    assert not kept[0].exists() and not temporary.exists() and recent_temporary.exists()


def test_clear_sets_the_folder_aside_at_once(tmp_path):
    database = workspace_database(tmp_path)
    path = ppt_design_cache.preparation_path(database, 'design-a', ppt_design_cache.preparation_key(9, 'design-a', 'f'))
    assert ppt_design_cache.write(path, {'design_id': 'design-a'})
    assert ppt_design_cache.has_preparation(database, 'design-a')
    assert not ppt_design_cache.has_preparation(database, 'design-b')

    trash = ppt_design_cache.clear(database)
    assert trash is not None and trash.exists() and ppt_design_cache.trash_folders(database.parent) == [trash]
    assert trash.parent == database.parent / '.cache' and trash.name.startswith('ppt-designer.removing-')
    assert not ppt_design_cache.root_of(database).exists()
    assert not ppt_design_cache.has_preparation(database, 'design-a')
    assert ppt_design_cache.usage(database) == (0, 0)
    assert ppt_design_cache.clear(database) is None


def test_what_earlier_versions_kept_in_the_database_moves_to_the_folder(tmp_path):
    database = workspace_database(tmp_path)
    model, manifest = {'series': [4]}, {'version': 9, 'design_id': 'design-a', 'fingerprint': 'f1', 'payload': {}}
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute('CREATE TABLE design_chart_models (cache_key TEXT PRIMARY KEY, model BLOB, size INTEGER)')
        connection.execute('CREATE TABLE design_preview_manifests (cache_key TEXT PRIMARY KEY, design_id TEXT, '
                           'manifest BLOB, size INTEGER)')
        connection.execute('INSERT INTO design_chart_models VALUES (?, ?, 1)', ('cd' * 32, zlib.compress(json.dumps(model).encode())))
        connection.execute('INSERT INTO design_chart_models VALUES (?, ?, 1)', ('ef' * 32, b'not compressed'))
        for key, value in (('old-1', manifest), ('old-2', {**manifest, 'version': 8})):
            connection.execute('INSERT INTO design_preview_manifests VALUES (?, ?, ?, 1)',
                               (key, 'design-a', zlib.compress(json.dumps(value).encode())))

    def name(value):
        return ppt_design_cache.preparation_key(9, value['design_id'], value['fingerprint']) if value['version'] == 9 else None

    moved = ppt_design_cache.move_database_rows(database, name)
    assert (moved['charts'], moved['preparations']) == (1, 1) and moved['bytes'] > 0
    assert ppt_design_cache.read(ppt_design_cache.chart_path(database, 'cd' * 32)) == model
    assert ppt_design_cache.read(ppt_design_cache.preparation_path(database, 'design-a', name(manifest))) == manifest
    with closing(sqlite3.connect(database)) as connection:
        assert not connection.execute(
            "SELECT name FROM sqlite_master WHERE name IN ('design_chart_models', 'design_preview_manifests')").fetchall()
    # Nothing left to move.
    assert ppt_design_cache.move_database_rows(database, name) == {'charts': 0, 'preparations': 0, 'bytes': 0}


# Redis in front of the folder (ticket #244, phase 6): what one process of the server worked out serves the others.
class FakeRedis:
    """Redis as shared_cache gives it, kept in a dict the test reads."""

    def __init__(self, monkeypatch):
        self.values: dict[str, bytes] = {}
        monkeypatch.setattr(shared_cache, 'configured', lambda: True)
        monkeypatch.setattr(shared_cache, 'available', lambda: True)
        monkeypatch.setattr(shared_cache, 'get_bytes', lambda key: self.values.get(key))
        monkeypatch.setattr(shared_cache, 'set_bytes', self.set_bytes)
        monkeypatch.setattr(shared_cache, 'get_json', lambda key: json.loads(self.values[key]) if key in self.values else None)
        monkeypatch.setattr(shared_cache, 'set_json', self.set_json)
        monkeypatch.setattr(shared_cache, 'delete', self.delete)

    def set_bytes(self, key, value, _ttl_seconds):
        if len(value) > shared_cache.MAX_BYTES:
            return False
        self.values[key] = bytes(value)
        return True

    def set_json(self, key, value, _ttl_seconds):
        self.values[key] = json.dumps(value).encode()
        return True

    def delete(self, *keys):
        for key in keys:
            self.values.pop(key, None)
        return True

    def kept(self):
        return {key: value for key, value in self.values.items() if key.startswith('ppt-designer:')}


def counted(monkeypatch) -> list[tuple[str, str, float]]:
    """The answers of the caches counted while the test runs (kind, source, milliseconds)."""
    answers = []
    monkeypatch.setattr(cache_stats, 'record', lambda kind, source, milliseconds: answers.append((kind, source, milliseconds)))
    # (The times this process knows start empty.)
    monkeypatch.setattr(ppt_design_cache, '_milliseconds', OrderedDict())
    return answers


def test_without_redis_the_files_are_as_before_redis_is_never_asked_and_the_answers_are_counted(tmp_path, monkeypatch):
    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)

    def never(*_args, **_kwargs):
        raise AssertionError('Redis asked without Redis')

    for name in ('get_bytes', 'set_bytes', 'get_json', 'set_json', 'delete'):
        monkeypatch.setattr(shared_cache, name, never)
    answers = counted(monkeypatch)
    database = workspace_database(tmp_path)
    path = ppt_design_cache.chart_path(database, 'a1' * 32)
    assert ppt_design_cache.read(path) is None
    assert ppt_design_cache.write(path, {'series': [1, 2]}, 250.0)
    # The file holds the gzip of the compact JSON of the value, as before; nothing else is in its folder.
    assert gzip.decompress(path.read_bytes()) == b'{"series":[1,2]}'
    assert [item.name for item in path.parent.iterdir()] == [path.name]
    assert ppt_design_cache.read(path) == {'series': [1, 2]}
    # Found in its file, with the time it took to work out; a value not found is not an answer.
    assert answers == [('ppt:chart-data', 'disk', 250.0)]

    preparation = ppt_design_cache.preparation_path(database, 'design-a', ppt_design_cache.preparation_key(9, 'design-a', 'f'))
    assert not ppt_design_cache.has_preparation(database, 'design-a')
    assert ppt_design_cache.write(preparation, {'design_id': 'design-a'})
    assert ppt_design_cache.read(preparation) == {'design_id': 'design-a'}
    assert answers[-1] == ('ppt:preparation', 'disk', 0.0)
    ppt_design_cache.forget(path)
    assert not path.exists() and ppt_design_cache.read(path) is None
    assert ppt_design_cache.clear(database) is not None and not ppt_design_cache.has_preparation(database, 'design-a')


def test_with_redis_a_value_is_kept_there_too_and_found_after_its_file_is_gone(tmp_path, monkeypatch):
    redis = FakeRedis(monkeypatch)
    answers = counted(monkeypatch)
    database = workspace_database(tmp_path)
    chart = ppt_design_cache.chart_path(database, 'c1' * 32)
    assert ppt_design_cache.write(chart, {'series': [7]}, 1500.0)
    # The same gzip bytes as its file (never a pickle), after a header with the time it took to work out.
    [packed] = redis.kept().values()
    header, _, raw = packed.partition(b'\n')
    assert json.loads(header) == {'ms': 1500.0} and raw == chart.read_bytes()

    # Its file gone (the size kept, or a server without it) and the time unknown to this process (another one): read
    # from Redis, with the time it saved.
    chart.unlink()
    ppt_design_cache._milliseconds.clear()
    assert ppt_design_cache.read(chart) == {'series': [7]}
    assert answers == [('ppt:chart-data', 'redis', 1500.0)]

    # A preparation too, and its Design is known to have one kept.
    preparation = ppt_design_cache.preparation_path(database, 'design-a', ppt_design_cache.preparation_key(9, 'design-a', 'f'))
    assert ppt_design_cache.write(preparation, {'design_id': 'design-a'}, 30000.0)
    shutil.rmtree(preparation.parent)
    assert ppt_design_cache.has_preparation(database, 'design-a')
    assert not ppt_design_cache.has_preparation(database, 'design-b')
    assert ppt_design_cache.read(preparation) == {'design_id': 'design-a'}
    assert answers[-1] == ('ppt:preparation', 'redis', 30000.0)
    # Another workspace finds nothing of this one.
    other = workspace_database(tmp_path / 'other')
    assert ppt_design_cache.read(ppt_design_cache.chart_path(other, 'c1' * 32)) is None


def test_a_value_found_in_its_file_goes_to_redis_and_forget_and_clear_leave_nothing_to_read_there(tmp_path, monkeypatch):
    answers = counted(monkeypatch)
    database = workspace_database(tmp_path)
    path = ppt_design_cache.chart_path(database, 'd1' * 32)
    assert ppt_design_cache.write(path, {'series': [1]}, 800.0)
    # Redis there now: the value found in its file is put there too.
    redis = FakeRedis(monkeypatch)
    assert ppt_design_cache.read(path) == {'series': [1]} and len(redis.kept()) == 1
    path.unlink()
    assert ppt_design_cache.read(path) == {'series': [1]}
    assert answers == [('ppt:chart-data', 'disk', 800.0), ('ppt:chart-data', 'redis', 800.0)]

    # Forgotten (Refresh chart): neither its file nor Redis keeps it.
    assert ppt_design_cache.write(path, {'series': [1]}, 800.0)
    ppt_design_cache.forget(path)
    assert not path.exists() and not redis.kept() and ppt_design_cache.read(path) is None

    # Clear workspace cache: what Redis kept of the workspace is never read again.
    kept = ppt_design_cache.chart_path(database, 'd2' * 32)
    preparation = ppt_design_cache.preparation_path(database, 'design-a', ppt_design_cache.preparation_key(9, 'design-a', 'f'))
    assert ppt_design_cache.write(kept, {'series': [2]}) and ppt_design_cache.write(preparation, {'design_id': 'design-a'})
    shutil.rmtree(ppt_design_cache.clear(database))
    assert redis.kept() and ppt_design_cache.read(kept) is None and ppt_design_cache.read(preparation) is None
    assert not ppt_design_cache.has_preparation(database, 'design-a')


def test_the_designer_counts_each_answer_of_its_cache(client, monkeypatch):
    from tests.ppt_designer.test_design_slides import setup

    answers = counted(monkeypatch)
    definition = setup(client)
    prepared = client.post('/api/ppt-designer/prepare?design_id=design-a', json=definition)
    assert prepared.status_code == 200, prepared.text
    chart = next(chart for slide in prepared.json()['slides'] for chart in slide['charts'] if chart.get('available'))
    url = f"/api/ppt-designer/chart/{prepared.json()['token']}/{chart['index']}"
    assert client.get(url).status_code == 200 and client.get(url).status_code == 200
    listed = client.get('/api/ppt-designer').json()['design-a']
    assert client.post('/api/ppt-designer/prefetched/design-a', json=listed).status_code == 200
    ppt = [answer for answer in answers if answer[0].startswith('ppt:')]
    # The preparation and the chart worked out once, then given from memory with the time they took.
    [(_, _, preparation_ms)] = [answer for answer in ppt if answer[:2] == ('ppt:preparation', 'worked_out')]
    [(_, _, chart_ms)] = [answer for answer in ppt if answer[:2] == ('ppt:chart-data', 'worked_out')]
    assert preparation_ms > 0 and chart_ms > 0
    assert ('ppt:chart-data', 'memory', chart_ms) in ppt and ('ppt:preparation', 'memory', preparation_ms) in ppt
