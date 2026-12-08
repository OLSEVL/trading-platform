"""Rdn: спуфер — крупная плотность рядом со спредом (confirm по снимку).

Полный детект перестановок нужен WS-историю; на REST-снимке —
вход только если стена у BBO и цена уже реагирует (свеча в сторону стены).
"""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnSpoofSignal
from impulse_platform.strategies.rdn.common import empty_result, find_walls, live_bar


def analyze_rdn_spoof(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
    book: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    if not book or len(closed) < 2:
        return empty_result()
    mult = float(cfg.get("wall_vs_median_mult") or 8.0)
    depth = int(cfg.get("book_depth") or 50)
    walls = find_walls(book, mult=mult, depth=depth)
    if not walls:
        return empty_result()
    # Реакция цены на стену — по формирующейся свече, не по уже закрытой.
    last = live_bar(closed, partial)
    price = float(last["close"])
    ts = int(last["time"])
    from impulse_platform.strategies.rdn.common import level_px_sz

    bids = book.get("bids") or []
    asks = book.get("asks") or []
    # Поддержка dict и [price,size] (как сырой Bybit)
    best_bid = level_px_sz(bids[0])[0] if bids else 0.0
    best_ask = level_px_sz(asks[0])[0] if asks else 0.0
    # Стена должна быть у спреда (в пределах 0.15%)
    near: dict[str, Any] | None = None
    for w in walls:
        px = float(w["price"])
        if w["book_side"] == "bid" and best_bid > 0 and abs(px - best_bid) / best_bid <= 0.0015:
            near = w
            break
        if w["book_side"] == "ask" and best_ask > 0 and abs(px - best_ask) / best_ask <= 0.0015:
            near = w
            break
    if near is None:
        return empty_result()
    green = float(last["close"]) > float(last["open"])
    if near["book_side"] == "bid" and green:
        sl = float(near["price"]) * 0.998
        tp = price + (price - sl) * 1.2
        sig = RdnSpoofSignal(
            symbol=symbol.upper(),
            side="long",
            close=price,
            signal_timestamp=ts,
            label=f"spoof bid {near['price']:.4g}",
            confidence=0.58,
            wall_price=float(near["price"]),
            wall_size=float(near["size"]),
            book_side="bid",
            repost_count=int(cfg.get("min_reposts") or 2),
            confirm_ms=int(cfg.get("confirm_window_ms") or 1500),
            sl=sl,
            tp=tp,
        )
        return {"alerts": [sig], "paper": sig}
    if near["book_side"] == "ask" and not green:
        sl = float(near["price"]) * 1.002
        tp = price - (sl - price) * 1.2
        sig = RdnSpoofSignal(
            symbol=symbol.upper(),
            side="short",
            close=price,
            signal_timestamp=ts,
            label=f"spoof ask {near['price']:.4g}",
            confidence=0.58,
            wall_price=float(near["price"]),
            wall_size=float(near["size"]),
            book_side="ask",
            repost_count=int(cfg.get("min_reposts") or 2),
            confirm_ms=int(cfg.get("confirm_window_ms") or 1500),
            sl=sl,
            tp=tp,
        )
        return {"alerts": [sig], "paper": sig}
    return empty_result()
