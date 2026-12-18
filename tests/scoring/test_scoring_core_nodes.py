"""GAP by core node: the tests of the operator of the core network of TMA scored apart by the PCG, MME/AMF and SMF/PGW
node that served them, against the reference, with where each node loses points and its signalling."""
from __future__ import annotations

import json
import time

import numpy as np
import pytest

import src.DriveTestAnalyzer as app_module
from src.modules.core.repository import Repository
from src.modules.scoring import saved_scorings
from src.modules.scoring import scoring as scoring_engine
from src.modules.scoring import scoring_core_nodes as core_nodes
from src.modules.scoring.scoring_export_panels import EXPORT_PANELS
from tests.scoring.test_scoring_exports import TEMPLATE
from tests.scoring.test_scoring_impact import _add_cdrs, _methodology
from tests.support.scoring_cdr_synthetic import netcheck_2026_configuration, synthetic_cdr_frames

NODES = ('cPCGGL01', 'cPCGBK01', 'cPCGGR01')


def with_core_nodes(frames: dict, seed: int = 1) -> dict:
    """The CDR rows with the TMA nodes of Vodafone UK: cPCGGL01 fails more data tests and more handovers (DNS)."""
    generator = np.random.default_rng(seed)
    result = {}
    for kind, frame in frames.items():
        frame = frame.copy()
        vodafone = frame['Operator'].eq('Vodafone UK').to_numpy()
        nodes = generator.choice(NODES, size=len(frame))
        bad = vodafone & (nodes == 'cPCGGL01')
        frame['TMA_PCG_ME'] = np.where(vodafone, nodes, None)
        frame['TMA_AMF_Node'] = np.where(vodafone, np.char.add(np.char.replace(nodes.astype(str), 'cPCG', 'cPCC'), '-MM'), None)
        frame['TMA_AMF_Handovers'] = np.where(vodafone, 10.0, np.nan)
        frame['TMA_AMF_Failed_Handovers'] = np.where(bad, 2.0, np.where(vodafone, .5, np.nan))
        frame['TMA_AMF_Failures'] = np.where(bad, 'L_HANDOVER REJECT: #11(UNKNOWN TARGETID) / #747(DNS LOOKUP FAILED)', None)
        if kind == 'data':
            frame.loc[bad & (generator.random(len(frame)) < .2), 'Test_Result'] = 'Failed'
        result[kind] = frame
    return result


def test_each_node_is_scored_apart_against_the_reference_and_a_problem_is_flagged():
    frames = with_core_nodes(synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=2))
    kwargs = {'baseline_operator': 'EE', 'configuration': netcheck_2026_configuration(), 'with_points_loss': False,
              'with_global_kpis': False}
    built = core_nodes.build(frames, scoring_engine.calculate_scoring, kwargs, 'EE')
    pcg = next(item for item in built['items'] if item['source'] == 'PCG')
    assert (pcg['operator'], pcg['reference'], pcg['campaign']) == ('Vodafone UK', 'EE', '2026-Q3')
    nodes = pcg['environments']['Combined']['nodes']
    assert {row['node'] for row in nodes} == set(NODES)
    worst = nodes[0]
    # The worst GAP first: the node that fails more, flagged with its score, KPIs and handovers.
    assert worst['node'] == 'cPCGGL01' and worst['gap'] < 0 and worst['score'] < worst['operator_score']
    assert any(flag.startswith('Score ') and ' pp below ' in flag for flag in worst['flags'])
    # Scored on the KPIs it measured (those listed are the furthest below the operator among them): its score and points
    # lost are those of its KPIs, none lost for a KPI without a sample.
    assert worst['kpis_measured'] == len(worst['kpis']) > core_nodes.KPIS_LISTED
    assert pcg['methodology_max'] == kwargs['configuration']['scope']['total_max_points']
    assert worst['max_points'] == pytest.approx(sum(kpi['max_points'] for kpi in worst['kpis']), abs=.01)
    assert worst['gap'] == pytest.approx(worst['node_vs_reference'] - worst['reference_points'], abs=.01)
    assert set(pcg['node_tests']) == set(NODES)
    assert sum(kpi['gap_operator'] for kpi in worst['kpis'] if kpi['gap_operator'] is not None) == pytest.approx(
        worst['gap_operator'], abs=.01 * len(worst['kpis']))
    assert worst['score'] == pytest.approx(100 * worst['points'] / worst['max_points'], abs=.01)
    assert sum(kpi['lost'] for kpi in worst['kpis']) <= worst['lost'] + .05
    assert worst['kpis'][0]['flagged'] and worst['kpis'][0]['score'] < worst['kpis'][0]['operator_score']
    handovers = next(row for row in worst['signalling'] if row['label'] == 'Handovers failed')
    assert handovers['flagged'] and handovers['rate'] == 20.0 and handovers['others'] == 5.0
    assert any('DNS LOOKUP FAILED' in flag for flag in worst['flags'])
    assert sum(row['share'] for row in nodes) == pytest.approx(100, abs=.2)
    # How the tests are spread among the nodes week by week, with their signalling.
    week = pcg['weeks'][0]
    assert set(week['nodes']) == set(NODES) and sum(entry['share'] for entry in week['nodes'].values()) == pytest.approx(100, abs=.2)
    # The MME/AMF nodes too.
    assert any(item['source'] == 'AMF' for item in built['items'])
    # Without TMA nodes there is nothing.
    assert core_nodes.build(synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=1), scoring_engine.calculate_scoring,
                            kwargs, 'EE') is None
    # The other operators calculated once and given to each node give what their rows repeated for each node give.
    repeated = core_nodes.build(frames, lambda frames, levels, **options: scoring_engine.calculate_scoring(frames, levels, **options),
                                kwargs, 'EE')
    assert json.dumps(built, sort_keys=True, default=str) == json.dumps(repeated, sort_keys=True, default=str)


