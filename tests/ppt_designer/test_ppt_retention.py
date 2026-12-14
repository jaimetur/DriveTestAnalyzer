"""Which generated PPTs a workspace keeps: only the latest of each Design by default (Keep Only The Latest, and after each
PPT generated)."""
import json
import os
import time
from pathlib import Path

import src.DriveTestAnalyzer as core
from src.modules.core.output_layout import DESIGNS_FOLDER, module_output_dir
from src.modules.ppt_designer import ppt_retention


def _jobs(client, rows):
    """Generated PPTs of the workspace, each with its folder and a file of 1 KB."""
    client.post('/login', data={'username': 'super', 'password': 'super123'})
    assert client.get('/api/ppt-designer/ppt-jobs').status_code == 200
    repository = core.Repository(core.repository.db_path, core.repository.global_db_path)
    root = module_output_dir(Path(repository.db_path).parent / 'output', DESIGNS_FOLDER)
    folders = {}
    with repository.connection() as connection:
        for job_id, design, nr_mode, status, created in rows:
            folder = root / f'job-{job_id}'
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'deck.pptx').write_bytes(b'x' * 1024)
            folders[job_id] = folder
            connection.execute(
                'INSERT INTO design_ppt_jobs (id, design_id, design_name, template_name, nr_mode, output_file, output_path, '
                'created_by, created_at, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (job_id, design, f'Design {design}', 'Template', nr_mode, 'deck.pptx', str(folder / 'deck.pptx'), 'admin',
                 created, status))
    return repository, root, folders


def _ids(repository):
    with repository.connection() as connection:
        return sorted(int(row[0]) for row in connection.execute('SELECT id FROM design_ppt_jobs').fetchall())


def test_keep_only_the_latest_of_each_design(client):
    repository, root, folders = _jobs(client, [
        (1, 'a', 'nsa', 'ready', '2026-12-01T10:00:00'), (2, 'a', 'sa', 'ready', '2026-12-02T10:00:00'),
        (3, 'a', 'nsa', 'ready', '2026-12-03T10:00:00'), (4, 'a', 'nsa', 'failed', '2026-12-04T10:00:00'),
        (5, 'b', 'nsa', 'ready', '2026-12-01T10:00:00'), (6, 'b', 'nsa', 'processing', '2026-11-01T10:00:00'),
        (7, 'c', 'nsa', 'failed', '2026-12-01T10:00:00'),
    ])
    # A folder no job names, older than an hour, goes too; a new one stays (a PPT starting).
    old_orphan, new_orphan = root / 'left-behind', root / 'starting'
    for folder in (old_orphan, new_orphan):
        folder.mkdir()
        (folder / 'deck.pptx').write_bytes(b'x' * 1024)
    os.utime(old_orphan, (time.time() - 7200, time.time() - 7200))

    state = client.get('/api/ppt-designer/ppt-retention').json()
    # By default, only the latest of each Design.
    assert state['mode'] == 'latest_per_design' and state['can_change'] is True
    assert state['removable'] == 2 and state['folders_without_job'] == 1 and state['bytes'] >= 3 * 1024

    removed = client.post('/api/ppt-designer/ppt-jobs/keep-latest').json()
    assert removed['ppts_removed'] == 2 and removed['folders_without_job_removed'] == 1
    # The latest of each Design stays, with what failed after it, what is being generated and a Design never generated.
    assert _ids(repository) == [3, 4, 5, 6, 7]
    assert not folders[1].exists() and not folders[2].exists() and folders[3].exists()
    assert not old_orphan.exists() and new_orphan.exists()
    event = next(row for row in repository.list_logs() if row['action'] == 'design_ppts_cleaned')
    details = json.loads(event['details'])
    assert details['automatic'] is False and details['by_design'] == {'Design a': 2}


def test_the_latest_of_each_design_and_selection_and_only_admins_choose(client):
    repository, _root, _folders = _jobs(client, [
        (1, 'a', 'nsa', 'ready', '2026-12-01T10:00:00'), (2, 'a', 'sa', 'ready', '2026-12-02T10:00:00'),
        (3, 'a', 'nsa', 'ready', '2026-12-03T10:00:00'),
    ])
    response = client.put('/api/ppt-designer/ppt-retention', json={'mode': 'latest_per_selection'})
    assert response.status_code == 200, response.text
    chosen = response.json()
    assert chosen['mode'] == 'latest_per_selection' and chosen['removable'] == 1
    assert any(row['action'] == 'design_ppt_retention_changed' for row in repository.list_logs())
    client.post('/api/ppt-designer/ppt-jobs/keep-latest')
    # The latest of NSA and that of SA.
    assert _ids(repository) == [2, 3]
    assert client.put('/api/ppt-designer/ppt-retention', json={'mode': 'never'}).status_code == 400


def test_a_ppt_generated_removes_the_older_ones_it_replaces(client):
    repository, root, folders = _jobs(client, [
        (1, 'a', 'nsa', 'ready', '2026-12-01T10:00:00'), (2, 'b', 'nsa', 'ready', '2026-12-01T10:00:00'),
        (3, 'a', 'nsa', 'ready', '2026-12-03T10:00:00'),
    ])
    found = ppt_retention.plan(repository, root, 'latest_per_design', job_id=3)
    assert [int(row['id']) for row in found['jobs']] == [1]
    ppt_retention.apply(repository, root, found)
    assert _ids(repository) == [2, 3] and not folders[1].exists() and folders[2].exists()
    # A workspace that keeps every PPT removes none on its own.
    ppt_retention.set_mode(repository, 'all')
    assert ppt_retention.mode(repository) == 'all'
