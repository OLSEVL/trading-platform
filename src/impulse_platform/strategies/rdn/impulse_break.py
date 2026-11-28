"""Rdn: пробой на импульс — быстрый снос локального swing / recent high-low."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnImpulseBreakSignal
from impulse_platform.strategies.rdn.common import atr, empty_result, last_swings, nearest_level


def analyze_rdn_impulse_break(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    if len(closed) < 20:
        return empty_result()
    pre = max(0.01, float(cfg.get("pre_break_pct") or 0.03)) / 100.0
    last = closed[-1]
    prev = closed[-2]
    # partial — если уже пробили на формирующейся
    bar = partial if partial and float(partial.get("close") or 0) > 0 else last
    price = float(bar["close"])
    a = atr(closed) or price * 0.002
    highs, lows = last_swings(closed[:-1], lookback=40)
    body = abs(float(bar["close"]) - float(bar.get("open") or last["open"]))
    # Жирный бар или резкий диапазон last
    rng = float(bar.get("high") or last["high"]) - float(bar.get("low") or last["low"])
    if body < 0.45 * a and rng < 0.7 * a:
        return empty_result()
    # Уровень: swing ИЛИ max high / min low последних 8 баров (локальный «потолок»)
    recent = closed[-9:-1]
    local_hi = max(float(b["high"]) for b in recent) if recent else 0.0
    local_lo = min(float(b["low"]) for b in recent) if recent else 0.0
    res = nearest_level(highs, float(prev["close"]), above=True) or (
        local_hi if local_hi > float(prev["close"]) else None
    )
    ts = int(bar.get("time") or last["time"])
    if res and float(bar["close"]) > res and float(prev["close"]) <= res * (1.0 + pre):
        # Цена была у уровня и снесла его вверх
        if float(prev["high"]) >= res * (1.0 - pre) or float(last["open"]) <= res:
            sl = min(float(bar.get("low") or last["low"]), res) * 0.998
            tp = price + max(body, a * 0.8)
            sig = RdnImpulseBreakSignal(
                symbol=symbol.upper(),
                side="long",
                close=price,
                signal_timestamp=ts,
                label=f"ibreak↑ {res:.4g}",
                confidence=0.7,
                level_price=res,
                burst_sec=float(cfg.get("burst_window_sec") or 3.0),
                sl=sl,
                tp=tp,
            )
            return {"alerts": [sig], "paper": sig}
    sup = nearest_level(lows, float(prev["close"]), above=False) or (
        local_lo if local_lo < float(prev["close"]) else None
    )
    if sup and float(bar["close"]) < sup and float(prev["close"]) >= sup * (1.0 - pre):
        if float(prev["low"]) <= sup * (1.0 + pre) or float(last["open"]) >= sup:
            sl = max(float(bar.get("high") or last["high"]), sup) * 1.002
            tp = price - max(body, a * 0.8)
            sig = RdnImpulseBreakSignal(
                symbol=symbol.upper(),
                side="short",
                close=price,
                signal_timestamp=ts,
                label=f"ibreak↓ {sup:.4g}",
                confidence=0.7,
                level_price=sup,
                burst_sec=float(cfg.get("burst_window_sec") or 3.0),
                sl=sl,
                tp=tp,
            )
            return {"alerts": [sig], "paper": sig}
    return empty_result()
