"""Базовые серии: SMA / EMA / WMA / RMA / ATR / каналы — как в OsEngine."""

from __future__ import annotations

from typing import Any

Candle = dict[str, Any]


def _f(c: Candle, key: str) -> float:
    return float(c.get(key) or 0)


def closes(candles: list[Candle]) -> list[float]:
    return [_f(c, "close") for c in candles]


def opens(candles: list[Candle]) -> list[float]:
    return [_f(c, "open") for c in candles]


def highs(candles: list[Candle]) -> list[float]:
    return [_f(c, "high") for c in candles]


def lows(candles: list[Candle]) -> list[float]:
    return [_f(c, "low") for c in candles]


def volumes(candles: list[Candle]) -> list[float]:
    return [_f(c, "volume") for c in candles]


def times(candles: list[Candle]) -> list[int]:
    return [int(c.get("time") or 0) for c in candles]


def hl2(candles: list[Candle]) -> list[float]:
    return [(_f(c, "high") + _f(c, "low")) / 2.0 for c in candles]


def hlc3(candles: list[Candle]) -> list[float]:
    return [(_f(c, "high") + _f(c, "low") + _f(c, "close")) / 3.0 for c in candles]


def sma(values: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if length < 1:
        return out
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= length:
            s -= values[i - length]
        if i >= length - 1:
            out[i] = s / length
    return out


def ema(values: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if length < 1 or n == 0 or n < length:
        return out
    k = 2.0 / (length + 1)
    seed = sum(values[:length]) / length
    out[length - 1] = seed
    prev = seed
    for i in range(length, n):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rma(values: list[float], length: int) -> list[float | None]:
    """Wilder / RMA / Ssma в OsEngine."""
    n = len(values)
    out: list[float | None] = [None] * n
    if length < 1 or n < length:
        return out
    seed = sum(values[:length]) / length
    out[length - 1] = seed
    prev = seed
    for i in range(length, n):
        prev = (prev * (length - 1) + values[i]) / length
        out[i] = prev
    return out


def wma(values: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if length < 1:
        return out
    denom = length * (length + 1) / 2.0
    for i in range(length - 1, n):
        s = 0.0
        for j in range(length):
            s += values[i - length + 1 + j] * (j + 1)
        out[i] = s / denom
    return out


def vwma(values: list[float], vols: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if length < 1:
        return out
    for i in range(length - 1, n):
        num = sum(values[i - length + 1 + j] * vols[i - length + 1 + j] for j in range(length))
        den = sum(vols[i - length + 1 + j] for j in range(length))
        out[i] = num / den if den else None
    return out


def true_range(candles: list[Candle]) -> list[float]:
    out: list[float] = []
    prev_close = None
    for c in candles:
        h, l, cl = _f(c, "high"), _f(c, "low"), _f(c, "close")
        if prev_close is None:
            out.append(h - l)
        else:
            out.append(max(h - l, abs(h - prev_close), abs(l - prev_close)))
        prev_close = cl
    return out


def atr(candles: list[Candle], length: int = 14) -> list[float | None]:
    return rma(true_range(candles), length)


def stdev(values: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if length < 2:
        return out
    for i in range(length - 1, n):
        window = values[i - length + 1 : i + 1]
        mean = sum(window) / length
        var = sum((x - mean) ** 2 for x in window) / length
        out[i] = var**0.5
    return out


def highest(values: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    for i in range(length - 1, n):
        out[i] = max(values[i - length + 1 : i + 1])
    return out


def lowest(values: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    for i in range(length - 1, n):
        out[i] = min(values[i - length + 1 : i + 1])
    return out


def series_points(ts: list[int], values: list[float | None]) -> list[dict[str, Any]]:
    """LWC line series: [{time, value}, ...] без None."""
    out: list[dict[str, Any]] = []
    for t, v in zip(ts, values):
        if v is None or t <= 0:
            continue
        if not (v == v):  # NaN
            continue
        out.append({"time": t, "value": float(v)})
    return out


def line_result(
    iid: str,
    pane: str,
    ts: list[int],
    lines: dict[str, list[float | None]],
    params: dict[str, Any] | None = None,
    markers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": iid,
        "pane": pane,
        "lines": {k: series_points(ts, v) for k, v in lines.items()},
        "markers": markers or [],
        "params": params or {},
    }
