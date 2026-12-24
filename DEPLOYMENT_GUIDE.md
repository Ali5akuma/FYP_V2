# Crop Pulse — Cloud Deployment Guide (AWS EC2 + Docker + Nginx + HTTPS)

This guide covers everything needed to run Crop Pulse on an Ubuntu Linux server with a public HTTPS URL, Jenkins CI/CD, persistent storage, backups and rollback.

---

## 0. Current deployment status (read this first)

**The application is NOT deployed yet. No public URL has been verified.**

What *is* done and verified locally:

- Hardened application code (no hardcoded signing key, secure cookies in production, internal error details are not returned to users or written to logs, one analysis at a time).
- Automated tests: 13 tests pass, 83% line coverage.
- All deployment files: `Dockerfile`, `compose.yaml`, `compose.prod.yaml`, `nginx/nginx.conf`, `.env.production.example`, `scripts/{deploy,publish,smoke,backup,rollback}.sh`, `Jenkinsfile`, this guide and `DEVOPS_GUIDE.md`.
- The five shell scripts pass `bash -n` syntax checks.
- A local Git repository with one commit containing the prepared project.

What is still missing before the live deployment can happen:

1. **SSH key for the existing EC2 instance.** The private key (`devops.pem`) is not on this PC (there is no `~/.ssh` folder and no `*.pem`/`*.ppk` file anywhere under the user profile). It is needed for `ssh`/`scp` and for the Jenkins `crop-ec2` credential.
2. **Your explicit approval** to install Crop Pulse on the existing instance named **"Dev ops"** and to add an inbound security-group rule for **TCP 443**.
3. **A DNS hostname** for trusted HTTPS (for example `crop.yourdomain.com`). Let's Encrypt cannot issue a certificate for a bare IP address.
4. **A GitHub remote and a Jenkins agent.** Neither is configured on this PC (no Jenkins, no Docker, no WSL, no AWS CLI are installed here). Push the repository to your own GitHub repository using your own credentials.

No AWS resource has been created, changed or billed by this work.

### What the earlier console inspection recorded (re-verify before deploying)

- Region: **Europe (Stockholm) – `eu-north-1`**, one running instance named **"Dev ops"**, type **t3.micro**, Ubuntu x86-64, all three EC2 status checks passing.
- Security group inbound rules: SSH **22** and HTTP **80** open to `0.0.0.0/0` (and `::/0`); HTTPS **443 was closed**.
- Do not open SSH, port 18080, port 8000 or Jenkins to the public internet.
- The instance may be running other coursework services. Inspect `docker ps`, `ss -ltnp` and `sudo nginx -T` before changing anything.

---

## 1. Architecture

```
Developer
   |  git push
GitHub (private repo)
   |
Jenkins agent (separate machine, label: docker-linux)
   |  Pytest -> Docker build (immutable tag) -> container smoke test
   |  -> manual approval -> docker save | ssh | docker load
EC2 Ubuntu server  (~/croppulse)
   |  scripts/deploy.sh -> Docker Compose (compose.prod.yaml)
   |      app container: 127.0.0.1:18080 -> uvicorn :8000 (1 worker)
   |      named volume croppulse_data -> /srv/data (SQLite + GeoTIFFs)
   |  Nginx :80 (ACME + redirect) / :443 (TLS) -> 127.0.0.1:18080
   |  Certbot/Let's Encrypt certificate + automatic renewal
Public URL: https://<your-domain>/
   |  app outbound HTTPS -> Microsoft Planetary Computer STAC API
```

- Only ports **22 (restricted if possible), 80 and 443** are reachable from outside.
- The app port **8000 is never published directly**; the container is reachable on the host only at `127.0.0.1:18080` for Nginx.
- **One container, one uvicorn worker, SQLite.** The in-process analysis lock only works with a single process, so do not add workers or replicas while using SQLite.

---

## 2. Recommended hosting options

| Platform | Difficulty | Suitability for Crop Pulse |
|---|---|---|
| **AWS EC2 (existing t3.micro, Stockholm)** | Medium | **Recommended** — already provisioned, good DevOps demonstration. Add swap; upgrade to t3.small if memory errors occur. |
| DigitalOcean / Hetzner / Linode VPS | Medium | Good equivalent if EC2 is unavailable; Docker Compose + Nginx works unchanged. |
| Render / Railway | Easy | Possible with Docker, but needs a paid instance with a persistent disk and a long request timeout; single-instance constraint still applies. |
| Azure VM | Medium | Similar to EC2; fine for a university project. |
| Vercel / serverless platforms | Easy | **Not suitable** — long-running geospatial processing, local raster files and SQLite do not fit. |

