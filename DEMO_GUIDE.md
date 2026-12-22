# Five-minute supervisor walkthrough

1. Show the Git commit and Jenkinsfile. Explain that a specific revision identifies the image.
2. Run python -m pytest --cov=app. Show the known NDVI of 0.5 from red 2 and near infrared 6. Synthetic data makes this repeatable even when the satellite service is unavailable.
3. Show the Jenkins build, XML results and smoke test after a real build. Explain why the operator approves deployment. If Jenkins is unavailable present the file as configuration only.
4. Open /health and /ready, then register a demo user. Add a farm with demo_boundary.geojson. Run analysis and show the result or the actual upstream error. Do not describe simulated imagery as a live acquisition.
5. Sign out. Explain that the application volume holds both SQLite and imagery. Demonstrate container recreation on disposable local data only.

## Viva

**Why Docker?** It packages the Python and geospatial libraries together.

**Why two probes?** A live process can still have unavailable storage.

**Why one worker?** It keeps the in-process analysis lock effective and avoids concurrent writes to shared raster paths.

**How do we recover?** Reuse the previous compatible image and keep a separate backup of the volume.

**Why no Kubernetes?** This demonstration has one application instance and local storage.
