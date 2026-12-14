"""Radio node lists are independent of TMA enrichment."""
import pandas as pd

import src.DriveTestAnalyzer as app
from src.modules.core.repository import Repository
from src.modules.scoring import node_impact, saved_scorings
from tests.scoring.test_scoring_impact import _add_cdrs, _methodology
from tests.support.scoring_cdr_synthetic import synthetic_cdr_frames


def test_last_serving_node_and_speech_fallback():
    frame = pd.DataFrame({'Cell_IDs_A': ['[256001]->[512001]', 40000 * 16384 + 1, None, '123'],
                          'Playing_eNodeBId': [None, None, 'L 601983', None]})
    assert node_impact.ran_nodes(frame, 'speech').tolist() == ['2000', '40000', '601983', '']


def test_ran_preview_and_three_scenarios_without_core_logs(client, tmp_path):
    client.post('/login', data={'username': 'admin', 'password': 'admin123'})
    repository = Repository(app.active_workspace.database_path, global_db_path=app.repository.db_path,
                            workspace_registry_db_path=app.workspace_registry.registry_path)
    repository.initialize()
    method = _methodology('NetCheck_2026-Q3')
    repository.replace_scoring_profiles({'active_profile_id': method['id'], 'profiles': [method]})
    frames = synthetic_cdr_frames(campaigns=('2026-Q3',), repeats=1)
    selected = total = 0
    for kind, field in [('data', 'Cell_ID'), ('voice', 'Cell_ID_A'), ('speech', 'Cell_IDs_A')]:
        frame = frames[kind]
        mine = frame.Operator.eq('Vodafone UK')
        total += int(mine.sum())
        matches = mine & mine.cumsum().mod(2).eq(1)
        selected += int(matches.sum())
        frame[field] = '512001'
        frame.loc[matches, field] = '512001->256001'
    ids = _add_cdrs(repository, tmp_path, frames, '2026-Q3')
    settings = dict(name='Radio', operator='Vodafone UK', source='RAN', nodes=['1000', '9999'])
    summary = {'node_impact': settings}
    page = client.get('/scoring').text
    assert page.index('RAN / Radio Access Network') < page.index('PCG / User Plane</option>')
    preview = client.post('/api/scoring/node-lists/preview', json={'dataset_ids': ids, 'area_summary': summary})
    assert preview.json() == dict(selected=selected, total=total, missing=['9999'], unidentified=0)
    saved, _ = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA', username='admin',
                                                baseline_operator='EE', area_summary=summary)
    saved_scorings.calculate_saved_scoring(repository, saved['id'])
    job = saved_scorings.get_saved_scoring(repository, saved['id'], include_result=True)
    assert job['status'] == 'completed', job.get('last_error')
    section = job['result']['node_impact']
    item = next(i for i in section['items'] if i['environment'] == 'Combined')
    assert item['selected'] == selected and item['total'] == total
    assert item['hits'] == {'1000': selected}
    assert all(row[3] != 'N/A' for row in item['tables']['gaps'][1:])
    assert any(k['samples'][1] and k['samples'][2] for k in item['kpis'])
