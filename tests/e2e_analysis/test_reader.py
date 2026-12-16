"""E2E Analysis reads only the tests of a selection: the index of each CDR, kept for every process, and their fields."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import src.DriveTestAnalyzer as core
from src.modules.cdr import cdr_store
from src.modules.core import request_metrics
from src.modules.core.repository import local_now_iso
from src.modules.e2e_analysis import e2e_analysis, performance, reader


@pytest.fixture(autouse=True)
def plenty_of_disk_space(monkeypatch):
    monkeypatch.setattr(cdr_store, 'free_space', lambda path: 1024 ** 4)
    monkeypatch.setattr(performance, '_index_key', None)
    reader._opened.clear()


def sample_tests(count: int, seed: int) -> pd.DataFrame:
    random = np.random.default_rng(seed)
    pick = lambda values: random.choice(np.asarray(values, dtype=object), count)  # noqa: E731
    return pd.DataFrame({
        'JOIN_ID': [f'J{seed}-{index}' for index in range(count)], 'Operator': pick(['EE', 'O2 (UK)', '3', None]),
        'Campaign': pick(['UK_Q2_2026', 'UK_Q3_2026']), 'city': pick(['London', 'Leeds', '', None]),
        'Test_Name': pick(['FDFS HTTP DL ST', 'FDFS HTTP UL ST']), 'Type_of_Test': pick(['HTTP', 'Ping']),
        'Test_Start_Time': pd.date_range('2026-06-01', periods=count, freq='7h').strftime('%Y-%m-%d %H:%M:%S'),
        'LTE_Carriers': random.integers(1, 5, count), 'Mean_Data_Rate': random.normal(80, 30, count).round(3),
        'Transfer_Duration': pick([3, 2.5, None]), 'NR_PCell_SINR_Avg': random.normal(12, 9, count).round(2),
        'TMA_PCG_ME': pick(['cPCG01', 'cPCG02', None]), 'TMA_PCG_DL_TCP_Segments': random.integers(0, 90, count),
        'TMA_PCG_RTX_DL_TCP_Segments': random.integers(0, 5, count), 'TMA_AMF_Handovers': random.integers(0, 4, count)})


def copied(tmp_path, name: str, rows: pd.DataFrame, mode: str = 'NSA') -> int:
    source = tmp_path / name
    source.write_text(name, encoding='utf-8')
    dataset_id, _ = core.repository.add_dataset(name, str(source), 'super')
    core.repository.replace_dataset_rows(dataset_id, rows)
    core.repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind='data', nr_mode=mode,
                                           row_count=len(rows), column_count=len(rows.columns), processed_at=local_now_iso())
    core.repository.set_workspace_state(cdr_store.ONLY_COPIES_STATE_KEY, '1')
    repository = core.Repository(core.active_workspace.database_path, global_db_path=core.repository.global_db_path)
    cdr_store.start_store_sync(repository, lambda run: run(), lambda: cdr_store.included_cdrs(repository))
    assert dataset_id in cdr_store.shadow_ids(core.repository.db_path)
    return dataset_id


def expected(frames: list[tuple[pd.DataFrame, str]], selection: performance.Selection) -> list[str]:
    """The tests of a selection, worked out row by row."""
    found = []
    for frame, mode in reversed(frames):  # (The newest CDR first.)
        for row in frame.to_dict('records'):
            if mode == 'SA' and row['Operator'] == '3':
                continue  # The workspace leaves Three SA out.
            fields = {**row, 'NR Mode': mode}
            if any(values and (pd.isna(fields[field]) or str(fields[field]) not in values) for field, values in selection.filters.items()):
                continue
            if selection.sinr is not None and not row['NR_PCell_SINR_Avg'] >= selection.sinr:
                continue
            if selection.handovers is not None and not row['TMA_AMF_Handovers'] >= selection.handovers:
                continue
            if selection.start and not row['Test_Start_Time'][:10] >= str(selection.start):
                continue
            found.append(row['JOIN_ID'])
    return found


@pytest.mark.parametrize('selection', [
    {}, {'filters': {'Campaign': ['UK_Q3_2026']}}, {'filters': {'city': ['London'], 'NR Mode': ['SA']}},
    {'filters': {'Operator': ['EE', '3'], 'LTE_Carriers': ['2', '3']}, 'sinr': 10}, {'handovers': 2, 'start': '2026-07-15'},
    {'filters': {'city': ['Nowhere']}}])
def test_a_selection_reads_its_tests_and_nothing_else(client, tmp_path, selection):
    frames = [(sample_tests(1500, 1), 'NSA'), (sample_tests(40, 2), 'SA')]
    for position, (frame, mode) in enumerate(frames):
        copied(tmp_path, f'cdr{position}.csv', frame, mode)
    chosen = performance.Selection(**selection)
    data, counts, coverage = performance.load(core.repository, chosen)
    tests = performance.complete(core.repository, data)
    wanted = expected(frames, chosen)
    assert tests.JOIN_ID.tolist() == wanted and counts['CDR'] == len(wanted)
    rows = pd.concat([frame for frame, _mode in frames]).set_index('JOIN_ID').loc[wanted]
    assert data.Mean_Data_Rate.tolist() == rows.Mean_Data_Rate.tolist()
    assert coverage['Transfer_Duration'] == rows.Transfer_Duration.notna().sum()
    assert tests.Test_Start_Time.tolist() == rows.Test_Start_Time.tolist() and tests.LTE_Carriers.tolist() == rows.LTE_Carriers.tolist()
    # One page of tests, read with only the measure of its chart.
    few, _, _ = performance.load(core.repository, chosen, kpis=['Mean_Data_Rate'])
    page = performance.complete(core.repository, few.iloc[5:9], kpis=True)
    assert page.JOIN_ID.tolist() == wanted[5:9]
    pd.testing.assert_frame_equal(page[list(performance.KPI)].astype(float), data.iloc[5:9][list(performance.KPI)].astype(float))


def test_the_index_of_a_cdr_is_kept_for_every_process_and_made_again_only_when_it_changes(client, tmp_path, monkeypatch):
    first, second = copied(tmp_path, 'a.csv', sample_tests(300, 1)), copied(tmp_path, 'b.csv', sample_tests(300, 2))
    built = []
    build = reader._build
    monkeypatch.setattr(reader, '_build', lambda tests, fields: built.append(tests.cdr['id']) or build(tests, fields))

    def open_again():
        # (As another process of the server, which has nothing opened.)
        reader._opened.clear()
        monkeypatch.setattr(performance, '_index_key', None)
        return performance.filter_index(core.repository, e2e_analysis.data_fingerprint(core.repository))

    assert len(open_again()) == 2 and sorted(built) == [first, second]
    assert len(open_again()) == 2 and len(built) == 2
    manifest = cdr_store.manifest_file(cdr_store.store_root(core.repository.db_path), 'data', first)
    manifest.write_text(manifest.read_text(encoding='utf-8') + ' ', encoding='utf-8')
    open_again()
    assert built[2:] == [first]
    # The files of its former index are gone.
    folder = reader._folder(core.repository)
    assert len({file.name.split('.')[0] for file in folder.iterdir()}) == 2


def test_the_choices_of_a_filter_follow_the_others(client, tmp_path):
    frame = sample_tests(800, 3)
    copied(tmp_path, 'a.csv', frame)
    fingerprint = e2e_analysis.data_fingerprint(core.repository)
    chosen = performance.Selection(filters={'city': ['London'], 'Operator': ['EE']})
    choices = performance.filter_choices(core.repository, chosen, fingerprint)
    both = frame[(frame.city == 'London') & (frame.Operator == 'EE')]
    assert choices['TMA_PCG_ME'] == sorted(both.TMA_PCG_ME.dropna().unique())
    # A chosen filter still offers its other values.
    assert choices['city'] == ['Leeds', 'London'] and 'O2' in ' '.join(choices['Operator'])
    everything = performance.load(core.repository, performance.Selection(), True)
    assert everything['tests_by_type'] == {'HTTP': ['FDFS HTTP DL ST', 'FDFS HTTP UL ST'], 'Ping': ['FDFS HTTP DL ST', 'FDFS HTTP UL ST']}


def test_the_alarms_tell_the_calculations_of_the_module_from_its_clicks():
    kind = lambda action: request_metrics.category(f'POST /api/e2e-analysis/performance/{action}')  # noqa: E731
    assert [kind(action) for action in ('view', 'facets')] == ['analytical'] * 2
    assert [kind(action) for action in ('samples', 'detail', 'series', 'chart')] == ['interactive'] * 4
    assert [kind(action) for action in ('csv', 'preview', 'export')] == ['heavy'] * 3
    assert request_metrics.category('GET /api/e2e-analysis/panels') == 'analytical'
    assert request_metrics.category('GET /e2e-analysis') == request_metrics.category('GET /api/e2e-analysis/options') == 'interactive'
