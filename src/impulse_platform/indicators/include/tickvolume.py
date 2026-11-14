"""Include-индикатор OsEngine: tickvolume. Один файл — один индикатор."""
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

from impulse_platform.indicators.include.volume import calc_volume

def calc_tick_volume(candles: list[Candle]) -> dict[str, Any]:
    """Без тиков — используем candle volume."""
    r = calc_volume(candles)
    r["id"] = "tickvolume"
    return r


INDICATOR_ID = "tickvolume"
calc = calc_tick_volume
