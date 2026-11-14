"""Общие хелперы для Include/Script калькуляторов OsEngine."""
from __future__ import annotations

from typing import Any, Callable

from impulse_platform.indicators.core import closes, highs, lows, times, line_result

CalcFn = Callable[..., dict[str, Any]]

def _momentum(values: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    for i in range(length, n):
        out[i] = values[i] - values[i - length]
    return out

def _roc(values: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    for i in range(length, n):
        if values[i - length] == 0:
            continue
        out[i] = 100.0 * (values[i] - values[i - length]) / values[i - length]
    return out

def _linreg(values: list[float], length: int) -> list[float | None]:
    """Значение линейной регрессии на конце окна."""
    n = len(values)
    out: list[float | None] = [None] * n
    if length < 2:
        return out
    xs = list(range(length))
    x_mean = (length - 1) / 2.0
    denom = sum((x - x_mean) ** 2 for x in xs) or 1.0
    for i in range(length - 1, n):
        window = values[i - length + 1 : i + 1]
        y_mean = sum(window) / length
        slope = sum((xs[j] - x_mean) * (window[j] - y_mean) for j in range(length)) / denom
        intercept = y_mean - slope * x_mean
        out[i] = intercept + slope * (length - 1)
    return out

def _zigzag(h: list[float], l: list[float], deviation: float = 5.0) -> list[float | None]:
    """Упрощённый ZigZag по % отклонению от экстремума."""
    n = len(h)
    out: list[float | None] = [None] * n
    if n < 3:
        return out
    last_pivot = (h[0] + l[0]) / 2
    last_dir = 0  # 1 up, -1 down
    last_i = 0
    for i in range(1, n):
        mid = (h[i] + l[i]) / 2
        change = 100.0 * (mid - last_pivot) / last_pivot if last_pivot else 0
        if last_dir >= 0 and change <= -deviation:
            out[last_i] = last_pivot
            last_pivot = l[i]
            last_dir = -1
            last_i = i
        elif last_dir <= 0 and change >= deviation:
            out[last_i] = last_pivot
            last_pivot = h[i]
            last_dir = 1
            last_i = i
        else:
            if last_dir > 0 and h[i] > last_pivot:
                last_pivot = h[i]
                last_i = i
            elif last_dir < 0 and l[i] < last_pivot:
                last_pivot = l[i]
                last_i = i
    out[last_i] = last_pivot
    # соединяем соседние pivots линией (fill forward между точками)
    pivots = [(i, v) for i, v in enumerate(out) if v is not None]
    filled: list[float | None] = [None] * n
    for a, b in zip(pivots, pivots[1:]):
        i0, v0 = a
        i1, v1 = b
        for i in range(i0, i1 + 1):
            t = (i - i0) / max(1, i1 - i0)
            filled[i] = v0 + (v1 - v0) * t
    return filled

def _alias(fn: CalcFn, new_id: str) -> CalcFn:
    def wrapped(candles: list[Candle], **kw: Any) -> dict[str, Any]:
        r = fn(candles, **kw)
        r["id"] = new_id
        return r
    wrapped.__name__ = f"alias_{new_id}"
    return wrapped

def _zigzag_on(source_fn: CalcFn, new_id: str) -> CalcFn:
    """ZigZag поверх другой серии (берём value как mid)."""
    def wrapped(candles: list[Candle], **kw: Any) -> dict[str, Any]:
        base = source_fn(candles, **kw)
        ts = times(candles)
        # если есть линии — берём первую
        lines = base.get("lines") or {}
        if not lines:
            return {"id": new_id, "pane": "main", "lines": {}, "markers": [], "params": {}}
        first = next(iter(lines.values()))
        by_t = {p["time"]: p["value"] for p in first}
        vals = [by_t.get(t, closes(candles)[i]) for i, t in enumerate(ts)]
        # zigzag по synthetic high/low = value
        zz = _zigzag(vals, vals, 5.0)
        return line_result(new_id, "main", ts, {"zz": zz})
    return wrapped
