"""RdnScalp scenarios — роутер analyze_rdn по strategy_id."""

from __future__ import annotations

from typing import Any

from impulse_platform.rdn_types import RDN_STRATEGY_IDS
from impulse_platform.strategies.rdn.common import empty_result
from impulse_platform.strategies.rdn.density import analyze_rdn_density
from impulse_platform.strategies.rdn.impulse_break import analyze_rdn_impulse_break
from impulse_platform.strategies.rdn.knife import analyze_rdn_knife
from impulse_platform.strategies.rdn.pull import analyze_rdn_pull
from impulse_platform.strategies.rdn.retest import analyze_rdn_retest
from impulse_platform.strategies.rdn.spoof import analyze_rdn_spoof
from impulse_platform.strategies.rdn.structure import analyze_rdn_structure
from impulse_platform.strategies.rdn.sweep import analyze_rdn_sweep
from impulse_platform.strategies.rdn.trendline import analyze_rdn_trendline
from impulse_platform.strategies.rdn.vol_harvest import analyze_rdn_vol_harvest

_HANDLERS = {
    "rdn_pull": analyze_rdn_pull,
    "rdn_sweep": analyze_rdn_sweep,
    "rdn_structure": analyze_rdn_structure,
    "rdn_retest": analyze_rdn_retest,
    "rdn_spoof": analyze_rdn_spoof,
    "rdn_density": analyze_rdn_density,
    "rdn_impulse_break": analyze_rdn_impulse_break,
    "rdn_trendline": analyze_rdn_trendline,
    "rdn_vol_harvest": analyze_rdn_vol_harvest,
    "rdn_knife": analyze_rdn_knife,
}

_NEEDS_BOOK = frozenset({"rdn_spoof", "rdn_density", "rdn_knife"})
# Пробойные сценарии — глушатся флагом rdn_common.phase_pause_breakouts
_BREAKOUT_IDS = frozenset({"rdn_pull", "rdn_impulse_break", "rdn_vol_harvest"})
_MAJORS = frozenset({"BTCUSDT", "ETHUSDT", "BNBUSDT", "XRPUSDT", "SOLUSDT", "DOGEUSDT"})


def rdn_needs_book(strategy: str) -> bool:
    return str(strategy or "") in _NEEDS_BOOK


def analyze_rdn(
    symbol: str,
    closed: list[dict],
    partial: dict | None = None,
    *,
    strategy: str,
    cfg: dict[str, Any] | None = None,
    book: dict[str, Any] | None = None,
    move24h_pct: float | None = None,
) -> dict[str, Any]:
    """Единая точка входа для всех rdn_* сценариев."""
    sid = str(strategy or "").strip()
    if sid not in _HANDLERS:
        return empty_result()
    cfg = cfg or {}
    common = cfg.get("_common") if isinstance(cfg.get("_common"), dict) else {}
    # Фаза «пробои умерли» — не торговать breakout-сценарии
    if common.get("phase_pause_breakouts") and sid in _BREAKOUT_IDS:
        return empty_result()
    # prefer_majors (pull и др.): вне majors — тишина
    if cfg.get("prefer_majors") and str(symbol or "").upper() not in _MAJORS:
        return empty_result()
    fn = _HANDLERS[sid]
    if sid in ("rdn_spoof", "rdn_density"):
        return fn(symbol, closed, partial, cfg=cfg, book=book)
    if sid == "rdn_knife":
        return fn(symbol, closed, partial, cfg=cfg, book=book, move24h_pct=move24h_pct)
    return fn(symbol, closed, partial, cfg=cfg)


def settings_blob_for(bot_settings: Any, strategy: str) -> dict[str, Any]:
    """Достать model_dump настроек сценария + rdn_common."""
    sid = str(strategy or "")
    common = getattr(bot_settings, "rdn_common", None)
    common_d = common.model_dump() if common is not None and hasattr(common, "model_dump") else {}
    field = getattr(bot_settings, sid, None) if sid.startswith("rdn_") else None
    cfg = field.model_dump() if field is not None and hasattr(field, "model_dump") else {}
    if isinstance(field, dict):
        cfg = dict(field)
    out = dict(cfg)
    out["_common"] = common_d
    return out


__all__ = [
    "RDN_STRATEGY_IDS",
    "analyze_rdn",
    "rdn_needs_book",
    "settings_blob_for",
]
