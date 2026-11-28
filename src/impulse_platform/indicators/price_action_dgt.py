"""Price Action — Support & Resistance by DGT (Pine → Python).

Источник: design-system/Price_Actions.txt + PHP PriceActionDgtIndicatorService.
Для UI: tv:price_action_dgt (линии S/R, POC/VAH/VAL, маркеры spikes).
Для Strong Level: compute_payload() с lines[].source=='sr' и volume_profile.meta.
"""

from __future__ import annotations

from typing import Any

from impulse_platform.domain import Candle

PA_DGT_ID = "price_action_dgt"
PA_DGT_TITLE = "Price Action S&R (DGT)"


def default_params() -> dict[str, Any]:
    return {
        "sr_lookback_range": "fixed",
        "sr_fixed_lookback_bars": 360,
        "sr_source": "volume",  # volume | price
        "sr_lines": True,
        "volume_sma_length": 89,
        "v_spike_threshold": 4.669,
        "v_spike_markers": True,
        "atr_length": 11,
        "atr_mult": 2.718,
        "atr_markers": True,
        "volume_profile": True,
        "vp_lookback_range": "fixed",
        "vp_fixed_lookback_bars": 360,
        "vp_profile_levels": 100,
        "vp_value_area_pct": 68,
        "vp_poc": True,
        "vp_vah": True,
        "vp_val": True,
        "bar_seconds": 60,
    }


def _sma(vals: list[float], length: int) -> list[float | None]:
    length = max(1, length)
    out: list[float | None] = [None] * len(vals)
    if len(vals) < length:
        return out
    s = sum(vals[:length])
    out[length - 1] = s / length
    for i in range(length, len(vals)):
        s += vals[i] - vals[i - length]
        out[i] = s / length
    return out


def _atr_wilder(high: list[float], low: list[float], close: list[float], length: int) -> list[float | None]:
    n = len(close)
    out: list[float | None] = [None] * n
    if n < 2:
        return out
    tr = [0.0] * n
    tr[0] = high[0] - low[0]
    for i in range(1, n):
        tr[i] = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
    length = max(1, length)
    if n < length:
        return out
    seed = sum(tr[:length]) / length
    out[length - 1] = seed
    for i in range(length, n):
        prev = float(out[i - 1] or 0)
        out[i] = (prev * (length - 1) + tr[i]) / length
    return out


def _lookback_fixed(mode: str) -> bool:
    return "fixed" in str(mode or "").lower()


def _processing_window(n: int, fixed: bool, bars: int) -> list[bool]:
    """True на барах в рабочем окне (как sProcessing в PHP)."""
    if not fixed or bars <= 0 or bars >= n:
        return [True] * n
    start = max(0, n - bars)
    return [i >= start for i in range(n)]


def _last_true_in_window(flags: list[bool], window: list[bool], i: int) -> int | None:
    for j in range(i, -1, -1):
        if window[j] and flags[j]:
            return j
    return None


