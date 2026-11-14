"""Include-индикатор OsEngine: onbalancevolume. Один файл — один индикатор."""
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

def calc_obv(candles: list[Candle]) -> dict[str, Any]:
    c, v = closes(candles), volumes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    acc = 0.0
    for i in range(len(c)):
        if i == 0:
            out[i] = 0.0
            continue
        if c[i] > c[i - 1]:
            acc += v[i]
        elif c[i] < c[i - 1]:
            acc -= v[i]
        out[i] = acc
    return line_result("onbalancevolume", "sub", ts, {"obv": out})


INDICATOR_ID = "onbalancevolume"
calc = calc_obv
