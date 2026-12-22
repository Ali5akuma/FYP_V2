FROM python:3.11-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 libgomp1 ca-certificates && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -c "import rasterio,geopandas,pyproj" && useradd -u 10001 -m crop && install -d -o crop -g crop /srv/data
COPY app app
USER crop
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s CMD ["python","-c","import urllib.request as u; u.urlopen('http://127.0.0.1:8000/ready',timeout=3)"]
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]

FROM base AS test
USER root
COPY requirements-dev.txt pytest.ini demo_boundary.geojson ./
COPY tests tests
RUN pip install --no-cache-dir -r requirements-dev.txt
USER crop
ENV COVERAGE_FILE=/tmp/.coverage
CMD ["python","-m","pytest","-p","no:cacheprovider","--cov=app","--cov-report=xml:/tmp/coverage.xml","--junitxml=/tmp/tests.xml"]

FROM base AS runtime
