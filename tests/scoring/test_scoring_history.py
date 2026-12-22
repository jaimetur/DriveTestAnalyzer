"""Scoring History: the KPI components of every CDR per day and area, and the scoring calculated from them."""
from __future__ import annotations

import json
import random
from pathlib import Path

import pandas as pd
import pytest

from src.modules.scoring import saved_scorings, scoring, scoring_history
from src.modules.core.repository import Repository, local_now_iso
from tests.support.scoring_fixtures import load_initial_scoring_configuration

OPERATORS = ('EE', 'Vodafone UK', 'Three UK')
PLACES = (('London', 'South', 'C1'), ('Leeds', 'North', 'C2'), ('Glasgow', 'North', 'C3'))
DAYS = ('2026-07-06 10:00:00', '2026-07-07 11:00:00', '2026-07-15 09:30:00')


def _base(generator, operator, place, day):
    city, region, cluster = place
    return {'Operator': operator, 'Campaign': '2026-Q3', 'G_Level_1': 'Drive',
            'G_Level_2': generator.choice(['City', 'Connectionroad']), 'City': city, 'Region': region,
            'Cluster': cluster, 'Vendor': generator.choice(['Nokia', 'Ericsson']), 'Event_Start_Time': day}


def _rows(kind: str, seed: int = 3) -> pd.DataFrame:
    generator = random.Random(seed)
    rows = []
    for operator in OPERATORS:
        for place in PLACES:
            for day in DAYS:
                for _ in range(12):
                    row = _base(generator, operator, place, day)
                    if kind == 'voice':
                        row.update({'Session_Type': generator.choice(['CALL', 'MultiRAB CALL', 'WhatsApp CALL']),
                                    'Call_Status': generator.choice(['Completed'] * 8 + ['Dropped', 'Failed']),
                                    'Call_Setup_Time': round(generator.uniform(1, 14), 2),
                                    'Disturbed_and_Impaired_Call': generator.choice(['Yes', None, None]),
                                    'Test_Status': generator.choice(['Successful', 'Failed'])})
                    elif kind == 'speech':
                        row.update({'Session_Type': generator.choice(['CALL', 'MultiRAB CALL', 'WhatsApp CALL']),
                                    'LQ': generator.choice([None, round(generator.uniform(1, 4.8), 2)])})
                    else:
                        test = generator.choice(['FDFS DL', 'FDFS UL', 'FDTT DL', 'UDP UL', 'httpBrowser',
                                                 'VideoStreaming', 'Interactivity'])
                        row.update({'Test_Result': generator.choice(['Completed'] * 5 + ['Failed'])})
                        if test.startswith(('FDFS', 'FDTT', 'UDP')):
                            row.update({'Test_Name': test, 'Transfer_Duration': round(generator.uniform(1, 20), 2),
                                        'Mean_Data_Rate': round(generator.uniform(1, 800), 2)})
                        elif test == 'httpBrowser':
                            row.update({'Type_of_Test': test, 'http_Browser_Transferred_Bytes': generator.choice([10, 1000000]),
                                        'http_Browser_1MB_Reached_Duration': generator.randint(500, 9000)})
                        elif test == 'VideoStreaming':
                            row.update({'Type_of_Test': test, 'VideoStream_Time_to_First_Picture': generator.randint(1, 20),
                                        'Irritating_Video_Playout': generator.choice(['No', None])})
                        else:
                            row.update({'Type_of_Test': test, 'Packets_Lost': generator.randint(0, 3),
                                        'Packets_Discarded': generator.choice([None, 1]), 'Packets_Corrupted': 1.5,
                                        'Packets_Not_Sent': 0, 'Packets_Sent': 100,
                                        'Interactivity_RTT_Median': round(generator.uniform(15, 80), 1)})
                    rows.append(row)
    return pd.DataFrame(rows)


def _add_cdr(repository: Repository, tmp_path: Path, kind: str, name: str | None = None) -> int:
    name = name or f'NetCheck_UK_CDR_{kind.title()}_2026_Q3.xlsx'
    frame = _rows(kind)
    source = tmp_path / name
    source.write_text(f'{kind} source', encoding='utf-8')
    dataset_id, _created = repository.add_dataset(name, str(source), 'super')
    repository.replace_dataset_rows(dataset_id, frame)
    repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind=kind, nr_mode='NSA',
                                      row_count=len(frame), column_count=len(frame.columns), processed_at=local_now_iso())
    return dataset_id


