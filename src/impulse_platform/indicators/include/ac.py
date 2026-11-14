"""Include-индикатор OsEngine: ac. Один файл — один индикатор."""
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

from impulse_platform.indicators.include.ao import calc_ao

def calc_ac(candles: list[Candle]) -> dict[str, Any]:
    ao = calc_ao(candles)["lines"]["ao"]
    # AC = AO - SMA(AO,5); восстановим массив
    ts = times(candles)
    ao_vals = [p["value"] for p in ao]
    # проще пересчитать
    mid = hl2(candles)
    fast = sma(mid, 5)
    slow = sma(mid, 34)
    ao_raw: list[float] = []
    for i in range(len(mid)):
        if fast[i] is not None and slow[i] is not None:
            ao_raw.append(fast[i] - slow[i])  # type: ignore[operator]
        else:
            ao_raw.append(0.0)
    ao_sma = sma(ao_raw, 5)
    ac: list[float | None] = [None] * len(mid)
    for i in range(len(mid)):
        if ao_sma[i] is not None and i >= 33:
            ac[i] = ao_raw[i] - ao_sma[i]  # type: ignore[operator]
    return line_result("ac", "sub", ts, {"ac": ac})


INDICATOR_ID = "ac"
calc = calc_ac
