"""Локальный симулятор позиций (без обращения к Bybit private API)."""

from __future__ import annotations

import time
import uuid
from typing import Any

from impulse_platform.execution.base import ExecutionPort


class DryRunExecutor(ExecutionPort):
    def __init__(self) -> None:
        self._positions: dict[str, dict[str, Any]] = {}
        self._orders: list[dict[str, Any]] = []

    def place_market(
        self,
        symbol: str,
        side: str,
        qty: float,
        *,
        sl: float | None = None,
        tp: float | None = None,
        client_order_id: str | None = None,
    ) -> dict[str, Any]:
        symbol = symbol.upper()
        order = {
            "id": client_order_id or str(uuid.uuid4()),
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "sl": sl,
            "tp": tp,
            "status": "filled",
            "mode": "dry_run",
            "ts": int(time.time()),
        }
        self._orders.append(order)
        self._positions[symbol] = {
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "sl": sl,
            "tp": tp,
            "opened_at": order["ts"],
        }
        return order

    def place_limit(
        self,
        symbol: str,
        side: str,
        qty: float,
        price: float,
        *,
        post_only: bool = True,
        timeout: float = 3.0,
        client_order_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Симуляция post-only лимитки: в dry_run считаем, что залилось по цене лимита."""
        _ = (post_only, timeout)
        symbol = symbol.upper()
        order = {
            "id": client_order_id or str(uuid.uuid4()),
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "sl": None,
            "tp": None,
            "avg_price": float(price),
            "maker": True,
            "status": "filled",
            "mode": "dry_run",
            "ts": int(time.time()),
        }
        self._orders.append(order)
        self._positions[symbol] = {
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "sl": None,
            "tp": None,
            "opened_at": order["ts"],
        }
        return order

    def close_position(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.upper()
        pos = self._positions.pop(symbol, None)
        return {"closed": pos is not None, "position": pos}

    def set_stop_loss(
        self,
        symbol: str,
        sl: float,
        *,
        tp: float | None = None,
        tp_maker: bool = False,
    ) -> dict[str, Any]:
        """Симуляция amend SL — только локальный кэш позиции."""
        symbol = symbol.upper()
        pos = self._positions.get(symbol)
        if not pos:
            return {"ok": False, "reason": "no_position"}
        pos["sl"] = float(sl)
        if tp is not None:
            pos["tp"] = float(tp)
        return {"ok": True, "symbol": symbol, "sl": sl, "tp": pos.get("tp")}

    def positions(self) -> list[dict[str, Any]]:
        return list(self._positions.values())