@pytest.fixture
def history_repository(tmp_path):
    repository = Repository(tmp_path / 'workspace.db', global_db_path=tmp_path / 'global.db')
    repository.initialize()
    repository.replace_scoring_configuration(load_initial_scoring_configuration())
    ids = [_add_cdr(repository, tmp_path, kind) for kind in ('data', 'voice', 'speech')]
    return repository, ids, repository.get_scoring_profile()['configuration']


def _by_rows(repository, ids, levels, configuration, context_filters=None, time_split=None):
    sources, _campaigns, _fingerprint = saved_scorings._source_snapshot(repository, ids)
    for source in sources:
        source['levels'] = [*levels, *(scoring.START_TIME_COLUMNS if time_split else ())]
    frames = saved_scorings._load_source_frames(repository, sources, lambda *args: None, scoring.load_input_columns,
                                              context_filters or {})
    return scoring.calculate_scoring(frames, levels, baseline_operator='EE', configuration=configuration,
                                     time_split=time_split)


def _assert_same(rows_result, history_result):
    for part, fields in (('scoring', ('value', 'sample_count', 'weighted_points')), ('global_kpis', ('value', 'sample_count')),
                         ('totals', ('weighted_points', 'max_points'))):
        def key(row):
            return tuple(sorted((name, str(value)) for name, value in row.items()
                                if name in {'campaign', 'operator', 'vendor', 'region', 'cluster', 'city', 'environment',
                                            'kpi_code', 'category', 'dataset_type'}))
        left = {key(row): row for row in rows_result[part]}
        right = {key(row): row for row in history_result[part]}
        assert set(left) == set(right), part
        for row_key, row in left.items():
            for field in fields:
                expected, actual = row.get(field), right[row_key].get(field)
                if expected is None or actual is None:
                    assert expected is None and actual is None, (part, field, row_key)
                else:
                    assert actual == pytest.approx(expected, rel=1e-9, abs=1e-9), (part, field, row_key)
    assert sorted(rows_result['warnings']) == sorted(history_result['warnings'])


def test_the_history_gives_the_medians_and_percentiles_of_the_tests_exactly():
    generator = random.Random(5)
    for size in (1, 2, 3, 10, 11, 502):
        # (Repeated values, zero and negative ones too, spread over several groups of the history.)
        values = pd.Series([generator.choice([0.0, -3.25, 7.1, generator.uniform(0.5, 900)]) for _ in range(size)])
        groups = pd.DataFrame({'day': [str(index % 4) for index in range(size)]})
        for operation, quantile in (('MEDIAN', 0.5), ('PCT90', 0.9)):
            parts = scoring_history._term_frame(pd.DataFrame({'Mean_Data_Rate': values}), operation, 'Mean_Data_Rate', 't')
            merged = {}
            for components in scoring_history._group_components(parts, groups).values():
                scoring_history.merge_components(merged, json.loads(json.dumps(components)))
            value, count = scoring_history._term_value(merged, operation, 'Mean_Data_Rate', 't')
            assert count == size and value == pytest.approx(values.quantile(quantile), rel=1e-13, abs=1e-13)


@pytest.mark.parametrize('levels, context_filters, time_split', [
    (['Operator', 'Campaign'], None, None),
    (['Operator', 'Vendor', 'Campaign'], None, None),
    (['Operator', 'Region', 'Cluster'], None, None),
    (['Operator', 'City'], {'City': ['London', 'leeds']}, None),
    (['Operator', 'Campaign'], {'Region': ['North']}, 'Weekly'),
    (['Operator', 'Campaign'], None, 'Daily'),
    (['Operator', 'Dataset Type'], None, None),
])
def test_the_history_scores_as_the_rows_of_the_cdrs(history_repository, levels, context_filters, time_split):
    repository, ids, configuration = history_repository
    assert scoring_history.sync_history(repository) == {'indexed': 3}
    assert scoring_history.history_covers(repository, ids, levels, configuration, context_filters or {})
    by_rows = _by_rows(repository, ids, levels, configuration, context_filters, time_split)
    from_history = scoring_history.calculate_scoring_from_history(
        repository, ids, levels, configuration=configuration, context_filters=context_filters, time_split=time_split)
    assert by_rows['scoring'] and from_history['source'] == 'history'
    _assert_same(by_rows, from_history)


