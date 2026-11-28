"""Rdn: сбор волатильности — под-паттерны pull/sweep/structure/trendline на тех же барах."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnVolHarvestSignal
from impulse_platform.strategies.rdn.common import empty_result
from impulse_platform.strategies.rdn.impulse_break import analyze_rdn_impulse_break
from impulse_platform.strategies.rdn.pull import analyze_rdn_pull
from impulse_platform.strategies.rdn.structure import analyze_rdn_structure
from impulse_platform.strategies.rdn.sweep import analyze_rdn_sweep
from impulse_platform.strategies.rdn.trendline import analyze_rdn_trendline


def analyze_rdn_vol_harvest(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    # На микро-ТФ те же детекторы; stake_scale учитывает executor/риск снаружи
    chain: list[tuple[str, Any]] = []
    if bool(cfg.get("enable_break", True)):
        chain.append(("break", analyze_rdn_impulse_break))
        chain.append(("break", analyze_rdn_pull))
    if bool(cfg.get("enable_retest", True)):
        chain.append(("retest", analyze_rdn_sweep))
    if bool(cfg.get("enable_structure", True)):
        chain.append(("structure", analyze_rdn_structure))
    if bool(cfg.get("enable_trendline", True)):
        chain.append(("trendline", analyze_rdn_trendline))
    for sub, fn in chain:
        result = fn(symbol, closed, partial, cfg=cfg)
        alerts = list(result.get("alerts") or [])
        if not alerts:
            continue
        base = alerts[0]
        # Переупаковать в VolHarvestSignal
        side = getattr(base, "side", "long")
        sig = RdnVolHarvestSignal(
            symbol=symbol.upper(),
            side=side,
            close=float(getattr(base, "close", 0) or 0),
            signal_timestamp=int(getattr(base, "signal_timestamp", 0) or 0),
            label=f"vol:{sub} {getattr(base, 'label', '')}",
            confidence=float(getattr(base, "confidence", 0.5) or 0.5) * 0.95,
            micro_tf_sec=int(cfg.get("micro_tf_sec") or 15),
            sub_pattern=sub if sub in ("break", "retest", "trendline", "structure") else "",
            sl=getattr(base, "sl", None),
            tp=getattr(base, "tp", None),
            emoji="🌪",
        )
        return {"alerts": [sig], "paper": sig}
    return empty_result()
