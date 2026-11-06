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

    def close_position(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.upper()
        pos = self._positions.pop(symbol, None)
        return {"closed": pos is not None, "position": pos}

    def positions(self) -> list[dict[str, Any]]:
        return list(self._positions.values())
