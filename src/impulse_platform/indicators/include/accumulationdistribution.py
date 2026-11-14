"""Include-индикатор OsEngine: accumulationdistribution. Один файл — один индикатор."""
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

def calc_ad(candles: list[Candle]) -> dict[str, Any]:
    h, l, c, v = highs(candles), lows(candles), closes(candles), volumes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    acc = 0.0
    for i in range(len(c)):
        if h[i] == l[i]:
            mfm = 0.0
        else:
            mfm = ((c[i] - l[i]) - (h[i] - c[i])) / (h[i] - l[i])
        acc += mfm * v[i]
        out[i] = acc
    return line_result("accumulationdistribution", "sub", ts, {"ad": out})


INDICATOR_ID = "accumulationdistribution"
calc = calc_ad
