"""Runtime settings loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://quant:quant@localhost:5434/quant"
    test_database_url: str = "postgresql+psycopg://quant:quant@localhost:5434/quant_test"
    redis_url: str = "redis://localhost:6379/0"

    api_key: str = ""
    api_auth_disabled: bool = False

    nse_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
    request_delay_seconds: float = 0.5
    raw_data_dir: Path = PROJECT_ROOT / "data" / "raw"
    config_dir: Path = PROJECT_ROOT / "config"
    snapshot_dir: Path = PROJECT_ROOT / "data" / "snapshots"
    cache_dir: Path = PROJECT_ROOT / "data" / "cache"

    risk_free_rate: float = 0.065

    def raw_dir(self) -> Path:
        path = self.raw_data_dir if self.raw_data_dir.is_absolute() else PROJECT_ROOT / self.raw_data_dir
        path.mkdir(parents=True, exist_ok=True)
        return path


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def universe_config() -> dict:
    with open(get_settings().config_dir / "universe.yaml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)
