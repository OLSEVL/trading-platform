"""Rdn: отскок от плотности / завал в стакане (нужен REST/WS book snapshot)."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnDensitySignal
from impulse_platform.strategies.rdn.common import empty_result, find_walls, live_bar


def analyze_rdn_density(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
    book: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    if not book or len(closed) < 3:
        return empty_result()
    mult = float(cfg.get("wall_vs_median_mult") or 10.0)
    discount = max(0.01, float(cfg.get("discount_pct") or 0.04)) / 100.0
    stop_pct = max(0.02, float(cfg.get("stop_beyond_wall_pct") or 0.06)) / 100.0
    depth = int(cfg.get("book_depth") or 50)
    walls = find_walls(book, mult=mult, depth=depth)
    if not walls:
        return empty_result()
    # Цена у стены — с формирующейся свечи.
    last = live_bar(closed, partial)
    price = float(last["close"])
    ts = int(last["time"])
    best = walls[0]
    wall_px = float(best["price"])
    book_side = str(best["book_side"])
    # Bid-wall снизу → лонг с дисконтом над стеной; ask-wall сверху → шорт
    if book_side == "bid" and wall_px < price:
        entry = wall_px * (1.0 + discount)
        if abs(price - entry) / price > discount * 3:
            return empty_result()
        # Цена уже около дисконта
        if price > entry * 1.002:
            return empty_result()
        sl = wall_px * (1.0 - stop_pct)
        tp = price + (price - sl) * 1.4
        sig = RdnDensitySignal(
            symbol=symbol.upper(),
            side="long",
            close=price,
            signal_timestamp=ts,
            label=f"wall bid {wall_px:.4g}",
            confidence=min(0.88, 0.5 + float(best["vs_median"]) * 0.02),
            wall_price=wall_px,
            wall_size=float(best["size"]),
            discount_pct=discount * 100,
            book_side="bid",
            sl=sl,
            tp=tp,
        )
        return {"alerts": [sig], "paper": sig}
    if book_side == "ask" and wall_px > price:
        entry = wall_px * (1.0 - discount)
        if abs(price - entry) / price > discount * 3:
            return empty_result()
        if price < entry * 0.998:
            return empty_result()
        sl = wall_px * (1.0 + stop_pct)
        tp = price - (sl - price) * 1.4
        sig = RdnDensitySignal(
            symbol=symbol.upper(),
            side="short",
            close=price,
            signal_timestamp=ts,
            label=f"wall ask {wall_px:.4g}",
            confidence=min(0.88, 0.5 + float(best["vs_median"]) * 0.02),
            wall_price=wall_px,
            wall_size=float(best["size"]),
            discount_pct=discount * 100,
            book_side="ask",
            sl=sl,
            tp=tp,
        )
        return {"alerts": [sig], "paper": sig}
    return empty_result()
