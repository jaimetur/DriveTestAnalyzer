from src.modules.radiologs_rca_integration import overview


def test_the_days_at_a_glance():
    local = {'state': {'state': 'running', 'step': 'processing 2026-11-12'},
             'days': [{'day': '2026-12-05', 'status': 'done', 'last_run_id': 'r5', 'cdr_rows': 83, 'calls': 1},
                      {'day': '2026-12-04', 'status': 'done', 'last_run_id': 'r4b', 'cdr_rows': 53, 'calls': 1},
                      {'day': '2026-12-03', 'status': 'failed', 'message': 'Stage 1 wrote no Consolidated_Dataset.csv (exit code 1).'},
                      {'day': '2026-11-12', 'status': 'failed'},
                      {'day': '2026-12-06', 'status': 'not_on_server'}]}
    imported = [{'run_id': 'r5', 'days': ['2026-12-05'], 'rca_rows': 83, 'layer3_rows': 1644},
                {'run_id': 'r4', 'days': ['2026-12-04'], 'rca_rows': 50, 'layer3_rows': 700},
                {'run_id': 'r3', 'days': ['2026-12-03'], 'rca_rows': 10, 'layer3_rows': 70}]
    result = overview.days(local, imported)
    by_day = {item['day']: item for item in result['days']}
    assert [item['day'] for item in result['days']] == sorted(by_day, reverse=True)
    assert by_day['2026-12-05']['state'] == 'imported' and by_day['2026-12-05']['layer3_rows'] == 1644
    # Processed again (run r4b) but its new run is not imported yet.
    assert by_day['2026-12-04']['state'] == 'processed'
    assert by_day['2026-12-03']['state'] == 'failed' and 'Stage 1' in by_day['2026-12-03']['note']
    assert 'earlier result' in by_day['2026-12-03']['note']
    assert by_day['2026-11-12']['state'] == 'running'
    assert by_day['2026-12-06']['state'] == 'waiting' and 'server' in by_day['2026-12-06']['note']
    assert result['counts'] == {'imported': 1, 'processed': 1, 'running': 1, 'failed': 1, 'waiting': 1, 'deleted': 0}
    deleted = overview.days({'days': [{'day': '2026-12-05', 'status': 'done', 'last_run_id': 'r5'}]},
                            [{'run_id': 'r5', 'days': ['2026-12-05'], 'status': 'deleted', 'rca_rows': 83}])
    assert deleted['days'][0]['state'] == 'deleted' and deleted['days'][0]['rca_rows'] is None


def test_a_failed_day_deleted_by_hand_shows_deleted():
    result = overview.days({'days': [{'day': '2026-11-14', 'status': 'deleted'}]}, [])
    assert result['days'][0]['state'] == 'deleted' and result['counts']['deleted'] == 1
