"""Include-индикатор OsEngine: momentum. Один файл — один индикатор."""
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

from impulse_platform.indicators.include._helpers import _momentum

def calc_momentum(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    ts = times(candles)
    return line_result("momentum", "sub", ts, {"mom": _momentum(closes(candles), length)}, {"length": length})


INDICATOR_ID = "momentum"
calc = calc_momentum
