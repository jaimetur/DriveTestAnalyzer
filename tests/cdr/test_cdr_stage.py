"""Final, Weekly and Daily CDRs: the stage suggested from the file name and the CDRs of the combined tables."""

from io import BytesIO
from pathlib import Path

import pandas as pd

import src.DriveTestAnalyzer as core
from tests.conftest import wait_for_background_dataset_work
from src.modules.cdr.cdr_stage import combined_inclusion, infer_cdr_stage
from src.modules.core.repository import local_now_iso


def login(client, username='super', password='super123'):
    client.cookies.clear()
    response = client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)
    assert response.status_code == 303


def add_cdr(tmp_path: Path, name: str, kind: str, rows: pd.DataFrame, stage: str, nr_mode: str = 'SA') -> int:
    repository = core.repository
    source = tmp_path / name
    source.write_text('test source', encoding='utf-8')
    dataset_id, _created = repository.add_dataset(name, str(source), 'super')
    repository.replace_dataset_rows(dataset_id, rows)
    repository.update_dataset_profile(
        dataset_id, status='ready', progress=100, dataset_kind=kind, nr_mode=nr_mode, cdr_stage=stage,
        row_count=len(rows), column_count=len(rows.columns), processed_at=local_now_iso(),
    )
    repository.copy_dataset_rows_to_reporting(dataset_id, kind)
    return dataset_id


def voice(join_ids: list[str], day: str, campaign: str = 'UK_Q3_SA_2026') -> pd.DataFrame:
    return pd.DataFrame({
        'JOIN_ID': join_ids, 'Operator': ['Vodafone'] * len(join_ids), 'Campaign': [campaign] * len(join_ids),
        'Session_ID_A': list(range(1, len(join_ids) + 1)), 'Call_Status': ['Failed'] * len(join_ids),
        'status': ['Failed'] * len(join_ids), 'Call_Start_Time': [f'{day} 10:00:00'] * len(join_ids),
    })


def combined_ids(kind: str = 'voice') -> set[int]:
    with core.repository.connection() as connection:
        return {int(row[0]) for row in connection.execute(f'SELECT DISTINCT dataset_id FROM reporting_rows_{kind}')}


def test_stage_is_suggested_from_the_file_name():
    assert infer_cdr_stage('NetCheck_UK_CDR_Voice_2026_Q1.xlsm') == 'final'
    assert infer_cdr_stage('20251021_UK Q3 Voice CDR 20250903-20251011.xlsm') == 'final'
    assert infer_cdr_stage('UK Q3 Voice Final 20261010.xlsx') == 'final'
    assert infer_cdr_stage('20260921_UK_Voice.xlsx') == 'final'
    assert infer_cdr_stage('UK_Voice_CDR_20260921.xlsx') == 'daily'
    assert infer_cdr_stage('Voice_Daily_2026-09-21.csv') == 'daily'
    assert infer_cdr_stage('UK_Q3_SA_2026_Voice_DailyCDR.xlsx') == 'daily'
    assert infer_cdr_stage('20260910 Weekly Voice CDR UK Q3 NSA 20260901 - 20260909.xlsx') == 'weekly'
    assert infer_cdr_stage('UK_Voice_CDR_Semana_36.xlsx') == 'weekly'
    assert infer_cdr_stage('UK_Voice_CDR_wk36.xlsx') == 'weekly'
    assert infer_cdr_stage('UK Q3 Voice Final week 6.xlsx') == 'final'


def test_upload_saves_the_cdr_type_and_existing_cdrs_are_final(client, tmp_path):
    login(client)
    response = client.post(
        '/datasets-analysis/upload',
        data={'dataset_kinds': ['voice', 'voice'], 'cdr_stages': ['daily', '']},
        files=[('dataset_files', ('UK_Voice_20260921.csv', BytesIO(b'Operator,Call_Status\nEE,Failed\n'), 'text/csv')),
               ('dataset_files', ('UK_Voice_Q3.csv', BytesIO(b'Operator,Call_Status\nEE,Failed\n'), 'text/csv'))],
        follow_redirects=False,
    )
    assert response.status_code == 303
    stages = {row['file_name']: row['cdr_stage'] for row in core.repository.list_datasets()}
    assert stages == {'UK_Voice_20260921.csv': 'daily', 'UK_Voice_Q3.csv': 'final'}
    assert client.post('/datasets-analysis/upload', data={'dataset_kinds': 'voice', 'cdr_stages': 'monthly'},
                       files={'dataset_files': ('x.csv', BytesIO(b'a\n1\n'), 'text/csv')}).status_code == 422


