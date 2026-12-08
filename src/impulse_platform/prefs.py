"""Общие настройки платформы (не бота): глубина истории свечей, UI и т.п."""

from __future__ import annotations

from typing import Any

# Сколько суток OHLCV держим на диске по умолчанию (все ТФ, обрезка по time).
HISTORY_DAYS_DEFAULT = 30
HISTORY_DAYS_MIN = 1
HISTORY_DAYS_MAX = 90
# M1: 1440 баров/сутки — верхняя граница maxlen файла.
M1_BARS_PER_DAY = 1440

# Базовый размер шрифта UI (px) → CSS :root/body через --ui-font-size.
UI_FONT_SIZE_DEFAULT = 16
UI_FONT_SIZE_MIN = 12
UI_FONT_SIZE_MAX = 22

# Сайдбар котировок: показывать колонки Спрос / Объём / Предл.
QUOTES_SHOW_VOLUME_COLUMNS_DEFAULT = True
# Сортировка списка: bid=bid_size (объём спроса), ask=ask_size (объём предложения).
QUOTES_SORT_COLUMNS = frozenset({"", "bid", "ask"})
QUOTES_SORT_DIRECTIONS = frozenset({"asc", "desc"})
QUOTES_SORT_COLUMN_DEFAULT = ""
QUOTES_SORT_DIRECTION_DEFAULT = "desc"
# Стакан справа на графике (/ и /bots/{id}).
UI_SHOW_ORDERBOOK_DEFAULT = True


def archive_maxlen_for_days(days: int) -> int:
    """Максимум баров в feather-файле (запас под M1 за N суток)."""
    d = max(HISTORY_DAYS_MIN, int(days))
    return d * M1_BARS_PER_DAY


def _as_bool(val: Any, default: bool) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off"):
            return False
    return default


def normalize_platform_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Валидация JSON из platform_settings.settings_json."""
    src = raw if isinstance(raw, dict) else {}
    try:
        days = int(src.get("history_days", HISTORY_DAYS_DEFAULT))
    except (TypeError, ValueError):
        days = HISTORY_DAYS_DEFAULT
    days = max(HISTORY_DAYS_MIN, min(HISTORY_DAYS_MAX, days))
    try:
        font_px = int(src.get("ui_font_size_px", UI_FONT_SIZE_DEFAULT))
    except (TypeError, ValueError):
        font_px = UI_FONT_SIZE_DEFAULT
    font_px = max(UI_FONT_SIZE_MIN, min(UI_FONT_SIZE_MAX, font_px))
    show_vol = _as_bool(
        src.get("quotes_show_volume_columns", QUOTES_SHOW_VOLUME_COLUMNS_DEFAULT),
        QUOTES_SHOW_VOLUME_COLUMNS_DEFAULT,
    )
    show_book = _as_bool(
        src.get("ui_show_orderbook", UI_SHOW_ORDERBOOK_DEFAULT),
        UI_SHOW_ORDERBOOK_DEFAULT,
    )
    sort_col = str(src.get("quotes_sort_column", QUOTES_SORT_COLUMN_DEFAULT) or "").lower()
    if sort_col not in QUOTES_SORT_COLUMNS:
        sort_col = QUOTES_SORT_COLUMN_DEFAULT
    sort_dir = str(src.get("quotes_sort_direction", QUOTES_SORT_DIRECTION_DEFAULT) or "").lower()
    if sort_dir not in QUOTES_SORT_DIRECTIONS:
        sort_dir = QUOTES_SORT_DIRECTION_DEFAULT
    return {
        "history_days": days,
        "archive_maxlen": archive_maxlen_for_days(days),
        # Пиксели базового rem-корня; клиент пишет на documentElement.
        "ui_font_size_px": font_px,
        "quotes_show_volume_columns": show_vol,
        "quotes_sort_column": sort_col,
        "quotes_sort_direction": sort_dir,
        "ui_show_orderbook": show_book,
    }


def apply_to_archive(archive, prefs: dict[str, Any]) -> None:
    """Проставить maxlen/history_days живому FeatherCandleArchive (без рестарта)."""
    p = normalize_platform_settings(prefs)
    archive.maxlen = int(p["archive_maxlen"])
    archive.history_days = int(p["history_days"])
