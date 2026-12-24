"""Automatic checks: a background thread inside the web app, so no browser has to be open.

All progress is in the database. After a restart it carries on where it stopped, and a daily
check that was missed while the server was off runs as soon as it is back.
"""
import logging
from datetime import date, datetime, time, timedelta
from threading import Event, Thread

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models import Acquisition, Farm, FieldImage, FieldSchedule
from app.services import alerts, land_check, pipeline

logger = logging.getLogger(__name__)

TICK_SECONDS = 60
MAX_FAILURES_IN_A_ROW = 3  # then the satellite service is probably down; try the field again later

_wake, _stop = Event(), Event()
_thread = None


def start() -> None:
    global _thread
    if settings.AUTO_ANALYSIS_ENABLED and _thread is None:
        _stop.clear()
        _thread = Thread(target=_run, name="auto-analysis", daemon=True)
        _thread.start()


def stop() -> None:
    global _thread
    _stop.set()
    _wake.set()
    if _thread:
        _thread.join(timeout=5)
        _thread = None


def wake() -> None:
    """Look for work now instead of at the next minute."""
    _wake.set()


def _run() -> None:
    logger.info("Automatic checks started, daily at %02d:00 UTC", settings.DAILY_CHECK_HOUR_UTC)
    recovered = False
    while not _stop.is_set():
        try:
            if not recovered:
                recover()
                recovered = True
            run_due()
        except Exception as exc:  # the thread must survive anything, e.g. a full disk
            logger.error("Automatic checks hit a problem: %s", pipeline.explain(exc))
        _wake.wait(TICK_SECONDS)
        _wake.clear()


def recover() -> None:
    """Pictures left in progress by a crash or restart become ordinary failures and are retried."""
    with SessionLocal() as db:
        for row in db.query(FieldImage).filter_by(status="RUNNING"):
            logger.warning("Field %s, %s was interrupted", row.farm_id, row.image_date)
            pipeline.mark_failed(row, "The check was interrupted by a server restart.")
        db.commit()


def run_due() -> None:
    """Check every field that is due, then send waiting alerts."""
    with SessionLocal() as db:
        farm_ids = [farm_id for farm_id, in db.query(Farm.id).order_by(Farm.id)]
    for farm_id in farm_ids:
        if _stop.is_set():
            return
        with SessionLocal() as db:
            try:
                farm = db.get(Farm, farm_id)
                if farm:
                    check_field(db, farm)
            except pipeline.FieldGone:
                db.rollback()
            except Exception as exc:  # one bad field must not stop the others
                db.rollback()
                logger.error("Automatic check of field %s failed: %s", farm_id, pipeline.explain(exc))
                schedule = db.get(FieldSchedule, farm_id)
                if schedule:
                    _postpone(db, schedule, "The automatic check did not finish.")
            alerts.send_pending(db)


def last_daily_slot(now: datetime) -> datetime:
    slot = datetime.combine(now.date(), time(settings.DAILY_CHECK_HOUR_UTC))
    return slot if slot <= now else slot - timedelta(days=1)


def check_field(db: Session, farm: Farm) -> None:
    now = datetime.utcnow()
    schedule = pipeline.get_schedule(db, farm)
    if schedule.next_try_at and schedule.next_try_at > now:
        return
    retries = [row.image_date for row in db.query(FieldImage).filter(
        FieldImage.farm_id == farm.id, FieldImage.status == "FAILED", FieldImage.next_try_at <= now)]
    backfill = schedule.backfilled_at is None
    daily = not backfill and schedule.last_checked_at < last_daily_slot(now)
    if not (backfill or daily or retries):
        return

    land = land_check.get_check(db, farm)
    blocked = bool(land and land.verdict == "not_farmland" and not land.confirmed)
    if schedule.on_hold != blocked:
        schedule.on_hold = blocked
        db.commit()
    if blocked:
        return

    try:
        by_date = pipeline.search(farm, _search_start(db, farm, schedule, retries, now))
    except pipeline.SearchFailed:
        _postpone(db, schedule, "The satellite service could not be reached.")
        return

    source, failures = "backfill" if backfill else "daily", 0
    for day in sorted(by_date):  # oldest first, so each picture is judged against earlier ones
        if _stop.is_set():
            return
        row, ran = pipeline.analyse_date(db, farm, day, by_date[day], source)
        if not ran:
            continue
        failures = failures + 1 if row.status in ("FAILED", "GAVE_UP") else 0
        if failures == MAX_FAILURES_IN_A_ROW:
            _postpone(db, schedule, "Several pictures in a row could not be read.")
            return
        _stop.wait(0.2)  # lets a farmer who pressed the button go next

    for row in db.query(FieldImage).filter(FieldImage.farm_id == farm.id, FieldImage.image_date.in_(retries),
                                           FieldImage.status == "FAILED"):
        if row.image_date not in by_date:
            row.status, row.reason, row.next_try_at = "GAVE_UP", "The picture is no longer available.", None

    schedule.last_checked_at = now
    schedule.backfilled_at = schedule.backfilled_at or now
    schedule.last_error, schedule.attempts, schedule.next_try_at = None, 0, None
    db.commit()
    alerts.record(db, farm)
    logger.info("Field %s: %s check finished, %s picture dates", farm.id, source, len(by_date))


def _search_start(db: Session, farm: Farm, schedule: FieldSchedule, retries: list, now: datetime) -> date:
    oldest = (now - timedelta(days=settings.BACKFILL_DAYS)).date()
    if schedule.backfilled_at is None:
        # Results from before automatic checks existed are analysed again with the corrected method.
        first = db.query(func.min(Acquisition.acquisition_date)).filter(Acquisition.farm_id == farm.id).scalar()
        return min(oldest, first.date()) if first else oldest
    start = (now - timedelta(days=settings.DAILY_LOOKBACK_DAYS)).date()
    since_last = schedule.last_checked_at.date() - timedelta(days=3)  # longer if the server was off
    return min([max(oldest, min(start, since_last)), *retries])


def _postpone(db: Session, schedule: FieldSchedule, reason: str) -> None:
    schedule.last_error = reason
    schedule.attempts += 1
    wait = settings.RETRY_HOURS[min(schedule.attempts, len(settings.RETRY_HOURS)) - 1]
    schedule.next_try_at = datetime.utcnow() + timedelta(hours=wait)
    db.commit()
    logger.warning("Field %s: next automatic try in %s h", schedule.farm_id, wait)
