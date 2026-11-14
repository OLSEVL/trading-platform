"""Include-индикатор OsEngine: bfmfi. Один файл — один индикатор."""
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

def calc_bfmfi(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    """Market Facilitation Index ≈ (high-low)/volume."""
    h, l, v = highs(candles), lows(candles), volumes(candles)
    ts = times(candles)
    raw = [(h[i] - l[i]) / v[i] if v[i] else 0.0 for i in range(len(h))]
    return line_result("bfmfi", "sub", ts, {"mfi": sma(raw, length)}, {"length": length})


INDICATOR_ID = "bfmfi"
calc = calc_bfmfi
