"""Общие хелперы RdnScalp-стратегий (свечи / ATR / свинг-уровни)."""

from __future__ import annotations

from typing import Any, Literal


def atr(bars: list[dict], length: int = 14) -> float:
    n = len(bars)
    if n < length + 1:
        return 0.0
    trs: list[float] = []
    for i in range(1, n):
        h = float(bars[i]["high"])
        lo = float(bars[i]["low"])
        pc = float(bars[i - 1]["close"])
        trs.append(max(h - lo, abs(h - pc), abs(lo - pc)))
    window = trs[-length:]
    return sum(window) / len(window) if window else 0.0


def last_swings(bars: list[dict], lookback: int = 80) -> tuple[list[float], list[float]]:
    """Локальные хаи/лои (2 слева / 2 справа)."""
    chunk = bars[-lookback:] if len(bars) > lookback else bars
    n = len(chunk)
    highs: list[float] = []
    lows: list[float] = []
    if n < 5:
        return highs, lows
    for i in range(2, n - 2):
        hi = float(chunk[i]["high"])
        lo = float(chunk[i]["low"])
        if (
            hi >= float(chunk[i - 1]["high"])
            and hi >= float(chunk[i - 2]["high"])
            and hi >= float(chunk[i + 1]["high"])
            and hi >= float(chunk[i + 2]["high"])
        ):
            highs.append(hi)
        if (
            lo <= float(chunk[i - 1]["low"])
            and lo <= float(chunk[i - 2]["low"])
            and lo <= float(chunk[i + 1]["low"])
            and lo <= float(chunk[i + 2]["low"])
        ):
            lows.append(lo)
    return highs, lows


def nearest_level(levels: list[float], price: float, *, above: bool) -> float | None:
    """Ближайший уровень строго выше (above) или ниже цены."""
    if above:
        cands = [p for p in levels if p > price]
        return min(cands) if cands else None
    cands = [p for p in levels if p < price]
    return max(cands) if cands else None


def level_px_sz(row: Any) -> tuple[float, float]:
    """Нормализация уровня стакана: dict {price,size} или [price, size]."""
    if isinstance(row, dict):
        return float(row.get("price") or 0), float(row.get("size") or 0)
    if isinstance(row, (list, tuple)) and len(row) >= 2:
        try:
            return float(row[0]), float(row[1])
        except (TypeError, ValueError):
            return 0.0, 0.0
    return 0.0, 0.0


def book_median_size(levels: list[Any], top_n: int = 12) -> float:
    sizes = sorted(
        (sz for (_px, sz) in (level_px_sz(x) for x in levels) if sz > 0),
        reverse=True,
    )
    if not sizes:
        return 0.0
    top = sizes[: max(1, min(top_n, len(sizes)))]
    return top[len(top) // 2]


def find_walls(
    book: dict[str, Any] | None,
    *,
    mult: float,
    depth: int = 50,
) -> list[dict[str, Any]]:
    """Крупные плотности в стакане vs медиана топ-N."""
    if not book:
        return []
    out: list[dict[str, Any]] = []
    for side_key, book_side in (("bids", "bid"), ("asks", "ask")):
        rows = list(book.get(side_key) or [])[: max(5, depth)]
        med = book_median_size(rows)
        if med <= 0:
            continue
        for row in rows:
            px, sz = level_px_sz(row)
            if px <= 0 or sz < med * mult:
                continue
            out.append(
                {
                    "price": px,
                    "size": sz,
                    "book_side": book_side,
                    "vs_median": sz / med,
                }
            )
    out.sort(key=lambda w: float(w["vs_median"]), reverse=True)
    return out


def live_bar(closed: list[dict], partial: dict | None) -> dict:
    """Бар сигнала и цены входа: текущая незакрытая свеча, иначе последняя закрытая.

    Сканер уже отдаёт forming-бар как partial (как Impulse signal_timing=live).
    signal_timestamp = time этой свечи, close = её текущий close. Тогда
    entry_bar_time и entry_ts попадают в одну минуту, а не в закрытый бар,
    который к моменту скана уже на несколько минут в прошлом.
    Нет partial или в нём нет цены — откат на closed[-1], чтобы бэктест
    без живой свечи не ломался.
    """
    if partial:
        try:
            px = float(partial.get("close") or 0)
            ts = int(partial.get("time") or 0)
        except (TypeError, ValueError):
            px, ts = 0.0, 0
        if px > 0 and ts > 0:
            return partial
    return closed[-1]


def empty_result() -> dict[str, Any]:
    return {"alerts": [], "paper": None}


Side = Literal["long", "short"]
