"""Ticket #244 (phase 6): Redis in front of the Scoring cache of each workspace (``.cache/scoring``).

The JSON calculations go to Redis as their files are (compressed) and are read from it first; the Python values stay
only in their files. Every answer is counted (cache_stats) with the time it saved: the time the calculation took, from
the moment it was not found to the moment it was kept, kept in Redis beside it. Without Redis nothing changes.
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.modules.core import cache_stats, shared_cache
from src.modules.scoring import scoring_cache

KEY = 'k' * 64


class _Repository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path


def _repository(tmp_path: Path, name: str = 'UK') -> _Repository:
    database = tmp_path / name / f'{name}.db'
    database.parent.mkdir(parents=True, exist_ok=True)
    database.write_bytes(b'')
    return _Repository(database)


@pytest.fixture
def recorded(monkeypatch):
    """The answers counted, as (kind, source, milliseconds)."""
    answers: list[tuple[str, str, float]] = []
    monkeypatch.setattr(cache_stats, 'record', lambda kind, source, milliseconds: answers.append((kind, source, milliseconds)))
    return answers


@pytest.fixture
def clock(monkeypatch):
    """A clock of the scoring cache moved by hand (seconds)."""
    now = [1000.0]
    monkeypatch.setattr(scoring_cache, 'time', SimpleNamespace(perf_counter=lambda: now[0]))
    with scoring_cache._pending_guard:  # noqa: SLF001
        scoring_cache._pending.clear()  # noqa: SLF001
        scoring_cache._finished.clear()  # noqa: SLF001
    return now


@pytest.fixture
def redis(monkeypatch):
    """A Redis of this test: the bytes kept by key, and how long each one is kept."""
    store: dict[str, bytes] = {}
    ttls: dict[str, float] = {}

    def set_bytes(key: str, value: bytes, ttl_seconds: float) -> bool:
        if len(value) > shared_cache.MAX_BYTES:
            return False
        store[key], ttls[key] = bytes(value), ttl_seconds
        return True
    monkeypatch.setattr(shared_cache, 'configured', lambda: True)
    monkeypatch.setattr(shared_cache, 'available', lambda: True)
    monkeypatch.setattr(shared_cache, 'get_bytes', lambda key: store.get(key))
    monkeypatch.setattr(shared_cache, 'set_bytes', set_bytes)
    return SimpleNamespace(store=store, ttls=ttls)


def _value_keys(store: dict[str, bytes]) -> list[str]:
    return [key for key in store if key.startswith('scoring-cache:')]


def _time_keys(store: dict[str, bytes]) -> list[str]:
    return [key for key in store if key.startswith('scoring-cache-ms:')]


def test_without_redis_the_files_and_answers_stay_as_they_were(tmp_path, monkeypatch, recorded, clock):
    def no_redis(*_args, **_kwargs):
        raise AssertionError('Redis asked without Redis')
    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)
    for name in ('get_bytes', 'set_bytes', 'get_json', 'set_json'):
        monkeypatch.setattr(shared_cache, name, no_redis)
    repository = _repository(tmp_path)
    folder = tmp_path / 'UK' / '.cache' / 'scoring'

    assert scoring_cache.read(repository, 'nns', KEY) is None
    clock[0] += 2.5
    scoring_cache.write(repository, 'nns', KEY, {'value': 'ñ', 'rows': [1, 2]})
    assert scoring_cache.read_object(repository, 'trends', KEY) is None
    scoring_cache.write_object(repository, 'trends', KEY, {'rows': (1, 2)})

    # The same files as before, and nothing else.
    assert sorted(path.relative_to(folder).as_posix() for path in folder.rglob('*') if path.is_file()) == \
        [f'nns/{KEY}.json.gz', f'trends/{KEY}.pkl.gz']
    with gzip.open(folder / 'nns' / f'{KEY}.json.gz', 'rt', encoding='utf-8') as handle:
        assert handle.read() == '{"value":"ñ","rows":[1,2]}'
    assert scoring_cache.read(repository, 'nns', KEY) == {'value': 'ñ', 'rows': [1, 2]}
    assert scoring_cache.read_object(repository, 'trends', KEY) == {'rows': (1, 2)}
    # Counted all the same: worked out (with the time it took), then from the disk (the time saved not known).
    assert recorded == [('scoring:nns', 'worked_out', 2500.0), ('scoring:trends', 'worked_out', 0.0),
                        ('scoring:nns', 'disk', 0.0), ('scoring:trends', 'disk', 0.0)]


def test_a_calculation_is_read_from_redis_once_its_file_is_gone(tmp_path, recorded, clock, redis):
    repository = _repository(tmp_path)
    path = tmp_path / 'UK' / '.cache' / 'scoring' / 'nns' / f'{KEY}.json.gz'

    assert scoring_cache.read(repository, 'nns', KEY) is None
    clock[0] += 4.0
    scoring_cache.write(repository, 'nns', KEY, {'value': 1})
    [value_key], [time_key] = _value_keys(redis.store), _time_keys(redis.store)
    # Kept as its file is (compressed), with the time it took, for 7 days (the time for 30).
    assert redis.store[value_key] == path.read_bytes() and redis.store[time_key] == b'4000.0'
    assert redis.ttls[value_key] == 7 * 24 * 3600 and redis.ttls[time_key] == 30 * 24 * 3600
    assert recorded == [('scoring:nns', 'worked_out', 4000.0)]

    path.unlink()
    recorded.clear()
    assert scoring_cache.read(repository, 'nns', KEY) == {'value': 1}
    assert recorded == [('scoring:nns', 'redis', 4000.0)]
    assert not path.exists()


def test_a_calculation_read_from_its_file_goes_to_redis(tmp_path, recorded, clock, redis):
    repository = _repository(tmp_path)
    path = tmp_path / 'UK' / '.cache' / 'scoring' / 'route-cells' / f'{KEY}.json.gz'
    assert scoring_cache.read(repository, 'route-cells', KEY) is None
    clock[0] += 0.75
    scoring_cache.write(repository, 'route-cells', KEY, {'cells': [1]})
    [value_key] = _value_keys(redis.store)

    # (Redis lost it: a restart, or 7 days gone.)
    del redis.store[value_key]
    recorded.clear()
    assert scoring_cache.read(repository, 'route-cells', KEY) == {'cells': [1]}
    assert recorded == [('scoring:route-cells', 'disk', 750.0)]
    assert redis.store[value_key] == path.read_bytes()
    recorded.clear()
    assert scoring_cache.read(repository, 'route-cells', KEY) == {'cells': [1]}
    assert recorded == [('scoring:route-cells', 'redis', 750.0)]


def test_redis_keeps_the_calculations_of_each_workspace_apart(tmp_path, recorded, redis):
    uk, other = _repository(tmp_path, 'UK'), _repository(tmp_path, 'Other')
    scoring_cache.write(uk, 'nns', KEY, {'workspace': 'UK'})
    scoring_cache.write(other, 'nns', KEY, {'workspace': 'Other'})
    assert len(_value_keys(redis.store)) == 2
    for repository in (uk, other):
        (Path(repository.db_path).parent / '.cache' / 'scoring' / 'nns' / f'{KEY}.json.gz').unlink()
    assert scoring_cache.read(uk, 'nns', KEY) == {'workspace': 'UK'}
    assert scoring_cache.read(other, 'nns', KEY) == {'workspace': 'Other'}


def test_a_cache_folder_deleted_leaves_what_redis_kept_of_it_unread(tmp_path, recorded, redis):
    import shutil

    repository = _repository(tmp_path)
    scoring_cache.write(repository, 'nns', KEY, {'value': 1})
    shutil.rmtree(tmp_path / 'UK' / '.cache' / 'scoring')
    assert scoring_cache.read(repository, 'nns', KEY) is None
    # Written again into a new folder: read from Redis again.
    scoring_cache.write(repository, 'nns', KEY, {'value': 2})
    (tmp_path / 'UK' / '.cache' / 'scoring' / 'nns' / f'{KEY}.json.gz').unlink()
    assert scoring_cache.read(repository, 'nns', KEY) == {'value': 2}


def test_python_values_stay_in_their_files_with_the_time_they_took_in_redis(tmp_path, recorded, clock, redis):
    repository = _repository(tmp_path)
    assert scoring_cache.read_object(repository, 'points-loss', KEY) is None
    clock[0] += 90.0
    scoring_cache.write_object(repository, 'points-loss', KEY, {'shares': (1, 2)})
    assert _value_keys(redis.store) == [] and [redis.store[key] for key in _time_keys(redis.store)] == [b'90000.0']
    recorded.clear()
    assert scoring_cache.read_object(repository, 'points-loss', KEY) == {'shares': (1, 2)}
    assert recorded == [('scoring:points-loss', 'disk', 90000.0)]


def test_each_calculation_counts_only_its_own_time(tmp_path, recorded, clock, redis):
    repository = _repository(tmp_path)
    parts = ['a' * 64, 'b' * 64]
    # A map not found, then the parts of its campaigns (all read first), each one drawn after the other.
    assert scoring_cache.read_object(repository, 'points-loss', KEY) is None
    for part in parts:
        clock[0] += 0.5
        assert scoring_cache.read_object(repository, 'points-loss-parts', part) is None
    clock[0] += 9.5
    scoring_cache.write_object(repository, 'points-loss-parts', parts[0], {'part': 0})
    clock[0] += 20.0
    scoring_cache.write_object(repository, 'points-loss-parts', parts[1], {'part': 1})
    clock[0] += 3.0
    scoring_cache.write_object(repository, 'points-loss', KEY, {'map': 1})
    # Each part its own time; the map all of it, its parts included.
    assert recorded == [('scoring:points-loss-parts', 'worked_out', 10000.0),
                        ('scoring:points-loss-parts', 'worked_out', 20000.0),
                        ('scoring:points-loss', 'worked_out', 33500.0)]


def test_a_job_that_keeps_a_calculation_without_reading_it_first_tells_when_it_starts(tmp_path, recorded, clock, redis):
    repository = _repository(tmp_path)
    # Kept by a thread that did not look for it: worked out, the time it took not known.
    scoring_cache.write(repository, 'methodology-impact-maps', KEY, {'maps': []})
    scoring_cache.starting(repository, 'route-comparison', KEY)
    clock[0] += 12.0
    scoring_cache.write(repository, 'route-comparison', KEY, {'route': 1})
    assert recorded == [('scoring:methodology-impact-maps', 'worked_out', 0.0),
                        ('scoring:route-comparison', 'worked_out', 12000.0)]
    assert sorted(redis.store[key] for key in _time_keys(redis.store)) == [b'12000.0']


def test_what_redis_cannot_hold_is_read_from_its_file(tmp_path, monkeypatch, recorded, redis):
    repository = _repository(tmp_path)
    monkeypatch.setattr(shared_cache, 'MAX_BYTES', 10)
    scoring_cache.write(repository, 'nns', KEY, {'rows': list(range(100))})
    assert _value_keys(redis.store) == []
    assert scoring_cache.read(repository, 'nns', KEY) == {'rows': list(range(100))}
    # A value Redis gives that cannot be read: from its file.
    monkeypatch.setattr(shared_cache, 'MAX_BYTES', 48 * 1024 * 1024)
    scoring_cache.write(repository, 'nns', KEY, {'rows': [1]})
    [value_key] = _value_keys(redis.store)
    redis.store[value_key] = b'not gzip'
    recorded.clear()
    assert scoring_cache.read(repository, 'nns', KEY) == {'rows': [1]}
    assert [source for _kind, source, _ms in recorded] == ['disk']
    assert json.loads(gzip.decompress(redis.store[value_key])) == {'rows': [1]}