def test_a_cdr_is_identified_by_its_file_and_processing_not_its_name(history_repository, tmp_path):
    repository, ids, configuration = history_repository
    scoring_history.sync_history(repository)
    data_id = ids[0]
    # A new name keeps the history: the CDR is identified by the SHA-256 of its file.
    with repository.connection() as connection:
        connection.execute('UPDATE datasets SET file_name = ? WHERE id = ?', ('Renamed data CDR.xlsx', data_id))
    changed, _metrics = scoring_history.history_changes(repository)
    assert changed == []
    # Processing it again replaces the history of its former processing.
    with repository.connection() as connection:
        old_keys = {row[0] for row in connection.execute('SELECT source_key FROM scoring_history_sources').fetchall()}
    repository.update_dataset_profile(data_id, processed_at=local_now_iso() + 'x')
    assert scoring_history.sync_history(repository) == {'indexed': 1}
    with repository.connection() as connection:
        keys = {row[0] for row in connection.execute('SELECT source_key FROM scoring_history_sources').fetchall()}
        sources = connection.execute('SELECT COUNT(*) FROM scoring_history_sources').fetchone()[0]
    assert sources == 3 and len(keys - old_keys) == 1
    # A deleted CDR keeps its history.
    repository.delete_dataset(ids[2])
    scoring_history.sync_history(repository)
    with repository.connection() as connection:
        assert connection.execute('SELECT COUNT(*) FROM scoring_history_sources').fetchone()[0] == 3
    # A split the history does not keep reads the rows of the CDRs.
    assert not scoring_history.history_covers(repository, ids[:2], ['Operator', 'Unknown level'], configuration)


def test_a_job_is_calculated_from_the_history_and_gets_its_points_lost_map(history_repository):
    repository, ids, _configuration = history_repository
    scoring_history.sync_history(repository)
    job, cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    assert not cached
    finished = saved_scorings.calculate_saved_scoring(repository, job['id'])
    assert finished['status'] == 'completed'
    result = finished['result']
    assert result['source'] == 'history' and result['scoring']
    # The Points Lost Map is added from the rows of the tests once the scores are saved.
    assert 'pending' not in result['points_loss'] and 'shares' in result['points_loss']
    assert finished['message'] == 'Scoring tables, GAP analysis and Points Lost Map are ready'
    # Without the history the same job reads the rows, with the same scores.
    by_rows = _by_rows(repository, ids, ['Operator', 'Campaign'], result['configuration'])
    _assert_same(by_rows, result)


def test_the_points_lost_map_of_a_result_from_the_history_is_a_job_of_its_own(history_repository):
    repository, ids, _configuration = history_repository
    scoring_history.sync_history(repository)
    saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    submitted = []
    finished = saved_scorings.calculate_saved_scoring(repository, saved['id'], submitted.append)
    # The scores are ready at once; the map waits in its own job, shown among the background tasks.
    assert finished['status'] == 'completed' and finished['result']['points_loss'] == {'version': 2, 'pending': True}
    [task] = saved_scorings.points_loss_tasks(repository.db_path)
    assert task['label'] == f"Points Lost Map #{saved['id']}" and task['status'] == 'queued'
    [job] = submitted
    assert saved_scorings.is_saved_scoring_work(job, (), saved['id']) and not saved_scorings.is_saved_scoring_work(job, (), 0)
    job()
    result = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)['result']
    assert 'pending' not in result['points_loss'] and 'shares' in result['points_loss']
    assert saved_scorings.points_loss_tasks(repository.db_path) == []


def test_queued_work_of_the_saved_scoring_being_looked_at_goes_first():
    from threading import Event
    from src.modules.core.background_scheduler import BackgroundTaskScheduler

    scheduler = BackgroundTaskScheduler(max_workers=1)
    release, order = Event(), []
    scheduler.submit_ordered(release.wait, workspace_key='w', priority=(0, 0))
    futures = [scheduler.submit_ordered(order.append, name, workspace_key='w', priority=(4, 0, 0))
               for name in ('first', 'second', 'selected')]
    assert scheduler.promote(lambda _callback, args: args == ('selected',), (4, -1, -1)) == 1
    release.set()
    for future in futures:
        future.result(timeout=5)
    scheduler.shutdown()
    assert order == ['selected', 'first', 'second']


