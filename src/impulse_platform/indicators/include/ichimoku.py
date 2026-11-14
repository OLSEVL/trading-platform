"""Include-индикатор OsEngine: ichimoku. Один файл — один индикатор."""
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

def calc_ichimoku(
    candles: list[Candle],
    tenkan: int = 9,
    kijun: int = 26,
    senkou: int = 52,
) -> dict[str, Any]:
    h, l = highs(candles), lows(candles)
    ts = times(candles)
    n = len(h)

    def mid_hl(length: int) -> list[float | None]:
        out: list[float | None] = [None] * n
        for i in range(length - 1, n):
            out[i] = (max(h[i - length + 1 : i + 1]) + min(l[i - length + 1 : i + 1])) / 2
        return out

    ten = mid_hl(tenkan)
    kij = mid_hl(kijun)
    span_a: list[float | None] = [None] * n
    for i in range(n):
        if ten[i] is not None and kij[i] is not None:
            span_a[i] = (ten[i] + kij[i]) / 2  # type: ignore[operator]
    span_b = mid_hl(senkou)
    # shift cloud forward by kijun (упрощённо без будущих баров — рисуем без сдвига)
    chikou: list[float | None] = [None] * n
    c = closes(candles)
    for i in range(kijun, n):
        chikou[i - kijun] = c[i]
    return line_result(
        "ichimoku",
        "main",
        ts,
        {"tenkan": ten, "kijun": kij, "span_a": span_a, "span_b": span_b, "chikou": chikou},
        {"tenkan": tenkan, "kijun": kijun, "senkou": senkou},
    )


INDICATOR_ID = "ichimoku"
calc = calc_ichimoku