def test_final_cdrs_replace_the_daily_cdrs_of_their_campaign_in_the_combined_tables(client, tmp_path):
    login(client)
    day_one = add_cdr(tmp_path, 'UK_Voice_20260921.xlsx', 'voice', voice(['0xA', '0xB'], '2026-09-21'), 'daily')
    day_two = add_cdr(tmp_path, 'UK_Voice_20260922.xlsx', 'voice', voice(['0xC'], '2026-09-22'), 'daily')
    core.sync_combined_cdr_inclusion()
    # Incremental Daily CDRs are all included until the Final CDR arrives.
    assert combined_ids() == {day_one, day_two}
    final = add_cdr(tmp_path, 'UK_Voice_Q3_Final.xlsx', 'voice', voice(['0xA', '0xC'], '2026-09-30'), 'final')
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    assert combined_ids() == {final}
    assert inclusion[day_one]['included'] is False and 'Final CDR' in inclusion[day_one]['reason']
    assert core.combined_cdr_integrity('voice')['has_missing_rows'] is False

    # A Daily CDR can still be included by hand, and the Final CDR excluded; the combined tables
    # follow in a background job of the CDR Tables Updates card.
    assert client.post(f'/workspace/datasets/{day_two}/in-combined', json={'in_combined': 'yes'}).status_code == 200
    jobs = [job for job in core.AUTO_CALCULATED_FIELD_JOBS.values() if job.get('operation') == 'combined_inclusion']
    assert jobs and core.repository.get_dataset(day_two)['in_combined'] == 'yes'
    wait_for_background_dataset_work()
    assert combined_ids() == {final, day_two}
    changed = client.post(f'/workspace/datasets/{final}/in-combined', json={'in_combined': 'no'}).json()
    assert changed['combined'][str(day_one)]['included'] is True and changed['combined'][str(final)]['in_combined'] == 'no'
    wait_for_background_dataset_work()
    assert combined_ids() == {day_one, day_two}
    finished = [job for job in core.AUTO_CALCULATED_FIELD_JOBS.values() if job.get('operation') == 'combined_inclusion']
    assert finished and all(job['status'] == 'ready' for job in finished)
    assert 'Combined CDR tables updated: 1 CDR added, 1 removed' in {job['message'] for job in finished}
    client.post(f'/workspace/datasets/{final}/in-combined', json={'in_combined': 'auto'})
    client.post(f'/workspace/datasets/{day_two}/in-combined', json={'in_combined': 'auto'})

    # Marking the Final CDR as Daily brings its Daily CDRs back; deleting it does too.
    moved = client.post(f'/workspace/datasets/{final}/cdr-stage', json={'cdr_stage': 'daily'})
    assert moved.status_code == 200 and moved.json()['combined'][str(day_one)]['included'] is True
    client.post(f'/workspace/datasets/{final}/cdr-stage', json={'cdr_stage': 'final'})
    wait_for_background_dataset_work()
    assert combined_ids() == {final}
    assert client.post(f'/datasets-analysis/delete/{final}', follow_redirects=False).status_code == 303
    wait_for_background_dataset_work()
    assert combined_ids() == {day_one, day_two}
    assert client.post(f'/workspace/datasets/{day_one}/cdr-stage', json={'cdr_stage': 'monthly'}).status_code == 422
    assert client.post(f'/workspace/datasets/{day_one}/in-combined', json={'in_combined': 'include'}).status_code == 422


def test_a_cumulative_daily_cdr_replaces_the_previous_ones_in_the_combined_tables(client, tmp_path):
    login(client)
    first = add_cdr(tmp_path, 'UK_Voice_20260921.xlsx', 'voice', voice(['0xA', '0xB'], '2026-09-21'), 'daily')
    second = add_cdr(tmp_path, 'UK_Voice_20260922.xlsx', 'voice', voice(['0xA', '0xB', '0xC'], '2026-09-22'), 'daily')
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    assert inclusion[first]['included'] is False and 'newer Daily CDR' in inclusion[first]['reason']
    assert combined_ids() == {second}