def test_a_saved_scoring_of_cdrs_with_nodes_has_its_gap_by_core_node(client, tmp_path):
    assert client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False).status_code == 303
    active = app_module.active_workspace
    repository = Repository(active.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    methodology = _methodology('NetCheck_2026-Q3')
    repository.replace_scoring_profiles({'active_profile_id': methodology['id'], 'profiles': [methodology]})
    data = with_core_nodes(synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=1))
    ids = _add_cdrs(repository, tmp_path, data, '2026-Q3')
    # The GAP by Core Node is an optional step, off by default: the scoring is calculated without it.
    saved, _created = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin',
                                                        baseline_operator='EE')
    saved_scorings.calculate_saved_scoring(repository, saved['id'])
    result = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)
    assert result['status'] == 'completed', result.get('last_error')
    assert core_nodes.KEY not in result['result'] and saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'off'
    assert client.get(f"/api/scoring/saved-scorings/{saved['id']}/core-nodes").json()['state'] == 'off'
    # Switched on, the same Saved Scoring keeps its scores (the step is not part of its identity) and its GAP by core
    # node follows in the background.
    again, ready = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin',
                                                     baseline_operator='EE', area_summary={'core_nodes': True})
    assert again['id'] == saved['id'] and ready
    assert again['area_summary']['core_nodes'] == core_nodes.normalize_request(True)
    assert client.get(f"/api/scoring/saved-scorings/{saved['id']}/core-nodes").json()['state'] == 'calculating'
    deadline = time.monotonic() + 60
    while saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'calculating' and time.monotonic() < deadline:
        time.sleep(.2)
    result = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)
    assert core_nodes.KEY in result['result'], result['result'].get('warnings')
    assert any(json.loads(row['details']).get('saved_scoring_id') == saved['id']
               for row in repository.list_logs() if row['action'] == 'scoring_core_nodes_calculated')
    section = result['result'][core_nodes.KEY]
    url = f"/api/scoring/saved-scorings/{saved['id']}/core-nodes"
    assert client.get(url).json() == {'state': 'fresh'}
    assert client.post(url + '/scale?source=PCG&campaign=Q4&environment=Combined&scaled=true').status_code == 200
    assert any(event['action'] == 'scoring_core_nodes_scale' for event in repository.list_logs())
    assert client.get(url + '?poll=true&include_section=true').json() == {'state': 'fresh', 'core_nodes': section}
    assert section['reference'] == 'EE' and {item['source'] for item in section['items']} >= {'PCG', 'AMF'}
    assert section['items'][0]['environments']['Combined']['nodes'][0]['node'] in {'cPCGGL01', 'cPCCGL01-MM'}
    view = next(item for item in section['items'] if item['source'] == 'PCG')['environments']['Combined']
    assert len(view['nodes'][0]['kpis']) == view['nodes'][0]['kpis_measured']
    assert view['coverage']['not_applicable'] > 0
    assert view['coverage']['identified'] == view['tests']
    assert view['coverage']['unidentified'] == 0
    assert all(row['node'] != 'Not identified' for row in view['nodes'])
    # The PowerPoint has its ranking and where the flagged node loses points.
    from io import BytesIO
    from pptx import Presentation
    from src.modules.scoring.scoring_exports import export_scoring_powerpoint
    from tests.support.scoring_fixtures import export_panels_only
    job = {**saved_scorings.get_saved_scoring(repository, saved['id']), '_export_panels': export_panels_only('core_nodes.nodes')}
    deck = Presentation(BytesIO(export_scoring_powerpoint(job, result['result'], TEMPLATE, environments=['Combined'])))
    tables = [shape.table for slide in deck.slides for shape in slide.shapes if shape.name == 'Scoring Core Node KPIs']
    assert tables and all(len(table.rows) <= core_nodes.KPIS_LISTED + 2 for table in tables)
    titles = [slide.shapes.title.text_frame.text.replace('\n', ' ') for slide in deck.slides if slide.shapes.title is not None]
    assert any(title.startswith('GAP by core node — PCG / User Plane of ') and ' vs EE' in title for title in titles)
    assert any(title.startswith('Where cPCGGL01 loses points — PCG / User Plane of ') for title in titles)
    # The card is one of the panels of the exports.
    # The card is the panel of its own tab in the exports; a setting saved when it was a panel of GAP Analysis is kept.
    node_panels = dict((key, panels) for key, _label, panels in EXPORT_PANELS)['core_nodes']
    assert [panel[0] for panel in node_panels] == ['nodes']
    from src.modules.scoring.scoring_export_panels import normalize_export_panels
    assert normalize_export_panels({'gap': {'core_nodes': {'exportable': False, 'operators': 'all'}}})['core_nodes']['nodes'] \
        == {'exportable': False, 'operators': 'all'}
    from src.modules.scoring.scoring_reports import _normalize_options
    assert _normalize_options({'gap': {'core_nodes': False}})['core_nodes'] == {'nodes': False}


