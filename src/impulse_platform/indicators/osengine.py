"""Порт популярных индикаторов из OsEngine Scripts/Indicators (логика совпадает с C#)."""

from __future__ import annotations

from typing import Any

from impulse_platform.indicators.core import (
    Candle,
    atr,
    closes,
    ema,
    highs,
    lows,
    series_points,
    sma,
    stdev,
    times,
    wma,
)


def calc_sma(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    ts = times(candles)
    vals = sma(closes(candles), length)
    return {"id": "sma", "pane": "main", "lines": {"sma": series_points(ts, vals)}, "params": {"length": length}}


def calc_ema(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    ts = times(candles)
    vals = ema(closes(candles), length)
    return {"id": "ema", "pane": "main", "lines": {"ema": series_points(ts, vals)}, "params": {"length": length}}


def calc_bollinger(candles: list[Candle], length: int = 20, mult: float = 2.0) -> dict[str, Any]:
    """Bollinger из OsEngine: mid=SMA, ±k*stdev."""
    ts = times(candles)
    c = closes(candles)
    mid = sma(c, length)
    sd = stdev(c, length)
    upper: list[float | None] = [None] * len(c)
    lower: list[float | None] = [None] * len(c)
    for i in range(len(c)):
        if mid[i] is None or sd[i] is None:
            continue
        upper[i] = mid[i] + mult * sd[i]  # type: ignore[operator]
        lower[i] = mid[i] - mult * sd[i]  # type: ignore[operator]
    return {
        "id": "bollinger",
        "pane": "main",
        "lines": {
            "mid": series_points(ts, mid),
            "upper": series_points(ts, upper),
            "lower": series_points(ts, lower),
        },
        "params": {"length": length, "mult": mult},
    }


def calc_rsi(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    """RSI Wilder — как в OsEngine Rsi.cs."""
    c = closes(candles)
    ts = times(candles)
    n = len(c)
    out: list[float | None] = [None] * n
    if n <= length:
        return {"id": "rsi", "pane": "sub", "lines": {"rsi": []}, "params": {"length": length}}
    gains = 0.0
    losses = 0.0
    for i in range(1, length + 1):
        d = c[i] - c[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    avg_gain = gains / length
    avg_loss = losses / length
    rs = avg_gain / avg_loss if avg_loss > 0 else 100.0
    out[length] = 100.0 - (100.0 / (1.0 + rs))
    for i in range(length + 1, n):
        d = c[i] - c[i - 1]
        gain = d if d > 0 else 0.0
        loss = -d if d < 0 else 0.0
        avg_gain = (avg_gain * (length - 1) + gain) / length
        avg_loss = (avg_loss * (length - 1) + loss) / length
        rs = avg_gain / avg_loss if avg_loss > 0 else 100.0
        out[i] = 100.0 - (100.0 / (1.0 + rs))
    return {"id": "rsi", "pane": "sub", "lines": {"rsi": series_points(ts, out)}, "params": {"length": length}}


def calc_macd(
    candles: list[Candle],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> dict[str, Any]:
    """MACD OsEngine: EMA(fast)-EMA(slow), signal=EMA(macd), hist=macd-signal."""
    ts = times(candles)
    c = closes(candles)
    ef = ema(c, fast)
    es = ema(c, slow)
    macd_line: list[float | None] = [None] * len(c)
    for i in range(len(c)):
        if ef[i] is None or es[i] is None:
            continue
        macd_line[i] = ef[i] - es[i]  # type: ignore[operator]
    # signal EMA по готовым macd значениям (пропуски в начале)
    # берём только определённые точки для seed
    first_i = next((i for i, v in enumerate(macd_line) if v is not None), None)
    sig: list[float | None] = [None] * len(c)
    hist: list[float | None] = [None] * len(c)
    if first_i is not None:
        vals = [macd_line[i] for i in range(first_i, len(c)) if macd_line[i] is not None]
        # упрощённо: EMA по полной macd_line с None→пропуск через последовательный fill
        filled = [v if v is not None else 0.0 for v in macd_line]
        # корректнее: стартуем EMA с первого валидного окна
        k = 2.0 / (signal + 1)
        start = first_i + slow  # достаточно данных
        if start < len(c):
            window = [macd_line[i] for i in range(first_i, min(first_i + signal, len(c))) if macd_line[i] is not None]
            if len(window) >= signal:
                seed = sum(window[:signal]) / signal
                idx = first_i + signal - 1
                sig[idx] = seed
                prev = seed
                for i in range(idx + 1, len(c)):
                    if macd_line[i] is None:
                        continue
                    prev = macd_line[i] * k + prev * (1 - k)  # type: ignore[operator]
                    sig[i] = prev
            else:
                # fallback: EMA по filled с slow
                e = ema(filled, signal)
                for i in range(len(c)):
                    if macd_line[i] is not None and e[i] is not None:
                        sig[i] = e[i]
        for i in range(len(c)):
            if macd_line[i] is not None and sig[i] is not None:
                hist[i] = macd_line[i] - sig[i]  # type: ignore[operator]
    return {
        "id": "macd",
        "pane": "sub",
        "lines": {
            "macd": series_points(ts, macd_line),
            "signal": series_points(ts, sig),
            "hist": series_points(ts, hist),
        },
        "params": {"fast": fast, "slow": slow, "signal": signal},
    }


def calc_atr(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    ts = times(candles)
    vals = atr(candles, length)
    return {"id": "atr", "pane": "sub", "lines": {"atr": series_points(ts, vals)}, "params": {"length": length}}


def calc_stochastic(
    candles: list[Candle],
    k_period: int = 14,
    d_period: int = 3,
) -> dict[str, Any]:
    """Stochastic %K / %D — OsEngine Stochastic."""
    h, l, c = highs(candles), lows(candles), closes(candles)
    ts = times(candles)
    n = len(c)
    k_line: list[float | None] = [None] * n
    for i in range(k_period - 1, n):
        hh = max(h[i - k_period + 1 : i + 1])
        ll = min(l[i - k_period + 1 : i + 1])
        if hh == ll:
            k_line[i] = 50.0
        else:
            k_line[i] = 100.0 * (c[i] - ll) / (hh - ll)
    # %D = SMA(%K)
    d_vals_raw = [v if v is not None else 0.0 for v in k_line]
    d_sma = sma(d_vals_raw, d_period)
    d_line: list[float | None] = [None] * n
    for i in range(n):
        if k_line[i] is None:
            continue
        d_line[i] = d_sma[i]
    return {
        "id": "stochastic",
        "pane": "sub",
        "lines": {"k": series_points(ts, k_line), "d": series_points(ts, d_line)},
        "params": {"k": k_period, "d": d_period},
    }


def calc_hma(candles: list[Candle], length: int = 55) -> dict[str, Any]:
    """Hull Moving Average — OsEngine HullMovingAverage / HMA."""
    c = closes(candles)
    ts = times(candles)
    half = max(1, length // 2)
    sqrt_n = max(1, int(length**0.5))
    wma_half = wma(c, half)
    wma_full = wma(c, length)
    raw: list[float] = []
    for i in range(len(c)):
        if wma_half[i] is None or wma_full[i] is None:
            raw.append(0.0)
        else:
            raw.append(2.0 * wma_half[i] - wma_full[i])  # type: ignore[operator]
    # HMA = WMA(raw, sqrt(length)), но raw имеет нули в начале — считаем с offset
    hma_vals = wma(raw, sqrt_n)
    # обнуляем до накопления length
    for i in range(min(length, len(hma_vals))):
        if i < length - 1:
            hma_vals[i] = None
    return {"id": "hma", "pane": "main", "lines": {"hma": series_points(ts, hma_vals)}, "params": {"length": length}}


def calc_supertrend(
    candles: list[Candle],
    atr_period: int = 10,
    multiplier: float = 3.0,
) -> dict[str, Any]:
    """SuperTrend — порт OsEngine SuperTrend_indicator.cs / Pine Supertrend."""
    ts = times(candles)
    h, l, c = highs(candles), lows(candles), closes(candles)
    atr_vals = atr(candles, atr_period)
    n = len(c)
    st: list[float | None] = [None] * n
    direction: list[int | None] = [None] * n  # 1 = uptrend (buy), -1 = down
    upper_band: list[float | None] = [None] * n
    lower_band: list[float | None] = [None] * n

    for i in range(n):
        if atr_vals[i] is None:
            continue
        mid = (h[i] + l[i]) / 2.0
        basic_upper = mid + multiplier * atr_vals[i]  # type: ignore[operator]
        basic_lower = mid - multiplier * atr_vals[i]  # type: ignore[operator]

        if i == 0 or atr_vals[i - 1] is None:
            upper_band[i] = basic_upper
            lower_band[i] = basic_lower
            direction[i] = 1
            st[i] = lower_band[i]
            continue

        # final bands
        prev_upper = upper_band[i - 1]
        prev_lower = lower_band[i - 1]
        assert prev_upper is not None and prev_lower is not None

        if basic_upper < prev_upper or c[i - 1] > prev_upper:
            upper_band[i] = basic_upper
        else:
            upper_band[i] = prev_upper

        if basic_lower > prev_lower or c[i - 1] < prev_lower:
            lower_band[i] = basic_lower
        else:
            lower_band[i] = prev_lower

        prev_dir = direction[i - 1] or 1
        if prev_dir == 1:
            if c[i] < lower_band[i]:  # type: ignore[operator]
                direction[i] = -1
            else:
                direction[i] = 1
        else:
            if c[i] > upper_band[i]:  # type: ignore[operator]
                direction[i] = 1
            else:
                direction[i] = -1

        st[i] = lower_band[i] if direction[i] == 1 else upper_band[i]

    # две линии для цвета: up/down сегменты
    up: list[float | None] = [None] * n
    down: list[float | None] = [None] * n
    for i in range(n):
        if st[i] is None:
            continue
        if direction[i] == 1:
            up[i] = st[i]
        else:
            down[i] = st[i]

    markers: list[dict[str, Any]] = []
    for i in range(1, n):
        if direction[i] is None or direction[i - 1] is None:
            continue
        if direction[i] != direction[i - 1]:
            markers.append(
                {
                    "time": ts[i],
                    "position": "belowBar" if direction[i] == 1 else "aboveBar",
                    "color": "#26a69a" if direction[i] == 1 else "#ef5350",
                    "shape": "arrowUp" if direction[i] == 1 else "arrowDown",
                    "text": "ST↑" if direction[i] == 1 else "ST↓",
                }
            )

    return {
        "id": "supertrend",
        "pane": "main",
        "lines": {"up": series_points(ts, up), "down": series_points(ts, down)},
        "markers": markers,
        "params": {"atr_period": atr_period, "multiplier": multiplier},
    }


# реестр калькуляторов OsEngine
OSE_CALC = {
    "sma": calc_sma,
    "ema": calc_ema,
    "bollinger": calc_bollinger,
    "rsi": calc_rsi,
    "macd": calc_macd,
    "atr": calc_atr,
    "stochastic": calc_stochastic,
    "hma": calc_hma,
    "supertrend": calc_supertrend,
}
