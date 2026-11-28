"""Strong Trend Telegram — N закрытых свечей одного цвета (порт platform).

Бот #16 «Strong Trend Telegram 6 candles»: streak → long/short (не CALL/PUT).
Опции: with_doji, min/max body ratio, wait_opposite, soft pullback to EMA/HMA.
"""

from __future__ import annotations

import math
from typing import Any

from impulse_platform.domain import ImpulseSignal


def default_strong_trend_cfg() -> dict[str, Any]:
    """Дефолты как DEFAULT_STREAK=6; для #16 в БД streak_len=5, with_doji, min_body=0.4."""
    return {
        "streak_len": 6,
        "candle_strictness": "strict",  # strict | with_doji
        "min_body_to_range_ratio": 0.0,
        "max_body_to_range_ratio": 0.0,
        "require_pullback_to_ma": False,
        "pullback_bars": 2,
        "pullback_ma_type": "ema",  # ema | hma
        "pullback_ma_length": 9,
        "pullback_touch_atr_mult": 0.35,
        "pullback_max_extension_atr": 1.8,
        "wait_opposite_then_continue": False,
    }


def _is_bull(c: dict, strictness: str) -> bool:
    o, cl = float(c["open"]), float(c["close"])
    return cl >= o if strictness == "with_doji" else cl > o


def _is_bear(c: dict, strictness: str) -> bool:
    o, cl = float(c["open"]), float(c["close"])
    return cl <= o if strictness == "with_doji" else cl < o


def _all_bull(candles: list[dict], strictness: str) -> bool:
    return all(_is_bull(c, strictness) for c in candles)


def _all_bear(candles: list[dict], strictness: str) -> bool:
    return all(_is_bear(c, strictness) for c in candles)


def _avg_body_to_range(candles: list[dict]) -> float:
    if not candles:
        return 0.0
    s = 0.0
    for c in candles:
        rng = max(1e-8, float(c["high"]) - float(c["low"]))
        body = abs(float(c["close"]) - float(c["open"]))
        s += min(1.0, body / rng)
    return s / len(candles)


def _ema_series(closes: list[float], length: int) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if n < length:
        return out
    k = 2.0 / (length + 1)
    ema = sum(closes[:length]) / length
    out[length - 1] = ema
    for i in range(length, n):
        ema = closes[i] * k + ema * (1.0 - k)
        out[i] = ema
    return out


def _wma_series(values: list[float], length: int) -> list[float | None]:
    n = len(values)
    out: list[float | None] = [None] * n
    if length < 1 or n < length:
        return out
    denom = length * (length + 1) / 2.0
    for i in range(length - 1, n):
        s = 0.0
        for j in range(length):
            s += values[i - length + 1 + j] * (j + 1)
        out[i] = s / denom
    return out


