"""Once: what the tool kept under the former name Logs RCA takes the name RadioLogs RCA."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from src.modules.radiologs_rca_integration import rename


class State:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_application_state(self, key):
        return self.values.get(key)

    def set_application_state(self, key, value):
        self.values[key] = value

    get_workspace_state, set_workspace_state = get_application_state, set_application_state


class Datasets(State):
    def __init__(self, db: Path, values=None):
        super().__init__(values)
        self.db = db

    def connection(self):
        return sqlite3.connect(self.db)


def test_the_settings_folders_runner_files_and_layer3_logs_take_the_new_name(tmp_path):
    server = State({'logs_rca_v1': '{"version": 2}'})
    db = tmp_path / 'ws.db'
    with sqlite3.connect(db) as connection:
        connection.execute('CREATE TABLE datasets (id INTEGER PRIMARY KEY, file_name TEXT, stored_path TEXT)')
        connection.execute("INSERT INTO datasets VALUES (7, 'Logs RCA - Layer3 Logs - UK_Q4_SA_2026', ?)",
                           (str(tmp_path / 'input' / 'Logs RCA - Layer3 Logs - UK_Q4_SA_2026.parquet'),))
        connection.execute("INSERT INTO datasets VALUES (8, 'UK Final Voice CDR', 'x.csv')")
    workspace_repo = Datasets(db, {'logs_rca_import_v1': '{"mode": "local"}', 'logs_rca_imported_runs': '[{"run_id": "r1"}]'})
    workspace = SimpleNamespace(id='6', input_dir=str(tmp_path / 'input'))
    data, config = tmp_path / 'data', tmp_path / 'config'
    work = data / 'logs-rca' / '6' / 'work'
    (work / 'logs').mkdir(parents=True)
    (work / 'logs_rca_state.sqlite').write_text('state')
    (work / 'logs' / 'logs_rca_runner.log').write_text('log')
    (data / 'logs-rca' / '6' / 'OUTPUT').mkdir()
    (config / 'logs-rca').mkdir(parents=True)
    (config / 'logs-rca' / 'logs_rca_config.json').write_text('{}')
    store = Path(workspace.input_dir) / '.logs-rca'
    store.mkdir(parents=True)
    (store / 'Logs RCA - Layer3 Logs (all days).parquet').write_text('all')
    (Path(workspace.input_dir) / 'Logs RCA - Layer3 Logs - UK_Q4_SA_2026.parquet').write_text('q4')

    assert rename.rename_settings(server, [(workspace, workspace_repo)]) == 3
    assert server.values['radiologs_rca_v1'] == '{"version": 2}'
    assert json.loads(workspace_repo.values['radiologs_rca_imported_runs']) == [{'run_id': 'r1'}]
    assert rename.rename_folders(data, config) == {'folders': 2, 'files': 3}
    assert (data / 'radiologs-rca' / '6' / 'work' / 'radiologs_rca_state.sqlite').read_text() == 'state'
    assert (data / 'radiologs-rca' / '6' / 'work' / 'logs' / 'radiologs_rca_runner.log').is_file()
    assert (config / 'radiologs-rca' / 'radiologs_rca_config.json').is_file() and not (data / 'logs-rca').exists()
    assert rename.rename_layer3(workspace, workspace_repo) == 4
    assert (Path(workspace.input_dir) / '.radiologs-rca' / 'RadioLogs RCA - Layer3 Logs (all days).parquet').read_text() == 'all'
    assert (Path(workspace.input_dir) / 'RadioLogs RCA - Layer3 Logs - UK_Q4_SA_2026.parquet').read_text() == 'q4'
    with sqlite3.connect(db) as connection:
        rows = dict((row[0], (row[1], row[2])) for row in connection.execute('SELECT * FROM datasets'))
    assert rows[7] == ('RadioLogs RCA - Layer3 Logs - UK_Q4_SA_2026',
                       str(Path(workspace.input_dir) / 'RadioLogs RCA - Layer3 Logs - UK_Q4_SA_2026.parquet'))
    assert rows[8] == ('UK Final Voice CDR', 'x.csv')
    # Again: nothing left to rename.
    assert rename.rename_settings(server, [(workspace, workspace_repo)]) == 0
    assert rename.rename_folders(data, config) == {'folders': 0, 'files': 0}
    assert rename.rename_layer3(workspace, workspace_repo) == 0
