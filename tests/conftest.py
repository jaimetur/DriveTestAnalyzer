from __future__ import annotations

from pathlib import Path
import atexit
import os
import shutil
import sqlite3
import tempfile
import time

# The tests already run in parallel, one process per CPU: the numerical libraries of each process keep to one thread
# (set before they are imported), or the processes of a run would contend for the CPUs with dozens of threads.
for _variable in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS', 'VECLIB_MAXIMUM_THREADS'):
    os.environ.setdefault(_variable, '1')
# The scripts the tests run with Node format numbers in the locale of the environment: one locale for every machine
# (12.35, as on the server), not the one of the desktop (12,35 with es_ES).
os.environ['LC_ALL'] = 'en_US.UTF-8'

# The tests never reach the data of the application installed on this machine, which storage-paths.conf points at: the
# environment, which takes precedence, points every test process at storage of its own (set before the application is
# imported), so a test that does not open a workspace of its own (the client fixture) still writes nowhere real.
_TEST_STORAGE = Path(tempfile.mkdtemp(prefix='drivetest-analyzer-tests-'))
os.environ['APP_CONFIG_DIR'] = str(_TEST_STORAGE / 'config')
os.environ['APP_DATA_DIR'] = str(_TEST_STORAGE / 'data')
atexit.register(shutil.rmtree, _TEST_STORAGE, True)
# The tests draw the Points Lost Map in their own process (tests/scoring/test_saved_scorings.py draws one apart).
os.environ['DTA_POINTS_LOSS_IN_PROCESS'] = '1'
# The tests process their datasets in their own process too: a worker of its own takes most of a second to start for
# each dataset (tests/core/test_app.py processes one in its worker, and stops one).
os.environ['DTA_DATASET_WORKER_IN_PROCESS'] = '1'
# The heavy background jobs run in this process too, not in worker processes (task_processes has tests of its own).
os.environ['DTA_TASK_WORKERS_IN_PROCESS'] = '1'
# What the DT Analyzer RCA learns from the analysts is worked out at once, not a moment later in the background.
os.environ['DTA_NQ_LEARNING_IN_PROCESS'] = '1'
# The tests never reach the PostgreSQL database or Redis of a deployment (tests/core/test_shared_services.py and
# tests/core/test_job_queue.py use the test servers given with DTA_TEST_DATABASE_URL and DTA_TEST_REDIS_URL).
os.environ.pop('DATABASE_URL', None)
os.environ.pop('REDIS_URL', None)
# With DTA_TEST_CONTROL_POSTGRESQL=1 (and DTA_TEST_DATABASE_URL), the suite runs with the control state of the
# application (users, access, Ticket Center, settings) in PostgreSQL, in a schema of each test process (control_store).
if os.environ.get('DTA_TEST_CONTROL_POSTGRESQL') == '1' and os.environ.get('DTA_TEST_DATABASE_URL'):
    import uuid as _uuid
    os.environ['DATABASE_URL'] = os.environ['DTA_TEST_DATABASE_URL']
    os.environ['DTA_CONTROL_SCHEMA'] = f'dta_test_control_{_uuid.uuid4().hex[:12]}'
    os.environ['DTA_CONTROL_IN_POSTGRESQL'] = '1'

    def _drop_control_schema() -> None:
        import psycopg
        try:
            with psycopg.connect(os.environ['DTA_TEST_DATABASE_URL'], autocommit=True) as _connection:
                _connection.execute(f"DROP SCHEMA IF EXISTS {os.environ['DTA_CONTROL_SCHEMA']} CASCADE")
        except Exception:  # noqa: BLE001 - a schema left behind holds only test data
            pass
    atexit.register(_drop_control_schema)