---

## 3. Resource requirements

Crop Pulse is a small FastAPI process, but the geospatial libraries (rasterio, GDAL, geopandas, pandas, numpy) have a noticeable memory footprint at startup, and each analysis holds the farm's four raster bands in memory.

| Resource | Minimum (demo on existing t3.micro) | Recommended | Comfortable |
|---|---|---|---|
| Instance | t3.micro: 2 burstable vCPU, **1 GiB RAM** | t3.small: 2 vCPU, **2 GiB RAM** | **t3.medium**: 2 vCPU, 4 GiB RAM |
| Swap | **2 GB swap file required** | 2 GB | 2 GB |
| Disk | 20 GB gp3 | 20–30 GB gp3 | 30 GB gp3 |
| CPU notes | Burstable; satellite processing may exhaust CPU credits during long demos | No credit pressure for single analyses | Best for repeated analyses |

Why 1 GiB is tight: Python + geospatial imports use several hundred MB before any request, an analysis loads four bands plus NDVI/NDWI arrays, and the OS + Docker daemon need headroom. A farm up to 1,000 ha at 10 m resolution is only about 100,000 pixels per band, so pixel arrays are small; the risk is OOM during imports/processing when other services share the instance.

- **Do not run Jenkins on the t3.micro alongside the app.** Jenkins plus Docker builds need far more than 1 GiB. Use a separate agent (another VM, a university lab PC, or your own PC with Docker) so the server keeps its memory for Crop Pulse.
- Persistent growth: every analysis keeps downloaded band GeoTIFFs and NDVI/NDWI rasters under `/srv/data/rasters/<farm_id>/`. Monitor disk with `df -h` and `sudo du -sh /var/lib/docker/volumes/croppulse_data/_data`.
- Measure real usage after deployment: `free -h`, `docker stats --no-stream`, and the log line written for every request.

---

## 4. Estimated hosting costs (USD)

Approximate **on-demand Linux** list prices, 730 hours/month, **eu-north-1 (Stockholm)**. Prices change and vary by region, account plan and discounts. Always confirm the exact figure in **AWS Billing and Cost Management** and the AWS Pricing Calculator before creating or resizing resources.

| Item | Approximate unit price | Approximate monthly |
|---|---|---|
| t3.micro (existing instance) | $0.010–0.012 / hour | $7.60–8.80 |
| t3.small (recommended upgrade) | $0.021–0.023 / hour | $15.30–16.80 |
| t3.medium (comfortable) | $0.042–0.046 / hour | $30.70–33.60 |
| EBS gp3 storage | ~$0.08 / GB-month | 20 GB ≈ $1.60; 30 GB ≈ $2.40 |
| Public IPv4 address | $0.005 / hour | ≈ $3.65 |
| Elastic IP | no additional charge while attached to a running instance | $0 (verify) |
| Snapshots / S3 backups | pay per GB-month | usually < $1 for demo data |

| Scenario | Approximate total per month |
|---|---|
| Existing t3.micro + 20 GB gp3 + public IPv4 | **≈ $12–14** |
| t3.small + 20 GB gp3 + public IPv4 | **≈ $20–23** |
| t3.medium + 30 GB gp3 + public IPv4 | **≈ $36–41** |

- New AWS accounts may still be inside the 12-month Free Tier (e.g. 750 h/month of t3.micro); check **Billing → Free Tier** in your account. Do not assume it applies to this account.
- Data transfer out is small for a demo (pages are a few hundred KB; satellite imagery is downloaded *into* AWS).
- Let's Encrypt certificates, DuckDNS, Nginx, Docker and Jenkins are free.
- **Do not resize the instance, allocate Elastic IPs or create paid resources without explicit authorization.**

---

## 5. Prerequisites and information you must provide

