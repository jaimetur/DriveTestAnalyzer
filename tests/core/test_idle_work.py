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
