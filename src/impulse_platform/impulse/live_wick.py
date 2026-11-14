"""Live-wick сигналы — порт App\\Support\\ImpulseLvl1minLiveWick.

На формирующемся баре мера = max(ход вверх от open, ход вниз от open),
а не тело close−open. Состояние держим в памяти процесса (TTL ~180с).
"""

from __future__ import annotations

import threading
import time
from typing import Any

from impulse_platform.impulse import config as cfg

EPSILON = 1e-12
_TTL_SEC = 180

# bot_id → symbol → state
_STORE: dict[str, dict[str, dict[str, Any]]] = {}
_LOCK = threading.Lock()


def measure_and_direction(candle: dict[str, Any]) -> tuple[float, int]:
    """Макс. ход от open и сторона (1 вверх / -1 вниз / 0 ничья)."""
    open_ = float(candle.get("open") or 0)
    up = max(0.0, float(candle.get("high") or open_) - open_)
    down = max(0.0, open_ - float(candle.get("low") or open_))
    if up > down + EPSILON:
        return up, 1
    if down > up + EPSILON:
        return down, -1
    return max(up, down), 0


def merge_ohlc(previous: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Неполный poll не уменьшает уже виденные high/low."""
    if int(previous.get("time") or 0) != int(incoming.get("time") or 0):
        return dict(incoming)
    return {
        "time": int(incoming["time"]),
        "open": float(previous["open"]),
        "high": max(float(previous["high"]), float(incoming["high"])),
        "low": min(float(previous["low"]), float(incoming["low"])),
        "close": float(incoming["close"]),
        "volume": float(incoming.get("volume") or previous.get("volume") or 0),
    }


def advance_state(stored: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    start = int(incoming.get("time") or 0)
    same = stored is not None and int(stored.get("candle_start") or 0) == start
    if same:
        prev_c = stored.get("candle") if isinstance(stored.get("candle"), dict) else incoming
        candle = merge_ohlc(prev_c, incoming)
        last_emitted = float(stored.get("last_emitted_measure") or 0)
        best = stored.get("best_profile_priority")
        best = None if best is None or best == "" else int(best)
    else:
        candle = dict(incoming)
        last_emitted = 0.0
        best = None
    measure, direction = measure_and_direction(candle)
    return {
        "candle": candle,
        "measure": measure,
        "direction": direction,
        "last_emitted_measure": last_emitted,
        "best_profile_priority": best,
        "candle_start": start,
        "updated_at": time.time(),
    }


def filter_hits(
    hits: list[dict[str, Any]],
    measure: float,
    config: dict[str, Any],
    state: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    MAX проходит всегда; профили — только при новом экстремуме меры
    и строго лучшем (меньшем) live_priority.
    """
    last_emitted = float(state.get("last_emitted_measure") or 0)
    best = state.get("best_profile_priority")
    best = None if best is None or best == "" else int(best)
    out: list[dict[str, Any]] = []
    for hit in hits:
        kind = str(hit.get("kind") or "")
        if kind == "max":
            out.append(hit)
            continue
        profile_id = str(hit.get("strategy_id") or hit.get("id") or "")
        if not profile_id:
            continue
        if measure <= last_emitted + EPSILON:
            continue
        priority = cfg.profile_live_priority(config, profile_id)
        if best is not None and priority >= best:
            continue
        out.append(hit)
        last_emitted = measure
        best = priority
    state = dict(state)
    state["last_emitted_measure"] = last_emitted
    state["best_profile_priority"] = best
    return out, state


def load(bot_id: str, symbol: str) -> dict[str, Any] | None:
    with _LOCK:
        st = _STORE.get(str(bot_id), {}).get(symbol.upper())
        if not st:
            return None
        if time.time() - float(st.get("updated_at") or 0) > _TTL_SEC:
            _STORE.get(str(bot_id), {}).pop(symbol.upper(), None)
            return None
        return dict(st)


def save(bot_id: str, symbol: str, state: dict[str, Any]) -> None:
    with _LOCK:
        _STORE.setdefault(str(bot_id), {})[symbol.upper()] = dict(state)
