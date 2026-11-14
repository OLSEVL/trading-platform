"""Include-индикатор OsEngine: ultimateoscillator. Один файл — один индикатор."""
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

def calc_ultimate(candles: list[Candle], s1: int = 7, s2: int = 14, s3: int = 28) -> dict[str, Any]:
    h, l, c = highs(candles), lows(candles), closes(candles)
    ts = times(candles)
    bp = [0.0] * len(c)
    tr = [0.0] * len(c)
    for i in range(len(c)):
        prev = c[i - 1] if i else c[i]
        bp[i] = c[i] - min(l[i], prev)
        tr[i] = max(h[i], prev) - min(l[i], prev)

    def avg(period: int, i: int) -> float:
        return sum(bp[i - period + 1 : i + 1]) / max(1e-12, sum(tr[i - period + 1 : i + 1]))

    out: list[float | None] = [None] * len(c)
    for i in range(s3 - 1, len(c)):
        out[i] = 100.0 * (4 * avg(s1, i) + 2 * avg(s2, i) + avg(s3, i)) / 7.0
    return line_result("ultimateoscillator", "sub", ts, {"uo": out})


INDICATOR_ID = "ultimateoscillator"
calc = calc_ultimate