def compute_payload(candles: list[Candle] | list[dict], params: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Payload как у PHP: lines[{source,price,...}], volume_profile.meta{poc,vah,val}.
    candles — Candle или dict OHLCV.
    """
    p = {**default_params(), **(params or {})}
    rows: list[dict[str, float | int]] = []
    for c in candles:
        if isinstance(c, Candle):
            rows.append(c.model_dump())
        elif isinstance(c, dict):
            rows.append(c)
        else:
            rows.append(
                {
                    "time": int(getattr(c, "time", 0)),
                    "open": float(getattr(c, "open", 0)),
                    "high": float(getattr(c, "high", 0)),
                    "low": float(getattr(c, "low", 0)),
                    "close": float(getattr(c, "close", 0)),
                    "volume": float(getattr(c, "volume", 0) or 0),
                }
            )
    n = len(rows)
    if n < 3:
        return {
            "id": PA_DGT_ID,
            "version": 1,
            "lines": [],
            "markers": [],
            "volume_profile": {"lines": [], "meta": {}},
            "meta": {"bars": n},
        }

    o = [float(r["open"]) for r in rows]
    h = [float(r["high"]) for r in rows]
    l = [float(r["low"]) for r in rows]
    cl = [float(r["close"]) for r in rows]
    vol = [float(r.get("volume") or 0) for r in rows]
    ts = [int(r["time"]) for r in rows]

    v_sma = _sma(vol, int(p["volume_sma_length"]))
    atr = _atr_wilder(h, l, cl, int(p["atr_length"]))
    atr_mult = float(p["atr_mult"])

    bull = [cl[i] > o[i] for i in range(n)]
    bear = [cl[i] < o[i] for i in range(n)]
    rising_price = [False] + [cl[i] > cl[i - 1] for i in range(1, n)]
    falling_price = [False] + [cl[i] < cl[i - 1] for i in range(1, n)]
    rising_vol = [False] + [vol[i] >= vol[i - 1] for i in range(1, n)]

    lwst3 = [
        min(l[i], l[i - 1], l[i - 2]) if i >= 2 else l[i] for i in range(n)
    ]
    hst3 = [
        max(h[i], h[i - 1], h[i - 2]) if i >= 2 else h[i] for i in range(n)
    ]

    sr_fixed = _lookback_fixed(str(p["sr_lookback_range"]))
    s_proc = _processing_window(n, sr_fixed, int(p["sr_fixed_lookback_bars"]))

    falling = [False] * n
    rising = [False] * n
    src = str(p["sr_source"] or "volume")
    for i in range(2, n):
        vs = v_sma[i] or 0.0
        if src == "volume":
            falling[i] = (
                bear[i]
                and bear[i - 1]
                and bear[i - 2]
                and vol[i] > vs
                and rising_vol[i]
                and rising_vol[i - 1]
            )
            rising[i] = (
                bull[i]
                and bull[i - 1]
                and bull[i - 2]
                and vol[i] > vs
                and rising_vol[i]
                and rising_vol[i - 1]
            )
        else:
            falling[i] = (
                bear[i]
                and bear[i - 1]
                and bear[i - 2]
                and falling_price[i]
                and falling_price[i - 1]
                and falling_price[i - 2]
            )
            rising[i] = (
                bull[i]
                and bull[i - 1]
                and bull[i - 2]
                and rising_price[i]
                and rising_price[i - 1]
                and rising_price[i - 2]
            )
    cond_sr = [falling[i] or rising[i] for i in range(n)]

    last_t = ts[-1]
    lines: list[dict[str, Any]] = []
    if p.get("sr_lines", True):
        for i in range(n):
            if not s_proc[i]:
                continue
            j = _last_true_in_window(cond_sr, s_proc, i)
            if j is None:
                continue
            y = lwst3[j] if falling[j] else hst3[j]
            x1 = ts[j]
            if falling[i]:
                if i > 0 and falling[i - 1]:
                    if lines and lines[-1].get("source") == "sr":
                        lines.pop()
                lines.append(
                    {
                        "source": "sr",
                        "time_start": x1,
                        "time_end": last_t,
                        "price": round(y, 8),
                        "color": "#4dd0e1",
                        "width": 2,
                    }
                )
            elif rising[i]:
                if i > 0 and rising[i - 1]:
                    if lines and lines[-1].get("source") == "sr":
                        lines.pop()
                lines.append(
                    {
                        "source": "sr",
                        "time_start": x1,
                        "time_end": last_t,
                        "price": round(y, 8),
                        "color": "#4dd0e1",
                        "width": 2,
                    }
                )

    # Markers: volume / ATR exhaustion
    markers: list[dict[str, Any]] = []
    thr = float(p["v_spike_threshold"])
    for i in range(n):
        if not s_proc[i]:
            continue
        vs = v_sma[i]
        if p.get("v_spike_markers") and vs and vol[i] > thr * vs:
            markers.append(
                {
                    "time": ts[i],
                    "position": "aboveBar",
                    "color": "#f59e0b",
                    "shape": "circle",
                    "text": "!",
                }
            )
        wa = (atr[i] * atr_mult) if atr[i] is not None else None
        if p.get("atr_markers") and wa is not None and (h[i] - l[i]) > wa:
            markers.append(
                {
                    "time": ts[i],
                    "position": "belowBar",
                    "color": "#22c55e",
                    "shape": "circle",
                    "text": "V",
                }
            )

    vp_meta: dict[str, Any] = {}
    vp_lines: list[dict[str, Any]] = []
    if p.get("volume_profile"):
        vp_meta, vp_lines = _volume_profile(h, l, vol, bull, ts, n, p, last_t)
        lines.extend(vp_lines)

    return {
        "id": PA_DGT_ID,
        "version": 1,
        "lines": lines[:500],
        "markers": markers[-120:],
        "volume_profile": {"lines": vp_lines, "meta": vp_meta},
        "meta": {"bars": n, "bar_seconds": int(p.get("bar_seconds") or 60)},
    }


def _volume_profile(
    high: list[float],
    low: list[float],
    vol: list[float],
    bull: list[bool],
    ts: list[int],
    n: int,
    p: dict[str, Any],
    last_t: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    levels = max(10, min(170, int(p.get("vp_profile_levels") or 100)))
    fixed_lb = max(10, min(5000, int(p.get("vp_fixed_lookback_bars") or 360)))
    L = min(fixed_lb, n) if _lookback_fixed(str(p.get("vp_lookback_range") or "")) else n
    if L < 2:
        return {}, []
    start = n - L
    ph = max(high[start:n])
    pl = min(low[start:n])
    if ph <= pl:
        return {}, []
    step = (ph - pl) / levels
    if step <= 0:
        return {}, []

    storage = [0.0] * (levels + 1)
    for bi in range(L):
        idx = n - 1 - bi
        bh, bl, bv = high[idx], low[idx], vol[idx]
        hl = bh - bl
        mult = 1.0 if hl == 0 else step / hl
        for pi in range(levels):
            price_level = pl + pi * step
            if bh >= price_level and bl < price_level + step:
                storage[pi] += bv * mult

    max_vol = max(storage) if storage else 0
    if max_vol <= 0:
        return {}, []

    poc = max(range(levels), key=lambda i: storage[i])
    va_target = sum(storage) * (float(p.get("vp_value_area_pct") or 68) / 100.0)
    value = storage[poc]
    above = poc
    below = poc
    while value < va_target:
        if below == 0 and above >= levels - 1:
            break
        up = storage[above + 1] if above < levels - 1 else 0.0
        dn = storage[below - 1] if below > 0 else 0.0
        if up >= dn and above < levels - 1:
            above += 1
            value += storage[above]
        elif below > 0:
            below -= 1
            value += storage[below]
        else:
            break

    poc_price = pl + (poc + 0.5) * step
    vah_price = pl + (above + 1) * step
    val_price = pl + below * step
    # якорь линии — начало окна VP
    t0 = ts[start]
    out_lines: list[dict[str, Any]] = []
    meta = {
        "poc_price": round(poc_price, 8),
        "vah_price": round(vah_price, 8),
        "val_price": round(val_price, 8),
    }
    if p.get("vp_poc", True):
        out_lines.append(
            {
                "source": "vp_poc",
                "time_start": t0,
                "time_end": last_t,
                "price": meta["poc_price"],
                "color": "#ff0000",
                "width": 2,
            }
        )
    if p.get("vp_vah", True):
        out_lines.append(
            {
                "source": "vp_vah",
                "time_start": t0,
                "time_end": last_t,
                "price": meta["vah_price"],
                "color": "#ffeb3b",
                "width": 1,
            }
        )
    if p.get("vp_val", True):
        out_lines.append(
            {
                "source": "vp_val",
                "time_start": t0,
                "time_end": last_t,
                "price": meta["val_price"],
                "color": "#ffeb3b",
                "width": 1,
            }
        )
    return meta, out_lines


def calc_price_action_dgt(candles: list[Candle], **params: Any) -> dict[str, Any]:
    """Индикатор для каталога / графика LWC."""
    # bar_seconds из interval если передали __interval
    interval = params.pop("__interval", None)
    if interval is not None and "bar_seconds" not in params:
        try:
            params["bar_seconds"] = max(60, int(interval) * 60)
        except (TypeError, ValueError):
            params["bar_seconds"] = 60

    payload = compute_payload(candles, params)
    # Преобразуем горизонтали в line series для chart-indicators.js
    lines_out: dict[str, list[dict[str, Any]]] = {}
    zones: list[dict[str, Any]] = []
    for i, ln in enumerate(payload.get("lines") or []):
        price = float(ln.get("price") or 0)
        if price <= 0:
            continue
        t0 = int(ln.get("time_start") or 0)
        t1 = int(ln.get("time_end") or t0)
        src = str(ln.get("source") or "sr")
        key = f"{src}_{i}"
        lines_out[key] = [
            {"time": t0, "value": price},
            {"time": t1, "value": price},
        ]
        # Тонкая зона для видимости на оверлее
        if src == "sr":
            pad = abs(price) * 1e-5 or 1e-8
            zones.append(
                {
                    "time_start": t0,
                    "time_end": t1,
                    "price_high": price + pad,
                    "price_low": price - pad,
                    "bull": True,
                    "kind": "dgt_sr",
                    "label": "S/R",
                    "color": "rgba(77, 208, 225, 0.18)",
                    "border": ln.get("color") or "#4dd0e1",
                }
            )

    return {
        "id": PA_DGT_ID,
        "pane": "main",
        "source": "tradingview_dgt",
        "lines": lines_out,
        "zones": zones[-40:],
        "markers": payload.get("markers") or [],
        "params": {
            "sr_source": params.get("sr_source", default_params()["sr_source"]),
            "volume_sma_length": params.get(
                "volume_sma_length", default_params()["volume_sma_length"]
            ),
            "vp_meta": (payload.get("volume_profile") or {}).get("meta") or {},
        },
    }
