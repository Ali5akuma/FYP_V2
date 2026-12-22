#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export RELEASE=${RELEASE:-$(cat .current)}
mkdir -p backups
dc=(docker compose -f compose.prod.yaml)
"${dc[@]}" stop app
trap '"${dc[@]}" start app' EXIT
file=backups/data-$(date +%s).tar.gz
docker run --rm -v croppulse_data:/data:ro "croppulse:$RELEASE" tar czf - -C /data . > "$file"
tar tzf "$file" >/dev/null
