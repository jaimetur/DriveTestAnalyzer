"""Ticket #244: the locks of the CDR store hold across the processes of the server, not only across its threads."""
from __future__ import annotations

import subprocess
import sys
import textwrap
import time
from threading import Thread

from src.modules.core.file_locks import FileLock, held_elsewhere, shared_hold


def _hold_in_another_process(code: str, ready) -> subprocess.Popen:
    process = subprocess.Popen([sys.executable, '-c', textwrap.dedent(code)], stdout=subprocess.PIPE, text=True)
    assert process.stdout.readline().strip() == 'held'
    return process


def test_a_lock_held_by_another_process_is_waited_for(tmp_path):
    path = tmp_path / 'locks' / 'copies.lock'
    other = _hold_in_another_process(f'''
        import fcntl, os, sys, time
        os.makedirs({str(path.parent)!r}, exist_ok=True)
        fd = os.open({str(path)!r}, os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        print('held', flush=True)
        time.sleep(0.6)
    ''', None)
    lock = FileLock(path)
    assert not lock.acquire(timeout=0.1)
    started = time.monotonic()
    assert lock.acquire(timeout=5)
    assert time.monotonic() - started < 5
    lock.release()
    other.wait()


def test_a_reentrant_lock_lets_its_thread_take_it_again_and_keeps_other_threads_out(tmp_path):
    lock = FileLock(tmp_path / 'copies.lock')
    seen = []
    with lock:
        with lock:
            thread = Thread(target=lambda: seen.append(lock.acquire(timeout=0.1)))
            thread.start()
            thread.join()
    assert seen == [False]
    # Released by the last release only: another thread takes it now.
    thread = Thread(target=lambda: seen.append(lock.acquire(timeout=1) and (lock.release() or True)))
    thread.start()
    thread.join()
    assert seen == [False, True]


def test_a_hold_is_seen_from_another_process_until_it_ends(tmp_path):
    path = tmp_path / 'hold-7.lock'
    assert not held_elsewhere(path)
    with shared_hold(path):
        with shared_hold(path):
            check = subprocess.run([sys.executable, '-c', textwrap.dedent(f'''
                from src.modules.core.file_locks import held_elsewhere
                print(held_elsewhere({str(path)!r}))
            ''')], capture_output=True, text=True, check=True)
            assert check.stdout.strip() == 'True'
            assert held_elsewhere(path)
    assert not held_elsewhere(path)


def test_a_cdr_table_held_by_a_writer_of_another_process_is_seen_held_by_the_store(tmp_path):
    """The CDR store sees a table held by a writer of a worker process, and keeps its lock files outside the store
    (replace_copies moves the store while it holds the lock of its copies)."""
    from src.modules.cdr import cdr_store
    database = tmp_path / 'UK.db'
    other = subprocess.Popen([sys.executable, '-c', textwrap.dedent(f'''
        import time
        from src.modules.cdr import cdr_store
        from src.modules.core.file_locks import shared_hold
        with shared_hold(cdr_store._hold_file({str(database)!r}, 7)):
            print('held', flush=True)
            time.sleep(30)
    ''')], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline().strip() == 'held'
        assert cdr_store.held(database, 7) and not cdr_store.held(database, 8)
    finally:
        other.kill()
        other.wait()
    assert not cdr_store.held(database, 7)
    assert cdr_store.store_root(database) not in cdr_store._hold_file(database, 7).parents
    with cdr_store.copies_lock(cdr_store.store_root(database)):
        assert not (tmp_path / cdr_store.STORE_FOLDER).exists()