def test_calculate_scoring_calculates_the_gap_by_core_node_of_a_scoring_already_calculated(client, tmp_path, monkeypatch):
    """Switched on (or with other settings) in a scoring whose scores are up to date, Calculate Scoring and Update Favourite
    calculate it at once, without its tab being opened (ticket #286)."""
    assert client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False).status_code == 303
    active = app_module.active_workspace
    repository = Repository(active.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    methodology = _methodology('NetCheck_2026-Q3')
    repository.replace_scoring_profiles({'active_profile_id': methodology['id'], 'profiles': [methodology]})
    ids = _add_cdrs(repository, tmp_path, with_core_nodes(synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=1)), '2026-Q3')
    saved, _created = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin',
                                                        baseline_operator='EE')
    saved_scorings.calculate_saved_scoring(repository, saved['id'])
    finished = saved_scorings.get_saved_scoring(repository, saved['id'])['finished_at']
    queued = []
    monkeypatch.setattr(app_module, '_queue_core_nodes', lambda _repository, filter_id, username='system': queued.append((filter_id, username)))
    selection = {'dataset_ids': ids, 'aggregation_levels': ['Operator', 'Campaign'], 'nr_mode': 'NSA', 'baseline_operator': 'EE'}
    url = '/api/scoring/saved-scorings'
    # Off, there is nothing to calculate.
    assert client.post(url, json=selection).json()['cached'] and not queued
    answer = client.post(url, json={**selection, 'area_summary': {'core_nodes': True}}).json()
    assert answer['cached'] and answer['saved_scoring']['id'] == saved['id'] and answer['saved_scoring']['area_summary']['core_nodes']
    assert queued == [(saved['id'], 'admin')]
    assert any(json.loads(row['details']).get('source') == 'Calculate Scoring' for row in repository.list_logs()
               if row['action'] == 'scoring_core_nodes_requested')
    # Calculated, it is not calculated again until its settings change (here by Update Favourite, which keeps them).
    assert saved_scorings.refresh_core_nodes(repository, saved['id'])
    client.post(url, json={**selection, 'area_summary': {'core_nodes': True}})
    assert len(queued) == 1
    edited = client.post(f"{url}/{saved['id']}/edit", json={**selection, 'area_summary': {'core_nodes': {'sources': ['PCG'], 'min_tests': 10}}}).json()
    assert edited['changed'] is False and edited['saved_scoring']['area_summary']['core_nodes']['min_tests'] == 10
    assert len(queued) == 2
    # While its scoring is calculated again it waits for it: its CDRs do have TMA Logs.
    for status, state in (('queued', 'waiting'), ('processing', 'waiting'), ('failed', 'failed'), ('completed', 'stale')):
        with repository.connection() as connection:
            connection.execute(f'UPDATE {saved_scorings.SAVED_SCORINGS_TABLE} SET status = ? WHERE id = ?', (status, saved['id']))
        assert client.get(f"{url}/{saved['id']}/core-nodes?poll=true").json() == {'state': state}
    assert len(queued) == 2
    # A step switched on meanwhile is kept with the calculation running, which is not started again.
    with repository.connection() as connection:
        connection.execute(f"UPDATE {saved_scorings.SAVED_SCORINGS_TABLE} SET status = 'processing' WHERE id = ?", (saved['id'],))
    answer = client.post(url, json={**selection, 'area_summary': {'core_nodes': True, 'methodology_impact': True}}).json()
    assert answer['cached'] and answer['saved_scoring']['status'] == 'processing'
    assert answer['saved_scoring']['area_summary']['methodology_impact'] is True and len(queued) == 2
    with repository.connection() as connection:
        connection.execute(f"UPDATE {saved_scorings.SAVED_SCORINGS_TABLE} SET status = 'completed' WHERE id = ?", (saved['id'],))
    # The scores are the same ones.
    assert saved_scorings.get_saved_scoring(repository, saved['id'])['finished_at'] == finished
    # Switched on while the scores are being calculated, it is queued when they end.
    client.post(url, json=selection)
    after, original = [], saved_scorings._attach_mapping_boundaries

    def switched_on_meanwhile(*args):
        client.post(url, json={**selection, 'area_summary': {'core_nodes': True}})
        return original(*args)
    monkeypatch.setattr(saved_scorings, '_attach_mapping_boundaries', switched_on_meanwhile)
    monkeypatch.setattr(saved_scorings, 'CORE_NODES_QUEUE', lambda _repository, filter_id: after.append(filter_id))
    monkeypatch.setattr(app_module, '_queue_saved_scoring_calculation', lambda *_args, **_kwargs: None)
    assert client.post(url, json={**selection, 'force': True}).json()['saved_scoring']['area_summary'].get('core_nodes') is None
    saved_scorings.calculate_saved_scoring(repository, saved['id'])
    assert after == [saved['id']]


