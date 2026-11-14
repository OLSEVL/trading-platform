"""Include-индикатор OsEngine: force_index. Один файл — один индикатор."""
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

def calc_force_index(candles: list[Candle], length: int = 13) -> dict[str, Any]:
    c, v = closes(candles), volumes(candles)
    ts = times(candles)
    raw = [0.0] * len(c)
    for i in range(1, len(c)):
        raw[i] = (c[i] - c[i - 1]) * v[i]
    return line_result("force_index", "sub", ts, {"fi": ema(raw, length)}, {"length": length})


INDICATOR_ID = "force_index"
calc = calc_force_index
