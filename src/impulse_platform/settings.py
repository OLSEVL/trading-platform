"""Настройки приложения из env / .env (префикс IMPULSE_)."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Корень репозитория (…/trading-platform): parents[0]=impulse_platform, [1]=src, [2]=repo
ROOT = Path(__file__).resolve().parents[2]


class AppSettings(BaseSettings):
    """Все поля читаются как IMPULSE_<NAME> из окружения или файла .env.

    MySQL: используйте уже существующего пользователя MySQL.
    Приложение НЕ создаёт ни пользователя, ни базу — только таблицы
    bots/signals/trades внутри указанной БД после ручного CREATE DATABASE + GRANT.
    """

    model_config = SettingsConfigDict(env_file=".env", env_prefix="IMPULSE_", extra="ignore")

    # 0.0.0.0 — слушать все интерфейсы (LAN); локально: IMPULSE_HOST=127.0.0.1
    host: str = "0.0.0.0"
    port: int = 8090

    # --- MySQL: bots / signals / trades (без хардкода учётных данных) ---
    # Заполняются только через .env / окружение. Пустые user/database → API не стартует.
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = ""
    mysql_password: str = ""
    mysql_database: str = ""

    # Каталог данных на диске (feather-архив рядом, scan_metrics)
    data_dir: str = str(ROOT / "data")

    # Feather-архив свечей (между рестартами, кругами скана и бэктестами)
    candles_dir: str = str(ROOT / "data" / "candles")
    # Горячее окно в RAM (скан / график). Не раздувать — 800 пар × N баров.
    candles_maxlen: int = 2000
    # Fallback maxlen, если БД ещё пустая. Живое значение — platform_settings.history_days.
    candles_archive_maxlen: int = 43200

    # --- OpenRouter (LLM-аналитик) ---
    # Ключ общий на процесс; модель/таймаут — в bot.settings.llm_analyst.
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_referer: str = ""
    openrouter_title: str = "Impulse Platform"
    openrouter_timeout_sec: int = 120
    openrouter_timeout_sec_max: int = 600

    def mysql_configured(self) -> bool:
        """True, если заданы минимум user + database (пароль может быть пустым у сокет-юзера)."""
        return bool(self.mysql_user.strip() and self.mysql_database.strip())


def get_settings() -> AppSettings:
    """Фабрика настроек (новый экземпляр — свежие значения env)."""
    return AppSettings()
