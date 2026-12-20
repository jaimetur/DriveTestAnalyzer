"""Redis, the memory every process of the server shares (ticket #244, phase 2 of the high-concurrency architecture).

It is optional: the deployment gives it with ``REDIS_URL`` (``redis://host:port/db``); without it each process keeps its
own caches, as before. It only ever holds what can be worked out again from the databases and files (cached results,
progress, notices to the pages, limits per user): Redis can be restarted at any time and loses nothing but time.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import time
from threading import Event, Lock, Thread
from typing import Any, Callable, Iterable

LOGGER = logging.getLogger(__name__)

REDIS_URL_ENV = 'REDIS_URL'
# How long a command waits for Redis before the caller goes on without it.
TIMEOUT_SECONDS = 1.0

_client: Any = None
_client_guard = Lock()


def configured() -> bool:
    """Whether the deployment gives the application a Redis server."""
    return bool(os.environ.get(REDIS_URL_ENV, '').strip())


def client() -> Any:
    """The Redis client of this process (connections pooled by the client itself)."""
    global _client
    if not configured():
        raise RuntimeError('The application has no Redis server (REDIS_URL is not set).')
    with _client_guard:
        if _client is None:
            import redis
            _client = redis.Redis.from_url(os.environ[REDIS_URL_ENV].strip(), socket_timeout=TIMEOUT_SECONDS,
                                           socket_connect_timeout=TIMEOUT_SECONDS, health_check_interval=30)
        return _client


def status() -> dict[str, Any]:
    """Whether Redis is configured and answers, its version and how long it took."""
    if not configured():
        return {'configured': False, 'available': False}
    started = time.monotonic()
    try:
        info = client().info('server')
        return {'configured': True, 'available': True, 'version': str(info.get('redis_version') or ''),
                'milliseconds': round((time.monotonic() - started) * 1000)}
    except Exception as exc:  # noqa: BLE001 - told, never raised: the application goes on without it
        return {'configured': True, 'available': False, 'error': type(exc).__name__,
                'milliseconds': round((time.monotonic() - started) * 1000)}


# Keys of this application in a Redis that others may share.
KEY_PREFIX = 'dta:'
# After a failure Redis is not asked again for this long: a request never waits for a Redis that does not answer.
RETRY_AFTER_SECONDS = 15.0
_unavailable_until = 0.0


def available() -> bool:
    """Whether Redis is configured and has not just failed (see RETRY_AFTER_SECONDS)."""
    return configured() and time.monotonic() >= _unavailable_until


def _failed() -> None:
    global _unavailable_until
    _unavailable_until = time.monotonic() + RETRY_AFTER_SECONDS


def get_json(key: str) -> Any:
    """The value kept under ``key`` (None when there is none, or Redis is not there)."""
    if not available():
        return None
    try:
        raw = client().get(KEY_PREFIX + key)
    except Exception:  # noqa: BLE001 - a cache: without it the caller works the value out
        _failed()
        return None
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def set_json(key: str, value: Any, ttl_seconds: float) -> bool:
    """Keep ``value`` under ``key`` for ``ttl_seconds`` (whether it was kept)."""
    if not available():
        return False
    try:
        client().set(KEY_PREFIX + key, json.dumps(value, default=str, separators=(',', ':')), px=max(1, int(ttl_seconds * 1000)))
        return True
    except Exception:  # noqa: BLE001 - a cache: without it the caller works the value out
        _failed()
        return False


# The largest value kept as it is (a result as served, compressed): larger ones are left to the files of each process.
MAX_BYTES = 48 * 1024 * 1024


def get_bytes(key: str) -> bytes | None:
    """The bytes kept under ``key`` (None when there are none, or Redis is not there)."""
    if not available():
        return None
    try:
        value = client().get(KEY_PREFIX + key)
    except Exception:  # noqa: BLE001 - a cache: without it the caller reads or builds the value
        _failed()
        return None
    return bytes(value) if value is not None else None


def set_bytes(key: str, value: bytes, ttl_seconds: float) -> bool:
    """Keep ``value`` under ``key`` for ``ttl_seconds`` (whether it was kept: not when larger than MAX_BYTES)."""
    if not available() or len(value) > MAX_BYTES:
        return False
    try:
        client().set(KEY_PREFIX + key, value, px=max(1, int(ttl_seconds * 1000)))
        return True
    except Exception:  # noqa: BLE001 - a cache: the value is built again when asked for
        _failed()
        return False


# A lock every process of the server sees (work that one of them does for all, such as building the views of a
# result): taken for a while, given back by whoever holds it (its token), or left to expire if that process died.
_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


def acquire(key: str, ttl_seconds: float) -> str | None:
    """Take the lock ``key`` for ``ttl_seconds``: its token, or None when another process holds it. Without Redis the
    lock is always taken (a token of this process): each process then works on its own, as before."""
    token = f'{origin()}:{time.monotonic_ns()}'
    if not available():
        return token
    try:
        taken = client().set(KEY_PREFIX + 'lock:' + key, token, nx=True, px=max(1, int(ttl_seconds * 1000)))
    except Exception:  # noqa: BLE001 - without Redis each process does its own work
        _failed()
        return token
    return token if taken else None


def release(key: str, token: str) -> None:
    """Give back the lock ``key`` taken with ``token`` (one taken by another process meanwhile is left as it is)."""
    if not available():
        return
    try:
        client().eval(_RELEASE, 1, KEY_PREFIX + 'lock:' + key, token)
    except Exception:  # noqa: BLE001 - it expires on its own
        _failed()


_RENEW = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('pexpire', KEYS[1], ARGV[2]) else return 0 end"


def renew(key: str, token: str, ttl_seconds: float) -> bool:
    """Keep the lock ``key`` ``ttl_seconds`` more, while it is still the one of ``token`` (always, without Redis)."""
    if not available():
        return True
    try:
        return bool(client().eval(_RENEW, 1, KEY_PREFIX + 'lock:' + key, token, max(1, int(ttl_seconds * 1000))))
    except Exception:  # noqa: BLE001 - kept until it expires
        _failed()
        return True


def locked(key: str) -> bool:
    """Whether another process holds the lock ``key`` (False without Redis)."""
    if not available():
        return False
    try:
        return bool(client().exists(KEY_PREFIX + 'lock:' + key))
    except Exception:  # noqa: BLE001
        _failed()
        return False


def increment(key: str, amount: int, ttl_seconds: float) -> int | None:
    """Add ``amount`` to the count every process shares under ``key``, kept ``ttl_seconds`` after the last time: the
    count now, or None without Redis."""
    if not available():
        return None
    try:
        with client().pipeline() as pipe:
            pipe.incrby(KEY_PREFIX + key, int(amount))
            pipe.pexpire(KEY_PREFIX + key, max(1, int(ttl_seconds * 1000)))
            return int(pipe.execute()[0])
    except Exception:  # noqa: BLE001 - each process counts its own
        _failed()
        return None


def delete(*keys: str) -> bool:
    """Forget the values kept under ``keys`` (whether Redis was told)."""
    if not keys or not available():
        return False
    try:
        client().delete(*(KEY_PREFIX + key for key in keys))
        return True
    except Exception:  # noqa: BLE001 - a cache: an entry left expires on its own
        _failed()
        return False


# The version of each workspace every process of the server sees: it changes at every write any of them counts (see
# repository._count_workspace_write), so what one process works out of a workspace and keeps in Redis serves the others,
# and the process itself after a restart, while the workspace stays as it was (kept_reads). A hash holds a random epoch
# and the count: Redis may evict it, and the epoch of the new one never meets values kept under the old one.
VERSION_KEY = 'ws-version:{workspace}'
VERSION_KEEP_SECONDS = 30 * 24 * 3600
_unbumped: set[str] = set()
_unbumped_guard = Lock()


def _version_key(workspace: str) -> str:
    import hashlib
    return KEY_PREFIX + VERSION_KEY.format(workspace=hashlib.sha1(workspace.encode('utf-8')).hexdigest()[:20])


def bump_workspace_version(workspace: str, tables: Iterable[str] = ()) -> bool:
    """Tell every process the workspace changed, and the ``tables`` written (whether Redis was told; one it could not
    tell is told with the next, as a write of any table)."""
    if not configured():
        return False
    with _unbumped_guard:
        waiting = sorted(_unbumped | {workspace})
    if not available():
        with _unbumped_guard:
            _unbumped.add(workspace)
        return False
    try:
        pipe = client().pipeline(transaction=False)
        for name in waiting:
            key = _version_key(name)
            pipe.hsetnx(key, 'epoch', os.urandom(8).hex())
            pipe.hincrby(key, 'n', 1)
            for table in (tables if name == workspace else ('*',)):
                pipe.hincrby(key, 't:' + table, 1)
            pipe.expire(key, VERSION_KEEP_SECONDS)
        pipe.execute()
    except Exception:  # noqa: BLE001 - told with the next one
        _failed()
        with _unbumped_guard:
            _unbumped.add(workspace)
        return False
    with _unbumped_guard:
        _unbumped.difference_update(waiting)
    return True


def workspace_version(workspace: str) -> str | None:
    """The version of the workspace every process sees (None without Redis, or while this process could not tell it
    of a change: what is kept in Redis is then neither read nor kept)."""
    if not available():
        return None
    with _unbumped_guard:
        if _unbumped:
            pending = next(iter(_unbumped))
        else:
            pending = None
    if pending is not None and not bump_workspace_version(pending):
        return None
    key = _version_key(workspace)
    try:
        epoch, count = client().hmget(key, 'epoch', 'n')
        if epoch is None:
            pipe = client().pipeline(transaction=False)
            pipe.hsetnx(key, 'epoch', os.urandom(8).hex())
            pipe.expire(key, VERSION_KEEP_SECONDS)
            pipe.hmget(key, 'epoch', 'n')
            epoch, count = pipe.execute()[-1]
    except Exception:  # noqa: BLE001 - nothing read from Redis then
        _failed()
        return None
    decode = lambda value: value.decode() if isinstance(value, bytes) else str(value or 0)  # noqa: E731
    return f'{decode(epoch)}.{decode(count)}'


def workspace_table_versions(workspace: str) -> tuple[str, dict[str, int]] | None:
    """The epoch of the version of the workspace every process sees and how many writes of each table it counted
    (``*``: writes of tables not known); None as for workspace_version."""
    if workspace_version(workspace) is None:
        return None
    try:
        fields = client().hgetall(_version_key(workspace))
    except Exception:  # noqa: BLE001 - nothing read from Redis then
        _failed()
        return None
    decode = lambda value: value.decode() if isinstance(value, bytes) else str(value)  # noqa: E731
    values = {decode(name): decode(value) for name, value in fields.items()}
    if 'epoch' not in values:
        return None
    return values['epoch'], {name[2:]: int(value) for name, value in values.items() if name.startswith('t:')}


def server_figures() -> dict[str, Any]:
    """What the Redis server holds and how it answers: its memory (used, the most it may use), its keys, the keys it
    evicted for room, and its own count of the keys found and not found since it started."""
    if not available():
        return {}
    try:
        pipe = client().pipeline(transaction=False)
        pipe.info('memory')
        pipe.info('stats')
        pipe.dbsize()
        memory, stats, keys = pipe.execute()
    except Exception:  # noqa: BLE001 - shown without them
        _failed()
        return {}
    hits, misses = int(stats.get('keyspace_hits') or 0), int(stats.get('keyspace_misses') or 0)
    return {'used_bytes': int(memory.get('used_memory') or 0), 'max_bytes': int(memory.get('maxmemory') or 0),
            'keys': int(keys or 0), 'evicted_keys': int(stats.get('evicted_keys') or 0),
            'hits': hits, 'misses': misses,
            'hit_percent': round(hits * 100 / (hits + misses), 1) if hits + misses else None}


# What Redis holds, by kind (the first part of the key): read every CONTENTS_SECONDS at most, since it goes through
# every key (a few thousand: under a second).
CONTENTS_SECONDS = 60
_contents: list[Any] = [0.0, None]


def contents(limit: int = 12) -> list[dict[str, Any]]:
    """The kinds of value Redis holds, largest first: their keys, bytes and how long they are kept (the longest time
    left of any of them, in seconds; ``None`` without an expiry)."""
    now = time.monotonic()
    if _contents[1] is not None and now - _contents[0] < CONTENTS_SECONDS:
        return _contents[1][:limit]
    if not available():
        return []
    groups: dict[str, dict[str, Any]] = {}
    try:
        connection = client()
        keys = [key for key in connection.scan_iter(match=f'{KEY_PREFIX}*', count=1000)]
        for start in range(0, len(keys), 500):
            batch = keys[start:start + 500]
            pipe = connection.pipeline(transaction=False)
            for key in batch:
                pipe.memory_usage(key)
                pipe.ttl(key)
            answers = pipe.execute()
            for index, key in enumerate(batch):
                name = (key.decode(errors='replace') if isinstance(key, bytes) else str(key))[len(KEY_PREFIX):]
                kind = name.split(':', 1)[0]
                group = groups.setdefault(kind, {'kind': kind, 'keys': 0, 'bytes': 0, 'kept_seconds': None})
                group['keys'] += 1
                group['bytes'] += int(answers[2 * index] or 0)
                ttl = int(answers[2 * index + 1] or -1)
                if ttl >= 0:
                    group['kept_seconds'] = max(ttl, group['kept_seconds'] or 0)
    except Exception:  # noqa: BLE001 - shown without them
        _failed()
        return []
    found = sorted(groups.values(), key=lambda item: -item['bytes'])
    _contents[:] = [now, found]
    return found[:limit]


# Notices between the processes of the server (phase 6 of the high-concurrency architecture): one channel, each notice a
# small JSON object with its kind, the process that sent it and when. Every process that subscribes gets the notices of
# the others (never its own), from a thread of its own that reconnects by itself; without Redis nothing is sent and each
# process keeps what it knows, as before.
NOTICES_CHANNEL = 'notices'
_handlers: list[Callable[[dict[str, Any]], None]] = []
_listening_callbacks: list[Callable[[], None]] = []
_listener_pid = 0
_listener_ready = Event()


def origin() -> str:
    """This process, as notices name it."""
    return f'{socket.gethostname()}:{os.getpid()}'


def publish(kind: str, **fields: Any) -> bool:
    """Tell the other processes of the server about ``kind`` (whether Redis took the notice)."""
    if not available():
        return False
    notice = {'kind': kind, 'origin': origin(), 'sent_at': time.time(), **fields}
    try:
        client().publish(KEY_PREFIX + NOTICES_CHANNEL, json.dumps(notice, default=str, separators=(',', ':')))
        return True
    except Exception:  # noqa: BLE001 - a notice: the other processes still find out at their next check
        _failed()
        return False


def subscribe(handler: Callable[[dict[str, Any]], None]) -> bool:
    """Call ``handler(notice)`` for every notice another process publishes (whether Redis is there to listen to)."""
    global _listener_pid
    if not configured():
        return False
    with _client_guard:
        if handler not in _handlers:
            _handlers.append(handler)
        if _listener_pid != os.getpid():
            _listener_pid = os.getpid()
            _listener_ready.clear()
            Thread(target=_listen, name='dta-redis-notices', daemon=True).start()
    return True


def on_listening(callback: Callable[[], None]) -> None:
    """Call ``callback()`` each time this process starts listening to the notices (and again after Redis was away, when
    notices may have been missed)."""
    with _client_guard:
        if callback not in _listening_callbacks:
            _listening_callbacks.append(callback)


def unsubscribe(handler: Callable[[dict[str, Any]], None]) -> None:
    with _client_guard:
        if handler in _handlers:
            _handlers.remove(handler)


def listening(timeout: float = 0.0) -> bool:
    """Whether the thread of this process listens to the notices (waiting up to ``timeout`` seconds for it)."""
    return _listener_ready.wait(timeout) if timeout else _listener_ready.is_set()


def _listen() -> None:
    pid = os.getpid()
    pause = 0.5
    while _listener_pid == pid:
        pubsub = None
        try:
            pubsub = client().pubsub(ignore_subscribe_messages=True)
            pubsub.subscribe(KEY_PREFIX + NOTICES_CHANNEL)
            # (Subscribed once Redis confirms it: a notice sent from then on is heard.)
            while _listener_pid == pid and not pubsub.subscribed:
                pubsub.get_message(timeout=0.2)
            for callback in list(_listening_callbacks):
                try:
                    callback()
                except Exception:  # noqa: BLE001
                    LOGGER.exception('A callback of the Redis notices failed')
            _listener_ready.set()
            pause = 0.5
            while _listener_pid == pid:
                message = pubsub.get_message(timeout=1.0)
                if not message or message.get('type') != 'message':
                    continue
                try:
                    notice = json.loads(message['data'])
                except (TypeError, ValueError):
                    continue
                if not isinstance(notice, dict) or notice.get('origin') == origin():
                    continue
                for handler in list(_handlers):
                    try:
                        handler(notice)
                    except Exception:  # noqa: BLE001 - one handler that fails leaves the others their notice
                        LOGGER.exception('A handler of the Redis notices failed (%s)', notice.get('kind'))
        except Exception as exc:  # noqa: BLE001 - Redis away: listen again once it is back
            _listener_ready.clear()
            LOGGER.debug('Redis notices not heard (%s); listening again in %.1f s', type(exc).__name__, pause)
            time.sleep(pause)
            pause = min(15.0, pause * 2)
        finally:
            if pubsub is not None:
                try:
                    pubsub.close()
                except Exception:  # noqa: BLE001
                    pass


def close() -> None:
    global _client, _listener_pid
    with _client_guard:
        _listener_pid = 0
        _listener_ready.clear()
        if _client is not None:
            try:
                _client.close()
            finally:
                _client = None
