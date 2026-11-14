"""Include-индикатор OsEngine: parabolic_sar. Один файл — один индикатор."""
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

def calc_parabolic_sar(candles: list[Candle], step: float = 0.02, max_af: float = 0.2) -> dict[str, Any]:
    h, l, c = highs(candles), lows(candles), closes(candles)
    ts = times(candles)
    n = len(c)
    out: list[float | None] = [None] * n
    if n < 2:
        return line_result("parabolic_sar", "main", ts, {"sar": out})
    bull = True
    af = step
    ep = h[0]
    sar = l[0]
    for i in range(1, n):
        prev = sar
        sar = prev + af * (ep - prev)
        if bull:
            sar = min(sar, l[i - 1], l[i - 2] if i >= 2 else l[i - 1])
            if l[i] < sar:
                bull = False
                sar = ep
                ep = l[i]
                af = step
            else:
                if h[i] > ep:
                    ep = h[i]
                    af = min(af + step, max_af)
        else:
            sar = max(sar, h[i - 1], h[i - 2] if i >= 2 else h[i - 1])
            if h[i] > sar:
                bull = True
                sar = ep
                ep = h[i]
                af = step
            else:
                if l[i] < ep:
                    ep = l[i]
                    af = min(af + step, max_af)
        out[i] = sar
    return line_result("parabolic_sar", "main", ts, {"sar": out}, {"step": step, "max_af": max_af})


INDICATOR_ID = "parabolic_sar"
calc = calc_parabolic_sar
