"""Include-индикатор OsEngine: trix. Один файл — один индикатор."""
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

def calc_trix(candles: list[Candle], length: int = 18) -> dict[str, Any]:
    c = closes(candles)
    ts = times(candles)
    e1 = ema(c, length)
    e1f = [v if v is not None else 0.0 for v in e1]
    e2 = ema(e1f, length)
    e2f = [v if v is not None else 0.0 for v in e2]
    e3 = ema(e2f, length)
    out: list[float | None] = [None] * len(c)
    for i in range(1, len(c)):
        if e3[i] is None or e3[i - 1] in (None, 0):
            continue
        out[i] = 100.0 * (e3[i] - e3[i - 1]) / e3[i - 1]  # type: ignore[operator]
    return line_result("trix", "sub", ts, {"trix": out}, {"length": length})


INDICATOR_ID = "trix"
calc = calc_trix
