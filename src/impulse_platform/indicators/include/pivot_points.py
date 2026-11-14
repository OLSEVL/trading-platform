"""Include-индикатор OsEngine: pivot_points. Один файл — один индикатор."""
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

from impulse_platform.indicators.include.pivot import calc_pivot

def calc_pivot_points(candles: list[Candle]) -> dict[str, Any]:
    r = calc_pivot(candles)
    r["id"] = "pivot_points"
    return r


INDICATOR_ID = "pivot_points"
calc = calc_pivot_points
