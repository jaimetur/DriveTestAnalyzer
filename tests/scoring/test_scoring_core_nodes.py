"""GAP by core node: the tests of the operator of the core network of TMA scored apart by the PCG, MME/AMF and SMF/PGW
node that served them, against the reference, with where each node loses points and its signalling."""
from __future__ import annotations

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
    assert core_nodes.KEY in result['result'], result['result'].get('warnings')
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
