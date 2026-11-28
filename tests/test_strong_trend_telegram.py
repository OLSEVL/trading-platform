"""Smoke-тесты порта StrongTrendTelegramStrategy (platform #16)."""

from __future__ import annotations

from impulse_platform.strategies.strong_trend_telegram import analyze_strong_trend_telegram


def _bull_streak(n: int, start: float = 1.1, step: float = 0.0005) -> list[dict]:
    candles = []
    price = start
    for i in range(n):
        o = price
        c = price + step
        candles.append(
            {
                "time": 1000 + i * 60,
                "open": o,
                "high": c + 0.0001,
                "low": o - 0.0001,
                "close": c,
                "volume": 1.0,
            }
        )
        price = c
    return candles


def test_detects_six_bullish_strict():
    closed = _bull_streak(6)
    r = analyze_strong_trend_telegram(
        "BTCUSDT",
        closed,
        cfg={"streak_len": 6, "candle_strictness": "strict"},
    )
    assert r["paper"] is not None
    assert r["paper"].side == "long"
    assert r["paper"].strategy_id == "strong_trend_telegram"


def test_rejects_mixed_streak():
    closed = _bull_streak(5)
    p = closed[-1]["close"]
    closed.append(
        {
            "time": 1300,
            "open": p,
            "high": p,
            "low": p - 0.0005,
            "close": p - 0.0004,
            "volume": 1.0,
        }
    )
    r = analyze_strong_trend_telegram(
        "BTCUSDT",
        closed,
        cfg={"streak_len": 6, "candle_strictness": "strict"},
    )
    assert r["paper"] is None


def test_with_doji_allows_flat():
    closed = _bull_streak(5, step=0.0004)
    p = closed[-1]["close"]
    closed.append(
        {
            "time": 1300,
            "open": p,
            "high": p + 0.0001,
            "low": p - 0.0001,
            "close": p,  # doji
            "volume": 1.0,
        }
    )
    r = analyze_strong_trend_telegram(
        "BTCUSDT",
        closed,
        cfg={"streak_len": 6, "candle_strictness": "with_doji"},
    )
    assert r["paper"] is not None
    assert r["paper"].side == "long"


def test_min_body_ratio_filters_doji_heavy():
    # Тонкие тела → avg body/range низкий
    candles = []
    price = 1.1
    for i in range(6):
        o = price
        c = price + 0.00001
        candles.append(
            {
                "time": 1000 + i * 60,
                "open": o,
                "high": o + 0.001,
                "low": o - 0.001,
                "close": c,
                "volume": 1.0,
            }
        )
        price = c
    r = analyze_strong_trend_telegram(
        "ETHUSDT",
        candles,
        cfg={
            "streak_len": 6,
            "candle_strictness": "strict",
            "min_body_to_range_ratio": 0.4,
        },
    )
    assert r["paper"] is None


def test_bot16_defaults_streak5_with_doji():
    closed = _bull_streak(5, step=0.0008)
    r = analyze_strong_trend_telegram(
        "SOLUSDT",
        closed,
        cfg={
            "streak_len": 5,
            "candle_strictness": "with_doji",
            "min_body_to_range_ratio": 0.4,
        },
    )
    assert r["paper"] is not None
    assert r["features"]["streak_len"] == 5