def test_a_cumulative_daily_cdr_that_drops_a_few_calls_still_replaces_the_previous_one(client, tmp_path):
    login(client)
    calls = [f'0x{position:02X}' for position in range(40)]
    # The newer cumulative CDR leaves out one call of the older one (the provider invalidated it): 1 of 40 is missing.
    first = add_cdr(tmp_path, 'UK_Voice_20260921.xlsx', 'voice', voice(calls, '2026-09-21'), 'daily')
    second = add_cdr(tmp_path, 'UK_Voice_20260922.xlsx', 'voice', voice([*calls[1:], '0xNEW'], '2026-09-22'), 'daily')
    # Incremental CDRs share no calls, or too few of them: the third one, with 3 of the 40 calls, stays.
    third = add_cdr(tmp_path, 'UK_Voice_20260923.xlsx', 'voice', voice([*calls[:3], '0xOWN'], '2026-09-23'), 'daily')
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    assert inclusion[second]['included'] is True
    assert inclusion[third]['included'] is True
    # Only the newest Daily CDR is checked for the first one: the third holds too few of its calls.
    assert inclusion[first]['included'] is True
    core.repository.delete_dataset(third)
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    assert inclusion[first]['included'] is False
    assert inclusion[first]['reason'] == 'Every call but 1 is in the newer Daily CDR UK_Voice_20260922.xlsx'
    assert combined_ids() == {second}


def test_a_weekly_cdr_replaces_the_daily_cdrs_it_contains_until_the_final_cdr_arrives(client, tmp_path):
    login(client)
    daily = add_cdr(tmp_path, 'UK_Voice_20260921.xlsx', 'voice', voice(['0xA', '0xB'], '2026-09-21'), 'daily')
    weekly = add_cdr(tmp_path, 'UK_Voice_Weekly_W39.xlsx', 'voice', voice(['0xA', '0xB', '0xC'], '2026-09-27'), 'weekly')
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    assert inclusion[daily]['included'] is False
    assert inclusion[daily]['reason'] == 'Every call is in the newer Weekly CDR UK_Voice_Weekly_W39.xlsx'
    assert inclusion[weekly]['included'] is True and inclusion[weekly]['stage'] == 'weekly'
    final = add_cdr(tmp_path, 'UK_Voice_Q3_Final.xlsx', 'voice', voice(['0xA', '0xB', '0xC'], '2026-09-30'), 'final')
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    assert inclusion[weekly]['reason'] == 'Replaced by the Final CDR UK_Voice_Q3_Final.xlsx'
    assert combined_ids() == {final}


def test_daily_cdrs_in_a_weekly_cdr_stay_out_when_newer_daily_cdrs_follow_it(client, tmp_path):
    login(client)
    first = add_cdr(tmp_path, 'UK_Voice_20260921.xlsx', 'voice', voice(['0xA'], '2026-09-21'), 'daily')
    weekly = add_cdr(tmp_path, 'UK_Voice_Weekly_W39.xlsx', 'voice', voice(['0xA', '0xB'], '2026-09-27'), 'weekly')
    later = add_cdr(tmp_path, 'UK_Voice_20260928.xlsx', 'voice', voice(['0xC'], '2026-09-28'), 'daily')
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    # The incremental Daily CDR of the next week does not hide that the Weekly CDR holds the first one.
    assert inclusion[first]['reason'] == 'Every call is in the newer Weekly CDR UK_Voice_Weekly_W39.xlsx'
    assert combined_ids() == {weekly, later}


