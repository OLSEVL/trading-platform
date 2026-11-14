"""Include-индикатор OsEngine: alligator. Один файл — один индикатор."""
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

def calc_alligator(candles: list[Candle]) -> dict[str, Any]:
    """Alligator: jaw=SMMA13 shift8, teeth=SMMA8 shift5, lips=SMMA5 shift3."""
    mid = hl2(candles)
    ts = times(candles)

    def smma_shift(length: int, shift: int) -> list[float | None]:
        base = rma(mid, length)
        out: list[float | None] = [None] * len(mid)
        for i in range(len(mid)):
            j = i - shift
            if j >= 0:
                out[i] = base[j]
        return out

    return line_result(
        "alligator",
        "main",
        ts,
        {"jaw": smma_shift(13, 8), "teeth": smma_shift(8, 5), "lips": smma_shift(5, 3)},
    )


INDICATOR_ID = "alligator"
calc = calc_alligator
