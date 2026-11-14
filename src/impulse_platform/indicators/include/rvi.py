"""Include-индикатор OsEngine: rvi. Один файл — один индикатор."""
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

def calc_rvi(candles: list[Candle], length: int = 10) -> dict[str, Any]:
    o, h, l, c = opens(candles), highs(candles), lows(candles), closes(candles)
    ts = times(candles)
    num = [0.0] * len(c)
    den = [0.0] * len(c)
    for i in range(len(c)):
        num[i] = c[i] - o[i]
        den[i] = h[i] - l[i]
    n_sma = sma(num, length)
    d_sma = sma(den, length)
    out: list[float | None] = [None] * len(c)
    for i in range(len(c)):
        if n_sma[i] is not None and d_sma[i]:
            out[i] = n_sma[i] / d_sma[i]  # type: ignore[operator]
    return line_result("rvi", "sub", ts, {"rvi": out}, {"length": length})


INDICATOR_ID = "rvi"
calc = calc_rvi
