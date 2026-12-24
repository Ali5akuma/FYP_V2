import datetime
from sqlalchemy import (
    Column, Date, Integer, String, Float, DateTime, Text, Boolean, ForeignKey, Enum, UniqueConstraint,
)
from sqlalchemy.orm import relationship
from app.database import Base
import enum


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    email = Column(String(120), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    farms = relationship("Farm", back_populates="owner")
    settings = relationship("UserSettings", cascade="all, delete-orphan", uselist=False)

    @property
    def prefs(self):
        """Saved settings, or the defaults for someone who never changed any."""
        return self.settings or UserSettings(**UserSettings.DEFAULTS)

    @property
    def display_name(self):
        return self.prefs.full_name or self.username


class UserSettings(Base):
    """Kept apart from users, so adding it needs no change to existing tables."""
    __tablename__ = "user_settings"
    DEFAULTS = dict(full_name="", temp_unit="C", area_unit="ha", time_format="24", alerts_on=True, alert_level="normal",
                    map_base="sat", home_province="", usual_crop="", session_version=0, language="")
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    full_name = Column(String(80), nullable=False)
    temp_unit = Column(String(1), nullable=False)  # C or F
    area_unit = Column(String(10), nullable=False)  # ha, acre or kanal
    time_format = Column(String(2), nullable=False, server_default="24")  # 24 or 12
    alerts_on = Column(Boolean, nullable=False)
    alert_level = Column(String(10), nullable=False)  # early, normal or serious
    alerts_from = Column(DateTime, nullable=True)  # only stress found after this is e-mailed
    map_base = Column(String(5), nullable=False)  # sat or osm
    home_province = Column(String(40), nullable=False)
    usual_crop = Column(String(20), nullable=False)
    session_version = Column(Integer, nullable=False)  # raised to sign out every other device
    language = Column(String(5), nullable=False, server_default="")  # a key of i18n.LANGUAGES, empty until chosen


class Farm(Base):
    __tablename__ = "farms"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(100), nullable=False)
    crop_type = Column(String(50), nullable=False)
    planting_date = Column(String(20), nullable=False)
    boundary_geojson = Column(Text, nullable=False)
    area_ha = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    owner = relationship("User", back_populates="farms")
    zones = relationship("Zone", back_populates="farm", cascade="all, delete-orphan")
    acquisitions = relationship("Acquisition", back_populates="farm", cascade="all, delete-orphan")
    observations = relationship("Observation", back_populates="farm", cascade="all, delete-orphan")
    images = relationship("FieldImage", cascade="all, delete-orphan", order_by="FieldImage.image_date.desc()")
    schedule = relationship("FieldSchedule", cascade="all, delete-orphan", uselist=False)


class LandCheck(Base):
    """Whether land-cover maps show a farm's boundary as farmland."""
    __tablename__ = "land_checks"
    farm_id = Column(Integer, ForeignKey("farms.id"), primary_key=True)
    verdict = Column(String(20), nullable=False)
    crop_share = Column(Float, nullable=False)
    detail_json = Column(Text, nullable=False)
    confirmed = Column(Boolean, nullable=False, default=False)  # farmer said it is a field
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class PlaceLookup(Base):
    """Saved place names, so each field position is looked up only once."""
    __tablename__ = "place_lookups"
    position = Column(String(30), primary_key=True)
    place_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class FieldImage(Base):
    """What happened to one field on one satellite picture date. The unique key prevents duplicates.

    status: RUNNING, DONE, SKIPPED (see reason), FAILED (tried again at next_try_at) or GAVE_UP.
    """
    __tablename__ = "field_images"
    __table_args__ = (UniqueConstraint("farm_id", "image_date"),)
    id = Column(Integer, primary_key=True)
    farm_id = Column(Integer, ForeignKey("farms.id"), nullable=False)
    image_date = Column(Date, nullable=False)
    status = Column(String(20), nullable=False)
    reason = Column(Text, nullable=True)
    source = Column(String(20), nullable=False)  # backfill, daily or manual
    scene_ids = Column(Text, nullable=False, default="")  # pictures considered for this date
    clear_ratio = Column(Float, nullable=True)
    stressed_share = Column(Float, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_try_at = Column(DateTime, nullable=True)
    observation_id = Column(Integer, ForeignKey("observations.id"), nullable=True)
    observation = relationship("Observation")
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)