def test_enrichment_fields_never_outdate_a_saved_scoring_and_its_gap_by_core_node_is_updated_alone(client, tmp_path, monkeypatch):
    assert client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False).status_code == 303
    active = app_module.active_workspace
    repository = Repository(active.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    methodology = _methodology('NetCheck_2026-Q3')
    repository.replace_scoring_profiles({'active_profile_id': methodology['id'], 'profiles': [methodology]})
    data = with_core_nodes(synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=1))
    ids = _add_cdrs(repository, tmp_path, data, '2026-Q3')
    saved, _created = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin',
                                                        baseline_operator='EE', area_summary={'core_nodes': True})
    # (Its GAP by core node calculated with its scoring.)
    monkeypatch.setattr(saved_scorings, 'CORE_NODES_QUEUE', None)
    saved_scorings.calculate_saved_scoring(repository, saved['id'])
    # Its fingerprint leaves the fields other sources add (TMA_, SO_, CA_) out: new ones never make it outdated.
    _sources, _campaigns, before = saved_scorings._source_snapshot(repository, ids, expected_nr_mode='NSA')
    original = repository.list_dataset_row_columns
    monkeypatch.setattr(repository, 'list_dataset_row_columns', lambda dataset_id: [*original(dataset_id), 'SO_Seconds', 'CA_PCC_Band'])
    _sources, _campaigns, after = saved_scorings._source_snapshot(repository, ids, expected_nr_mode='NSA')
    assert after == before
    monkeypatch.setattr(repository, 'list_dataset_row_columns', original)
    # A result saved while they were part of its identity takes the identity without them, once.
    legacy = saved_scorings._prepare_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', baseline_operator='EE',
                                                   with_enrichment=True, with_auto_fields=True)
    with repository.connection() as connection:
        connection.execute(f'UPDATE {saved_scorings.SAVED_SCORINGS_TABLE} SET result_key = ? WHERE id = ?',
                           (legacy['result_key'], saved['id']))
    # (Run once per workspace, when the application starts: run again here.)
    repository.set_workspace_state(saved_scorings.ENRICHMENT_REKEY_STATE_KEY, '')
    assert saved_scorings.rekey_without_enrichment(repository) == 1
    found = saved_scorings.find_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', baseline_operator='EE')
    assert found['up_to_date'] and saved_scorings.rekey_without_enrichment(repository) == 0
    # Its GAP by core node follows the TMA fields its CDRs have (here their node fields, without TMA Logs written).
    assert saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'fresh'
    from src.modules.cdr import tma_logs
    tma_logs.ensure_table(repository)
    with repository.connection() as connection:
        for dataset_id in ids:
            connection.execute(f"INSERT INTO {tma_logs.FILLS_TABLE} (dataset_id, version, cdr_revision, tests, matched, filled_at) "
                               "VALUES (?, 'v1', 'r', 10, 5, 'now')", (dataset_id,))
    assert saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'stale'
    assert saved_scorings.refresh_core_nodes(repository, saved['id'])
    assert saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'fresh'
    with repository.connection() as connection:
        connection.execute(f"UPDATE {tma_logs.FILLS_TABLE} SET version = 'v2'")
    assert saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'stale'
    # Polling must not restart a failed or stopped job. Another replica's job appears in both views.
    url = f"/api/scoring/saved-scorings/{saved['id']}/core-nodes?poll=true&include_section=true"
    assert client.get(url).json() == {'state': 'stale'}
    with monkeypatch.context() as patch:
        from src.modules.core import job_queue
        patch.setattr(job_queue, 'enabled', lambda: True)
        patch.setattr(job_queue, 'active_jobs', lambda kind: [
            {'workspace': str(repository.db_path.resolve()), 'payload': {'filter_id': saved['id']}, 'status': 'running'}])
        assert client.get(url).json() == {'state': 'calculating'}
        assert any(job['status'] == 'processing' for job in saved_scorings.core_nodes_tasks(repository.db_path))
    # Opened, its step switched on, it is calculated again in the background at once.
    page = client.get(f"/api/scoring/saved-scorings/{saved['id']}/core-nodes")
    assert page.status_code == 200 and page.json()['state'] == 'calculating'
    assert any(json.loads(row['details']).get('automatic') for row in repository.list_logs()
               if row['action'] == 'scoring_core_nodes_requested')
    # Other settings of its step calculate it again too; switched off, it is neither shown nor calculated.
    deadline = time.monotonic() + 60
    while saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'calculating' and time.monotonic() < deadline:
        time.sleep(.2)
    assert saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'fresh'
    saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin', baseline_operator='EE',
                                      area_summary={'core_nodes': {'sources': ['PCG'], 'min_tests': 10}})
    assert saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'stale'
    saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin', baseline_operator='EE')
    assert saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'off'
    assert core_nodes.KEY not in saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)['result']
    assert not saved_scorings.refresh_core_nodes(repository, saved['id'])


