"""Rdn: ретест сильной инициативы — возврат к зоне импульсного вылета."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnRetestSignal
from impulse_platform.strategies.rdn.common import atr, empty_result, live_bar


def analyze_rdn_retest(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    min_body_atr = float(cfg.get("min_impulse_body_atr") or 1.5)
    max_age_h = float(cfg.get("max_zone_age_hours") or 72.0)
    tol_pct = max(0.02, float(cfg.get("touch_tolerance_pct") or 0.08)) / 100.0
    if len(closed) < 25:
        return empty_result()
    a = atr(closed)
    if a <= 0:
        return empty_result()
    # Касание зоны оцениваем по формирующейся свече, импульс ищем в closed.
    last = live_bar(closed, partial)
    now_t = int(last["time"])
    price = float(last["close"])
    # Ищем сильный импульсный бар в окне
    for bar in reversed(closed[-120:-3]):
        body = abs(float(bar["close"]) - float(bar["open"]))
        if body < min_body_atr * a:
            continue
        age_h = max(0.0, (now_t - int(bar["time"])) / 3600.0)
        if age_h > max_age_h:
            continue
        bull = float(bar["close"]) > float(bar["open"])
        zone_lo = min(float(bar["open"]), float(bar["close"]))
        zone_hi = max(float(bar["open"]), float(bar["close"]))
        # Зеркалка: после вылета вверх зона поддержки; цена вернулась к зоне
        if bull:
            # После импульса цена ушла выше, сейчас касается зоны сверху
            after = [b for b in closed if int(b["time"]) > int(bar["time"])]
            if not after or max(float(b["high"]) for b in after) < zone_hi * 1.002:
                continue
            near = zone_lo * (1.0 - tol_pct) <= price <= zone_hi * (1.0 + tol_pct)
            if near and float(last["close"]) >= float(last["open"]):
                sl = zone_lo * (1.0 - tol_pct * 2)
                tp = price + (price - sl) * 1.5
                sig = RdnRetestSignal(
                    symbol=symbol.upper(),
                    side="long",
                    close=price,
                    signal_timestamp=now_t,
                    label=f"retest↑ {zone_lo:.4g}-{zone_hi:.4g}",
                    confidence=0.66,
                    zone_low=zone_lo,
                    zone_high=zone_hi,
                    zone_age_hours=age_h,
                    sl=sl,
                    tp=tp,
                )
                return {"alerts": [sig], "paper": sig}
        else:
            after = [b for b in closed if int(b["time"]) > int(bar["time"])]
            if not after or min(float(b["low"]) for b in after) > zone_lo * 0.998:
                continue
            near = zone_lo * (1.0 - tol_pct) <= price <= zone_hi * (1.0 + tol_pct)
            if near and float(last["close"]) <= float(last["open"]):
                sl = zone_hi * (1.0 + tol_pct * 2)
                tp = price - (sl - price) * 1.5
                sig = RdnRetestSignal(
                    symbol=symbol.upper(),
                    side="short",
                    close=price,
                    signal_timestamp=now_t,
                    label=f"retest↓ {zone_lo:.4g}-{zone_hi:.4g}",
                    confidence=0.66,
                    zone_low=zone_lo,
                    zone_high=zone_hi,
                    zone_age_hours=age_h,
                    sl=sl,
                    tp=tp,
                )
                return {"alerts": [sig], "paper": sig}
    return empty_result()
