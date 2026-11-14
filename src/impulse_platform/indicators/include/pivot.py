"""Include-индикатор OsEngine: pivot. Один файл — один индикатор."""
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

def calc_pivot(candles: list[Candle]) -> dict[str, Any]:
    """Classic daily-like pivot по предыдущей свече (упрощение для любого ТФ)."""
    h, l, c = highs(candles), lows(candles), closes(candles)
    ts = times(candles)
    p = r1 = s1 = [None] * len(c)  # type: ignore[var-annotated]
    p = [None] * len(c)
    r1 = [None] * len(c)
    s1 = [None] * len(c)
    r2 = [None] * len(c)
    s2 = [None] * len(c)
    for i in range(1, len(c)):
        pp = (h[i - 1] + l[i - 1] + c[i - 1]) / 3.0
        p[i] = pp
        r1[i] = 2 * pp - l[i - 1]
        s1[i] = 2 * pp - h[i - 1]
        r2[i] = pp + (h[i - 1] - l[i - 1])
        s2[i] = pp - (h[i - 1] - l[i - 1])
    return line_result("pivot", "main", ts, {"p": p, "r1": r1, "s1": s1, "r2": r2, "s2": s2})


INDICATOR_ID = "pivot"
calc = calc_pivot
