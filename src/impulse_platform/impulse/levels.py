"""LVL swing-зоны — порт App\\Support\\ImpulseLvl1minLevels."""

from __future__ import annotations

from typing import Any

from impulse_platform.impulse import config as cfg
from impulse_platform.impulse.evaluator import candle_body

EPSILON = 1e-12
Candle = dict[str, Any]


def match_levels(
    m1_closed: list[Candle],
    eval_candle: Candle,
    mtf: dict[str, list[Candle]],
    direction: int,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    zones = matched_zones(m1_closed, eval_candle, mtf, direction, config or {})
    if not zones:
        return {"ok": False, "labels": [], "tf_seconds": [], "zones": []}
    labels = sorted({str(z["tf"]) for z in zones})
    seconds = sorted({int(z["tf_seconds"]) for z in zones})
    return {"ok": True, "labels": labels, "tf_seconds": seconds, "zones": zones}


def matched_zones(
    m1_closed: list[Candle],
    eval_candle: Candle,
    mtf: dict[str, list[Candle]],
    direction: int,
    config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    config = config or {}
    if direction == 0:
        return []

    found: list[dict[str, Any]] = []
    m1_for_break = list(m1_closed) + [eval_candle]
    ladder = cfg.lvl_tf_ladder(config)
    base_sec = int(config.get("timeframe_sec") or cfg.DEFAULT_TIMEFRAME_SEC)

    for tf_id, tf_seconds in ladder.items():
        if tf_seconds != base_sec:
            continue
        found.extend(
            _matching_on_series(m1_closed, m1_for_break, tf_id, tf_seconds, eval_candle, direction, config)
        )

    local_mtf = dict(mtf)
    if cfg.flag(config, "overlay_forming_htf", True):
        local_mtf = overlay_forming_htf_from_m1(m1_for_break, local_mtf, config)

    for tf_id, tf_seconds in ladder.items():
        if tf_seconds == base_sec:
            continue
        series = local_mtf.get(str(tf_id)) or local_mtf.get(tf_id) or []
        normalized = _normalize_series(series if isinstance(series, list) else [])
        if not normalized:
            continue
        found.extend(
            _matching_on_series(normalized, normalized, tf_id, tf_seconds, eval_candle, direction, config)
        )

    if not found:
        return []

    found.sort(key=lambda x: (x["timeframe"], x["timestamp"]), reverse=True)
    accepted: list[dict[str, Any]] = []
    for lvl in found:
        dup = False
        for other in accepted:
            if abs(lvl["timestamp"] - other["timestamp"]) <= max(lvl["timeframe"], other["timeframe"]):
                dup = True
                break
        if not dup:
            accepted.append(lvl)

    out: list[dict[str, Any]] = []
    for lvl in accepted:
        tf_seconds = int(lvl["timeframe"])
        out.append(
            {
                "tf": tf_label(tf_seconds),
                "tf_seconds": tf_seconds,
                "timestamp": int(lvl["timestamp"]),
                "price": float(lvl["price"]),
                "zone_min": float(lvl["zone_min"]),
                "zone_max": float(lvl["zone_max"]),
            }
        )
    return out


def overlay_forming_htf_from_m1(
    m1_through_eval: list[Candle],
    mtf: dict[str, list[Candle]],
    config: dict[str, Any] | None = None,
) -> dict[str, list[Candle]]:
    config = config or {}
    last_time = max((int(r.get("time") or 0) for r in m1_through_eval), default=0)
    if last_time <= 0:
        return mtf
    result = dict(mtf)
    for tf_id, tf_seconds in cfg.htf_overlay_ladder(config).items():
        tail = aggregate_latest_htf_buckets(m1_through_eval, tf_seconds, 2)
        if not tail:
            continue
        key = str(tf_id)
        existing = _normalize_series(result.get(key) or [])
        replace_from = int(tail[0]["time"])
        merged: dict[int, Candle] = {int(b["time"]): b for b in existing if int(b["time"]) < replace_from}
        for bar in tail:
            merged[int(bar["time"])] = bar
        result[key] = [merged[t] for t in sorted(merged)]
    return result


def aggregate_latest_htf_buckets(m1: list[Candle], tf_seconds: int, bucket_count: int) -> list[Candle]:
    tf_seconds = max(15, tf_seconds)
    bucket_count = max(1, bucket_count)
    last_time = max((int(r.get("time") or 0) for r in m1), default=0)
    if last_time <= 0:
        return []
    current_bucket = (last_time // tf_seconds) * tf_seconds
    start_from = current_bucket - (tf_seconds * (bucket_count - 1))
    slice_bars = [r for r in m1 if int(r.get("time") or 0) >= start_from]
    return aggregate_m1_to_tf(slice_bars, tf_seconds)


def aggregate_m1_to_tf(m1: list[Candle], tf_seconds: int) -> list[Candle]:
    tf_seconds = max(1, tf_seconds)
    buckets: dict[int, Candle] = {}
    for row in m1:
        time = int(row.get("time") or 0)
        if time <= 0:
            continue
        key = (time // tf_seconds) * tf_seconds
        o = float(row.get("open") or 0)
        h = float(row.get("high") or 0)
        l = float(row.get("low") or 0)
        c = float(row.get("close") or 0)
        vol = float(row.get("volume") or 0)
        if key not in buckets:
            buckets[key] = {
                "time": key,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": vol,
            }
        else:
            buckets[key]["high"] = max(buckets[key]["high"], h)
            buckets[key]["low"] = min(buckets[key]["low"], l)
            buckets[key]["close"] = c
            buckets[key]["volume"] = float(buckets[key].get("volume") or 0) + vol
    return [buckets[k] for k in sorted(buckets)]


def find_swings(candles: list[Candle], pivot_left: int, pivot_right: int, highs: bool) -> list[Candle]:
    pivot_left = max(1, pivot_left)
    pivot_right = max(1, pivot_right)
    n = len(candles)
    if n < pivot_left + pivot_right + 1:
        return []
    out: list[Candle] = []
    for i in range(pivot_left, n - pivot_right):
        value = float(candles[i]["high"] if highs else candles[i]["low"])
        ok = True
        for j in range(i - pivot_left, i):
            other = float(candles[j]["high"] if highs else candles[j]["low"])
            if (value <= other) if highs else (value >= other):
                ok = False
                break
        if not ok:
            continue
        for j in range(i + 1, i + pivot_right + 1):
            other = float(candles[j]["high"] if highs else candles[j]["low"])
            if (value < other) if highs else (value > other):
                ok = False
                break
        if not ok:
            continue
        c = candles[i]
        out.append(
            {
                "time": int(c["time"]),
                "open": float(c["open"]),
                "high": float(c["high"]),
                "low": float(c["low"]),
                "close": float(c["close"]),
                "price": value,
            }
        )
    return out


def zone_bounds(level: Candle, direction: int, settings: dict[str, Any]) -> tuple[float, float]:
    open_ = float(level["open"])
    close = float(level["close"])
    high = float(level["high"])
    low = float(level["low"])
    body_low = min(open_, close)
    body_high = max(open_, close)
    is_upper = direction > 0
    mode = str(settings.get("zone_mode") or "body_to_wick")
    if mode == "wick_tip":
        fraction = min(1.0, max(0.0, float(settings.get("wick_tip_fraction") or 0.25)))
        if is_upper:
            return high - ((high - body_high) * fraction), high
        return low, low + ((body_low - low) * fraction)
    if is_upper:
        return body_high, high
    return low, body_low


def allowance(candles: list[Candle], multiplier: float, period: int = 50) -> float:
    bodies = [candle_body(c) for c in candles[-period:] if candle_body(c) > EPSILON]
    if not bodies:
        return 0.0
    bodies.sort()
    n = len(bodies)
    mid = n // 2
    median = bodies[mid] if n % 2 == 1 else (bodies[mid - 1] + bodies[mid]) / 2.0
    return median * max(0.0, multiplier)


def tf_label(tf_seconds: int) -> str:
    mapping = {15: "S15", 60: "M1", 300: "M5", 900: "M15", 1800: "M30"}
    if tf_seconds in mapping:
        return mapping[tf_seconds]
    if tf_seconds < 60:
        return f"S{tf_seconds}"
    return f"M{max(1, tf_seconds // 60)}"


def _is_broken(
    level: Candle,
    candles: list[Candle],
    direction: int,
    tf_seconds: int,
    pivot_right: int,
    allow: float,
    settings: dict[str, Any],
) -> bool:
    fixation = int(level["time"]) + (pivot_right * tf_seconds)
    zone_min, zone_max = zone_bounds(level, direction, settings)
    break_above = zone_max + allow
    break_below = zone_min - allow
    for c in candles:
        if int(c["time"]) <= fixation:
            continue
        if direction > 0:
            if float(c["high"]) > break_above:
                return True
        elif float(c["low"]) < break_below:
            return True
    return False


def _matching_on_series(
    for_swings: list[Candle],
    for_breaks: list[Candle],
    dashboard_tf: int,
    tf_seconds: int,
    eval_candle: Candle,
    direction: int,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    settings = cfg.level_settings_for_tf(dashboard_tf, config)
    pivot_left = int(settings["pivot_left"])
    pivot_right = int(settings["pivot_right"])
    allow = allowance(for_swings, float(settings["distance_body_multiplier"]))
    swings = find_swings(for_swings, pivot_left, pivot_right, highs=(direction > 0))
    price = float(eval_candle["high"] if direction > 0 else eval_candle["low"])
    hits: list[dict[str, Any]] = []
    for level in swings:
        if _is_broken(level, for_breaks, direction, tf_seconds, pivot_right, allow, settings):
            continue
        zone_min, zone_max = zone_bounds(level, direction, settings)
        lo = zone_min - allow
        hi = zone_max + allow
        if price + EPSILON < lo or price - EPSILON > hi:
            continue
        hits.append(
            {
                "timestamp": int(level["time"]),
                "timeframe": tf_seconds,
                "price": float(level["price"]),
                "zone_min": lo,
                "zone_max": hi,
            }
        )
    return hits


def _normalize_series(rows: list[Candle]) -> list[Candle]:
    out: list[Candle] = []
    for row in rows:
        time = int(row.get("time") or 0)
        if time <= 0:
            continue
        out.append(
            {
                "time": time,
                "open": float(row.get("open") or 0),
                "high": float(row.get("high") or 0),
                "low": float(row.get("low") or 0),
                "close": float(row.get("close") or 0),
            }
        )
    return out