- [ ] Path to the EC2 private key file (`devops.pem`) on the machine you will deploy from, or another authorized way to run commands on the instance (AWS Systems Manager Session Manager / EC2 Instance Connect).
- [ ] Your confirmation that the **"Dev ops"** instance is available for Crop Pulse and that **inbound TCP 443** may be added to its security group.
- [ ] A DNS name pointing to the instance (or permission to use a free subdomain such as DuckDNS, which requires your account).
- [ ] A GitHub repository (private recommended) and permission to push this project to it.
- [ ] A Jenkins agent with Docker (separate from the app server), or you accept deploying manually with the same scripts until Jenkins is available.

---

## 6. Ubuntu server setup

Connect from your machine (PowerShell, Git Bash, macOS or Linux):

```bash
ssh -i /path/to/devops.pem ubuntu@<public-ip>
```

First inspection (change nothing yet):

```bash
lsb_release -a
free -h && df -h
ss -ltnp
sudo docker ps 2>/dev/null || echo "docker not installed"
sudo docker compose version 2>/dev/null || echo "compose plugin missing"
sudo nginx -T 2>/dev/null | head -50 || echo "nginx not installed"
```

Update packages and time:

```bash
sudo apt-get update && sudo apt-get upgrade -y
sudo timedatectl set-timezone UTC
```

Add swap if the instance has 2 GiB RAM or less (skip if `swapon --show` already lists swap):

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

Security group (AWS Console → EC2 → Security Groups → inbound rules), after approval:

- TCP 443 from `0.0.0.0/0` (and `::/0` if IPv6 is used) — required for HTTPS.
- TCP 80 from `0.0.0.0/0` — required for redirect and certificate renewal.
- TCP 22 — ideally restrict to your own IP; **do not lock yourself out** while working, and do not change it without confirming your current IP.
- Do **not** add 8000, 18080, 5000 or Jenkins ports.
- Outbound: default "allow all" is sufficient for Microsoft Planetary Computer requests and OS updates.

Optional host firewall (only if you already use UFW):

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

---

## 7. Install Docker, Docker Compose, Nginx and Certbot

Check what is already installed first (`docker --version`, `nginx -v`). If missing:

```bash
sudo apt-get install -y docker.io docker-compose-v2 nginx certbot
sudo systemctl enable --now docker nginx
docker --version
docker compose version
nginx -v
```

- The Ubuntu `docker.io` package plus `docker-compose-v2` is enough; no Docker Desktop is needed on a server.
- If `docker-compose-v2` is not found on your Ubuntu release, install Docker from Docker's official apt repository (docs.docker.com) and the `docker-compose-plugin` package.
- Let the non-root login user control Docker (log out and back in afterwards):

```bash
sudo usermod -aG docker "$USER"
```

- `.sh` files must keep LF line endings. The repository's `.gitattributes` enforces this; if you copy files by hand from Windows, verify with `file scripts/deploy.sh` (should not say "CRLF").

---

## 8. Configure the application on the server

Target directory: `~/croppulse`.

### 8.1 Environment file (secrets stay on the server)

```bash
mkdir -p ~/croppulse && cd ~/croppulse
umask 077
python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_hex(48))" > .env
chmod 600 .env
cat .env      # shows only SECRET_KEY=...
```

- `SECRET_KEY` is mandatory in production; the app refuses to start with an empty or short key (the compose file uses `${SECRET_KEY:?...}`).
- `COOKIE_SECURE` is forced to `true` in `compose.prod.yaml`, so the session cookie is only sent over HTTPS.
- `DATABASE_URL` and `RASTER_DIR` are fixed to `/srv/data/croppulse.db` and `/srv/data/rasters` inside the named volume, regardless of the container working directory.
- Never commit `.env`; `.gitignore` and `.dockerignore` already exclude it, `.env.*`, `*.pem`, `*.key` and `*.db`.
- Copy `.env.production.example` as a template only; it contains no secret.

### 8.2 Build and transfer an immutable image

Build the image on a machine with Docker (Jenkins agent or your PC), tag it with the Git commit plus a numeric build suffix, and transfer it. The tag must match `^[a-f0-9]{7,64}(-[0-9]+)?$`.

```bash
# on the build machine, from the repository root
TAG="$(git rev-parse HEAD)-1"
docker build -t "croppulse:$TAG" .
docker save "croppulse:$TAG" | gzip | ssh -i /path/devops.pem ubuntu@<public-ip> 'docker load'
scp -i /path/devops.pem compose.prod.yaml ubuntu@<public-ip>:~/croppulse/
scp -i /path/devops.pem -r scripts ubuntu@<public-ip>:~/croppulse/
```

