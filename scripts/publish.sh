#!/usr/bin/env bash
set -euo pipefail
: "${DEPLOY_HOST:?user@hostname}" "${PUBLIC_HOST:?DNS name}" "${RELEASE:?}"
[[ $RELEASE =~ ^[a-f0-9]{7,64}-[0-9]+$ ]]
remote=(ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$DEPLOY_HOST")
docker save "croppulse:$RELEASE" | gzip | "${remote[@]}" 'docker load'
tar czf - compose.prod.yaml scripts | "${remote[@]}" 'mkdir -p ~/croppulse && cd ~/croppulse && tar xzf -'
"${remote[@]}" "cd ~/croppulse && bash scripts/deploy.sh $RELEASE"
if ! curl --retry 3 --max-time 15 -fsS "https://$PUBLIC_HOST/ready" | grep -q '"ready"'; then
  "${remote[@]}" "cd ~/croppulse && test -s .previous && test \"\$(cat .current)\" = '$RELEASE' && bash scripts/rollback.sh"
  exit 1
fi
curl -fsS "https://$PUBLIC_HOST/health"
