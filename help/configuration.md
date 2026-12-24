# Deployment Configuration

DriveTest Analyzer separates application settings, storage roots and Docker deployment variables. Source installations can set the three storage roots in `storage-paths.conf`; real environment variables take precedence. Docker deployments normally keep all settings in `docker/.env`.

> [!IMPORTANT]
> **Three storage roots.** Keep configuration, workspace data and writable assets on persistent storage. Code template/static overrides are separate settings.

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Set the runtime settings | [Runtime settings](#runtime-settings) · [Application Config page](#application-config-page) |
| Choose where the data is stored | [Storage roots](#storage-roots) · [Persistence layout](#persistence-layout) |
| Override a bundled asset | [Code asset overrides](#code-asset-overrides) |
| Configure the Docker service | [Docker settings](#docker-settings) |
| Create the first accounts | [Bootstrap accounts](#bootstrap-accounts) |
| Check the installation | [Validation checklist](#validation-checklist) |

## Runtime settings

| Variable | Purpose | Default or typical value |
| --- | --- | --- |
| `APP_NAME` | Application-name setting retained by the runtime configuration. Current release branding remains DriveTest Analyzer. | `DriveTest Analyzer` |
| `APP_HOST` | Bind address used when launching `python src/main.py`. | `0.0.0.0` |
| `APP_PORT` | Port of the application run from its sources, and of the entrance (the load balancer) in Docker. | `7200` |
| `APP_DEV_PORT` | Development host port mapped to the container service. | `7300` |
| `DRIVETEST_ANALYZER_SECRETS_KEY` | Key that encrypts the passwords the tool keeps for itself (the [Smart Orchestrator](workspace-config.md#smart-orchestrator) connections). Without it the server creates the `secrets.key` file of `APP_CONFIG_DIR`, readable only by its user; neither travels with exports, transfers or backups. | Not set (the `secrets.key` file) |
| `DRIVETEST_ANALYZER_REPORT_CHART_RENDERER` | Renderer for reports, previews and PPT exports. | `canvas`; use `pil` only for the legacy painter |
| `DRIVETEST_ANALYZER_CHROMIUM` | Optional explicit Chromium-family executable used by the server Canvas renderer. | Auto-detected supported browser |
| `DRIVETEST_ANALYZER_DESIGN_FRAME_CACHE_SNAPSHOTS` | Number of recently used PPT snapshots that keep their chart data frames in memory. Lower it on servers with little RAM. | `3` |
| `DRIVETEST_ANALYZER_MIRROR_OF` | Names the installation this server is a synchronized copy of (a *mirror*, kept with `tools/mirror` of the source code). A mirror runs no recurring backups or Reporting schedules, sends no emails and says on every page that what is changed on it is overwritten by the next synchronization; `/healthz` reports it as `mirror_of`. A server started without environment variables (the macOS launcher) is a mirror when `APP_CONFIG_DIR` holds a `mirror-of` file with that name. | Not set |
| `DRIVETEST_ANALYZER_DEVELOPMENT_COPY_OF` | Names the server that holds the data in use (its address, or a name) on a development copy of it. A development copy works as any server; every page says that the data in use is on the other server, with a link when it is named by its address, and that what is changed on the copy stays on its computer; `/healthz` reports it as `development_copy_of`. A server started without environment variables (the macOS launcher) takes it from a `development-copy-of` file in `APP_CONFIG_DIR`, read without a restart. | Not set |
| `TZ` | IANA timezone used by Docker and displayed/persisted timestamps. | `Europe/Madrid` |
| `IGNORE_EVENT_TIME_FILTERING` | When true, ignores date and template filters based on Event_Start_Time or Event_End_Time. | `false` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` | Default SMTP server, port and encryption (`starttls`, `ssl` or `none`) of the emails of the tool. Admin → [Email Delivery](administrator-config.md#email-delivery) overrides these and the next email variables. | Not set; `587`; `starttls` |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | Default SMTP account. The password is used whenever no password is saved in Application Config. | Not set |
| `SMTP_FROM`, `SMTP_FROM_NAME` | Default sender address and name of the emails. | Not set; `DriveTest Analyzer` |
| `SMTP_MAX_ATTACHMENTS_MB` | Default limit for the total size of a [Reporting](reporting.md) email's attachments. | `20` |
| `EMAIL_LINK_DAYS` | Default days the View Online and Download links of the [Reporting](reporting.md) emails work. | `60` |
| `DATABASE_URL` | PostgreSQL database of the application (`postgresql://user:password@host:5432/database`), for many users at once. With it, the App Events of each workspace are written through it at once and moved into the workspace every 2 seconds, and the Route Comparisons, Methodology Impacts and GAP by Core Node a restart interrupted are queued again. Without it everything stays in SQLite; while it does not answer, App Events and those jobs go on without it, but what the next two settings moved to it cannot be read until it answers again. | Not set |
| `REDIS_URL` | Redis server shared by the processes of the application (`redis://host:6379/0`). Optional: with it, what one process changes (a workspace written, a Campaign Map saved, the columns of the CDRs) the others forget at once; what any process reads or works out of a workspace (the pages of Non-Qualified Calls and E2E Analysis, the CDR previews, the caches of Scoring, Network Insights, PPT Designer and the Bundle Reports, the results of the Saved Scorings as served) serves every process and survives restarts until the workspace changes; the figures of the status bar, the times of the requests and the counts of the caches are shared; and each result is built once. Without it each process keeps its own, as before. App Events records when it stops or starts answering. | Not set |
| `DTA_CONTROL_IN_POSTGRESQL` | `1` moves the control state of the application to `DATABASE_URL` at the next start: users, access, Ticket Center, notifications and settings, in the schema `control`. It moves once, checked table by table. `config/application.db` stays as the copy of that moment, beside `application.db.in-postgresql.json` (which must stay), and can be moved into the backups folder: the application no longer reads it. Packages and backups keep carrying an `application.db`, written from PostgreSQL. `0` brings it back into `application.db` at the next start, once, checked the same way (the application then reads the file; `1` would move it again). Without the setting nothing moves either way. | Not set (`application.db`) |
| `DTA_WORKSPACES_IN_POSTGRESQL` | `1` moves every workspace to `DATABASE_URL` at the next start, each into a schema of its own (`ws_` and its identity), and the registry of the workspaces with them; new workspaces are made there. Each moves once, checked table by table, before anything opens it (a large workspace takes minutes; the start shows which one is moving). Its `.db` file stays as the copy of that moment, beside `<workspace>.db.in-postgresql.json` (which must stay), and can be moved into the backups folder: the application no longer reads it. The CDR rows stay in their Parquet copies; packages, backups, transfers and duplicates keep carrying a `database.sqlite` written from PostgreSQL, and Query Builder runs its queries as SQLite runs them. Writers still take turns per workspace, as in SQLite, and wait at most 30 seconds; readers never wait for them. `0` brings every workspace and then the registry back into their files at the next start, once, each checked the same way (one that cannot come back stays in PostgreSQL and says why in App Events); new workspaces are then made in SQLite. Without the setting nothing moves either way, and new workspaces are made in SQLite. | Not set (one `.db` file per workspace) |
| `DTA_PORTAL_URL`, `DTA_NODE_CLIENT_ID`, `DTA_NODE_SECRET` | Make this server a node of a portal: its address, and the client and secret **Super Admin → Workspace / Customer Servers** of the portal gives (see [Several servers](docker-deployment.md#several-servers)). | Not set (a server of its own, or the portal) |
| `FORWARDED_ALLOW_IPS` | The proxies believed when they say the address and the protocol of each client, separated by commas (`*` for any). By default, those of the machine and of private networks. Set it when the proxy in front of the server has a public address. |
| `DTA_LEADER` | With several processes of the server on the same data (`DATABASE_URL`), one leads: the schedules (backups, Reporting, emails, RadioLogs RCA, alarms), idle work, the background jobs of a process that stopped and what a start finds interrupted run only in it, and another process takes over within 10 s when it stops. `0` keeps a process from ever leading (a replica that only serves pages). `standby` makes it the stand-in of the control process, whose address it needs in `DTA_CONTROL_URL`: it leads only after that one has not answered for 2 minutes, and until it answers again. `docker/docker-compose.yml` sets both. | `1` |
| `DTA_REQUEST_THREADS` | The threads that run the requests of the pages at once (AnyIO gives 40): with many users, a slow request never keeps the quick ones waiting for a thread. | `100` |
| `DTA_NO_IDLE_WORK` | `1` runs no idle work (the Map Areas placed, the PPT Designs and reports prepared in advance, the reads refreshed while idle): only for the copy of a load test (`tools/loadtest`), which measures what the users ask for. | Not set |
| `DTA_TASK_QUEUE` | `1` (with `DATABASE_URL`) sends the heavy background jobs (the Saved Scoring calculations, the GAP by Core Node, the Route Comparisons and Methodology Impacts, the Scoring History, the Auto-calculated Fields, the reads of Enrich with Smart Orchestrator and the TMA, Smart Orchestrator, CA and Map Area fields) to a durable queue in PostgreSQL that the job workers (`python -m src.job_worker`, `--interactive` for those a user waits for) take, one at a time each and one per workspace when it changes its data; a job of a worker that stopped is queued again (3 times at most). Without a job worker alive, the server runs them itself as before. | Not set (`1` in the Docker stack) |

Before version 0.6.0 the application was named Dashboard Analytic. Variables with the former `DASHBOARD_ANALYTIC_` prefix are still read when the matching `DRIVETEST_ANALYZER_` variable is not set, and export packages, JSON exports and backups created with the former name (format identifiers and backup files starting with `dashboard-analytic-`) are still imported and restored.

## Application Config page

`user-editor`, `admin` and `super-admin` accounts persist runtime settings in the application database with **Config → Application Config**: the timezone, chart renderer, Chromium executable, event time filtering, simultaneous tasks and public address of the server ([Email Delivery](administrator-config.md#email-delivery) is set by admins in Admin). Saved values take precedence over Docker and environment variables and apply to every workspace; see [Application Config](app-config.md#runtime-settings). Workspace-owned chart mappings are in [Workspace Config](workspace-config.md) and the PPT Templates in [PPT Designer](ppt-designer.md#ppt-templates); both need an active workspace.

`0.0.0.0` is a server bind address, not a browser destination. When the application binds to it locally, open `http://127.0.0.1:7200` or `http://localhost:7200`. From another computer, use the server's reachable hostname or IP address and the published host port.

Sessions need no key: each one is a random code of its own, kept only as its hash.

**Sessions.** A login ends after one hour without activity in its browser; the owner account of the tool keeps it for 90 days.

- A valid session goes on across restarts and updates of the application: only the hash of its token is kept, in the **User Login Sessions** table of the application database. While it is valid, the login page opens the application.
- It ends when the user signs out, changes their password (on their other browsers) or has it reset, and when the account is deactivated or deleted. A change of role applies within a minute.
- A session token is a credential: serve the application over HTTPS outside local development.

## Storage roots

| Variable | Contains |
| --- | --- |
| `APP_CONFIG_DIR` | Global `application.db`: users, roles, workspace permissions, application state and transfer offers (in PostgreSQL once moved there, see [Persistence layout](#persistence-layout)). |
| `APP_DATA_DIR` | Workspace registry and directories (their databases in PostgreSQL once moved there), uploads, generated output, PPT caches, map tiles, backup ZIPs and temporary transfer/export packages. |
| `APP_ASSETS_DIR` | Bundled PowerPoint masters used by report and PPT generation. |

Only these three variables are accepted in `storage-paths.conf`:

```text
APP_CONFIG_DIR = /srv/drivetest-analyzer/config
APP_DATA_DIR = /srv/drivetest-analyzer/data
APP_ASSETS_DIR = /srv/drivetest-analyzer/assets
```

Relative paths are resolved from the project root. `~` and environment-variable references are expanded. If the file is absent, the defaults are `config/`, `data/` and `assets/` inside the project. Environment variables with the same names override the file, which lets Docker use `/app/config`, `/app/data` and `/app/assets` without editing a developer's local configuration.

A data folder copied or moved to another place, machine or user (for example from `/Users/<other>/DriveTestAnalyzer/data`) can be used as it is: at startup, a workspace whose folder is missing at the path the registry stored but exists under `APP_DATA_DIR/workspaces/` is pointed at its new place, together with the file and folder paths its database stored (CDRs, scoring history files, PPT jobs and report runs).

The process needs read/write access to `APP_CONFIG_DIR` and `APP_DATA_DIR`, including permission to create atomic temporary files and, for the databases kept in SQLite, their WAL/SHM sidecars. `APP_ASSETS_DIR` only needs to be readable during ordinary operation.

## Code asset overrides

These advanced environment variables relocate application code assets; they are not valid entries in `storage-paths.conf` nor workspace storage locations, and ordinary source and Docker installations keep their defaults:

- `APP_TEMPLATE_DIR` (default `src/web_interface/templates`): Jinja HTML templates.
- `APP_STATIC_DIR` (default `src/web_interface/static`): CSS, JavaScript, images and fonts served below `/static`.

## Docker settings

These values are consumed by Compose rather than by the Python application:

| Variable | Purpose |
| --- | --- |
| `IMAGE_REPOSITORY` | Published Docker image repository. |
| `IMAGE_TAG` | Image version to pull and run. |
| `CONTAINER_NAME` | What the name of every container starts with (`dta`: `dta-web-01-control`, `dta-postgresql-db`…). |
| `WEB_PROCESSES` | Total web processes: 1, 2, 4, 8, 12, 16, 24, 32, 48, 64 or 96 (`1` by default; recommended: the vCPUs of the machine). More than one needs PostgreSQL (see [How many processes](docker-deployment.md#how-many-processes)). |
| `BACKGROUND_WORKERS` | Total background workers: 0, 1, 2, 4, 6 or 8 (`0` by default; recommended: 2 at least). They need PostgreSQL. |
| `APP_PUBLISH_ADDRESS` | Address of the machine `APP_PORT` is published on: `127.0.0.1` behind a gateway of the machine (all of them by default). |
| `HOST_CONFIG_DIR` | Host directory mounted at `/app/config`. |
| `HOST_DATA_DIR` | Host directory mounted at `/app/data`. |
| `COMPOSE_PROFILES` | What starts: `web-${WEB_PROCESSES},background-${BACKGROUND_WORKERS}`, written so. `postgres` before them starts the PostgreSQL (`db`) and Redis (`cache`) containers with the application, reachable only by it; then set `POSTGRES_PASSWORD`, `DATABASE_URL` and `REDIS_URL` too (see `docker/.env`). |
| `POSTGRES_PASSWORD` | Password of the PostgreSQL database of the `db` container: long and random, also written in `DATABASE_URL`. |
| `HOST_POSTGRES_DIR` | Host directory of the PostgreSQL data. |
| `POSTGRES_OPTIONS` | More settings of the PostgreSQL server, such as `-c shared_buffers=8GB -c work_mem=32MB` on a machine with 128 GB. Its `max_connections` is worked out from the processes. |
| `POSTGRES_SHARED_MEMORY` | Shared memory of the `db` container, for the queries PostgreSQL splits among several processes (`512mb` by default); raise it with `work_mem`. |
| `REDIS_MEMORY` | Memory of the Redis cache (`16gb` by default). Once full, it removes the values not used for longest. |

Production publishes the load balancer on `APP_PORT` and each web process on `127.0.0.1`, from `7201`; development maps `${APP_DEV_PORT}:7200`. `APP_ASSETS_DIR=/app/assets` points to assets bundled in the image, so the standard Compose files persist only config and data.

Use a pinned `IMAGE_TAG` when a production deployment must be reproducible. See [Docker Deployment](docker-deployment.md) for complete commands and upgrade checks.

## Persistence layout

The configured roots produce this high-level layout:

```text
APP_CONFIG_DIR/
└── application.db

APP_DATA_DIR/
├── workspaces/
│   ├── workspace-registry.db
│   └── <workspace>/
├── transfer-packages/
├── scheduled-backups/
│   ├── full/
│   └── light/
└── .map-tiles-cache/

APP_ASSETS_DIR/
└── powerpoint-templates/
    └── Template_VodafoneThree.pptx
```

Where the databases live depends on the storage mode:

- **SQLite (default):** `application.db`, `workspace-registry.db` and the `<workspace>.db` file of each workspace folder, as above.
- **PostgreSQL** (`DTA_CONTROL_IN_POSTGRESQL`, `DTA_WORKSPACES_IN_POSTGRESQL`): the control state in the schema `control`, each workspace in a schema of its own (`ws_` and its identity) and the registry in another. Each moved file stays as the copy of the moment it moved, beside its `<file>.in-postgresql.json` marker, which must stay; the file itself can be moved into the backups folder.
- **Both modes:** the CDR rows (the Parquet copies of `.cdr-store`), uploads, output, caches, backups and packages stay in these folders.

Report Templates are records in each workspace database. CSV files appear in export, transfer and backup ZIPs as their portable representation; no persistent template CSV directory is required.

The starter content of every workspace stays a code asset in the application folder: `assets/autocalculated-fields/default-autocalculated-fields.json` (Auto-calculated Fields), `assets/labels-operators/`, `assets/labels-vendors/`, `assets/labels-campaigns/`, `assets/scoring-methodologies/`, `assets/scoring-report-configurations/`, `assets/ppt-templates/`, `assets/ppt-designs/`, `assets/query-builder-queries/`, `assets/scoring-favourite-scorings/` and `assets/bundle-report-template-favourites/` (see [Workspace Management](workspace-management.md#workspace-lifecycle)), as are the Map Areas included with the application (`assets/map-areas/`); changing `APP_ASSETS_DIR` currently relocates the PowerPoint master lookup only.

For the complete workspace, output and cache tree, see [Project Structure → Persistent data layout](project-structure.md#persistent-data-layout).

## Bootstrap accounts

> [!WARNING]
> **Initial access.** Replace the bootstrap passwords before exposing the service.

A brand-new empty `application.db` creates these accounts once:

- `super / super123` — `super-admin`
- `admin / admin123` — `admin`
- `demo / demo123` — `user-viewer`

All three receive access to the `Default` workspace. Later restarts do not recreate deleted users, reset passwords or restore changed roles.

After first login:

1. Click the username badge.
2. Change every bootstrap password that will remain enabled.
3. Review roles and workspace access in Admin.
4. Store the session secret and deployment configuration in the approved secret-management system.

## Validation checklist

- `http://127.0.0.1:7200/healthz` responds locally, or the equivalent published host and port responds remotely.
- A file uploaded to `Default` remains after an application or container restart.
- Workspace Report Templates and PPT definitions remain available.
- The workspace size and cache size reflect the configured data root.
- PPT preparation writes nothing in the workspace: its caches are kept in memory.
- With PostgreSQL, after the first start each moved database has its `.in-postgresql.json` marker beside its file and App Events records the move.
- `APP_CONFIG_DIR` and `APP_DATA_DIR`, and with PostgreSQL its database, are included in infrastructure backups.