Building on the t3.micro itself is possible but slow and memory-hungry; prefer building elsewhere.

### 8.3 Deploy with the release script

```bash
ssh -i /path/devops.pem ubuntu@<public-ip>
cd ~/croppulse
bash scripts/deploy.sh "$TAG"      # same TAG as above
```

What `scripts/deploy.sh` does:

1. Validates the tag and confirms the image exists locally.
2. Takes a lock (`.release.lock`) so two deployments cannot overlap.
3. If a previous release exists (`.current`), runs `scripts/backup.sh` with the old image tag (briefly stops the app, archives the volume, starts the app again).
4. Starts `compose.prod.yaml` with `RELEASE=<tag>` and waits for the Docker health check (`/ready`) for up to 120 seconds, then curls `http://127.0.0.1:18080/ready`.
5. On success writes `.previous` (old tag) and `.current` (new tag).
6. On failure restarts the previous image and exits non-zero.

```bash
export RELEASE="$(cat .current)"   # needed for any manual compose command
docker compose -f compose.prod.yaml ps
curl -fsS http://127.0.0.1:18080/ready
docker compose -f compose.prod.yaml logs --tail 50 app
```

### 8.4 Production settings in `compose.prod.yaml`

| Setting | Value | Purpose |
|---|---|---|
| `restart` | `unless-stopped` | Container comes back after crash or server reboot (Docker service is enabled at boot). |
| `ports` | `127.0.0.1:18080:8000` | App is only reachable from the host loopback, never directly from the internet. |
| `COOKIE_SECURE` | `"true"` | Session cookie is HTTPS-only. |
| `DATABASE_URL` / `RASTER_DIR` | `/srv/data/...` | SQLite database and rasters live inside the named volume. |
| `volumes` | `croppulse_data:/srv/data` | Persistent storage; survives redeploys and reboots. |
| `OPENBLAS_NUM_THREADS` / `GDAL_CACHEMAX` | `1` / `32` | Limits native thread and cache memory, important on small instances. |
| `logging` | json-file, 5 MB × 3 | Prevents unbounded log growth. |
| Dockerfile command | `uvicorn ... --port 8000 --no-access-log` | No `--reload`, single worker; the app emits its own one-line request log. |
| Health check | `GET /ready` every 15 s | Verifies the process, the `users` table and write access to the raster directory. |

---

## 9. Domain, Nginx and HTTPS

### 9.1 Point a DNS name at the server

1. In EC2, associate an **Elastic IP** with the instance (no extra charge while attached to a running instance) and use it in DNS. Without an Elastic IP, the public IPv4 address changes if the instance is stopped and started.
2. At your DNS provider create an **A record**: `crop.yourdomain.com -> <Elastic IP>`. If your domain uses only IPv6, add an AAAA record as well.
3. Verify: `dig +short crop.yourdomain.com` (or `nslookup crop.yourdomain.com`) must return the server address.
4. No domain? A free subdomain (for example DuckDNS) works, but requires your own account and configuration; Let's Encrypt will not issue certificates for a raw IP address.

### 9.2 Obtain a certificate and install the Nginx template

The default Ubuntu Nginx site listens on port 80 and serves `/var/www/html`, which Certbot's webroot mode uses for the challenge. Check first with `sudo nginx -T` that nothing else claims the same hostname.

```bash
cd ~/croppulse
HOST=crop.yourdomain.com

# 1. Issue the certificate (choose your own email for expiry notices, or omit --email)
sudo certbot certonly --webroot -w /var/www/html -d "$HOST"

# 2. Install the reverse-proxy template with the real hostname
sed "s/HOSTNAME/$HOST/g" nginx/nginx.conf | sudo tee /etc/nginx/conf.d/croppulse.conf >/dev/null
sudo nginx -t && sudo systemctl reload nginx

# 3. Confirm automatic renewal works
sudo certbot renew --dry-run
```

Copy the `nginx/` directory to the server first if you have not already (`scp -r nginx ubuntu@<ip>:~/croppulse/`).

What the template provides:

- Port 80: serves `/.well-known/acme-challenge/` for renewals and redirects everything else to HTTPS.
- Port 443: TLS 1.2/1.3, `client_max_body_size 2m` (GeoJSON uploads), security headers (`nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`), `server_tokens off`.
- Reverse proxy to `127.0.0.1:18080` with 300-second read/send timeouts for satellite downloads and geospatial processing.
- Per-IP request rate limit (2 req/s average, burst 30) to blunt credential abuse.

