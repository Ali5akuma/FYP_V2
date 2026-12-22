# Crop Pulse | Local development and CI

Python 3.11 is the tested interpreter. Start from the repository root. Use a new virtual environment.

    python -m venv .venv
    .venv\Scripts\Activate.ps1
    python -m pip install -r requirements-dev.txt
    python -m pytest --cov=app --cov-report=term --cov-report=xml:reports/coverage.xml --junitxml=reports/tests.xml
    python run.py

On Linux activate with source .venv/bin/activate. The non-container development server uses an ephemeral signing key unless configured. For persistent sessions create a new .env once, with no existing file.

    python -c "import secrets; open('.env','x').write('SECRET_KEY='+secrets.token_hex(48))"

Never commit the key. COOKIE_SECURE is false locally and forced true by production Compose. DATABASE_URL and RASTER_DIR default to SQLite and rasters below data. Leave both defaults in the container. The local Python data directory and Compose volume are separate.

## Docker

    docker compose up --build -d
    docker compose ps
    docker compose logs --tail 40 app
    curl http://127.0.0.1:8000/ready
    docker compose down

Open http://127.0.0.1:8000. A named volume survives container recreation. Avoid down -v on real data. If imports fail, check Python version, pip check and binary wheel availability. Health reports a responsive process. Readiness also queries the users table and opens a temporary raster file. It deliberately ignores remote satellite availability.

## Git and Jenkins

Use a private GitHub repository, feature branches and reviewed pull requests to main. Example commits include “Test raster masks and login” and “Package the demo for EC2”. The archive contains source only. Initialize Git after extraction if needed. Add a remote only once you have selected the destination.

1. Use a separate trusted x86-64 Linux Jenkins agent labeled docker-linux with Git, Docker Engine, Compose v2, Bash, SSH, curl and tar. Keep Jenkins private. Docker access is privileged. Run trusted revisions only.
2. Install Pipeline, Git, JUnit and SSH Agent plugins. Configure a Pipeline from SCM for */main, repository URL, read credential and Jenkinsfile. Use Poll SCM with H/10 * * * * or Build Now.
3. Leave DEPLOY unchecked for CI. Inspect tests and archived coverage XML. Temporary containers have networking disabled. The smoke test recreates a container and checks both a database table and a raster marker.
4. For deployment configure DEPLOY_HOST as user@host, PUBLIC_HOST as the DNS name and crop-ec2 as a Jenkins SSH private key credential. Verify the server host key independently in the agent's known_hosts. Use only a trusted main job with restricted build and approval permissions.
5. Select DEPLOY and approve the tag. The agent streams the tested image over SSH. The server verifies readiness and the agent probes HTTPS. Review logs after any failure. The first deployment has no prior release to restore.

```mermaid
flowchart LR
 GitHub --> Jenkins --> Pytest --> Build --> Smoke --> Approval --> EC2
 Browser --> Nginx --> FastAPI --> SQLite
 FastAPI --> Sentinel2
```

SQLite and one process fit the demonstration. Use a shared database and storage before replicas. Queue jobs if analysis becomes concurrent. Kubernetes, Terraform, dashboards and browser automation can wait until those needs arise.
