"""Конфиг Impulse LVL 1m — дефолты как platform ImpulseLvl1minConfig::defaultProfiles()."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

VERSION = "impulse_lvl_1min_v1"
ENTRY_SIDE_CONTINUATION = "continuation"
ENTRY_SIDE_BOUNCE = "bounce"
DEFAULT_HISTORY_BARS = 100
TRIM_LOW_COUNT = 10
TRIM_HIGH_COUNT = 10
DEFAULT_TIMEFRAME_SEC = 60


def default_profiles() -> list[dict[str, Any]]:
    """
    Профили как на старой platform UI: одно candle_count (N) + один multiplier.
    Evaluator через profile_multipliers() сводит это к {N: multiplier}.
    """
    return [
        {
            "id": "extra_wl",
            "enabled": True,
            "label": "сильный",
            "emoji": "⚪",
            "candle_count": 3,
            "multiplier": 4.75,
            "filter_enabled": True,
        },
        {
            "id": "extra",
            "enabled": True,
            "label": "обычный",
            "emoji": "🟢",
            "candle_count": 1,
            "multiplier": 3.50,
            "filter_enabled": True,
        },
        {
            "id": "extreme",
            "enabled": True,
            "label": "частый",
            "emoji": "🟡",
            "candle_count": 3,
            "multiplier": 4.25,
            "filter_enabled": True,
        },
        {
            "id": "structure",
            "enabled": True,
            "label": "мягкий",
            "emoji": "🟣",
            "candle_count": 1,
            "multiplier": 3.00,
            "filter_enabled": True,
        },
    ]


def default_level_settings() -> dict[str, dict[str, Any]]:
    return {
        "1": {
            "pivot_left": 3,
            "pivot_right": 3,
            "zone_mode": "body_to_wick",
            "wick_tip_fraction": 0.0,
            "distance_body_multiplier": 0.03,
        },
        "5": {
            "pivot_left": 2,
            "pivot_right": 2,
            "zone_mode": "wick_tip",
            "wick_tip_fraction": 0.10,
            "distance_body_multiplier": 0.03,
        },
        "15": {
            "pivot_left": 1,
            "pivot_right": 1,
            "zone_mode": "wick_tip",
            "wick_tip_fraction": 0.07,
            "distance_body_multiplier": 0.03,
        },
        "30": {
            "pivot_left": 1,
            "pivot_right": 1,
            "zone_mode": "wick_tip",
            "wick_tip_fraction": 0.07,
            "distance_body_multiplier": 0.03,
        },
    }


def default_impulse_config() -> dict[str, Any]:
    return {
        "count": 400,
        "timeframe_sec": DEFAULT_TIMEFRAME_SEC,
        "lvl_filter": True,
        "entry_side_mode": ENTRY_SIDE_CONTINUATION,
        "max_enabled": True,
        "max_only_longest": True,
        "overlay_forming_htf": True,
        # live = формирующаяся свеча; closed = только закрытые (как бэктест)
        "signal_timing": "live",
        "eval_prev_candle": True,
        "live_candle_wick_signals": False,
        "send_all_bar_alerts": True,
        "occupancy_blocks_alerts": False,
        "occupancy_blocks_paper": True,
        "occupancy_scope": "instrument",  # instrument | bot
        "paper_prefer_live": True,
        "scan_interval_sec": 2,
        "min_confidence": 0.0,
        "history_period": DEFAULT_HISTORY_BARS,
        "trim_low_count": TRIM_LOW_COUNT,
        "trim_high_count": TRIM_HIGH_COUNT,
        "max_percent_default": 120.0,
        "max_percent_series": {1: 110.0, 2: 130.0},
        "level_settings": default_level_settings(),
        "m5_take": 80,
        "m15_take": 60,
        "m30_take": 40,
        "profiles": default_profiles(),
        "version": VERSION,
    }


def merge_impulse_config(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = default_impulse_config()
    if not overrides:
        return cfg
    merged = deepcopy(cfg)
    for key, value in overrides.items():
        if key == "profiles" and isinstance(value, list) and value:
            merged[key] = value
        elif key == "level_settings" and isinstance(value, dict):
            base = merged.get("level_settings", {})
            base.update(value)
            merged[key] = base
        else:
            merged[key] = value
    return merged


def flag(config: dict[str, Any], key: str, default: bool = True) -> bool:
    if key not in config or config[key] is None or config[key] == "":
        return default
    value = config[key]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return int(value) != 0
    s = str(value).strip().lower()
    if s in {"0", "false", "off", "no"}:
        return False
    if s in {"1", "true", "on", "yes"}:
        return True
    return default


def history_period(config: dict[str, Any] | None = None) -> int:
    cfg = config or {}
    return max(20, min(500, int(cfg.get("history_period", DEFAULT_HISTORY_BARS))))


def trim_low_count(config: dict[str, Any] | None = None) -> int:
    cfg = config or {}
    return max(0, min(90, int(cfg.get("trim_low_count", TRIM_LOW_COUNT))))


def trim_high_count(config: dict[str, Any] | None = None) -> int:
    cfg = config or {}
    return max(0, min(90, int(cfg.get("trim_high_count", TRIM_HIGH_COUNT))))


def max_percent_for_length(n: int, config: dict[str, Any] | None = None) -> float:
    cfg = config or {}
    series = cfg.get("max_percent_series") or {}
    if n in series:
        raw = float(series[n])
    elif str(n) in series:
        raw = float(series[str(n)])
    else:
        defaults = {1: 110.0, 2: 130.0}
        raw = float(cfg.get("max_percent_default", defaults.get(n, 120.0)))
    return max(100.0, min(300.0, raw))


def enabled_profiles(config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    cfg = config or default_impulse_config()
    profiles = cfg.get("profiles") or default_profiles()
    return [p for p in profiles if bool(p.get("enabled", True))]


def profile_multipliers(profile: dict[str, Any]) -> dict[int, float]:
    """Нормализует candle_multipliers или legacy candle_count+multiplier."""
    raw = profile.get("candle_multipliers")
    out: dict[int, float] = {}
    if isinstance(raw, dict) and raw:
        for k, v in raw.items():
            out[int(k)] = float(v)
        return out
    count = int(profile.get("candle_count") or 1)
    mult = float(profile.get("multiplier") or 3.0)
    out[count] = mult
    return out


def profile_live_priority(config: dict[str, Any], profile_id: str) -> int:
    """Меньше = важнее (как platform profileLivePriority). По умолчанию — индекс в списке."""
    profiles = config.get("profiles") or default_profiles()
    for i, p in enumerate(profiles):
        if str(p.get("id")) != str(profile_id):
            continue
        if p.get("live_priority") is not None and p.get("live_priority") != "":
            return int(p["live_priority"])
        return i
    return 999


def mtf_take_map(config: dict[str, Any] | None = None) -> dict[int, int]:
    """Сколько баров HTF грузить для LVL (M1-бот: M5/M15/M30). Без S15."""
    cfg = config or {}
    return {
        5: max(20, min(300, int(cfg.get("m5_take") or 80))),
        15: max(20, min(300, int(cfg.get("m15_take") or 60))),
        30: max(10, min(200, int(cfg.get("m30_take") or 40))),
    }


def scan_interval_sec(config: dict[str, Any] | None = None) -> int:
    cfg = config or {}
    raw = int(cfg.get("scan_interval_sec") or 2)
    return max(1, min(60, raw))


def signal_timing(config: dict[str, Any] | None = None) -> str:
    raw = str((config or {}).get("signal_timing") or "live").strip().lower()
    return "closed" if raw == "closed" else "live"


def occupancy_scope(config: dict[str, Any] | None = None) -> str:
    raw = str((config or {}).get("occupancy_scope") or "instrument").strip().lower()
    return "bot" if raw == "bot" else "instrument"


def default_emoji_for_profile_id(profile_id: str) -> str:
    if profile_id == "MAX" or profile_id.startswith("MAX"):
        return ""
    return {
        "extra_wl": "⚪",
        "extra": "🟢",
        "extreme": "🟡",
        "structure": "🟣",
        "structure_no_lvl": "🟤",
    }.get(profile_id, "⚪")


def entry_side_mode(config: dict[str, Any] | None = None) -> str:
    cfg = config or {}
    raw = str(cfg.get("entry_side_mode", ENTRY_SIDE_CONTINUATION)).strip().lower()
    return ENTRY_SIDE_BOUNCE if raw == ENTRY_SIDE_BOUNCE else ENTRY_SIDE_CONTINUATION


def side_from_impulse_color(color: str, config: dict[str, Any] | None = None) -> str:
    """Возвращает long/short (не CALL/PUT) для Bybit."""
    green = str(color).lower() == "green"
    if entry_side_mode(config) == ENTRY_SIDE_BOUNCE:
        return "short" if green else "long"
    return "long" if green else "short"


def level_settings_for_tf(dashboard_tf: int, config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = config or {}
    defaults = default_level_settings()
    key = str(dashboard_tf)
    from_cfg = cfg.get("level_settings") if isinstance(cfg.get("level_settings"), dict) else {}
    row = from_cfg.get(key) or from_cfg.get(dashboard_tf) or defaults.get(key) or defaults["5"]
    mode = str(row.get("zone_mode", "body_to_wick"))
    return {
        "pivot_left": max(1, min(10, int(row.get("pivot_left", 2)))),
        "pivot_right": max(1, min(10, int(row.get("pivot_right", 2)))),
        "zone_mode": "wick_tip" if mode == "wick_tip" else "body_to_wick",
        "wick_tip_fraction": max(0.0, min(1.0, float(row.get("wick_tip_fraction", 0.0)))),
        "distance_body_multiplier": max(0.0, min(1.0, float(row.get("distance_body_multiplier", 0.03)))),
    }


def lvl_tf_ladder(config: dict[str, Any] | None = None) -> dict[int, int]:
    """dashboard TF → seconds (M1 bot)."""
    _ = config
    return {1: 60, 5: 300, 15: 900, 30: 1800}


def htf_overlay_ladder(config: dict[str, Any] | None = None) -> dict[int, int]:
    _ = config
    return {5: 300, 15: 900, 30: 1800}
