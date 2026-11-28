"""
SMC Flow System (scripts.txt (historical Pine source)) как один индикатор tv:smc_flow.

Сборщик calc_smc_flow тянет:
  - Mxwll structure / Auto Fibs / High-Low / Sessions / Reversal Signals
    → impulse_platform.indicators._smc_flow_extra
  - UT Bot / Hull / FVG / OB / 3BR → приватные _calc_* в этом файле

Отдельных записей каталога / TV_CALC для кусков нет — только tv:smc_flow.
"""

from __future__ import annotations

from typing import Any

from impulse_platform.indicators.core import (
    Candle,
    atr,
    closes,
    ema,
    highs,
    lows,
    series_points,
    times,
    volumes,
    wma,
)


def _calc_ut_bot(
    candles: list[Candle],
    key_value: float = 2.0,
    atr_period: int = 6,
    max_signals: int = 30,
) -> dict[str, Any]:
    """UT Bot из scripts.txt: xATRTrailingStop + crossover EMA(1) vs trail."""
    ts = times(candles)
    c = closes(candles)
    atr_vals = atr(candles, atr_period)
    n = len(c)
    trail: list[float | None] = [None] * n
    markers: list[dict[str, Any]] = []

    prev_trail = 0.0
    for i in range(n):
        if atr_vals[i] is None:
            continue
        n_loss = key_value * atr_vals[i]  # type: ignore[operator]
        src = c[i]
        src_prev = c[i - 1] if i > 0 else src
        prev = prev_trail

        if src > prev and src_prev > prev:
            cur = max(prev, src - n_loss)
        elif src < prev and src_prev < prev:
            cur = min(prev, src + n_loss)
        elif src > prev:
            cur = src - n_loss
        else:
            cur = src + n_loss

        trail[i] = cur
        prev_trail = cur

    # ema(src, 1) == src; crossover(src, trail) / crossover(trail, src)
    for i in range(1, n):
        if trail[i] is None or trail[i - 1] is None:
            continue
        above = c[i - 1] <= trail[i - 1] and c[i] > trail[i]  # type: ignore[operator]
        below = trail[i - 1] <= c[i - 1] and trail[i] > c[i]  # type: ignore[operator]
        buy = c[i] > trail[i] and above  # type: ignore[operator]
        sell = c[i] < trail[i] and below  # type: ignore[operator]
        if buy:
            markers.append(
                {
                    "time": ts[i],
                    "position": "belowBar",
                    "color": "#26a69a",
                    "shape": "arrowUp",
                    "text": "UT Buy",
                    "price": float(c[i]),
                }
            )
        elif sell:
            markers.append(
                {
                    "time": ts[i],
                    "position": "aboveBar",
                    "color": "#ef5350",
                    "shape": "arrowDown",
                    "text": "UT Sell",
                    "price": float(c[i]),
                }
            )

    if max_signals > 0 and len(markers) > max_signals:
        markers = markers[-max_signals:]

    # цветная линия тренда: green когда close > trail
    up: list[float | None] = [None] * n
    down: list[float | None] = [None] * n
    for i in range(n):
        if trail[i] is None:
            continue
        if c[i] > trail[i]:  # type: ignore[operator]
            up[i] = trail[i]
        else:
            down[i] = trail[i]

    return {
        "id": "ut_bot",
        "pane": "main",
        "source": "tradingview_smc",
        "lines": {
            "trail_up": series_points(ts, up),
            "trail_down": series_points(ts, down),
        },
        "markers": markers,
        "params": {"key_value": key_value, "atr_period": atr_period},
    }


