"""Include-индикатор OsEngine: moving_average. Один файл — один индикатор."""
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

from impulse_platform.indicators.osengine import calc_sma

def calc_moving_average(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    r = calc_sma(candles, length)
    r["id"] = "moving_average"
    return r


INDICATOR_ID = "moving_average"
calc = calc_moving_average
