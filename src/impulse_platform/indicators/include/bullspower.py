"""Include-индикатор OsEngine: bullspower. Один файл — один индикатор."""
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

def calc_bulls_power(candles: list[Candle], length: int = 13) -> dict[str, Any]:
    e = ema(closes(candles), length)
    ts = times(candles)
    h = highs(candles)
    out: list[float | None] = [None] * len(h)
    for i in range(len(h)):
        if e[i] is not None:
            out[i] = h[i] - e[i]  # type: ignore[operator]
    return line_result("bullspower", "sub", ts, {"bulls": out}, {"length": length})


INDICATOR_ID = "bullspower"
calc = calc_bulls_power
