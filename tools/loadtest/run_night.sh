#!/usr/bin/env bash
# Load test of DriveTest Analyzer on a copy of the server in use (phase 7 of the high-concurrency architecture,
# ticket #244). Runs on the AWS server, at night (scheduled by schedule_night.sh):
#
#   1. copies the configuration and the data the pages read (not the backups, the CDR files as uploaded, the reports
#      generated, nor the Bundle Reports kept), and the PostgreSQL database, into /data/drivetest-loadtest;
#   2. starts the copy (compose.yaml: its own PostgreSQL and Redis, 4 CPUs and 24 GB, no schedules, no port);
#   3. prepares it (prepare_copy.py: no emails nor webhooks, the accounts of the simulated users);
#   4. runs the simulated users (loadtest.py, on 1.5 CPUs) and stops them at once when the server in use answers
#      slowly for 90 s (95% of its requests of the last 5 minutes over 1 s, with at least 20 of them, 3 checks in a row);
#   5. writes the report in /data/drivetest-loadtest/results and stops the copy (its folders stay for the next run).
#
#   tools/loadtest/run_night.sh [--users 300] [--ramp 10] [--hold 30] [--skip-copy] [--replicas] [--web 5] [--uncapped]
#
# --replicas: three web processes behind a proxy and two job workers (6 CPUs), as the server in use runs them.
# --web N: N web processes instead of three, up to 16 (with --replicas). --uncapped: no CPU limit for the web processes and
# the workers (what the whole machine gives, to measure how many users a machine of its size serves).
set -euo pipefail

USERS=300
RAMP=10
HOLD=30
SKIP_COPY=0
REPLICAS=0
WEB=3
UNCAPPED=0
while [ $# -gt 0 ]; do
  case "$1" in
    --users) USERS="$2"; shift ;;
    --ramp) RAMP="$2"; shift ;;
    --hold) HOLD="$2"; shift ;;
    --skip-copy) SKIP_COPY=1 ;;
    --replicas) REPLICAS=1 ;;
    --web) WEB="$2"; REPLICAS=1; shift ;;
    --uncapped) UNCAPPED=1 ;;
    *) echo "Unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

COPY_DIR=/data/drivetest-loadtest
SOURCE_DIR=/data/drivetest-analyzer
STACK_DIR=/data/docker/volumes/dockhand_dockhand_data/_data/stacks/Ericsson-Production/drivetest-analyzer
PRODUCTION=dta-web-01-main
PRODUCTION_DB=dta-postgresql-db
STAMP=$(date -u +%Y-%m-%d-%H%M)
LOG="$COPY_DIR/run-$STAMP.log"
mkdir -p "$COPY_DIR"/{config,data,postgres,dump,results,tools}
exec > >(tee -a "$LOG") 2>&1
say() { echo "$(date -u +%H:%M:%S) $*"; }

# The secrets of the copy: made once, kept in its own folder (never those of the server in use).
SECRETS="$COPY_DIR/.secrets"
if [ ! -f "$SECRETS" ]; then
  umask 077
  {
    echo "POSTGRES_PASSWORD=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
    echo "APP_SECRET_KEY=$(head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
    echo "LOADTEST_PASSWORD=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
    echo "LOADTEST_ADMIN_PASSWORD=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
  } > "$SECRETS"
fi
set -a; . "$SECRETS"; set +a
IMAGE=$(docker inspect "$PRODUCTION" --format '{{.Config.Image}}')
export IMAGE COPY_DIR TZ=UTC
COMPOSE=(docker compose -p drivetest-loadtest -f "$COPY_DIR/tools/compose.yaml")

free_gb=$(df -BG --output=avail /data | tail -1 | tr -dc '0-9')
if [ "$free_gb" -lt 60 ]; then say "Not started: only ${free_gb} GB free on /data."; exit 3; fi
say "Load test of $USERS users ($RAMP min to start them, $HOLD min more), image $IMAGE"
[ "$REPLICAS" = 1 ] && say "$WEB web processes and two job workers$([ "$UNCAPPED" = 1 ] && echo ', no CPU limit')"

