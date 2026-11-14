"""Include-индикатор OsEngine: efficiency_ratio. Один файл — один индикатор."""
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

def calc_efficiency_ratio(candles: list[Candle], length: int = 10) -> dict[str, Any]:
    c = closes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    for i in range(length, len(c)):
        change = abs(c[i] - c[i - length])
        volatility = sum(abs(c[j] - c[j - 1]) for j in range(i - length + 1, i + 1))
        out[i] = change / volatility if volatility else 0.0
    return line_result("efficiency_ratio", "sub", ts, {"er": out}, {"length": length})


INDICATOR_ID = "efficiency_ratio"
calc = calc_efficiency_ratio