### 9.3 Verify HTTPS and cookies

```bash
curl -fsS "https://$HOST/health"
curl -fsS "https://$HOST/ready"
curl -sI "http://$HOST/" | head -5          # expect 301 to https://...
```

- Browser: padlock without warnings, and `http://` redirects to `https://`.
- After login, the `access_token` cookie must show `HttpOnly`, `Secure` and `SameSite=Lax` (browser dev tools).
- `sudo ss -ltnp | grep -E ':80|:443|:18080|:8000'` — 80/443 are Nginx; 18080 is bound to 127.0.0.1; 8000 is not on the host.

### 9.1 Automatic checks and alert e-mails

The app container itself runs the backfill and the daily check (03:00 UTC); no cron job is needed. To send alerts, add these lines to `~/croppulse/.env` on the server (deployments never overwrite that file), then run `RELEASE="$(cat .current)" docker compose -f compose.prod.yaml up -d`:

```bash
SMTP_USER=<gmail address>
SMTP_PASSWORD=<16-character app password, no spaces>
PUBLIC_URL=https://<your-domain>
```

- Follow the work with `docker logs croppulse-app-1 2>&1 | grep app.services`.
- After the first deployment with this feature, all existing fields are backfilled once, a few minutes per field.
- Set `AUTO_ANALYSIS_ENABLED=false` in `.env` to pause automatic checks.
- This release only adds tables, so `scripts/rollback.sh` works without restoring a backup.

---

## 10. Persistent storage, backup and recovery

### 10.1 What is persistent

The Docker named volume **`croppulse_data`** is mounted at `/srv/data` and contains:

- `croppulse.db` — SQLite database (users, farms, zones, acquisitions, observations, zone stats, stress results).
- `rasters/<farm_id>/` — `ndvi_<date>.tif` and `ndwi_<date>.tif` for each analysed picture.

It survives `docker compose down`/`up`, `scripts/deploy.sh` releases, container recreation and server reboots. It is deleted only by `docker compose down -v` or `docker volume rm croppulse_data` — **never run those on real data**. The local development `data/` folder is separate and is not copied to the server.

### 10.2 Backup

```bash
cd ~/croppulse
bash scripts/backup.sh
```

- Uses the image tag in `.current` (or `RELEASE=... bash scripts/backup.sh`).
- Stops the app briefly, archives the whole volume to `backups/data-<epoch>.tar.gz` with `umask 077`, verifies the archive with `tar tzf`, and restarts the app via a trap even if something fails.
- Check free space first: `df -h`.
- Copy backups off the server immediately (they are lost if the instance or its disk is lost):

```bash
scp -i /path/devops.pem ubuntu@<public-ip>:'~/croppulse/backups/data-*.tar.gz' ./croppulse-backups/
```

- `scripts/deploy.sh` creates a backup automatically before every release after the first one.
- Restore test recommendation: periodically restore the latest backup into a throwaway volume or local Docker and check `/ready` and login.

### 10.3 Recovery / restore

```bash
cd ~/croppulse
export RELEASE="$(cat .current)"
docker compose -f compose.prod.yaml stop app

# Replace the volume contents with a verified archive (the file must be in ./backups)
docker run --rm \
  -v croppulse_data:/data \
  -v "$PWD/backups:/backup:ro" \
  "croppulse:$RELEASE" \
  bash -c 'find /data -mindepth 1 -delete && tar xzf /backup/data-<epoch>.tar.gz -C /data'

docker compose -f compose.prod.yaml up -d --wait --wait-timeout 120
curl -fsS http://127.0.0.1:18080/ready
```

- If the current container will not start at all, run the `docker run` restore step **before** `up -d` and use the tag of a compatible release image (`docker image ls croppulse`).
- **Schema changes:** the database schema is currently created/checked at startup with `create_all` (no migrations). Restore a backup that matches the application version, or keep the pre-upgrade backup and the previous image together. Take a fresh backup immediately before any update that changes models.
- Keep the previous image (`croppulse:<old-tag>`) on the server until the new release has been verified.

---

## 11. Rollback

