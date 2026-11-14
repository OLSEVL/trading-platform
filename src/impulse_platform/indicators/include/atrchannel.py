"""Include-индикатор OsEngine: atrchannel. Один файл — один индикатор."""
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

def calc_atr_channel(candles: list[Candle], length: int = 14, mult: float = 2.0) -> dict[str, Any]:
    ts = times(candles)
    mid = ema(closes(candles), length)
    a = atr(candles, length)
    up: list[float | None] = [None] * len(mid)
    lo: list[float | None] = [None] * len(mid)
    for i in range(len(mid)):
        if mid[i] is None or a[i] is None:
            continue
        up[i] = mid[i] + mult * a[i]  # type: ignore[operator]
        lo[i] = mid[i] - mult * a[i]  # type: ignore[operator]
    return line_result("atrchannel", "main", ts, {"mid": mid, "upper": up, "lower": lo}, {"length": length, "mult": mult})


INDICATOR_ID = "atrchannel"
calc = calc_atr_channel
