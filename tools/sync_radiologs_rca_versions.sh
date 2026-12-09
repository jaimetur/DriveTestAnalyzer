#!/usr/bin/env bash
# Bring into the repository the versions of the RCA logic of RadioLogs RCA published or imported on a server (RCA Logic
# page), so every deployment and new server has them. The server never writes to GitHub: this runs on a development
# machine with access to the server, and the versions it adds are committed as any other change.
#
#   tools/sync_radiologs_rca_versions.sh            the versions of the AWS server not in the repository yet
#   tools/sync_radiologs_rca_versions.sh --dry-run  only list them
#
# Each version goes to src/modules/radiologs_rca/radiologs_rca/<version>/ (its files as published, the folder of a
# version already there is never touched). Then: git add src/modules/radiologs_rca/radiologs_rca && git commit.
set -euo pipefail

HOST=${DEPLOY_HOST:-ndo}
CONTAINER=drivetest-analyzer
REMOTE=/app/data/radiologs-rca/logic/versions
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TARGET="$ROOT/src/modules/radiologs_rca/radiologs_rca"
DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1

remote() { ssh -o ConnectTimeout=20 "$HOST" "$@"; }

versions=$(remote "sudo -n docker exec $CONTAINER sh -c 'ls $REMOTE 2>/dev/null'" | grep -E '^V[0-9]+(\.[0-9]+)+$' || true)
added=0
for version in $versions; do
  if [ -d "$TARGET/$version" ]; then
    echo "$version: already in the repository"
    continue
  fi
  echo "$version: on the server only"
  [ "$DRY" = 1 ] && continue
  tmp=$(mktemp -d)
  remote "sudo -n docker exec $CONTAINER tar -C $REMOTE/$version/files -cf - ." | tar -C "$tmp" -xf -
  remote "sudo -n docker exec $CONTAINER cat $REMOTE/$version/manifest.json" > "$tmp/.manifest.json" || true
  rm -rf "$tmp/__pycache__"
  if [ ! -f "$tmp/radiologs_rca_cdr_pipeline.py" ]; then
    echo "  skipped: no radiologs_rca_cdr_pipeline.py" >&2
    rm -rf "$tmp"
    continue
  fi
  python3 - "$tmp/.manifest.json" <<'PY' || true
import json, sys
try:
    info = json.load(open(sys.argv[1]))
    print(f"  {info.get('author', '?')} · {info.get('published_at', '?')} · made from {info.get('base', '?')}: {info.get('note', '')}")
except Exception:
    pass
PY
  rm -f "$tmp/.manifest.json"
  mv "$tmp" "$TARGET/$version"
  chmod -R u+rwX,go+rX "$TARGET/$version"
  added=$((added + 1))
done
if [ "$added" -gt 0 ]; then
  echo "$added version(s) added: git add src/modules/radiologs_rca/radiologs_rca && git commit"
fi
