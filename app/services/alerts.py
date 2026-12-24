"""Stress e-mails: when stress newly appears in a field, or gets clearly worse."""
import logging
import re
import smtplib
import ssl
from datetime import datetime, timedelta
from email.message import EmailMessage
from functools import partial

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import i18n
from app.config import settings
from app.models import Alert, Farm, FieldImage
from app.services import pipeline

logger = logging.getLogger(__name__)
# How the farmer's chosen sensitivity scales the limits in the settings.
LEVELS = {"early": 0.5, "normal": 1.0, "serious": 2.0}
ADDRESS = re.compile(r'[^@\s,;<>"]+@[^@\s,;<>"]+\.[^@\s,;<>"]+')


def current_event(images: list, factor: float = 1.0):
    """(picture, "NEW" or "WORSE") that explains the field's present stress, or None.

    `images` are in date order. The first one only sets the starting point, because nothing
    can "newly appear" in it. A change counts once enough pictures in a row show it, and
    stress has to fall below the clear level before it is new again.
    """
    start, clear, worse_by = (factor * share for share in (
        settings.ALERT_START_SHARE, settings.ALERT_CLEAR_SHARE, settings.ALERT_WORSE_BY))
    level = event = None
    needed = max(1, settings.ALERT_CONFIRM_PICTURES)
    shares = [image.stressed_share for image in images]
    for position, (image, share) in enumerate(zip(images, shares)):
        confirmed = min(shares[position + 1 - needed:position + 1]) if position + 1 >= needed else 0
        if position == 0:
            level = share if share >= start else None
        elif share < clear:
            level = event = None
        elif level is None:
            if confirmed >= start:
                level, event = confirmed, (image, "NEW")
        elif confirmed >= level + worse_by - 1e-9:
            level, event = confirmed, (image, "WORSE")
    return event


def record(db: Session, farm: Farm) -> None:
    """Queue an alert if the field's latest change calls for one. Safe to repeat."""
    prefs = farm.owner.prefs
    if not prefs.alerts_on:
        return
    images = [i for i in db.query(FieldImage).filter_by(farm_id=farm.id, status="DONE").order_by(FieldImage.image_date)
              if i.stressed_share is not None and not pipeline.before_planting(farm, i.image_date)]
    event = current_event(images, LEVELS[prefs.alert_level])
    if not event or event[0].source == "backfill":
        return
    image, kind = event
    # Changing the alert settings must not send e-mails about older pictures.
    if prefs.alerts_from and image.observation.created_at <= prefs.alerts_from:
        return
    if db.query(Alert).filter_by(farm_id=farm.id, image_date=image.image_date).first():
        return
    db.add(Alert(farm_id=farm.id, image_date=image.image_date, kind=kind, stressed_share=image.stressed_share,
                 status="PENDING", attempts=0, created_at=datetime.utcnow()))
    db.commit()
    logger.info("Alert queued for field %s, picture %s (%s)", farm.id, image.image_date, kind)


def configured() -> bool:
    return bool(settings.SMTP_USER and settings.SMTP_PASSWORD)


def send_pending(db: Session) -> None:
    now = datetime.utcnow()
    waiting = db.query(Alert).filter(Alert.status == "PENDING",
                                     or_(Alert.next_try_at.is_(None), Alert.next_try_at <= now)).all()
    for alert in waiting:
        if alert.created_at < now - timedelta(days=settings.ALERT_MAX_AGE_DAYS):
            alert.status = "EXPIRED"
            alert.error = alert.error or "E-mail is not set up on this server."
            logger.warning("Alert %s dropped: %s", alert.id, alert.error)
        elif not alert.farm.owner.prefs.alerts_on:
            alert.status, alert.error = "EXPIRED", "Alert e-mails were switched off."
        elif not configured():
            continue
        elif not ADDRESS.fullmatch(alert.farm.owner.email.strip()):
            alert.status, alert.error = "FAILED", "The account has no valid e-mail address."
            logger.error("Alert %s not sent: %s", alert.id, alert.error)
        else:
            alert.attempts += 1
            try:
                deliver(compose(alert))
            except Exception as exc:  # socket, TLS and SMTP errors share no base class
                alert.error = type(exc).__name__
                logger.error("Alert %s not sent (attempt %s): %s", alert.id, alert.attempts, alert.error)
                if alert.attempts > len(settings.RETRY_HOURS):
                    alert.status, alert.next_try_at = "FAILED", None
                else:
                    alert.next_try_at = now + timedelta(hours=settings.RETRY_HOURS[alert.attempts - 1])
            else:
                alert.status, alert.sent_at, alert.error, alert.next_try_at = "SENT", now, None, None
                logger.info("Alert %s sent", alert.id)
        db.commit()  # one by one, so a crash never repeats the alerts already sent


def compose(alert: Alert) -> EmailMessage:
    farm = alert.farm
    name = " ".join(farm.name.split())  # no line breaks in the subject
    say = partial(i18n.translate, language=farm.owner.prefs.language)
    day = say(f"{alert.image_date.day} {alert.image_date:%b %Y}")
    new = alert.kind == "NEW"
    lines = [
        say("Hello {name},", name=farm.owner.display_name),
        "",
        say("Crop stress has appeared in {field}." if new else "Crop stress has got worse in {field}.", field=name),
        "",
        say("In the satellite picture from {date}, about {n}% of the field looks weaker or drier than expected.",
            date=day, n=f"{alert.stressed_share * 100:.0f}"),
        "",
        say("What to do: walk to the weak spots first and compare the plants with a healthy part of the field. "
            "Check that water is reaching them."),
        "",
        say("If the crop is ripening or you have just harvested, this change is normal."),
    ]
    if settings.PUBLIC_URL:
        lines += ["", say("See the spots on the map: {link}", link=f"{settings.PUBLIC_URL.rstrip('/')}/farms/{farm.id}")]
    lines += ["", say("Crop Pulse checks this field every day and writes only when something changes. "
                      "You can change or switch off these e-mails under Settings. This is an automatic estimate from satellite pictures, not a diagnosis.")]
    message = EmailMessage()
    message["Subject"] = say("Crop stress has appeared: {field}" if new else "Crop stress has got worse: {field}", field=name)
    message["From"] = settings.SMTP_FROM or settings.SMTP_USER
    message["To"] = farm.owner.email.strip()
    message.set_content("\n".join(lines))
    return message


def compose_reset(user, link: str, minutes: int) -> EmailMessage:
    message = EmailMessage()
    say = partial(i18n.translate, language=user.prefs.language)
    message["Subject"] = say("Choose a new Crop Pulse password")
    message["From"] = settings.SMTP_FROM or settings.SMTP_USER
    message["To"] = user.email.strip()
    message.set_content("\n\n".join([
        say("Hello {name},", name=user.display_name),
        say("Open this link within {n} minutes to choose a new password:", n=minutes), link,
        say("Your username is {username}. If you did not ask for this, ignore this e-mail: nothing has changed.", username=user.username)]))
    return message


def deliver(message: EmailMessage) -> None:
    context = ssl.create_default_context()
    if settings.SMTP_PORT == 465:
        server = smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=30, context=context)
    else:
        server = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=30)
    with server:
        if settings.SMTP_PORT != 465:
            server.starttls(context=context)
        server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.send_message(message)
