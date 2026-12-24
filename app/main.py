import logging
import tempfile
from contextlib import asynccontextmanager
import time
from sqlalchemy import text
from fastapi import HTTPException
from app.config import settings
from fastapi import FastAPI, Request, Depends
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.database import engine, get_db, prepare_tables
from app.models import Farm
from app.auth import get_current_user_optional
from app.routers import auth, farms, analysis, insights, settings as settings_page
from app.services import scheduler
from app.templating import templates

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

prepare_tables()


@asynccontextmanager
async def lifespan(app):
    scheduler.start()
    yield
    scheduler.stop()


class Assets(StaticFiles):
    """Files asked for with their version (see `asset` in app/templating.py) never change, so browsers may keep them."""
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if b"v=" in scope["query_string"] and response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


app = FastAPI(title="Crop Pulse", version="0.5.0", lifespan=lifespan)
app.mount("/static", Assets(directory="app/static"), name="static")
app.include_router(auth.router)
app.include_router(farms.router)
app.include_router(analysis.router)
app.include_router(settings_page.router)
app.include_router(insights.router)


@app.get("/", response_class=HTMLResponse)
def home(request: Request, user=Depends(get_current_user_optional), db=Depends(get_db)):
    if not user:
        return RedirectResponse("/api/auth/login", status_code=302)
    user_farms = db.query(Farm).filter(Farm.user_id == user.id).all()
    return templates.TemplateResponse("dashboard.html", {"request": request, "user": user, "farms": user_farms})


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    # Served from the top, because a service worker only looks after pages below its own address.
    return FileResponse("app/static/sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.get("/ready")
def ready():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM users LIMIT 1"))
        with tempfile.TemporaryFile(dir=settings.RASTER_DIR):
            pass
    except Exception:
        raise HTTPException(503, "Storage unavailable") from None
    return {"status": "ready"}


@app.middleware("http")
async def log_request(request, call_next):
    start = time.monotonic()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        logging.info("route=%s status=%s duration_ms=%.0f",
                     getattr(request.scope.get("route"), "path", "unknown"),
                     status, (time.monotonic() - start) * 1000)
