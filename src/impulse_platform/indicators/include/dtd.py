"""Include-индикатор OsEngine: dtd. Один файл — один индикатор."""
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

from impulse_platform.indicators.include.donchianchannel import calc_donchian

def calc_dtd_fixed(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    """Dynamic Trend Detector ≈ Donchian mid."""
    d = calc_donchian(candles, length)
    return {"id": "dtd", "pane": "main", "lines": {"dtd": d["lines"]["mid"]}, "markers": [], "params": {"length": length}}


INDICATOR_ID = "dtd"
calc = calc_dtd_fixed
