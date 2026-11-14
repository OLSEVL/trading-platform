"""Include-индикатор OsEngine: stochastic_rsi. Один файл — один индикатор."""
from __future__ import annotations

from typing import Any

from impulse_platform.indicators.core import (
    Candle,
    atr,
    closes,
    ema,
    highest,
    highs,
    hl2,
    hlc3,
    line_result,
    lowest,
    lows,
    opens,
    rma,
    series_points,
    sma,
    stdev,
    times,
    true_range,
    volumes,
    vwma,
    wma,
)

from impulse_platform.indicators.osengine import calc_rsi

def calc_stoch_rsi(candles: list[Candle], rsi_len: int = 14, stoch_len: int = 14) -> dict[str, Any]:
    rsi = calc_rsi(candles, rsi_len)
    # восстановим rsi series
    pts = {p["time"]: p["value"] for p in rsi["lines"]["rsi"]}
    ts = times(candles)
    vals = [pts.get(t) for t in ts]
    out: list[float | None] = [None] * len(ts)
    for i in range(stoch_len - 1, len(ts)):
        window = [v for v in vals[i - stoch_len + 1 : i + 1] if v is not None]
        if len(window) < stoch_len or vals[i] is None:
            continue
        lo, hi = min(window), max(window)
        out[i] = 100.0 * (vals[i] - lo) / (hi - lo) if hi != lo else 50.0  # type: ignore[operator]
    return line_result("stochastic_rsi", "sub", ts, {"stoch_rsi": out}, {"rsi_len": rsi_len, "stoch_len": stoch_len})


INDICATOR_ID = "stochastic_rsi"
calc = calc_stoch_rsi
