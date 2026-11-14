"""Include-индикатор OsEngine: williams_range. Один файл — один индикатор."""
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

def calc_williams(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    h, l, c = highs(candles), lows(candles), closes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    for i in range(length - 1, len(c)):
        hh = max(h[i - length + 1 : i + 1])
        ll = min(l[i - length + 1 : i + 1])
        out[i] = -100.0 * (hh - c[i]) / (hh - ll) if hh != ll else -50.0
    return line_result("williams_range", "sub", ts, {"wr": out}, {"length": length})


INDICATOR_ID = "williams_range"
calc = calc_williams
