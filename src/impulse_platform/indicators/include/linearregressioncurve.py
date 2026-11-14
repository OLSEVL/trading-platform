"""Include-индикатор OsEngine: linearregressioncurve. Один файл — один индикатор."""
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

from impulse_platform.indicators.include._helpers import _linreg

def calc_linreg_curve(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    ts = times(candles)
    return line_result("linearregressioncurve", "main", ts, {"linreg": _linreg(closes(candles), length)}, {"length": length})


INDICATOR_ID = "linearregressioncurve"
calc = calc_linreg_curve
