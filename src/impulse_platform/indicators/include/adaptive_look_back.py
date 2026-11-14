"""Include-индикатор OsEngine: adaptive_look_back. Один файл — один индикатор."""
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

def calc_adaptive_lookback(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    """Упрощение ALB: число баров от локального экстремума."""
    h, l = highs(candles), lows(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(h)
    for i in range(length, len(h)):
        hh = max(range(i - length + 1, i + 1), key=lambda j: h[j])
        ll = min(range(i - length + 1, i + 1), key=lambda j: l[j])
        out[i] = float(abs(hh - ll))
    return line_result("adaptive_look_back", "sub", ts, {"alb": out}, {"length": length})


INDICATOR_ID = "adaptive_look_back"
calc = calc_adaptive_lookback
