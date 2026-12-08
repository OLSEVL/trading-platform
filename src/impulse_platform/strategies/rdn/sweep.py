"""Rdn: набор через заколы — прокол экстремума → откуп → закрепление."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnSweepSignal
from impulse_platform.strategies.rdn.common import atr, empty_result, last_swings, live_bar


def analyze_rdn_sweep(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    if len(closed) < 30:
        return empty_result()
    pierce_pct = max(0.02, float(cfg.get("pierce_pct") or 0.08)) / 100.0
    require_beyond = bool(cfg.get("require_close_beyond", True))
    stop_pct = max(0.02, float(cfg.get("stop_beyond_extreme_pct") or 0.05)) / 100.0
    a = atr(closed) or 0.0
    # Окно прокол+reclaim: до 6 баров — экстремум берём СТРОГО до него
    window = closed[-6:]
    if len(window) < 3:
        return empty_result()
    pre = closed[:-6] if len(closed) > 12 else closed[: max(5, len(closed) - 6)]
    highs, lows = last_swings(pre, lookback=80)
    # Fallback: локальные min/max до окна прокола (не включая pierce-бары)
    look = pre[-40:] if len(pre) >= 10 else pre
    if look:
        loc_lo = min(float(b["low"]) for b in look)
        loc_hi = max(float(b["high"]) for b in look)
        lows = (list(lows) if lows else []) + [loc_lo]
        highs = (list(highs) if highs else []) + [loc_hi]
    if not highs and not lows:
        return empty_result()
    sig: RdnSweepSignal | None = None
    # Закрепление (reclaim) — на текущей незакрытой свече.
    # Прокол ищем на закрытых барах до неё (как раньше window[:-1]).
    last = live_bar(closed, partial)
    pierce_bars = closed[-6:-1] if len(closed) >= 6 else closed[:-1]
    # Лонг-закол: прокол лоя вниз, потом close выше лоя
    if lows:
        extreme = min(lows[-5:]) if lows else lows[-1]
        pierced = any(float(b["low"]) < extreme * (1.0 - pierce_pct) for b in pierce_bars)
        reclaimed = float(last["close"]) > extreme if require_beyond else float(last["high"]) > extreme
        green = float(last["close"]) > float(last["open"])
        if pierced and reclaimed and green:
            price = float(last["close"])
            pierce_low = min(float(b["low"]) for b in pierce_bars)
            sl = pierce_low * (1.0 - stop_pct)
            tp = price + max(a, price - pierce_low) * 1.2
            sig = RdnSweepSignal(
                symbol=symbol.upper(),
                side="long",
                close=price,
                signal_timestamp=int(last["time"]),
                label=f"sweep↑ {extreme:.4g}",
                confidence=0.62,
                pierce_price=pierce_low,
                extreme_price=extreme,
                reclaim_ts=int(last["time"]),
                sl=sl,
                tp=tp,
            )
    # Шорт-закол
    if sig is None and highs:
        extreme = max(highs[-5:]) if highs else highs[-1]
        pierced = any(float(b["high"]) > extreme * (1.0 + pierce_pct) for b in pierce_bars)
        reclaimed = float(last["close"]) < extreme if require_beyond else float(last["low"]) < extreme
        red = float(last["close"]) < float(last["open"])
        if pierced and reclaimed and red:
            price = float(last["close"])
            pierce_hi = max(float(b["high"]) for b in pierce_bars)
            sl = pierce_hi * (1.0 + stop_pct)
            tp = price - max(a, pierce_hi - price) * 1.2
            sig = RdnSweepSignal(
                symbol=symbol.upper(),
                side="short",
                close=price,
                signal_timestamp=int(last["time"]),
                label=f"sweep↓ {extreme:.4g}",
                confidence=0.62,
                pierce_price=pierce_hi,
                extreme_price=extreme,
                reclaim_ts=int(last["time"]),
                sl=sl,
                tp=tp,
            )
    if sig is None:
        return empty_result()
    return {"alerts": [sig], "paper": sig}
