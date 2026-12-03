"""The Smart Orchestrator Logs source of PPT Designer: the seconds of radio logs with the fields of their CDR test."""
from __future__ import annotations

import json
from io import BytesIO

import pandas as pd

import src.DriveTestAnalyzer as core
from src.modules.ppt_designer.ppt_designer import DesignDefinition
from src.modules.smart_orchestrator import logs


def so_dataset(tmp_path, name, rows):
    path = tmp_path / f'{name}.parquet'
    logs.write_source(pd.DataFrame(rows), path)
    dataset_id, _ = core.repository.add_dataset(name, str(path), 'super')
    core.repository.update_dataset_profile(dataset_id, dataset_kind=logs.KIND, status='ready', progress=100,
                                           row_count=len(rows), summary_json=json.dumps({'so': {'seconds_kept': len(rows)}}))
    return dataset_id


def test_a_design_charts_the_seconds_of_smart_orchestrator_with_the_selection_and_fields_of_their_cdr_tests(client, tmp_path):
    client.post('/login', data={'username': 'super', 'password': 'super123'})
    content = ('Operator,City,Campaign,Test_Start_Time,JOIN_ID,File_Name,Test_End_Time,LTE_PCell_RSRP_Avg\n'
               'EE,London,UK_Q1_2026,2026-01-01,J1,f1.mf,1.1.2026 10:00:10.000,-90\n'
               'EE,Leeds,UK_Q1_2026,2026-01-01,J2,f2.mf,1.1.2026 11:00:10.000,-100\n')
    response = client.post('/datasets-analysis/upload', data={'dataset_kinds': 'data'}, files={
        'dataset_files': ('SO_Data_NSA.csv', BytesIO(content.encode()), 'text/csv')})
    assert response.status_code == 200, response.text
    cdr_id = max(int(row['id']) for row in core.repository.list_datasets())
    second = pd.Timestamp('2026-01-01 10:00:00')
    seconds = [{'JOIN_ID': 'J1', 'SO_Direction': 'DL', 'SO_Time': second + pd.Timedelta(seconds=index),
                'SO_LTE_RSRP_01': float(-80 - index)} for index in range(4)]
    seconds += [{'JOIN_ID': 'J2', 'SO_Direction': 'DL', 'SO_Time': second, 'SO_LTE_RSRP_01': -120.0}]
    # (One made before the fields took the SO_ prefix: its LTE_RSRP_01 is read as SO_LTE_RSRP_01.)
    so_dataset(tmp_path, 'older', [{**{key: value for key, value in row.items() if key != 'SO_LTE_RSRP_01'}, 'LTE_RSRP_01': -10.0}
                                   for row in seconds])
    # A test in two datasets takes its seconds from the newest one.
    so_dataset(tmp_path, 'newest', seconds)
    core.repository.add_report_template('SO test', (
        'Slide,Slide tittle,Slide Subtittle,Layout,Chart Tittle,CDR source,KPI,Chart type,Filters,Rows Split,Columns Split,Legend,Legend Position\n'
        '1,Radio,,Title and 1 column + Comments,RSRP,CDR-SO,SO_LTE_RSRP_01,Histogram Line,Bin Size = 5,Operator,Campaign,Operator,Right\n'
    ).encode(), is_default=False)
    payload = DesignDefinition(name='SO Design', template='SO test', datasets={'data': [cdr_id]},
                               filters={'City': ['London']}).model_dump(mode='json')
    prepared = client.post('/api/ppt-designer/prepare', json=payload)
    assert prepared.status_code == 200, prepared.text
    chart = prepared.json()['slides'][0]['charts'][0]
    assert chart['available'] is True, chart
    token = prepared.json()['token']
    rendered = client.get(f'/api/ppt-designer/chart/{token}/0')
    assert rendered.status_code == 200, rendered.text
    assert "series" in rendered.json(), json.dumps(rendered.json())[:1500]
    series = rendered.json()["series"][0]
    # The 4 seconds of the London test (the Design's City filter), from the newest dataset.
    assert series['samples'] == 4 and sum(series['counts']) == 4
    context = client.get(f'/api/ppt-designer/chart/{token}/0/filter-context').json()
    assert 'SO_LTE_RSRP_01' in context['columns_by_source']['cdr-so'] and 'City' in context['columns_by_source']['cdr-so']
    assert 'LTE_RSRP_01' not in context['columns_by_source']['cdr-so']
    fields = client.get('/api/ppt-designer/slides/fields', params={'token': token}).json()['fields']['cdr-so']
    by_name = {field['name']: field for field in fields}
    assert by_name['SO_LTE_RSRP_01'] == {'name': 'SO_LTE_RSRP_01', 'type': 'number', 'category': 'Smart Orchestrator Logs'}
    assert by_name['City']['category'] != 'Smart Orchestrator Logs' and 'JOIN_ID' in by_name
    # A chart filter on a field of Smart Orchestrator runs on its seconds.
    preview = client.post(f'/api/ppt-designer/chart/{token}/0/filter-preview', json={
        'filters': 'Bin Size = 5; SO_LTE_RSRP_01 >= -81'})
    assert preview.status_code == 200, preview.text
