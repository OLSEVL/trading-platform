from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="IMPULSE_", extra="ignore")

    # 0.0.0.0 — слушать все интерфейсы (LAN: http://192.168.1.139:8090/)
    # Локально только: IMPULSE_HOST=127.0.0.1
    host: str = "0.0.0.0"
    port: int = 8090
    db_path: str = str(ROOT / "data" / "platform.sqlite")
    # Feather-архив свечей (между рестартами и кругами скана)
    candles_dir: str = str(ROOT / "data" / "candles")
    # Сколько баров держим в RAM/feather на символ
    candles_maxlen: int = 2000


def get_settings() -> AppSettings:
    return AppSettings()
