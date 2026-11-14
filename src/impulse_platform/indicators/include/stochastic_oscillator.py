"""Include-индикатор OsEngine: stochastic_oscillator. Один файл — один индикатор."""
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

from impulse_platform.indicators.osengine import calc_stochastic

# Реэкспорт — реализация в osengine.py; отдельный файл для Include-каталога.
__all__ = ["calc_stochastic", "INDICATOR_ID", "calc"]
INDICATOR_ID = "stochastic_oscillator"
calc = calc_stochastic
