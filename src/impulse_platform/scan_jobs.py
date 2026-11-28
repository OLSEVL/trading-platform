"""CPU-шарды скана. Импортируются spawn-процессами, без scanner/DB.

Как на старой platform: parent только отдаёт уже тёплые бары, воркер считает
сигнал. MySQL, feather и REST сюда не входят.
"""

from __future__ import annotations

from typing import Any


def _as_bars(rows: list) -> list[dict]:
    """Кортежи (t,o,h,l,c,v) или уже dict — в бары для стратегии."""
    if not rows:
        return []
    if isinstance(rows[0], dict):
        return rows
    return [
        {"time": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]}
        for r in rows
    ]


def _mtf(m1: list[dict]) -> dict[str, list]:
    from impulse_platform.impulse.levels import aggregate_m1_to_tf

    out = {}
    for tf, take in (("5", 120), ("15", 80), ("60", 12)):
        out[tf] = aggregate_m1_to_tf(m1, int(tf) * 60)[-take:]
    return out


def analyze_strong_level_batch(payloads: list[dict]) -> list[tuple[str, dict]]:
    """Пакет пар Strong Level. MTF собирается здесь, parent шлёт только M1."""
    from impulse_platform.strategies.strong_level import analyze_strong_level

    out: list[tuple[str, dict]] = []
    for p in payloads:
        symbol = str(p["symbol"])
        m1 = _as_bars(p.get("m1") or p.get("closed") or [])
        closed = m1[:-1] if len(m1) > 1 else m1
        partial = m1[-1] if m1 else {}
        result = analyze_strong_level(
            symbol,
            closed,
            partial,
            mtf=p.get("mtf") or _mtf(m1),
            cfg=p.get("cfg") or {},
        )
        out.append((symbol, result if isinstance(result, dict) else {}))
    return out


def analyze_strong_trend_batch(payloads: list[dict[str, Any]]) -> list[tuple[str, dict]]:
    """Пакет пар Strong Trend. Считается в отдельном процессе, чтобы не держать API."""
    from impulse_platform.strategies.strong_trend_telegram import analyze_strong_trend_telegram

    out: list[tuple[str, dict]] = []
    for p in payloads:
        symbol = str(p["symbol"])
        rows = _as_bars(p.get("bars") or [])
        closed = rows[:-1] if len(rows) > 1 else rows
        partial = rows[-1] if rows else {}
        result = analyze_strong_trend_telegram(symbol, closed, partial, cfg=p.get("cfg") or {})
        out.append((symbol, result if isinstance(result, dict) else {}))
    return out


def analyze_impulse_batch(payloads: list[dict[str, Any]]) -> list[tuple[str, dict]]:
    """Пакет пар Impulse → (symbol, result)."""
    from impulse_platform.impulse.strategy import analyze_symbol

    out: list[tuple[str, dict]] = []
    for p in payloads:
        symbol = str(p["symbol"])
        result = analyze_symbol(
            symbol,
            p["closed"],
            p["partial"],
            p.get("cfg") or {},
            mtf=p.get("mtf") or {},
            bot_id=p.get("bot_id"),
        )
        out.append((symbol, result if isinstance(result, dict) else {}))
    return out


def analyze_rdn_batch(payloads: list[dict[str, Any]]) -> list[tuple[str, dict]]:
    """Пакет пар RdnScalp (свечи ± book snapshot) → (symbol, result)."""
    from impulse_platform.strategies.rdn import analyze_rdn

    out: list[tuple[str, dict]] = []
    for p in payloads:
        symbol = str(p["symbol"])
        rows = _as_bars(p.get("bars") or p.get("closed") or [])
        closed = rows[:-1] if len(rows) > 1 else rows
        partial = rows[-1] if rows else (p.get("partial") or {})
        if not isinstance(partial, dict):
            partial = {}
        result = analyze_rdn(
            symbol,
            closed,
            partial,
            strategy=str(p.get("strategy") or ""),
            cfg=p.get("cfg") or {},
            book=p.get("book"),
            move24h_pct=p.get("move24h_pct"),
        )
        out.append((symbol, result if isinstance(result, dict) else {}))
    return out
