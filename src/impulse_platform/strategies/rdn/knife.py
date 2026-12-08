"""Rdn: ловля ножей — контртренд у стены в стакане после сильного хода."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnKnifeSignal
from impulse_platform.strategies.rdn.common import empty_result, find_walls, live_bar


def analyze_rdn_knife(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
    book: dict[str, Any] | None = None,
    move24h_pct: float | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    min_move = float(cfg.get("min_move24h_pct") or 25.0)
    require_stall = bool(cfg.get("require_book_stall", True))
    mult = float(cfg.get("wall_vs_median_mult") or 12.0)
    no_chase = bool(cfg.get("no_chase", True))
    if len(closed) < 10:
        return empty_result()
    # Оценка хода по окну баров, если 24h % не передали
    first = float(closed[0]["close"])
    # Цена и время входа — с живой свечи, ход считаем до её close.
    last = live_bar(closed, partial)
    price = float(last["close"])
    if first > 0 and move24h_pct is None:
        move24h_pct = (price - first) / first * 100.0
    move = float(move24h_pct or 0.0)
    if abs(move) < min_move:
        return empty_result()
    # Не догонять: после пампа ищем шорт у ask-wall; после дампа — лонг у bid-wall
    if require_stall and not book:
        return empty_result()
    walls = find_walls(book, mult=mult, depth=int(cfg.get("book_depth") or 50)) if book else []
    if require_stall and not walls:
        return empty_result()
    # Памп → шорт
    if move >= min_move:
        if no_chase and float(last["close"]) > float(last["open"]) and abs(move) > min_move * 1.5:
            # Слишком сильный догон вверх — пропуск
            if not walls or walls[0].get("book_side") != "ask":
                return empty_result()
        wall = next((w for w in walls if w["book_side"] == "ask"), None)
        if wall is None and require_stall:
            return empty_result()
        stall = float(wall["price"]) if wall else price * 1.002
        sl = stall * 1.01
        tp = price - abs(price - first) * 0.25
        sig = RdnKnifeSignal(
            symbol=symbol.upper(),
            side="short",
            close=price,
            signal_timestamp=int(last["time"]),
            label=f"knife↓ move={move:.1f}%",
            confidence=0.55,
            move24h_pct=move,
            stall_price=stall,
            wall_size=float(wall["size"]) if wall else 0.0,
            sl=sl,
            tp=tp,
        )
        return {"alerts": [sig], "paper": sig}
    # Дамп → лонг
    if move <= -min_move:
        wall = next((w for w in walls if w["book_side"] == "bid"), None)
        if wall is None and require_stall:
            return empty_result()
        stall = float(wall["price"]) if wall else price * 0.998
        sl = stall * 0.99
        tp = price + abs(price - first) * 0.25
        sig = RdnKnifeSignal(
            symbol=symbol.upper(),
            side="long",
            close=price,
            signal_timestamp=int(last["time"]),
            label=f"knife↑ move={move:.1f}%",
            confidence=0.55,
            move24h_pct=move,
            stall_price=stall,
            wall_size=float(wall["size"]) if wall else 0.0,
            sl=sl,
            tp=tp,
        )
        return {"alerts": [sig], "paper": sig}
    return empty_result()