def test_the_settings_of_the_gap_by_core_node_step():
    defaults = core_nodes.normalize_request(True)
    assert defaults == {'sources': ['PCG', 'AMF', 'SMF'], 'min_tests': 30, 'score_flag_points': 2.0, 'kpi_flag_points': 15.0,
                        'signalling_flag_ratio': 1.5}
    assert core_nodes.normalize_request(None) is None and core_nodes.normalize_request(False) is None
    assert core_nodes.normalize_request({'enabled': False}) is None
    chosen = core_nodes.normalize_request({'sources': ['smf', 'pcg', 'other'], 'min_tests': '50', 'kpi_flag_points': -3,
                                           'signalling_flag_ratio': 2})
    assert chosen['sources'] == ['PCG', 'SMF'] and chosen['min_tests'] == 50
    assert chosen['kpi_flag_points'] == 15.0 and chosen['signalling_flag_ratio'] == 2.0
    # Only its sources are scored, and nodes with fewer tests than its minimum are left out.
    frames = with_core_nodes(synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=2))
    kwargs = {'baseline_operator': 'EE', 'configuration': netcheck_2026_configuration(), 'with_points_loss': False,
              'with_global_kpis': False}
    calculate = scoring_engine.calculate_scoring
    only_pcg = core_nodes.build(frames, calculate, kwargs, 'EE', settings={**defaults, 'sources': ['PCG']})
    assert only_pcg and {item['source'] for item in only_pcg['items']} == {'PCG'}
    excluded = core_nodes.build(frames, calculate, kwargs, 'EE', settings={**defaults, 'min_tests': 100000})
    for item in excluded['items']:
        assert not item['environments'] and item['min_tests'] == 100000
        assert item['node_tests'] and max(item['node_tests'].values()) < item['min_tests']
    # The defaults give what the step gave before it had settings.
    assert json.dumps(core_nodes.build(frames, calculate, kwargs, 'EE', settings=defaults), sort_keys=True, default=str) \
        == json.dumps(core_nodes.build(frames, calculate, kwargs, 'EE'), sort_keys=True, default=str)


