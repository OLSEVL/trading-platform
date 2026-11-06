"""Обёртка сигнала: Impulse hit → long/short + метаданные для UI/executor."""

from __future__ import annotations

from typing import Any

from impulse_platform.domain import ImpulseSignal
from impulse_platform.impulse import config as cfg
from impulse_platform.impulse.evaluator import find_all_signals, find_signal


def side_from_impulse_color(color: str, config: dict[str, Any] | None = None) -> str:
    return cfg.side_from_impulse_color(color, config)


def analyze_bar(
    symbol: str,
    closed_history: list[dict[str, Any]],
    eval_candle: dict[str, Any],
    config: dict[str, Any] | None = None,
    mtf: dict[str, list[dict[str, Any]]] | None = None,
    all_hits: bool = False,
) -> ImpulseSignal | list[ImpulseSignal] | None:
    """
    Анализ одной свечи.
    all_hits=False → первый сигнал (как paper/бэктест), иначе список.
    """
    merged = cfg.merge_impulse_config(config)
    if all_hits:
        raw_list = find_all_signals(closed_history, eval_candle, merged, mtf)
        return [_to_signal(symbol, hit, merged) for hit in raw_list]
    raw = find_signal(closed_history, eval_candle, merged, mtf)
    if raw is None:
        return None
    return _to_signal(symbol, raw, merged)


def _to_signal(symbol: str, hit: dict[str, Any], config: dict[str, Any]) -> ImpulseSignal:
    color = str(hit.get("color") or "green")
    side = side_from_impulse_color(color, config)
    emoji = str(hit.get("emoji") or "")
    label = str(hit.get("label") or hit.get("strategy_id") or "")
    n = int(hit.get("candle_count") or 0)
    kind = str(hit.get("kind") or "")
    sid = str(hit.get("strategy_id") or "")
    if kind == "max" or sid.startswith("MAX"):
        output = sid or "MAX"
    else:
        prefix = f"{emoji} " if emoji else ""
        output = f"{prefix}{label}{n}-" if n > 0 else f"{prefix}{label}"

    return ImpulseSignal(
        symbol=symbol,
        strategy_id=sid,
        kind=kind,
        color=color,
        side=side,  # type: ignore[arg-type]
        entry_regime=cfg.entry_side_mode(config),
        close=float(hit.get("close") or 0),
        signal_timestamp=int(hit.get("signal_timestamp") or 0),
        value=float(hit.get("value") or 0),
        label=output.strip(),
        emoji=emoji,
        candle_count=n,
        lvl_labels=list(hit.get("lvl_labels") or []),
        lvl_zones=list(hit.get("lvl_zones") or []),
        average_body=float(hit.get("average_body") or 0),
    )
