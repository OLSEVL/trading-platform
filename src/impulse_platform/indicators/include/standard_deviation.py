"""Include-индикатор OsEngine: standard_deviation. Один файл — один индикатор."""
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

def calc_stddev(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    ts = times(candles)
    return line_result("standard_deviation", "sub", ts, {"stddev": stdev(closes(candles), length)}, {"length": length})


INDICATOR_ID = "standard_deviation"
calc = calc_stddev
