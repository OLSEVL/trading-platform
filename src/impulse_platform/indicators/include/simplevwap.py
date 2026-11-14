"""Include-индикатор OsEngine: simplevwap. Один файл — один индикатор."""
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

def calc_simple_vwap(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    ts = times(candles)
    return line_result("simplevwap", "main", ts, {"vwap": vwma(hlc3(candles), volumes(candles), length)}, {"length": length})


INDICATOR_ID = "simplevwap"
calc = calc_simple_vwap
