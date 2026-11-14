"""Include-индикатор OsEngine: volume_oscillator. Один файл — один индикатор."""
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

def calc_volume_osc(candles: list[Candle], fast: int = 5, slow: int = 10) -> dict[str, Any]:
    v = volumes(candles)
    ts = times(candles)
    f, s = ema(v, fast), ema(v, slow)
    out: list[float | None] = [None] * len(v)
    for i in range(len(v)):
        if f[i] is not None and s[i]:
            out[i] = 100.0 * (f[i] - s[i]) / s[i]  # type: ignore[operator]
    return line_result("volume_oscillator", "sub", ts, {"vo": out}, {"fast": fast, "slow": slow})


INDICATOR_ID = "volume_oscillator"
calc = calc_volume_osc