def test_a_city_without_measurements_in_the_filtered_campaigns_is_left_out_of_the_area_summary(history_repository):
    repository, ids, configuration = history_repository
    scoring_history.sync_history(repository)
    filters = {'Campaign': ['2026-Q3']}
    # A city of the area summary the filtered campaigns never measured gives no rows instead of failing the scoring.
    result = scoring_history.calculate_scoring_from_history(repository, ids, ['Operator'], configuration=configuration,
                                                            context_filters=filters, cities=['Madrid'])
    assert result['scoring'] == []
    from src.modules.scoring.scoring_area_summary import calculate_area_summary_from_history

    def calculate(levels, *, time_split=None, cities=None):
        return scoring_history.calculate_scoring_from_history(repository, ids, levels, configuration=configuration,
                                                              context_filters=filters, time_split=time_split, cities=cities)
    summary = calculate_area_summary_from_history(
        calculate, ['Operator'], {'breakdown': 'Region', 'cities': ['Madrid'], 'time_split': 'Monthly'})
    assert 'National & Country Areas Trends: the selected CDRs have no Madrid measurements.' in summary['warnings']
    # A filter that leaves a CDR type without rows still fails the scoring.
    with pytest.raises(ValueError, match='no matching processed rows'):
        scoring_history.calculate_scoring_from_history(repository, ids, ['Operator'], configuration=configuration,
                                                       context_filters={'Campaign': ['2025-Q1']})


def test_the_points_lost_map_job_reports_its_step_and_progress(history_repository, monkeypatch):
    repository, ids, _configuration = history_repository
    scoring_history.sync_history(repository)
    saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    submitted = []
    saved_scorings.calculate_saved_scoring(repository, saved['id'], submitted.append)
    reports = []
    complete = saved_scorings._complete_points_loss

    def recorded(*args, **kwargs):
        report = args[-1]
        return complete(*args[:-1], lambda value, step: (reports.append((value, step)), report(value, step)))
    monkeypatch.setattr(saved_scorings, '_complete_points_loss', recorded)
    [job] = submitted
    job()
    values = [value for value, _step in reports]
    steps = [step for _value, step in reports]
    # The CDRs read, then the KPIs mapped CDR type by CDR type, then the boundaries and the save.
    assert steps[0] == f'Reading the rows of the tests: CDR 1 of {len(ids)}'
    assert any(step.startswith('Mapping the Data tests: KPI 1 of ') for step in steps)
    assert steps[-2:] == ['Adding the area boundaries', 'Saving the map']
    assert values == sorted(values) and values[-1] == 99


def _points_loss_inputs_of(repository, ids):
    saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    saved_scoring = saved_scorings.get_saved_scoring(repository, saved['id'], include_internal_snapshot=True)
    sources, _campaigns, _fingerprint = saved_scorings._source_snapshot(repository, ids, expected_nr_mode='NSA')
    configuration = saved_scorings.validate_scoring_configuration(saved_scoring['configuration'])
    return saved_scoring, sources, configuration, saved_scoring.get('context_filters', {})


def test_the_points_lost_map_drawn_apart_is_the_one_drawn_in_the_application(history_repository, monkeypatch):
    import subprocess

    repository, ids, _configuration = history_repository
    saved_scoring, sources, configuration, filters = _points_loss_inputs_of(repository, ids)
    steps = []
    processes = []
    popen = subprocess.Popen

    def recorded(*args, **kwargs):
        processes.append(popen(*args, **kwargs))
        return processes[-1]
    monkeypatch.setattr(subprocess, 'Popen', recorded)
    apart = saved_scorings._draw_points_loss_apart(repository, saved_scoring, [dict(source) for source in sources],
                                                  configuration, filters, lambda value, step: steps.append(step))
    here = saved_scorings.draw_points_loss(repository, saved_scoring, [dict(source) for source in sources], configuration,
                                          filters, saved_scorings._scoring_engine())
    # The Data tests in one process, the Voice and Speech tests in another, put together: the same map.
    assert len(processes) == 2
    assert saved_scorings._serialize_result_value(apart) == saved_scorings._serialize_result_value(here)
    assert apart['shares'] and any(step.startswith('Mapping the Data tests: KPI ') for step in steps)


