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
