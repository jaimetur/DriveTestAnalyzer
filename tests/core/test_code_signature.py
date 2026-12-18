"""A result kept for later is made again only when a function of the application it ran changes."""
import json
import os
import subprocess
import sys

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


def test_a_process_just_started_finds_the_same_code_another_process_recorded():
    """The reports generated in advance run in a process of their own each time: with another digest in each process,
    nothing kept was ever used again and every PPT was generated over and over."""
    script = (
        'import json, sys\n'
        'from src.modules.core import code_signature\n'
        'if sys.argv[1] == "record":\n'
        '    from src.modules.ppt_designer import ppt_retention\n'
        '    from src.modules.reporting import bundle_report_templates\n'
        '    files = ("modules/ppt_designer/ppt_retention.py", "modules/reporting/bundle_report_templates.py")\n'
        '    print(json.dumps({f"{name}::{function}": digest for name in files\n'
        '                      for function, digest in code_signature._index_file(name).items()}))\n'
        'else:\n'
        # (Its modules are not imported yet in this process.)
        '    assert "src.modules.ppt_designer.ppt_retention" not in sys.modules\n'
        '    print(json.dumps(code_signature.matches(json.load(sys.stdin))))\n')

    def run(mode, seed, given=''):
        done = subprocess.run([sys.executable, '-c', script, mode], input=given, capture_output=True, text=True,
                              cwd=code_signature.SOURCE_ROOT.parent, env={**os.environ, 'PYTHONHASHSEED': seed}, timeout=120)
        assert done.returncode == 0, done.stderr
        return done.stdout.strip().splitlines()[-1]

    recorded = run('record', '1')
    assert len(json.loads(recorded)) > 100
    assert run('match', '2', recorded) == 'true'


def test_the_digest_still_tells_the_values_of_a_set_apart():
    def digest(values):
        scope = {}
        exec(compile(f'def probe(value):\n    return value in {values}\n', 'probe.py', 'exec'), scope)
        return code_signature._code_digest(scope['probe'].__code__)

    assert digest("{'a', 'b'}") == digest("{'a', 'b'}") != digest("{'a', 'c'}")