# With DTA_TEST_WORKSPACES_POSTGRESQL=1 (and DTA_TEST_DATABASE_URL), the workspaces of the tests live in PostgreSQL too,
# each in a schema whose name starts with a prefix of this test process (workspace_store); the control state as well.
if os.environ.get('DTA_TEST_WORKSPACES_POSTGRESQL') == '1' and os.environ.get('DTA_TEST_DATABASE_URL'):
    import uuid as _uuid
    os.environ['DATABASE_URL'] = os.environ['DTA_TEST_DATABASE_URL']
    os.environ.setdefault('DTA_CONTROL_SCHEMA', f'dta_test_control_{_uuid.uuid4().hex[:12]}')
    os.environ['DTA_CONTROL_IN_POSTGRESQL'] = '1'
    os.environ['DTA_WORKSPACES_IN_POSTGRESQL'] = '1'
    os.environ['DTA_WORKSPACE_SCHEMA_PREFIX'] = f'dta_test_{_uuid.uuid4().hex[:10]}_'

    def _drop_workspace_schemas() -> None:
        import psycopg
        try:
            with psycopg.connect(os.environ['DTA_TEST_DATABASE_URL'], autocommit=True) as _connection:
                prefix = os.environ['DTA_WORKSPACE_SCHEMA_PREFIX']
                for (name,) in _connection.execute("SELECT nspname FROM pg_namespace WHERE nspname LIKE %s", (prefix + '%',)).fetchall():
                    _connection.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
                _connection.execute(f"DROP SCHEMA IF EXISTS {os.environ['DTA_CONTROL_SCHEMA']} CASCADE")
        except Exception:  # noqa: BLE001 - schemas left behind hold only test data
            pass
    atexit.register(_drop_workspace_schemas)
# The tests ask for the background tasks right after each change: they are not shared for a second.
os.environ['DTA_BACKGROUND_TASKS_CACHE_SECONDS'] = '0'
# The tests build the result of a Saved Scoring as served here too (tests/scoring/test_scoring_api.py builds one apart).
os.environ['DTA_SCORING_RESULT_IN_PROCESS'] = '1'
# The passwords of the tests are hashed with the least work scrypt allows: the application spends a tenth of a second
# on each hash and each sign-in, on purpose, and the tests sign in thousands of times.
os.environ['DTA_PASSWORD_HASH_LOG_N'] = '4'

import pytest
from fastapi.testclient import TestClient

import src.DriveTestAnalyzer as app_module
from src.config import settings
from src.modules.cdr import cdr_store
from src.modules.core import server_metrics
from src.modules.help import presentations
from src.modules.mapping.workspace_countries import set_workspace_country


# The tests that need the columnar copy of their CDRs make it themselves (tests/cdr/test_cdr_store.py): the other tests
# do not copy every CDR they process.
cdr_store.AUTOMATIC = False
# Nor is the server measured in the background: on a Mac the free space is asked to a program (osascript), which the
# tests that watch the programs started by the application would see among them.
server_metrics._started = True

BACKGROUND_UPLOAD_PATHS = (
    '/datasets-analysis/upload', '/datasets-analysis/retry/', '/workspace/reprocess-datasets',
    '/workspace/map-', '/workspace/clear-',
)