def test_a_weekly_cdr_in_a_newer_daily_cdr_stays_and_the_daily_cdr_adds_only_its_later_days(client, tmp_path):
    """Ticket #213: NetCheck removes calls from the Weekly CDR after its review; a cumulative Daily CDR delivered before it
    still has them. The Weekly CDR stays, and the Daily CDR read with it gives only its days after the Weekly CDR."""
    from src.modules.cdr import cdr_store
    from src.modules.cdr.cdr_stage import row_windows

    login(client)
    week = ['2026-11-17', '2026-11-18', '2026-11-19', '2026-11-20', '2026-11-21']
    reviewed = voice([f'0x{position}' for position in range(1, 41)], week[0]).assign(
        Call_Start_Time=[f'{week[position % 5]} 10:00:00' for position in range(40)])
    daily_rows = pd.concat([
        voice(['0xREMOVED'], '2026-11-19'), reviewed,
        voice(['0xD1', '0xD2'], '2026-11-22'), voice(['0xD3'], '2026-11-23'),
    ], ignore_index=True)
    older = add_cdr(tmp_path, 'UK_Voice_CDR_20261120.xlsx', 'voice', reviewed.iloc[:10], 'daily')
    daily = add_cdr(tmp_path, 'UK_Voice_CDR_20261124.xlsx', 'voice', daily_rows, 'daily')
    weekly = add_cdr(tmp_path, 'UK_Voice_Weekly_W47.xlsx', 'voice', reviewed, 'weekly')
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    assert inclusion[weekly]['included'] is True
    assert inclusion[weekly]['reason'].endswith('; up to 2026-11-21 it is read instead of the newer Daily CDR UK_Voice_CDR_20261124.xlsx')
    assert inclusion[daily]['included'] is True and inclusion[daily]['after_day'] == '2026-11-21'
    assert inclusion[daily]['reason'].endswith('; read with the Weekly CDR UK_Voice_Weekly_W47.xlsx, only its days after 2026-11-21')
    assert combined_ids() == {weekly, daily}
    # CDRs used (Scoring) lists the CDRs of the campaign left out, with the reason.
    from src.modules.scoring.scoring_selection import left_out_cdrs
    left_out = left_out_cdrs(core.repository, 'SA', [weekly, daily], {weekly: ['UK_Q3_SA_2026'], daily: ['UK_Q3_SA_2026']})
    assert [(entry['id'], entry['stage_label']) for entry in left_out] == [(older, 'Daily')]
    assert left_out[0]['reason'].startswith('Every call is in the newer')
    # Read together, the Daily CDR gives its last two days only; read alone, every row.
    assert row_windows(core.repository) == {daily: '2026-11-21'}
    assert row_windows(core.repository, [daily]) == {}
    later = core.repository.load_dataset_rows(daily, ['JOIN_ID'], {}, after_day='2026-11-21')
    assert sorted(later['JOIN_ID']) == ['0xD1', '0xD2', '0xD3']
    assert len(core.repository.load_dataset_rows(daily, ['JOIN_ID'], {})) == 44
    # The views of the copies (PPT Designer, AI Assistant) leave out its days the Weekly CDR has.
    included = cdr_store.included_cdrs(core.repository)
    assert included[cdr_store.WINDOWS_KEY] == {daily: '2026-11-21'}
    manifests, signature = cdr_store._catalog_inputs(core.repository.db_path, included)
    assert signature.get('windows', {str(daily): '2026-11-21'}) == {str(daily): '2026-11-21'}
    for manifest in manifests['voice']:
        if manifest['dataset_id'] == daily:
            sql = cdr_store._view_sql('voice', [manifest], Path(tmp_path))
            assert f"<= '2026-11-21'" in sql and f'= {daily} AND' in sql


def voice_days(days: list[str], campaign: str, prefix: str) -> pd.DataFrame:
    """One call per day, with JOIN_IDs of their own (no CDR contains the calls of another)."""
    frame = voice([f'{prefix}{position}' for position in range(len(days))], days[0], campaign)
    return frame.assign(Call_Start_Time=[f'{day} 10:00:00' for day in days])


def test_final_and_weekly_cdrs_replace_the_cdrs_whose_dates_they_cover(client, tmp_path):
    login(client)
    weekly = add_cdr(tmp_path, 'UK_Voice_Weekly_W42.xlsx', 'voice',
                     voice_days(['2026-10-01', '2026-10-20'], 'UK_W42_Q4_SA_2026', 'w'), 'weekly')
    daily = add_cdr(tmp_path, 'UK_Voice_20261005.xlsx', 'voice', voice_days(['2026-10-05'], 'UK_D_Q4_SA_2026', 'd'), 'daily')
    later = add_cdr(tmp_path, 'UK_Voice_20261025.xlsx', 'voice',
                    voice_days(['2026-10-25', '2026-11-02'], 'UK_L_Q4_SA_2026', 'l'), 'daily')
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    # A Weekly CDR covers the dates of a Daily CDR of another Campaign value.
    assert inclusion[daily]['reason'] == 'Its dates (2026-10-05) are covered by the Weekly CDR UK_Voice_Weekly_W42.xlsx'
    assert combined_ids() == {weekly, later}

    # A Flex Final CDR never replaces the CDRs of the campaign of the whole country, whatever their dates.
    local = add_cdr(tmp_path, 'UK_Voice_London_Final.xlsx', 'voice',
                    voice_days(['2026-10-01', '2026-10-30'], 'UK_Flex_London_2026', 'f'), 'final')
    core.sync_combined_cdr_inclusion()
    assert combined_ids() == {weekly, later, local}

    final = add_cdr(tmp_path, 'UK_Voice_Final_Oct.xlsx', 'voice',
                    voice_days(['2026-10-01', '2026-10-30'], 'UK_Q4_SA_2026', 'x'), 'final')
    core.sync_combined_cdr_inclusion()
    inclusion = combined_inclusion(core.repository)
    assert inclusion[weekly]['included'] is False
    assert inclusion[weekly]['reason'] == 'Its dates (2026-10-01 to 2026-10-20) are covered by the Final CDR UK_Voice_Final_Oct.xlsx'
    assert inclusion[daily]['included'] is False
    # Partly overlapping dates keep the CDR, with the days it shares in its reason.
    assert inclusion[later]['included'] is True and inclusion[later]['overlap_days'] == 6
    assert inclusion[later]['reason'].endswith('; 6 days of its dates are also in the Final CDR UK_Voice_Final_Oct.xlsx')
    assert combined_ids() == {later, local, final}