- **Automatic during deployment:**
  - `scripts/deploy.sh`: if the new container does not become ready within 120 s or `/ready` fails, it starts the previous image again (`.previous`) and exits non-zero.
  - `scripts/publish.sh` (used by Jenkins): if the public HTTPS check `https://<PUBLIC_HOST>/ready` fails after deployment and `.previous` exists, it runs `scripts/rollback.sh` on the server and fails the build.
- **Manual rollback to the previous image:**

```bash
cd ~/croppulse
cat .current .previous
bash scripts/rollback.sh
```

`scripts/rollback.sh` re-deploys the tag stored in `.previous` through the same tested `deploy.sh` path (backup, readiness check, tag bookkeeping). This changes the application image only; data is untouched because it lives in the named volume. If the new release changed the database schema and the old image cannot read it, restore the backup taken before that release (section 10.3).
- The very first deployment has no `.previous`; a failure there simply leaves the app stopped until fixed.

---

## 12. Jenkins CI/CD integration

Jenkins must stay **private** and **separate from the public application** where practical. The t3.micro (1 GiB) cannot comfortably host Jenkins, Docker builds and Crop Pulse together.

### 12.1 Agent requirements

- A Linux x86-64 Jenkins controller/agent labelled **`docker-linux`** (separate VM such as t3.small, a university PC or your own PC with Docker; keep its security group restricted to your IP, or run it locally).
- Installed tools on the agent: Jenkins (Java 17/21), Git, Docker Engine, Docker Compose v2, Bash, OpenSSH client, `curl`, `tar`, `gzip`.
- The Jenkins Unix user must be in the `docker` group (Docker access is root-equivalent — only run trusted revisions).
- SSH host key of the EC2 server must be verified and present in the agent user's `~/.ssh/known_hosts` (`publish.sh` uses `StrictHostKeyChecking=yes`).

### 12.2 Jenkins plugins

Pipeline (workflow-aggregator), Git, JUnit, SSH Agent (Pipeline: Stage View and Credentials Binding are optional).

### 12.3 Credentials and job settings (no secrets in the repository)

| Name | Type | Value |
|---|---|---|
| `crop-ec2` | SSH Username with private key | username `ubuntu`, private key = contents of `devops.pem` (add passphrase if the key has one) |
| GitHub credential | Username/password with PAT or GitHub App | used by the job to read the repository (private repo recommended) |
| Job env `DEPLOY_HOST` | Jenkins environment variable | `ubuntu@<Elastic IP>` |
| Job env `PUBLIC_HOST` | Jenkins environment variable | `crop.yourdomain.com` |

Job configuration: **Pipeline script from SCM** → Git → repository URL + GitHub credential → branch `*/main` → Script Path `Jenkinsfile`. Trigger with **Poll SCM** `H/10 * * * *` or a GitHub webhook / **Build Now**. Keep `DEPLOY` unchecked for normal CI runs.

### 12.4 Pipeline stages (`Jenkinsfile`)

| Stage | What it does | Failure handling |
|---|---|---|
| Checkout | Explicit `checkout scm`; computes `RELEASE=<full git SHA>-<build number>` (immutable, commit-based tag) and a short `RUN_ID`. | Build fails. |
| Environment | Checks `docker info`, `docker compose version`, creates `reports/`. | Build fails. |
| Test | Builds the `test` Docker target, runs Pytest **with networking disabled** (`--network none`), copies `tests.xml` and `coverage.xml`, enforces exit code 0. | JUnit report + artifacts are always archived; build fails on any test failure. |
| Build | Builds the runtime image tagged `croppulse:$RELEASE`. The exact tested revision is what gets deployed. | Build fails. |
| Smoke test | `scripts/smoke.sh`: starts a container with a disposable volume and no network, waits for `/ready`, checks `/health`, writes a SQLite table and raster marker, removes the container, recreates it, verifies both survived, then cleans up. | Build fails. |
| Release | Runs only when `DEPLOY` is true and the branch is `main`; pauses for **manual approval** (`input`); uses `sshagent(['crop-ec2'])` and `scripts/publish.sh`. | See rollback below. |
| post (always) | Removes temporary containers, volume and test image. | — |

`scripts/publish.sh` behaviour during Release:

