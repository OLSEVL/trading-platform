"""Ядро Impulse: trim-mean, MAX-series, профили.

Порт App\\Support\\ImpulseLvl1minSignalEvaluator (platform).
"""

from __future__ import annotations

from typing import Any

from impulse_platform.impulse import config as cfg

EPSILON = 1e-12
Candle = dict[str, Any]


def candle_body(candle: Candle) -> float:
    return abs(float(candle.get("close", 0)) - float(candle.get("open", 0)))


def candle_direction(candle: Candle) -> int:
    """1 бычья, -1 медвежья, 0 доджи."""
    body = float(candle.get("close", 0)) - float(candle.get("open", 0))
    if abs(body) <= EPSILON:
        return 0
    return 1 if body > 0 else -1


def trimmed_mean_from_bodies(
    bodies: list[float],
    lookback: int = 100,
    trim_low: int = 10,
    trim_high: int = 10,
) -> float:
    bodies = bodies[-lookback:]
    n = len(bodies)
    if n == 0:
        return 0.0
    if n < 5:
        return sum(bodies) / n
    ordered = sorted(bodies)
    trim_low = max(0, trim_low)
    trim_high = max(0, trim_high)
    max_total = n - 1
    total_trim = min(trim_low + trim_high, max_total)
    trim_low = min(trim_low, total_trim)
    trim_high = min(trim_high, total_trim - trim_low)
    sliced = ordered[trim_low : n - trim_high]
    if not sliced:
        return 0.0
    return sum(sliced) / len(sliced)


def trimmed_mean_body(
    closed_history: list[Candle],
    lookback: int = 100,
    trim_low: int = 10,
    trim_high: int = 10,
) -> float:
    bodies = [candle_body(c) for c in closed_history[-lookback:]]
    return trimmed_mean_from_bodies(bodies, lookback, trim_low, trim_high)


def find_all_signals(
    closed_history: list[Candle],
    eval_candle: Candle,
    config: dict[str, Any],
    mtf: dict[str, list[Candle]] | None = None,
    eval_body_override: float | None = None,
    eval_direction_override: int | None = None,
) -> list[dict[str, Any]]:
    """Все прошедшие MAX + профили на eval-свече (опционально с LVL)."""
    from impulse_platform.impulse.levels import match_levels

    mtf = mtf or {}
    if len(closed_history) < cfg.history_period(config):
        return []

    direction = eval_direction_override if eval_direction_override is not None else candle_direction(eval_candle)
    if direction == 0:
        return []

    hist_bodies = [candle_body(c) for c in closed_history]
    hist_dirs = [candle_direction(c) for c in closed_history]
    mean = trimmed_mean_from_bodies(
        hist_bodies,
        cfg.history_period(config),
        cfg.trim_low_count(config),
        cfg.trim_high_count(config),
    )
    if mean <= EPSILON:
        return []

    eval_body = eval_body_override if eval_body_override is not None else candle_body(eval_candle)
    recent_dirs = hist_dirs[-7:] + [direction]
    recent_bodies = hist_bodies[-7:] + [eval_body]

    max_hits: list[dict[str, Any]] = []
    if cfg.flag(config, "max_enabled", True):
        max_hits = _find_max_hits(hist_bodies, hist_dirs, eval_body, recent_dirs, config)

    profile_hits = _find_profile_hits(recent_bodies, recent_dirs, mean, config)
    global_lvl = cfg.flag(config, "lvl_filter", True)
    lvl_cache: dict[str, Any] | None = None

    def resolve_lvl() -> dict[str, Any]:
        nonlocal lvl_cache
        if lvl_cache is None:
            lvl_cache = match_levels(closed_history, eval_candle, mtf, direction, config)
        return lvl_cache

    candidates: list[dict[str, Any]] = []
    for hit in max_hits:
        candidates.append({**hit, "needs_lvl": True})
    candidates.extend(profile_hits)

    accepted: list[dict[str, Any]] = []
    for candidate in candidates:
        needs_lvl = global_lvl and bool(candidate.get("needs_lvl", True))
        if needs_lvl:
            lvl = resolve_lvl()
            if not lvl.get("ok"):
                continue
        else:
            lvl = {"ok": True, "labels": [], "tf_seconds": [], "zones": []}
        accepted.append(_hydrate_hit(candidate, eval_candle, direction, mean, lvl))
    return accepted


def find_signal(
    closed_history: list[Candle],
    eval_candle: Candle,
    config: dict[str, Any],
    mtf: dict[str, list[Candle]] | None = None,
) -> dict[str, Any] | None:
    all_hits = find_all_signals(closed_history, eval_candle, config, mtf)
    return all_hits[0] if all_hits else None


