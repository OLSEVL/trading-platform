"""Include-индикатор OsEngine: volume. Один файл — один индикатор."""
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

def calc_volume(candles: list[Candle]) -> dict[str, Any]:
    ts = times(candles)
    vals: list[float | None] = list(volumes(candles))  # type: ignore[arg-type]
    return line_result("volume", "sub", ts, {"volume": vals})


INDICATOR_ID = "volume"
calc = calc_volume
