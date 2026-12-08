"""Rdn: пробой «на потянуть» — вход чуть до сильного swing-уровня."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnPullSignal
from impulse_platform.strategies.rdn.common import atr, empty_result, last_swings, live_bar, nearest_level


def analyze_rdn_pull(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    if len(closed) < 40:
        return empty_result()
    pre_pct = max(0.01, float(cfg.get("pre_break_pct") or 0.05)) / 100.0
    cancel_pct = max(0.05, float(cfg.get("cancel_retrace_pct") or 0.25)) / 100.0
    # Живая цена: формирующаяся свеча, иначе последняя закрытая.
    bar = live_bar(closed, partial)
    price = float(bar.get("close") or 0)
    if price <= 0:
        return empty_result()
    highs, lows = last_swings(closed, lookback=100)
    a = atr(closed) or price * 0.002
    # Тело оцениваем по closed[-1] (стабильнее), направление — по bar
    last_c = closed[-1]
    body = abs(float(last_c["close"]) - float(last_c["open"]))
    # Зона подхода шире дефолта ×2 — иначе на M1 почти не стреляет
    zone = pre_pct * 2.0
    min_body = 0.22 * a
    res = nearest_level(highs, price, above=True)
    sup = nearest_level(lows, price, above=False)
    sig: RdnPullSignal | None = None
    ts = int(bar.get("time") or last_c["time"])
    if res and res > price:
        dist = (res - price) / price
        bullish = float(bar.get("close") or 0) >= float(bar.get("open") or last_c["open"])
        if 0 < dist <= zone and bullish and body >= min_body:
            sl = price * (1.0 - cancel_pct)
            tp = res + max(res - price, a * 0.5)
            sig = RdnPullSignal(
                symbol=symbol.upper(),
                side="long",
                close=price,
                signal_timestamp=ts,
                label=f"pull→{res:.4g}",
                confidence=min(0.9, 0.48 + max(0.0, (zone - dist) / zone) * 0.35),
                level_price=res,
                pre_break_pct=dist * 100,
                wave="1",
                sl=sl,
                tp=tp,
                entry_regime="pull_break",
            )
    if sig is None and sup and sup < price:
        dist = (price - sup) / price
        bearish = float(bar.get("close") or 0) <= float(bar.get("open") or last_c["open"])
        if 0 < dist <= zone and bearish and body >= min_body:
            sl = price * (1.0 + cancel_pct)
            tp = sup - max(price - sup, a * 0.5)
            sig = RdnPullSignal(
                symbol=symbol.upper(),
                side="short",
                close=price,
                signal_timestamp=ts,
                label=f"pull→{sup:.4g}",
                confidence=min(0.9, 0.48 + max(0.0, (zone - dist) / zone) * 0.35),
                level_price=sup,
                pre_break_pct=dist * 100,
                wave="1",
                sl=sl,
                tp=tp,
                entry_regime="pull_break",
            )
    if sig is None:
        return empty_result()
    return {"alerts": [sig], "paper": sig}
