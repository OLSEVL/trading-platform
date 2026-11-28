"""Эмуляция баланса бота: стартовый депозит + реализованный PnL (+ MTM открытых).

Не связан с реальным кошельком Bybit — только UI/риск-картина для dry_run/demo.
equity = starting_balance_usdt + Σ closed.pnl_usdt + Σ open mark-to-market.
"""

from __future__ import annotations

from typing import Any, Callable


def unrealized_pnl_usdt(
    side: str,
    entry: float,
    qty: float,
    mark: float | None,
) -> float:
    """Нереализованный PnL в USDT (та же формула, что PaperEngine._pnl)."""
    if mark is None or entry <= 0 or qty <= 0 or mark <= 0:
        return 0.0
    if str(side) == "short":
        return (entry - mark) * qty
    return (mark - entry) * qty


def build_paper_balance(
    *,
    starting_balance_usdt: float,
    realized_pnl_usdt: float,
    open_trades: list[Any] | None = None,
    mark_price: Callable[[str], float | None] | None = None,
) -> dict[str, Any]:
    """Сводка эмулируемого баланса для API / UI."""
    start = float(starting_balance_usdt or 0.0)
    if start <= 0:
        start = 100.0  # безопасный дефолт, если в settings 0/битое
    realized = float(realized_pnl_usdt or 0.0)
    unrealized = 0.0
    if open_trades and mark_price is not None:
        for t in open_trades:
            status = getattr(t, "status", None) or (t.get("status") if isinstance(t, dict) else None)
            if status != "open":
                continue
            side = getattr(t, "side", None) or (t.get("side") if isinstance(t, dict) else "long")
            entry = float(
                getattr(t, "entry_price", None)
                if not isinstance(t, dict)
                else t.get("entry_price")
                or 0
            )
            qty = float(
                getattr(t, "qty", None) if not isinstance(t, dict) else t.get("qty") or 0
            )
            sym = str(
                getattr(t, "symbol", None) if not isinstance(t, dict) else t.get("symbol") or ""
            ).upper()
            mark = mark_price(sym) if sym else None
            unrealized += unrealized_pnl_usdt(str(side), entry, qty, mark)

    equity = start + realized + unrealized
    pct = ((equity - start) / start) * 100.0 if start > 0 else 0.0
    return {
        "starting_balance_usdt": round(start, 4),
        "realized_pnl_usdt": round(realized, 4),
        "unrealized_pnl_usdt": round(unrealized, 4),
        "equity_usdt": round(equity, 4),
        "equity_pct": round(pct, 2),
    }
