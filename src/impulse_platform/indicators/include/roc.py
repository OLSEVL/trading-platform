"""Include-индикатор OsEngine: roc. Один файл — один индикатор."""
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

from impulse_platform.indicators.include._helpers import _roc

def calc_roc(candles: list[Candle], length: int = 12) -> dict[str, Any]:
    ts = times(candles)
    return line_result("roc", "sub", ts, {"roc": _roc(closes(candles), length)}, {"length": length})


INDICATOR_ID = "roc"
calc = calc_roc
