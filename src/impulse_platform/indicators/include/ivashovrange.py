"""Include-индикатор OsEngine: ivashovrange. Один файл — один индикатор."""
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

def calc_ivashov_range(candles: list[Candle], length: int = 100, ma: int = 20) -> dict[str, Any]:
    tr = true_range(candles)
    ts = times(candles)
    raw = sma(tr, length)
    smooth = sma([v if v is not None else 0.0 for v in raw], ma)
    return line_result("ivashovrange", "sub", ts, {"range": smooth}, {"length": length, "ma": ma})


INDICATOR_ID = "ivashovrange"
calc = calc_ivashov_range