def wait_for_background_dataset_work(timeout: float = 30.0) -> None:
    """Wait until uploaded sources and their combined CDR rebuilds finish.

    Dataset sources are parsed by isolated workers after the upload response
    is returned, so tests that inspect processed rows must wait for them.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with app_module.ACTIVE_DATASET_PROCESSING_LOCK:
            datasets_busy = bool(app_module.ACTIVE_DATASET_PROCESSING)
        with app_module.AUTO_CALCULATED_FIELD_JOBS_LOCK:
            jobs_busy = any(
                job.get('status') in {'queued', 'processing'}
                for job in app_module.AUTO_CALCULATED_FIELD_JOBS.values()
            )
        if not datasets_busy and not jobs_busy:
            return
        time.sleep(0.02)


# The slowest tests start first, as the last run measured them (kept in the pytest cache): with the small chunks of
# tests pyproject.toml gives each test process, every process takes a long test at the start and the short ones fill the
# gaps at the end, instead of a long test starting last while the other processes wait for it.
TEST_DURATIONS_KEY = 'drivetest-analyzer/test-durations'
_measured_durations: dict[str, float] = {}


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node) -> None:
    # Every test process orders its tests with the durations the main process read, so all collect the same order.
    cache = getattr(node.config, 'cache', None)
    node.workerinput['test_durations'] = cache.get(TEST_DURATIONS_KEY, {}) if cache is not None else {}


def _test_key(nodeid: str) -> str:
    """A test whatever the folder of its file: a file moved to another folder keeps the duration measured for it."""
    path, separator, name = nodeid.partition('::')
    return f"{path.rsplit('/', 1)[-1]}{separator}{name}"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get('DTA_TEST_WORKSPACES_POSTGRESQL') == '1' and os.environ.get('DTA_TEST_DATABASE_URL'):
        # (PostgreSQL keeps one type per column and no database file: what SQLite itself does is not there to test.)
        skip = pytest.mark.skip(reason='How SQLite itself keeps the data: the workspaces of these tests live in PostgreSQL.')
        for item in items:
            if item.get_closest_marker('sqlite_storage'):
                item.add_marker(skip)
    # (A run in one process, -n 0, keeps the order of the files.)
    durations = getattr(config, 'workerinput', {}).get('test_durations')
    if durations:
        by_test = {_test_key(nodeid): duration for nodeid, duration in durations.items()}
        items.sort(key=lambda item: -durations.get(item.nodeid, by_test.get(_test_key(item.nodeid), 0.0)))


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    _measured_durations[report.nodeid] = _measured_durations.get(report.nodeid, 0.0) + report.duration


def pytest_sessionfinish(session: pytest.Session) -> None:
    cache = getattr(session.config, 'cache', None)
    if cache is not None and not hasattr(session.config, 'workerinput') and _measured_durations:
        cache.set(TEST_DURATIONS_KEY, {**cache.get(TEST_DURATIONS_KEY, {}), **_measured_durations})


@pytest.fixture(autouse=True)
def restore_environment():
    """A test leaves the environment and the time zone of the process as it found them: the runtime settings of the
    application (Super Admin) write TZ and other variables into os.environ, and the next tests of the process would read
    their local times in that time zone."""
    saved = dict(os.environ)
    yield
    if os.environ != saved:
        os.environ.clear()
        os.environ.update(saved)
    if hasattr(time, 'tzset'):
        time.tzset()


def _prepare_client_folders(root: Path, monkeypatch: pytest.MonkeyPatch, *, create: bool) -> Path:
    """Point the application at the folders of a test under ``root`` (creating them for a new workspace); returns the
    folder of the slide templates."""
    config_dir = root / "config"
    data_dir = root / "data"
    input_dir = data_dir / "input"
    output_dir = data_dir / "output"
    export_dir = data_dir / "exports"
    slides_templates_dir = data_dir / "slides-templates"
    powerpoint_templates_dir = data_dir / "powerpoint-templates"

    if create:
        for directory in (config_dir, input_dir, output_dir, export_dir, slides_templates_dir, powerpoint_templates_dir):
            directory.mkdir(parents=True, exist_ok=True)
        shutil.copy2(app_module.PROJECT_ROOT / "assets" / "powerpoint-templates" / "Template_VodafoneThree.pptx", powerpoint_templates_dir / "Template_VodafoneThree.pptx")
        nsa_target = slides_templates_dir / "default" / "nsa" / "NSA Slide Template.csv"
        nsa_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(__file__).parent / "fixtures" / "NSA Slide Template.csv", nsa_target)
        sa_target = slides_templates_dir / "default" / "sa" / "SA Slide Template.csv"
        sa_target.parent.mkdir(parents=True, exist_ok=True)
        sa_target.write_text(
            "Slide,Slide tittle,Slide Subtittle,Layout,Chart Tittle,CDR source,KPI,Chart type,Filters,Rows Split,Columns Split,Legend,Legend Position\n"
            "1,SA test template,,Title Page,,,,Title Slide,,,,,Top\n",
            encoding="utf-8",
        )

    object.__setattr__(settings, "database_path", config_dir / "application.db")
    object.__setattr__(settings, "config_dir", config_dir)
    object.__setattr__(settings, "input_dir", input_dir)
    object.__setattr__(settings, "output_dir", output_dir)
    object.__setattr__(settings, "export_dir", export_dir)
    object.__setattr__(settings, "slides_templates_dir", slides_templates_dir)
    object.__setattr__(settings, "powerpoint_templates_dir", powerpoint_templates_dir)
    app_module.repository.db_path = settings.database_path
    app_module.repository.set_global_database(settings.database_path)
    # Backups resolve their folder from the application data directory, which
    # otherwise still points to the developer's real storage-paths.conf folder.
    object.__setattr__(settings, "data_dir", data_dir)
    monkeypatch.setattr(app_module, "application_data_dir", data_dir)
    app_module.SESSIONS.clear()
    # The tests that need the presentations of the Help generate them (or a fake of them) themselves.
    monkeypatch.setattr(presentations, "GENERATE_AT_STARTUP", False)
    monkeypatch.setattr(app_module, "HELP_GUIDES_AT_STARTUP", False)
    # Bundled Network Insights content is seeded explicitly by the tests that need it.
    return slides_templates_dir


@pytest.fixture(scope="session")
def client_workspace_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The folders of the new workspace every ``client`` test starts with, made once per test process.

    Opening the application on a new workspace creates its databases and seeds its starter content, which takes
    seconds; each test copies these folders instead and opens the application on them, as it reopens a workspace.
    """
    root = tmp_path_factory.mktemp("client-workspace")
    with pytest.MonkeyPatch.context() as monkeypatch:
        slides_templates_dir = _prepare_client_folders(root, monkeypatch, create=True)
        with TestClient(app_module.app):
            # On a busy machine the workspace is still being prepared (its starter content seeded) after the grace period
            # of the startup: it must be complete before the favourites are removed.
            assert app_module.STARTUP_READY.wait(timeout=300), 'The workspace of the tests was not ready.'
            # Tests that need a library explicitly import it; new workspaces stay empty.
            if slides_templates_dir.is_dir():
                shutil.copytree(slides_templates_dir, app_module.active_workspace.slides_templates_dir, dirs_exist_ok=True)
            app_module.register_workspace_template_files(app_module.active_workspace)
            # The test CDRs are NetCheck UK CDRs: the workspace is one of the United Kingdom, with its operators.
            set_workspace_country(app_module.repository, 'GBR')
            # The starter favourites (favourite Bundle Report Templates and Favourite Scorings) are seeded explicitly by
            # the tests that need them; the others start without favourites.
            remove_starter_favourites(app_module.repository)
        wait_for_background_dataset_work()
    from src.modules.core import workspace_store
    for workspace in app_module.workspace_registry.list():
        if workspace_store.in_postgresql(workspace.database_path):
            # (A workspace of the template in PostgreSQL: each test starts from this copy of it, see client.)
            with workspace_store.connection(workspace.database_path) as connection:
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'audit_logs'").fetchone():
                    connection.execute("DELETE FROM audit_logs WHERE action = 'application_started'")
            workspace_store.sqlite_snapshot(workspace.database_path, Path(f'{workspace.database_path}{WORKSPACE_SNAPSHOT_SUFFIX}'))
    registry = app_module.workspace_registry.registry_path
    if workspace_store.in_postgresql(registry):
        # (The registry of the template went to PostgreSQL with its workspaces: the template keeps it as a file, which
        # each test moves into a schema of its own as the application starts.)
        schema = workspace_store.schema_of(registry)
        staged = registry.with_name(f'{registry.name}.snapshot')
        workspace_store.sqlite_snapshot(registry, staged)
        for sidecar in (Path(f'{registry}-wal'), Path(f'{registry}-shm')):
            sidecar.unlink(missing_ok=True)
        os.replace(staged, registry)
        workspace_store.marker_path(registry).unlink()
        workspace_store.drop_schema(schema)
    if app_module.repository.control_state_in_postgresql():
        # (The control state of the template lives in PostgreSQL: each test starts from this copy of it, see client.)
        from src.modules.core import control_store
        control_store.sqlite_snapshot(root / CONTROL_SNAPSHOT)
    for database in root.rglob("*.db"):
        if database.name == CONTROL_SNAPSHOT:
            continue
        with sqlite3.connect(database) as connection:
            # Each test records its own start of the application, as a new workspace does.
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'audit_logs'").fetchone():
                connection.execute("DELETE FROM audit_logs WHERE action = 'application_started'")
                connection.commit()
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return root


