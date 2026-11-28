"""Strong Level entry для Impulse/Bybit (порт platform StrongLevelAnalyzer).

Вход: bounce/breakout у конфлюенса DGT S/R + SMC + MTF swings.
Выход: ImpulseSignal (long/short) — не CALL/PUT / expiry.
"""

from __future__ import annotations

from typing import Any

from impulse_platform.domain import ImpulseSignal
from impulse_platform.indicators.price_action_dgt import compute_payload
from impulse_platform.indicators.tradingview_smc import calc_smc_flow

SOURCE_WEIGHTS = {
    "h1_swing": 1.0,
    "m15_swing": 0.85,
    "mxwll_1d": 0.95,
    "mxwll_4h": 0.80,
    "pa_dgt_sr": 0.75,
    "vp_poc": 0.70,
    "vp_vah": 0.60,
    "vp_val": 0.60,
    "rs_sr": 0.70,
    "three_br_sr": 0.65,
    "ext_swing": 0.80,
}


def default_strong_level_cfg() -> dict[str, Any]:
    return {
        "entry_mode": "both",  # bounce | breakout | both
        "min_closed_bars": 200,
        "min_level_strength": 68.0,
        "max_level_strength": 0.0,
        "min_sources": 2,
        "cluster_atr_mult_m5": 0.20,
        "touch_atr_mult_m1": 0.35,
        "require_h1_alignment": True,
        "block_h1_flat": False,
        "bounce_min_wick_ratio_m5": 0.28,
        "bounce_require_m1_confirm": True,
        "h1_flat_strength_extra": 5.0,
        "breakout_require_retest": True,
        "breakout_vol_above_sma": True,
    }


