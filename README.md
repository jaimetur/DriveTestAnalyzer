<p align="center">
  <img src="src/web_interface/static/img/brand-mark.png" alt="DriveTest Analyzer logo" width="320">
</p>

<p align="center">
  <a href="https://108.132.147.165:8443/?landing"><img src="https://img.shields.io/badge/%F0%9F%8C%90%20Visit%20the%20website-108.132.147.165%3A8443-0b7a75?style=for-the-badge&labelColor=10314a" alt="Visit the website of DriveTest Analyzer" height="40"></a>
  &nbsp;
  <a href="https://108.132.147.165:8443/login"><img src="https://img.shields.io/badge/%F0%9F%9A%80%20Open%20the%20app-108.132.147.165%3A8443%2Flogin-dd653e?style=for-the-badge&labelColor=10314a" alt="Open DriveTest Analyzer" height="40"></a>
</p>

# DriveTest Analyzer

DriveTest Analyzer is a multi-user web application for processing CDR datasets, exploring KPI performance, building charts and generating template-driven PowerPoint reports. Every workspace keeps its datasets, database, generated output and Report Templates isolated; users and access permissions remain global application configuration.

After login, the application opens **Help Home** by default.

> [!NOTE]
> **Choose the right guide.** This page is the product and deployment quick start. The Help chapters explain module workflows, examples and operational rules.

> [!IMPORTANT]
> **Keep runtime data persistent.** Back up configuration and workspace storage, replace bootstrap passwords and set a private APP_SECRET_KEY before exposing the service.

## In this guide

