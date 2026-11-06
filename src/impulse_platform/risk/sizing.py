"""Простой sizing: stake USDT / price ≈ qty (для linear rough estimate)."""

from __future__ import annotations


def stake_to_qty(stake_usdt: float, price: float, leverage: int = 1) -> float:
    if price <= 0 or stake_usdt <= 0:
        return 0.0
    notional = stake_usdt * max(1, leverage)
    return round(notional / price, 6)