1. Verifies required variables and the tag format.
2. Streams the tested image to the server: `docker save croppulse:$RELEASE | gzip | ssh ... 'docker load'`.
3. Copies `compose.prod.yaml` and `scripts/` into `~/croppulse`.
4. Runs `bash scripts/deploy.sh $RELEASE` on the server (automatic pre-release backup, readiness wait and local rollback on failure).
5. Verifies the public endpoint `https://$PUBLIC_HOST/ready` (with retries) and `https://$PUBLIC_HOST/health`.
6. If the public check fails and `.previous` exists, runs `scripts/rollback.sh` on the server and fails the build so the failure is visible.

SSH keys, tokens and passwords are never stored in the repository; they live only in Jenkins credentials and the server-side `.env`.

### 12.5 What this PC cannot do

Jenkins and Docker are not installed on this PC, so the pipeline could only be syntax-checked here, not executed. Once the repository is pushed and a Jenkins agent exists, run the job once **without** `DEPLOY` to see the tests, coverage and smoke test go green, then run it with `DEPLOY` and approve the release.

---

## 13. Application update procedure

1. Create a branch and commit changes; open a pull request to `main`.
2. CI (Jenkins, `DEPLOY` unchecked) runs **Test → Build → Smoke test**. Review the JUnit results and coverage report.
3. Configure the server once (sections 6–9) if not already done.
4. Run the `main` job with **DEPLOY** checked, review the image tag (`<commit>-<build>`), and approve the input prompt.
5. `publish.sh` transfers the same tested image, `deploy.sh` backs up data, switches containers and checks readiness locally; Jenkins then checks public HTTPS.
6. If anything fails, Jenkins/deploy scripts attempt to restore the previous image and the build is marked failed. Inspect:

```bash
cd ~/croppulse
export RELEASE="$(cat .current)"
docker compose -f compose.prod.yaml ps
docker compose -f compose.prod.yaml logs --tail 100 app
docker stats --no-stream
free -h && df -h
cat .current .previous 2>/dev/null
```

7. Fix forward with a new commit/build or roll back manually (section 11).
8. Cleanup on the server when disk fills with old images: `docker image prune -f` removes dangling/unused images only (never prune volumes).

Manual update without Jenkins: repeat section 8.2 (new commit-based tag) and 8.3, then verify section 9.3.

---

## 14. Final acceptance checklist

Run these after the live deployment; each item is required for the FYP demonstration.

| Criterion | How to verify |
|---|---|
| Public URL works | Open `https://<your-domain>/` in a browser on a different network (mobile data). |
| HTTPS works | Padlock without certificate warning; `curl -fsS https://<your-domain>/health` returns `{"status":"healthy"}`. |
| Registration and login | Register a new user, log out, log in again; cookie is `HttpOnly`, `Secure`, `SameSite=Lax`. |
| Farm creation | Add a farm by drawing a boundary on the map; it appears on the dashboard and its detail page loads. |
| GeoJSON upload | Upload `demo_boundary.geojson` when adding a farm; area and map render correctly. |
| Satellite analysis | Click **Run Analysis**; it searches Sentinel-2 via Microsoft Planetary Computer and either shows results or a clean error (no internal details). Confirm the server can reach the STAC API: `curl -sI https://planetarycomputer.microsoft.com/api/stac/v1 | head -1`. |
| Crop stress results | Results page shows zones colored by severity, NDVI/NDWI toggle, popups and the stats table. |
| Persistent data | Record a farm/analysis, run a redeploy (`deploy.sh`) or reboot the server (`sudo reboot`), confirm data is still present after the container restarts. |
| Jenkins pipeline | Job completes Checkout → Test → Build → Smoke; Release succeeds after approval. |
| Deployment health check | `scripts/deploy.sh` readiness check and Jenkins public HTTPS check both pass. |
| Backup and rollback documented | This guide sections 10–11, and at least one test backup has been taken and copied off-server. |

Local automated verification (already passing): `python -m pytest --cov=app --cov-report=term` → 13 tests, 83% coverage. This uses synthetic satellite bands and does not prove live Sentinel-2 connectivity; only the deployed acceptance test does.

---

