"""Include-индикатор OsEngine: verticalhorizontalfilter. Один файл — один индикатор."""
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

def calc_vhf(candles: list[Candle], length: int = 28) -> dict[str, Any]:
    c = closes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    for i in range(length, len(c)):
        hh = max(c[i - length + 1 : i + 1])
        ll = min(c[i - length + 1 : i + 1])
        denom = sum(abs(c[j] - c[j - 1]) for j in range(i - length + 1, i + 1))
        out[i] = (hh - ll) / denom if denom else 0.0
    return line_result("verticalhorizontalfilter", "sub", ts, {"vhf": out}, {"length": length})


INDICATOR_ID = "verticalhorizontalfilter"
calc = calc_vhf
