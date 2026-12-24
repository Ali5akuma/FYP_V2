import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

sandbox = TemporaryDirectory()
root = Path(sandbox.name)
os.environ.update(DATABASE_URL="sqlite:///" + (root / "test.db").as_posix(),
                  RASTER_DIR=str(root / "rasters"), SECRET_KEY=secrets.token_hex(32),
                  COOKIE_SECURE="false", LAND_CHECK_ENABLED="false")


def pytest_sessionfinish(session, exitstatus):
    from app.database import engine
    engine.dispose()
    sandbox.cleanup()
