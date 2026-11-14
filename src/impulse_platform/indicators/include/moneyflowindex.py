"""Include-индикатор OsEngine: moneyflowindex. Один файл — один индикатор."""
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

def calc_mfi(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    tp = hlc3(candles)
    v = volumes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(tp)
    for i in range(length, len(tp)):
        pos = neg = 0.0
        for j in range(i - length + 1, i + 1):
            mf = tp[j] * v[j]
            if tp[j] > tp[j - 1]:
                pos += mf
            elif tp[j] < tp[j - 1]:
                neg += mf
        out[i] = 100.0 - (100.0 / (1.0 + pos / neg)) if neg else 100.0
    return line_result("moneyflowindex", "sub", ts, {"mfi": out}, {"length": length})


INDICATOR_ID = "moneyflowindex"
calc = calc_mfi