def test_the_deployment_waits_only_for_what_a_restart_would_lose(client, monkeypatch):
    class Asked:
        def __init__(self, host, method='GET'):
            self.client = type('Client', (), {'host': host})()
            self.method = method
    monkeypatch.setattr(app_module, '_workspace_background_tasks', lambda workspace: [
        {'id': 'saved-scoring:w:1', 'label': 'Saved Scoring', 'status': 'processing'},
        {'id': 'manual-backup:3', 'label': 'Backup', 'status': 'processing'}])
    monkeypatch.setitem(app_module.RADIOLOGS_RCA_STATE, 'busy', '')
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        app_module.deploy_readiness(Asked('10.0.0.5'))
    import json as json_module
    state = json_module.loads(app_module.deploy_readiness(Asked('127.0.0.1'), 0).body)
    assert not state['idle'] and any('Backup' in line for line in state['busy']) and any('Saved Scoring' in line for line in state['resumable'])
    # Asked to drain, the RadioLogs RCA starts no new day meanwhile.
    state = json_module.loads(app_module.deploy_readiness(Asked('127.0.0.1', 'POST'), 5).body)
    assert state['draining']
    monkeypatch.setitem(app_module.RADIOLOGS_RCA_STATE, 'drain_until', 0)


def test_a_gap_by_core_node_asked_while_it_is_being_calculated_is_calculated_again(tmp_path, monkeypatch):
    """Its scoring calculated again while it is being calculated (its result emptied meanwhile): the request of the new
    scoring is not lost, it is calculated once more when the running one ends."""
    repository = Repository(tmp_path / 'workspace.db')
    queued: list = []
    calls: list[int] = []

    def refresh(_repository, filter_id):
        calls.append(filter_id)
        key = (str((tmp_path / 'workspace.db').resolve()), int(filter_id))
        with saved_scorings._CORE_NODE_JOBS_GUARD:
            saved_scorings._CORE_NODE_JOBS.add(key)
            saved_scorings._CORE_NODE_RUNNING.add(key)
        try:
            if len(calls) == 1:
                # Asked meanwhile (its scoring finished again) and while waiting it is not asked twice.
                saved_scorings.queue_core_nodes(repository, filter_id, lambda _repository, run: queued.append(run))
                saved_scorings.queue_core_nodes(repository, filter_id, lambda _repository, run: queued.append(run))
                return False
            return True
        finally:
            with saved_scorings._CORE_NODE_JOBS_GUARD:
                saved_scorings._CORE_NODE_JOBS.discard(key)
                saved_scorings._CORE_NODE_RUNNING.discard(key)

    monkeypatch.setattr(saved_scorings, 'refresh_core_nodes', refresh)
    results: list[bool] = []
    saved_scorings.queue_core_nodes(repository, 7, lambda _repository, run: queued.append(run),
                                    lambda done, _seconds, _error: results.append(done))
    # Asked again while only waiting: one calculation.
    saved_scorings.queue_core_nodes(repository, 7, lambda _repository, run: queued.append(run))
    assert len(queued) == 1
    queued.pop(0)()
    assert results == [False] and len(queued) == 1
    queued.pop(0)()
    assert results == [False, True] and calls == [7, 7] and not queued
    assert not saved_scorings._CORE_NODE_JOBS and not saved_scorings._CORE_NODE_AGAIN


def test_the_gap_by_core_node_waiting_or_being_calculated_is_among_the_background_tasks(tmp_path):
    """Its tab says it is being calculated in the background: the panel of the background tasks shows it too, waiting and
    then being calculated, and no more once it ends."""
    import src.DriveTestAnalyzer as app_module

    repository = Repository(tmp_path / 'workspace.db')
    queued: list = []
    saved_scorings.queue_core_nodes(repository, 12, lambda _repository, run: queued.append(run))
    [task] = saved_scorings.core_nodes_tasks(tmp_path / 'workspace.db')
    assert task['id'] == 'saved-scoring-core-nodes:12' and task['label'] == 'GAP by Core Node #12'
    assert task['status'] == 'queued' and task['queued_at'] and task['started_at'] is None
    seen: list = []

    def refresh(_repository, filter_id):
        with saved_scorings.core_nodes_running(_repository, filter_id):
            seen.extend(saved_scorings.core_nodes_tasks(tmp_path / 'workspace.db'))
        return True

    saved_scorings.CORE_NODES_REFRESH, kept = refresh, saved_scorings.CORE_NODES_REFRESH
    try:
        queued.pop(0)()
    finally:
        saved_scorings.CORE_NODES_REFRESH = kept
    assert [item['status'] for item in seen] == ['processing'] and seen[0]['started_at']
    assert seen[0]['detail'] == 'Calculating the GAP by Core Node'
    assert saved_scorings.core_nodes_tasks(tmp_path / 'workspace.db') == [] and not saved_scorings._CORE_NODE_TIMES
    assert app_module._saved_scoring_core_nodes_tasks in app_module.BACKGROUND_TASK_PROVIDERS


