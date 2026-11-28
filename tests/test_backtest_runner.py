"""Параллельный прогон пар: CPU/I/O не должны идти строго по одной."""

from __future__ import annotations

import time

from impulse_platform.backtest.runner import make_analyze, run_symbols
from impulse_platform.domain import BotRecord, BotSettings, BotRiskSettings


def _bars(n: int = 30) -> list[dict]:
    out = []
    p = 100.0
    for i in range(n):
        o, c = p, p + 0.4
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


def _bot() -> BotRecord:
    return BotRecord(
        id="bt-speed",
        settings=BotSettings(
            name="st",
            strategy="strong_trend_telegram",
            timeframe="1",
            risk=BotRiskSettings(stake_usdt=10, leverage=1, sl_percent=50, tp_percent=50),
            strong_trend_telegram={"streak_len": 5, "candle_strictness": "strict"},
        ),
    )


def test_parallel_faster_than_sequential_when_load_is_slow():
    bars = _bars()
    from_ts, to_ts = bars[0]["time"], bars[-1]["time"]
    symbols = [f"S{i}USDT" for i in range(8)]

    def load_bars(sym: str, tf: str, a: int, b: int):
        time.sleep(0.05)
        return bars

    t0 = time.perf_counter()
    run_symbols(_bot(), load_bars, symbols=symbols, from_ts=from_ts, to_ts=to_ts, workers=1)
    seq = time.perf_counter() - t0

    t1 = time.perf_counter()
    run_symbols(_bot(), load_bars, symbols=symbols, from_ts=from_ts, to_ts=to_ts, workers=8)
    par = time.perf_counter() - t1

    # 8×50ms sequential ≈ 0.4s; parallel должен быть заметно короче.
    assert par < seq * 0.7
    assert par < 0.25


def test_one_bad_symbol_does_not_abort():
    bars = _bars()

    def load_bars(sym: str, tf: str, a: int, b: int):
        if sym == "BADUSDT":
            raise RuntimeError("boom")
        return bars

    trades, summary = run_symbols(
        _bot(),
        load_bars,
        symbols=["BTCUSDT", "BADUSDT", "ETHUSDT"],
        from_ts=bars[0]["time"],
        to_ts=bars[-1]["time"],
        workers=3,
    )
    assert summary["trades"] >= 1
    assert trades


def test_strong_level_lookback_covers_min_closed_bars():
    bot = BotRecord(
        id="sl",
        settings=BotSettings(
            strategy="strong_level",
            timeframe="1",
            strong_level={"min_closed_bars": 200},
        ),
    )
    _fn, warmup, lookback = make_analyze(bot)
    assert warmup >= 200
    assert lookback >= 200


def test_strong_level_replay_passes_enough_bars():
    """analyze должен видеть ≥200 закрытых M1, иначе 0 сделок и ложный completed."""
    bot = BotRecord(
        id="sl",
        settings=BotSettings(strategy="strong_level", timeframe="1", strong_level={"min_closed_bars": 200}),
    )
    seen: list[int] = []
    orig_fn, warmup, lookback = make_analyze(bot)

    def spy(symbol, closed, partial, **kw):
        seen.append(len(closed))
        return {"alerts": [], "paper": None}

    bars = _bars(500)
    from_ts, to_ts = bars[400]["time"], bars[-1]["time"]

    def load_bars(sym, tf, a, b):
        if tf != "1":
            return bars
        return bars

    # Подмена analyze через bot всё равно зовёт orig — прогоняем replay напрямую.
    from impulse_platform.backtest.engine import replay_bars

    replay_bars(
        "BTCUSDT",
        bars,
        analyze_fn=spy,
        risk=bot.settings.risk,
        bar_seconds=60,
        from_ts=from_ts,
        to_ts=to_ts,
        warmup=warmup,
        lookback=lookback,
        max_open=1,
        one_per_symbol=True,
    )
    assert seen
    assert min(seen) >= 200
