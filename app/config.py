from pydantic_settings import BaseSettings
from pathlib import Path
import secrets
from pydantic import Field


class Settings(BaseSettings):
    APP_NAME: str = "Crop Pulse"
    SECRET_KEY: str = Field(default_factory=lambda: secrets.token_urlsafe(48), min_length=32)
    COOKIE_SECURE: bool = False
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    DATABASE_URL: str = "sqlite:///./data/croppulse.db"
    RASTER_DIR: Path = Path("data/rasters")

    STAC_API_URL: str = "https://planetarycomputer.microsoft.com/api/stac/v1"
    SENTINEL_COLLECTION: str = "sentinel-2-l2a"
    DEFAULT_SEARCH_DAYS: int = 30
    MAX_SEARCH_DAYS: int = 90
    MAX_CLOUD_COVER: int = 20

    WEATHER_API_URL: str = "https://api.open-meteo.com/v1/forecast"
    WEATHER_TIMEOUT_SECONDS: float = 8.0
    WEATHER_CACHE_MINUTES: int = 30

    # Place names from OpenStreetMap. Leave the URL empty to switch lookups off.
    # The user agent must identify your app; change it before going public.
    GEOCODER_URL: str = "https://nominatim.openstreetmap.org/reverse"
    GEOCODER_USER_AGENT: str = "field-weather-panel/1.0"
    GEOCODER_TIMEOUT_SECONDS: float = 8.0
    # Search by village or city name (Photon, built on OpenStreetMap). Empty switches it off.
    PLACE_SEARCH_URL: str = "https://photon.komoot.io/api/"

    # Checks that a boundary is farmland before analysing it.
    LAND_CHECK_ENABLED: bool = True
    LAND_CHECK_TIMEOUT_SECONDS: float = 15.0

    ZONE_CELL_SIZE_M: float = 100.0
    MIN_ZONE_AREA_HA: float = 0.05

    MIN_BASELINE_SAMPLES: int = 3
    Z_SCORE_THRESHOLD: float = -1.5
    RELATIVE_DEVIATION_THRESHOLD: float = -0.15
    BASELINE_STD_FLOOR: float = 0.02

    MIN_FARM_AREA_HA: float = 1.0
    MAX_FARM_AREA_HA: float = 1000.0

    class Config:
        env_file = ".env"


settings = Settings()
settings.RASTER_DIR.mkdir(parents=True, exist_ok=True)
