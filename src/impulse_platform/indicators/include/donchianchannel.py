"""Include-индикатор OsEngine: donchianchannel. Один файл — один индикатор."""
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

def calc_donchian(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    h, l = highs(candles), lows(candles)
    ts = times(candles)
    up = highest(h, length)
    lo = lowest(l, length)
    mid: list[float | None] = [None] * len(h)
    for i in range(len(h)):
        if up[i] is not None and lo[i] is not None:
            mid[i] = (up[i] + lo[i]) / 2  # type: ignore[operator]
    return line_result("donchianchannel", "main", ts, {"upper": up, "lower": lo, "mid": mid}, {"length": length})


INDICATOR_ID = "donchianchannel"
calc = calc_donchian
