"""Обёртка сигнала: Impulse hit → long/short + метаданные для UI/executor.

analyze_bar — один eval-бар.
analyze_symbol — полный пайплайн как ImpulseLvl1minStrategy::analyze
  (signal_timing, live-wick, eval_prev, send_all_bar_alerts, confidence).
"""

from __future__ import annotations

from typing import Any

from impulse_platform.domain import ImpulseSignal
from impulse_platform.impulse import config as cfg
from impulse_platform.impulse import live_wick
from impulse_platform.impulse.evaluator import find_all_signals, find_signal


def side_from_impulse_color(color: str, config: dict[str, Any] | None = None) -> str:
    return cfg.side_from_impulse_color(color, config)


def compute_depth(kind: str, value: float) -> float:
    """Глубина сигнала 0..1 (как packDecision в PHP)."""
    if kind == "max":
        return min(1.0, max(0.0, (float(value) - 100.0) / 80.0))
    return min(1.0, max(0.0, (float(value) - 3.0) / 3.0))


def compute_confidence(depth: float, min_confidence: float = 0.0) -> float:
    """Пока без payout (PO) — confidence ≈ depth; порог min_confidence режет снаружи."""
    return max(0.0, min(1.0, float(depth)))


def analyze_bar(
    symbol: str,
    closed_history: list[dict[str, Any]],
    eval_candle: dict[str, Any],
    config: dict[str, Any] | None = None,
    mtf: dict[str, list[dict[str, Any]]] | None = None,
    all_hits: bool = False,
    *,
    eval_body_override: float | None = None,
    eval_direction_override: int | None = None,
    is_prev: bool = False,
) -> ImpulseSignal | list[ImpulseSignal] | None:
    """
    Анализ одной свечи (в т.ч. формирующейся — live-скан).
    all_hits=False → первый сигнал (как paper/бэктест), иначе список.
    """
    merged = cfg.merge_impulse_config(config)
    if all_hits:
        raw_list = find_all_signals(
            closed_history,
            eval_candle,
            merged,
            mtf,
            eval_body_override=eval_body_override,
            eval_direction_override=eval_direction_override,
        )
        return [_to_signal(symbol, hit, merged, is_prev=is_prev) for hit in raw_list]
    raw = find_signal(closed_history, eval_candle, merged, mtf)
    if raw is None:
        return None
    return _to_signal(symbol, raw, merged, is_prev=is_prev)


def analyze_symbol(
    symbol: str,
    closed_candles: list[dict[str, Any]],
    partial_candle: dict[str, Any] | None,
    config: dict[str, Any] | None = None,
    mtf: dict[str, list[dict[str, Any]]] | None = None,
    *,
    bot_id: str = "",
) -> dict[str, Any]:
    """
    Полный анализ символа как platform ImpulseLvl1minStrategy.

    Returns:
      {
        paper: ImpulseSignal | None,   # первый хит для paper-trade
        alerts: list[ImpulseSignal],   # все алерты (с учётом send_all)
        live_hits / prev_hits: lists,
      }
    """
    merged = cfg.merge_impulse_config(config)
    timing = cfg.signal_timing(merged)
    candles = _candles_for_timing(closed_candles, partial_candle, timing)
    need = cfg.history_period(merged) + 1
    if len(candles) < need:
        return {"paper": None, "alerts": [], "live_hits": [], "prev_hits": []}

    eval_c = dict(candles[-1])
    history = candles[:-1]
    mtf = mtf or {}

    eval_body_override = None
    eval_dir_override = None
    wick_on = (
        cfg.flag(merged, "live_candle_wick_signals", False)
        and timing != "closed"
        and partial_candle is not None
    )
    wick_state = None
    if wick_on:
        stored = live_wick.load(bot_id, symbol)
        wick_state = live_wick.advance_state(stored, eval_c)
        eval_c = dict(wick_state["candle"])
        candles[-1] = eval_c
        eval_body_override = float(wick_state["measure"])
        eval_dir_override = int(wick_state["direction"])

    live_raw = find_all_signals(
        history,
        eval_c,
        merged,
        mtf,
        eval_body_override=eval_body_override,
        eval_direction_override=eval_dir_override,
    )
    if wick_on and wick_state is not None:
        live_raw, wick_state = live_wick.filter_hits(
            live_raw, float(wick_state["measure"]), merged, wick_state
        )
        live_wick.save(bot_id, symbol, wick_state)

    live_hits = [_to_signal(symbol, h, merged, is_prev=False) for h in live_raw]

    prev_hits: list[ImpulseSignal] = []
    eval_prev = cfg.flag(merged, "eval_prev_candle", True)
    if (
        eval_prev
        and timing != "closed"
        and partial_candle is not None
        and len(history) >= need
    ):
        prev_eval = history[-1]
        prev_history = history[:-1]
        for h in find_all_signals(prev_history, prev_eval, merged, mtf):
            h = dict(h)
            h["is_prev"] = True
            prev_hits.append(_to_signal(symbol, h, merged, is_prev=True))

    # paper: live first, иначе prev (paper_prefer_live)
    prefer_live = cfg.flag(merged, "paper_prefer_live", True)
    if prefer_live:
        paper = live_hits[0] if live_hits else (prev_hits[0] if prev_hits else None)
    else:
        paper = prev_hits[0] if prev_hits else (live_hits[0] if live_hits else None)

    min_conf = float(merged.get("min_confidence") or 0.0)
    if paper is not None and paper.confidence < min_conf:
        paper = None

    alerts: list[ImpulseSignal] = []
    if cfg.flag(merged, "send_all_bar_alerts", True):
        # Все live + prev (кроме дубля paper если он единственный источник)
        for h in live_hits:
            if h.confidence >= min_conf:
                alerts.append(h)
        for h in prev_hits:
            if live_hits and h is paper:
                continue
            if h.confidence >= min_conf:
                alerts.append(h)
    elif paper is not None:
        alerts = [paper]

    return {
        "paper": paper,
        "alerts": alerts,
        "live_hits": live_hits,
        "prev_hits": prev_hits,
    }


