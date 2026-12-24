# Ansible

Replaces the manual `scripts/server_bootstrap.sh` + `scripts/publish.sh` flow.

```bash
cd ansible
ansible-galaxy collection install -r requirements.yml
cp inventory.example.yml inventory.yml           # edit host/user/key
export PUBLIC_HOST=your.dns.name LETSENCRYPT_EMAIL=you@example.com

ansible-playbook provision.yml                   # once: swap, docker, nginx, TLS
ansible-playbook deploy.yml -e release=<sha>-<n> -e image_archive=/abs/path/croppulse.tar.gz
```

`deploy.yml` reuses `scripts/deploy.sh` (backup, health gate, auto-revert) and runs
`scripts/rollback.sh` if the public `/ready` check fails. `.env` (SECRET_KEY) is
generated once on the server and never overwritten.
