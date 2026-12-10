"""The database of a workspace in the tests, wherever it lives: its SQLite file, or its schema in PostgreSQL when the
workspaces of the tests live there (DTA_TEST_WORKSPACES_POSTGRESQL)."""
from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterator

from src.modules.core import workspace_store


@contextmanager
def opened(database_path: Any) -> Iterator[Any]:
    """A connection to the database of a workspace, committed at the end of the block."""
    with closing(workspace_store.connect(database_path)) as connection, connection:
        yield connection


def copy_to_file(database_path: Any, destination: Path) -> Path:
    """The database of a workspace written as a SQLite file (as a backup or a package takes it)."""
    if workspace_store.in_postgresql(database_path):
        return workspace_store.sqlite_snapshot(database_path, destination)
    with sqlite3.connect(database_path) as source, sqlite3.connect(destination) as target:
        source.backup(target)
    return Path(destination)