CONTROL_SNAPSHOT = 'control-state-of-the-template.db'
# The SQLite copy of a workspace of the template that lives in PostgreSQL, beside where its file would be.
WORKSPACE_SNAPSHOT_SUFFIX = '.template-snapshot'


def _copy_client_workspace(template: Path, root: Path) -> None:
    """The workspace of a test: a copy of the template whose registry names the folders of the test (and, with the
    control state in PostgreSQL, that state as the template left it)."""
    shutil.copytree(template, root, dirs_exist_ok=True)
    if (template / CONTROL_SNAPSHOT).is_file():
        from src.modules.core import control_store
        # (A thread of the test before may still read or write the control state: PostgreSQL ends the deadlock by
        # failing one side, or the row it wrote meanwhile clashes with the copy, and the copy is tried again.)
        for attempt in range(10):
            try:
                control_store.load_sqlite(template / CONTROL_SNAPSHOT)
                break
            except Exception as exc:  # noqa: BLE001 - only those two are tried again
                if not any(word in str(exc).lower() for word in ('deadlock', 'database is locked', 'duplicate key')) or attempt == 9:
                    raise
                time.sleep(0.3 * (attempt + 1))
    registry = root / "data" / "workspaces" / "workspace-registry.db"
    with sqlite3.connect(registry) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(workspaces)")]
        for column in columns:
            connection.execute(
                f'UPDATE workspaces SET "{column}" = REPLACE("{column}", ?, ?) WHERE CAST("{column}" AS TEXT) LIKE ?',
                (str(template), str(root), f"{template}%"),
            )
        databases = [Path(row[0]) for row in connection.execute("SELECT database_path FROM workspaces")]
    # A workspace in PostgreSQL starts from the copy of the template, in a schema of its own (threads of the test before
    # may still read theirs a moment).
    from src.modules.core import workspace_store
    import uuid as _uuid
    for database in databases:
        snapshot = Path(f'{database}{WORKSPACE_SNAPSHOT_SUFFIX}')
        if snapshot.is_file() and workspace_store.in_postgresql(database):
            schema = f"{os.environ.get('DTA_WORKSPACE_SCHEMA_PREFIX', '')}t{_uuid.uuid4().hex[:10]}"
            workspace_store.write_marker(database, {'schema': schema})
            workspace_store.load_sqlite(database, snapshot, check=False)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, client_workspace_template: Path) -> TestClient:
    _copy_client_workspace(client_workspace_template, tmp_path)
    _prepare_client_folders(tmp_path, monkeypatch, create=False)
    # (The wrong passwords and the bans of a test do not reach the next one, nor does it inherit the addresses it signed in from.)
    app_module.access_guard.forget_schemas()
    app_module._open_workspace_access.clear()
    app_module.demo_mode.forget()
    # (What each user had open in the test before, as this process kept it.)
    app_module.workspace_context.forget()
    app_module._REGISTRY_WORKSPACES.clear()

    with TestClient(app_module.app) as test_client:
        # The workspace is ready before the test starts, also on a busy machine (see client_workspace_template).
        assert app_module.STARTUP_READY.wait(timeout=300), 'The workspace of the test was not ready.'
        original_post = test_client.post

        def post_and_wait_for_uploads(url, *args, **kwargs):
            response = original_post(url, *args, **kwargs)
            if str(url).startswith(BACKGROUND_UPLOAD_PATHS):
                wait_for_background_dataset_work()
            return response

        test_client.post = post_and_wait_for_uploads
        # httpx2, which Starlette's TestClient uses once it is installed (the anthropic SDK brings it), keeps one cookie
        # per domain: a session cookie a test sets replaces the one the server gave at sign-in, as it did with httpx.
        cookies = test_client.cookies
        set_cookie = cookies.set

        def replace_cookie(name, value, domain='', path='/'):
            for cookie in [cookie for cookie in cookies.jar if cookie.name == name]:
                cookies.jar.clear(cookie.domain, cookie.path, cookie.name)
            set_cookie(name, value, domain=domain, path=path)

        cookies.set = replace_cookie
        yield test_client
        # A job of this test still running in the background (the copy or the deletion of a workspace) would end in the
        # databases of the next test: it is given the time to finish here.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not app_module.BACKGROUND_TASK_SCHEDULER.is_idle:
            time.sleep(0.01)
    # The next test of this process starts without the workspace of this one: a test without a workspace reads the
    # labels and maps the application ships, not those this test saved.
    app_module.workspace_context.set_server_workspace(None)


def remove_starter_favourites(repository) -> None:
    from src.modules.reporting import bundle_report_templates
    from src.modules.scoring import saved_scorings

    for favourite in bundle_report_templates.list_favourites(repository):
        bundle_report_templates.delete_favourite(repository, favourite['id'])
    for saved_scoring in saved_scorings.list_saved_scorings(repository):
        saved_scorings.delete_saved_scoring(repository, saved_scoring['id'])
