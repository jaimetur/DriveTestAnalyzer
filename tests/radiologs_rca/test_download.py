import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / 'src' / 'modules' / 'radiologs_rca' / 'radiologs_rca_download' / 'radiologs_rca_download.py'
spec = importlib.util.spec_from_file_location('radiologs_rca_download', ROOT)
download = importlib.util.module_from_spec(spec)
spec.loader.exec_module(download)

NAMES = ['BM06-2026-11-19-07-37-26-0000-0006-0000-0000.sqc', 'BM06-2026-11-19-09-01-04-0000-0006-0000-0000.sqc',
         'BM06-2026-11-19-11-04-11-0000-0006-0000-0000.sqc', 'BM02-2026-11-19-09-54-02-0000-0002-0000-0000.sqc',
         'BM02-2026-11-19-11-08-01-0000-0002-0000-0000.sqc', 'BM02-2026-11-19-12-37-34-0000-0002-0000-0000.sqc',
         'notes.txt']


def test_only_the_logfiles_holding_the_failed_calls_are_downloaded():
    wanted = {'2026-11-19-09-01-14-0000-0006-0595-9511-A.mf', '2026-11-19-09-01-14-0000-0006-0595-9511-B.mf',
              '2026-11-19-11-08-11-0000-0002-0562-1277-A.mf'}
    # The .sqc of the same box started last before each log file (the two that matched the calls in the real run).
    assert download.pick(NAMES, wanted) == {'BM06-2026-11-19-09-01-04-0000-0006-0000-0000.sqc',
                                            'BM02-2026-11-19-11-08-01-0000-0002-0000-0000.sqc'}


def test_every_file_when_nothing_is_wanted_or_the_names_cannot_be_read():
    assert download.pick(NAMES, None) == set(NAMES)
    assert download.pick(NAMES, {'call.mf'}) == set(NAMES)
    # A .sqc of another name is always kept; a log file before the first .sqc of its box takes the first one.
    assert download.pick(['odd.sqc', *NAMES], {'2026-11-19-06-00-00-0000-0006-0001-0001-A.mf'}) == {
        'odd.sqc', 'BM06-2026-11-19-07-37-26-0000-0006-0000-0000.sqc'}
