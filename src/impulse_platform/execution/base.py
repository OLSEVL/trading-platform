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

    def lot_size(self, symbol: str) -> dict[str, float] | None:
        """lotSizeFilter символа {qty_step, min_qty, min_notional} или None (dry_run — без биржи)."""
        return None

    def last_price(self, symbol: str) -> float | None:
        """Свежий last price для пересчёта SL/TP. None — нет источника (dry_run)."""
        _ = symbol
        return None

    def top_of_book(self, symbol: str) -> tuple[float, float] | None:
        """(bid1, ask1) для пассивной maker-цены. None — нет источника (dry_run)."""
        _ = symbol
        return None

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
        """Лимитный (post-only) вход. None — не залилось / нет поддержки (maker).

        Возвращаемый ордер несёт `avg_price` и `maker=True`.
        """
        _ = (symbol, side, qty, price, post_only, timeout, client_order_id)
        return None

    def set_stop_loss(
        self,
        symbol: str,
        sl: float,
        *,
        tp: float | None = None,
        tp_maker: bool = False,
    ) -> dict[str, Any]:
        """Amend SL (и опционально TP) на открытой позиции. По умолчанию — no-op.

        ``tp_maker`` — TP выходит лимиткой (maker) вместо market.
        """
        _ = (symbol, sl, tp, tp_maker)
        return {"ok": False, "skipped": True}
