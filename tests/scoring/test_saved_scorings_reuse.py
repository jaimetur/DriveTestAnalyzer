"""Saved Scorings: reused selections that travel as Favourite Scorings, find their CDRs by file in
another workspace, tell when newer CDRs replace theirs, and keep their result when their CDRs are gone."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pytest

import src.DriveTestAnalyzer as app_module
from src.modules.scoring import saved_scorings
from src.modules.core.import_changes import favourites_order_changes
from src.modules.core.repository import Repository, local_now_iso
from tests.support.scoring_fixtures import load_initial_scoring_configuration
from tests.scoring.test_scoring_history import _rows


def _workspace(tmp_path: Path, name: str) -> Repository:
    folder = tmp_path / name
    folder.mkdir()
    repository = Repository(folder / 'workspace.db', global_db_path=tmp_path / 'global.db')
    repository.initialize()
    repository.replace_scoring_configuration(load_initial_scoring_configuration())
    return repository


def _add_cdr(repository: Repository, folder: Path, kind: str, name: str, content: str, stage: str = 'final') -> int:
    frame = _rows(kind)
    source = folder / name
    source.write_text(content, encoding='utf-8')
    dataset_id, _created = repository.add_dataset(name, str(source), 'super')
    repository.replace_dataset_rows(dataset_id, frame)
    repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind=kind, nr_mode='NSA',
                                      cdr_stage=stage, row_count=len(frame), column_count=len(frame.columns),
                                      processed_at=local_now_iso())
    return dataset_id


def _three_cdrs(repository: Repository, folder: Path, prefix: str = '') -> list[int]:
    return [_add_cdr(repository, folder, kind, f'{prefix}NetCheck_UK_CDR_{kind.title()}_2026_Q3.xlsx', f'{kind} file')
            for kind in ('data', 'voice', 'speech')]


def test_saved_scorings_travel_without_results_and_find_their_cdrs_by_file(tmp_path):
    source = _workspace(tmp_path, 'source')
    ids = _three_cdrs(source, tmp_path / 'source')
    used, _ = saved_scorings.save_saved_scoring(
        source, ids, ['Operator', 'Region'], 'NSA', context_filters={'Region': ['North']})
    saved_scorings.calculate_saved_scoring(source, used['id'])
    saved_scorings.update_saved_scoring(source, used['id'], name='North by region', pinned=True)
    document = saved_scorings.saved_scorings_document(source)
    [entry] = document['saved_scorings']
    assert entry['name'] == 'North by region' and entry['pinned'] and 'result' not in entry
    assert {cdr['kind'] for cdr in entry['cdrs']} == {'data', 'voice', 'speech'}
    assert all(len(cdr['sha256']) == 64 for cdr in entry['cdrs'])

    # In another workspace the filters wait for their CDRs…
    target = _workspace(tmp_path, 'target')
    assert saved_scorings.import_saved_scorings(target, document) == 1
    [waiting] = saved_scorings.list_saved_scorings(target)
    assert waiting['dataset_ids'] == [] and len(waiting['missing_cdrs']) == 3 and waiting['status'] == 'saved'
    assert saved_scorings.refresh_saved_scoring(target, waiting['id'])[1].startswith(
        'The CDRs of this Saved Scoring are not in this workspace')
    # …found by the SHA-256 of their files, whatever their names and ids there.
    _add_cdr(target, tmp_path / 'target', 'voice', 'Unrelated voice.xlsx', 'another voice file')
    target_ids = _three_cdrs(target, tmp_path / 'target', prefix='Renamed ')
    [resolved] = saved_scorings.list_saved_scorings(target)
    assert sorted(resolved['dataset_ids']) == sorted(target_ids)
    assert resolved['name'] == 'North by region' and resolved['pinned'] and resolved['missing_cdrs'] == []
    # Opened, it is calculated with the CDRs and methodology of this workspace.
    assert saved_scorings.refresh_saved_scoring(target, resolved['id']) == (True, '')
    calculated = saved_scorings.calculate_saved_scoring(target, resolved['id'])
    assert calculated['status'] == 'completed' and calculated['result']['scoring']
    # Imported again, it joins the Saved Scoring it already is.
    saved_scorings.import_saved_scorings(target, document)
    assert [item['id'] for item in saved_scorings.list_saved_scorings(target)] == [resolved['id']]
    # The same selection made here is that Saved Scoring.
    same, reused = saved_scorings.save_saved_scoring(
        target, target_ids, ['Operator', 'Region'], 'NSA', context_filters={'Region': ['North']})
    assert same['id'] == resolved['id'] and reused


def test_a_final_cdr_replacing_a_daily_one_is_offered_and_deleted_cdrs_keep_the_saved_result(tmp_path):
    repository = _workspace(tmp_path, 'workspace')
    folder = tmp_path / 'workspace'
    data_id = _add_cdr(repository, folder, 'data', 'UK_Data_CDR_20260715.xlsx', 'daily data', stage='daily')
    voice_id = _add_cdr(repository, folder, 'voice', 'UK_Voice_Final.xlsx', 'voice file')
    speech_id = _add_cdr(repository, folder, 'speech', 'UK_Speech_Final.xlsx', 'speech file')
    saved_scoring, _ = saved_scorings.save_saved_scoring(repository, [data_id, voice_id, speech_id],
                                                                       ['Operator'], 'NSA')
    saved_scorings.calculate_saved_scoring(repository, saved_scoring['id'])
    assert saved_scorings.list_saved_scorings(repository)[0]['newer_cdrs'] == []

    final_id = _add_cdr(repository, folder, 'data', 'UK_Data_CDR_Final.xlsx', 'final data')
    [listed] = saved_scorings.list_saved_scorings(repository)
    assert listed['newer_cdrs'] == [{'id': data_id, 'name': 'UK_Data_CDR_20260715.xlsx', 'replaced_by': final_id,
                                     'replaced_by_name': 'UK_Data_CDR_Final.xlsx'}]

    # Without one of its CDRs, the saved result is still shown, saying why it is not calculated again.
    repository.delete_dataset(voice_id)
    queued, unavailable = saved_scorings.refresh_saved_scoring(repository, saved_scoring['id'])
    assert not queued and 'no longer exist' in unavailable
    kept = saved_scorings.get_saved_scoring(repository, saved_scoring['id'], include_result=True)
    assert kept['status'] == 'completed' and kept['result']['scoring']


def test_use_newer_cdrs_updates_the_same_saved_scoring_and_merges_one_with_that_selection(tmp_path):
    repository = _workspace(tmp_path, 'workspace')
    folder = tmp_path / 'workspace'
    data_id = _add_cdr(repository, folder, 'data', 'UK_Data_CDR_20260715.xlsx', 'daily data', stage='daily')
    voice_id = _add_cdr(repository, folder, 'voice', 'UK_Voice_Final.xlsx', 'voice file')
    speech_id = _add_cdr(repository, folder, 'speech', 'UK_Speech_Final.xlsx', 'speech file')
    saved_scoring, _ = saved_scorings.save_saved_scoring(repository, [data_id, voice_id, speech_id], ['Operator'], 'NSA')
    saved_scorings.calculate_saved_scoring(repository, saved_scoring['id'])
    saved_scorings.update_saved_scoring(repository, saved_scoring['id'], pinned=True)
    final_id = _add_cdr(repository, folder, 'data', 'UK_Data_CDR_Final.xlsx', 'final data')
    # A Saved Scoring that already has the newer selection is merged, giving its name.
    other, _ = saved_scorings.save_saved_scoring(repository, [final_id, voice_id, speech_id], ['Operator'], 'NSA')
    saved_scorings.update_saved_scoring(repository, other['id'], name='2026-Q3')

    updated = saved_scorings.use_newer_cdrs(repository, saved_scoring['id'], 'super')

    assert updated['merged_filter_id'] == other['id']
    assert [item['replaced_by'] for item in updated['replaced']] == [final_id]
    [listed] = saved_scorings.list_saved_scorings(repository)
    assert listed['id'] == saved_scoring['id'] and listed['pinned'] and listed['name'] == '2026-Q3'
    assert listed['dataset_ids'] == [final_id, voice_id, speech_id]
    assert listed['status'] == 'queued' and listed['newer_cdrs'] == []
    found = saved_scorings.find_saved_scoring(repository, [final_id, voice_id, speech_id], ['Operator'], 'NSA')
    assert found['id'] == saved_scoring['id']
    try:
        saved_scorings.use_newer_cdrs(repository, saved_scoring['id'])
    except ValueError as exc:
        assert 'Wait until' in str(exc)
    else:
        raise AssertionError('A queued Saved Scoring must not change its CDRs.')


def test_edit_saved_scoring_changes_its_selection_in_place_and_merges_one_with_that_selection(tmp_path):
    repository = _workspace(tmp_path, 'workspace')
    ids = _three_cdrs(repository, tmp_path / 'workspace')
    saved_scoring, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator'], 'NSA')
    saved_scorings.calculate_saved_scoring(repository, saved_scoring['id'])
    saved_scorings.update_saved_scoring(repository, saved_scoring['id'], name='2026-Q3', pinned=True)
    # A Saved Scoring that already has the new selection is merged into the one edited.
    other, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Region'], 'NSA',
                                               context_filters={'Region': ['North']})
    saved_scorings.calculate_saved_scoring(repository, other['id'])

    edited = saved_scorings.edit_saved_scoring(repository, saved_scoring['id'], ids, ['Operator', 'Region'], 'NSA',
                                             username='super', context_filters={'Region': ['North']})

    assert edited['changed'] and edited['merged_filter_id'] == other['id']
    assert edited['previous']['levels'] == ['Operator'] and edited['previous']['context_filters']['Region'] == []
    [listed] = saved_scorings.list_saved_scorings(repository)
    assert listed['id'] == saved_scoring['id'] and listed['pinned'] and listed['name'] == '2026-Q3'
    assert listed['levels'] == ['Operator', 'Region'] and listed['context_filters']['Region'] == ['North']
    assert listed['status'] == 'queued'
    found = saved_scorings.find_saved_scoring(repository, ids, ['Operator', 'Region'], 'NSA', context_filters={'Region': ['North']})
    assert found['id'] == saved_scoring['id']
    try:
        saved_scorings.edit_saved_scoring(repository, saved_scoring['id'], ids, ['Operator'], 'NSA')
    except ValueError as exc:
        assert 'Wait until' in str(exc)
    else:
        raise AssertionError('A queued Saved Scoring must not be edited.')
    # Calculated, the same selection changes nothing and keeps its result.
    saved_scorings.calculate_saved_scoring(repository, saved_scoring['id'])
    unchanged = saved_scorings.edit_saved_scoring(repository, saved_scoring['id'], ids, ['Operator', 'Region'], 'NSA',
                                                context_filters={'Region': ['North']})
    assert not unchanged['changed'] and unchanged['merged_filter_id'] is None
    assert saved_scorings.get_saved_scoring(repository, saved_scoring['id'])['status'] == 'completed'


def test_edit_saved_scoring_endpoint_is_recorded_and_calculates_only_a_changed_selection(client, monkeypatch):
    client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False)
    repository = app_module.repository
    calls = []

    def edit(_repository, filter_id, dataset_ids, levels, nr_mode, **options):
        calls.append({'filter_id': filter_id, 'dataset_ids': dataset_ids, 'levels': levels, 'nr_mode': nr_mode, **options})
        return {'saved_scoring': {'id': filter_id, 'name': 'Q3'}, 'changed': len(calls) == 1,
                'previous': {'nr_mode': 'NSA', 'levels': ['Operator']}, 'merged_filter_id': None}

    monkeypatch.setattr(app_module, 'edit_saved_scoring', edit)
    monkeypatch.setattr(app_module, 'validate_complete_scoring_cdr_selection', lambda _repository, ids, *_args, **_kwargs: ids)
    queued = []
    monkeypatch.setattr(app_module, '_queue_saved_scoring_calculation', lambda _repository, filter_id: queued.append(filter_id))
    monkeypatch.setattr(app_module, 'prune_unpinned_saved_scorings', lambda *_args: None)
    payload = {'dataset_ids': [4, 5, 6], 'aggregation_levels': ['Operator', 'Region'], 'nr_mode': 'NSA',
               'baseline_operator': 'EE', 'context_filters': {'Region': ['North']}}

    response = client.post('/api/scoring/saved-scorings/7/edit', json=payload)

    assert response.status_code == 200
    assert response.json() == {'saved_scoring': {'id': 7, 'name': 'Q3'}, 'cached': False, 'changed': True}
    assert calls[0]['dataset_ids'] == [4, 5, 6] and calls[0]['levels'] == ['Operator', 'Region']
    assert calls[0]['username'] == 'super' and calls[0]['context_filters']['Region'] == ['North']
    assert queued == [7]
    [event] = [row for row in repository.list_logs(limit=20) if row['action'] == 'edit_saved_scoring']
    assert '"previous": {"nr_mode": "NSA", "levels": ["Operator"]}' in event['details']
    assert '"levels": ["Operator", "Region"]' in event['details'] and '"changed": true' in event['details']
    # The same selection again: nothing is calculated.
    assert client.post('/api/scoring/saved-scorings/7/edit', json=payload).json()['cached'] is True
    assert queued == [7]


def test_duplicate_saved_scoring_saves_a_copy_with_another_selection_after_the_original(tmp_path):
    repository = _workspace(tmp_path, 'workspace')
    ids = _three_cdrs(repository, tmp_path / 'workspace')
    first, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator'], 'NSA')
    saved_scorings.calculate_saved_scoring(repository, first['id'])
    saved_scorings.update_saved_scoring(repository, first['id'], name='2026-Q3', pinned=True)
    second, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    saved_scorings.update_saved_scoring(repository, second['id'], pinned=True)
    # Starred last, the second one goes first: 2026-Q3 is second.
    assert [item['id'] for item in saved_scorings.list_saved_scorings(repository)] == [second['id'], first['id']]

    copy = saved_scorings.duplicate_saved_scoring(repository, first['id'], ids, ['Operator', 'Region'], 'NSA',
                                                name='  2026-Q3   North ', username='super',
                                                context_filters={'Region': ['North']})

    assert copy['id'] not in (first['id'], second['id'])
    assert copy['name'] == '2026-Q3 North' and copy['pinned'] and copy['status'] == 'queued'
    assert copy['levels'] == ['Operator', 'Region'] and copy['context_filters']['Region'] == ['North']
    assert [item['id'] for item in saved_scorings.list_saved_scorings(repository)] == [second['id'], first['id'], copy['id']]
    original = saved_scorings.get_saved_scoring(repository, first['id'])
    assert original['name'] == '2026-Q3' and original['status'] == 'completed' and original['levels'] == ['Operator']
    # The selection of the copied Saved Scoring, or of another one, is not saved again.
    for levels, message in ((['Operator'], 'still has the filters'), (['Operator', 'Campaign'], f'Saved Scoring {second["id"]} already')):
        with pytest.raises(ValueError, match=message):
            saved_scorings.duplicate_saved_scoring(repository, first['id'], ids, levels, 'NSA', name='Again')
    assert len(saved_scorings.list_saved_scorings(repository)) == 3
    assert saved_scorings.duplicate_saved_scoring(repository, 999, ids, ['Operator', 'City'], 'NSA') is None


def test_duplicate_saved_scoring_endpoint_is_recorded_and_calculates_the_copy(client, monkeypatch):
    client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False)
    repository = app_module.repository
    calls = []

    def duplicate(_repository, filter_id, dataset_ids, levels, nr_mode, **options):
        calls.append({'filter_id': filter_id, 'dataset_ids': dataset_ids, 'levels': levels, 'nr_mode': nr_mode, **options})
        if options['name'] == 'Taken':
            raise ValueError('Saved Scoring 3 already has these filters: change them to save the copy.')
        return {'id': 12, 'name': options['name'], 'pinned': True}

    monkeypatch.setattr(app_module, 'duplicate_saved_scoring', duplicate)
    monkeypatch.setattr(app_module, 'validate_complete_scoring_cdr_selection', lambda _repository, ids, *_args, **_kwargs: ids)
    queued = []
    monkeypatch.setattr(app_module, '_queue_saved_scoring_calculation', lambda _repository, filter_id: queued.append(filter_id))
    monkeypatch.setattr(app_module, 'prune_unpinned_saved_scorings', lambda *_args: None)
    payload = {'dataset_ids': [4, 5, 6], 'aggregation_levels': ['Operator', 'Campaign'], 'nr_mode': 'NSA',
               'baseline_operator': 'EE', 'context_filters': {'Campaign': ['@latest-3-campaigns']}, 'name': 'Latest 3'}

    response = client.post('/api/scoring/saved-scorings/7/duplicate', json=payload)

    assert response.status_code == 200
    assert response.json() == {'saved_scoring': {'id': 12, 'name': 'Latest 3', 'pinned': True}, 'cached': False}
    assert calls[0]['filter_id'] == 7 and calls[0]['username'] == 'super' and calls[0]['name'] == 'Latest 3'
    assert calls[0]['context_filters']['Campaign'] == ['@latest-3-campaigns']
    assert queued == [12]
    [event] = [row for row in repository.list_logs(limit=20) if row['action'] == 'duplicate_saved_scoring']
    assert '"saved_scoring_id": 12' in event['details'] and '"source_filter_id": 7' in event['details']
    assert '"name": "Latest 3"' in event['details'] and '"@latest-3-campaigns"' in event['details']
    # A selection that is already a Saved Scoring: nothing is saved or calculated.
    refused = client.post('/api/scoring/saved-scorings/7/duplicate', json={**payload, 'name': 'Taken'})
    assert refused.status_code == 400 and 'already has these filters' in refused.json()['detail']
    assert queued == [12]


def test_opening_a_saved_scoring_is_recorded_in_app_events(client, monkeypatch):
    client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False)
    repository = app_module.repository
    record = {'id': 9, 'name': 'Q3 London', 'pinned': True, 'status': 'completed', 'use_count': 4}
    monkeypatch.setattr(app_module, 'mark_saved_scoring_used', lambda _repository, filter_id: record if filter_id == 9 else None)
    monkeypatch.setattr(app_module, 'get_saved_scoring', lambda _repository, filter_id: record if filter_id == 9 else None)
    monkeypatch.setattr(app_module, 'prune_unpinned_saved_scorings', lambda *_args: None)

    assert client.post('/api/scoring/saved-scorings/9/use').status_code == 200

    events = {row['action']: [] for row in repository.list_logs(limit=20)}
    for row in repository.list_logs(limit=20):
        events[row['action']].append(json.loads(row['details']))
    assert events['open_saved_scoring'] == [{'saved_scoring_id': 9, 'name': 'Q3 London', 'starred': True,
                                            'status': 'completed', 'use_count': 4}]


def test_a_saved_scoring_opened_from_the_filter_navigator_says_so_in_app_events(client, monkeypatch):
    client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False)
    record = {'id': 9, 'name': 'Q3 London SA', 'pinned': True, 'status': 'saved', 'use_count': 2}
    monkeypatch.setattr(app_module, 'mark_saved_scoring_used', lambda _repository, filter_id: record if filter_id == 9 else None)
    monkeypatch.setattr(app_module, 'prune_unpinned_saved_scorings', lambda *_args: None)

    assert client.post('/api/scoring/saved-scorings/9/use?source=navigator').status_code == 200
    assert client.post('/api/scoring/saved-scorings/9/use?source=other').status_code == 200

    events = [json.loads(row['details']) for row in app_module.repository.list_logs(limit=20) if row['action'] == 'open_saved_scoring']
    assert {'saved_scoring_id': 9, 'name': 'Q3 London SA', 'starred': True, 'status': 'saved', 'use_count': 2,
            'source': 'Filter Navigator'} in events
    assert {'saved_scoring_id': 9, 'name': 'Q3 London SA', 'starred': True, 'status': 'saved', 'use_count': 2} in events


def test_favourite_scorings_travel_with_their_own_backup_element(client, tmp_path: Path) -> None:
    response = client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
    assert response.status_code == 303
    workspace = app_module.active_workspace
    repository = Repository(workspace.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    repository.replace_scoring_configuration(load_initial_scoring_configuration())
    folder = tmp_path / 'cdrs'
    folder.mkdir()
    ids = _three_cdrs(repository, folder)
    used, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator'], 'NSA')
    saved_scorings.update_saved_scoring(repository, used['id'], name='Weekly view', pinned=True)
    other, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    backup_path = app_module.create_recurring_database_backup({
        'components': ['scoring_configuration', 'scoring_favourite_scorings'], 'workspace_ids': [workspace.id],
        'backup_path': str(tmp_path), 'max_backups': 5,
    })
    for item in (used, other):
        saved_scorings.delete_saved_scoring(repository, item['id'])
    # The Scoring & GAP Analysis Methodologies no longer carries them.
    app_module.restore_database_backup(backup_path, ['scoring_configuration'])
    assert saved_scorings.list_saved_scorings(repository) == []
    # The Favourite Scorings (not the others) travel as an element of their own.
    app_module.restore_database_backup(backup_path, ['scoring_favourite_scorings'])
    [restored] = saved_scorings.list_saved_scorings(repository)
    assert restored['name'] == 'Weekly view' and restored['pinned'] and sorted(restored['dataset_ids']) == sorted(ids)
    assert 'scoring-favourite-scorings' in app_module.WORKSPACE_ELEMENT_EXPORT_TARGETS
    assert app_module.archive_workspace_components_for_target('scoring-favourite-scorings') == ['scoring_favourite_scorings']
    assert 'scoring_favourite_scorings' in app_module.full_workspace_archive_components()
    # Scoring & GAP Analysis Methodologies packages created before keep restoring their Saved Scorings (and those made
    # before Saved Scorings existed leave the current ones).
    earlier_package = json.dumps(saved_scorings.saved_scorings_document(repository)).encode()
    saved_scorings.delete_saved_scoring(repository, restored['id'])
    app_module._restore_workspace_saved_scorings(workspace, earlier_package)
    app_module._restore_workspace_saved_scorings(workspace, None)
    assert [item['name'] for item in saved_scorings.list_saved_scorings(repository)] == ['Weekly view']


def _starred_order(repository: Repository) -> list[int]:
    return [int(item['id']) for item in saved_scorings.list_saved_scorings(repository) if item['pinned']]


def test_starred_saved_scorings_keep_their_place_and_are_moved_by_dragging(tmp_path):
    repository = _workspace(tmp_path, 'source')
    ids = _three_cdrs(repository, tmp_path / 'source')
    created = [saved_scorings.save_saved_scoring(repository, ids, levels, 'NSA')[0]['id']
               for levels in (['Operator'], ['Operator', 'Region'], ['Operator', 'Campaign'])]
    first, second, third = created
    # A newly starred Saved Scoring goes first; opening one does not move it.
    for filter_id in created:
        saved_scorings.update_saved_scoring(repository, filter_id, pinned=True)
    assert _starred_order(repository) == [third, second, first]
    saved_scorings.mark_saved_scoring_used(repository, first)
    assert _starred_order(repository) == [third, second, first]
    # Dragged: the order given, the starred ones left out after it.
    assert saved_scorings.reorder_saved_scorings(repository, [first, third]) == [first, third, second]
    assert _starred_order(repository) == [first, third, second]
    # Unstarred, it leaves the order of the starred ones.
    saved_scorings.update_saved_scoring(repository, third, pinned=False)
    assert _starred_order(repository) == [first, second]
    assert saved_scorings.get_saved_scoring(repository, third)['position'] is None

    # The order travels with the Saved Scorings.
    document = saved_scorings.saved_scorings_document(repository)
    target = _workspace(tmp_path, 'target')
    assert saved_scorings.import_saved_scorings(target, document) == 3
    imported = [item for item in saved_scorings.list_saved_scorings(target) if item['pinned']]
    assert [item['levels'] for item in imported] == [['Operator'], ['Operator', 'Region']]


def _favourite(repository: Repository, dataset_ids: list[int], region: str) -> int:
    saved, _ = saved_scorings.save_saved_scoring(repository, dataset_ids, ['Operator'], 'NSA', context_filters={'Region': [region]})
    saved_scorings.update_saved_scoring(repository, saved['id'], name=region, pinned=True)
    return saved['id']


def _starred_names(repository: Repository) -> list[str]:
    return [item['name'] for item in saved_scorings.list_saved_scorings(repository) if item['pinned']]


def _favourites_in_two_orders(tmp_path: Path) -> tuple[dict[str, Any], Repository]:
    """The document of the Favourite Scorings West, North, East and South, and a workspace with three of them, in
    another order, ahead of one only it has."""
    source = _workspace(tmp_path, 'source')
    source_ids = _three_cdrs(source, tmp_path / 'source')
    regions = {region: _favourite(source, source_ids, region) for region in ('North', 'South', 'East', 'West')}
    saved_scorings.reorder_saved_scorings(source, [regions[region] for region in ('West', 'North', 'East', 'South')])
    target = _workspace(tmp_path, 'target')
    target_ids = _three_cdrs(target, tmp_path / 'target', prefix='Renamed ')
    regions = {region: _favourite(target, target_ids, region) for region in ('North', 'South', 'East', 'Only here')}
    saved_scorings.reorder_saved_scorings(target, [regions[region] for region in ('Only here', 'South', 'North', 'East')])
    return json.loads(json.dumps(saved_scorings.saved_scorings_document(source, favourites_only=True))), target


def test_a_transfer_gives_the_favourite_scorings_the_order_of_the_package(tmp_path):
    document, target = _favourites_in_two_orders(tmp_path)
    ids = {item['name']: item['id'] for item in saved_scorings.list_saved_scorings(target)}
    # What the preview tells, before the import does it.
    before = saved_scorings.saved_scorings_document(target, favourites_only=True)
    assert favourites_order_changes(document, before)
    saved_scorings.import_saved_scorings(target, document)
    # Those it has move, without being added again, and the one only it has follows them.
    assert _starred_names(target) == ['West', 'North', 'East', 'South', 'Only here']
    joined = {item['name']: item['id'] for item in saved_scorings.list_saved_scorings(target)}
    assert {name: joined[name] for name in ids} == ids
    # In that order, nothing moves.
    assert not favourites_order_changes(document, saved_scorings.saved_scorings_document(target, favourites_only=True))
    saved_scorings.import_saved_scorings(target, document)
    assert _starred_names(target) == ['West', 'North', 'East', 'South', 'Only here']


def test_the_favourite_scorings_exported_after_a_transfer_keep_its_order(tmp_path):
    document, target = _favourites_in_two_orders(tmp_path)
    saved_scorings.import_saved_scorings(target, document)
    # Places before the first one (not above 0) travel as any other.
    positions = saved_scorings.saved_scorings_document(target, favourites_only=True)
    fresh = _workspace(tmp_path, 'fresh')
    _three_cdrs(fresh, tmp_path / 'fresh')
    saved_scorings.import_saved_scorings(fresh, json.loads(json.dumps(positions)))
    assert _starred_names(fresh) == ['West', 'North', 'East', 'South', 'Only here']


@pytest.mark.parametrize('takes_order', [True, False])
def test_favourite_scorings_without_an_order_leave_those_of_the_workspace_where_they_are(tmp_path, takes_order):
    document, target = _favourites_in_two_orders(tmp_path)
    if takes_order:
        # A document of an earlier version; else, the starter Favourite Scorings, which follow those of the workspace.
        document = {**document, 'saved_scorings': [{key: value for key, value in entry.items() if key != 'position'}
                                                  for entry in document['saved_scorings']]}
        assert not favourites_order_changes(document, saved_scorings.saved_scorings_document(target, favourites_only=True))
    saved_scorings.import_saved_scorings(target, document, takes_order=takes_order)
    assert _starred_names(target) == ['Only here', 'South', 'North', 'East', 'West']


def test_the_starred_saved_scorings_keep_the_order_they_had_before_their_place_was_stored(tmp_path):
    repository = _workspace(tmp_path, 'source')
    ids = _three_cdrs(repository, tmp_path / 'source')
    older = saved_scorings.save_saved_scoring(repository, ids, ['Operator'], 'NSA')[0]['id']
    newer = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Region'], 'NSA')[0]['id']
    with repository.connection() as connection:
        connection.execute("UPDATE saved_scorings SET pinned = 1, last_used_at = '2026-01-01T00:00:00+00:00' WHERE id = ?", (older,))
        connection.execute("UPDATE saved_scorings SET pinned = 1, last_used_at = '2026-02-01T00:00:00+00:00' WHERE id = ?", (newer,))
        connection.execute('ALTER TABLE saved_scorings DROP COLUMN position')
    repository.initialize()
    assert _starred_order(repository) == [newer, older]
    assert [saved_scorings.get_saved_scoring(repository, filter_id)['position'] for filter_id in (newer, older)] == [1, 2]


def test_dragging_saved_scorings_is_recorded_in_app_events(client, monkeypatch):
    client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False)
    repository = app_module.repository
    monkeypatch.setattr(saved_scorings, 'reorder_saved_scorings', lambda _repository, ids: [int(value) for value in ids])
    monkeypatch.setattr(app_module, 'list_saved_scorings',
                        lambda _repository: [{'id': 4, 'pinned': True}, {'id': 9, 'pinned': True}])
    monkeypatch.setattr(app_module, 'reorder_saved_scorings', lambda _repository, ids: [int(value) for value in ids])
    response = client.post('/api/scoring/saved-scorings/order', json={'filter_ids': [9, 4]})
    assert response.status_code == 200 and response.json() == {'order': [9, 4]}
    [event] = [row for row in repository.list_logs(limit=20) if row['action'] == 'reorder_saved_scorings']
    assert '"previous_order": [4, 9]' in event['details'] and '"order": [9, 4]' in event['details']


def test_use_newer_cdrs_endpoint_is_recorded_and_leaves_the_open_saved_scoring_when_not_selecting(client, monkeypatch):
    client.post('/login', data={'username': 'super', 'password': 'super123'}, follow_redirects=False)
    repository = app_module.repository
    replaced = [{'id': 3, 'name': 'Daily.xlsx', 'replaced_by': 8, 'replaced_by_name': 'Final.xlsx'}]
    monkeypatch.setattr(app_module, 'use_newer_cdrs', lambda _repository, filter_id, _username: {
        'saved_scoring': {'id': filter_id, 'name': 'Q3', 'dataset_ids': [8, 5, 6]}, 'replaced': replaced, 'merged_filter_id': None})
    queued, pruned = [], []
    monkeypatch.setattr(app_module, '_queue_saved_scoring_calculation', lambda _repository, filter_id: queued.append(filter_id))
    monkeypatch.setattr(app_module, 'prune_unpinned_saved_scorings', lambda _repository, keep_id, _username: pruned.append(keep_id))

    response = client.post('/api/scoring/saved-scorings/7/use-newer-cdrs', json={'select': False})

    assert response.status_code == 200 and response.json()['saved_scoring']['id'] == 7
    assert queued == [7] and pruned == []
    [event] = [row for row in repository.list_logs(limit=20) if row['action'] == 'saved_scoring_use_newer_cdrs']
    assert '"replaced_by_file": "Final.xlsx"' in event['details'] and '"opened": false' in event['details']
    client.post('/api/scoring/saved-scorings/7/use-newer-cdrs')
    assert pruned == [7]


def test_scoring_report_templates_travel_with_their_own_backup_element(client, tmp_path: Path) -> None:
    from src.modules.scoring import scoring_reports

    response = client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
    assert response.status_code == 303
    workspace = app_module.active_workspace
    repository = Repository(workspace.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    scoring_reports.save_named_configuration(repository, 'Weekly custom', scoring_reports.default_report_configuration())
    names = lambda: [item['name'] for item in scoring_reports.load_report_state(repository)['configurations']]  # noqa: E731
    backup_path = app_module.create_recurring_database_backup({
        'components': ['scoring_configuration', 'scoring_report_templates'], 'workspace_ids': [workspace.id],
        'backup_path': str(tmp_path), 'max_backups': 5,
    })
    earlier_package = json.dumps(scoring_reports.report_configurations_document(scoring_reports.load_report_state(repository))).encode()
    scoring_reports.delete_named_configuration(repository, 'Weekly custom')
    # The Scoring & GAP Analysis Methodologies no longer carries them: they travel as an element of their own.
    app_module.restore_database_backup(backup_path, ['scoring_configuration'])
    assert 'Weekly custom' not in names()
    app_module.restore_database_backup(backup_path, ['scoring_report_templates'])
    assert 'Weekly custom' in names()
    assert 'scoring-report-templates' in app_module.WORKSPACE_ELEMENT_EXPORT_TARGETS
    assert app_module.archive_workspace_components_for_target('scoring-report-templates') == ['scoring_report_templates']
    assert 'scoring_report_templates' in app_module.full_workspace_archive_components()
    # Scoring & GAP Analysis Methodologies packages created before keep restoring the configurations they carried.
    scoring_reports.delete_named_configuration(repository, 'Weekly custom')
    app_module._restore_workspace_scoring_report_configurations(workspace, earlier_package)
    assert 'Weekly custom' in names()
    page = client.get('/admin').text
    assert 'Scoring &amp; GAP Report Templates (from active workspace)' in page


def test_saved_scorings_travel_with_their_geographical_areas(tmp_path):
    source = _workspace(tmp_path, 'source')
    ids = _three_cdrs(source, tmp_path / 'source')
    area = {'breakdown': 'Cluster', 'cities': ['Leeds', 'Glasgow'], 'main_cities': True, 'time_split': 'Quarterly'}
    used, _ = saved_scorings.save_saved_scoring(source, ids, ['Operator', 'Region'], 'NSA', baseline_operator='VF',
                                              area_summary=area)
    saved_scorings.update_saved_scoring(source, used['id'], pinned=True)
    [before] = saved_scorings.list_saved_scorings(source)
    document = json.loads(json.dumps(saved_scorings.saved_scorings_document(source, favourites_only=True)))
    # Main Cities travel as such: the workspace that calculates the Saved Scoring resolves them with its own.
    [entry] = document['saved_scorings']
    assert entry['area_summary'] == before['area_summary'] == area
    # Packages made before the Focus operators came from the Operator Maps still import.
    entry['compared_operators'] = ['EE', 'O2']

    target = _workspace(tmp_path, 'target')
    saved_scorings.import_saved_scorings(target, document)
    _three_cdrs(target, tmp_path / 'target', prefix='Renamed ')
    fields = ('nr_mode', 'levels', 'baseline_operator', 'context_filters', 'area_summary', 'pinned')
    [after] = saved_scorings.list_saved_scorings(target)
    assert {key: after[key] for key in fields} == {key: before[key] for key in fields}
    assert saved_scorings.refresh_saved_scoring(target, after['id']) == (True, '')


def test_favourite_scorings_with_a_campaign_choice_take_the_cdrs_it_stands_for_in_each_workspace(tmp_path):
    source = _workspace(tmp_path, 'source')
    _three_cdrs(source, tmp_path / 'source')
    used, _ = saved_scorings.save_saved_scoring(source, [], ['Operator'], 'NSA', context_filters={'Campaign': ['@latest-campaign']})
    saved_scorings.update_saved_scoring(source, used['id'], name='Latest campaign', pinned=True)
    document = json.loads(json.dumps(saved_scorings.saved_scorings_document(source, favourites_only=True)))
    # Another workspace with other files: the Favourite Scoring waits until it has CDRs of the campaign it stands for.
    target = _workspace(tmp_path, 'target')
    saved_scorings.import_saved_scorings(target, document)
    assert saved_scorings.list_saved_scorings(target)[0]['dataset_ids'] == []
    target_ids = [_add_cdr(target, tmp_path / 'target', kind, f'Other {kind}.xlsx', f'other {kind} file')
                  for kind in ('data', 'voice', 'speech')]
    [resolved] = saved_scorings.list_saved_scorings(target)
    assert sorted(resolved['dataset_ids']) == sorted(target_ids) and resolved['name'] == 'Latest campaign' and resolved['pinned']
    # The starter Favourite Scorings have no CDRs: they wait for those of their Campaign choice.
    entry = {key: value for key, value in document['saved_scorings'][0].items() if key != 'cdrs'}
    fresh = _workspace(tmp_path, 'fresh')
    assert saved_scorings.import_saved_scorings(fresh, {**document, 'saved_scorings': [entry]}) == 1
    [waiting] = saved_scorings.list_saved_scorings(fresh)
    assert waiting['dataset_ids'] == [] and waiting['missing_cdrs'] == ['Latest campaign CDRs']
    fresh_ids = _three_cdrs(fresh, tmp_path / 'fresh')
    assert sorted(saved_scorings.list_saved_scorings(fresh)[0]['dataset_ids']) == sorted(fresh_ids)
    # Without a Campaign choice, a Saved Scoring needs its CDRs.
    with pytest.raises(ValueError, match='invalid'):
        saved_scorings.import_saved_scorings(fresh, {**document, 'saved_scorings': [{**entry, 'context_filters': {}}]})


def test_favourite_scorings_out_of_date_are_calculated_while_the_application_is_idle(client, tmp_path: Path, monkeypatch) -> None:
    response = client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
    assert response.status_code == 303
    workspace = app_module.active_workspace
    repository = Repository(workspace.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    repository.replace_scoring_configuration(load_initial_scoring_configuration())
    folder = tmp_path / 'cdrs'
    folder.mkdir()
    ids = _three_cdrs(repository, folder)
    favourite, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator'], 'NSA')
    saved_scorings.update_saved_scoring(repository, favourite['id'], name='Weekly view', pinned=True)
    other, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    with monkeypatch.context() as patched:
        # (Calculated without preparing their results, as before ticket #296.)
        patched.setattr(saved_scorings, 'PREPARE_RESULT', None)
        for item in (favourite, other):
            saved_scorings.calculate_saved_scoring(repository, item['id'])
    queued = []
    deferred = []
    monkeypatch.setattr(app_module, '_queue_saved_scoring_calculation',
                        lambda _repository, filter_id, defer_points_loss=False: queued.append(filter_id) or deferred.append(defer_points_loss))
    kept = []
    monkeypatch.setattr(app_module, '_submit_workspace_job', lambda _repository, callback, *args, **_kwargs: kept.append((callback, args[1])))
    monkeypatch.setitem(app_module._favourite_scorings_check, 'at', None)
    # Up to date: nothing is calculated; its result as served, not kept yet, is (ticket #168).
    app_module._calculate_favourite_scorings_when_idle()
    assert queued == [] and kept == [(app_module._keep_saved_scoring_result, favourite['id'])]
    # Out of date (here, an older calculation): the Favourite Scoring is calculated again, not the others.
    with repository.connection() as connection:
        connection.execute("UPDATE saved_scorings SET result_key = 'older' WHERE id IN (?, ?)", (favourite['id'], other['id']))
    app_module._calculate_favourite_scorings_when_idle()
    # (Its Points Lost Map left for later: the scores of every Favourite Scoring first, ticket #241.)
    assert queued == [favourite['id']] and deferred == [True]
    [event] = [row for row in repository.list_logs(limit=20) if row['action'] == 'scoring_calculation_requested']
    assert event['username'] == 'system' and '"idle": true' in event['details'] and 'Weekly view' in event['details']
    assert ('_calculate_favourite_scorings_when_idle' in
            [callback.__name__ for _seconds, callback in app_module.IDLE_TASK_CALLBACKS])
    # A round that found nothing to do is not repeated for FAVOURITE_SCORINGS_RECHECK_SECONDS (it kept the server busy
    # every half minute); a round that queued a calculation goes on at the next idle moment.
    calls = []
    monkeypatch.setattr(app_module, 'list_saved_scorings', lambda _repository: calls.append(1) or [])
    app_module._calculate_favourite_scorings_when_idle()
    assert calls == [1]
    app_module._calculate_favourite_scorings_when_idle()
    assert calls == [1]
    monkeypatch.setitem(app_module._favourite_scorings_check, 'at', app_module.monotonic() - app_module.FAVOURITE_SCORINGS_RECHECK_SECONDS - 1)
    app_module._calculate_favourite_scorings_when_idle()
    assert calls == [1, 1]


def test_the_favourite_scorings_calculated_while_idle_draw_their_maps_after_every_score(client, tmp_path: Path, monkeypatch) -> None:
    response = client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
    assert response.status_code == 303
    workspace = app_module.active_workspace
    repository = Repository(workspace.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    repository.replace_scoring_configuration(load_initial_scoring_configuration())
    folder = tmp_path / 'cdrs'
    folder.mkdir()
    ids = _three_cdrs(repository, folder)
    first, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator'], 'NSA')
    second, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    for item in (first, second):
        saved_scorings.update_saved_scoring(repository, item['id'], pinned=True)
    submitted = []
    monkeypatch.setattr(saved_scorings, '_complete_points_loss', lambda *_args, **kwargs: False)
    # (A map drawn apart from the scores, as those of the Scoring History and with Postal Codes are.)
    monkeypatch.setattr(saved_scorings.postal_areas, 'wanted', lambda _saved_scoring: True)
    # Calculated while idle, the scores are saved and the map waits.
    for item in (first, second):
        saved_scorings.calculate_saved_scoring(repository, item['id'], submitted.append, lambda: False, True)
    assert submitted == []
    assert saved_scorings.deferred_points_loss_ids(repository) == [first['id'], second['id']]
    saved = saved_scorings.get_saved_scoring(repository, first['id'], include_result=True)
    assert saved['status'] == 'completed' and saved['result']['points_loss'] == {'version': 2, 'pending': True}
    assert saved['message'] == saved_scorings.POINTS_LOSS_DEFERRED_MESSAGE
    # Once no Favourite Scoring needs its scores, the maps left for later are queued, one each idle moment.
    queued_maps = []
    monkeypatch.setattr(saved_scorings, 'queue_points_loss', lambda _repository, filter_id, *_args: queued_maps.append(filter_id))
    monkeypatch.setattr(app_module, 'refresh_saved_scoring', lambda *_args: (False, ''))
    monkeypatch.setattr(app_module, 'saved_scoring_result_kept', lambda *_args: True)
    monkeypatch.setitem(app_module._favourite_scorings_check, 'at', None)
    app_module._calculate_favourite_scorings_when_idle()
    assert queued_maps == [first['id']] and app_module._favourite_scorings_check['busy']
    # Opened meanwhile, the map of another one is queued at once.
    monkeypatch.setattr(app_module, '_packed_saved_scoring_result', lambda *_args, **_options: gzip.compress(b'{}'))
    assert client.get(f"/api/scoring/saved-scorings/{second['id']}").status_code == 200
    assert queued_maps == [first['id'], second['id']] and saved_scorings.deferred_points_loss_ids(repository) == []
    assert any('"opened": true' in row['details'] for row in repository.list_logs(limit=20)
               if row['action'] == 'points_loss_map_deferred_queued')


def test_operator_filters_take_patterns_and_exclusions_when_they_are_calculated(tmp_path):
    repository = _workspace(tmp_path, 'w')
    ids = _three_cdrs(repository, tmp_path / 'w')

    def scored(values):
        saved, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator'], 'NSA', context_filters={'Operator': values})
        result = saved_scorings.calculate_saved_scoring(repository, saved['id'])['result']
        return saved, sorted({str(row.get('operator') or row.get('Operator')) for row in result['scoring']})

    excluded, operators = scored(['Not Three*'])
    assert operators == ['EE', 'Vodafone UK'] and excluded['context_filters']['Operator'] == ['Not Three*']
    assert scored(['vodafone*', 'EE'])[1] == ['EE', 'Vodafone UK']
    # Kept as such in the documents of the Saved Scorings, which take them to other workspaces.
    saved_scorings.update_saved_scoring(repository, excluded['id'], pinned=True)
    [entry] = saved_scorings.saved_scorings_document(repository, favourites_only=True)['saved_scorings']
    assert entry['context_filters']['Operator'] == ['Not Three*']


def test_an_imported_favourite_scoring_replaces_the_name_and_creator_of_the_same_selection(tmp_path):
    source = _workspace(tmp_path, 'source')
    ids = _three_cdrs(source, tmp_path / 'source')
    used, _ = saved_scorings.save_saved_scoring(source, ids, ['Operator'], 'NSA')
    saved_scorings.update_saved_scoring(source, used['id'], name='Imported name', pinned=True, username='ana')
    document = json.loads(json.dumps(saved_scorings.saved_scorings_document(source, favourites_only=True)))
    assert document['saved_scorings'][0]['created_by'] == 'ana'

    target = _workspace(tmp_path, 'target')
    target_ids = _three_cdrs(target, tmp_path / 'target')
    local, _ = saved_scorings.save_saved_scoring(target, target_ids, ['Operator'], 'NSA')
    saved_scorings.update_saved_scoring(target, local['id'], name='Local name')
    with target.connection() as connection:
        connection.execute("UPDATE saved_scorings SET created_by = 'bob' WHERE id = ?", (local['id'],))
    # The creator rule of the import: the creator in the document when that user is active here.
    assert saved_scorings.import_saved_scorings(target, document, creator=lambda package, _local: package or 'importer') == 1
    [replaced] = saved_scorings.list_saved_scorings(target)
    assert replaced['id'] == local['id'] and replaced['name'] == 'Imported name' and replaced['pinned']
    assert replaced['created_by'] == 'ana'

    # A star of the workspace stays with whoever gave it when the imported one has none.
    saved_scorings.update_saved_scoring(target, local['id'], name='Starred here', username='bob')
    with target.connection() as connection:
        connection.execute("UPDATE saved_scorings SET created_by = 'bob' WHERE id = ?", (local['id'],))
    document['saved_scorings'][0].update(pinned=False, name='Unstarred there', created_by='carol')
    saved_scorings.import_saved_scorings(target, document, creator=lambda package, _local: package or 'importer')
    [kept] = saved_scorings.list_saved_scorings(target)
    assert kept['name'] == 'Unstarred there' and kept['pinned'] and kept['created_by'] == 'bob'


def test_an_import_prepares_only_its_favourite_scorings_and_tells_its_progress(tmp_path):
    source = _workspace(tmp_path, 'source')
    ids = _three_cdrs(source, tmp_path / 'source')
    for levels in (['Operator'], ['Operator', 'Region']):
        used, _ = saved_scorings.save_saved_scoring(source, ids, levels, 'NSA')
        saved_scorings.update_saved_scoring(source, used['id'], pinned=True, username='ana')
    document = json.loads(json.dumps(saved_scorings.saved_scorings_document(source, favourites_only=True)))
    target = _workspace(tmp_path, 'target')
    # A Saved Scoring of an earlier import still waits for CDRs this workspace does not have.
    waiting = {**document['saved_scorings'][0], 'cdrs': [{'sha256': 'f' * 64, 'name': 'Elsewhere.xlsx', 'kind': 'data'}]}
    saved_scorings.import_saved_scorings(target, {**document, 'saved_scorings': [waiting]})
    _three_cdrs(target, tmp_path / 'target')

    phases: list[tuple[str, float]] = []
    assert saved_scorings.import_saved_scorings(target, document, progress=lambda phase, share: phases.append((phase, share))) == 2
    # The CDRs are identified by their files once, and only the two Saved Scorings of the package are prepared.
    assert [phase for phase, _share in phases if phase.startswith('preparing')] == [
        'preparing Saved Scoring 1 of 2', 'preparing Saved Scoring 2 of 2']
    assert any(phase.startswith('identifying CDR 1 of 3') for phase, _share in phases)
    assert [share for _phase, share in phases] == sorted(share for _phase, share in phases)
    assert sum(bool(item['dataset_ids']) for item in saved_scorings.list_saved_scorings(target)) == 2


def test_a_cdr_file_that_only_moved_keeps_its_hash(tmp_path):
    import os

    from src.modules.scoring.scoring_history import HISTORY_FILES_TABLE, ensure_history_tables, file_sha256

    repository = _workspace(tmp_path, 'workspace')
    [dataset_id, *_rest] = _three_cdrs(repository, tmp_path / 'workspace')
    ensure_history_tables(repository)
    row = next(item for item in repository.list_datasets() if int(item['id']) == dataset_id)
    known = file_sha256(repository, row)
    # Moved (a renamed workspace), with its size and modification time: it is not read again.
    moved = tmp_path / 'moved.xlsx'
    os.rename(row['stored_path'], moved)
    stat = moved.stat()
    moved.write_text('X' * stat.st_size, encoding='utf-8')
    os.utime(moved, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with repository.connection() as connection:
        connection.execute('UPDATE datasets SET stored_path = ? WHERE id = ?', (str(moved), dataset_id))
    row = next(item for item in repository.list_datasets() if int(item['id']) == dataset_id)
    assert file_sha256(repository, row) == known
    with repository.connection() as connection:
        assert connection.execute(f'SELECT stored_path FROM {HISTORY_FILES_TABLE} WHERE dataset_id = ?',
                                  (dataset_id,)).fetchone()[0] == str(moved)


def test_the_result_a_saved_scoring_had_is_found_while_it_is_calculated_again(tmp_path):
    """Phase 6 of ticket #244: while a Saved Scoring is calculated again (its result emptied), the last result served of
    it is found (in Redis, else its file in the Scoring cache) for the page to show meanwhile."""
    from src.modules.core import workspace_cache

    repository = _workspace(tmp_path, 'workspace')
    ids = _three_cdrs(repository, tmp_path / 'workspace')
    saved_scoring, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator'], 'NSA')
    filter_id = int(saved_scoring['id'])
    assert app_module._previous_saved_scoring_result(repository, filter_id) is None  # noqa: SLF001
    folder = workspace_cache.of_database(repository.db_path, workspace_cache.SCORING) / app_module.SCORING_RESULTS_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    packed = gzip.compress(json.dumps({'views': {'operator': ['kept']}}).encode('utf-8'))
    (folder / f'{filter_id}-0123456789abcdef0123.json.gz').write_bytes(packed)
    (folder / f'{filter_id + 1}-0123456789abcdef0123.json.gz').write_bytes(b'another scoring')
    found, when = app_module._previous_saved_scoring_result(repository, filter_id)  # noqa: SLF001
    assert found == packed and when[:4].isdigit()
    assert app_module._previous_saved_scoring_result(repository, filter_id, read=False) == (None, when)  # noqa: SLF001
    script = (Path(__file__).parents[2] / 'src/web_interface/static/js/scoring/scoring.js').read_text(encoding='utf-8')
    assert "payload.previous_result?.url" in script and 'currentResults?.previousUrl === previousUrl' in script
