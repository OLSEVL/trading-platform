"""Один хранимый ряд — закрытые M1. Старшие ТФ из него собираются, не пишутся отдельно.

Живая минута остаётся последним баром в RAM и на диск не попадает, пока не закроется.
Дыра между соседними минутами — окно для фонового догона Bybit, не для клика по графику.
"""

from __future__ import annotations

import time
from typing import Any

from impulse_platform.domain import Candle

# Хвост, в котором ищем пропуски. Хватает на окно графика (140) с запасом.
HEAL_LOOKBACK = 500
# Хвост старше двух минут считаем оборванным: сокет эти бары уже не пришлёт.
HEAL_STALE_SEC = 120


def _as_row(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        return item
    return {
        "time": int(item.time),
        "open": float(item.open),
        "high": float(item.high),
        "low": float(item.low),
        "close": float(item.close),
        "volume": float(getattr(item, "volume", 0) or 0),
    }


def closed_for_archive(series: list[Any], timeframe: str, now: float | None = None) -> list[Any]:
    """Убрать формирующуюся M1 перед записью feather.

    Пока бар открыт, его time совпадает с текущей минутой. На диске остаются
    только уже закрытые минуты. После закрытия time бара меньше новой минуты,
    и следующий flush его сохраняет.
    """
    if str(timeframe) != "1" or not series:
        return series
    now_i = int(time.time() if now is None else now)
    open_minute = (now_i // 60) * 60
    last = series[-1]
    last_t = int(last["time"] if isinstance(last, dict) else last.time)
    if last_t >= open_minute:
        return series[:-1]
    return series


def aggregate_rows(rows: list[Any], tf_sec: int) -> list[dict[str, Any]]:
    """Сложить M1 в бакеты tf_sec. Пустой вход — пустой ряд."""
    from impulse_platform.impulse.levels import aggregate_m1_to_tf

    if not rows or tf_sec <= 60:
        return [_as_row(r) for r in rows]
    return aggregate_m1_to_tf([_as_row(r) for r in rows], int(tf_sec))


def aggregate_candles(series: list[Any], tf_sec: int) -> list[Candle]:
    """То же сложение, но моделями Candle — для сканера, который читает .time."""
    out: list[Candle] = []
    for row in aggregate_rows(series, tf_sec):
        out.append(
            Candle(
                time=int(row["time"]),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row.get("volume") or 0),
            )
        )
    return out


def heal_window(
    times: list[int],
    now: int,
    bar_sec: int = 60,
    stale_sec: int = HEAL_STALE_SEC,
    lookback: int = HEAL_LOOKBACK,
) -> tuple[int, int] | None:
    """Интервал [from, to), который надо добрать REST, или None если ряд цел.

    Смотрим только хвост lookback: видимый график живёт в этих барах.
    Внутренняя дыра и протухший хвост склеиваются в один запрос.
    """
    if bar_sec <= 0 or not times:
        return None
    tail = [int(t) for t in times[-lookback:]]
    start: int | None = None
    end: int | None = None
    for i in range(1, len(tail)):
        prev, cur = tail[i - 1], tail[i]
        if cur - prev > bar_sec:
            hole_from = prev + bar_sec
            start = hole_from if start is None else min(start, hole_from)
            end = cur if end is None else max(end, cur)
    last = tail[-1]
    if int(now) - last > stale_sec:
        stale_from = last + bar_sec
        start = stale_from if start is None else min(start, stale_from)
        end = int(now) if end is None else max(end, int(now))
    if start is None or end is None or end <= start:
        return None
    return start, end