def _hma_series(closes: list[float], length: int) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    half = max(1, length // 2)
    sqrt_len = max(1, int(round(math.sqrt(length))))
    wma_half = _wma_series(closes, half)
    wma_full = _wma_series(closes, length)
    raw: list[float | None] = [None] * n
    first_valid = None
    for i in range(n):
        if wma_half[i] is not None and wma_full[i] is not None:
            raw[i] = 2.0 * float(wma_half[i]) - float(wma_full[i])
            if first_valid is None:
                first_valid = i
    if first_valid is None:
        return out
    filled = [float(raw[i] if raw[i] is not None else raw[first_valid]) for i in range(n)]
    wma_sqrt = _wma_series(filled, sqrt_len)
    ready = length - 1 + sqrt_len - 1
    for i in range(n):
        if i >= ready and wma_sqrt[i] is not None and raw[i] is not None:
            out[i] = wma_sqrt[i]
    return out


def _atr(candles: list[dict], period: int = 14) -> float:
    n = len(candles)
    if n < 2:
        return 0.0
    trs: list[float] = []
    for i in range(1, n):
        h, l = float(candles[i]["high"]), float(candles[i]["low"])
        pc = float(candles[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if not trs:
        return 0.0
    sl = trs[-max(1, period) :]
    return sum(sl) / len(sl)


def analyze_strong_trend_telegram(
    symbol: str,
    closed: list[dict[str, Any]],
    partial: dict[str, Any] | None = None,
    *,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Как analyze_symbol: {alerts, paper} с ImpulseSignal long/short."""
    cfg = {**default_strong_trend_cfg(), **(cfg or {})}
    streak_len = max(2, min(30, int(cfg.get("streak_len") or 6)))
    strictness = str(cfg.get("candle_strictness") or "strict")
    min_body = max(0.0, min(1.0, float(cfg.get("min_body_to_range_ratio") or 0)))
    max_body = max(0.0, min(1.0, float(cfg.get("max_body_to_range_ratio") or 0)))
    require_pb = bool(cfg.get("require_pullback_to_ma") or False)
    ma_type = str(cfg.get("pullback_ma_type") or "ema").lower()
    if ma_type not in ("ema", "hma"):
        ma_type = "ema"
    ma_length = max(2, min(100, int(cfg.get("pullback_ma_length") or 9)))
    touch_atr = max(0.05, min(2.0, float(cfg.get("pullback_touch_atr_mult") or 0.35)))
    wait_opp = bool(cfg.get("wait_opposite_then_continue") or False)

    pattern_bars = streak_len + 1 if wait_opp else streak_len
    need = max(pattern_bars, ma_length + 5, 20) if require_pb else pattern_bars
    if len(closed) < need:
        return {"alerts": [], "paper": None}

    n = len(closed)
    direction = None
    ma_at_entry = None
    pullback_touched = None
    extension_atr = None

    if wait_opp:
        streak = closed[-(streak_len + 1) : -1]
        counter = closed[n - 1]
        if _all_bull(streak, strictness) and _is_bear(counter, strictness):
            direction = "up"
        elif _all_bear(streak, strictness) and _is_bull(counter, strictness):
            direction = "down"
        if direction is None:
            return {"alerts": [], "paper": None}
        body_candles = streak
        impulse_bar = closed[n - 2]
        entry_bar = counter
        streak_start = n - streak_len - 1
        streak_end = n - 1
    else:
        last = closed[-streak_len:]
        if _all_bull(last, strictness):
            direction = "up"
        elif _all_bear(last, strictness):
            direction = "down"
        if direction is None:
            return {"alerts": [], "paper": None}
        body_candles = last
        impulse_bar = closed[n - 1]
        entry_bar = impulse_bar
        streak_start = n - streak_len
        streak_end = n

    if require_pb:
        closes = [float(c["close"]) for c in closed]
        ma_series = _hma_series(closes, ma_length) if ma_type == "hma" else _ema_series(closes, ma_length)
        ma_idx = n - 2 if wait_opp else n - 1
        ma_at_entry = ma_series[ma_idx]
        if ma_at_entry is None or not math.isfinite(float(ma_at_entry)):
            return {"alerts": [], "paper": None}
        atr = _atr(closed, 14)
        touch_dist = max(atr * touch_atr, abs(float(ma_at_entry)) * 1e-6)
        max_ext_mult = max(0.5, min(5.0, float(cfg.get("pullback_max_extension_atr") or 1.8)))
        max_ext = max(atr * max_ext_mult, touch_dist)
        extension_atr = (
            abs(float(impulse_bar["close"]) - float(ma_at_entry)) / atr if atr > 0 else None
        )
        pullback_touched = False
        for i in range(streak_start, streak_end):
            ma = ma_series[i]
            if ma is None or not math.isfinite(float(ma)):
                continue
            bar = closed[i]
            if direction == "up" and float(bar["low"]) <= float(ma) + touch_dist:
                pullback_touched = True
                break
            if direction == "down" and float(bar["high"]) >= float(ma) - touch_dist:
                pullback_touched = True
                break
        close = float(impulse_bar["close"])
        not_over = abs(close - float(ma_at_entry)) <= max_ext
        if not pullback_touched and not not_over:
            return {"alerts": [], "paper": None}
        if direction == "up" and close < float(ma_at_entry) - touch_dist:
            return {"alerts": [], "paper": None}
        if direction == "down" and close > float(ma_at_entry) + touch_dist:
            return {"alerts": [], "paper": None}

    avg_body = _avg_body_to_range(body_candles)
    if min_body > 0 and avg_body < min_body:
        return {"alerts": [], "paper": None}
    if max_body > 0 and avg_body > max_body:
        return {"alerts": [], "paper": None}

    conf = round(min(1.0, avg_body / 0.45), 4)
    conf = max(conf, 0.55)
    if require_pb and pullback_touched:
        conf = min(1.0, round(conf + 0.03, 4))
    if wait_opp:
        conf = min(1.0, round(conf + 0.02, 4))

    side = "long" if direction == "up" else "short"
    color = "green" if side == "long" else "red"
    strict_label = "с доджи" if strictness == "with_doji" else "строго"
    label = f"ST {streak_len}×{'▲' if direction == 'up' else '▼'}"

    sig = ImpulseSignal(
        symbol=symbol.upper(),
        strategy_id="strong_trend_telegram",
        kind="profile",
        color=color,
        side=side,  # type: ignore[arg-type]
        entry_regime="continuation",
        close=float(entry_bar["close"]),
        signal_timestamp=int(entry_bar["time"]),
        value=float(avg_body),
        label=label,
        emoji="🟢" if side == "long" else "🔴",
        candle_count=len(closed),
        lvl_labels=[f"streak_{streak_len}", strictness],
        confidence=conf,
        is_prev=False,
        depth=0.0,
    )
    return {
        "alerts": [sig],
        "paper": sig,
        "reasons": [
            f"{streak_len} свечей подряд {'вверх' if direction == 'up' else 'вниз'} ({strict_label}).",
            f"Средняя доля тела в диапазоне: {avg_body * 100:.0f}%",
        ],
        "features": {
            "streak_len": streak_len,
            "trend": direction,
            "avg_body_to_range": round(avg_body, 4),
            "wait_opposite_then_continue": wait_opp,
            "require_pullback_to_ma": require_pb,
            "pullback_touched": pullback_touched,
            "pullback_extension_atr": round(extension_atr, 4) if extension_atr is not None else None,
            "ma_at_entry": round(float(ma_at_entry), 8) if ma_at_entry is not None else None,
        },
    }