if [ "$SKIP_COPY" = 0 ]; then
  say 'Copying the configuration and the data the pages read'
  nice -n 15 ionice -c3 rsync -a --delete "$SOURCE_DIR/config/" "$COPY_DIR/config/"
  nice -n 15 ionice -c3 rsync -a --delete \
    --exclude '/scheduled-backups/' --exclude '/radiologs-rca/' --exclude '/transfer-packages/' \
    --exclude '/workspaces/*/input/' --exclude '/workspaces/*/output/' --exclude '/workspaces/*/.upload-sessions/' \
    --exclude '/workspaces/*/.cache/bundle-reports/' --exclude '/workspaces/*/.locks/' \
    "$SOURCE_DIR/data/" "$COPY_DIR/data/"
  say 'Copying the PostgreSQL database'
  "${COMPOSE[@]}" down --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$COPY_DIR/postgres" && mkdir -p "$COPY_DIR/postgres"
  docker exec "$PRODUCTION_DB" sh -c 'nice -n 15 pg_dump -U drivetest -d drivetest -Fc' > "$COPY_DIR/dump/drivetest.dump"
  "${COMPOSE[@]}" up -d db cache
  until docker exec drivetest-loadtest-db pg_isready -U drivetest -d drivetest >/dev/null 2>&1; do sleep 3; done
  docker exec drivetest-loadtest-db pg_restore -U drivetest -d drivetest --no-owner -j 2 /dump/drivetest.dump || say 'pg_restore reported warnings'
  rm -f "$COPY_DIR/dump/drivetest.dump"
fi

TARGET=http://app:7200
if [ "$REPLICAS" = 1 ]; then
  # Three web processes behind a proxy and two job workers, as the server in use: 6 CPUs in all.
  export APP_CPUS=1.5 REPLICA_CPUS=1.5 TASK_QUEUE=1 WEB_UPSTREAMS='app:7200 app-2:7200 app-3:7200'
  COMPOSE+=(--profile replicas)
  for n in $(seq 4 "$WEB"); do
    COMPOSE+=(--profile "web$n")
    WEB_UPSTREAMS="$WEB_UPSTREAMS app-$n:7200"
  done
  if [ "$UNCAPPED" = 1 ]; then
    APP_CPUS=$(nproc); REPLICA_CPUS=$(nproc)
    export DB_CPUS=$(nproc) SHARED_CPUS=2
  fi
  # (With many web processes each keeps fewer connections, so that together they fit in PostgreSQL.)
  if [ "$WEB" -gt 5 ]; then export DB_CONNECTIONS=400 POOL_MAX=20; fi
  TARGET=http://lb:8080
fi
say 'Starting the copy'
"${COMPOSE[@]}" up -d app
until [ "$(docker inspect -f '{{.State.Health.Status}}' drivetest-loadtest 2>/dev/null)" = healthy ]; do sleep 10; done
say 'Preparing the copy'
docker exec -w /app drivetest-loadtest python /loadtest/prepare_copy.py --users "$USERS" --password "$LOADTEST_PASSWORD" \
  --admin-user ltadmin --admin-password "$LOADTEST_ADMIN_PASSWORD"
if [ "$REPLICAS" = 1 ]; then
  WEB_SERVICES=(app-2 app-3)
  for n in $(seq 4 "$WEB"); do WEB_SERVICES+=("app-$n"); done
  "${COMPOSE[@]}" up -d "${WEB_SERVICES[@]}" worker worker-interactive lb
  until [ "$(docker inspect -f '{{.State.Health.Status}}' "drivetest-loadtest-${WEB_SERVICES[-1]}-1" 2>/dev/null)" = healthy ]; do sleep 10; done
  sleep 10
fi

ABORT="$COPY_DIR/results/abort-$STAMP"
rm -f "$ABORT"
watch_server() {
  # (Three checks in a row, 90 s: a server in use that just restarted answers slowly for a moment on its own.)
  slow=0
  while true; do
    figures=$(docker exec "$PRODUCTION" python -c "from src.modules.core import request_metrics as m; s = m.summary(5); print(s['count'], s['p95_ms'] or 0)" 2>/dev/null || echo '0 0')
    count=${figures% *}; p95=${figures#* }
    if [ "${count:-0}" -ge 20 ] && [ "${p95%.*}" -gt 1000 ]; then
      slow=$((slow + 1))
    else
      slow=0
    fi
    if [ "$slow" -ge 3 ]; then
      say "The server in use answers slowly (95% under ${p95} ms, ${count} requests, for 90 s): stopping the load test"
      touch "$ABORT"; return
    fi
    sleep 30
  done
}
watch_server & WATCHER=$!
say 'Running the simulated users'
"${COMPOSE[@]}" --profile generator run --rm generator --base-url "$TARGET" --users "$USERS" --ramp "$RAMP" \
  --hold "$HOLD" --password "$LOADTEST_PASSWORD" --admin-user ltadmin --admin-password "$LOADTEST_ADMIN_PASSWORD" \
  --abort-file "/results/abort-$STAMP" --report "/results/$STAMP.md" || say 'The generator ended with an error'
kill "$WATCHER" 2>/dev/null || true
say 'Stopping the copy'
"${COMPOSE[@]}" down --remove-orphans
say "Report: $COPY_DIR/results/$STAMP.md"
