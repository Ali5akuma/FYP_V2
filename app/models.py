import datetime
from sqlalchemy import (
    Column, Integer, String, Float, DateTime, Text, Boolean, ForeignKey, Enum,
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
