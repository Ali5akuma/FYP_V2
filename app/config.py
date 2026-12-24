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
    DEFAULT_SEARCH_DAYS: int = 30  # how far back the "Check crop health" button looks
    MIN_CLEAR_RATIO: float = 0.70  # share of the field itself that must be free of cloud

    # Automatic checks, run by a background thread inside the app (app/services/scheduler.py).
    AUTO_ANALYSIS_ENABLED: bool = True
    BACKFILL_DAYS: int = 90
    DAILY_CHECK_HOUR_UTC: int = 3  # 08:00 in Pakistan
    DAILY_LOOKBACK_DAYS: int = 14  # pictures can be published days after they are taken
    RETRY_HOURS: tuple = (1, 6, 24)  # waits after a failure; then the picture is given up

    # Alert e-mails. Shares are of the field area under moderate or high stress.
    ALERT_START_SHARE: float = 0.20
    ALERT_WORSE_BY: float = 0.20
    ALERT_CLEAR_SHARE: float = 0.10
    # Pictures in a row that must show the stress. Thin haze that the cloud map misses can
    # make one picture look bad. 1 alerts sooner, but with more false alarms.
    ALERT_CONFIRM_PICTURES: int = 2
    ALERT_MAX_AGE_DAYS: int = 3  # an alert not sent by then is dropped, not sent late
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""  # empty: alerts are recorded but not sent
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""  # defaults to SMTP_USER
    PUBLIC_URL: str = ""  # e.g. https://crop.example.org, for the link in alerts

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