## 15. Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Nginx returns **502 Bad Gateway** | App container not running, restarting, or failing its health check | `cd ~/croppulse; export RELEASE="$(cat .current)"; docker compose -f compose.prod.yaml ps`; `docker compose -f compose.prod.yaml logs --tail 100 app`; `curl -v http://127.0.0.1:18080/ready`. |
| Container killed / restarted during analysis | Out of memory on t3.micro | `dmesg | tail`, `free -h`. Make sure 2 GB swap exists, stop unrelated services, or upgrade to t3.small after approval. |
| `/ready` returns **503 Storage unavailable** | Volume not mounted, permissions, or disk full | `df -h`; check `docker volume inspect croppulse_data`; ensure only the app container writes `/srv/data` (volume files are owned by uid 10001). |
| Every deploy fails with OOM or slow builds | Building or running heavy tools on the tiny server | Build on the Jenkins agent/your PC and only transfer the image; never run Jenkins on the t3.micro. |
| `docker compose` error "Specify a tested tag" or "Set SECRET_KEY in .env" | `RELEASE` not exported, or `.env` missing/empty | `export RELEASE="$(cat .current)"`; recreate `.env` with a generated `SECRET_KEY` and `chmod 600 .env`. |
| `deploy.sh` says invalid tag or image missing | Tag does not match `^[a-f0-9]{7,64}(-[0-9]+)?$`, or the image was not loaded | `docker image ls croppulse`; use `docker load` on the saved image or rebuild with a commit-based tag. |
| `publish.sh` stops with "Host key verification failed" | Server host key not in agent's `known_hosts` | Verify the server fingerprint out-of-band, add it to the Jenkins user's `known_hosts`. |
| `publish.sh` fails at the HTTPS check | Nginx/certificate/DNS/security-group problem | Check `curl -v https://$PUBLIC_HOST/ready` from the agent, `sudo nginx -t`, `sudo tail -50 /var/log/nginx/error.log`, security group 443, DNS record. The script rolls back to `.previous` if possible. |
| Certbot fails | DNS not pointing to the server, port 80 blocked, another Nginx server block conflicts, or rate limit | `dig +short <host>`; `sudo nginx -T`; look at `/var/log/letsencrypt/letsencrypt.log`; confirm 80 is open and default site serves `/var/www/html`. |
| Browser login does not persist | Using `http://` while `COOKIE_SECURE=true`, or mixed content | Always use `https://<host>`; verify Nginx redirects HTTP to HTTPS. |
| Satellite analysis fails with 502 | Server cannot reach Planetary Computer, or transient outage | From the server: `curl -sI https://planetarycomputer.microsoft.com/api/stac/v1 | head -1`; check outbound rules; retry. Error responses intentionally hide internal details; server logs record the exception type. |
| Analysis returns 429 | Another analysis is already running | The demo allows one analysis at a time to protect the shared raster files and memory. Wait for it to finish. |
| Analysis takes long or times out | Slow download/processing on burstable instance | Nginx allows 300 s; check CPU credits, network speed and `docker stats`. |
| No Sentinel-2 scenes found (404) | Cloud cover threshold or 30-day window too strict for this boundary/date | This is a data availability result, not a server error; try a different demo boundary or date, or adjust thresholds in configuration after review. |
| `.sh` scripts fail with `$'\r': command not found` | Windows CRLF line endings | Convert to LF (`dos2unix scripts/*.sh` or re-checkout with `.gitattributes`), then retry. |
| Permission denied on Docker socket | User not in `docker` group | `sudo usermod -aG docker "$USER"`, then log out and back in. |
| Disk full after many releases/backups | Old images and backups | Move backups off-server; `docker image prune -f`; `docker system df` to inspect. |
| Lost data after `docker compose down -v` | Named volume was deleted | Restore from the latest off-server backup (section 10.3). |

---

## 16. Security notes for a public demo

- No hardcoded signing key: local runs use an ephemeral random key unless `.env` sets `SECRET_KEY`; production requires an explicit 48-byte random value at runtime.
- Session cookies: `HttpOnly`, `SameSite=Lax`, and `Secure` whenever `COOKIE_SECURE=true` (production compose sets it).
- Error responses and logs avoid exception messages, signed satellite URLs and credentials; internal error types are logged only as class names.
- Application port 8000 is not published; Nginx is the only public service and rate-limits requests.
- Secrets (`.env`, `*.pem`, databases, backups) are excluded from Git and the Docker build context.
- This is a supervised FYP demonstration with a single instance and SQLite. Before any wider or long-term public use, add dependency scanning/updates, authentication abuse limits, account/email validation, storage quotas and a managed database/object store. Kubernetes, Terraform, Ansible, Grafana/Prometheus, Selenium, Redis/Celery, SonarQube and microservices remain optional and are intentionally out of scope.