| Topic | Go to |
| --- | --- |
| Capabilities | [Open section](#capabilities) |
| Modules and sections | [Open section](#modules-and-sections) |
| Quick workflow | [Open section](#quick-workflow) |
| Requirements | [Open section](#requirements) |
| Run from source | [Open section](#run-from-source) |
| Configuration | [Open section](#configuration) |
| Default accounts | [Open section](#default-accounts) |
| Docker deployment | [Open section](#docker-deployment) |
| GitHub Actions and images | [Open section](#github-actions-and-images) |
| Repository layout | [Open section](#repository-layout) |
| Current limitations | [Open section](#current-limitations) |
| More documentation | [Open section](#more-documentation) |

## Capabilities

- Upload and process `CSV`, `XLS`, `XLSX` and `XLSM` files.
- Classify CDR-Data, CDR-Voice, CDR-Speech, Layer3 Logs, the CA Appendix, Multivendor Mappings, Network Inventories (tabular or Cell Configuration KMZ/KML packages) and Region, Cluster and Vendor polygons (`GeoJSON`, `JSON` or zipped shapefiles).
- Combine operator workbook sheets and materialise normalised reporting fields.
- Preview complete datasets with pagination and Excel-style column filters.
- Analyse one processed CDR in CDR Analysis.
- Calculate and revisit NetCheck scoring and operator GAP comparisons in Scoring & GAP Analysis, with CSV and PowerPoint exports.
- Compare RSRP/SINR, map weak-coverage and high-interference areas, and review observed sites, spectrum and network deployment in Network Insights.
- Explore template-driven Designs with synchronized adaptive filters in PPT Designer.
- Index, summarise, prioritise and follow up every call and test that is not completed, with the DT Analyzer RCA root cause, in Non-Qualified Calls.
- Create temporary ad-hoc charts in Chart Builder and run read-only SQL in Query Builder.
- Ask the active workspace questions in your own words in the AI Assistant, and report bugs and requests in Ticket Center.
- Generate NSA/SA PowerPoint reports from PPT Designs, and reports of several modules, on demand or on a schedule, in Reporting.
- Create workspace-owned Auto-calculated Fields and apply them asynchronously to the applicable CDR tables.
- Edit workspace-owned Report Templates in PPT Designer with validation, assistance and chart previews.
- Configure application-wide runtime overrides in Application Config, or manage the Maps, Map Areas, networks, Auto-calculated Fields and scoring methodologies of the active workspace in Workspace Config.
- Track meaningful user/system events in App Logs.
- Follow workspace-scoped background work from floating task cards and stop eligible jobs safely.
- Export, import or transfer configuration, templates and workspaces.
- Keep the databases in SQLite (default) or PostgreSQL, manage their workspace and global tables, create or schedule scoped ZIP backups, and restore detected backup content from Super Admin.

## Modules and sections

### Workspace

Workspace owns data ingestion and workspace-local storage.

- **Workspaces Management**: create, open, close, rename, duplicate or remove workspaces; review disk usage and access.
- **Data Ingestion**: upload one or more source files and confirm each detected type.
- **Queue and Status**: monitor processing, preview data, open CDR Analysis, map/clear vendors, stop, retry or delete datasets.
- **Auto-calculated Fields**: create, duplicate, import, export and rematerialize fields for applicable CDR types in Workspace Config; follow background progress from Workspace.
- **Combined CDR tables**: inspect CDR-Data, CDR-Voice and CDR-Speech combined rows, preview them and recreate a table in the background when required.

### CDR Analysis

CDR Analysis analyses one ready Data, Voice or Speech CDR.

- **Analysis Controls**: dataset, KPI, adaptive filters and aggregations.
- **Dataset Summary**: context, sample counts, KPI cards and percentiles.
- **Charts and Scorecards**: CDF curves and grouped comparisons.
- **Processed Metrics**: filtered/aggregated results and Word/PowerPoint exports.

### PPT Designer

Create, save, duplicate, import and export workspace Designs from a Report Template, each reading the CDRs of its NR Mode (a template serves both and names the NR Mode in its titles). The editor groups the Scope, dates, default, aliased and custom Auto-calculated Field filters, which are applied, saved (Save Filters also applies them), reloaded or discarded together; the Campaign filter chooses the CDRs.

Each Design uses the CDRs of its NR Mode (NSA or SA, set per CDR at upload and editable in the Workspace Datasets table) and of its Campaign filter that the combined CDR tables include (the Final CDR of a campaign before its Weekly and Daily CDRs, or the Active? choice); a new Design follows its newest two campaigns (the newest one for Multivendor Operator_Vendor).

View Design opens immediately and shows centred preparation progress until its navigable 16:9 slides and live Canvas charts are ready. Generate PPT uses the same prepared definition and waits for pending filter decisions.

Design queries read the workspace's combined CDR tables directly; reusable selection manifests and chart models avoid recalculating unchanged work, and a low-priority background worker pre-caches each Design's standard universes (all CDRs and the newest one to four per type) without blocking opening or exporting.

See [PPT Designer Help](help/ppt-designer.md) for the operational workflow and [PPT Designer → Report Template reference](help/ppt-designer.md#report-template-reference) for template authoring, supported chart types and examples.

### Reporting

Reporting keeps **reports**, each one PowerPoint and Word document with the chosen parts of Scoring & GAP Analysis, Network Insights, Non-Qualified Calls, PPT Designer and CDR Analysis. **Generate** builds a report now, and its schedule generates it once or daily, weekly or monthly and emails its files with a description of each one and its filters; **History** lists every report generated with its files and preview. Email delivery, through an SMTP server or a Power Automate flow, with a download link of each file, is configured in Application Config → Email Delivery. Reporting is available to the users whose Modules Profile includes it (Super Admin → Modules Profiles).

### Scoring & GAP Analysis

Calculate scoring from ready Data, Voice and Speech CDRs of one NR Mode, or of both side by side with **NSA vs SA** (each campaign with its NR Mode), grouped by Operator and optional Vendor, Region, City or Campaign in a configurable hierarchy. The latest CDR of each type is preselected; automatic and dataset recalculations include compatible companions.

Filter the selected CDRs by Operator, Vendor, Region, City (including Main Cities) and Campaign using cached values, in the configured hierarchy order. Persisted jobs retain their filters, scoring configuration, coverage and GAP reference comparisons. Results offer reference-style KPI matrices, optional measured values, environment filtering, threshold/GAP colors and labeled charts with an enlarged view, in eight tabs: Summary, Scoring Charts, Scoring Tables, Country Areas, Scoring Trends, GAP Analysis, Points Lost (where the points go, per KPI, per area and per Vendor, kind of site, site and route stretch of the serving cells) and Methodology Impact (two methodologies face to face), in the colour theme each user chooses (Ericsson by default, NetCheck, Umlaut, Vodafone, Midnight, Paper or Heatmap), also in the exports. Operator Maps control operator order and colors.

Scoring Calculation lets each job select a saved methodology while defaulting to the workspace default methodology. Workspace Config manages named scoring methodologies with a default selection, editable category-grouped KPI formulas/filters, additions/deletions, thresholds, weights, score mappings, aggregation hierarchy and GAP priority.

Category totals show points, Environment-relative and global weights; Environment allocations and KPI shares support Points or Weight (%) editing, including Walk at zero points in NetCheck 2026 and custom Environments with explicit CDR matching; all methodologies travel through import/export and backup/restore. Expanded and Summary results show category subtotals and mean KPI GAPs.

Export CSV tables or editable PowerPoint matrices and charts. See [Scoring & GAP Analysis Help](help/scoring-gap-analysis.md).

### Network Insights

Analyse the network behind the measured performance from the radio fields of ready Data, Voice and Speech CDRs: RSRP and SINR distributions and quality classes per Operator, grouped by Campaign, Region, City or CDR type, with changes between the two latest campaigns and Key Findings (six benchmark views of the Data tests with generated headlines); LTE+NR shows LTE and NR in separate sections. Latency & Interactivity compares the gaming and video chat tests. Coverage and interference maps locate grid areas below separate configurable LTE and NR thresholds. Every Multivendor Mapping and Network Inventory (Cell Configuration KMZ packages included) is a dated inventory snapshot: Serving Cells measures the distance from each sample to its serving site, the overshooting samples and cells and the share hosted by another network, 5G Availability finds the 5G sites whose samples get no NR, Network Snapshot compares the snapshots, the owner × host network matrix and the inventory quality, Cluster Sites Density calculates sites per km² and inter-site distances per cluster or region and also lets users select observed CDR sites/cells or complete inventory sites/cells per operator, Spectrum compares licensed holdings (configured in Workspace Config) with the spectrum deployed in the snapshot and the bands observed in the measurements, and Network Deployment counts the sites and cells of each owner network by host network, RAN vendor, technology, band, eMOCN scenario, region, cluster and more, groups Region and Cluster by imported polygon names, falling back to inventory fields when polygons are absent, exports each grouped table to CSV, and offers side-by-side Vodafone and Three Observed Sites/Cells (from CDRs) and Full Sites/Cells Inventory tables with Excel-style column filters, the latter of complete mapping rows filtered by Operator, Vendor, Region, City and Technology, with highlighted operator/vendor/location/technology/cluster fields, complete source attributes, individual CSV exports and Export All to CSV for all deployment views (`_VF`, `_3` or `_VF_3` file suffixes). Workspaces with NSA Report Templates also receive an NSA RF Quality Report Template and Design with RSRP/SINR CDF and bar slides. See [Network Insights Help](help/network-insights.md).

### Non-Qualified Calls

Review every Voice and Speech call and every Data test whose result is not Completed in the ready CDRs: summaries by service, result, status, team and Operator with drill-down, the NQ rate of each campaign and operator, NQ Prioritization (the scoring points each call loses, hotspots and repeated issues), NQ Maps and a map of each call, and the NQ Analysis Center where the teams follow each call up (status, team, assignee, comments) with a root cause recommended from the DT Analyzer RCA, the NetCheck RCA and the RadioLogs RCA results. Each call is identified by its `JOIN_ID`. The follow-up exports to Excel and travels with workspace packages, transfers and backups. See [Non-Qualified Calls Help](help/non-qualified-calls.md).

### Chart Builder

Chart Builder is the ad-hoc chart editor immediately after Network Insights in Help. It reuses Interactive Preview, filters sources by CDR Type, supports multiple processed datasets and creates temporary charts without modifying templates. See [Chart Builder Help](help/chart-builder.md) for examples.

Chart Builder reuses the shared Interactive Preview for ad-hoc analysis.

- Choose Data, Voice or Speech first.
- Select one or more processed datasets of that type.
- Configure title, chart type, KPI, filters, ordered Rows/Columns aggregations and legend.
- Preview changes without creating a report or altering a template.

### Query Builder

Build read-only SQL in Assistance Mode or SQL Mode, inspect paginated results and save reusable workspace queries. Copy exports the visible page; CSV exports every row matching the result filters. See [Query Builder Help](help/query-builder.md).

### AI Assistant

Ask the active workspace questions in your own words, in any language, and get the answer in a chat: the scoring of the operators with any split and filter and a global commentary of it, the saved Scoring results, the Non-Qualified Calls, any list or statistic of the NQ Calls and the rows of the CDRs (a read-only SQL query), the analyses of Network Insights, the charts of the PPT Designer Designs, the campaigns and how the tool works. It uses the AI engines of Super Admin → AI Comment Writers (Kiro CLI or Claude); every name of an operator, vendor, area, campaign, methodology or user is sent to the engine as a code and put back in the answer, coordinates and subscriber identifiers are never sent, every figure comes from a calculation of the tool, and a glossary of the workspace in Workspace Config tells it what the data does not. See [AI Assistant Help](help/assistant.md).

### Ticket Center

Report the bugs of the tool, suggest improvements and ask for new features in tickets of their type, with their screenshots (pasted, dropped or chosen), the version and the date, a priority from P1 to P5 and the module they are about, and follow them with comments; super-admins attend them until they are resolved. A design counts them by type and status, the open ones by priority and module, and those created and resolved each week. See [Ticket Center Help](help/ticket-center.md).

### App Logs

- Filter by User, Executed by, date, type and action.
- Distinguish the initiating user from automatic `system` execution.
- Refresh manually or automatically every five seconds.
- Review authentication, ingestion, processing, generation and administration events.
- Read the active workspace's App Events and the live Execution Log for the running server.

### Application Config and Workspace Config

- **Application Config** stores runtime settings that apply across all workspaces, including Email Delivery. `user-editor`, `admin` and `super-admin` can use Config → Application Config; `user-viewer` cannot.
- **`user-viewer`** is read-only for the workspace: it explores datasets and generates jobs (PPTs, Scoring, Network Insights, queries and reports) but cannot upload, delete, reprocess, map or clear datasets, or save, rename or delete Designs, saved queries and Scoring jobs.
- **Workspace Config** is selected from the Config dropdown and groups Main Cities, Mappings & Reference Data (Operator, Vendor and Campaign Maps, Map Areas, Spectrum Holdings, Serving Networks and the CDR Field Dictionary), Auto-calculated Fields and Scoring & GAP Analysis Setup (methodologies, Scoring Export Panels and the AI Assistant glossary) for the active workspace. The PPT Templates and the Report Template reference are in PPT Designer. It uses Application Config's teal/navy palette and a Modules & Sections navigator. `user-editor`, `admin` and `super-admin` can manage these panels when a workspace is open; `user-viewer` cannot.
- These scopes remain separate: Application Config values are global, while templates, maps and methodologies stay with their workspace and use the existing portable package formats.

### Administrator Config (Admin tab)

For `admin` and `super-admin` roles:

- **Import / Export / Transfer**: portable ZIP jobs, Full Environment workspace selection, server-to-server transfer and recovered packages; only super-admins import packages.
- **Datasets Management**: inspect and rename workspace datasets.

### Super Admin (Super Admin tab)

For the `super-admin` role only:

- **Users**, **Modules Profiles**, **Workspace Groups** and **Access Requests**: accounts (name, role, password and status), the main modules each one sees and the workspaces it opens, also for several users at once, and the requests of new users.
- **Interface Settings**: the order, titles, icons, colours and labels of the main tabs.
- **Presentations** and **AI Comment Writers**: the workspaces whose figures the Help presentations show, and the AI engines (Kiro CLI or Claude) that write the generated comments and answer the AI Assistant.
- **Database Management**: **Backup Protection** for granular on-demand/scheduled backups and overwrite-confirmed restore, plus **Database Viewer** for grouped application, workspace and combined-CDR tables, including the Operator Mappings, Vendor Mappings and Chart mapping groups tables, with server-side filters, editing and cleanup.
- **Reset Application**: start again as a new deployment.

### Documentation tabs

- **Readme**: this concise product and deployment guide.
- **Changelog**: versioned release notes.
- **Help**: detailed task and technical documentation.

See [Product overview](help/overview.md) for a detailed tour of every module and [Technical considerations](help/technical-considerations.md) for calculation, normalisation, mapping, filtering, storage and performance rules. The detailed Workspace guide is [Workspace Management](help/workspace-management.md), including its Data Ingestion section.

## Quick workflow

1. Sign in and open or create a workspace.
2. Upload the required source files in Workspace.
3. Confirm their types and wait for **Processed**.
4. Optionally map the Vendor of the CDRs from Multivendor Mappings and Network Inventories.
5. Use CDR Analysis, PPT Designer, Scoring & GAP Analysis, Network Insights, Non-Qualified Calls, the Builders, the AI Assistant or Reporting.
6. Review long-running work in the floating task cards and **PPT Generation Jobs**.
7. Check App Logs if an operation fails.

## Requirements

- Python 3.15 for source development, with pandas 3 (`requirements.txt` installs it; pandas 2 has no build for Python 3.15). The Docker image uses `python:3.15-slim`.
- Node.js with a Chromium-family browser for the chart rendering of exports and, optionally, LibreOffice for the Word versions and the previews of reports, when running from source (the Docker image includes them).
- Docker Engine with Compose for the recommended service deployment.
- Writable persistent configuration and data directories.

## Run from source

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python -m uvicorn src.DriveTestAnalyzer:app --reload --port 7279
```

Open `http://127.0.0.1:7279`.

### macOS launcher

The project keeps `DriveTest Analyzer.app` under `macos-launcher/`. It uses the DriveTest Analyzer logo as its icon and a universal native executable for Apple Silicon and Intel Macs. Its control window starts the local server on port `7200` without opening the browser automatically.

Use **Open in Browser** to open the configured local URL, **Restart Server** to stop the current process cleanly before starting its replacement, or **Stop Server and Quit**. Closing the window, pressing `⌘Q`, or choosing **Quit** in the Dock also stops the server cleanly. The launcher monitors forced application termination so the server cannot remain orphaned after its window disappears.

It reuses a working project `.venv` when available; otherwise, including when that environment contains Intel-only packages, it creates the separate native `.drivetest-analyzer-venv` environment and installs the dependencies. Python 3.15 or later must be available on the Mac.

Build the complete installer from the project root:

```bash
./macos-installer/build-installer.zsh
```

The script compiles the universal native executable into `macos-launcher/DriveTest Analyzer.app`, signs the application bundle, and creates `macos-installer/DriveTest Analyzer Installer.pkg`. Double-click the resulting package and follow the standard Installer prompts to install the launcher in `/Applications`; administrator approval may be requested by macOS.

When opened from `/Applications`, the launcher asks for the project folder once and remembers it in Application Support. Keep the project folder available: the launcher runs its source code and stores its PID and log in `.drivetest-analyzer-runtime/`.

### A second Mac that follows the checkout

A development Mac that no other device can reach (a managed laptop whose network closes every incoming connection) can keep a second Mac of the network in step with `tools/mirror/mirror-sync.sh`; every connection goes from the development Mac to it over SSH. Its checkout is synchronized within a second or two, every saved change or (`--follow commits`) every commit, and its application restarts when Python sources change. With `--code-only` the second Mac is a server of its own, with its data, backups, report schedules and emails, that always runs the development code; without it, the second Mac also receives the configuration and data folders every few minutes, the SQLite databases as consistent online backups (databases moved to PostgreSQL are not sent), and serves them in mirror mode (`DRIVETEST_ANALYZER_MIRROR_OF`: no backup or report schedules, no emails, a notice on every page). See [`tools/mirror/README.md`](tools/mirror/README.md).

Run tests with:

```bash
pytest -q
```

The tests are grouped in one folder per package of `src/modules` (`tests/core`, `tests/scoring`, `tests/nq`…), so `pytest -q tests/scoring` runs those of one module. They run in parallel, one process per CPU (`pytest-xdist`), the slowest first as the last run measured them (kept in the pytest cache); `pytest -q -n 0` runs them in one process, for `-s` or a debugger. The tests that drive programs outside the application (a browser and LibreOffice, for minutes) are marked `external` and left out: `pytest -q -m external` runs them, and `pytest -q -m "external or not external"` every test, as the Unit Tests workflow does.

## Configuration

Local storage roots can be set in [`storage-paths.conf`](storage-paths.conf). Environment variables override that file.

| Variable | Purpose |
| --- | --- |
| `APP_NAME` | Application name shown in the UI. |
| `APP_HOST` | Bind address of `python src/main.py`; defaults to `0.0.0.0`. |
| `APP_PORT` | Production HTTP port; the standard deployment uses `7200`. |
| `APP_DEV_PORT` | Development service port. |
| `APP_SECRET_KEY` | Private session-signing secret. |
| `APP_CONFIG_DIR` | Global database, users, permissions and transfer offers. |
| `APP_DATA_DIR` | Workspace registry, workspaces, Report Templates and transfer packages. |
| `APP_ASSETS_DIR` | Bundled assets and PowerPoint masters. |
| `DATABASE_URL`, `REDIS_URL` | Optional PostgreSQL database and Redis server of the application; without them everything stays in SQLite (see [Deployment Configuration](help/configuration.md#runtime-settings)). |
| `DTA_CONTROL_IN_POSTGRESQL`, `DTA_WORKSPACES_IN_POSTGRESQL` | `1` moves the control state, or every workspace with their registry, to `DATABASE_URL` once at the next start, checked table by table; `0` brings them back into their SQLite files the same way; without them nothing moves. |
| `DRIVETEST_ANALYZER_REPORT_CHART_RENDERER` | Report and preview renderer. Defaults to `canvas`; set `pil` to use the legacy server-side painter. |
| `DRIVETEST_ANALYZER_DESIGN_FRAME_CACHE_SNAPSHOTS` | Recently used PPT snapshots that keep chart data frames in memory. Defaults to `3`; lower it on servers with little RAM. |
| `DRIVETEST_ANALYZER_MIRROR_OF` | Set on a mirror of another installation (see [`tools/mirror/README.md`](tools/mirror/README.md)): it runs no backup or report schedules, sends no emails and says on every page that it is a synchronized copy. |
| `DRIVETEST_ANALYZER_DEVELOPMENT_COPY_OF` | Set on a development copy to the address (or a name) of the server that holds the data in use: every page says so, with a link. |
| `TZ` | Container timezone, for example `Europe/Madrid`. |
| `HOST_CONFIG_DIR` | Host path mounted as persistent configuration. |
| `HOST_DATA_DIR` | Host path mounted as persistent data. |
| `IMAGE_REPOSITORY` | Published container repository. |
| `IMAGE_TAG` | Container tag to deploy. |
| `CONTAINER_NAME` | What the name of every production container starts with (`dta`). |
| `WEB_PROCESSES`, `JOB_WORKERS` | Total web processes and job workers. |
| `COMPOSE_PROFILES`, `POSTGRES_PASSWORD`, `HOST_POSTGRES_DIR` | `postgres` starts PostgreSQL 17 and Redis 7 with the application; the password of its database and the host folder of its data. |

Before version 0.6.0 the application was named Dashboard Analytic. Variables with the former `DASHBOARD_ANALYTIC_` prefix are still read when the matching `DRIVETEST_ANALYZER_` variable is not set, and export packages, JSON exports and backups created with the former name (format identifiers and backup files starting with `dashboard-analytic-`) are still imported and restored.

Do not commit real secrets or customer data. Change the bootstrap passwords after the first deployment.

## Default accounts

A new empty configuration database creates these accounts once:

| Username | Initial password | Role |
| --- | --- | --- |
| `super` | `super123` | `super-admin` |
| `admin` | `admin123` | `admin` |
| `demo` | `demo123` | `user-viewer` |

All three initially have access to the `Default` workspace. Accounts are not recreated or reset on later starts.

## Docker deployment

### Production

Production pulls the configured published image and persists `config/` and `data/` on the host.

```bash
docker compose --env-file docker/.env -f docker/docker-compose.yml up -d --pull always
```

Key behaviour:

- Uses `${IMAGE_REPOSITORY}:${IMAGE_TAG}`.
- Pulls the selected tag on start.
- Supports native `linux/amd64` and `linux/arm64` images.
- On x86-64 CPUs without AVX, use `IMAGE_TAG=latest-noavx`, with DuckDB compiled for x86-64-v2.
- Includes `assets/powerpoint-templates/Template_VodafoneThree.pptx` in the image.
- Mounts configuration and workspace data outside the container.
- Optionally starts PostgreSQL and Redis beside the application (the profile `postgres`, see [Docker deployment](help/docker-deployment.md#postgresql-and-redis)).
- Enters by port `7200` by default (a load balancer in front of the web processes: `WEB_PROCESSES` and `JOB_WORKERS`, see [How many processes](help/docker-deployment.md#how-many-processes)).

Check status and logs:

```bash
docker compose --env-file docker/.env -f docker/docker-compose.yml ps
docker compose --env-file docker/.env -f docker/docker-compose.yml logs -f
```

### Development

The development stack mounts source code and enables reload mode:

```bash
docker compose --env-file docker/.env -f docker/docker-compose-dev.yml up --build
```

### Example production environment

```env
APP_NAME=DriveTest Analyzer
APP_PORT=7200
APP_SECRET_KEY=replace-with-a-long-private-value
APP_CONFIG_DIR=/app/config
APP_DATA_DIR=/app/data
APP_ASSETS_DIR=/app/assets
TZ=Europe/Madrid

HOST_CONFIG_DIR=/volume1/docker/data/drivetest-analyzer/config
HOST_DATA_DIR=/volume1/docker/data/drivetest-analyzer/data

IMAGE_REPOSITORY=jaimetur/drivetest-analyzer
IMAGE_TAG=latest
CONTAINER_NAME=dta

WEB_PROCESSES=1
JOB_WORKERS=0
COMPOSE_PROFILES=web-${WEB_PROCESSES},workers-${JOB_WORKERS}
```

### Persistent layout

```text
<deployment-root>/
├── config/
│   └── application.db
└── data/
    ├── scheduled-backups/
    │   ├── full/
    │   └── light/
    ├── transfer-packages/
    └── workspaces/
        ├── workspace-registry.db
        └── <workspace>/
            ├── <workspace>.db
            ├── .cdr-store/           # Parquet copies of the CDRs
            ├── input/
            └── output/
                └── reports/
                    ├── ppt-designs/      # PPT Designer PowerPoint jobs
                    ├── cdr-analysis/        # CDR Analysis exports
                    ├── network-insights/    # Network Insights exports
                    └── reporting-jobs/      # Runs of the reports of Reporting and their files
```

In this example `<deployment-root>` is `/volume1/docker/data/drivetest-analyzer`; the Compose files and `.env` live in a separate stack folder such as `/volume1/docker/stacks/drivetest-analyzer`. With PostgreSQL, `application.db`, `workspace-registry.db` and each `<workspace>.db` stay as the copies of the moment they moved, beside their `.in-postgresql.json` markers, and the databases live in PostgreSQL (`HOST_POSTGRES_DIR`).

Back up both persistent roots, and with PostgreSQL its database. Backing up only the container does not preserve application state.

### Safe update

1. Back up `HOST_CONFIG_DIR` and `HOST_DATA_DIR` (and, with PostgreSQL, its database).
2. Set the intended `IMAGE_TAG`.
3. Pull and restart the Compose stack.
4. Sign in and confirm users, workspace access and templates.
5. Open a workspace and verify its datasets.
6. Generate a small PPT Design or report before normal production use.

## GitHub Actions and images

The repository workflows run tests, build/push images and package source bundles.

- Unit Tests run on pushes to `main`, `master` and `develop`, on pull requests and on demand, with Python 3.15.
- Version tags publish the corresponding image tag.
- Successful builds refresh `latest` according to workflow rules.
- Pushes to `main` refresh the `main` tag.
- Published manifests include AMD64 and ARM64 variants.
- Build Docker also publishes `latest-noavx` and `<version>-noavx` (AMD64 only), with the DuckDB wheel that Build DuckDB without AVX compiles once per DuckDB version.
- Build Docker also packages the Compose files, `docker/.env`, the execution notes and the documentation as `DriveTestAnalyzer_docker_bundle.zip`, and Build All the source as `DriveTestAnalyzer_<version>_source.zip` and, when a release is created, a GitHub release with the notes of that version of `CHANGELOG.md`.
- Build cache accelerates unchanged dependency layers while source layers are invalidated by the current commit.

Required repository secrets:

- `DOCKERHUB_USERNAME`
- `DOCKERHUB_TOKEN` or `DOCKERHUB_PASSWORD`

Inspect a published manifest:

```bash
docker buildx imagetools inspect ${DOCKERHUB_USERNAME}/drivetest-analyzer:latest
```

## Repository layout

```text
DriveTestAnalyzer/
├── src/                                       # FastAPI application, modules and browser UI
├── tests/                                     # Unit and integration tests, one folder per package of src/modules
├── tools/                                     # Release helper (CreateUpdateRelease.py), postal layer builder, mirror/ and presentations/ (the Help presentations generator)
├── docker/                                    # Dockerfile, Compose files and environment settings
├── assets/powerpoint-templates/               # PowerPoint master/layout file (Template_VodafoneThree.pptx)
├── assets/autocalculated-fields/             # Auto-calculated Fields every new workspace starts with
├── assets/scoring-methodologies/             # Scoring methodologies added to every workspace
├── assets/ppt-templates/                     # Report Templates added to every workspace
├── assets/ppt-designs/                     # Designs added to every workspace
├── assets/scoring-report-configurations/     # Scoring report configurations added to every workspace
├── assets/query-builder-queries/             # Query Builder queries added to every workspace
├── assets/bundle-report-template-favourites/ # Reports of Reporting added to every workspace
├── assets/scoring-favourite-scorings/        # Scoring & GAP Favourite Scorings added to every workspace
├── assets/labels-operators/                  # Operators of the 50 main countries for new workspaces
├── assets/labels-vendors/                    # Vendor Maps of a new workspace
├── assets/labels-campaigns/                  # Default Campaign Maps of every workspace
├── assets/map-areas/                         # Map Areas per country and world countries for the Points Lost Map
├── macos-launcher/                            # DriveTest Analyzer.app native launcher
├── macos-installer/                           # Installer build script and .pkg
├── help/                                      # Detailed in-app documentation
├── storage-paths.conf                         # Optional local config/, data/ and assets/ roots
├── .github/workflows/                         # Unit Tests, Build Docker and Build All
├── pyproject.toml, requirements.txt           # Project metadata and dependencies (Python 3.15)
├── config/                                    # Default global application database (when storage-paths.conf does not override it)
├── data/workspaces/                           # Default workspace registry and isolated workspace data
├── README.md
├── CHANGELOG.md
├── CONTRIBUTING.md
└── CODE_OF_CONDUCT.md
```

## Current limitations

- General analysis caches remain process-local; PPT Designer preview manifests and report-faithful compact chart models persist in the cache folder of each workspace and survive application restarts. Design data itself is read from the columnar copies of the CDRs.
- SQLite, the default storage, suits one server with few users at a time; for many users at once, move the databases to PostgreSQL. In both modes the writers of a workspace take turns.
- Scoring starts from NetCheck 2026 Q2 Drive City/Road rules. Walk is supported at zero initial points with City-derived thresholds that require validation before allocation; custom environments can be configured using supported CDR fields and formula operations.

## More documentation

- [Help home](help/help.md)
- [Product Presentations](help/presentations.md)
- [Product overview](help/overview.md)
- [Technical considerations](help/technical-considerations.md)
- [Deployment Configuration](help/configuration.md)
- [Docker deployment](help/docker-deployment.md)
- [Web Interfaces](help/web-interface.md)
- [Workspace Management](help/workspace-management.md)
- [CDR Analysis](help/datasets-analysis.md)
- [Network Insights](help/network-insights.md)
- [Non-Qualified Calls](help/non-qualified-calls.md)
- [PPT Designer](help/ppt-designer.md)
- [Scoring & GAP Analysis](help/scoring-gap-analysis.md)
- [Reporting](help/reporting.md)
- [Chart Builder](help/chart-builder.md)
- [Query Builder](help/query-builder.md)
- [AI Assistant](help/assistant.md)
- [Ticket Center](help/ticket-center.md)
- [App Logs](help/app-logs.md)
- [Application Config](help/app-config.md)
- [Workspace Config](help/workspace-config.md)
- [Administrator Config](help/administrator-config.md)
- [Super Admin](help/super-admin.md)
- [Project structure](help/project-structure.md)
- [Roadmap](help/roadmap.md)
- [Benchmarking Providers](help/benchmarking-providers.md)
