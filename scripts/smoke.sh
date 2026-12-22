#!/usr/bin/env bash
set -euo pipefail
: "${RUN_ID:?}" "${RELEASE:?}"
docker volume create "$RUN_ID-data"
for pass in 1 2; do
  docker run -d --name "$RUN_ID-web" --network none -v "$RUN_ID-data:/srv/data" "croppulse:$RELEASE"
  for attempt in {1..45}; do
    if docker exec "$RUN_ID-web" python -c "import urllib.request as u; u.urlopen('http://localhost:8000/ready')" 2>/dev/null; then break; fi
    sleep 2
  done
  docker exec "$RUN_ID-web" python -c "import urllib.request as u; print(u.urlopen('http://localhost:8000/health').read()); u.urlopen('http://localhost:8000/ready')"
  if [[ $pass == 1 ]]; then
    docker exec "$RUN_ID-web" touch data/rasters/probe
    docker exec "$RUN_ID-web" python -c "import sqlite3; c=sqlite3.connect('data/croppulse.db'); c.execute('create table proof(id int)'); c.commit()"
  else
    docker exec "$RUN_ID-web" test -f data/rasters/probe
    docker exec "$RUN_ID-web" python -c "import sqlite3; sqlite3.connect('data/croppulse.db').execute('select * from proof')"
  fi
  docker rm -f "$RUN_ID-web"
done