def test_the_points_lost_map_put_together_by_cdr_type_is_the_one_drawn_at_once(history_repository):
    from src.modules.scoring import scoring_points_loss

    repository, ids, _configuration = history_repository
    saved_scoring, sources, configuration, filters = _points_loss_inputs_of(repository, ids)
    for source in sources:
        source['levels'] = list(saved_scoring['levels'])
    frames = saved_scorings._load_source_frames(repository, [dict(source) for source in sources], lambda *args: None,
                                               scoring.load_input_columns, filters)
    options = saved_scorings._engine_kwargs(repository, saved_scoring, configuration, scoring.calculate_scoring)
    arguments = dict(configuration=configuration, operator_mappings=options.get('operator_mappings'),
                     map_areas=options.get('map_areas'))
    expected = scoring.calculate_points_loss(frames, saved_scoring['levels'], **arguments)
    # Each CDR type worked out apart (its points sent to another process), put together in their order.
    parts = [part for kind in frames for part in scoring.points_loss_parts({kind: frames[kind]}, saved_scoring['levels'],
                                                                           **arguments)]
    for part in parts:
        scoring_points_loss.compact_contribution(part['places'])
    assert len(parts) == 3
    together = scoring.points_loss_document(parts, options.get('map_areas'))
    assert saved_scorings._serialize_result_value(together) == saved_scorings._serialize_result_value(expected)


def test_the_points_lost_map_reads_each_cdr_type_from_the_copies_with_the_same_rows_and_map(history_repository):
    from src.modules.cdr import cdr_store

    repository, ids, _configuration = history_repository
    assert cdr_store.start_store_sync(repository, lambda run: run(), lambda: cdr_store.included_cdrs(repository))['status'] == 'ready'
    saved_scoring, sources, configuration, filters = _points_loss_inputs_of(repository, ids)
    for source in sources:
        source['levels'] = list(saved_scoring['levels'])
    by_rows = saved_scorings._load_source_frames(repository, [dict(source) for source in sources], lambda *args: None,
                                                scoring.load_input_columns, filters)
    by_type = saved_scorings._load_source_frames(repository, [dict(source) for source in sources], lambda *args: None,
                                                scoring.load_input_columns, filters, columnar=True)
    # The same rows and values, the text as Categoricals.
    assert set(by_type) == set(by_rows)
    assert any(isinstance(dtype, pd.CategoricalDtype) for frame in by_type.values() for dtype in frame.dtypes)
    for kind, frame in by_rows.items():
        assert list(by_type[kind].columns) == list(frame.columns)
        for column in frame.columns:
            expected, actual = frame[column], by_type[kind][column]
            if isinstance(actual.dtype, pd.CategoricalDtype):
                # (The values: the rows give text as object, or as the str dtype of pandas 3.)
                actual = actual.astype(object).where(actual.notna(), None)
                expected = expected.astype(object).where(expected.notna(), None)
            pd.testing.assert_series_equal(actual, expected, check_exact=True)
    options = saved_scorings._engine_kwargs(repository, saved_scoring, configuration, scoring.calculate_scoring)
    expected = scoring.calculate_points_loss(by_rows, saved_scoring['levels'], configuration=configuration,
                                             operator_mappings=options.get('operator_mappings'),
                                             map_areas=options.get('map_areas'))
    drawn = saved_scorings.draw_points_loss(repository, saved_scoring, [dict(source) for source in sources], configuration,
                                           filters, scoring)
    assert saved_scorings._serialize_result_value(drawn) == saved_scorings._serialize_result_value(expected)
    assert drawn['shares']


def test_stopping_the_points_lost_map_ends_its_process_at_once(history_repository, monkeypatch):
    import subprocess

    repository, ids, _configuration = history_repository
    saved_scoring, sources, configuration, filters = _points_loss_inputs_of(repository, ids)
    processes = []
    popen = subprocess.Popen

    def recorded(*args, **kwargs):
        processes.append(popen(*args, **kwargs))
        return processes[-1]
    monkeypatch.setattr(subprocess, 'Popen', recorded)

    def stop(_value, _step):
        raise saved_scorings._MapStopped()
    with pytest.raises(saved_scorings._MapStopped):
        saved_scorings._draw_points_loss_apart(repository, saved_scoring, sources, configuration, filters, stop)
    # Every process drawing the map (one per group of CDR types) is ended.
    assert processes and all(process.poll() is not None for process in processes)


