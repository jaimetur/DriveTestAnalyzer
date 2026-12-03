"""A result kept for later is made again only when a function of the application it ran changes."""
from src.modules.core import code_signature, idle_work


def test_a_recording_keeps_the_functions_of_the_application_that_ran_and_matches_while_they_are_the_same():
    with code_signature.recording() as recorded:
        idle_work.is_idle_work()
        sorted([3, 1, 2])  # (A library or builtin is not recorded.)
    signature = recorded.signature()
    assert 'modules/core/idle_work.py::is_idle_work' in signature
    assert all(key.split('::')[0].endswith('.py') for key in signature)
    assert code_signature.matches(signature)
    # One of its functions changed (or is not there any more): the result is made again.
    assert not code_signature.matches({**signature, 'modules/core/idle_work.py::is_idle_work': 'changed'})
    assert not code_signature.matches({**signature, 'modules/core/idle_work.py::removed_function': 'x'})
    # Nothing recorded, or another version when the code could not be recorded.
    assert not code_signature.matches(None) and not code_signature.matches({})
    assert not code_signature.matches({code_signature.VERSION_KEY: 'another version'})


def test_a_function_that_did_not_run_is_not_part_of_the_signature_and_recordings_nest():
    with code_signature.recording() as outer:
        with code_signature.recording() as inner:
            idle_work.is_idle_work()
        idle_work.give_way()
    assert 'modules/core/idle_work.py::give_way' not in inner.signature()
    assert {'modules/core/idle_work.py::is_idle_work', 'modules/core/idle_work.py::give_way'} <= set(outer.signature())


def test_the_digest_ignores_line_numbers():
    source = 'def probe(value):\n    return value + 1\n'
    first, second = {}, {}
    exec(compile(source, 'probe.py', 'exec'), first)
    exec(compile('\n\n\n' + source, 'probe.py', 'exec'), second)
    assert code_signature._code_digest(first['probe'].__code__) == code_signature._code_digest(second['probe'].__code__)
    exec(compile(source.replace('+ 1', '+ 2'), 'probe.py', 'exec'), second)
    assert code_signature._code_digest(first['probe'].__code__) != code_signature._code_digest(second['probe'].__code__)
