#!/usr/bin/env bash
# One-shot, idempotent Crop Pulse server setup + release for an Ubuntu EC2 host.
# Run as the normal login user (ubuntu), NOT as root:
#   curl -fsSL https://raw.githubusercontent.com/Ali5akuma/FYP_V2/main/scripts/server_bootstrap.sh -o /tmp/cp.sh
#   HOST=51-20-124-148.sslip.io EMAIL=you@example.com bash /tmp/cp.sh
# HOST must resolve to this server. EMAIL is optional (Let's Encrypt expiry notices).
# Safe to re-run: keeps .env, the croppulse_data volume and existing certificates.
set -euo pipefail

HOST=${HOST:?Set HOST=<dns name pointing to this server>}
EMAIL=${EMAIL:-}
REPO=${REPO:-https://github.com/Ali5akuma/FYP_V2.git}
BRANCH=${BRANCH:-main}
APP_DIR=${APP_DIR:-$HOME/croppulse}

log() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

[[ $(id -u) -ne 0 ]] || die "run as the ubuntu user, not root"
[[ $HOST =~ ^[A-Za-z0-9.-]+$ ]] || die "invalid HOST"

# Re-enter with the docker group active if the user was just added to it.
if [[ ${CP_IN_SG:-} != 1 ]] && getent group docker >/dev/null && id -nG "$USER" | grep -qw docker && ! id -nG | grep -qw docker; then
  exec sg docker -c "CP_IN_SG=1 HOST='$HOST' EMAIL='$EMAIL' REPO='$REPO' BRANCH='$BRANCH' APP_DIR='$APP_DIR' bash '$0'"
fi

log "Preflight"
. /etc/os-release; echo "OS: $PRETTY_NAME"
free -h; df -h /
sudo ss -ltnp | grep -E ':(80|443|18080|8000) ' || true
if sudo ss -ltnp | grep -E ':18080 ' | grep -vq docker; then die "port 18080 is used by a non-docker process"; fi
for p in 80 443; do
  if sudo ss -ltnp | grep -E ":$p " | grep -vq nginx; then die "port $p is used by something other than nginx"; fi
done
avail_kb=$(df --output=avail / | tail -1)
(( avail_kb > 4*1024*1024 )) || die "less than 4 GB free on / (need room for the image build)"
resolved=$(getent ahostsv4 "$HOST" | awk 'NR==1{print $1}' || true)
public_ip=$(curl -fsS -m 5 https://checkip.amazonaws.com || true)
echo "HOST $HOST -> ${resolved:-unresolved}; server public IP ${public_ip:-unknown}"
[[ -n $resolved ]] || die "HOST does not resolve"
[[ -z $public_ip || $resolved == "$public_ip" ]] || die "HOST resolves to $resolved, not this server ($public_ip)"

log "Swap"
if [[ -z $(swapon --show --noheadings) ]]; then
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi
free -h

log "Packages"
export DEBIAN_FRONTEND=noninteractive
sudo apt-get update -y
if ! command -v docker >/dev/null; then sudo apt-get install -y docker.io; fi
if ! docker compose version >/dev/null 2>&1 && ! sudo docker compose version >/dev/null 2>&1; then
  sudo apt-get install -y docker-compose-v2 || die "install the Docker Compose v2 plugin (see docs.docker.com/engine/install/ubuntu)"
fi
sudo apt-get install -y nginx certbot git curl
sudo systemctl enable --now docker nginx
if ! id -nG "$USER" | grep -qw docker; then
  sudo usermod -aG docker "$USER"
  exec sg docker -c "CP_IN_SG=1 HOST='$HOST' EMAIL='$EMAIL' REPO='$REPO' BRANCH='$BRANCH' APP_DIR='$APP_DIR' bash '$0'"
fi
docker compose version
up_help=$(docker compose up --help 2>&1 || true)
[[ $up_help == *--wait-timeout* ]] || die "Docker Compose is too old (needs --wait-timeout)"

log "Code"
if [[ -d $APP_DIR/.git ]]; then
  git -C "$APP_DIR" fetch --quiet origin "$BRANCH"
  git -C "$APP_DIR" checkout --quiet "$BRANCH"
  git -C "$APP_DIR" merge --ff-only --quiet "origin/$BRANCH"
else
  [[ ! -e $APP_DIR ]] || die "$APP_DIR exists but is not a git checkout; move it away first"
  git clone --quiet --branch "$BRANCH" "$REPO" "$APP_DIR"
fi
cd "$APP_DIR"
git log -1 --oneline

log "Secrets"
if [[ ! -s .env ]] || ! grep -q '^SECRET_KEY=.\{32,\}' .env; then
  (umask 077; python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_hex(48))" > .env)
fi
chmod 600 .env
echo ".env present ($(wc -c < .env) bytes, not shown)"

log "Test, build, smoke test"
TAG="$(git rev-parse HEAD)-$(date +%Y%m%d%H%M)"
docker build --target test -t croppulse-test .
docker run --rm --network none croppulse-test
docker build -t "croppulse:$TAG" .
docker rm -f crop-smoke-web >/dev/null 2>&1 || true
docker volume rm crop-smoke-data >/dev/null 2>&1 || true
RUN_ID=crop-smoke RELEASE="$TAG" bash scripts/smoke.sh
docker rm -f crop-smoke-web >/dev/null 2>&1 || true
docker volume rm crop-smoke-data >/dev/null
docker image rm croppulse-test >/dev/null

log "Deploy $TAG"
bash scripts/deploy.sh "$TAG"
curl -fsS http://127.0.0.1:18080/ready; echo
docker builder prune -f >/dev/null

log "Nginx + Let's Encrypt for $HOST"
sudo mkdir -p /var/www/html/.well-known/acme-challenge
if ! sudo test -s "/etc/letsencrypt/live/$HOST/fullchain.pem"; then
  # Temporary HTTP-only block so the ACME challenge works even if another site is default_server.
  sudo tee /etc/nginx/conf.d/croppulse.conf >/dev/null <<EOF
server {
    listen 80;
    server_name $HOST;
    location /.well-known/acme-challenge/ { root /var/www/html; }
    location / { return 503; }
}
EOF
  sudo nginx -t && sudo systemctl reload nginx
  if [[ -n $EMAIL ]]; then reg=(-m "$EMAIL"); else reg=(--register-unsafely-without-email); fi
  sudo certbot certonly --webroot -w /var/www/html -d "$HOST" --non-interactive --agree-tos "${reg[@]}" \
    --deploy-hook "systemctl reload nginx"
fi
sed "s/HOSTNAME/$HOST/g" nginx/nginx.conf | sudo tee /etc/nginx/conf.d/croppulse.conf >/dev/null
sudo nginx -t
sudo systemctl reload nginx
sudo certbot renew --dry-run --cert-name "$HOST" >/dev/null && echo "certificate renewal dry-run OK"

log "Verify"
sleep 2
curl -sI "http://$HOST/" | head -n 1 || true
curl -fsS "https://$HOST/health"; echo
curl -fsS "https://$HOST/ready"; echo
curl -sI https://planetarycomputer.microsoft.com/api/stac/v1 | head -n 1 || true
sudo ss -ltnp | grep -E ':(80|443|18080|8000) ' || true
docker ps --format '{{.Names}}  {{.Status}}  {{.Ports}}'
echo
echo "DEPLOYED_TAG=$TAG"
echo "PUBLIC_URL=https://$HOST/"
echo "BOOTSTRAP_OK"
