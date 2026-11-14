"""Include-индикатор OsEngine: envelops. Один файл — один индикатор."""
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

def calc_envelops(candles: list[Candle], length: int = 20, pct: float = 2.0) -> dict[str, Any]:
    ts = times(candles)
    mid = sma(closes(candles), length)
    up: list[float | None] = [None] * len(mid)
    lo: list[float | None] = [None] * len(mid)
    k = pct / 100.0
    for i, m in enumerate(mid):
        if m is None:
            continue
        up[i] = m * (1 + k)
        lo[i] = m * (1 - k)
    return line_result("envelops", "main", ts, {"mid": mid, "upper": up, "lower": lo}, {"length": length, "pct": pct})


INDICATOR_ID = "envelops"
calc = calc_envelops
