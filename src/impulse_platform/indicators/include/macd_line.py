"""Include-индикатор OsEngine: macd_line. Один файл — один индикатор."""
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

from impulse_platform.indicators.osengine import calc_macd

def calc_macd_line(candles: list[Candle], fast: int = 12, slow: int = 26, signal: int = 9) -> dict[str, Any]:
    r = calc_macd(candles, fast, slow, signal)
    r["id"] = "macd_line"
    # только macd+signal без hist акцент
    return r


INDICATOR_ID = "macd_line"
calc = calc_macd_line
