"""Include-индикатор OsEngine: price_oscillator. Один файл — один индикатор."""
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

def calc_price_osc(candles: list[Candle], fast: int = 12, slow: int = 26) -> dict[str, Any]:
    c = closes(candles)
    ts = times(candles)
    f, s = ema(c, fast), ema(c, slow)
    out: list[float | None] = [None] * len(c)
    for i in range(len(c)):
        if f[i] is not None and s[i]:
            out[i] = 100.0 * (f[i] - s[i]) / s[i]  # type: ignore[operator]
    return line_result("price_oscillator", "sub", ts, {"po": out}, {"fast": fast, "slow": slow})


INDICATOR_ID = "price_oscillator"
calc = calc_price_osc