def test_a_stopped_points_lost_map_keeps_the_scores_and_is_drawn_again_when_resumed(history_repository):
    repository, ids, _configuration = history_repository
    scoring_history.sync_history(repository)
    saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    submitted = []
    saved_scorings.calculate_saved_scoring(repository, saved['id'], submitted.append)
    [job] = submitted
    # A user stops the map from its card before it is drawn.
    assert saved_scorings.request_points_loss_stop(repository.db_path, saved['id'])
    job()
    stopped = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)
    assert stopped['result']['points_loss'] == {'version': 2, 'error': saved_scorings.POINTS_LOSS_STOPPED}
    assert stopped['result']['scoring'] and saved_scorings.stopped_points_loss_ids(repository) == [saved['id']]
    # Once the application is idle it is drawn again.
    assert saved_scorings.resume_stopped_points_loss(repository, saved['id'])
    assert saved_scorings.stopped_points_loss_ids(repository) == []
    resumed = []
    saved_scorings.queue_points_loss(repository, saved['id'], resumed.append)
    [job] = resumed
    job()
    drawn = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)
    assert drawn['result']['points_loss']['shares'] and not saved_scorings.resume_stopped_points_loss(repository, saved['id'])


def test_the_points_lost_map_task_shows_its_progress_and_the_time_left(monkeypatch):
    key = saved_scorings._points_loss_key('/tmp/progress-workspace.db', 7)
    started = saved_scorings.time.time() - 120
    monkeypatch.setitem(saved_scorings._points_loss_jobs, key, {
        'status': 'processing', 'queued_at': started, 'started_at': started, 'progress': 40.0,
        'detail': 'Mapping the Voice tests: group 30 of 90'})
    [task] = saved_scorings.points_loss_tasks('/tmp/progress-workspace.db')
    # 40% in two minutes: about three more.
    assert task['progress'] == 40.0
    assert task['detail'] == 'Mapping the Voice tests: group 30 of 90 · about 3 min left'


def test_saved_scorings_reuse_the_points_lost_maps_and_trends_of_the_same_cdrs_and_methodology(history_repository, monkeypatch):
    from src.modules.scoring import scoring_cache

    repository, ids, _configuration = history_repository
    scoring_history.sync_history(repository)
    written = []
    # (Kept as Python objects since ticket #241.)
    write = scoring_cache.write_object
    monkeypatch.setattr(scoring_cache, 'write_object', lambda repo, kind, key, value: (written.append(kind), write(repo, kind, key, value)))
    area = {'breakdown': 'Region', 'cities': ['London'], 'time_split': 'Campaign', 'campaigns': ['@all-campaigns']}

    submitted = []

    def calculated(**options):
        saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', area_summary=area, **options)
        written.clear()
        submitted.clear()
        result = saved_scorings.calculate_saved_scoring(repository, saved['id'], submitted.append)['result']
        for job in submitted:
            job()
        return saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)['result'] if submitted else result

    national = calculated()
    assert sorted(written) == ['points-loss', 'trends'] and 'shares' in national['points_loss'] and len(submitted) == 1
    # Another GAP reference: the same map (which does not depend on it), at once without a job of its own, and new trends.
    other_reference = calculated(baseline_operator='Vodafone UK')
    assert written == ['trends'] and submitted == [] and other_reference['points_loss'] == national['points_loss']
    # A Region filter: the trends of the whole country, as those of the first one, and a map of its own.
    north = calculated(context_filters={'Region': ['North']})
    assert written == ['points-loss'] and north['area_summary'] == national['area_summary']
    assert north['points_loss'] != national['points_loss']


def test_the_calculations_worked_out_at_once_give_the_same_result(history_repository, monkeypatch):
    # The worker processes of the server work out the splits of a scoring at the same time (ticket #298). A piece that fails
    # there (None) is calculated when it is asked for.
    from src.modules.scoring import scoring_cache

    repository, ids, _configuration = history_repository
    scoring_history.sync_history(repository)
    monkeypatch.setattr(scoring_cache, 'read_object', lambda *args, **kwargs: None)
    area = {'breakdown': 'Region', 'cities': ['London'], 'time_split': 'Campaign', 'campaigns': ['@all-campaigns']}

    def calculated():
        saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', area_summary=area, force=True)
        result = saved_scorings.calculate_saved_scoring(repository, saved['id'], lambda job: None)['result']
        return {key: value for key, value in result.items() if key != 'points_loss'}

    one_by_one = calculated()
    assert one_by_one['area_summary']['passes'] and one_by_one['scoring']
    for lost in (None, 0):
        ran = []

        def at_once(pieces):
            ran.append(len(pieces))
            return [None if index == lost else piece() for index, piece in enumerate(pieces)]
        monkeypatch.setattr(saved_scorings, 'CALCULATE_AT_ONCE', at_once)
        assert json.dumps(calculated(), sort_keys=True) == json.dumps(one_by_one, sort_keys=True)
        assert ran and all(count > 1 for count in ran)