class FieldSchedule(Base):
    """Progress of the automatic checks for one field."""
    __tablename__ = "field_schedules"
    farm_id = Column(Integer, ForeignKey("farms.id"), primary_key=True)
    backfilled_at = Column(DateTime, nullable=True)
    last_checked_at = Column(DateTime, nullable=True)
    on_hold = Column(Boolean, nullable=False, default=False)  # the boundary does not look like a field
    last_error = Column(Text, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_try_at = Column(DateTime, nullable=True)


class Alert(Base):
    """One stress e-mail. status: PENDING, SENT, FAILED or EXPIRED."""
    __tablename__ = "alerts"
    __table_args__ = (UniqueConstraint("farm_id", "image_date"),)
    id = Column(Integer, primary_key=True)
    farm_id = Column(Integer, ForeignKey("farms.id"), nullable=False)
    image_date = Column(Date, nullable=False)
    kind = Column(String(10), nullable=False)  # NEW or WORSE
    stressed_share = Column(Float, nullable=False)
    status = Column(String(20), nullable=False, default="PENDING")
    error = Column(Text, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_try_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    sent_at = Column(DateTime, nullable=True)
    farm = relationship("Farm")


class FieldVisit(Base):
    """What the farmer found at a spot, next to what the app had said about it."""
    __tablename__ = "field_visits"
    __table_args__ = (UniqueConstraint("farm_id", "image_date", "zone_code"),)
    id = Column(Integer, primary_key=True)
    farm_id = Column(Integer, ForeignKey("farms.id"), nullable=False)
    image_date = Column(Date, nullable=False)
    zone_code = Column(String(10), nullable=False)
    predicted = Column(String(20), nullable=False)  # the app's level at the time of the report
    seen = Column(String(10), nullable=False)  # healthy or weak
    cause = Column(String(20), nullable=False, default="")
    note = Column(String(300), nullable=False, default="")
    visited_on = Column(Date, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    farm = relationship("Farm")


class Zone(Base):
    __tablename__ = "zones"
    id = Column(Integer, primary_key=True, index=True)
    farm_id = Column(Integer, ForeignKey("farms.id"), nullable=False)
    code = Column(String(10), nullable=False)
    geometry_geojson = Column(Text, nullable=False)
    area_ha = Column(Float, nullable=False)
    farm = relationship("Farm", back_populates="zones")
    stats = relationship("ZoneStat", back_populates="zone", cascade="all, delete-orphan")
    stress_results = relationship("StressResult", back_populates="zone", cascade="all, delete-orphan")


class Acquisition(Base):
    __tablename__ = "acquisitions"
    id = Column(Integer, primary_key=True, index=True)
    farm_id = Column(Integer, ForeignKey("farms.id"), nullable=False)
    scene_id = Column(String(200), nullable=False)
    acquisition_date = Column(DateTime, nullable=True)
    cloud_cover = Column(Float, nullable=True)
    status = Column(String(20), nullable=False, default="PENDING")
    outcome = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    farm = relationship("Farm", back_populates="acquisitions")
    observations = relationship("Observation", back_populates="acquisition")


class Observation(Base):
    __tablename__ = "observations"
    id = Column(Integer, primary_key=True, index=True)
    farm_id = Column(Integer, ForeignKey("farms.id"), nullable=False)
    acquisition_id = Column(Integer, ForeignKey("acquisitions.id"), nullable=False)
    ndvi_raster_path = Column(String(500), nullable=True)
    ndwi_raster_path = Column(String(500), nullable=True)
    valid_pixel_ratio = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    farm = relationship("Farm", back_populates="observations")
    acquisition = relationship("Acquisition", back_populates="observations")
    zone_stats = relationship("ZoneStat", back_populates="observation", cascade="all, delete-orphan")
    stress_results = relationship("StressResult", back_populates="observation", cascade="all, delete-orphan")


class ZoneStat(Base):
    __tablename__ = "zone_stats"
    id = Column(Integer, primary_key=True, index=True)
    zone_id = Column(Integer, ForeignKey("zones.id"), nullable=False)
    observation_id = Column(Integer, ForeignKey("observations.id"), nullable=False)
    index_type = Column(String(10), nullable=False)
    mean = Column(Float, nullable=True)
    median = Column(Float, nullable=True)
    std = Column(Float, nullable=True)
    min = Column(Float, nullable=True)
    max = Column(Float, nullable=True)
    valid_pixel_ratio = Column(Float, nullable=True)
    zone = relationship("Zone", back_populates="stats")
    observation = relationship("Observation", back_populates="zone_stats")


class StressResult(Base):
    __tablename__ = "stress_results"
    id = Column(Integer, primary_key=True, index=True)
    zone_id = Column(Integer, ForeignKey("zones.id"), nullable=False)
    observation_id = Column(Integer, ForeignKey("observations.id"), nullable=False)
    index_type = Column(String(10), nullable=False)
    z_score = Column(Float, nullable=True)
    relative_deviation = Column(Float, nullable=True)
    is_anomalous = Column(Boolean, default=False)
    severity = Column(String(20), nullable=False, default="UNDETERMINED")
    method = Column(String(50), nullable=False, default="RULE_BASED_FALLBACK")
    zone = relationship("Zone", back_populates="stress_results")
    observation = relationship("Observation", back_populates="stress_results")