def _hydrate_hit(
    picked: dict[str, Any],
    eval_candle: Candle,
    direction: int,
    mean: float,
    lvl: dict[str, Any],
) -> dict[str, Any]:
    color = "green" if direction > 0 else "red"
    emoji = str(picked.get("emoji") or "")
    if not emoji and str(picked.get("kind")) != "max":
        emoji = cfg.default_emoji_for_profile_id(str(picked.get("id")))
    return {
        "strategy_id": str(picked["id"]),
        "kind": str(picked["kind"]),
        "value": float(picked["value"]),
        "label": str(picked.get("label") or picked["id"]),
        "emoji": emoji,
        "candle_count": int(picked.get("candle_count") or 0),
        "signal_timestamp": int(eval_candle.get("time") or 0),
        "color": color,
        "close": float(eval_candle.get("close") or 0),
        "average_body": mean,
        "lvl_labels": list(lvl.get("labels") or []),
        "lvl_zones": list(lvl.get("zones") or []) if isinstance(lvl.get("zones"), list) else [],
        "is_prev": False,
    }


def _find_max_hits(
    hist_bodies: list[float],
    hist_dirs: list[int],
    eval_body: float,
    recent_dirs: list[int],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    if not recent_dirs:
        return []
    current_dir = recent_dirs[-1]
    if current_dir == 0:
        return []
    same_color = 0
    for d in reversed(recent_dirs):
        if d != current_dir:
            break
        same_color += 1
    if same_color < 1:
        return []

    only_longest = cfg.flag(config, "max_only_longest", True)
    hits: list[dict[str, Any]] = []
    for n in range(same_color, 0, -1):
        ratio = _max_ratio_for_n(hist_bodies, hist_dirs, eval_body, n, config)
        if ratio is None:
            continue
        sid = "MAX" if n == 1 else f"MAX{n}"
        hits.append(
            {
                "id": sid,
                "kind": "max",
                "label": sid,
                "emoji": "",
                "candle_count": n,
                "value": ratio,
            }
        )
        if only_longest:
            break
    return hits


def _max_ratio_for_n(
    hist_bodies: list[float],
    hist_dirs: list[int],
    eval_body: float,
    n: int,
    config: dict[str, Any],
) -> float | None:
    s_curr = eval_body
    if n > 1:
        s_curr += sum(hist_bodies[-(n - 1) :])
    if s_curr <= EPSILON:
        return None

    end = len(hist_bodies)
    if n > 1:
        end -= n - 1
    hist_period = cfg.history_period(config)
    start = max(0, end - hist_period)
    hist_n = end - start
    target_ratio = 0.0

    for k in range(1, n + 1):
        percent = cfg.max_percent_for_length(k, config)
        max_prev = 0.0
        if hist_n >= k:
            last_start = start + hist_n - k
            for i in range(start, last_start + 1):
                first_dir = hist_dirs[i]
                if first_dir == 0:
                    continue
                total = hist_bodies[i]
                same = True
                for j in range(1, k):
                    if hist_dirs[i + j] != first_dir:
                        same = False
                        break
                    total += hist_bodies[i + j]
                if same and total > max_prev:
                    max_prev = total
        if max_prev <= EPSILON:
            if k == n:
                return None
            continue
        if s_curr + EPSILON < max_prev * (percent / 100.0):
            return None
        if k == n:
            target_ratio = (s_curr / max_prev) * 100.0
    return target_ratio if target_ratio > EPSILON else None


def _find_profile_hits(
    recent_bodies: list[float],
    recent_dirs: list[int],
    mean: float,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for profile in cfg.enabled_profiles(config):
        matched = _match_profile_multipliers(recent_bodies, recent_dirs, mean, profile)
        if matched is None:
            continue
        hits.append(
            {
                "id": str(profile["id"]),
                "kind": "profile",
                "label": str(profile.get("label") or profile["id"]),
                "emoji": str(profile.get("emoji") or ""),
                "candle_count": int(matched["candle_count"]),
                "value": matched["value"],
                "needs_lvl": bool(profile.get("filter_enabled", True)),
            }
        )
    return hits


def _match_profile_multipliers(
    recent_bodies: list[float],
    recent_dirs: list[int],
    mean: float,
    profile: dict[str, Any],
) -> dict[str, Any] | None:
    multipliers = cfg.profile_multipliers(profile)
    body = recent_bodies[-1] if recent_bodies else 0.0
    multi_counts = {int(c): float(m) for c, m in multipliers.items() if int(c) > 1}
    single = float(multipliers[1]) if 1 in multipliers else None
    for count in sorted(multi_counts.keys(), reverse=True):
        mult = multi_counts[count]
        if len(recent_bodies) < count or len(recent_dirs) < count:
            continue
        dirs = recent_dirs[-count:]
        first = dirs[0]
        if first == 0:
            continue
        if any(d != first for d in dirs):
            continue
        total = sum(recent_bodies[-count:])
        if total + EPSILON >= mean * mult:
            return {"value": total / mean, "candle_count": count}
    if single is not None and body + EPSILON >= mean * single:
        return {"value": body / mean, "candle_count": 1}
    return None