def test_weekly_and_daily_cards_show_only_with_cdrs(client, tmp_path):
    login(client)
    add_cdr(tmp_path, 'UK_Voice_Q3_Final.xlsx', 'voice', voice(['0xA'], '2026-09-30'), 'final')

    def card(page, name):
        return page.split(f'data-dataset-card="{name}"', 1)[1].split('>', 1)[0]

    page = client.get('/workspace').text
    assert ' hidden' in card(page, 'cdr-weekly') and ' hidden' in card(page, 'cdr-daily')
    weekly = add_cdr(tmp_path, 'UK_Voice_Weekly_W39.xlsx', 'voice', voice(['0xB'], '2026-09-27'), 'weekly')
    page = client.get('/workspace').text
    assert ' hidden' not in card(page, 'cdr-weekly') and ' hidden' in card(page, 'cdr-daily')
    weekly_card = page.split('data-dataset-card="cdr-weekly"', 1)[1].split('data-dataset-card="cdr-daily"', 1)[0]
    assert f'data-dataset-id="{weekly}"' in weekly_card and 'Weekly CDRs' in weekly_card
    assert '<option value="weekly" selected>Weekly</option>' in weekly_card


def test_workspace_shows_the_cdrs_in_cards_with_their_type_and_combined_state(client, tmp_path):
    login(client)
    daily = add_cdr(tmp_path, 'UK_Voice_20260921.xlsx', 'voice', voice(['0xA'], '2026-09-21'), 'daily')
    final = add_cdr(tmp_path, 'UK_Voice_Q3_Final.xlsx', 'voice', voice(['0xA'], '2026-09-30'), 'final')
    core.sync_combined_cdr_inclusion()
    page = client.get('/workspace').text
    final_card = page.split('data-dataset-card="cdr-final"', 1)[1].split('data-dataset-card="cdr-daily"', 1)[0]
    daily_card = page.split('data-dataset-card="cdr-daily"', 1)[1].split('data-dataset-card="network-inventory"', 1)[0]
    assert f'data-dataset-id="{final}"' in final_card and f'data-dataset-id="{daily}"' in daily_card
    assert 'data-dataset-cdr-stage-select' in final_card and 'data-dataset-combined-select' in daily_card
    assert 'Replaced by the Final CDR UK_Voice_Q3_Final.xlsx' in daily_card
    assert 'Active?' in final_card and '>Yes</span>' in final_card and 'Final CDRs are always included' in final_card
    assert '>No</span>' in daily_card
    assert 'Geographic Datasets' in page and 'Multivendor Mappings' in page and 'Network Inventories' in page
    status = client.get('/api/datasets/status').json()['datasets']
    entry = next(item for item in status if item['id'] == daily)
    assert entry['cdr_stage'] == 'daily' and entry['combined_included'] is False


