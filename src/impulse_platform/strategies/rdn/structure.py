"""Rdn: слом структуры коррекции после импульса."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RdnStructureSignal
from impulse_platform.strategies.rdn.common import atr, empty_result, live_bar


def analyze_rdn_structure(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = cfg or {}
    min_corr = max(2, int(cfg.get("min_correction_bars") or 3))
    stop_pct = max(0.05, float(cfg.get("stop_beyond_impulse_pct") or 0.1)) / 100.0
    if len(closed) < min_corr + 8:
        return empty_result()
    a = atr(closed) or 0.0
    # Ищем импульс: сильная свеча, затем коррекция, затем слом хая/лоя коррекции
    for i in range(len(closed) - min_corr - 2, max(5, len(closed) - 40), -1):
        impulse = closed[i]
        body = abs(float(impulse["close"]) - float(impulse["open"]))
        if a > 0 and body < 0.8 * a:
            continue
        bull = float(impulse["close"]) > float(impulse["open"])
        corr = closed[i + 1 : i + 1 + min_corr + 2]
        if len(corr) < min_corr + 1:
            continue
        # Слом проверяем на формирующейся свече, не на уже закрытой closed[-1].
        last = live_bar(closed, partial)
        if bull:
            corr_high = max(float(b["high"]) for b in corr[:-1])
            # Слом хая коррекции вверх
            if float(last["close"]) > corr_high and float(last["close"]) > float(last["open"]):
                price = float(last["close"])
                sl = float(impulse["low"]) * (1.0 - stop_pct)
                tp = price + (price - sl)
                sig = RdnStructureSignal(
                    symbol=symbol.upper(),
                    side="long",
                    close=price,
                    signal_timestamp=int(last["time"]),
                    label=f"struct↑ {corr_high:.4g}",
                    confidence=0.64,
                    broken_level=corr_high,
                    impulse_bar_time=int(impulse["time"]),
                    sl=sl,
                    tp=tp,
                )
                return {"alerts": [sig], "paper": sig}
        else:
            corr_low = min(float(b["low"]) for b in corr[:-1])
            if float(last["close"]) < corr_low and float(last["close"]) < float(last["open"]):
                price = float(last["close"])
                sl = float(impulse["high"]) * (1.0 + stop_pct)
                tp = price - (sl - price)
                sig = RdnStructureSignal(
                    symbol=symbol.upper(),
                    side="short",
                    close=price,
                    signal_timestamp=int(last["time"]),
                    label=f"struct↓ {corr_low:.4g}",
                    confidence=0.64,
                    broken_level=corr_low,
                    impulse_bar_time=int(impulse["time"]),
                    sl=sl,
                    tp=tp,
                )
                return {"alerts": [sig], "paper": sig}
    return empty_result()