def _hma(src: list[float], length: int) -> list[float | None]:
    half = max(1, length // 2)
    sqrt_n = max(1, int(round(length**0.5)))
    wh = wma(src, half)
    wf = wma(src, length)
    raw = [
        (2.0 * wh[i] - wf[i]) if wh[i] is not None and wf[i] is not None else 0.0  # type: ignore[operator]
        for i in range(len(src))
    ]
    out = wma(raw, sqrt_n)
    for i in range(min(length, len(out))):
        if i < length - 1:
            out[i] = None
    return out


def _ehma(src: list[float], length: int) -> list[float | None]:
    half = max(1, length // 2)
    sqrt_n = max(1, int(round(length**0.5)))
    eh = ema(src, half)
    ef = ema(src, length)
    raw = [
        (2.0 * eh[i] - ef[i]) if eh[i] is not None and ef[i] is not None else 0.0  # type: ignore[operator]
        for i in range(len(src))
    ]
    out = ema(raw, sqrt_n)
    for i in range(min(length, len(out))):
        if i < length - 1:
            out[i] = None
    return out


def _thma(src: list[float], length: int) -> list[float | None]:
    """THMA(src, len/2) как в scripts.txt Mode Thma."""
    l3 = max(1, length // 3)
    l2 = max(1, length // 2)
    w3 = wma(src, l3)
    w2 = wma(src, l2)
    wf = wma(src, length)
    raw = []
    for i in range(len(src)):
        if w3[i] is None or w2[i] is None or wf[i] is None:
            raw.append(0.0)
        else:
            raw.append(w3[i] * 3 - w2[i] - wf[i])  # type: ignore[operator]
    out = wma(raw, length)
    for i in range(min(length, len(out))):
        if i < length - 1:
            out[i] = None
    return out


def _calc_hull_suite(
    candles: list[Candle],
    length: int = 55,
    mode: str = "Hma",
    length_mult: float = 1.0,
) -> dict[str, Any]:
    """Hull Suite: MHULL / SHULL(=HULL[2]) + направление цвета."""
    ts = times(candles)
    src = closes(candles)
    ln = max(1, int(length * length_mult))
    mode_l = mode.lower()
    if mode_l == "ehma":
        hull = _ehma(src, ln)
    elif mode_l == "thma":
        hull = _thma(src, max(1, ln // 2))
    else:
        hull = _hma(src, ln)

    # SHULL = HULL[2]
    shifted: list[float | None] = [None] * len(src)
    for i in range(2, len(src)):
        shifted[i] = hull[i - 2]

    up: list[float | None] = [None] * len(src)
    down: list[float | None] = [None] * len(src)
    for i in range(len(src)):
        if hull[i] is None or shifted[i] is None:
            if hull[i] is not None:
                up[i] = hull[i]
            continue
        if hull[i] > shifted[i]:  # type: ignore[operator]
            up[i] = hull[i]
        else:
            down[i] = hull[i]

    return {
        "id": "hull_suite",
        "pane": "main",
        "source": "tradingview_smc",
        "lines": {
            "mhull_up": series_points(ts, up),
            "mhull_down": series_points(ts, down),
            "shull": series_points(ts, shifted),
        },
        "params": {"length": length, "mode": mode, "length_mult": length_mult},
    }


def _calc_fvg(
    candles: list[Candle],
    threshold_pct: float = 0.0,
    extend: int = 20,
    max_zones: int = 40,
) -> dict[str, Any]:
    """
    Fair Value Gap (LuxAlgo-style из scripts.txt detectFVG):
      bull: low > high[2] and close[1] > high[2]
      bear: high < low[2] and close[1] < low[2]
    Зоны продлеваются до mitigation (close пересекает gap) или extend баров.
    """
    ts = times(candles)
    h, l, c = highs(candles), lows(candles), closes(candles)
    n = len(c)
    thr = threshold_pct / 100.0
    zones: list[dict[str, Any]] = []
    active: list[dict[str, Any]] = []

    for i in range(2, n):
        # mitigation check на активных
        still: list[dict[str, Any]] = []
        for z in active:
            if z["bull"]:
                if c[i] < z["min"]:
                    z["time_end"] = ts[i]
                    z["mitigated"] = True
                    zones.append(z)
                elif i - z["idx"] >= extend:
                    z["time_end"] = ts[i]
                    zones.append(z)
                else:
                    still.append(z)
            else:
                if c[i] > z["max"]:
                    z["time_end"] = ts[i]
                    z["mitigated"] = True
                    zones.append(z)
                elif i - z["idx"] >= extend:
                    z["time_end"] = ts[i]
                    zones.append(z)
                else:
                    still.append(z)
        active = still

        bull = l[i] > h[i - 2] and c[i - 1] > h[i - 2] and (l[i] - h[i - 2]) / h[i - 2] > thr
        bear = h[i] < l[i - 2] and c[i - 1] < l[i - 2] and (l[i - 2] - h[i]) / max(h[i], 1e-12) > thr
        if bull:
            active.append(
                {
                    "bull": True,
                    "max": l[i],
                    "min": h[i - 2],
                    "time_start": ts[i - 2],
                    "time_end": ts[min(i + extend, n - 1)],
                    "idx": i,
                    "mitigated": False,
                    "color": "rgba(8, 153, 129, 0.25)",
                }
            )
        elif bear:
            active.append(
                {
                    "bull": False,
                    "max": l[i - 2],
                    "min": h[i],
                    "time_start": ts[i - 2],
                    "time_end": ts[min(i + extend, n - 1)],
                    "idx": i,
                    "mitigated": False,
                    "color": "rgba(242, 54, 69, 0.25)",
                }
            )

    # незакрытые на последнем баре
    last_t = ts[-1] if ts else 0
    for z in active:
        z["time_end"] = last_t
        zones.append(z)

    if max_zones > 0 and len(zones) > max_zones:
        zones = zones[-max_zones:]

    return {
        "id": "fvg",
        "pane": "main",
        "source": "tradingview_smc",
        "zones": [
            {
                "time_start": z["time_start"],
                "time_end": z["time_end"],
                "price_high": max(z["max"], z["min"]),
                "price_low": min(z["max"], z["min"]),
                "bull": z["bull"],
                "mitigated": z["mitigated"],
                "color": z["color"],
                # Подпись типа для UI-оверлея (FVG bull/bear)
                "kind": "fvg_bull" if z["bull"] else "fvg_bear",
                "label": "FVG▲" if z["bull"] else "FVG▼",
            }
            for z in zones
        ],
        "params": {"threshold_pct": threshold_pct, "extend": extend},
    }


def _calc_order_blocks(
    candles: list[Candle],
    pivot_len: int = 5,
    bull_count: int = 3,
    bear_count: int = 3,
    mitigation: str = "Wick",
) -> dict[str, Any]:
    """
    LuxAlgo OB: volume pivot high ± lengthOB, направление os по breakout high/low.
    Bull OB: pivot volume + os==1 → зона [low, hl2] на баре pivot.
    Bear OB: pivot volume + os==0 → зона [hl2, high].
    """
    ts = times(candles)
    h, l, c, v = highs(candles), lows(candles), closes(candles), volumes(candles)
    n = len(c)
    zones: list[dict[str, Any]] = []
    os = 0  # 1 bullish structure, 0 bearish

    for i in range(pivot_len, n - pivot_len):
        # highest / lowest around center for structure
        window_h = h[i - pivot_len + 1 : i + 1]  # lookback for upper/lower as pine
        # pine: upper = ta.highest(lengthOB) на баре i; сравниваем high[lengthOB]
        # упрощённо: sliding highest/lowest на окне pivot_len
        start = max(0, i - pivot_len + 1)
        upper = max(h[start : i + 1])
        lower = min(l[start : i + 1])
        pivot_i = i - pivot_len  # confirmed pivot bar
        if pivot_i < 0:
            continue

        if h[pivot_i] > upper:
            os = 0
        elif l[pivot_i] < lower:
            os = 1

        # volume pivot high: v[pivot_i] > all neighbors ±pivot_len
        left = v[pivot_i - pivot_len : pivot_i]
        right = v[pivot_i + 1 : pivot_i + pivot_len + 1]
        if len(left) < pivot_len or len(right) < pivot_len:
            continue
        if not (v[pivot_i] > max(left) and v[pivot_i] > max(right)):
            continue

        mid = (h[pivot_i] + l[pivot_i]) / 2.0
        if os == 1:
            zones.append(
                {
                    "bull": True,
                    "price_high": mid,
                    "price_low": l[pivot_i],
                    "time_start": ts[pivot_i],
                    "avg": mid,
                    "color": "rgba(8, 153, 129, 0.2)",
                    "border": "#089981",
                }
            )
        else:
            zones.append(
                {
                    "bull": False,
                    "price_high": h[pivot_i],
                    "price_low": mid,
                    "time_start": ts[pivot_i],
                    "avg": mid,
                    "color": "rgba(242, 54, 69, 0.2)",
                    "border": "#f23645",
                }
            )

    # mitigation + keep last N
    last_t = ts[-1] if ts else 0
    bull_keep: list[dict[str, Any]] = []
    bear_keep: list[dict[str, Any]] = []
    for z in zones:
        # extend to end; filter mitigated by scanning after start
        start_idx = next((j for j, t in enumerate(ts) if t == z["time_start"]), None)
        if start_idx is None:
            continue
        mitigated = False
        for j in range(start_idx + 1, n):
            target = l[j] if mitigation == "Wick" else c[j]
            target_bear = h[j] if mitigation == "Wick" else c[j]
            if z["bull"] and target < z["price_low"]:
                mitigated = True
                z["time_end"] = ts[j]
                break
            if (not z["bull"]) and target_bear > z["price_high"]:
                mitigated = True
                z["time_end"] = ts[j]
                break
        if mitigated:
            continue
        z["time_end"] = last_t
        if z["bull"]:
            bull_keep.append(z)
        else:
            bear_keep.append(z)

    bull_keep = bull_keep[-bull_count:]
    bear_keep = bear_keep[-bear_count:]
    out_zones = bull_keep + bear_keep

    return {
        "id": "order_blocks",
        "pane": "main",
        "source": "tradingview_smc",
        "zones": [
            {
                "time_start": z["time_start"],
                "time_end": z["time_end"],
                "price_high": z["price_high"],
                "price_low": z["price_low"],
                "bull": z["bull"],
                "avg": z["avg"],
                "color": z["color"],
                "border": z["border"],
                # Подпись типа для UI-оверлея (Order Block)
                "kind": "ob_bull" if z["bull"] else "ob_bear",
                "label": "OB▲" if z["bull"] else "OB▼",
            }
            for z in out_zones
        ],
        "params": {
            "pivot_len": pivot_len,
            "bull_count": bull_count,
            "bear_count": bear_count,
            "mitigation": mitigation,
        },
    }


def _calc_three_bar_reversal(
    candles: list[Candle],
    *,
    brp_type: str = "All",
    trend_type: str = "None",
    trend_filt: str = "Aligned",
    ma_type: str = "HMA",
    ma_fast: int = 50,
    ma_slow: int = 200,
    atr_period: int = 10,
    factor: float = 3.0,
    donchian_len: int = 13,
) -> dict[str, Any]:
    """Three-bar reversal + фильтры тренда из scripts.txt (show3BR)."""
    ts = times(candles)
    o = [float(c.get("open") or 0) for c in candles]
    h, l, cl = highs(candles), lows(candles), closes(candles)
    n = len(cl)
    # тренд-фильтр (по умолчанию всегда разрешено)
    up_ok = [True] * n
    dn_ok = [True] * n
    if trend_type == "Moving Average Cloud":
        from impulse_platform.indicators.core import ema as _ema, sma as _sma, wma as _wma

        def _ma(src: list[float], length: int) -> list[float | None]:
            t = (ma_type or "HMA").upper()
            if t == "SMA":
                return _sma(src, length)
            if t == "EMA" or t == "RMA":
                return _ema(src, length)
            if t == "WMA" or t == "VWMA":
                return _wma(src, length)
            return _hma(src, length)

        fast = _ma(cl, max(1, ma_fast))
        slow = _ma(cl, max(1, ma_slow))
        for i in range(n):
            if fast[i] is None or slow[i] is None:
                continue
            aligned_up = cl[i] > fast[i] and fast[i] > slow[i]  # type: ignore[operator]
            aligned_dn = cl[i] < fast[i] and fast[i] < slow[i]  # type: ignore[operator]
            if trend_filt == "Opposite":
                up_ok[i], dn_ok[i] = aligned_dn, aligned_up
            else:
                up_ok[i], dn_ok[i] = aligned_up, aligned_dn
    elif trend_type == "Donchian Channels":
        os_ = 0
        for i in range(n):
            if i < donchian_len:
                continue
            upper = max(cl[i - donchian_len + 1 : i + 1])
            lower = min(cl[i - donchian_len + 1 : i + 1])
            prev_u = max(cl[i - donchian_len : i]) if i >= donchian_len else upper
            prev_l = min(cl[i - donchian_len : i]) if i >= donchian_len else lower
            if upper > prev_u:
                os_ = 1
            elif lower < prev_l:
                os_ = 0
            if trend_filt == "Opposite":
                up_ok[i], dn_ok[i] = os_ == 0, os_ == 1
            else:
                up_ok[i], dn_ok[i] = os_ == 1, os_ == 0
    elif trend_type == "Supertrend":
        # упрощённо: ATR trail сторона
        a = atr(candles, max(1, atr_period))
        trail = 0.0
        side = 1
        for i in range(n):
            if a[i] is None:
                continue
            if i == 0 or trail == 0:
                trail = cl[i] - factor * a[i]  # type: ignore[operator]
                continue
            if side == 1:
                trail = max(trail, cl[i] - factor * a[i])  # type: ignore[operator]
                if cl[i] < trail:
                    side = -1
                    trail = cl[i] + factor * a[i]  # type: ignore[operator]
            else:
                trail = min(trail, cl[i] + factor * a[i])  # type: ignore[operator]
                if cl[i] > trail:
                    side = 1
                    trail = cl[i] - factor * a[i]  # type: ignore[operator]
            if trend_filt == "Opposite":
                up_ok[i], dn_ok[i] = side < 0, side > 0
            else:
                up_ok[i], dn_ok[i] = side > 0, side < 0

    markers: list[dict[str, Any]] = []
    for i in range(2, n):
        bull_pat = (
            cl[i - 2] < o[i - 2]
            and l[i - 1] < l[i - 2]
            and h[i - 1] < h[i - 2]
            and cl[i - 1] < o[i - 1]
            and cl[i] > o[i]
            and h[i] > h[i - 2]
        )
        bear_pat = (
            cl[i - 2] > o[i - 2]
            and h[i - 1] > h[i - 2]
            and l[i - 1] > l[i - 2]
            and cl[i - 1] > o[i - 1]
            and cl[i] < o[i]
            and l[i] < l[i - 2]
        )
        # Normal / Enhanced / All — как brpType в Pine
        if bull_pat and up_ok[i]:
            enhanced = cl[i] > h[i - 2]
            if brp_type == "All" or (brp_type == "Enhanced" and enhanced) or (brp_type == "Normal" and not enhanced):
                markers.append(
                    {
                        "time": ts[i],
                        "position": "belowBar",
                        "color": "#2962ff",
                        "shape": "arrowUp",
                        "text": "3BR↑",
                    }
                )
        if bear_pat and dn_ok[i]:
            enhanced = cl[i] < l[i - 2]
            if brp_type == "All" or (brp_type == "Enhanced" and enhanced) or (brp_type == "Normal" and not enhanced):
                markers.append(
                    {
                        "time": ts[i],
                        "position": "aboveBar",
                        "color": "#ff9800",
                        "shape": "arrowDown",
                        "text": "3BR↓",
                    }
                )
    return {
        "id": "three_bar_reversal",
        "pane": "main",
        "source": "tradingview_smc",
        "markers": markers[-40:],
        "params": {"brpType": brp_type, "trendType3BR": trend_type},
    }


def calc_smc_flow(candles: list[Candle], **params: Any) -> dict[str, Any]:
    """
    Цельный SMC Flow System (scripts.txt) — единственный TV SMC индикатор.
    Сборщик: Mxwll / Fibs / HL / Sessions / UT / Hull / FVG / OB / 3BR / RS.
    """
    from impulse_platform.indicators._smc_flow_extra import (
        calc_auto_fibs,
        calc_high_low_levels,
        calc_mxwll_structure,
        calc_reversal_signals,
        calc_sessions,
    )
    from impulse_platform.indicators.smc_flow_schema import smc_flow_defaults

    p = {**smc_flow_defaults(), **params}
    interval = str(p.get("__interval") or p.get("_interval") or "5")
    vis_key = f"vis_{interval}"
    # если ключа нет (кастомный TF) — показываем; иначе уважаем Visibility
    if vis_key in p and not p.get(vis_key, True):
        return {
            "id": "smc_flow",
            "pane": "main",
            "source": "tradingview_smc",
            "lines": {},
            "zones": [],
            "markers": [],
            "hidden": True,
            "params": {"__interval": interval, "hidden_by_visibility": True},
            "style": {},
        }

    lines: dict[str, Any] = {}
    zones: list[Any] = []
    markers: list[Any] = []
    bull_c = str(p.get("bullC") or "#14D990")
    bear_c = str(p.get("bearC") or "#F24968")
    style: dict[str, Any] = {
        "bull": bull_c,
        "bear": bear_c,
        "ut_width": int(p.get("ut_line_width") or 2),
        "hull_width": int(p.get("hull_line_width") or p.get("thicknesSwitch") or 2),
        "fvg_opacity": int(p.get("fvg_fill_opacity") or 20),
        "ob_opacity": int(p.get("ob_fill_opacity") or 25),
        "fvg_bull": p.get("bullCss"),
        "fvg_bear": p.get("bearCss"),
        "ob_bull": p.get("bull_css"),
        "ob_bear": p.get("bear_css"),
    }

    def _merge(block: dict[str, Any], prefix: str = "") -> None:
        for k, v in (block.get("lines") or {}).items():
            lines[f"{prefix}{k}" if prefix else k] = v
        zones.extend(block.get("zones") or [])
        markers.extend(block.get("markers") or [])

    # --- Mxwll structure (BoS/CHoCH + swing labels) ---
    mx = calc_mxwll_structure(
        candles,
        int_sens=int(p.get("intSens") or 5),
        ext_sens=int(p.get("extSens") or 25),
        show_int=bool(p.get("showInt", True)),
        show_ext=bool(p.get("showExt", True)),
        int_stru=str(p.get("intStru") or "All"),
        ext_stru=str(p.get("extStru") or "All"),
        show_hhlh=bool(p.get("showHHLH", True)),
        show_hlll=bool(p.get("showHLLL", True)),
        bull_c=bull_c,
        bear_c=bear_c,
    )
    _merge(mx)

    # --- Auto Fibs ---
    fib_levels = [
        ("236", float(p.get("fib1") or 0.236), bool(p.get("show236", True)), str(p.get("fib1col") or "#888888")),
        ("382", float(p.get("fib2") or 0.382), bool(p.get("show382", True)), str(p.get("fib2col") or "#00FF00")),
        ("5", float(p.get("fib3") or 0.5), bool(p.get("show5", True)), str(p.get("fib3col") or "#FFFF00")),
        ("618", float(p.get("fib4") or 0.618), bool(p.get("show618", True)), str(p.get("fib4col") or "#FF9800")),
        ("786", float(p.get("fib5") or 0.786), bool(p.get("show786", True)), str(p.get("fib5col") or "#F44336")),
        ("886", float(p.get("fib6") or 0.886), bool(p.get("show886", True)), str(p.get("fib6col") or "#9C27B0")),
        ("113", float(p.get("fib7") or 1.13), bool(p.get("show113", True)), str(p.get("fib7col") or "#2196F3")),
        ("127", float(p.get("fib8") or 1.27), bool(p.get("show127", True)), str(p.get("fib8col") or "#009688")),
        ("141", float(p.get("fib9") or 1.41), bool(p.get("show141", True)), str(p.get("fib9col") or "#800000")),
        ("1618", float(p.get("fib10") or 1.618), bool(p.get("show161", True)), str(p.get("fib10col") or "#000080")),
    ]
    _merge(
        calc_auto_fibs(
            candles,
            show_fibs=bool(p.get("showFibs", True)),
            levels=fib_levels,
            meta=mx.get("meta") or {},
        )
    )

    # --- High / Low (4H / 1D) ---
    _merge(
        calc_high_low_levels(
            candles,
            interval=interval,
            show_1d=bool(p.get("show1D", True)),
            show_1d_lab=bool(p.get("show1DLab", True)),
            show_4h=bool(p.get("show4H", True)),
            show_4h_lab=bool(p.get("show4hLab", True)),
        )
    )

    # --- Sessions ---
    _merge(
        calc_sessions(
            candles,
            ny_col=str(p.get("nyCol") or "#f24968"),
            as_col=str(p.get("asCol") or "#14D990"),
            lo_col=str(p.get("loCol") or "#F2B807"),
        )
    )

    # UT Bot — линия trail всегда; маркеры по флагу
    ut = _calc_ut_bot(
        candles,
        key_value=float(p.get("a") or 2),
        atr_period=int(p.get("c") or 6),
        max_signals=(
            int(p.get("maxUTLabels") or 3)
            if p.get("keepRecentOnly", True)
            else 30
        ),
    )
    if p.get("showUTLabels", True):
        markers.extend(ut.get("markers") or [])
    for k, v in (ut.get("lines") or {}).items():
        lines[f"ut_{k}"] = v

    # Hull Suite
    hull = _calc_hull_suite(
        candles,
        length=int(p.get("length") or 55),
        mode=str(p.get("modeSwitch") or "Hma"),
        length_mult=float(p.get("lengthMult") or 1.0),
    )
    for k, v in (hull.get("lines") or {}).items():
        lines[f"hull_{k}"] = v

    # FVG
    if p.get("showLuxFVG", True):
        max_z = int(p.get("showLastFVG") or 0)
        fvg = _calc_fvg(
            candles,
            threshold_pct=float(p.get("thresholdPer") or 0),
            extend=int(p.get("extendFVG") or 20),
            max_zones=max_z if max_z > 0 else 40,
        )
        zones.extend(fvg.get("zones") or [])
        for k, v in (fvg.get("lines") or {}).items():
            lines[f"fvg_{k}"] = v

    # Order Blocks
    if p.get("showLuxOB", True):
        ob = _calc_order_blocks(
            candles,
            pivot_len=int(p.get("lengthOB") or 5),
            bull_count=int(p.get("bull_ext_last") or 3),
            bear_count=int(p.get("bear_ext_last") or 3),
            mitigation=str(p.get("mitigationOB") or "Wick"),
        )
        zones.extend(ob.get("zones") or [])
        for k, v in (ob.get("lines") or {}).items():
            lines[f"ob_{k}"] = v

    # Three Bar Reversal (с фильтрами тренда)
    if p.get("show3BR", True):
        tbr = _calc_three_bar_reversal(
            candles,
            brp_type=str(p.get("brpType") or "All"),
            trend_type=str(p.get("trendType3BR") or "None"),
            trend_filt=str(p.get("trendFilt3BR") or "Aligned"),
            ma_type=str(p.get("maType3BR") or "HMA"),
            ma_fast=int(p.get("maFLength3BR") or 50),
            ma_slow=int(p.get("maSLength3BR") or 200),
            atr_period=int(p.get("atrPeriod3BR") or 10),
            factor=float(p.get("factor3BR") or 3),
            donchian_len=int(p.get("length3BR") or 13),
        )
        markers.extend(tbr.get("markers") or [])

    # Reversal Signals
    if p.get("showRS", True):
        _merge(
            calc_reversal_signals(
                candles,
                show_rs=True,
                show_sr=bool(p.get("srLRS", True)),
            )
        )

    return {
        "id": "smc_flow",
        "pane": "main",
        "source": "tradingview_smc",
        "lines": lines,
        "zones": zones,
        "markers": markers[-120:],
        "params": {
            "a": p.get("a"),
            "c": p.get("c"),
            "length": p.get("length"),
            "modeSwitch": p.get("modeSwitch"),
            "__interval": interval,
            "blocks": ["mxwll", "fibs", "hl", "sessions", "ut", "hull", "fvg", "ob", "3br", "rs"],
        },
        "style": style,
    }


from impulse_platform.indicators.price_action_dgt import calc_price_action_dgt

TV_CALC = {
    "smc_flow": calc_smc_flow,
    "price_action_dgt": calc_price_action_dgt,
}