def test_adding_or_removing_an_auto_calculated_field_never_outdates_a_saved_scoring(client, tmp_path, monkeypatch):
    """Ticket #244: the Auto-calculated Fields are no part of the identity of a Saved Scoring (the scoring reads none of
    them; a level or a filter on one names it in the identity of its selection)."""
    assert client.post('/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False).status_code == 303
    active = app_module.active_workspace
    repository = Repository(active.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    methodology = _methodology('NetCheck_2026-Q3')
    repository.replace_scoring_profiles({'active_profile_id': methodology['id'], 'profiles': [methodology]})
    ids = _add_cdrs(repository, tmp_path, synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=1), '2026-Q3')
    saved, _created = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin',
                                                        baseline_operator='EE')
    monkeypatch.setattr(saved_scorings, 'CORE_NODES_QUEUE', None)
    saved_scorings.calculate_saved_scoring(repository, saved['id'])
    _sources, _campaigns, before = saved_scorings._source_snapshot(repository, ids, expected_nr_mode='NSA')
    # A new field, as its columns arrive in the CDRs: the fingerprint is the same.
    payload = repository.list_calculated_dimensions()
    repository.replace_calculated_dimensions([*payload, {'name': 'My_New_Field', 'sources': ['cdr-data', 'cdr-voice', 'cdr-speech'],
                                                         'rules': [], 'default_value': 'x'}])
    original = repository.list_dataset_row_columns
    monkeypatch.setattr(repository, 'list_dataset_row_columns', lambda dataset_id: [*original(dataset_id), 'My_New_Field'])
    _sources, _campaigns, after = saved_scorings._source_snapshot(repository, ids, expected_nr_mode='NSA')
    assert after == before
    assert saved_scorings.find_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', baseline_operator='EE')['up_to_date']
    # (A column that is no field, as before: it does.)
    monkeypatch.setattr(repository, 'list_dataset_row_columns', lambda dataset_id: [*original(dataset_id), 'Some_New_Column'])
    assert saved_scorings._source_snapshot(repository, ids, expected_nr_mode='NSA')[2] != before
    # A result saved while the fields were part of its identity (its CDRs holding the new field) takes the identity
    # without them, once.
    monkeypatch.setattr(repository, 'list_dataset_row_columns', lambda dataset_id: [*original(dataset_id), 'My_New_Field'])
    legacy = saved_scorings._prepare_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', baseline_operator='EE',
                                                   with_auto_fields=True)
    current = saved_scorings._prepare_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', baseline_operator='EE')
    assert legacy['result_key'] != current['result_key']
    with repository.connection() as connection:
        connection.execute(f'UPDATE {saved_scorings.SAVED_SCORINGS_TABLE} SET result_key = ? WHERE id = ?',
                           (legacy['result_key'], saved['id']))
    repository.set_workspace_state(saved_scorings.AUTO_FIELDS_REKEY_STATE_KEY, '')
    assert saved_scorings.rekey_without_auto_fields(repository) == 1
    found = saved_scorings.find_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', baseline_operator='EE')
    assert found['up_to_date'] and saved_scorings.rekey_without_auto_fields(repository) == 0


def test_unidentified_data_is_counted_without_node_alerts():
    frames = with_core_nodes(synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=2))
    data = frames['data']
    missing = data['TMA_PCG_ME'].eq('cPCGGL01')
    data.loc[missing, 'TMA_PCG_ME'] = None
    data.loc[missing, core_nodes.PCG_REASON] = 'Multiple PCG nodes'
    kwargs = {'baseline_operator': 'EE', 'configuration': netcheck_2026_configuration(),
              'with_points_loss': False, 'with_global_kpis': False}
    built = core_nodes.build(frames, scoring_engine.calculate_scoring, kwargs, 'EE')
    view = next(item for item in built['items'] if item['source'] == 'PCG')['environments']['Combined']
    unknown = next(row for row in view['nodes'] if row['node'] == 'Not identified')
    assert not unknown['flags'] and not any(kpi['flagged'] for kpi in unknown['kpis'])
    assert view['coverage']['reasons'] == {'Multiple PCG nodes': unknown['tests']}
    assert view['coverage']['identified'] + unknown['tests'] == view['tests']


