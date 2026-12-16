#!/usr/bin/env bash
# Deploy the latest image on the AWS server once the application runs nothing a restart would lose, so a restart never
# cuts a day of the RadioLogs RCA pipeline, a backup, a transfer, a dataset being processed or a report.
#
#   tools/deploy_when_idle.sh            pull the image, wait (30 minutes at most) until nothing runs, then restart
#   tools/deploy_when_idle.sh --wait 60  wait 60 minutes at most
#   tools/deploy_when_idle.sh --force    restart at once, whatever runs
#
# What runs is asked to the application itself (/api/deploy-readiness, answered only from inside the container). Only
# what a restart would lose is waited for (RadioLogs RCA days, backups, transfers, datasets being processed, reports): the
# Scoring calculations, fields and indexes are taken up again after it. While it waits the RadioLogs RCA starts no new day.
set -euo pipefail

HOST=${DEPLOY_HOST:-ndo}
STACK=/data/docker/volumes/dockhand_dockhand_data/_data/stacks/Ericsson-Production/drivetest-analyzer
CONTAINER=dta-web-01-control
REPO=$(cd "$(dirname "$0")/.." && pwd)
WAIT_MINUTES=30
FORCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --force) FORCE=1 ;;
    --wait) WAIT_MINUTES="$2"; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

remote() { ssh -o ConnectTimeout=20 "$HOST" "$@"; }

# (Asked with drain_minutes: meanwhile the RadioLogs RCA starts no new day, so the one running ends.)
readiness() {
  remote "sudo -n docker exec $CONTAINER python -c \"
import json, urllib.request
try:
    asked = urllib.request.Request('http://127.0.0.1:7200/api/deploy-readiness?drain_minutes=$WAIT_MINUTES', data=b'', method='POST')
    print(json.dumps(json.load(urllib.request.urlopen(asked, timeout=30))))
except Exception as exc:
    print(json.dumps({'idle': True, 'busy': [], 'error': str(exc)}))
\""
}

# The files of the repository (docker/docker-compose.yml, docker/aws) are the reference of those of the server.
remote "sudo -n cat $STACK/compose.yaml" | diff -q - "$REPO/docker/docker-compose.yml" >/dev/null \
  || echo "Note: the compose.yaml of the server is not docker/docker-compose.yml."
remote "sudo -n cat $STACK/.env" | sed -E 's/^(POSTGRES_PASSWORD=).*/\1<POSTGRES_PASSWORD>/; s#(://drivetest:)[^@]*@#\1<POSTGRES_PASSWORD>@#' \
  | diff -q - "$REPO/docker/aws/drivetest-analyzer/.env" >/dev/null \
  || echo "Note: the .env of the server is not docker/aws/drivetest-analyzer/.env (apart from its passwords)."

echo "Pulling the image (the running application is not touched)…"
remote "cd $STACK && sudo -n docker compose -p drivetest-analyzer pull -q"

if [ "$FORCE" -eq 0 ]; then
  deadline=$(( $(date +%s) + WAIT_MINUTES * 60 ))
  while true; do
    state=$(readiness)
    if python3 -c "import json,sys; sys.exit(0 if json.loads(sys.argv[1]).get('idle') else 1)" "$state"; then
      echo "Nothing running: restarting now."
      break
    fi
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo "Still busy after $WAIT_MINUTES minutes; not restarting (use --force to restart anyway):"
      python3 -c "import json,sys; [print('  -', line) for line in json.loads(sys.argv[1]).get('busy', [])]" "$state"
      exit 3
    fi
    echo "Waiting for the background work to end:"
    python3 -c "import json,sys; [print('  -', line) for line in json.loads(sys.argv[1]).get('busy', [])]" "$state"
    sleep 30
  done
fi

remote "cd $STACK && sudo -n docker compose -p drivetest-analyzer up -d --remove-orphans"
for _ in $(seq 1 30); do
  status=$(remote "sudo -n docker inspect -f '{{.State.Health.Status}}' $CONTAINER" 2>/dev/null || true)
  [ "$status" = healthy ] && break
  sleep 10
done
echo "Container $CONTAINER: ${status:-unknown}"
[ "$status" = healthy ]
