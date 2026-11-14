"""Include-индикатор OsEngine: fractal. Один файл — один индикатор."""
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

def calc_fractal(candles: list[Candle]) -> dict[str, Any]:
    h, l = highs(candles), lows(candles)
    ts = times(candles)
    markers: list[dict[str, Any]] = []
    for i in range(2, len(h) - 2):
        if h[i] > h[i - 1] and h[i] > h[i - 2] and h[i] > h[i + 1] and h[i] > h[i + 2]:
            markers.append({"time": ts[i], "position": "aboveBar", "color": "#ef5350", "shape": "arrowDown", "text": "F"})
        if l[i] < l[i - 1] and l[i] < l[i - 2] and l[i] < l[i + 1] and l[i] < l[i + 2]:
            markers.append({"time": ts[i], "position": "belowBar", "color": "#26a69a", "shape": "arrowUp", "text": "F"})
    return {"id": "fractal", "pane": "main", "lines": {}, "markers": markers[-60:], "params": {}}


INDICATOR_ID = "fractal"
calc = calc_fractal
