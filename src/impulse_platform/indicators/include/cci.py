"""Include-индикатор OsEngine: cci. Один файл — один индикатор."""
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

def calc_cci(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    tp = hlc3(candles)
    ts = times(candles)
    mid = sma(tp, length)
    out: list[float | None] = [None] * len(tp)
    for i in range(length - 1, len(tp)):
        mean = mid[i]
        if mean is None:
            continue
        md = sum(abs(tp[i - length + 1 + j] - mean) for j in range(length)) / length
        out[i] = (tp[i] - mean) / (0.015 * md) if md else 0.0
    return line_result("cci", "sub", ts, {"cci": out}, {"length": length})


INDICATOR_ID = "cci"
calc = calc_cci
