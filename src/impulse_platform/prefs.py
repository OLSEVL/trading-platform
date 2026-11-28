"""Общие настройки платформы (не бота): глубина истории свечей и т.п."""

from __future__ import annotations

from typing import Any

# Сколько суток OHLCV держим на диске по умолчанию (все ТФ, обрезка по time).
HISTORY_DAYS_DEFAULT = 30
HISTORY_DAYS_MIN = 1
HISTORY_DAYS_MAX = 90
# M1: 1440 баров/сутки — верхняя граница maxlen файла.
M1_BARS_PER_DAY = 1440


def archive_maxlen_for_days(days: int) -> int:
    """Максимум баров в feather-файле (запас под M1 за N суток)."""
    d = max(HISTORY_DAYS_MIN, int(days))
    return d * M1_BARS_PER_DAY


def normalize_platform_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Валидация JSON из platform_settings.settings_json."""
    src = raw if isinstance(raw, dict) else {}
    try:
        days = int(src.get("history_days", HISTORY_DAYS_DEFAULT))
    except (TypeError, ValueError):
        days = HISTORY_DAYS_DEFAULT
    days = max(HISTORY_DAYS_MIN, min(HISTORY_DAYS_MAX, days))
    return {
        "history_days": days,
        "archive_maxlen": archive_maxlen_for_days(days),
    }


def apply_to_archive(archive, prefs: dict[str, Any]) -> None:
    """Проставить maxlen/history_days живому FeatherCandleArchive (без рестарта)."""
    p = normalize_platform_settings(prefs)
    archive.maxlen = int(p["archive_maxlen"])
    archive.history_days = int(p["history_days"])
