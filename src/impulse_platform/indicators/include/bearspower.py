"""Include-индикатор OsEngine: bearspower. Один файл — один индикатор."""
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

def calc_bears_power(candles: list[Candle], length: int = 13) -> dict[str, Any]:
    e = ema(closes(candles), length)
    ts = times(candles)
    l = lows(candles)
    out: list[float | None] = [None] * len(l)
    for i in range(len(l)):
        if e[i] is not None:
            out[i] = l[i] - e[i]  # type: ignore[operator]
    return line_result("bearspower", "sub", ts, {"bears": out}, {"length": length})


INDICATOR_ID = "bearspower"
calc = calc_bears_power
