"""Include-индикатор OsEngine: cmo. Один файл — один индикатор."""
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

def calc_cmo(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    c = closes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    for i in range(length, len(c)):
        up = down = 0.0
        for j in range(i - length + 1, i + 1):
            d = c[j] - c[j - 1]
            if d > 0:
                up += d
            else:
                down -= d
        s = up + down
        out[i] = 100.0 * (up - down) / s if s else 0.0
    return line_result("cmo", "sub", ts, {"cmo": out}, {"length": length})


INDICATOR_ID = "cmo"
calc = calc_cmo
