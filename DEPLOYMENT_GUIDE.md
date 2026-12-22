# Crop Pulse | EC2 deployment

The current target is an existing Ubuntu x86-64 instance. No cloud resources are created by these scripts. Confirm server ownership and capacity first. Check free -h, df -h, ss -ltn and existing Docker workloads. A t3.micro has limited headroom. Use a separate build agent and monitor RAM, free disk and AWS credits. No new pricing or uptime guarantee is assumed.

## First release

1. On Ubuntu check apt-cache policy docker.io docker-compose-v2 nginx certbot. If compatible distribution packages are available and there is no conflicting installation, install with sudo apt update followed by sudo apt install docker.io docker-compose-v2 nginx certbot. Enable Docker and Nginx with sudo systemctl enable --now docker nginx. Confirm docker compose version. Use an authorized Docker operator for deployment.
2. Point an approved DNS name at the public address. Verify DNS and existing sites first. Limit SSH to authorized sources. Allow web ports 80 and 443 after approval. Do not expose 18080, 8000, Jenkins or the Docker socket. If the instance address changes, update DNS.
3. Create ~/croppulse and enter it. Generate the secret once using the Python command in DEVOPS_GUIDE.md with umask 077. Keep .env on the server. Back it up privately. Do not transfer local databases unless explicitly required.
4. Ensure the HTTP virtual host serves /var/www/html/.well-known/acme-challenge for this hostname. With HOST set to the DNS name, obtain a certificate and install the template from the repository. Review existing Nginx configuration first. Accept any service agreement yourself.

       sudo certbot certonly --webroot -w /var/www/html -d "$HOST"
       sed "s/HOSTNAME/$HOST/g" nginx/nginx.conf | sudo tee /etc/nginx/conf.d/croppulse.conf >/dev/null
       sudo nginx -t && sudo systemctl reload nginx
       sudo certbot renew --dry-run

5. Use the Jenkins release stage described in DEVOPS_GUIDE.md. Alternatively, after transferring the tested image with docker save and docker load and copying scripts and compose.prod.yaml into ~/croppulse, run bash scripts/deploy.sh TAG there. Use a hexadecimal Git revision with an optional numeric build suffix. Run curl -fsS https://$HOST/ready and check /health from another network. Verify registration and a real analysis separately. A 502 calls for checking container logs, memory and the upstream on 127.0.0.1:18080.

## Recovery

Run bash scripts/backup.sh during a quiet period. The app stops briefly while SQLite and rasters are archived together, then restarts. Copy backups off the instance privately. Monitor free disk before deployments. The deploy script backs up existing releases automatically. A failed readiness check attempts to restart the prior image. For a manual rollback run bash scripts/rollback.sh. This changes the image only. If the schema changed, stop writes, preserve the current data, restore a verified archive into a fresh volume and point Compose at that volume with the matching image. Test before resuming traffic.

This is a supervised demonstration. Before sustained public use review dependency updates, authentication abuse limits and storage quotas. Use sample data only.
