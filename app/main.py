import logging
import tempfile
from contextlib import asynccontextmanager
import time
from sqlalchemy import text
from fastapi import HTTPException
from app.config import settings
from fastapi import FastAPI, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.database import engine, Base, get_db
from app.models import Farm
from app.auth import get_current_user_optional
from app.routers import auth, farms, analysis, settings as settings_page
from app.services import scheduler
from app.templating import templates

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app):
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title="Crop Pulse", version="0.4.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.include_router(auth.router)
app.include_router(farms.router)
app.include_router(analysis.router)
app.include_router(settings_page.router)


@app.get("/", response_class=HTMLResponse)
def home(request: Request, user=Depends(get_current_user_optional), db=Depends(get_db)):
    if not user:
        return RedirectResponse("/api/auth/login", status_code=302)
    user_farms = db.query(Farm).filter(Farm.user_id == user.id).all()
    return templates.TemplateResponse("dashboard.html", {"request": request, "user": user, "farms": user_farms})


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
