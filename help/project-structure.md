# Project structure

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Find my way around the repository | [Repository tree](#repository-tree) |
| Find the server or browser code of a feature | [Python application layer](#python-application-layer) · [Browser layer](#browser-layer) |
| Know where the data is stored | [Persistent data layout](#persistent-data-layout) |
| Find the bundled assets and the documentation | [Bundled assets](#bundled-assets) · [Documentation](#documentation) |
| Run the tests and deliver a release | [Tests, tooling and delivery](#tests-tooling-and-delivery) |
| Understand the high-concurrency architecture (portal and nodes, PostgreSQL, Redis, worker processes) and its migration plan | [High-Concurrency Architecture](/documents/reports/high-concurrency-architecture), below this chapter in Help Navigation |

## Repository tree

> [!IMPORTANT]
> **Source and runtime data.** Keep uploaded datasets, workspace databases, generated output and backups out of source control. The default runtime folders are excluded from Git and Docker build context. Cache files are regenerable; user data is not.

```text
DriveTestAnalyzer/
├── src/
│   ├── DriveTestAnalyzer.py
│   ├── main.py
│   ├── config.py
│   ├── branding.py
│   ├── version.py
│   ├── dataset_worker.py
│   ├── report_worker.py
│   ├── modules/
│   │   ├── core/
│   │   ├── cdr/
│   │   ├── cdr_analysis/
│   │   ├── mapping/
│   │   ├── network/
│   │   ├── network_insights/
│   │   ├── scoring/
│   │   ├── nq/
│   │   ├── ppt_designer/
│   │   ├── reporting/
│   │   ├── builders/
│   │   ├── assistant/
│   │   ├── ticket_center/
│   │   └── help/
│   ├── utils/
│   └── web_interface/
│       ├── templates/
│       └── static/
│           ├── js/
│           └── css/
├── assets/
│   ├── autocalculated-fields/
│   ├── bundle-report-template-favourites/
│   ├── labels-campaigns/
│   ├── labels-operators/
│   ├── labels-vendors/
│   ├── map-areas/
│   ├── powerpoint-templates/
│   ├── ppt-designs/
│   ├── ppt-templates/
│   ├── query-builder-queries/
│   ├── scoring-favourite-scorings/
│   ├── scoring-methodologies/
│   └── scoring-report-configurations/
├── docker/
├── help/
├── macos-launcher/
├── macos-installer/
├── tests/
├── tools/
├── .github/workflows/
├── storage-paths.conf
├── pyproject.toml
├── requirements.txt
├── README.md
├── CHANGELOG.md
├── CONTRIBUTING.md
└── CODE_OF_CONDUCT.md
```

Runtime `config/` and `data/` directories use project-local defaults but are excluded from source control and Docker build context.

## Python application layer

- `src/main.py`: shared source, PyCharm and Docker launcher using `APP_HOST`, `APP_PORT` (or `DRIVETEST_ANALYZER_BIND_PORT`, set by the Compose files to `7200`), `DRIVETEST_ANALYZER_RELOAD` and the timestamped Uvicorn logging configuration.
- `src/DriveTestAnalyzer.py`: FastAPI application, page/API routes, workspace activation, shared background-task orchestration and Admin portability.
- `src/config.py`: environment and `storage-paths.conf` resolution.
- `src/branding.py`: product identifiers of exports, backups and environment variables, and compatibility with those written under the former Dashboard Analytic name.
- `src/dataset_worker.py`: isolated worker process that parses large CDR source files outside the server process.
- `src/report_worker.py`: worker process that generates a report on its schedule for a workspace that is not open in the server.
- `src/version.py`: application version and release date shown by the UI.
- `src/modules/`: the business modules, one package per module of the application: `core` (storage, workspaces, users, events, transfers and starter content), `cdr` (ingestion, the columnar store, CDR types, fields and the Layer3 Logs), `cdr_analysis`, `mapping` (Operator, Vendor, Region, Cluster and Campaign Maps), `network` (inventory, cells, Map Areas and Postal Codes), `network_insights`, `scoring` (Scoring & GAP Analysis and the Saved Scorings), `nq` (Non-Qualified Calls), `ppt_designer`, `reporting` (the reports with their schedules and runs, Report Templates and the document composer), `builders`, `assistant`, `ticket_center` and `help`.
- `src/modules/core/repository.py`: global/workspace schemas, migrations and persistence methods, the same SQL whether the databases live in SQLite or PostgreSQL.
- `src/modules/core/app_database.py`, `control_store.py`, `workspace_store.py` and `portable_db.py`: the optional PostgreSQL database (`DATABASE_URL`); the move of the control state, the workspace registry and each workspace into it, checked table by table, the SQLite files written from it for packages and backups, and `back-to-sqlite`; and the sqlite3-compatible connection that runs the SQL of SQLite on PostgreSQL. `app_event_inbox.py` and `job_queue.py` write the App Events and keep the background jobs through it.
- `src/modules/cdr/cdr_store.py`: the columnar copy of the CDRs, their only store (Parquet files per CDR in `.cdr-store`, kept up to date in the background by the triggers of the CDR tables, which are emptied once copied, as the combined tables), the rows it gives the SQL that reads an emptied table, the compaction of a workspace database in SQLite and its DuckDB catalog of views; `src/modules/core/disk_space.py` gives the free space it and the backups can use.
- `src/modules/core/workspaces.py`: workspace registry, lifecycle, path migration, duplication and deletion.
- `src/modules/core/output_layout.py`: module folders below `output/reports/` and the one-time move of documents written with the former layout.
- `src/modules/core/upload_sessions.py`: resumable dataset uploads (chunks kept in `.upload-sessions` of the workspace until the upload ends); `static/js/workspace/background_uploads.js` sends and resumes them on every page.
- `src/modules/core/workspace_cache.py`: the cache folder of a workspace (`.cache` beside its database, one folder per module: `scoring`, `network-insights`, `ppt-designer`, `bundle-reports` and `nq-calls`), and the move of the cache folders of earlier versions to it when the workspace opens.
- `src/modules/cdr/ingestion.py`: workbook/CSV ingestion, CDR classification helpers and derived input fields.
- `src/modules/cdr/cdr_types.py` and `cdr_field_profiles.py`: the CDR type of each workspace (NetCheck, Umlaut, P3, RootMetrics) and the field profile of each type, the CDR columns every module reads; `umlaut_cdr.py` reads the Umlaut service workbooks (their sides and the columns the tool derives) and `cdr_field_dictionary.py` keeps the fields a workspace changes in its CDR Field Dictionary (`static/js/workspace/cdr_field_dictionary.js` in Workspace Config).
- `src/modules/cdr_analysis/analytics.py`: single-dataset analytical calculations.
- `src/modules/cdr_analysis/exports.py`: CDR Analysis Word and PowerPoint output, including the multi-dataset Summary CDR Analysis.
- `src/modules/network_insights/network_insights_export.py`: Summary Network Insights PowerPoint and Word output.
- `src/modules/network_insights/network_insights_findings.py` and `network_insights_findings_slides.py`: the Key Findings of Network Insights (six benchmark views of the Data tests with their headlines) and their slides drawn with shapes in the colours of the theme; `static/js/network_insights/network_insights_findings.js` draws them on the page.
- `src/modules/core/starter_content.py`: the starter content of every workspace (methodologies, Report Templates, Designs and Auto-calculated Fields from `assets`).
- `src/modules/network/map_areas.py`: Map Areas of a workspace (`map_area_layers`): the countries of the tests, the geoBoundaries levels and downloads, imported layers and the area of each test used by the Scoring points-lost map.
- `src/modules/network/postal_areas.py`: Postal Codes of a workspace (`map_area_postal_layers`), for the Saved Scorings that ask for them: up to three maps per country (full postcodes, one point per place and an own file), worked out from the postal code points of GeoNames or imported, of which each Saved Scoring chooses one.
- `src/modules/help/presentations.py`: the presentations of the Help with live figures: the figures of the workspaces chosen in Super Admin (read without changing their databases), their generation with `tools/presentations` into `presentations/current` of the data directory (at startup when one is missing, in the background when their figures or the generator change, and with Regenerate Presentations), and `/api/presentations` and `/presentations/files/…`, which serve the last ones generated. None is kept with the application.
- `src/modules/help/demo_videos.py` and `tools/demo_videos/`: the demo videos of the modules: the private demo instance with fictitious data (`demo_instance.py`, with `seeds/<tour>.py` for what a tour needs), the tours of the modules (`tours/<id>.js`, each line of narration with its subtitles in every language), the recorder that uses the tool live in a headless Chromium (`recorder.js`), the narrator (`speak.js`, Kokoro), and the music, mixing and encoding into `demo-videos/current` of the data directory, served by `/api/demo-videos` and `/demo-videos/files/…`; `static/js/help/demo_video_player.js` is their player on the landing page and in the Help.
- `src/web_interface/static/js/help/presentation_viewer.js`: shows a `presentations` code block of a Help chapter (their ids, one per line) as their cards and opens them in the slide viewer (`presentations.json` lists each one with its PowerPoint, the title of each slide by section and its figures, and `<id>/slide-NN.png` and `thumb-NN.png` are its slides).
- `src/modules/reporting/report_tasks.py`: the schedules of the reports and their runs (`report_tasks`, `report_task_runs`), the generation of their files, email bodies, the scheduler and the artifact provider registry for other modules.
- `src/modules/core/email_delivery.py`: Email Delivery settings (Admin → Email Delivery: an SMTP server), the signed links of the emails and sending.
- `src/modules/core/notifications.py`: the emails the tool sends on its own (access requests and the activation of their users, password resets and Ticket Center updates), each recorded in App Events.
- `src/modules/integration/`: the [Integration API](integration-api.md) v1 of the active testing tools: `models.py` (the contract `dta.handoff/v1`, from which `openapi.json` is generated; a copy in `docs/integration/openapi-v1.json`), `store.py` (hand-offs, events, idempotency keys and clients in the control database), `tokens.py` (JWTs signed with RS256 and their JWKS), `api.py` (`/oauth/token`, `/oauth/jwks`, `/.well-known/openid-configuration` and `/api/v1/integration/…`) `webhooks.py` (the signed webhooks, every 5 s) and `backchannel.py` (the sign-out notifications of the tools). `help/integration-guides/<tool>.md` keeps the guide of each tool (what it reads, sends and exposes), a draft to agree with its owner, listed in Help Navigation below the chapter.
- `src/modules/nq/non_qualified_calls.py`: Non-Qualified Calls: indexing of the NQ calls of every CDR (`nq_calls`, `nq_call_sources`), their follow-up (`nq_call_tracking`, `nq_call_comments`, `nq_call_history`, `nq_call_options`), the Analysis Center catalog in the workspace (`nq_analysis_fields`, `nq_root_catalog`, `nq_rca_results`), the DT Analyzer RCA of the calls (`nq_dta_rca_results`), the automatic statuses, the summary, lifecycle, RCA insights and drill-down queries, the Excel export, the NQ Call Tracking portability document and its routes.
- `src/modules/nq/nq_catalog.py`: NQ Analysis Center catalog without database access: the sections, default fields, statuses, teams, root cause catalog and Status Rules, their validation and the Excel catalog workbook.
- `src/modules/nq/nq_prioritization.py`: NQ Prioritization: the scoring points each Non-Qualified Call loses (from the Scoring History of its campaign), its repeated issues by place, the Prioritization Rules that prioritize it and fill its Priority (`nq_call_priority`, `nq_priority_campaigns`), its calculation in the background and the panel.
- `src/modules/nq/nq_rca.py`: NQ RadioLogs RCA results file format and the root cause recommendation merged from the NetCheck RCA, the RadioLogs RCA, the DT Analyzer RCA, the comments and previous decisions.
- `src/modules/nq/nq_dta_rca.py`: DT Analyzer RCA of Non-Qualified Calls: the values it reads, its default rules and their validation, and the evaluation that gives every call its root category, cause, domain, evidence and confidence (`non_qualified_calls` stores them in `nq_dta_rca_results`).
- `src/modules/nq/nq_tests_around.py`: the tests around each Non-Qualified Call for the DT Analyzer RCA: the other operators tested at the same moment and place (a shared failure) and the radio of the operator at the same place at other times.
- `src/modules/cdr_analysis/cdr_reporting.py`: Report Template parsing, filters, aggregations, chart contracts, map tiles and chart rendering.
- `src/modules/ppt_designer/ppt_designer.py`: PPT definitions, direct combined-CDR SQL selections, preview/model caches, live previews, filtered chart data and PPT Designer jobs.
- `src/modules/cdr_analysis/canvas_chart_renderer.mjs`: Node/Chromium-compatible Canvas rendering used for consistent interactive and exported charts.
- `src/modules/core/auth.py`: password and authentication helpers.
- `src/modules/core/access_guard.py`: usernames locked after wrong passwords and addresses banned.
- `src/utils/`: chart, filesystem and font utilities shared by modules.

## Browser layer

- `src/web_interface/templates/`: Jinja pages of the application: the shared `base.html` layout, login, Workspace, CDR Analysis, PPT Designer, Scoring & GAP Analysis, Network Insights, Non-Qualified Calls, Reporting (`report_jobs.html`), Chart Builder, Query Builder, AI Assistant, Ticket Center, App Logs, Application Config and Workspace Config (`configuration.html`, `workspace_configuration.html`), Admin and Super Admin (`admin.html`) and document viewing (`doc_view.html`), with the panels shared by several of them in their own templates.
- `src/web_interface/static/js/`: the scripts of the pages, in one folder per module (`core` holds the shared UI behaviour of every page, the common chart drawing, rich texts and image buttons; `workspace`, `ppt_designer`, `scoring`, `network_insights`, `nq`, `reporting`, `builders`, `ticket_center`, `assistant` and `help` those of each module). `reporting` holds `bundle_report_template.js` (the Reports tab, the report editor and the dialog that follows and previews a report), `reporting_history.js` (the tabs of the page and History) and `reporting_pickers.js` (the pickers of the report editor).
- `src/web_interface/static/css/`: the styles, in the same folders: `core` for the application and rich texts, and one folder per module for its own styles.
- `src/web_interface/static/markdown_renderer.js`: in-app README, Changelog and Help rendering, including cross-document heading anchors.
- `src/web_interface/static/img/`: brand and interface images.
- `src/web_interface/static/reports/`: reports kept as pages of their own, in their own design, such as the Umlaut and P3 CDR compatibility reports, the High-Concurrency Architecture and the Active Testing Tools Integration (each in a folder with its pictures); the Help shows them below their chapter in Help Navigation (`HELP_REPORTS` in `src/DriveTestAnalyzer.py`, `/documents/reports/<id>`).

## Persistent data layout

Scoring calculations live in `src/modules/scoring/scoring.py`, with the authoritative rules stored in the workspace database. `saved_scorings.py` keeps the Saved Scorings (every selection used, with its result calculated in the background and saved until its CDRs or methodology change) in `saved_scorings`; `scoring_history.py` keeps the Scoring History; `scoring_config.py` validates workspace KPI settings and GAP priority; `scoring_views.py` projects saved configuration snapshots into comparison matrices and signed GAP views. `scoring_exports.py` uses the CDR PowerPoint master for saved-result exports. The Saved Scorings and their results travel with the workspace database, and the Favourite Scorings without results as the Scoring & GAP Favourite Scorings element of packages and backups.

```text
APP_CONFIG_DIR/
└── application.db

APP_DATA_DIR/
├── workspaces/
│   ├── workspace-registry.db
│   └── <workspace>/
│       ├── <workspace>.db
│       ├── .cdr-store/
│       ├── .cache/
│       │   ├── bundle-reports/
│       │   ├── network-insights/
│       │   ├── nq-calls/
│       │   ├── ppt-designer/
│       │   └── scoring/
│       ├── input/
│       └── output/
│           └── reports/
│               ├── ppt-designs/
│               ├── cdr-analysis/
│               ├── network-insights/
│               └── reporting-jobs/
├── transfer-packages/
├── scheduled-backups/
│   ├── full/
│   └── light/
└── .map-tiles-cache/
    └── openstreetmap/
```

Directories are created when their corresponding feature first needs them, so an unused workspace may contain only its database and basic input/output roots. SQLite can also create temporary `-wal` and `-shm` sidecars beside active databases. With PostgreSQL, each moved `.db` file is the copy of the moment it moved, beside its `.in-postgresql.json` marker, and the database lives in a schema (see [Persistence layout](configuration.md#persistence-layout)).

### Global database

`APP_CONFIG_DIR/application.db` (with PostgreSQL, the schema `control`) owns:

- users, roles and workspace access lists, Modules Profiles and Workspace Groups;
- global application state (Application Config, Interface Settings);
- the tickets of Ticket Center;
- server-transfer offers.

### Workspace registry

`APP_DATA_DIR/workspaces/workspace-registry.db` (with PostgreSQL, a schema of its own) owns workspace IDs, display names, registered paths, lifecycle status and the active-workspace pointer. Registry paths are rewritten during portable import instead of preserving absolute paths from another server.

### Workspace database

Each `<workspace>.db` (with PostgreSQL, its schema `ws_<uid>`) owns:

- dataset records, processing profiles and audit logs;
- individual materialised dataset-row tables and combined Data/Voice/Speech reporting tables;
- Auto-calculated Field definitions;
- complete database-backed Report Templates in `report_templates`;
- saved PPT definitions in workspace state;
- cached PPT selection metadata and bounded row identities;
- PowerPoint history in `design_ppt_jobs`.

Report Templates become CSV files only inside portable export, transfer and backup packages.

### Regenerable PPT cache

PPT Designer keeps its preview manifests and Canvas chart models in memory and in the `.cache/ppt-designer` folder of the workspace (up to 1 GB, the least recently used removed first); opening a workspace removes the `.design-data-cache` folder and `.design-cache-version.json` earlier versions wrote, and moves there the cache tables earlier versions kept in the workspace database. Design rows remain only in the columnar copies of the CDRs. The cache can be cleared without removing datasets, PPT definitions, templates or generated jobs, and clearing it does not trigger an automatic rebuild.

### Generated output

- `output/reports/ppt-designs/`: PPT Designer jobs and their persistent PNG, tooltip and Canvas-model assets.
- `output/reports/cdr-analysis/`: CDR Analysis PowerPoint and Word exports.
- `output/reports/network-insights/`: Summary Network Insights PowerPoint and Word exports.
- `output/reports/reporting-jobs/`: the runs of the reports of **Reporting**, one folder per run with its files and the preview of its report.
- `output/reports/reports-old/` and `output/reports/reports-charts-old/`: the PowerPoint reports and Chart Sets of a reports module of earlier versions, kept as they were (no module writes there any more).

Workspaces, backups and transfer packages created with the former layout (module folders directly below `output/` and loose documents in `output/reports/`) are moved to these folders the first time the workspace is opened, and the job paths stored in the workspace database follow them.

`transfer-packages/` holds temporary or recoverable portable packages. `scheduled-backups/` is the default Super Admin backup destination, with the full backups in `full/` and the light ones in `light/`. `.map-tiles-cache/openstreetmap/` is a shared regenerable tile cache outside individual workspaces.

## Bundled assets

- `assets/powerpoint-templates/Template_VodafoneThree.pptx` supplies slide masters, named layouts and placeholders; its Title Page, Transition and Title Only layouts have the Vodafone-Three red with the Ericsson mark. `src/modules/reporting/report_structure.py` gives every cover and transition its sizes, places and counter.
- `assets/autocalculated-fields/default-autocalculated-fields.json` holds the Auto-calculated Fields every new workspace starts with (the only source of default fields).
- Starter content added to every workspace that does not have it yet (see `src/modules/core/starter_content.py`): `assets/scoring-methodologies/*.json` (Scoring methodologies in the portable configuration format), `assets/ppt-templates/<nsa|sa>/*.csv` (Report Templates, named after their file), `assets/ppt-designs/*.json` (Designs without CDRs, dates or Operator and Vendor filters), `assets/scoring-report-configurations/*.json` (saved Scoring report configurations), `assets/query-builder-queries/*.json` (saved Query Builder queries), `assets/bundle-report-template-favourites/*.json` (the reports of **Reporting**, naming their Designs, without a schedule) and `assets/scoring-favourite-scorings/*.json` (Favourite Scorings without CDRs, each taking those of its Campaign choice). Adding a file to these folders ships it.
- `assets/labels-operators/operators-by-country.json` holds the operators (labels, corporate colours and CDR spellings) of the 50 main countries, which a workspace created for one of them starts with (see `src/modules/mapping/workspace_countries.py`).
- `assets/labels-vendors/default-vendor-maps.json` holds the Vendor Maps (labels, colours and CDR spellings) a new workspace starts with.
- `assets/labels-campaigns/default-campaign-map.json` holds the default Campaign Maps (label format, order of the radio modes and exceptions) of the workspaces without their own.
- `assets/map-areas/` holds the Map Areas shipped with the application (one `<ISO3>.json.gz` per country, such as the UK ITL3 areas, listed in `manifest.json`), the world country polygons that find the country of each test and, in `postal/`, the Postal Codes shipped with the application (see its README).
- Workspace Report Templates supply slide/chart definitions and are documented in [PPT Designer → Report Template reference](ppt-designer.md#report-template-reference).

## Documentation

- `README.md`: product summary, source quick start and deployment overview.
- `CHANGELOG.md`: versioned release history.
- `help/help.md`: in-app Help index.
- `help/presentations.md`: every presentation of the tool, of the modules and the Full Presentation.
- `CONTRIBUTING.md` and `CODE_OF_CONDUCT.md`: contribution and conduct guidelines.
- `help/overview.md`: product and module tour.
- `help/technical-considerations.md`: data interpretation, persistence, caching and job semantics.
- Other Help chapters: focused operational and deployment guides.

The Help navigation order and labels are curated in `src/DriveTestAnalyzer.py`. Renaming an article requires updating that list, incoming links and related tests.

## Tests, tooling and delivery

- `tests/`: the tests, in one folder per package of `src/modules` (`core`, `cdr`, `cdr_analysis`, `mapping`, `network`, `network_insights`, `scoring`, `nq`, `ppt_designer`, `reporting`, `builders`, `assistant`, `ticket_center` and `help`) plus `tools` (the release helper), `support` (the synthetic CDRs and Scoring results the tests share) and `fixtures` (their data files).
- `tests/core/test_app.py`: routes, shared UI, Admin, documentation and integration behaviour.
- `tests/ppt_designer/test_ppt_designer.py`: PPT definitions, filtering, caching, rendering and PPT jobs.
- `tests/cdr_analysis/test_cdr_reporting.py`: template, filter and chart contracts.
- `tests/conftest.py`: points every test process at storage of its own before the application is imported (no test reaches the local installation), and the `client` fixture. Each test process prepares a new workspace once (its databases and starter content) and every test opens the application on a copy of it, as it reopens a workspace. Dataset sources are parsed in the background, so after upload, retry, reprocess and mapping requests the fixture waits for those workers and the combined CDR rebuilds they start; `wait_for_background_dataset_work()` does the same for work queued by other requests.
- `tools/presentations/`: the generator of the presentations of the Help, in Ericsson style (Node.js: `build.js`, `art.js`, and `package.json` with its `package-lock.json`). It keeps only the sources of the presentations: the server generates them, and none is kept in the repository. `benchmarking-providers/` keeps the deck of the adaptation to other benchmarking providers in its own design: a picture of each slide, the `slides.html` they are taken from (`node module_decks.js <folder> benchmarking-providers` takes them again, to copy into the folder) and `slides.json` with their order, section, title and speaker notes, which `build.js` turns into its PowerPoint; `architecture/` keeps the pictures of its two deployment slides (AWS and the Ericsson cloud), with their footers numbered 03 and 04, which close the Architecture presentation. The folder of each main module (`workspace/`, `cdr-analysis/`… `ticket-center/`) and `radiologs-rca/` keep the `content.js` of their deck, and `dt-analyzer-rca/` the `slides.html` and `slides.json` of the DT Analyzer RCA deck: when the presentations are generated, `module_decks.js` draws each of them into `slides.html` (from its `content.js`), takes the pictures of its slides with a headless Chromium browser, writes its `slides.json` into the work folder of the generation and, run by hand, warns of any text past the footer, out of its box or under the logo. `build.js` also joins the slides of the others into the full presentation, whose sections name the presentation of their slides: the Help shows their pictures, so it is not rendered. The server runs `build.js` with the figures of `src/modules/help/presentations.py`; by hand, `npm install` and `node build.js <folder>` there write them into `<folder>` with the figures written in `build.js` (`node module_decks.js <folder> [id…]` draws only the decks named), and `python tools/presentations/render.py <folder>`, from the project root, renders with LibreOffice, as the previews of the reports of **Reporting**, the slides of the decks of native slides (Overview, Architecture, one-slider and roadmap): `build.js` writes the pictures of the decks of their own design itself.
- `tools/mirror/`: `mirror-sync.sh` and `mirror-remote.sh`, which keep a second Mac in step with the development checkout (see `tools/mirror/README.md`).
- `tools/loadtest/`: the load test of the [High-Concurrency Architecture](/documents/reports/high-concurrency-architecture), run at night on the AWS server against a copy of it, never against the server in use:
  - `run_night.sh`: copies the configuration, the data the pages read and the PostgreSQL database into `/data/drivetest-loadtest`, starts the copy (`compose.yaml`: its own PostgreSQL and Redis, 4 CPUs and 24 GB, no schedules nor idle work, no port), runs the simulated users and stops them at once when the server in use answers slowly (95% of its requests over 1 s);
  - `prepare_copy.py`: on the copy only, turns off Email Delivery and the clients of the Integration API and creates the accounts of the simulated users;
  - `loadtest.py`: the simulated users (asyncio and httpx): each signs in, keeps the stream of the background tasks open, asks for the status bar every 15 s and works in Scoring (35%), Non-Qualified Calls (25%), Network Insights (15%), PPT Designer (10%), Reporting (10%) or the administration pages (5%); its report gives the goals of the architecture and each request, with what the server measured (Super Admin › Alarms).
- `macos-launcher/` and `macos-installer/`: the native `DriveTest Analyzer.app` launcher (`DriveTestAnalyzerLauncher.m` and `launch-server.zsh`) and the script that compiles, signs and packs it into an installer (`build-installer.zsh`).
- `tools/build_postal_layer.py`: builds a layer of `assets/map-areas/postal` from the GeoNames postal code file of a country.
- `tools/CreateUpdateRelease.py`: release helper that updates `src/version.py`, the `pyproject.toml` project version and the current `CHANGELOG.md` release, and can create and push a release branch.
- `pyproject.toml`: package metadata and runtime dependencies (kept in sync with `requirements.txt`) plus the pytest configuration.
- `.github/workflows/`: automated tests, Docker publishing and source packaging.
- `docker/`: production/development Compose files, image definition and execution notes.

Run the complete suite from the repository root:

```bash
python -m pytest -q
```

It runs in parallel, one process per CPU (`pytest-xdist`, set in `pyproject.toml`), the slowest tests first as the last run measured them (kept in the pytest cache, see `tests/conftest.py`); `-n 0` runs it in one process, for `-s` or a debugger, and a folder (`python -m pytest -q tests/scoring`) runs the tests of one module. The tests process their datasets in their own process instead of a worker for each one (one test keeps the worker), and share the synthetic Scoring results of a run between their processes (`tests/support/shared_results.py`). The tests that drive programs outside the application (a browser and LibreOffice, for minutes) are marked `external` and left out of the suite: `-m external` runs them, and `-m "external or not external"` every test, as the Unit Tests workflow does.

Keep databases, uploaded customer files, generated output, cache files and secrets out of source control.

The database-backed scoring configuration and its import/update procedure are documented in [Scoring methodology configuration](scoring-gap-analysis.md#methodology); reference source documents are not runtime dependencies.
