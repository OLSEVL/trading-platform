"""Паритетные проверки с platform ImpulseLvl1minStrategyTest (ядро)."""

from __future__ import annotations

import time

from impulse_platform.impulse.config import (
    ENTRY_SIDE_BOUNCE,
    default_impulse_config,
    merge_impulse_config,
    side_from_impulse_color,
)
from impulse_platform.impulse.evaluator import (
    candle_direction,
    find_signal,
    trimmed_mean_body,
)
from impulse_platform.impulse.strategy import analyze_bar


def bar(i: int, open_: float, high: float, low: float, close: float) -> dict:
    return {"time": 1_700_000_000 + i * 60, "open": open_, "high": high, "low": low, "close": close}


def bull(i: int, body: float = 0.0010, wick: float = 0.0002) -> dict:
    open_ = 1.0
    close = open_ + body
    return bar(i, open_, close + wick, open_ - wick, close)


def history(n: int = 120, body: float = 0.0010) -> list[dict]:
    return [bull(i, body) for i in range(n)]


def test_trimmed_mean_drops_ten_low_and_ten_high():
    candles = [bull(i, 1.0) for i in range(80)]
    candles += [bull(i, 0.1) for i in range(80, 90)]
    candles += [bull(i, 10.0) for i in range(90, 100)]
    mean = trimmed_mean_body(candles, 100, 10, 10)
    assert abs(mean - 1.0) < 1e-9


def test_doji_has_zero_direction():
    assert candle_direction({"open": 1.0, "close": 1.0}) == 0


def test_profile_without_lvl_returns_long_on_impulse():
    closed = history(120, 0.0010)
    impulse = bull(120, 0.0040, 0.0002)
    cfg = merge_impulse_config({"lvl_filter": False, "max_enabled": False})
    # Platform defaults: extra N=1×3.5, structure N=1×3.0 → 0.004/0.001=4 проходит оба
    sig = analyze_bar("BTCUSDT", closed, impulse, cfg)
    assert sig is not None
    assert sig.side == "long"
    # Порядок профилей: extra_wl (N=3) может сработать раньше extra/structure (N=1)
    assert sig.strategy_id in {"extra", "structure", "extra_wl"}


def test_entry_side_bounce_returns_short_on_bull():
    closed = history(120, 0.0010)
    impulse = bull(120, 0.0040, 0.0002)
    cfg = merge_impulse_config(
        {"lvl_filter": False, "max_enabled": False, "entry_side_mode": ENTRY_SIDE_BOUNCE}
    )
    sig = analyze_bar("BTCUSDT", closed, impulse, cfg)
    assert sig is not None
    assert sig.side == "short"
    assert sig.entry_regime == ENTRY_SIDE_BOUNCE


def test_side_from_impulse_color_perf():
    cont = default_impulse_config()
    bounce = {**cont, "entry_side_mode": ENTRY_SIDE_BOUNCE}
    t0 = time.perf_counter()
    for i in range(2000):
        side_from_impulse_color("green" if i % 2 == 0 else "red", bounce)
        side_from_impulse_color("green" if i % 2 == 0 else "red", cont)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    # Должно быть мгновенно (как PHP cheap side mapping).
    assert elapsed_ms < 50.0, f"side mapping too slow: {elapsed_ms:.2f}ms"


def test_find_signal_none_on_small_history():
    assert find_signal([bull(0)], bull(1), default_impulse_config()) is None
