"""Include-индикатор OsEngine: ao. Один файл — один индикатор."""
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

def calc_ao(candles: list[Candle]) -> dict[str, Any]:
    mid = hl2(candles)
    ts = times(candles)
    fast = sma(mid, 5)
    slow = sma(mid, 34)
    ao: list[float | None] = [None] * len(mid)
    for i in range(len(mid)):
        if fast[i] is not None and slow[i] is not None:
            ao[i] = fast[i] - slow[i]  # type: ignore[operator]
    return line_result("ao", "sub", ts, {"ao": ao})


INDICATOR_ID = "ao"
calc = calc_ao
