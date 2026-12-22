"""The Auto-calculated Fields editor: its operators, rules kept as written, one field saved, checked and tried at a time,
and materialization against what the CDR tables hold."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

import src.DriveTestAnalyzer as core
from src.modules.cdr_analysis.cdr_reporting import (
    calculated_dimension_editor_json, calculated_dimension_preview, calculated_dimensions_json,
    materialize_calculated_dimensions, parse_calculated_dimensions,
)
from src.modules.core.repository import Repository, local_now_iso

NR_MODE_FROM_RAT = {
    'name': 'NR_Mode_from_RAT', 'sources': ['cdr-data', 'cdr-voice', 'cdr-speech'], 'default': 'Others',
    'default_from': '', 'expression': '',
    'rules': [
        {'when': "[RAT] OR [RAT_A] CONTAINS ('NR SA', NE-DC, VoNR, EPSFB, '5G NR') OR [RAT] OR [RAT_A] MATCHES '(^|/)NR(/|$)'", 'value': 'SA'},
        {'when': '[RAT] OR [RAT_A] CONTAINS (EN-DC, LTE-5GNR)', 'value': 'NSA'},
    ],
}
RATS = ['EN-DC', 'NR SA/EN-DC', 'NR/LTE', 'LTE-5GNR/LTE', 'LTE', None, 'Unknown', 'VoNR/VoLTE', 'NE-DC/LTE', 'EPSFB', 'Unreachable']
EXPECTED = ['NSA', 'SA', 'SA', 'NSA', 'Others', 'Others', 'Others', 'SA', 'SA', 'SA', 'Others']


def login(client) -> None:
    response = client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
    assert response.status_code == 303


def add_cdr(tmp_path: Path, name: str, kind: str, rows: pd.DataFrame) -> int:
    source = tmp_path / name
    source.write_text('test source', encoding='utf-8')
    dataset_id, _created = core.repository.add_dataset(name, str(source), 'admin')
    core.repository.replace_dataset_rows(dataset_id, rows)
    core.repository.update_dataset_profile(
        dataset_id, status='ready', progress=100, dataset_kind=kind, nr_mode='SA',
        row_count=len(rows), column_count=len(rows.columns), processed_at=local_now_iso(),
    )
    return dataset_id


def test_new_operators_classify_each_sample_by_its_rat() -> None:
    shipped = json.loads((Path(core.PROJECT_ROOT) / 'assets' / 'autocalculated-fields' / 'default-autocalculated-fields.json').read_text())
    assert next(item for item in shipped if item['name'] == 'NR_Mode_from_RAT') == NR_MODE_FROM_RAT
    dimensions = parse_calculated_dimensions([NR_MODE_FROM_RAT])
    frame = materialize_calculated_dimensions(pd.DataFrame({'RAT': RATS}), dimensions, 'cdr-voice')

    assert frame['NR_Mode_from_RAT'].tolist() == EXPECTED
    edges = parse_calculated_dimensions([{
        'name': 'Edge', 'sources': ['cdr-data'], 'rules': [
            {'when': '[RAT] IS EMPTY', 'value': 'Empty'},
            {'when': '[RAT] STARTS WITH (nr, ne)', 'value': 'Starts'},
            {'when': "[RAT] ENDS WITH '/lte'", 'value': 'Ends'},
            {'when': "[RAT] NOT MATCHES '^(EN|LTE)'", 'value': 'Other'},
        ],
    }])
    values = materialize_calculated_dimensions(
        pd.DataFrame({'RAT': [None, ' ', 'NR SA', 'EN-DC/LTE', 'Unknown', 'LTE']}), edges, 'cdr-data',
    )['Edge'].tolist()
    assert values[:5] == ['Empty', 'Empty', 'Starts', 'Ends', 'Other']
    assert pd.isna(values[5])


def test_shipped_rat_group_keeps_each_technology_and_groups_its_combinations() -> None:
    shipped = json.loads((Path(core.PROJECT_ROOT) / 'assets' / 'autocalculated-fields' / 'default-autocalculated-fields.json').read_text())
    dimensions = parse_calculated_dimensions(shipped)
    expected = {
        'EN-DC': 'EN-DC', 'LTE-5GNR': 'EN-DC', 'EN-DC/LTE': 'ENDC Mixed', 'EN-DC/LTE/UMTS': 'ENDC Mixed', 'LTE-5GNR/LTE': 'ENDC Mixed',
        'NR SA': 'NR SA', 'NE-DC': 'NR SA', 'NR': 'NR SA', 'NR SA/GSM': 'NR SA Mixed', 'NR/LTE': 'NR SA Mixed', 'LTE/NR/GSM': 'NR SA Mixed',
        'NR SA/EN-DC/LTE': 'NR SA Mixed', 'VoNR': 'VoNR', 'VoNR/VoLTE - ISHO': 'VoNR Mixed', 'EPSFB': 'EPSFB', 'VoLTE': 'VoLTE',
        'VoLTE(F)/CSFB/GSM': 'VoLTE Mixed', 'CSFB/UMTS': 'CSFB', 'LTE': 'LTE', 'LTE/GSM': 'LTE Mixed', 'UMTS/GSM': '2G/3G',
        'Partially_No_Service': 'No Service', 'Unknown': 'Unknown',
    }
    frame = materialize_calculated_dimensions(pd.DataFrame({'RAT': list(expected)}), dimensions, 'cdr-speech')

    assert dict(zip(frame['RAT'], frame['RAT_Group'])) == expected
    assert '7_Cities' not in {item['name'] for item in shipped}


def test_rules_are_kept_as_written_and_read_back_the_same() -> None:
    dimensions = parse_calculated_dimensions([{
        'name': 'Status', 'sources': ['cdr-data'], 'rules': [
            {'when': "([Test_Result] = 'Visible Completed' OR [Test_Result] IN (Completed, 'Cut off')) AND [Score] >= 3", 'value': 'Good'},
            {'when': "[Pattern] MATCHES '\\d+\\s'", 'value': 'Digits'},
        ],
    }])
    saved = calculated_dimensions_json(dimensions)[0]

    # One rule stays one rule: its OR is not split into two.
    assert [rule['when'] for rule in saved['rules']] == [
        "([Test_Result] = 'Visible Completed' OR [Test_Result] IN (Completed, 'Cut off')) AND [Score] >= 3",
        "[Pattern] MATCHES '\\\\d+\\\\s'",
    ]
    assert len(dimensions[0].rules) == 3
    assert parse_calculated_dimensions([saved]) == dimensions
    frame = materialize_calculated_dimensions(pd.DataFrame({
        'Test_Result': ['Visible Completed', 'cut off', 'Completed', 'Failed'], 'Score': [3, 5, 1, 9],
        'Pattern': ['', '', '', '12 '],
    }), dimensions, 'cdr-data')
    assert frame['Status'].fillna('').tolist() == ['Good', 'Good', '', 'Digits']
    editor = calculated_dimension_editor_json(dimensions[0])
    assert editor['rules'][0]['join'] is None
    assert editor['rules'][1] | {'join': 'AND'} == editor['rules'][1]
    assert editor['reads'] == ['Pattern', 'Score', 'Test_Result']


def test_preview_counts_values_and_the_rows_each_rule_takes() -> None:
    dimensions = parse_calculated_dimensions([NR_MODE_FROM_RAT])
    preview = calculated_dimension_preview(pd.DataFrame({'RAT': RATS}), dimensions, 'NR_Mode_from_RAT', 'cdr-voice')

    assert preview['rows'] == len(RATS)
    assert {item['value']: item['count'] for item in preview['values']} == {'SA': 5, 'NSA': 2, 'Others': 4}
    assert [rule['count'] for rule in preview['rules']] == [5, 2]
    assert preview['unmatched'] == 4 and preview['from_default'] == 4 and preview['missing'] == []
    # Why no rule takes them: the values they have in the field the rules read.
    (why,) = preview['unmatched_fields']
    assert why['field'] == 'RAT' and why['distinct'] == 4
    assert sorted((item['value'], item['count']) for item in why['values']) == [('', 1), ('LTE', 1), ('Unknown', 1), ('Unreachable', 1)]


def _cdr_table(tmp_path: Path) -> Repository:
    repository = Repository(tmp_path / 'auto-fields.db')
    repository.initialize()
    with repository.connection() as connection:
        connection.execute('CREATE TABLE dataset_rows_1 (RAT TEXT, Score TEXT)')
        connection.executemany('INSERT INTO dataset_rows_1 VALUES (?, ?)', [(rat, '1') for rat in RATS])
    return repository


def test_sql_materialization_gives_the_values_of_the_rows_materialization(tmp_path: Path) -> None:
    repository = _cdr_table(tmp_path)
    dimensions = parse_calculated_dimensions([NR_MODE_FROM_RAT])

    assert core._incremental_auto_field_table_update(repository, 'dataset_rows_1', 'cdr-data', (), dimensions, {}) is True
    with repository.connection() as connection:
        values = [row[0] for row in connection.execute('SELECT NR_Mode_from_RAT FROM dataset_rows_1 ORDER BY rowid')]
    assert values == EXPECTED
    # The table holds the field as it is: it is left alone.
    assert core._incremental_auto_field_table_update(repository, 'dataset_rows_1', 'cdr-data', dimensions, dimensions, {}) is False


FUNCTION_FIELDS = [
    {'name': 'First_Part', 'sources': ['cdr-data'], 'expression': "SPLIT([Cell], ',', 1)"},
    {'name': 'Second_Part', 'sources': ['cdr-data'], 'expression': "SPLIT([Cell], ',', 2)", 'default': 'none'},
    {'name': 'Last_Part', 'sources': ['cdr-data'], 'expression': "SPLIT([Cell], ',', -1)"},
    {'name': 'Whole_Rate', 'sources': ['cdr-data'], 'expression': 'INT([Rate])'},
    {'name': 'Cleaned', 'sources': ['cdr-data'],
     'expression': "IF [Rate] > 0 THEN REPLACE([Cell], 'ciao', '') ELSE INT(SPLIT('7.9-2', '-', 1)) END"},
    {'name': 'Reused', 'sources': ['cdr-data'], 'expression': "IF [Rate] > 0 THEN [First_Part] ELSE 'no' END"},
]
FUNCTION_EXPECTED = {
    'First_Part': ['ciao', 'a-b', None],
    'Second_Part': ['hello', 'none', 'none'],
    'Last_Part': ['hola', 'a-b', None],
    'Whole_Rate': ['3', '-3', None],
    'Cleaned': [', hello, hola', '7', '7'],
    'Reused': ['ciao', 'no', 'no'],
}


def test_formula_functions_give_the_same_values_in_the_rows_and_in_sql(tmp_path: Path) -> None:
    dimensions = parse_calculated_dimensions(FUNCTION_FIELDS)
    frame = pd.DataFrame({'Cell': ['ciao, hello, hola', 'a-b', None], 'Rate': ['3.7', '-3.7', 'abc']})
    result = materialize_calculated_dimensions(frame, dimensions, 'cdr-data')
    for name, expected in FUNCTION_EXPECTED.items():
        assert [None if pd.isna(value) else value for value in result[name]] == expected, name
    # The fields a function reads are read by the field (dependencies, columns kept, missing-field warnings).
    assert core.calculated_dimension_reads(dimensions[5]) == {'Rate', 'First_Part'}
    assert all(rule.computed for rule in dimensions[3].rules)

    repository = Repository(tmp_path / 'auto-fields.db')
    repository.initialize()
    with repository.connection() as connection:
        connection.execute('CREATE TABLE dataset_rows_1 (Cell TEXT, Rate TEXT)')
        connection.executemany('INSERT INTO dataset_rows_1 VALUES (?, ?)', frame.astype(object).where(frame.notna(), None).values.tolist())
    assert core._incremental_auto_field_table_update(repository, 'dataset_rows_1', 'cdr-data', (), dimensions, {}) is True
    with repository.connection() as connection:
        for name, expected in FUNCTION_EXPECTED.items():
            assert [row[0] for row in connection.execute(f'SELECT {name} FROM dataset_rows_1 ORDER BY rowid')] == expected, name


@pytest.mark.parametrize('formula, message', [
    ("SPLIT([Cell], '', 1)", 'separator of SPLIT cannot be empty'),
    ("SPLIT([Cell], ',', 0)", 'whole number other than 0'),
    ("SPLIT([Cell], [Sep], 1)", 'values written in the formula'),
    ('INT([Rate], 2)', 'INT takes 1 argument'),
    ('ROUND([Rate])', "unknown function 'ROUND'"),
    ('INT([Rate]', "missing its closing ')'"),
])
def test_formula_functions_are_checked(formula: str, message: str) -> None:
    with pytest.raises(ValueError, match=message.replace('(', r'\(').replace(')', r'\)')):
        parse_calculated_dimensions([{'name': 'Broken', 'sources': ['cdr-data'], 'expression': formula}])


def test_a_field_reading_a_changed_field_is_worked_out_again(tmp_path: Path) -> None:
    repository = _cdr_table(tmp_path)
    first = {'name': 'Family', 'sources': ['cdr-data'], 'rules': [{'when': '[RAT] CONTAINS NR', 'value': '5G'}], 'default': '4G'}
    reader = {'name': 'Label', 'sources': ['cdr-data'], 'rules': [{'when': '[Family] = 5G', 'value': 'New'}], 'default': 'Old'}
    previous = parse_calculated_dimensions([first, reader])
    core._incremental_auto_field_table_update(repository, 'dataset_rows_1', 'cdr-data', (), previous, {})
    current = parse_calculated_dimensions([{**first, 'rules': [{'when': '[RAT] CONTAINS LTE', 'value': '5G'}]}, reader])

    assert core.calculated_dimension_changes(previous, current) == {'family', 'label'}
    core._incremental_auto_field_table_update(repository, 'dataset_rows_1', 'cdr-data', previous, current, {})
    with repository.connection() as connection:
        rows = connection.execute('SELECT RAT, Label FROM dataset_rows_1 ORDER BY rowid').fetchall()
    assert [row['Label'] for row in rows if row['RAT'] == 'NR/LTE'] == ['New']
    assert [row['Label'] for row in rows if row['RAT'] == 'EN-DC'] == ['Old']


def test_combined_tables_keep_the_columns_of_the_application(tmp_path: Path) -> None:
    repository = Repository(tmp_path / 'combined.db')
    repository.initialize()
    with repository.connection() as connection:
        connection.execute('CREATE TABLE reporting_rows_data (dataset_id INTEGER, RAT TEXT, NR_Mode TEXT)')
        connection.execute("INSERT INTO reporting_rows_data VALUES (1, 'LTE', 'SA')")
    previous = parse_calculated_dimensions([{'name': 'NR_Mode', 'sources': ['cdr-data'], 'default': 'Others'}])

    core._apply_auto_field_table_update(repository, 'reporting_rows_data', 'cdr-data', previous, (), {})
    core._apply_auto_field_table_update(repository, 'reporting_rows_data', 'cdr-data', (), previous, {})
    with repository.connection() as connection:
        assert connection.execute('SELECT NR_Mode FROM reporting_rows_data').fetchone()[0] == 'SA'


def test_save_check_and_try_one_field(client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    login(client)
    # New workspaces already have the shipped NR_Mode_from_RAT: this one is another field like it.
    field = {**NR_MODE_FROM_RAT, 'name': 'Per Sample Mode'}
    add_cdr(tmp_path, 'voice.csv', 'voice', pd.DataFrame({'Operator': ['EE'] * len(RATS), 'RAT': RATS, 'Call_Setup_Time': [1.5] * len(RATS)}))
    jobs = []

    def queue(*args, before_submit=None, **_kwargs):
        job = {'id': 'job-1', 'status': 'queued', 'affected_sources': ['cdr-voice']}
        jobs.append(args)
        if before_submit:
            before_submit(job)
        return job

    monkeypatch.setattr(core, 'start_auto_calculated_field_job', queue)

    editor = client.get('/api/workspace/auto-calculated-fields').json()
    assert 'RAT' in editor['columns']['cdr-voice'] and editor['can_edit'] is True
    assert {item['key'] for item in editor['operators']} >= {'MATCHES', 'IS EMPTY', 'STARTS WITH'}

    reserved = client.post('/api/workspace/auto-calculated-fields/check', json={'field': {**field, 'name': 'NR_Mode'}}).json()
    assert reserved['ok'] is False and 'NR Mode of the CDR' in reserved['errors'][0]
    clash = client.post('/api/workspace/auto-calculated-fields/check', json={'field': {**field, 'name': 'call setup time'}}).json()
    assert clash['ok'] is False and 'already have a field' in clash['errors'][0]
    broken = client.post('/api/workspace/auto-calculated-fields/check', json={'field': {**field, 'rules': [{'when': '[RAT] MATCHES (', 'value': 'X'}]}}).json()
    assert broken['ok'] is False and broken['errors']
    checked = client.post('/api/workspace/auto-calculated-fields/check', json={'field': field}).json()
    assert checked['ok'] is True and checked['field']['rules'][0]['join'] == 'OR'
    assert checked['field']['rules'][0]['conditions'][0]['values'][0] == 'NR SA'

    tried = client.post('/api/workspace/auto-calculated-fields/preview', json={'field': field}).json()
    voice = tried['sources']['cdr-voice']
    assert voice['rows'] == len(RATS) and voice['total_rows'] == len(RATS)
    assert {item['value']: item['count'] for item in voice['values']} == {'SA': 5, 'NSA': 2, 'Others': 4}
    values = client.post('/api/workspace/auto-calculated-fields/values', json={'fields': ['RAT'], 'sources': ['cdr-voice']}).json()
    assert {item['value'] for item in values['values']} >= {'EN-DC', 'NR/LTE'}

    saved = client.post('/api/workspace/auto-calculated-fields/save', json={'field': field})
    assert saved.status_code == 200, saved.text
    assert saved.json()['field']['name'] == 'Per Sample Mode' and saved.json()['materialization_job'] == 'job-1'
    assert any(item.name == 'Per Sample Mode' for item in core.load_workspace_calculated_dimensions())
    again = client.post('/api/workspace/auto-calculated-fields/save', json={'field': field})
    assert again.status_code == 400 and 'already a field' in again.json()['detail']

    reader = {'name': 'Is SA', 'sources': ['cdr-voice'], 'default': 'No', 'rules': [{'when': '[Per Sample Mode] = SA', 'value': 'Yes'}]}
    assert client.post('/api/workspace/auto-calculated-fields/save', json={'field': reader}).status_code == 200
    renamed = client.post('/api/workspace/auto-calculated-fields/save', json={
        'field': {**field, 'name': 'Sample 5G Mode'}, 'original_name': 'Per Sample Mode'})
    assert renamed.status_code == 200, renamed.text
    # No template uses it: none is saved again (their filters keep their text as it is).
    assert renamed.json()['renamed_templates'] == 0
    fields = {item['name']: item for item in renamed.json()['fields']}
    assert fields['Is SA']['rules'][0]['when'] == '[Sample 5G Mode] = SA'

    blocked = client.post('/api/workspace/auto-calculated-fields/delete', json={'name': 'Sample 5G Mode'})
    assert blocked.status_code == 400 and 'Is SA' in blocked.json()['detail']
    names = [item['name'] for item in renamed.json()['fields']]
    wrong = client.post('/api/workspace/auto-calculated-fields/reorder', json={'names': [*names[:-2], names[-1], names[-2]]})
    assert wrong.status_code == 400 and 'must stay below' in wrong.json()['detail']
    assert client.post('/api/workspace/auto-calculated-fields/delete', json={'name': 'Is SA'}).status_code == 200
    assert 'Is SA' not in {item.name for item in core.load_workspace_calculated_dimensions()}
    actions = [row['action'] for row in core.repository.list_logs(limit=50)]
    assert {'save_auto_calculated_field', 'delete_auto_calculated_field'} <= set(actions)


def test_a_save_that_changes_no_cdr_leaves_nothing_pending(client) -> None:
    login(client)
    current = core.load_workspace_calculated_dimensions()
    core.record_materialized_calculated_dimensions(core.repository, current)
    names = [item.name for item in current]

    response = client.post('/api/workspace/auto-calculated-fields/reorder', json={'names': list(reversed(names))})

    assert response.status_code == 200, response.text
    assert response.json()['notice'].startswith('Saved. The CDR tables already hold')
    assert core.repository.get_workspace_state('calculated_dimensions_need_materialization') == '0'


def test_fields_saved_while_the_tables_are_updated_stay_pending(tmp_path: Path) -> None:
    repository = Repository(tmp_path / 'pending.db')
    repository.initialize()
    worked_out = parse_calculated_dimensions([NR_MODE_FROM_RAT])
    repository.replace_calculated_dimensions(calculated_dimensions_json(worked_out))

    core.materialize_workspace_auto_fields_incrementally((), worked_out, {}, repository, {'cdr-voice'})
    assert repository.get_workspace_state('calculated_dimensions_need_materialization') == '0'

    # Saved meanwhile: the pass that worked out the former definitions leaves the new ones pending.
    repository.replace_calculated_dimensions(calculated_dimensions_json(parse_calculated_dimensions([{**NR_MODE_FROM_RAT, 'default': 'Other RAT'}])))
    core.materialize_workspace_auto_fields_incrementally((), worked_out, {}, repository, {'cdr-voice'})
    assert repository.get_workspace_state('calculated_dimensions_need_materialization') == '1'


def _only_copy(tmp_path: Path, name: str, kind: str, rows: pd.DataFrame) -> int:
    """A CDR whose columnar copy is its only store (its table emptied), as the CDRs of a workspace are once copied."""
    from src.modules.cdr import cdr_store

    dataset_id = add_cdr(tmp_path, name, kind, rows)
    core.repository.set_workspace_state(cdr_store.ONLY_COPIES_STATE_KEY, '1')
    repository = core.Repository(core.active_workspace.database_path, global_db_path=core.repository.global_db_path)
    cdr_store.start_store_sync(repository, lambda run: run(), lambda: cdr_store.included_cdrs(repository))
    with core.repository.connection() as connection:
        assert dataset_id in cdr_store.shadows(connection)
    return dataset_id


def test_fields_of_a_cdr_whose_copy_is_its_only_store_are_worked_out_on_the_copy(client, tmp_path, monkeypatch) -> None:
    from src.modules.cdr import cdr_store

    login(client)
    monkeypatch.setattr(cdr_store, 'free_space', lambda path: 1024 ** 4)
    rows = pd.DataFrame({'Operator': ['EE'] * len(RATS), 'RAT': RATS, 'Call_Status': ['Completed', 'Dropped'] * 5 + ['Failed'],
                         'Call_Setup_Time': [1.5, 2, None, 4, 5, 6, 7, 8, 9, 10, 11]})
    voice = _only_copy(tmp_path, 'voice.csv', 'voice', rows)
    reference = add_cdr(tmp_path, 'reference.csv', 'voice', rows)  # The same rows in a table: the former path.
    shipped = json.loads((Path(core.PROJECT_ROOT) / 'assets' / 'autocalculated-fields' / 'default-autocalculated-fields.json').read_text())
    current = parse_calculated_dimensions(shipped)
    previous = parse_calculated_dimensions([item for item in shipped if item['name'] in ('Call_Family', 'Test_Family')])
    names = ['Test_Result_Group', 'RAT_Group', 'NR_Mode_from_RAT']

    assert core._incremental_auto_field_table_update(core.repository, f'dataset_rows_{voice}', 'cdr-voice', previous, current, {})
    assert core._incremental_auto_field_table_update(core.repository, f'dataset_rows_{reference}', 'cdr-voice', previous, current, {})

    # Never put back in its table: its copy holds the fields, and the SQL of the application reads them from it.
    with core.repository.connection() as connection:
        assert voice in cdr_store.shadows(connection)
        assert connection.execute(f'SELECT COUNT(*) FROM main.dataset_rows_{voice}').fetchone()[0] == 0
    on_copy = cdr_store.read_cdr(core.repository.db_path, 'voice', voice, names)
    in_table = core.repository.load_dataset_rows(reference, names, {})
    assert on_copy[names].astype(object).where(on_copy[names].notna(), None).values.tolist() == \
        in_table[names].astype(object).where(in_table[names].notna(), None).values.tolist()
    assert on_copy['NR_Mode_from_RAT'].tolist() == EXPECTED
    assert core.repository.load_dataset_rows(voice, ['RAT_Group', 'Call_Setup_Time'], {})['RAT_Group'].tolist()[:3] == ['EN-DC', 'NR SA Mixed', 'NR SA Mixed']
    # The other columns of the copy are as they were, and the copy is still the store of the CDR.
    assert cdr_store.read_cdr(core.repository.db_path, 'voice', voice, ['Call_Setup_Time'])['Call_Setup_Time'].tolist()[:2] == [1.5, 2.0]
    assert cdr_store.fresh_copies(core.repository.db_path, [voice]) == {voice}

    # A field that leaves takes its column out of the copy and of the table.
    without = parse_calculated_dimensions([item for item in shipped if item['name'] != 'RAT_Group'])
    assert core._incremental_auto_field_table_update(core.repository, f'dataset_rows_{voice}', 'cdr-voice', current, without, {})
    assert 'RAT_Group' not in core.repository.list_dataset_row_columns(voice)
    manifest = cdr_store.read_manifest(cdr_store.manifest_file(cdr_store.store_root(core.repository.db_path), 'voice', voice))
    assert 'RAT_Group' not in dict(manifest['columns']) and dict(manifest['columns'])['NR_Mode_from_RAT'] == 'VARCHAR'
    with core.repository.connection() as connection:
        assert connection.execute(f'SELECT COUNT(*) FROM main.dataset_rows_{voice}').fetchone()[0] == 0
    assert core.repository.load_dataset_rows(voice, ['NR_Mode_from_RAT'], {})['NR_Mode_from_RAT'].tolist() == EXPECTED


def test_pending_fields_are_reconciled_without_opening_workspace(client, monkeypatch) -> None:
    from datetime import datetime, timezone

    login(client)
    queued = []
    monkeypatch.setattr(core, 'queue_workspace_dimension_materialization', lambda workspace: queued.append(workspace.id))
    monkeypatch.setattr(core.STARTUP_READY, 'is_set', lambda: True)
    assert core.reconcile_pending_auto_fields in core.PERIODIC_TASK_CALLBACKS

    core.repository.set_workspace_state('calculated_dimensions_need_materialization', '0')
    core.reconcile_pending_auto_fields()
    assert queued == []
    # Pending (saved, imported, restored…): the periodic check starts it.
    core.repository.set_workspace_state('calculated_dimensions_need_materialization', '1')
    core.reconcile_pending_auto_fields()
    assert queued == [core.active_workspace.id]
    # Not while an update runs, nor right after one failed; a stopped one waits for the user.
    with core.AUTO_CALCULATED_FIELD_JOBS_LOCK:
        core.AUTO_CALCULATED_FIELD_JOBS['running'] = {'workspace_id': core.active_workspace.id, 'status': 'processing'}
    core.reconcile_pending_auto_fields()
    with core.AUTO_CALCULATED_FIELD_JOBS_LOCK:
        core.AUTO_CALCULATED_FIELD_JOBS['running'] = {'workspace_id': core.active_workspace.id, 'status': 'failed',
                                                      'finished_at': datetime.now(timezone.utc).timestamp()}
    core.reconcile_pending_auto_fields()
    core.repository.set_workspace_state('calculated_dimensions_need_materialization', 'stopped')
    core.reconcile_pending_auto_fields()
    with core.AUTO_CALCULATED_FIELD_JOBS_LOCK:
        core.AUTO_CALCULATED_FIELD_JOBS.pop('running', None)
    assert queued == [core.active_workspace.id]


def test_workspace_config_shows_a_card_per_field(client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.modules.cdr_analysis.cdr_reporting import CatalogEntry, catalogue_csv

    login(client)
    add_cdr(tmp_path, 'voice.csv', 'voice', pd.DataFrame({'Operator': ['EE'] * len(RATS), 'RAT': RATS}))
    current = core.load_workspace_calculated_dimensions()
    core.record_materialized_calculated_dimensions(core.repository, current)
    core.repository.set_workspace_state('calculated_dimensions_need_materialization', '0')

    # The panel is in Workspace Config, after the Mappings & Reference Data, with a card per field in their order.
    page = client.get('/workspace-config')
    assert page.status_code == 200
    assert page.text.index('id="cdr-field-dictionary"') < page.text.index('id="auto-calculated-fields"') < page.text.index('id="scoring-export-panels"')
    panel = page.text.split('id="auto-calculated-fields"', 1)[1].split('</details>', 1)[0]
    assert 'data-acf-panel-new' in panel and '>Import JSON…</button>' in panel and '>Re-materialize All Fields</button>' in panel
    assert 'href="/workspace/calculated-dimensions/export"' in panel and 'js/workspace/auto_calculated_fields_panel.js' in panel
    cards = json.loads(panel.split("data-fields='", 1)[1].split("'", 1)[0])
    assert [card['name'] for card in cards] == [item.name for item in current]
    rat_group = next(card for card in cards if card['name'] == 'RAT_Group')
    assert rat_group['kind'] == 'rules' and rat_group['rules'] == 14 and rat_group['values'][:3] == ['NR SA', 'VoNR', 'VoNR Mixed']
    assert rat_group['inputs'] == ['RAT', 'RAT_A'] and rat_group['default_from'] == ['RAT', 'RAT_A'] and rat_group['default'] == ''
    assert rat_group['sources'] == ['cdr-data', 'cdr-voice', 'cdr-speech'] and rat_group['state'] == 'up_to_date'
    mode = next(card for card in cards if card['name'] == 'NR_Mode_from_RAT')
    assert mode['values'] == ['SA', 'NSA'] and mode['default'] == 'Others' and mode['default_from'] == []

    # A field the CDR tables do not hold as it is waits for an update, and is updating while one runs.
    core.record_materialized_calculated_dimensions(core.repository, [item for item in current if item.name != 'RAT_Group'])
    states = {card['name']: card['state'] for card in client.get('/api/workspace/auto-calculated-fields/cards').json()['fields']}
    assert states['RAT_Group'] == 'pending' and states['NR_Mode_from_RAT'] == 'up_to_date'
    with core.AUTO_CALCULATED_FIELD_JOBS_LOCK:
        core.AUTO_CALCULATED_FIELD_JOBS['running'] = {'workspace_id': core.active_workspace.id, 'status': 'processing'}
    try:
        states = {card['name']: card['state'] for card in client.get('/api/workspace/auto-calculated-fields/cards').json()['fields']}
    finally:
        with core.AUTO_CALCULATED_FIELD_JOBS_LOCK:
            core.AUTO_CALCULATED_FIELD_JOBS.pop('running', None)
    assert states['RAT_Group'] == 'updating' and states['NR_Mode_from_RAT'] == 'up_to_date'

    # Where each field is used and the values it gives in the CDRs.
    reader = {'name': 'Is SA', 'sources': ['cdr-voice'], 'default': 'No', 'rules': [{'when': '[NR_Mode_from_RAT] = SA', 'value': 'Yes'}]}
    assert client.post('/api/workspace/auto-calculated-fields/save', json={'field': reader}).status_code == 200
    chart = CatalogEntry(slide=1, slide_title='Modes', slide_subtitle='', layout='Title + 2 rows + 2 columns + comments right',
                         chart_title='Calls by RAT group', cdr_source='CDR-Voice',
                         chart_type='Table', legend='', filters='NR_Mode_from_RAT IN (SA)', rows_split='Operator × RAT_Group',
                         columns_split='', legend_position='Top', kpi='COUNT(RAT)')
    monkeypatch.setattr(core, 'report_catalogue_options', lambda *_args: [{'name': 'Modes', 'content': catalogue_csv([chart])}])
    core.repository.set_workspace_state('ppt_designs_v2', json.dumps({
        'd1': {'name': 'From the template', 'template': 'Modes', 'filters': {}},
        'd2': {'name': 'Filtered', 'template': 'Other', 'filters': {'Is SA': ['Yes']}},
    }))
    core.repository.save_query_builder_query('Groups', '', 'SELECT "RAT_Group", COUNT(*) FROM reporting_rows_voice GROUP BY 1', [], 'admin')
    insights = client.get('/api/workspace/auto-calculated-fields/insights').json()
    keys = {card['name']: card['key'] for card in client.get('/api/workspace/auto-calculated-fields/cards').json()['fields']}
    assert insights['usage'][keys['RAT_Group']] == {'templates': ['Modes'], 'designs': ['From the template'], 'queries': ['Groups'], 'fields': []}
    assert insights['usage'][keys['NR_Mode_from_RAT']] == {'templates': ['Modes'], 'designs': ['From the template'], 'queries': [], 'fields': ['Is SA']}
    assert insights['usage'][keys['Is SA']]['designs'] == ['Filtered']
    voice = insights['shares'][keys['NR_Mode_from_RAT']]['cdr-voice']
    assert voice['rows'] == len(RATS) and voice['tried'] == len(RATS) and voice['other'] == 0 and voice['empty'] == 0
    assert {item['value']: item['rows'] for item in voice['values']} == {'SA': 5, 'NSA': 2, 'Others': 4}
    assert insights['shares'][keys['Test_Family']] == {}
    # Kept in Redis, another process gives them without reading the CDRs (ticket #295).
    kept = {}
    monkeypatch.setattr(core.shared_cache, 'get_json', lambda key: json.loads(kept[key]) if key in kept else None)
    monkeypatch.setattr(core.shared_cache, 'set_json', lambda key, value, _seconds: kept.update({key: json.dumps(value)}) or True)
    core.AUTO_FIELD_VALUE_SHARES.clear()
    assert client.get('/api/workspace/auto-calculated-fields/insights').json()['shares'] == insights['shares']
    assert any(key.startswith('auto-field-values:') for key in kept)
    core.AUTO_FIELD_VALUE_SHARES.clear()
    monkeypatch.setattr(core, 'auto_field_sample_rows', lambda *_args: pytest.fail('The CDRs were read again.'))
    assert client.get('/api/workspace/auto-calculated-fields/insights').json()['shares'] == insights['shares']


def test_fields_worked_out_in_a_worker_process_are_those_worked_out_here(client, tmp_path, monkeypatch) -> None:
    """Ticket #244: the Auto-calculated Fields are written into the copies of the CDRs by a worker process of the
    server (src.task_worker), the same values as here, with its progress reported."""
    import time

    from src.modules.cdr import cdr_store
    from src.modules.core.task_processes import TaskProcessPool, worker_command

    login(client)
    monkeypatch.setattr(cdr_store, 'free_space', lambda path: 1024 ** 4)
    rows = pd.DataFrame({'Operator': ['EE'] * len(RATS), 'RAT': RATS, 'Call_Status': ['Completed', 'Dropped'] * 5 + ['Failed'],
                         'Call_Setup_Time': [1.5, 2, None, 4, 5, 6, 7, 8, 9, 10, 11]})
    apart = _only_copy(tmp_path, 'apart.csv', 'voice', rows)
    here = _only_copy(tmp_path, 'here.csv', 'voice', rows)
    shipped = json.loads((Path(core.PROJECT_ROOT) / 'assets' / 'autocalculated-fields' / 'default-autocalculated-fields.json').read_text())
    current = parse_calculated_dimensions(shipped)
    previous = parse_calculated_dimensions([item for item in shipped if item['name'] in ('Call_Family', 'Test_Family')])
    names = ['Test_Result_Group', 'RAT_Group', 'NR_Mode_from_RAT']
    assert core._incremental_auto_field_table_update(core.repository, f'dataset_rows_{here}', 'cdr-voice', previous, current, {})
    workers = TaskProcessPool(lambda: worker_command(core.repository.global_db_path, core.workspace_registry.registry_path),
                              Path(core.PROJECT_ROOT), keep_warm=0)
    workers.start()
    steps = []
    try:
        # (Only the CDR "apart" is changed in the worker: the fields of "here" already are the current ones.)
        workers.run('auto_fields.materialize', {
            'db_path': str(Path(core.repository.db_path).resolve()), 'previous': calculated_dimensions_json(previous),
            'current': calculated_dimensions_json(current), 'renames': {}, 'affected_sources': ['cdr-voice'],
            'job': {'id': 'test-job', 'workspace_id': core.active_workspace.id, 'created_at': time.time()}},
            on_progress=lambda *step: steps.append(step))
    finally:
        workers.shutdown()
    assert steps
    with core.repository.connection() as connection:
        assert apart in cdr_store.shadows(connection)
    on_apart = cdr_store.read_cdr(core.repository.db_path, 'voice', apart, names)
    on_here = cdr_store.read_cdr(core.repository.db_path, 'voice', here, names)
    assert on_apart[names].astype(object).where(on_apart[names].notna(), None).values.tolist() == \
        on_here[names].astype(object).where(on_here[names].notna(), None).values.tolist()
    assert on_apart['NR_Mode_from_RAT'].tolist() == EXPECTED


def test_the_fields_of_a_cdr_whose_copy_is_its_only_store_go_into_their_side_file_never_rewriting_the_copy(
        client, tmp_path, monkeypatch) -> None:
    """Ticket #244: a change of the Auto-calculated Fields rewrote every part of the copy (912 columns of a Data CDR,
    about 24 minutes); their side file is written instead, and what reads the CDR reads it again (its version)."""
    from src.modules.cdr import cdr_store

    login(client)
    monkeypatch.setattr(cdr_store, 'free_space', lambda path: 1024 ** 4)
    rows = pd.DataFrame({'Operator': ['EE'] * len(RATS), 'RAT': RATS, 'Call_Status': ['Completed', 'Dropped'] * 5 + ['Failed'],
                         'Call_Setup_Time': [1.5, 2, None, 4, 5, 6, 7, 8, 9, 10, 11]})
    voice = _only_copy(tmp_path, 'voice.csv', 'voice', rows)
    database = core.repository.db_path
    root = cdr_store.store_root(database)
    parts = sorted(cdr_store.cdr_folder(root, 'voice', voice).glob('*.parquet'))
    stamps = [(part, part.stat().st_ino, part.stat().st_mtime_ns) for part in parts]

    def version() -> int:
        with core.repository.connection() as connection:
            return cdr_store._versions(connection).get(voice, 0)

    shipped = json.loads((Path(core.PROJECT_ROOT) / 'assets' / 'autocalculated-fields' / 'default-autocalculated-fields.json').read_text())
    current = parse_calculated_dimensions(shipped)
    previous = parse_calculated_dimensions([item for item in shipped if item['name'] in ('Call_Family', 'Test_Family')])
    before = version()
    assert core._incremental_auto_field_table_update(core.repository, f'dataset_rows_{voice}', 'cdr-voice', previous, current, {})
    in_side = cdr_store.side_fields(database, 'voice', voice, cdr_store.AUTO_FIELDS_SOURCE)
    assert {'RAT_Group', 'NR_Mode_from_RAT'} <= set(in_side)
    assert not {'RAT_Group', 'NR_Mode_from_RAT'} & set(cdr_store.copy_columns(database, 'voice', voice))
    # The parts of the copy are the same files, untouched; the CDR changed for what reads it, and its copy is up to date.
    assert [(part, part.stat().st_ino, part.stat().st_mtime_ns) for part in parts] == stamps
    assert version() == before + 1 and cdr_store.fresh_copies(database, [voice]) == {voice}
    assert cdr_store.read_cdr(database, 'voice', voice, ['NR_Mode_from_RAT'])['NR_Mode_from_RAT'].tolist() == EXPECTED
    assert core.repository.load_dataset_rows(voice, ['NR_Mode_from_RAT'], {})['NR_Mode_from_RAT'].tolist() == EXPECTED

    # A field that leaves goes from the side file alone; the others keep their values.
    without = parse_calculated_dimensions([item for item in shipped if item['name'] != 'RAT_Group'])
    assert core._incremental_auto_field_table_update(core.repository, f'dataset_rows_{voice}', 'cdr-voice', current, without, {})
    assert 'RAT_Group' not in cdr_store.side_fields(database, 'voice', voice, cdr_store.AUTO_FIELDS_SOURCE)
    assert 'RAT_Group' not in core.repository.list_dataset_row_columns(voice)
    assert [(part, part.stat().st_ino, part.stat().st_mtime_ns) for part in parts] == stamps
    assert cdr_store.read_cdr(database, 'voice', voice, ['NR_Mode_from_RAT'])['NR_Mode_from_RAT'].tolist() == EXPECTED
    assert cdr_store.read_cdr(database, 'voice', voice, ['Call_Setup_Time'])['Call_Setup_Time'].tolist()[:2] == [1.5, 2.0]
    assert cdr_store.fresh_copies(database, [voice]) == {voice}
