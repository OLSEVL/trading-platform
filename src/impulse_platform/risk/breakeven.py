"""Безубыток + политика переноса/трейла SL (Bybit-style).

Режимы ``sl_to_be_mode``:
  off        — не двигать
  entry      — SL на цену входа (+ буфер)
  breakeven  — SL на BE (+ буфер)  [default]
  two_step   — сначала entry, затем BE+буфер

Триггер ``sl_to_be_trigger``: wick (high/low) | close (закрытие бара).
Активация: пересечение BE + прогресс к TP (%% пути и/или R от начального SL).
После лока: опциональный trail ``sl_trail_after_be`` / ``sl_trail_percent``.
"""

from __future__ import annotations

from typing import Any, Literal

DEFAULT_TAKER_FEE = 0.00055

SlToBeMode = Literal["off", "entry", "breakeven", "two_step"]
SlToBeTrigger = Literal["wick", "close"]


def break_even_price(
    entry: float,
    side: str,
    *,
    fee_rate: float = DEFAULT_TAKER_FEE,
) -> float:
    """Цена выхода с нулевым PnL после двух taker-комиссий."""
    e = float(entry)
    if e <= 0:
        return e
    f = float(fee_rate)
    if f <= 0 or f >= 1:
        return e
    if str(side) == "short":
        return (e * (1.0 - f)) / (1.0 + f)
    return (e * (1.0 + f)) / (1.0 - f)


def normalize_sl_to_be_mode(raw: Any) -> SlToBeMode:
    v = str(raw or "").strip().lower()
    if v in ("off", "none", "0", "false"):
        return "off"
    if v in ("entry", "deal", "trade", "price"):
        return "entry"
    if v in ("two_step", "twostep", "step", "2step"):
        return "two_step"
    return "breakeven"


def normalize_sl_to_be_trigger(raw: Any) -> SlToBeTrigger:
    v = str(raw or "").strip().lower()
    if v in ("close", "closed", "body"):
        return "close"
    return "wick"


def apply_profit_buffer(side: str, price: float, buffer_percent: float) -> float:
    """Сместить уровень в прибыльную сторону на buffer_percent % (защита от шума)."""
    p = float(price)
    b = abs(float(buffer_percent or 0)) / 100.0
    if p <= 0 or b <= 0:
        return p
    if str(side) == "short":
        return p * (1.0 - b)
    return p * (1.0 + b)


def favorable_extreme(side: str, bar: dict[str, Any] | None, price: float | None) -> float | None:
    """Лучшая цена бара/тикера в сторону TP."""
    if bar is not None:
        try:
            if str(side) == "short":
                return float(bar["low"])
            return float(bar["high"])
        except (KeyError, TypeError, ValueError):
            return None
    if price is not None and float(price) > 0:
        return float(price)
    return None


def trigger_price(side: str, bar: dict[str, Any] | None, price: float | None, trigger: SlToBeTrigger) -> float | None:
    """Цена для проверки пересечения BE: close бара или extreme (wick)."""
    if bar is not None:
        try:
            if trigger == "close":
                return float(bar["close"])
            return favorable_extreme(side, bar, None)
        except (KeyError, TypeError, ValueError):
            return None
    if price is not None and float(price) > 0:
        return float(price)
    return None


def crossed_level(side: str, px: float, level: float) -> bool:
    if str(side) == "short":
        return float(px) <= float(level)
    return float(px) >= float(level)


def progress_to_tp(
    side: str,
    entry: float,
    tp: float | None,
    favorable: float,
) -> float:
    """Доля пути entry→TP (0..+∞). Без TP → 0."""
    if tp is None or entry <= 0:
        return 0.0
    span = abs(float(tp) - float(entry))
    if span <= 0:
        return 0.0
    if str(side) == "short":
        moved = float(entry) - float(favorable)
    else:
        moved = float(favorable) - float(entry)
    return moved / span


def progress_in_r(
    side: str,
    entry: float,
    initial_sl: float | None,
    favorable: float,
) -> float:
    """Сколько R прошли (1R = |entry − initial_sl|)."""
    if initial_sl is None or entry <= 0:
        return 0.0
    risk = abs(float(entry) - float(initial_sl))
    if risk <= 0:
        return 0.0
    if str(side) == "short":
        moved = float(entry) - float(favorable)
    else:
        moved = float(favorable) - float(entry)
    return moved / risk


def activation_ok(
    side: str,
    entry: float,
    tp: float | None,
    initial_sl: float | None,
    favorable: float,
    *,
    activate_pct: float,
    activate_r: float,
) -> bool:
    """Прогресс к TP: достаточно %% пути и/или R. 0/0 = без доп. порога."""
    need_pct = abs(float(activate_pct or 0))
    need_r = abs(float(activate_r or 0))
    if need_pct <= 0 and need_r <= 0:
        return True
    ok = False
    if need_pct > 0:
        ok = ok or (progress_to_tp(side, entry, tp, favorable) * 100.0 >= need_pct)
    if need_r > 0:
        ok = ok or (progress_in_r(side, entry, initial_sl, favorable) >= need_r)
    return ok


def is_tighter(side: str, new_sl: float, old_sl: float | None) -> bool:
    if old_sl is None:
        return True
    if str(side) == "short":
        return float(new_sl) < float(old_sl)
    return float(new_sl) > float(old_sl)


def trail_stop(side: str, extreme: float, trail_percent: float) -> float:
    """SL на trail_percent % позади благоприятного экстремума."""
    t = abs(float(trail_percent or 0)) / 100.0
    e = float(extreme)
    if e <= 0 or t <= 0:
        return e
    if str(side) == "short":
        return e * (1.0 + t)
    return e * (1.0 - t)


def be_with_buffer(
    entry: float,
    side: str,
    *,
    fee_rate: float,
    buffer_percent: float,
) -> float:
    return apply_profit_buffer(
        side,
        break_even_price(entry, side, fee_rate=fee_rate),
        buffer_percent,
    )
