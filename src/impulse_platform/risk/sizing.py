"""Sizing: stake USDT × leverage / price → qty, с учётом lotSizeFilter биржи.

Bybit отклоняет qty, не кратный qtyStep, кодом 10001 "Qty invalid".
Поэтому qty округляется ВНИЗ до шага символа (Decimal, без float-артефактов)
и проверяется на minOrderQty / minNotionalValue.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal


def floor_to_step(value: float, step: float) -> float:
    """Округлить value вниз до кратного step (Decimal: 15.672344 // 0.1 -> 15.6)."""
    if step <= 0:
        return float(value)
    d_val = Decimal(str(value))
    d_step = Decimal(str(step))
    steps = (d_val / d_step).to_integral_value(rounding=ROUND_DOWN)
    return float(steps * d_step)


def stake_to_qty(
    stake_usdt: float,
    price: float,
    leverage: int = 1,
    *,
    qty_step: float | None = None,
    min_qty: float | None = None,
    min_notional: float | None = None,
) -> float:
    """
    Количество контрактов для входа.

    qty_step/min_qty/min_notional — из instruments-info (lotSizeFilter).
    Если qty_step не задан — прежнее поведение (округление до 6 знаков).
    Возвращает 0.0, если после округления qty ниже минимума биржи
    (вызывающий код трактует 0 как «не открывать»).
    """
    if price <= 0 or stake_usdt <= 0:
        return 0.0
    notional = stake_usdt * max(1, leverage)
    raw = notional / price
    if not qty_step or qty_step <= 0:
        return round(raw, 6)

    qty = floor_to_step(raw, qty_step)
    # Нормализуем float-хвосты (0.30000000000000004 → 0.3) по числу знаков шага.
    decimals = max(0, -Decimal(str(qty_step)).normalize().as_tuple().exponent)
    qty = round(qty, decimals)
    if qty <= 0:
        return 0.0
    if min_qty and qty + 1e-12 < float(min_qty):
        return 0.0
    if min_notional and qty * price + 1e-9 < float(min_notional):
        return 0.0
    return qty
