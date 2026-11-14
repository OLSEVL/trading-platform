"""Include-индикатор OsEngine: vwap. Один файл — один индикатор."""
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

def calc_vwap(candles: list[Candle]) -> dict[str, Any]:
    """Session VWAP упрощённо: cumulative typical*vol / vol с начала серии."""
    tp = hlc3(candles)
    v = volumes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(tp)
    num = den = 0.0
    for i in range(len(tp)):
        num += tp[i] * v[i]
        den += v[i]
        out[i] = num / den if den else tp[i]
    return line_result("vwap", "main", ts, {"vwap": out})


INDICATOR_ID = "vwap"
calc = calc_vwap
