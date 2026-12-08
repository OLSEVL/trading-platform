"""Rdn: наклонки — ≥N касаний восходящей/нисходящей линии + пробой по тренду."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnTrendlineSignal
from impulse_platform.strategies.rdn.common import empty_result, live_bar


def _fit_line(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    """Простая линейная регрессия y = slope*x + intercept."""
    n = len(points)
    if n < 2:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den <= 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / den
    intercept = my - slope * mx
    return slope, intercept


def analyze_rdn_trendline(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    min_touches = max(3, int(cfg.get("min_touches") or 3))
    with_trend = bool(cfg.get("with_trend_only", True))
    stop_pct = max(0.05, float(cfg.get("stop_beyond_impulse_pct") or 0.12)) / 100.0
    if len(closed) < 30:
        return empty_result()
    # Берём swing-low точки для восходящей наклонки
    lows: list[tuple[float, float]] = []
    highs: list[tuple[float, float]] = []
    chunk = closed[-60:]
    for i in range(2, len(chunk) - 2):
        t = float(chunk[i]["time"])
        lo = float(chunk[i]["low"])
        hi = float(chunk[i]["high"])
        if lo <= float(chunk[i - 1]["low"]) and lo <= float(chunk[i + 1]["low"]):
            lows.append((t, lo))
        if hi >= float(chunk[i - 1]["high"]) and hi >= float(chunk[i + 1]["high"]):
            highs.append((t, hi))
    # Касание наклонки — по текущей незакрытой свече; свинг-точки остаются на closed.
    last = live_bar(closed, partial)
    price = float(last["close"])
    ts = int(last["time"])
    # Восходящая: lows растут, цена отскакивает / пробой вверх
    if len(lows) >= min_touches:
        pts = lows[-min_touches:]
        fit = _fit_line(pts)
        if fit and fit[0] > 0:
            slope, intercept = fit
            line_now = slope * float(last["time"]) + intercept
            # Касание линии снизу + зелёная свеча
            # Допуск касания ~0.4% — иначе на шуме M1 почти нет хитов
            if abs(price - line_now) / price <= 0.004 and float(last["close"]) > float(last["open"]):
                if (not with_trend) or slope > 0:
                    sl = line_now * (1.0 - stop_pct)
                    target = max(float(p[1]) for p in highs[-3:]) if highs else price * 1.01
                    sig = RdnTrendlineSignal(
                        symbol=symbol.upper(),
                        side="long",
                        close=price,
                        signal_timestamp=ts,
                        label=f"tl↑ touches={len(pts)}",
                        confidence=0.6,
                        touch_count=len(pts),
                        line_slope=slope,
                        target_price=target,
                        sl=sl,
                        tp=target,
                    )
                    return {"alerts": [sig], "paper": sig}
    if len(highs) >= min_touches:
        pts = highs[-min_touches:]
        fit = _fit_line(pts)
        if fit and fit[0] < 0:
            slope, intercept = fit
            line_now = slope * float(last["time"]) + intercept
            if abs(price - line_now) / price <= 0.004 and float(last["close"]) < float(last["open"]):
                sl = line_now * (1.0 + stop_pct)
                target = min(float(p[1]) for p in lows[-3:]) if lows else price * 0.99
                sig = RdnTrendlineSignal(
                    symbol=symbol.upper(),
                    side="short",
                    close=price,
                    signal_timestamp=ts,
                    label=f"tl↓ touches={len(pts)}",
                    confidence=0.6,
                    touch_count=len(pts),
                    line_slope=slope,
                    target_price=target,
                    sl=sl,
                    tp=target,
                )
                return {"alerts": [sig], "paper": sig}
    return empty_result()