def test_combined_tables_read_updating_while_they_follow_an_in_combined_change(client, tmp_path):
    login(client)
    final = add_cdr(tmp_path, 'UK_Voice_Q3_Final.xlsx', 'voice', voice(['0xA'], '2026-09-30'), 'final')
    core.sync_combined_cdr_inclusion()
    core.repository.update_dataset_profile(final, in_combined='no')
    workspace_id = core.active_workspace.id
    # The rows still differ from the included CDRs until the background job removes them.
    with core.AUTO_CALCULATED_FIELD_JOBS_LOCK:
        core.AUTO_CALCULATED_FIELD_JOBS['pending-sync'] = {
            'id': 'pending-sync', 'workspace_id': workspace_id, 'operation': 'combined_inclusion',
            'status': 'queued', 'completed': 0, 'total': 3, 'created_at': 0,
        }
    try:
        table = next(item for item in core.workspace_combined_tables(workspace_id=workspace_id) if item['kind'] == 'voice')
        assert table['has_missing_rows'] and table['is_recalculating'] and table['recreation_label'] == 'Updating'
        page = client.get('/workspace').text
        assert 'queue-row-not-combined' in page and 'active-row' not in page
    finally:
        with core.AUTO_CALCULATED_FIELD_JOBS_LOCK:
            core.AUTO_CALCULATED_FIELD_JOBS.pop('pending-sync', None)


def test_cdr_selectors_highlight_weekly_and_daily_cdrs(client, tmp_path):
    login(client)
    final = add_cdr(tmp_path, 'UK_Voice_Q3_Final.xlsx', 'voice', voice(['0xA'], '2026-09-30', 'UK_Q2_SA_2026'), 'final')
    weekly = add_cdr(tmp_path, 'UK_Voice_Weekly_W39.xlsx', 'voice', voice(['0xB'], '2026-09-27'), 'weekly')
    daily = add_cdr(tmp_path, 'UK_Voice_20260928.xlsx', 'voice', voice(['0xC'], '2026-09-28'), 'daily')
    core.sync_combined_cdr_inclusion()
    page = client.get('/scoring').text

    def option(dataset_id):
        return next(part for part in page.split('<label class="scoring-dataset-option"')[1:]
                    if f'value="{dataset_id}"' in part.split('</label>', 1)[0]).split('</label>', 1)[0]

    # Scoring lists the CDRs it uses read-only, the Weekly and Daily ones outlined as when they are uploaded.
    assert 'data-cdr-stage="final"' in option(final)
    assert 'data-cdr-stage="weekly"' in option(weekly)
    assert 'data-cdr-stage="daily"' in option(daily)
    # Every module lists its CDRs with the shared CDR list of app.js and app.css.
    styles = (Path(core.__file__).parent / 'web_interface/static/css/core/app.css').read_text(encoding='utf-8')
    assert '.auto-cdr[data-cdr-stage="daily"] { border: 1px dashed' in styles
    assert '.auto-cdr[data-cdr-stage="weekly"] { border: 1px dashed' in styles


def test_query_builder_chooses_its_cdrs_in_a_panel_per_type(client, tmp_path):
    login(client)
    final = add_cdr(tmp_path, 'UK_Voice_Q3_Final.xlsx', 'voice', voice(['0xA'], '2026-09-30'), 'final')
    weekly = add_cdr(tmp_path, 'UK_Voice_Weekly_W39.xlsx', 'voice', voice(['0xB'], '2026-09-27'), 'weekly')
    sources = {row['id']: row for row in client.get('/api/cdr-sources').json()}
    assert sources[final]['stage'] == 'final' and sources[final]['family'] == 'standard'
    assert sources[weekly]['stage'] == 'weekly' and sources[weekly]['kind'] == 'voice'
    assert sources[weekly]['period'].startswith('W39')
    assert sources[weekly]['campaigns'] == ['UK_Q3_SA_2026']
    assert client.post('/api/cdr-sources/selection', json={
        'picker': 'chart', 'action': 'select', 'selected': [final], 'family': 'standard',
    }).status_code == 204
    page = client.get('/query-builder').text
    # The sources list stays as the model of the choice, hidden; the panels check its options.
    assert '<select data-sql-datasets data-native-multiselect multiple hidden' in page
    voice_panel = page.split('data-sql-dataset-group="voice"', 1)[1].split('data-sql-dataset-group="speech"', 1)[0]
    assert f'value="{final}" data-sql-dataset-check data-kind="voice"' in voice_panel
    assert f'value="{weekly}" data-sql-dataset-check data-kind="voice"' in voice_panel
    assert '<span class="cdr-stage-badge" data-cdr-stage="weekly">Weekly</span>' in voice_panel
    assert 'No ready Data CDRs.' in page.split('data-sql-dataset-group="data"', 1)[1].split('data-sql-dataset-group="voice"', 1)[0]