def test_rows_are_read_only_from_the_cdrs_of_the_chosen_campaigns():
    sources = [{'metadata': {'campaigns': ['UK_Q2_2026']}}, {'metadata': {'campaigns': ['UK_Q3_2026']}}, {'metadata': {'campaigns': []}}]
    assert saved_scorings._campaign_sources(sources, {'Campaign': ['2026-Q3']}) == sources[1:]
    assert saved_scorings._campaign_sources(sources, {'Campaign': []}) == sources


def test_a_running_job_sees_the_work_of_its_workspace_waiting_before_it():
    from threading import Event
    from src.modules.core.background_scheduler import BackgroundTaskScheduler

    scheduler = BackgroundTaskScheduler(max_workers=1)
    started, release, seen = Event(), Event(), []

    def map_job():
        started.set()
        release.wait()
        seen.append((scheduler.current_priority(), scheduler.has_waiting_before('w', scheduler.current_priority())))

    done = scheduler.submit_ordered(map_job, workspace_key='w', priority=(5, 0, 0))
    assert started.wait(5) and scheduler.current_priority() is None
    later = scheduler.submit_ordered(lambda: None, workspace_key='w', priority=(5, 0, 0))
    other_workspace = scheduler.submit_ordered(lambda: None, workspace_key='x', priority=(4, 0, 0))
    calculation = scheduler.submit_ordered(lambda: None, workspace_key='w', priority=(4, 0, 0))
    release.set()
    for future in (done, later, other_workspace, calculation):
        future.result(timeout=5)
    scheduler.shutdown()
    # Only the calculation of its own workspace waits before the map (not another map, nor another workspace).
    assert seen == [((5, 0, 0), True)]


def test_a_points_lost_map_gives_way_to_the_work_waiting_and_goes_on_later(history_repository):
    repository, ids, _configuration = history_repository
    scoring_history.sync_history(repository)
    saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    submitted, waiting = [], [True]
    saved_scorings.calculate_saved_scoring(repository, saved['id'], submitted.append, lambda: waiting[0])
    # Another calculation waits: the map gives way at its first step and is queued again, still pending.
    submitted.pop()()
    assert len(submitted) == 1 and saved_scorings.points_loss_tasks(repository.db_path)[0]['status'] == 'queued'
    result = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)['result']
    assert result['points_loss'] == {'version': 2, 'pending': True}
    # Once nothing waits, it is drawn.
    waiting[0] = False
    submitted.pop()()
    result = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)['result']
    assert 'shares' in result['points_loss'] and submitted == [] and saved_scorings.points_loss_tasks(repository.db_path) == []


def test_the_history_takes_the_operator_patterns_as_the_rows_of_the_cdrs(history_repository):
    repository, ids, configuration = history_repository
    scoring_history.sync_history(repository)
    for filters in ({'Operator': ['Not Three*']}, {'Operator': ['vodafone*', 'EE']}):
        by_rows = _by_rows(repository, ids, ['Operator'], configuration, filters)
        from_history = scoring_history.calculate_scoring_from_history(repository, ids, ['Operator'], configuration=configuration,
                                                                     context_filters=filters)
        assert {row['operator'] for row in from_history['scoring']} == {'EE', 'Vodafone UK'}
        _assert_same(by_rows, from_history)


def test_a_group_of_regions_from_the_history_scores_the_tests_of_its_regions(history_repository):
    repository, ids, configuration = history_repository
    scoring_history.sync_history(repository)

    def calculate(levels, **options):
        return scoring_history.calculate_scoring_from_history(repository, ids, levels, configuration=configuration, **options)

    def values(result, region=None):
        return {(row['operator'], row['environment'], row['kpi_code']): row['value'] for row in result['scoring']
                if row['value'] is not None and row.get('region') == region}
    regions = sorted({row['region'] for row in calculate(['Operator', 'Region'])['scoring'] if row.get('region')})
    assert regions
    grouped = calculate(['Operator', 'Region'], region_groups=[{'name': 'Every Region', 'regions': regions},
                                                                {'name': 'First', 'regions': regions[:1]}])
    assert {row['region'] for row in grouped['scoring']} == {'Every Region', 'First'}
    assert values(grouped, 'Every Region') == pytest.approx(values(calculate(['Operator'])))
    assert values(grouped, 'First') == pytest.approx(values(calculate(['Operator', 'Region']), regions[0]))