def test_node_impact_list_scoring_and_export(client, tmp_path):
    from io import BytesIO

    from pptx import Presentation
    from src.modules.scoring import node_impact
    from src.modules.scoring.scoring_exports import export_scoring_powerpoint
    from tests.support.scoring_fixtures import export_panels_only

    client.post('/login', data={'username': 'admin', 'password': 'admin123'})
    repository = Repository(app_module.active_workspace.database_path, global_db_path=app_module.repository.db_path,
                            workspace_registry_db_path=app_module.workspace_registry.registry_path)
    repository.initialize()
    method = _methodology('NetCheck_2026-Q3')
    repository.replace_scoring_profiles({'active_profile_id': method['id'], 'profiles': [method]})
    data = with_core_nodes(synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=1))
    ids = _add_cdrs(repository, tmp_path, data, '2026-Q3')
    url = '/api/scoring/node-lists'
    page = client.get('/scoring').text
    assert page.index('data-scoring-config-open="nodes"') < page.index('data-scoring-config-open="comparison"') < page.index('data-scoring-config-open="impact"')
    from openpyxl import Workbook
    workbook = Workbook()
    workbook.active.append(['Node'])
    workbook.active.append(['cPCGGL01'])
    buffer = BytesIO()
    workbook.save(buffer)
    assert node_impact.read_nodes(buffer.getvalue(), 'nodes.xlsx') == ['CPCGGL01']
    upload = client.post(url + '/read', files={'file': ('pcg.csv', b'Issue,Node\np,a\np,A\np,cPCGGL01\n')})
    assert upload.json()['nodes'] == ['A', 'CPCGGL01']
    settings = node_impact.normalize(dict(name='London', operator='Vodafone UK', source='PCG', nodes=upload.json()['nodes']))
    assert client.post(url, json=settings).json() == [settings]
    preview = client.post(url + '/preview', json={'dataset_ids': ids, 'area_summary': {'node_impact': settings}})
    assert preview.json()['missing'] == ['A']
    saved, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin',
                                                baseline_operator='EE', area_summary={'node_impact': settings})
    saved_scorings.calculate_saved_scoring(repository, saved['id'])
    job = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)
    assert job['status'] == 'completed', job.get('last_error')
    section = job['result']['node_impact']
    item = next(i for i in section['items'] if i['environment'] == 'Combined')
    assert item['selected'] == preview.json()['selected']
    assert item['selected'] == int(data['data']['TMA_PCG_ME'].eq(NODES[0]).sum())
    assert item['total'] == int(data['data']['Operator'].eq('Vodafone UK').sum())
    assert item['tables']['overview'][1][1] == '1 / 2'
    assert item['tables']['gaps'][1][2] != 'N/A'
    overall = next(row for row in item['categories'] if row['label'] == 'Overall')
    assert overall['values'][1] < overall['values'][0] < overall['values'][2]
    job['_export_panels'] = export_panels_only('node_impact.overview')
    deck = Presentation(BytesIO(export_scoring_powerpoint(job, job['result'], TEMPLATE, environments=['Combined'])))
    assert any('Node Impact' in slide.shapes.title.text for slide in deck.slides if slide.shapes.title is not None)
    document = saved_scorings.saved_scorings_document(repository)
    assert document['node_lists'] == [settings]
    client.post(url, json={'name': 'London', 'action': 'delete'})
    assert client.get(url).json() == []
    saved_scorings.import_saved_scorings(repository, document)
    assert client.get(url).json() == [settings]
    assert section['settings'] == settings


def test_combined_node_gaps_pair_each_kpi_with_the_same_environments_and_weights():
    def row(operator, vendor, environment, code, points, maximum):
        return dict(operator=operator, vendor=vendor, campaign='Q4', environment=environment, category='Data',
                    kpi_code=code, kpi=code, weighted_points=points, max_points=maximum, value=1, sample_count=100)

    rows = [row('VF', 'N', 'City', 'K26', 34, 34), row('VF', 'N', 'City', 'K20', 15, 15),
            row('EE', 'N', 'City', 'K26', 34, 34), row('EE', 'N', 'Roads', 'K26', 18, 18),
            row('EE', 'N', 'City', 'K20', 18, 20), row('EE', 'N', 'Roads', 'K20', 9, 10),
            row('VF', core_nodes.ALL, 'City', 'K26', 32, 34), row('VF', core_nodes.ALL, 'Roads', 'K26', 18, 18),
            row('VF', core_nodes.ALL, 'City', 'K20', 15, 15)]
    totals = [*rows, dict(rows[-1], environment='Combined')]
    item = core_nodes.summarize({'scoring': rows, 'totals': totals}, {}, core_nodes.SOURCES[0], 'VF', 'EE', 'Q4', ['N'])
    combined = item['environments']['Combined']['nodes'][0]
    assert combined['reference_max'] == combined['operator_max'] == 49
    assert combined['gap'] == 1.5 and combined['gap_operator'] == 2
    assert {k['code']: k['gap'] for k in combined['kpis']} == {'K26': 0, 'K20': 1.5}
    assert combined['gap'] == item['environments']['City']['nodes'][0]['gap']