def _atr(bars: list[dict], length: int = 14) -> float:
    n = len(bars)
    if n < length + 1:
        return 0.0
    trs: list[float] = []
    for i in range(1, n):
        h = float(bars[i]["high"])
        l = float(bars[i]["low"])
        pc = float(bars[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    window = trs[-length:]
    return sum(window) / len(window) if window else 0.0


def _wick_lower(bar: dict) -> float:
    o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
    rng = h - l
    if rng <= 0:
        return 0.0
    return (min(o, c) - l) / rng


def _wick_upper(bar: dict) -> float:
    o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
    rng = h - l
    if rng <= 0:
        return 0.0
    return (h - max(o, c)) / rng


def _swing_levels(bars: list[dict], source: str) -> list[dict[str, Any]]:
    n = len(bars)
    if n < 5:
        return []
    w = SOURCE_WEIGHTS.get(source, 0.7)
    out: list[dict[str, Any]] = []
    for i in range(2, n - 2):
        hi = float(bars[i]["high"])
        lo = float(bars[i]["low"])
        is_hi = (
            hi >= float(bars[i - 1]["high"])
            and hi >= float(bars[i - 2]["high"])
            and hi >= float(bars[i + 1]["high"])
            and hi >= float(bars[i + 2]["high"])
        )
        is_lo = (
            lo <= float(bars[i - 1]["low"])
            and lo <= float(bars[i - 2]["low"])
            and lo <= float(bars[i + 1]["low"])
            and lo <= float(bars[i + 2]["low"])
        )
        if is_hi:
            out.append({"price": hi, "kind": "resistance", "source": source, "weight": w})
        if is_lo:
            out.append({"price": lo, "kind": "support", "source": source, "weight": w})
    return out[-6:]


def _collect_from_dgt(pa: dict[str, Any]) -> list[dict[str, Any]]:
    levels: list[dict[str, Any]] = []
    for line in pa.get("lines") or []:
        if not isinstance(line, dict) or line.get("source") != "sr":
            continue
        price = float(line.get("price") or 0)
        if price <= 0:
            continue
        levels.append(
            {
                "price": price,
                "kind": "neutral",
                "source": "pa_dgt_sr",
                "weight": SOURCE_WEIGHTS["pa_dgt_sr"],
            }
        )
    vp = (pa.get("volume_profile") or {}).get("meta") or {}
    for key, src in (("poc_price", "vp_poc"), ("vah_price", "vp_vah"), ("val_price", "vp_val")):
        if key in vp and vp[key]:
            levels.append(
                {
                    "price": float(vp[key]),
                    "kind": "neutral",
                    "source": src,
                    "weight": SOURCE_WEIGHTS[src],
                }
            )
    return levels


def _collect_from_smc(smc: dict[str, Any]) -> list[dict[str, Any]]:
    """Адаптация под payload calc_smc_flow (lines dict + zones + markers)."""
    levels: list[dict[str, Any]] = []
    lines = smc.get("lines") or {}
    # RS support/resistance — последние значения серий
    for key, kind, src in (
        ("rs_support", "support", "rs_sr"),
        ("rs_resistance", "resistance", "rs_sr"),
    ):
        pts = lines.get(key) or []
        if pts:
            price = float(pts[-1].get("value") or 0)
            if price > 0:
                levels.append(
                    {
                        "price": price,
                        "kind": kind,
                        "source": src,
                        "weight": SOURCE_WEIGHTS[src],
                    }
                )
    # Mxwll / ext swing horizontal lines
    for k, pts in lines.items():
        if not pts:
            continue
        price = float(pts[-1].get("value") or 0)
        if price <= 0:
            continue
        if k.startswith("ext_swing_hi") or k.startswith("hl_1d") or "1D" in k:
            src = "mxwll_1d" if ("1d" in k.lower() or "1D" in k) else "ext_swing"
            levels.append(
                {
                    "price": price,
                    "kind": "resistance" if "hi" in k or "H" in k else "neutral",
                    "source": src if src in SOURCE_WEIGHTS else "ext_swing",
                    "weight": SOURCE_WEIGHTS.get(src, 0.8),
                }
            )
        elif k.startswith("ext_swing_lo"):
            levels.append(
                {
                    "price": price,
                    "kind": "support",
                    "source": "ext_swing",
                    "weight": SOURCE_WEIGHTS["ext_swing"],
                }
            )

    for z in smc.get("zones") or []:
        kind = str(z.get("kind") or "")
        if kind not in ("three_br_sr_bull", "three_br_sr_bear"):
            # также mid FVG/OB как слабые уровни не берём — только 3BR SR
            continue
        hi = float(z.get("price_high") or 0)
        lo = float(z.get("price_low") or 0)
        if hi <= 0 or lo <= 0:
            continue
        levels.append(
            {
                "price": (hi + lo) / 2.0,
                "kind": "support" if kind.endswith("bull") else "resistance",
                "source": "three_br_sr",
                "weight": SOURCE_WEIGHTS["three_br_sr"],
            }
        )

    for m in smc.get("markers") or []:
        txt = str(m.get("text") or "")
        price = float(m.get("price") or 0)
        if price <= 0:
            continue
        if txt in ("HH", "LH", "LL", "HL"):
            levels.append(
                {
                    "price": price,
                    "kind": "resistance" if txt.endswith("H") else "support",
                    "source": "ext_swing",
                    "weight": SOURCE_WEIGHTS["ext_swing"],
                }
            )
    return levels


def _cluster(raw: list[dict[str, Any]], radius: float) -> list[dict[str, Any]]:
    if not raw:
        return []
    raw = sorted(raw, key=lambda x: x["price"])
    clusters: list[dict[str, Any]] = []
    for item in raw:
        merged = False
        for cl in clusters:
            if abs(item["price"] - cl["price"]) <= radius:
                n = cl["count"]
                cl["price"] = (cl["price"] * n + item["price"]) / (n + 1)
                cl["count"] = n + 1
                cl["sources"][item["source"]] = True
                cl["weight_sum"] += item["weight"]
                if item["kind"] == "support":
                    cl["support_votes"] += 1
                elif item["kind"] == "resistance":
                    cl["resistance_votes"] += 1
                merged = True
                break
        if not merged:
            clusters.append(
                {
                    "price": item["price"],
                    "count": 1,
                    "sources": {item["source"]: True},
                    "weight_sum": item["weight"],
                    "support_votes": 1 if item["kind"] == "support" else 0,
                    "resistance_votes": 1 if item["kind"] == "resistance" else 0,
                    "touches": 0,
                    "distance": 0.0,
                    "strength": 0.0,
                    "kind": "neutral",
                }
            )
    max_sources = len(SOURCE_WEIGHTS)
    for cl in clusters:
        src_n = len(cl["sources"])
        cl["kind"] = (
            "support"
            if cl["support_votes"] > cl["resistance_votes"]
            else ("resistance" if cl["resistance_votes"] > cl["support_votes"] else "neutral")
        )
        cl["sources"] = list(cl["sources"].keys())
        cl["strength"] = min(
            100.0,
            28.0 * (src_n / max(1, max_sources))
            + 24.0 * min(1.0, cl["weight_sum"] / 2.0)
            + 20.0 * min(1.0, src_n / 2.0)
            + 28.0 * min(1.0, cl["count"] / 3.0),
        )
    return clusters


def _enrich_touches(clusters: list[dict[str, Any]], m1: list[dict], touch_r: float) -> None:
    price = float(m1[-1]["close"])
    lookback = m1[-120:]
    for cl in clusters:
        level = float(cl["price"])
        cl["distance"] = abs(price - level)
        touches = 0
        for bar in lookback:
            if float(bar["high"]) >= level - touch_r and float(bar["low"]) <= level + touch_r:
                touches += 1
        cl["touches"] = touches
        cl["strength"] = min(100.0, cl["strength"] + 10.0 * min(1.0, touches / 5.0))


def _h1_bias(h1: list[dict]) -> str:
    if len(h1) < 8:
        return "flat"
    tail = h1[-12:]
    ups = sum(1 for b in tail if float(b["close"]) > float(b["open"]))
    downs = sum(1 for b in tail if float(b["close"]) < float(b["open"]))
    if ups >= downs + 3:
        return "up"
    if downs >= ups + 3:
        return "down"
    return "flat"


def _regime(m5: list[dict], cluster: dict, touch_r: float) -> str:
    close = float(m5[-1]["close"])
    level = float(cluster["price"])
    kind = cluster["kind"]
    if kind == "resistance" and close > level + touch_r * 0.15:
        return "breakout"
    if kind == "support" and close < level - touch_r * 0.15:
        return "breakout"
    if kind == "neutral":
        if close > level + touch_r * 0.2:
            return "breakout"
        if close < level - touch_r * 0.2:
            return "breakout"
    return "bounce"


def _try_bounce(
    m5: list[dict],
    m1: list[dict],
    cluster: dict,
    h1_bias: str,
    min_wick: float,
    require_h1: bool,
    require_m1: bool,
) -> tuple[str, list[str], str] | None:
    last_m5, last_m1 = m5[-1], m1[-1]
    level = float(cluster["price"])
    kind = cluster["kind"]
    price = float(last_m1["close"])
    side = None
    if kind == "support" or (kind == "neutral" and price >= level):
        side = "long"
    elif kind == "resistance" or (kind == "neutral" and price <= level):
        side = "short"
    if side is None:
        return None
    if require_h1:
        if side == "long" and h1_bias == "down":
            return None
        if side == "short" and h1_bias == "up":
            return None
    wick = _wick_lower(last_m5) if side == "long" else _wick_upper(last_m5)
    if wick < min_wick:
        return None
    m5_bull = float(last_m5["close"]) >= float(last_m5["open"])
    m5_bear = float(last_m5["close"]) <= float(last_m5["open"])
    if side == "long" and not m5_bull:
        return None
    if side == "short" and not m5_bear:
        return None
    if require_m1:
        m1_bull = float(last_m1["close"]) >= float(last_m1["open"])
        m1_bear = float(last_m1["close"]) <= float(last_m1["open"])
        if side == "long" and not m1_bull:
            return None
        if side == "short" and not m1_bear:
            return None
    reasons = [
        f"Сильный уровень {level:.5f} (strength {cluster['strength']:.0f}, источников {len(cluster['sources'])}).",
        f"Режим: отскок; M5 rejection wick={wick * 100:.0f}%.",
        f"H1 bias: {h1_bias}.",
        f"Источники: {', '.join(cluster['sources'])}.",
    ]
    return side, reasons, "rejection"


def _try_breakout(
    m5: list[dict],
    m1: list[dict],
    cluster: dict,
    h1_bias: str,
    require_retest: bool,
    vol_above_sma: bool,
    touch_r: float,
    require_h1: bool,
) -> tuple[str, list[str], str] | None:
    if len(m5) < 3:
        return None
    last_m5, prev_m5, last_m1 = m5[-1], m5[-2], m1[-1]
    level = float(cluster["price"])
    kind = cluster["kind"]
    close = float(last_m5["close"])
    side = None
    if kind == "resistance" or (kind == "neutral" and close > level):
        side = "long"
    elif kind == "support" or (kind == "neutral" and close < level):
        side = "short"
    if side is None:
        return None
    if require_h1:
        if side == "long" and h1_bias == "down":
            return None
        if side == "short" and h1_bias == "up":
            return None
    fresh = (side == "long" and float(prev_m5["close"]) < level) or (
        side == "short" and float(prev_m5["close"]) > level
    )
    if not fresh and require_retest:
        # упрощённый retest: последняя M5 снова у уровня
        if abs(close - level) > touch_r * 1.5:
            return None
    if vol_above_sma:
        vols = [float(b.get("volume") or 0) for b in m5[-21:-1]]
        avg = sum(vols) / len(vols) if vols else 0.0
        if avg > 0 and float(last_m5.get("volume") or 0) < avg * 0.9:
            return None
    # M1 в сторону пробоя
    if side == "long" and float(last_m1["close"]) < float(last_m1["open"]):
        return None
    if side == "short" and float(last_m1["close"]) > float(last_m1["open"]):
        return None
    reasons = [
        f"Пробой уровня {level:.5f} (strength {cluster['strength']:.0f}).",
        f"H1 bias: {h1_bias}.",
        f"Источники: {', '.join(cluster['sources'])}.",
    ]
    return side, reasons, "breakout"


def analyze_strong_level(
    symbol: str,
    m1_closed: list[dict[str, Any]],
    partial: dict[str, Any] | None,
    *,
    mtf: dict[str, list[dict[str, Any]]] | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Возвращает {alerts: [ImpulseSignal], paper: ImpulseSignal|None} как analyze_symbol.
    """
    cfg = {**default_strong_level_cfg(), **(cfg or {})}
    mtf = mtf or {}
    min_bars = max(80, int(cfg.get("min_closed_bars") or 200))
    if len(m1_closed) < min_bars:
        return {"alerts": [], "paper": None}

    m5 = list(mtf.get("5") or [])
    m15 = list(mtf.get("15") or [])
    h1 = list(mtf.get("60") or [])
    if len(m5) < 20:
        return {"alerts": [], "paper": None}

    entry_mode = str(cfg.get("entry_mode") or "both")
    min_strength = float(cfg.get("min_level_strength") or 68)
    max_strength = float(cfg.get("max_level_strength") or 0)
    min_sources = int(cfg.get("min_sources") or 2)

    atr_m1 = _atr(m1_closed, 14)
    atr_m5 = _atr(m5, 14)
    if atr_m1 <= 0 or atr_m5 <= 0:
        return {"alerts": [], "paper": None}

    cluster_r = float(cfg.get("cluster_atr_mult_m5") or 0.2) * atr_m5
    touch_r = float(cfg.get("touch_atr_mult_m1") or 0.35) * atr_m1

    pa = compute_payload(m1_closed, {"sr_fixed_lookback_bars": 360, "vp_fixed_lookback_bars": 360})
    # calc_smc_flow / core.times ожидают dict с .get, не pydantic Candle
    smc = calc_smc_flow(
        m1_closed,
        showLuxFVG=False,
        showLuxOB=False,
        showUTLabels=False,
        showFibs=False,
        __interval="1",
    )

    raw = _collect_from_dgt(pa) + _collect_from_smc(smc)
    raw.extend(_swing_levels(h1, "h1_swing"))
    raw.extend(_swing_levels(m15, "m15_swing"))
    if not raw:
        return {"alerts": [], "paper": None}

    clusters = _cluster(raw, cluster_r)
    _enrich_touches(clusters, m1_closed, touch_r)
    clusters.sort(key=lambda c: (-c["strength"], c["distance"]))

    nearest = None
    for cl in clusters:
        if cl["strength"] < min_strength:
            continue
        if max_strength > 0 and cl["strength"] > max_strength:
            continue
        if len(cl["sources"]) < min_sources:
            continue
        if cl["distance"] > touch_r:
            continue
        nearest = cl
        break
    if nearest is None:
        return {"alerts": [], "paper": None}

    h1b = _h1_bias(h1)
    if cfg.get("block_h1_flat") and h1b == "flat" and len(h1) >= 10:
        return {"alerts": [], "paper": None}
    if cfg.get("require_h1_alignment") and h1b == "flat" and len(h1) >= 10:
        extra = float(cfg.get("h1_flat_strength_extra") or 5)
        if nearest["strength"] < min_strength + extra:
            return {"alerts": [], "paper": None}

    regime = _regime(m5, nearest, touch_r)
    if entry_mode != "both" and regime != entry_mode:
        return {"alerts": [], "paper": None}

    entry = None
    if regime == "bounce":
        entry = _try_bounce(
            m5,
            m1_closed,
            nearest,
            h1b,
            float(cfg.get("bounce_min_wick_ratio_m5") or 0.28),
            bool(cfg.get("require_h1_alignment", True)),
            bool(cfg.get("bounce_require_m1_confirm", True)),
        )
    elif regime == "breakout":
        entry = _try_breakout(
            m5,
            m1_closed,
            nearest,
            h1b,
            bool(cfg.get("breakout_require_retest", True)),
            bool(cfg.get("breakout_vol_above_sma", True)),
            touch_r,
            bool(cfg.get("require_h1_alignment", True)),
        )
    if entry is None:
        return {"alerts": [], "paper": None}

    side, reasons, setup = entry
    last = m1_closed[-1]
    conf = min(
        0.95,
        0.45
        + 0.004 * float(nearest["strength"])
        + (0.08 if regime == "bounce" else 0.05)
        + (0.05 if h1b in ("up", "down") else 0.0),
    )
    color = "green" if side == "long" else "red"
    sig = ImpulseSignal(
        symbol=symbol.upper(),
        strategy_id="strong_level",
        kind="profile",
        color=color,
        side=side,  # type: ignore[arg-type]
        entry_regime=regime,
        close=float(last["close"]),
        signal_timestamp=int(last["time"]),
        value=float(nearest["strength"]),
        label=f"SL {setup} {nearest['kind']}",
        emoji="🟦" if side == "long" else "🟥",
        candle_count=len(m1_closed),
        lvl_labels=list(nearest["sources"])[:6],
        lvl_zones=[
            {
                "zone_min": nearest["price"] * 0.999,
                "zone_max": nearest["price"] * 1.001,
                "label": f"SL@{nearest['price']:.4f}",
            }
        ],
        confidence=conf,
        is_prev=False,
        depth=float(nearest["distance"]),
    )
    # paper = тот же hit (как Impulse)
    return {"alerts": [sig], "paper": sig, "reasons": reasons, "analysis": reasons}
