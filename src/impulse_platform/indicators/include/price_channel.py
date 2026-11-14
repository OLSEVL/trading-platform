"""Include-индикатор OsEngine: price_channel. Один файл — один индикатор."""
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

from impulse_platform.indicators.include.donchianchannel import calc_donchian

def calc_price_channel(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    return calc_donchian(candles, length) | {"id": "price_channel"}


INDICATOR_ID = "price_channel"
calc = calc_price_channel
