"""Include-индикатор OsEngine: adx. Один файл — один индикатор."""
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

def calc_adx(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    h, l, c = highs(candles), lows(candles), closes(candles)
    ts = times(candles)
    n = len(c)
    plus_dm = [0.0] * n
    minus_dm = [0.0] * n
    tr = true_range(candles)
    for i in range(1, n):
        up = h[i] - h[i - 1]
        down = l[i - 1] - l[i]
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
    atr_v = rma(tr, length)
    pdm = rma(plus_dm, length)
    mdm = rma(minus_dm, length)
    pdi: list[float | None] = [None] * n
    mdi: list[float | None] = [None] * n
    dx: list[float] = [0.0] * n
    for i in range(n):
        if atr_v[i] and atr_v[i] > 0 and pdm[i] is not None and mdm[i] is not None:
            pdi[i] = 100.0 * pdm[i] / atr_v[i]  # type: ignore[operator]
            mdi[i] = 100.0 * mdm[i] / atr_v[i]  # type: ignore[operator]
            s = (pdi[i] or 0) + (mdi[i] or 0)
            dx[i] = 100.0 * abs((pdi[i] or 0) - (mdi[i] or 0)) / s if s else 0.0
    adx_v = rma(dx, length)
    return line_result("adx", "sub", ts, {"adx": adx_v, "plus_di": pdi, "minus_di": mdi}, {"length": length})


INDICATOR_ID = "adx"
calc = calc_adx