def _candles_for_timing(
    closed: list[dict[str, Any]],
    partial: dict[str, Any] | None,
    timing: str,
) -> list[dict[str, Any]]:
    """live: closed + partial; closed: только закрытые."""
    norm_closed = [_norm(c) for c in closed if _norm(c)]
    if timing == "closed":
        return norm_closed
    if partial is None:
        return norm_closed
    p = _norm(partial)
    if p is None:
        return norm_closed
    by_t = {int(c["time"]): c for c in norm_closed}
    by_t[int(p["time"])] = p
    return [by_t[k] for k in sorted(by_t)]


def _norm(c: dict[str, Any] | None) -> dict[str, Any] | None:
    if not c:
        return None
    try:
        return {
            "time": int(c["time"]),
            "open": float(c["open"]),
            "high": float(c["high"]),
            "low": float(c["low"]),
            "close": float(c["close"]),
            "volume": float(c.get("volume") or 0),
        }
    except (KeyError, TypeError, ValueError):
        return None


def _to_signal(
    symbol: str,
    hit: dict[str, Any],
    config: dict[str, Any],
    *,
    is_prev: bool = False,
) -> ImpulseSignal:
    color = str(hit.get("color") or "green")
    side = side_from_impulse_color(color, config)
    emoji = str(hit.get("emoji") or "")
    label = str(hit.get("label") or hit.get("strategy_id") or "")
    n = int(hit.get("candle_count") or 0)
    kind = str(hit.get("kind") or "")
    sid = str(hit.get("strategy_id") or "")
    is_prev = bool(hit.get("is_prev") or is_prev)
    if kind == "max" or sid.startswith("MAX"):
        output = sid or "MAX"
    else:
        prefix = f"{emoji} " if emoji else ""
        output = f"{prefix}{label}{n}-" if n > 0 else f"{prefix}{label}"
    if is_prev:
        output = f"{output} prev".strip()

    value = float(hit.get("value") or 0)
    depth = compute_depth(kind, value)
    confidence = compute_confidence(depth)

    return ImpulseSignal(
        symbol=symbol,
        strategy_id=sid,
        kind=kind,
        color=color,
        side=side,  # type: ignore[arg-type]
        entry_regime=cfg.entry_side_mode(config),
        close=float(hit.get("close") or 0),
        signal_timestamp=int(hit.get("signal_timestamp") or 0),
        value=value,
        label=output.strip(),
        emoji=emoji,
        candle_count=n,
        lvl_labels=list(hit.get("lvl_labels") or []),
        lvl_zones=list(hit.get("lvl_zones") or []),
        average_body=float(hit.get("average_body") or 0),
        is_prev=is_prev,
        depth=depth,
        confidence=confidence,
    )
