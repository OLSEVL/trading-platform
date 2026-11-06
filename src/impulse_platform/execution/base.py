from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class ExecutionPort(ABC):
    """Контракт исполнения — Bybit demo/live реализуют тот же интерфейс."""

    @abstractmethod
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
        raise NotImplementedError

    @abstractmethod
    def close_position(self, symbol: str) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def positions(self) -> list[dict[str, Any]]:
        raise NotImplementedError
