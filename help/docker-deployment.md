# Docker deployment

Docker Compose is the recommended service deployment. Production pulls a published image; development mounts source and enables reload.

> [!IMPORTANT]
> **Persist host storage.** Mount the configuration and data directories before recreating a container. Files kept only in the container layer do not survive its replacement.

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Check what is needed before installing | [Before deployment](#before-deployment) |
| Run the production service | [Production](#production) |
| Run a development instance | [Development](#development) |
| Know what each container does, and its port | [Containers and ports](#containers-and-ports) |
| Serve more users at once | [How many processes](#how-many-processes) |
| Keep the data in PostgreSQL instead of SQLite | [PostgreSQL and Redis](#postgresql-and-redis) |
| Keep the data across restarts | [Persistence](#persistence) · [Backup scope](#backup-scope) |
| Start, stop and check the service | [Operations](#operations) · [Server not answering](#server-not-answering) |
| Upgrade without losing data | [Safe upgrade](#safe-upgrade) · [Build cache and stale-image checks](#build-cache-and-stale-image-checks) |
| Connect two servers for transfers | [Server-to-server connectivity](#server-to-server-connectivity) |

## Before deployment

- Install Docker Engine and Compose.
- Create persistent host directories for configuration and data.
- Copy or prepare `docker/.env`.
- Set the correct IANA `TZ` value.
- Confirm that ports `7200` and `7201` are available (and one more for each web process added) or map another host port.

## Production

```bash
docker compose --env-file docker/.env -f docker/docker-compose.yml up -d --pull always
```

The production stack:

- uses `${IMAGE_REPOSITORY}:${IMAGE_TAG}`;
- applies the configured pull policy;
- mounts persistent config/data paths;
- includes the bundled PowerPoint master;
- includes Node.js with the packages of the generator of the Help presentations, Chromium and LibreOffice: the server generates the presentations, with live figures, in the background into the data directory, where they stay across image updates (see [Presentations](super-admin.md#presentations));
- checks `/healthz` every 30 seconds (the container health check) and restarts unless stopped;
- runs without source-code bind mounts;
- supports native AMD64 and ARM64 images.

### Containers and ports

Every container starts with `CONTAINER_NAME` (`dta`):

| Container | Port | What it does |
| --- | --- | --- |
| `dta-caddy-proxy-lb` | `APP_PORT` (`7200`) | The entrance: a load balancer (`lb`, a Caddy proxy) that shares the users among the web processes, each user always on the same one; one that does not answer gets nobody, and the administration goes to the control one. |
| `dta-web-01-control` | `7201` | The web process that leads (Web Control): the administration, the schedules (backups, Reporting, emails, RadioLogs RCA, alarms) and everything of the whole server, and pages too. |
| `dta-web-02-worker` … `dta-web-96-worker` | `7202` … `7296` | The web workers: they work for the users, reading the data, calculating and answering their pages. `dta-web-02-worker` is also the stand-in of the control one. |
| `dta-bg-01-worker-general`, `dta-bg-03-worker` … `dta-bg-08-worker` | None | The background workers: heavy calculations of any kind, one at a time each. |
| `dta-bg-02-worker-interactive` | None | Only the calculations a user waits for on screen. |
| `dta-postgresql-db`, `dta-redis-cache` | None | The database and the shared cache, reached only by the application. |

- **Entrance:** users enter by `APP_PORT` only. The ports `7201` to `7296` answer only from the machine itself, to check one process.
- **HTTPS:** the balancer serves HTTP. With a gateway of the machine in front (the AWS server has one, `server-caddy-proxy-gw`, for every application it hosts), point it to `APP_PORT` only and set `APP_PUBLISH_ADDRESS=127.0.0.1` to close that port to the network; the address of each user reaches the application through both.

### If the control container is down
With two web processes or more, `dta-web-02-worker` takes its place by itself:

- **When:** the control one has not answered for **2 minutes**, stopped or hung. An update takes less, so it does not count.
- **Meanwhile:** the administration, the schedules and the alarms work in `dta-web-02-worker`. During those 2 minutes the administration does not answer; the rest of the pages do all the time.
- **Emails:** the super-admins get one about a minute after the stand-in starts, and another when the control one is back ([The control process does not answer](super-admin.md#alarms)).
- **The return:** when the control one answers again it takes everything back within seconds. Nothing to do.
- **What is lost:** what only the control one was doing when it stopped (a backup, a transfer, a day of the RadioLogs RCA), as with any restart.
- **App Events:** `control_stand_in_started` and `control_stand_in_ended`.
- **Not covered:** the whole machine, PostgreSQL or the network down. Nothing inside the server can tell of those: watch it from outside.

### How many processes

Only two numbers are set, in `docker/.env` (marked `>>> SET`). The ports, the balancer and the connections of PostgreSQL follow on their own:

- **`WEB_PROCESSES`:** total web processes, the control one included: 1, 2, 4, 8, 12, 16, 24, 32, 48, 64 or 96 (`1` by default). Recommended: as many as vCPUs the machine has. Each uses one CPU core at most and some 500 MB of memory. Users at work at the same time, approximately:
  - 13 times the web processes keeping every goal (95% of the requests under 0.5 s, 99% under 1 s, errors under 2%);
  - 20 times the web processes keeping only the 95% around 1.5 s.
- **`BACKGROUND_WORKERS`:** total background workers: 0, 1, 2, 4, 6 or 8 (`0` by default). Recommended: 2 at least. They take the heavy background jobs (Saved Scoring calculations, GAP by Core Node, Route Comparisons, Methodology Impacts, Scoring History, Auto-calculated Fields, the reads of Enrich with Smart Orchestrator and the TMA, Smart Orchestrator, CA and Map Area fields) from a durable queue in PostgreSQL, so the web processes keep answering meanwhile. A job of a worker that stops is queued again; without a worker alive the application runs them itself.
- **Needed:** more than one web process, or any background worker, needs PostgreSQL and Redis (below).
- **Large machines:** with 48 web processes or more, set `DTA_DATABASE_POOL_MAX=10`, so that PostgreSQL holds fewer connections. More than 16 web processes were not measured: repeat the load test (`tools/loadtest`) on the machine.
- **Example:** `docker/aws` keeps the files of the AWS server as a reference, without passwords: its `.env`, and the gateway of the machine (`server-caddy-proxy-gw`) with its `Caddyfile`.
- **Measured:** on a server of 16 vCPU, 16 web processes serve 220 users at work at the same time within every goal ([High-Concurrency Architecture](/documents/reports/high-concurrency-architecture)).
- **To raise them:** change the numbers and start production again as above.
- **To lower them:** stop everything first, or Docker leaves the containers that are no longer needed running:

```bash
docker compose --env-file docker/.env -f docker/docker-compose.yml --profile "*" down
```

### Several servers

Each customer can have its own server (a *node*) behind one *DT Analyzer Portal Server* (the portal) with the accounts of all of them (see [Servers of the customers](super-admin.md#servers-of-the-customers)):

1. Deploy DT Analyzer on the new server as on any other.
2. Add it in **Super Admin → Workspace / Customer Servers** of the portal, and write the settings it gives in the `.env` of the new server: `DTA_PORTAL_URL`, `DTA_NODE_CLIENT_ID` and `DTA_NODE_SECRET`. Start it.
3. Its own accounts stop working: its users sign in through the portal.

- **Network:** the node calls the portal, never the other way round, so it only needs to reach the address of the portal. The browsers of its users reach both.
- **Size:** each server is sized for the users of its own projects (see [How many processes](#how-many-processes)). The portal does little for each user: on one process of a laptop, with 50 nodes and 5,000 accounts, 15 sign-ins a second had 95% of their requests under 60 ms (`tools/loadtest/portal_scale.py`).
- **Without a portal again:** remove the three settings, and give its accounts a password.

### Coming from the former names and ports

Up to v0.12.10 the only container was `drivetest-analyzer`, on port `7278`:

- **Stop the former containers before starting the new ones** (`docker compose … down` with the former file): two PostgreSQL containers must never open the same folder.
- **Keep your own values** of `docker/.env` (the folders, the password of PostgreSQL) and take the new lines: `WEB_PROCESSES`, `BACKGROUND_WORKERS` and `COMPOSE_PROFILES`.
- **Port:** `APP_PORT=7278` keeps the former address.

### CPUs without AVX

The official DuckDB packages for x86-64 need AVX2, so on a CPU without AVX, such as the Intel Celeron of many NAS, the `latest` image stops at once with exit code 132 (illegal instruction), writes nothing in its log and restarts in a loop.

On those CPUs set `IMAGE_TAG=latest-noavx`, or `<version>-noavx` for one release. It is the same application, Python and DuckDB version, with DuckDB compiled for x86-64-v2. It is published for AMD64 only. The compiled DuckDB is kept in a GitHub release (`duckdb-noavx-<version>`), so it is compiled once per DuckDB version and every other build reuses it.

## Development

```bash
docker compose --env-file docker/.env -f docker/docker-compose-dev.yml up --build
```

Use development mode for source changes: it builds the image from the project root, mounts `src/` and starts the server with `DRIVETEST_ANALYZER_RELOAD=true`, published on `APP_DEV_PORT`. `docker/run-docker-dev.sh` runs the same command. It is not the recommended production configuration.

## Example environment

```env
APP_NAME=DriveTest Analyzer
APP_PORT=7200
APP_DEV_PORT=7300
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
BACKGROUND_WORKERS=0
COMPOSE_PROFILES=web-${WEB_PROCESSES},background-${BACKGROUND_WORKERS}
```

Deployments created while the application was named Dashboard Analytic keep their mounted config and data folders unchanged. To update one, set `IMAGE_REPOSITORY` to `jaimetur/drivetest-analyzer` (the former `jaimetur/dashboard-analytic` image no longer receives new releases) and, optionally, `APP_NAME` and `CONTAINER_NAME` to the new name, then pull and recreate the container.

## PostgreSQL and Redis

By default the application keeps its databases in SQLite files. For many users at once, PostgreSQL can hold them instead (see [Deployment Configuration](configuration.md#runtime-settings) for each variable):

- **Start them:** uncomment the block at the end of `docker/.env`. `COMPOSE_PROFILES=postgres,…` starts PostgreSQL 17 (`db`) and Redis 7 (`cache`) with the application, reachable only by it; set a long random `POSTGRES_PASSWORD` (also in `DATABASE_URL`), `HOST_POSTGRES_DIR` and `REDIS_URL`.
- **Move the data:** `DTA_CONTROL_IN_POSTGRESQL=1` and `DTA_WORKSPACES_IN_POSTGRESQL=1` move the control state, the workspace registry and every workspace at the next start, once, each checked table by table; a large workspace takes minutes and the startup page says which one is moving. New workspaces are made there.
- **Files left behind:** each moved `.db` file stays as the copy of that moment, beside its `.in-postgresql.json` marker, which must stay.
- **What stays the same:** the CDR rows stay in their Parquet copies (`.cdr-store`); packages, backups, restores, transfers and duplicates keep carrying SQLite files, so they move between installations of either mode; Query Builder runs its queries as SQLite runs them; Database Management and App Logs work as before.
- **Redis:** optional; it only holds what can be worked out again (16 GB, or `REDIS_MEMORY`; the least used first out), shared by every process of the application and kept across restarts and deploys: the notices between the processes, what the pages read of a workspace (the values and lists of Non-Qualified Calls, E2E Analysis, the pages of the CDR previews, the tests of the NQ call maps, the sites of the nodes), the caches of Scoring, Network Insights, PPT Designer and the Bundle Reports in front of their files, the results of the Saved Scorings as served, the figures of the status bar, the times of the requests and the counts of the caches (see `REDIS_URL` in [Deployment Configuration](configuration.md#runtime-settings)). What is kept of a workspace is never given once any process wrote to a table it reads: the pages of Non-Qualified Calls, the CDRs of Scoring and the values of the CDR filters stay kept while only the Saved Scorings, PPT Designer, the reports, the AI Assistant, Query Builder, the favourites of Network Insights or App Events change (a Saved Scoring calculated again no longer makes Non-Qualified Calls read every call again).
- **Web processes and job workers:** with PostgreSQL and Redis, several processes share the work (see [How many processes](#how-many-processes)).
- **Back to SQLite:** set `DTA_CONTROL_IN_POSTGRESQL=0` and `DTA_WORKSPACES_IN_POSTGRESQL=0` and restart: the next start writes each database back into its file, checked table by table, and the application reads the files from then on. Without the settings nothing moves either way.
- **Reset Application:** deletes the schemas of the workspaces, of the registry and of the control state in PostgreSQL too; the next start moves the new databases again.

## Persistence

Persist both roots, and the PostgreSQL data when it is used:

- Config: users, permissions, tickets, application settings and transfer offers, and the Kiro CLI that Super Admin installs for the generated comments of PPT Designer (`tools/kiro-cli`) with the keys of the AI writers (`ai-credentials.json`).
- Data: workspace registry, databases, the Parquet copies of the CDRs (`.cdr-store`), Report Templates, uploads, reports, scheduled backups, the Help presentations and transfer packages.
- PostgreSQL (with `COMPOSE_PROFILES=postgres`): `HOST_POSTGRES_DIR`, which holds the control state, the registry and the workspace databases once moved there.

Do not rely on the writable container layer. Recreating a container must not remove application state.

## Operations

Status:

```bash
docker compose --env-file docker/.env -f docker/docker-compose.yml ps
```

Logs:

```bash
docker compose --env-file docker/.env -f docker/docker-compose.yml logs -f
```

Docker starts the application through the shared Python launcher. Console and access entries therefore include the configured-local `[yyyy-mm-dd HH:MM:SS]` prefix shown in App Logs; `TZ` selects the timezone used by that prefix.

Restart:

```bash
docker compose --env-file docker/.env -f docker/docker-compose.yml restart
```

Inspect the published architectures:

```bash
docker buildx imagetools inspect IMAGE_REPOSITORY:IMAGE_TAG
```

### Server not answering

When the pages load but nothing can be saved (a calculation stays in **Submitting…**, a setting does not save), ask the application what each of its threads is doing **before restarting it**: a restart frees whatever blocks it, and the cause is lost.

```bash
docker exec dta-web-01-control kill -USR1 1
```

- **What it writes:** the time, which thread holds the write lock of each workspace (**Workspace write locks held**), then the stack of every thread by its name, the threads that hold a lock first.
- **Where:** in the logs of the container and in `data/diagnostics/thread-dump-<date>.txt` (the newest 20 are kept).
- **If nothing is written** (the main thread is blocked too): `docker exec dta-web-01-control kill -USR2 1` writes the stacks to the logs, without the thread names and the lock owners.
- **Another web process:** the same with its container (`dta-web-02-worker`…).
- **The service keeps running** as it was; then restart it if it stays blocked.

## Safe upgrade

> [!TIP]
> **Verify an upgrade.** Pull the intended image and recreate the container. Restarting an existing container alone does not install a newly pulled image.

1. Back up the complete host config and data directories (and, with PostgreSQL, its database).
2. Record the currently running image digest.
3. Select the intended image tag.
4. Pull and recreate the service.
5. Verify the image ID/digest actually running.
6. Sign in and check users, permissions and templates.
7. Open an existing workspace and inspect its size/datasets.
8. Generate a small PPT Design or report.

Database migrations run automatically at startup. For example, the PPT Templates kept per NR Mode by earlier versions are merged into one library.

## Build cache and stale-image checks

Build cache should retain unchanged dependency layers but must not hide committed source changes.

If local source behaves differently from the container:

- confirm the change was committed before the workflow ran;
- check the workflow built the expected commit SHA;
- inspect the pulled image digest;
- run `docker compose pull`;
- recreate, rather than only restart, the container;
- verify `IMAGE_TAG` and repository spelling;
- generate new output instead of inspecting files from an older job.

## Server-to-server connectivity

For direct transfers:

- the source browser must reach its own application;
- the source server must reach the destination URL and port;
- the destination must expose the transfer API through its proxy/firewall;
- URL hostnames must resolve inside the source container/network;
- literal private IP destinations bypass inherited Docker/system HTTP proxies and connect directly;
- the destination service must bind to `0.0.0.0` and its host firewall must admit the published TCP port;
- use `host.docker.internal` when the destination is the Docker host itself, and use the destination computer's LAN IP when it is another device;
- use HTTPS unless operating on a trusted private network;
- a destination super-admin must be logged in to approve the offer.

Remember that `localhost` inside a container refers to that container, not the Docker host or another server.

## Backup scope

At minimum, back up:

```text
config/application.db
data/workspaces/workspace-registry.db
data/workspaces/<workspace>/
```

With PostgreSQL, the moved `.db` files are only the copies of the move: back up its database too (a `pg_dump` of the `drivetest` database, or `HOST_POSTGRES_DIR` with the stack stopped).

Admin Import / Export / Transfer provides portable backups, but infrastructure-level backups are still recommended. The backups of Super Admin carry SQLite files in both storage modes.

On-demand and scheduled backups configured in Super Admin are written below the mounted `data/` directory by default, at `data/scheduled-backups`. The directory picker and Restore ZIP list expose only paths visible inside the container and restricted to that `data/` tree. Ensure the data volume has enough free space for the backups kept (those of the days kept and the full ones of the weeks and months kept) and, while a backup is made, for the snapshot of its largest database: a backup without room is not started.

See [Deployment Configuration](configuration.md) for the complete variable reference.

The image includes Chromium and Node.js (chart rendering for exports) and LibreOffice Impress and Writer: Impress renders the PowerPoint slides of the Word versions of the reports and the previews of the PowerPoint ones, and Writer the previews of the Word ones. The image only has the Liberation fonts, so the previews show the text of the fonts it does not have (such as Ericsson Hilda) in Liberation Sans; the documents downloaded keep their fonts. A long PowerPoint is converted by several LibreOffice runs at once, one per processor up to four; set `DRIVETEST_ANALYZER_LIBREOFFICE_WORKERS` to change how many (each run takes a few hundred MB of memory).

### Status bar container metrics

On the production Linux host (Docker with systemd and cgroup v2), install the optional collector from the repository root:

```sh
sudo install -m 0644 tools/dta_host_metrics.py /usr/local/lib/dta_host_metrics.py
sudo install -m 0644 tools/dta-host-metrics.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now dta-host-metrics
```

Restart the service after updating its script. The collector finds the containers by their names (`dta-…`). It reads container counters every three seconds and measures the PostgreSQL and Redis volumes on the data disk every ten minutes. It also counts the containers of each kind, for **Processes** in the panel. It writes aggregate numbers to /data/drivetest-analyzer/config/host-metrics.json. The application needs no Docker socket. Without a sample from the last 20 seconds the panel falls back to local process measurements and database size. Unmeasured usage stays in Other.
