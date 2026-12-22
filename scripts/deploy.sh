#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec 9>.release.lock
flock -n 9
export RELEASE=${1:?tag required}
[[ $RELEASE =~ ^[a-f0-9]{7,64}(-[0-9]+)?$ ]]
docker image inspect "croppulse:$RELEASE" >/dev/null
dc=(docker compose -f compose.prod.yaml)
old=$(cat .current 2>/dev/null || true)
if [[ -n $old ]]; then
  RELEASE="$old" bash scripts/backup.sh
fi
if "${dc[@]}" up -d --wait --wait-timeout 120 && curl -fsS http://127.0.0.1:18080/ready; then
  if [[ -n $old && $old != "$RELEASE" ]]; then echo "$old" > .previous; fi
  echo "$RELEASE" > .current
else
  if [[ -n $old ]]; then RELEASE="$old" "${dc[@]}" up -d --wait; fi
  exit 1
fi
