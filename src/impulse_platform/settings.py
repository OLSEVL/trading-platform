from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="IMPULSE_", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8090
    db_path: str = str(ROOT / "data" / "platform.sqlite")


def get_settings() -> AppSettings:
    return AppSettings()
