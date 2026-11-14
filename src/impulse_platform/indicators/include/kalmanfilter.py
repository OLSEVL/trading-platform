"""Include-индикатор OsEngine: kalmanfilter. Один файл — один индикатор."""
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

def calc_kalman(candles: list[Candle], process: float = 0.01, measure: float = 1.0) -> dict[str, Any]:
    c = closes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    if not c:
        return line_result("kalmanfilter", "main", ts, {"kalman": out})
    x = c[0]
    p = 1.0
    for i, z in enumerate(c):
        p += process
        k = p / (p + measure)
        x = x + k * (z - x)
        p = (1 - k) * p
        out[i] = x
    return line_result("kalmanfilter", "main", ts, {"kalman": out})


INDICATOR_ID = "kalmanfilter"
calc = calc_kalman
