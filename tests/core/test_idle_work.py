"""Idle work gives way to the users: it waits at its checkpoints while a user is active, other work never waits."""
import threading

from src.modules.core import idle_work


def test_idle_work_waits_while_users_are_active_and_goes_on_once_they_are_quiet(monkeypatch):
    monkeypatch.setattr(idle_work, '_POLL_SECONDS', 0.01)
    idle = iter([1.0, 5.0, 19.0, 30.0])
    monkeypatch.setattr(idle_work, '_idle_seconds', lambda: next(idle))
    monkeypatch.setattr(idle_work, '_stopping', lambda: False)
    # Work a user asked for never waits.
    assert idle_work.give_way() == 0.0
    with idle_work.idle_work():
        assert idle_work.is_idle_work()
        # Three checks with a user active (1, 5 and 19 s since their last request), then quiet (30 s).
        assert round(idle_work.give_way(), 2) == 0.03
    assert not idle_work.is_idle_work()


def test_idle_work_stops_waiting_when_the_application_shuts_down(monkeypatch):
    monkeypatch.setattr(idle_work, '_POLL_SECONDS', 0.01)
    stopping = threading.Event()
    monkeypatch.setattr(idle_work, '_idle_seconds', lambda: 0.0)
    monkeypatch.setattr(idle_work, '_stopping', stopping.is_set)
    threading.Timer(0.05, stopping.set).start()
    with idle_work.idle_work():
        assert idle_work.give_way() > 0


def test_only_the_marked_thread_gives_way(monkeypatch):
    monkeypatch.setattr(idle_work, '_idle_seconds', lambda: 0.0)
    results = []
    with idle_work.idle_work():
        thread = threading.Thread(target=lambda: results.append(idle_work.give_way()))
        thread.start()
        thread.join(2)
    assert results == [0.0]


def test_work_that_must_not_wait_for_the_users_to_go_gives_way_for_a_while_at_most(monkeypatch):
    monkeypatch.setattr(idle_work, '_POLL_SECONDS', 0.01)
    monkeypatch.setattr(idle_work, '_idle_seconds', lambda: 0.0)
    monkeypatch.setattr(idle_work, '_stopping', lambda: False)
    with idle_work.idle_work():
        # (The fields of the CDRs: a user always active makes them wait 3 checks, then they go on.)
        assert round(idle_work.give_way(0.03), 2) == 0.03


def test_background_threads_run_below_the_requests_of_the_users_on_linux(monkeypatch):
    import os
    import sys
    calls = []
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(os, 'getpriority', lambda _which, _who: 0, raising=False)
    monkeypatch.setattr(os, 'setpriority', lambda which, who, value: calls.append(value), raising=False)
    monkeypatch.setattr(os, 'PRIO_PROCESS', 0, raising=False)
    assert idle_work.lower_thread_priority() and calls == [idle_work.BACKGROUND_NICE]
    monkeypatch.setattr(sys, 'platform', 'darwin')
    assert not idle_work.lower_thread_priority()
