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
    assert any(flag.startswith('Score ') for flag in worst['flags'])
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
    saved, _created = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin',
                                                        baseline_operator='EE')
    saved_scorings.calculate_saved_scoring(repository, saved['id'])
    result = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)
    assert result['status'] == 'completed', result.get('last_error')
    # Its scoring is ready at once; its GAP by core node follows in the background.
    deadline = time.monotonic() + 60
    while saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'calculating' and time.monotonic() < deadline:
        time.sleep(.2)
    result = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)
    assert core_nodes.KEY in result['result'], result['result'].get('warnings')
    assert any(json.loads(row['details']).get('saved_scoring_id') == saved['id']
               for row in repository.list_logs() if row['action'] == 'scoring_core_nodes_calculated')
    section = result['result'][core_nodes.KEY]
    assert section['reference'] == 'EE' and {item['source'] for item in section['items']} >= {'PCG', 'AMF'}
    assert section['items'][0]['environments']['Combined']['nodes'][0]['node'] in {'cPCGGL01', 'cPCCGL01-MM'}
    # The PowerPoint has its ranking and where the flagged node loses points.
    from io import BytesIO
    from pptx import Presentation
    from src.modules.scoring.scoring_exports import export_scoring_powerpoint
    from tests.support.scoring_fixtures import export_panels_only
    job = {**saved_scorings.get_saved_scoring(repository, saved['id']), '_export_panels': export_panels_only('gap.core_nodes')}
    deck = Presentation(BytesIO(export_scoring_powerpoint(job, result['result'], TEMPLATE, environments=['Combined'])))
    titles = [slide.shapes.title.text_frame.text.replace('\n', ' ') for slide in deck.slides if slide.shapes.title is not None]
    assert any(title.startswith('GAP by core node — PCG of ') and ' vs EE' in title for title in titles)
    assert any(title.startswith('Where cPCGGL01 loses points — PCG of ') for title in titles)
    # The card is one of the panels of the exports.
    gap_panels = dict((key, panels) for key, _label, panels in EXPORT_PANELS)['gap']
    assert any(panel[0] == 'core_nodes' for panel in gap_panels)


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
                                                        baseline_operator='EE')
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
                                                   with_enrichment=True)
    with repository.connection() as connection:
        connection.execute(f'UPDATE {saved_scorings.SAVED_SCORINGS_TABLE} SET result_key = ? WHERE id = ?',
                           (legacy['result_key'], saved['id']))
    # (Run once per workspace, when the application starts: run again here.)
    repository.set_workspace_state(saved_scorings.ENRICHMENT_REKEY_STATE_KEY, '')
    assert saved_scorings.rekey_without_enrichment(repository) == 1
    found = saved_scorings.find_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', baseline_operator='EE')
    assert found['up_to_date'] and saved_scorings.rekey_without_enrichment(repository) == 0
    # Its GAP by core node follows the TMA fields its CDRs have: without any, there is nothing to show.
    assert saved_scorings.core_nodes_state(repository, saved['id'])['state'] == 'none'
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
    page = client.get(f"/api/scoring/saved-scorings/{saved['id']}/core-nodes")
    assert page.status_code == 200 and page.json()['state'] == 'stale'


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
