"""Replay Strong Trend: серия бычьих свечей → long → выход SL/TP или end_of_data."""

from __future__ import annotations

from impulse_platform.backtest.engine import build_summary, replay_bars
from impulse_platform.domain import BotRiskSettings
from impulse_platform.strategies.strong_trend_telegram import analyze_strong_trend_telegram


def _bull(n: int, start: float = 100.0) -> list[dict]:
    out = []
    p = start
    for i in range(n):
        o, c = p, p + 0.5
        out.append(
            {
                "time": 1_700_000_000 + i * 60,
                "open": o,
                "high": c + 0.05,
                "low": o - 0.05,
                "close": c,
                "volume": 1.0,
            }
        )
        p = c
    return out


def test_strong_trend_replay_opens_long():
    bars = _bull(40)
    # Широкий SL, узкий TP — на бычьем тренде ожидаем tp или end_of_data (без max_hold).
    risk = BotRiskSettings(stake_usdt=10, leverage=1, sl_percent=50, tp_percent=50)

    def fn(symbol, closed, partial, **kw):
        return analyze_strong_trend_telegram(
            symbol, closed, partial, cfg={"streak_len": 5, "candle_strictness": "strict"}
        )

    trades = replay_bars(
        "BTCUSDT",
        bars,
        analyze_fn=fn,
        risk=risk,
        bar_seconds=60,
        from_ts=bars[0]["time"],
        to_ts=bars[-1]["time"],
        warmup=10,
        max_open=1,
        one_per_symbol=True,
    )
    assert trades
    assert trades[0]["side"] == "long"
    assert trades[0]["exit_reason"] in ("tp", "sl", "end_of_data")
    assert trades[0]["exit_reason"] != "max_hold"
    s = build_summary(trades)
    assert s["trades"] == len(trades)
    assert s["pnl_usdt"] is not None


def test_replay_deducts_round_trip_fee():
    """Сделка несёт pnl_usdt = gross − 2×taker×qty×entry."""
    bars = _bull(40)
    risk = BotRiskSettings(
        stake_usdt=10, leverage=1, sl_percent=50, tp_percent=50, taker_fee_rate=0.001
    )

    def fn(symbol, closed, partial, **kw):
        return analyze_strong_trend_telegram(
            symbol, closed, partial, cfg={"streak_len": 5, "candle_strictness": "strict"}
        )

    trades = replay_bars(
        "BTCUSDT", bars, analyze_fn=fn, risk=risk, bar_seconds=60,
        from_ts=bars[0]["time"], to_ts=bars[-1]["time"], warmup=10,
        max_open=1, one_per_symbol=True,
    )
    assert trades
    t = trades[0]
    expected_fee = 2 * 0.001 * float(t["qty"]) * float(t["entry_price"])
    assert abs(t["fee_usdt"] - expected_fee) < 1e-4
    assert abs((t["gross_pnl_usdt"] - t["pnl_usdt"]) - t["fee_usdt"]) < 1e-4
    assert t["pnl_usdt"] < t["gross_pnl_usdt"]


def test_build_summary_net_and_fees():
    """build_summary суммирует нетто-pnl, gross и fee раздельно."""
    trades = [
        {"entry_ts": 1, "exit_ts": 2, "pnl_usdt": -0.01, "gross_pnl_usdt": 0.10, "fee_usdt": 0.11},
        {"entry_ts": 3, "exit_ts": 4, "pnl_usdt": -0.61, "gross_pnl_usdt": -0.50, "fee_usdt": 0.11},
    ]
    s = build_summary(trades)
    assert s["pnl_usdt"] == -0.62
    assert s["gross_pnl_usdt"] == -0.4
    assert s["fee_usdt"] == 0.22
    assert s["wins"] == 0 and s["losses"] == 2
    assert s["winrate"] == 0.0


def test_lookback_window_still_opens_long():
    """analyze видит только хвост — streak не требует всей истории."""
    bars = _bull(40)
    risk = BotRiskSettings(stake_usdt=10, leverage=1, sl_percent=50, tp_percent=50)

    def fn(symbol, closed, partial, **kw):
        return analyze_strong_trend_telegram(
            symbol, closed, partial, cfg={"streak_len": 5, "candle_strictness": "strict"}
        )

    trades = replay_bars(
        "BTCUSDT",
        bars,
        analyze_fn=fn,
        risk=risk,
        bar_seconds=60,
        from_ts=bars[0]["time"],
        to_ts=bars[-1]["time"],
        warmup=10,
        lookback=12,
        max_open=1,
        one_per_symbol=True,
    )
    assert trades
    assert trades[0]["side"] == "long"