def test_the_history_is_read_into_memory_once_and_warmed_while_idle(history_repository, monkeypatch):
    repository, ids, configuration = history_repository
    scoring_history.sync_history(repository)
    scoring_history._records_kept.clear()
    # Read while the server is idle: a calculation then reads no group from the database.
    assert scoring_history.warm_records(repository) == len(ids)
    assert scoring_history.warm_records(repository) == 0
    read = []
    original = scoring_history._SourceRecords.__init__
    monkeypatch.setattr(scoring_history._SourceRecords, '__init__',
                        lambda self, records: (read.append(len(records)), original(self, records))[1])
    result = scoring_history.calculate_scoring_from_history(repository, ids, ['Operator'], configuration=configuration)
    assert result['scoring'] and read == []


def test_a_calculation_whose_cdrs_changed_meanwhile_is_calculated_again_instead_of_failing(history_repository, monkeypatch):
    """Ticket #241: the calculations never wait for the work changing the CDRs, so a CDR may change while one waits; it
    is then queued again with the CDRs as they are (a few times in a row at most), not left failed."""
    repository, ids, _configuration = history_repository
    saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    requeued = []

    def recalculate(task_repository, filter_id):
        requeued.append(filter_id)
        return True
    monkeypatch.setattr(saved_scorings, 'RECALCULATION_QUEUE', recalculate)
    # (Its CDRs changed after it was queued.)
    with repository.connection() as connection:
        connection.execute("UPDATE saved_scorings SET source_fingerprint = 'before' WHERE id = ?", (saved['id'],))
    for _attempt in range(saved_scorings.SOURCE_CHANGED_RETRIES + 1):
        with repository.connection() as connection:
            connection.execute("UPDATE saved_scorings SET status = 'queued' WHERE id = ?", (saved['id'],))
        result = saved_scorings.calculate_saved_scoring(repository, saved['id'])
        assert result['status'] == 'failed' and 'changed after this calculation was queued' in result['error']
    assert requeued == [saved['id']] * saved_scorings.SOURCE_CHANGED_RETRIES


def test_a_saved_scoring_is_calculated_by_one_job_at_a_time(history_repository, monkeypatch):
    """Ticket #241: the calculations run beside each other, so two jobs of the same Saved Scoring never both calculate it."""
    repository, ids, _configuration = history_repository
    saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    assert saved_scorings._claim_calculation(repository, saved['id'], local_now_iso())
    # Another job finds it being calculated and leaves it.
    monkeypatch.setattr(saved_scorings, '_scoring_result', lambda *args, **kwargs: pytest.fail('Calculated twice.'))
    assert not saved_scorings._claim_calculation(repository, saved['id'], local_now_iso())
    assert saved_scorings.calculate_saved_scoring(repository, saved['id'])['status'] == 'processing'


def test_a_saved_scoring_calculated_in_a_worker_process_has_the_same_result(history_repository):
    """Ticket #244: the scoring calculations run in worker processes of their own (src.task_worker), which write the
    same result the server would."""
    from src.modules.core.task_processes import TaskProcessPool, worker_command
    repository, ids, _configuration = history_repository
    saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    workers = TaskProcessPool(lambda: worker_command(repository.global_db_path, None), Path(__file__).resolve().parents[2],
                              keep_warm=0)
    workers.start()
    try:
        outcome = workers.run('saved_scoring.calculate', {'db_path': str(repository.db_path.resolve()), 'filter_id': saved['id']})
    finally:
        workers.shutdown()
    assert outcome.value == {'status': 'completed'}
    apart = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)['result']
    # The same calculation in this process.
    with repository.connection() as connection:
        connection.execute("UPDATE saved_scorings SET status = 'queued', result_json = NULL WHERE id = ?", (saved['id'],))
    saved_scorings.calculate_saved_scoring(repository, saved['id'])
    here = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)['result']
    assert apart['scoring'] == here['scoring'] and apart['gap'] == here['gap']
