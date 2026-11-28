"""
Доп. блоки SMC Flow из scripts.txt, которых не было в calc:
  Mxwll structure (BoS/CHoCH + HH/LH), Auto Fibs, High/Low, Sessions, Reversal Signals.

Используются только сборщиком calc_smc_flow — отдельных записей каталога нет.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from impulse_platform.indicators.core import Candle, closes, highs, lows, series_points, times


def _level_line(ts: list[int], start_i: int, end_i: int, price: float) -> list[dict[str, Any]]:
    """Горизонтальный отрезок уровня для LWC."""
    if start_i < 0 or end_i < start_i or start_i >= len(ts):
        return []
    end_i = min(end_i, len(ts) - 1)
    return [
        {"time": ts[start_i], "value": float(price)},
        {"time": ts[end_i], "value": float(price)},
    ]


def _calc_pivots(h: list[float], l: list[float], length_calc: int) -> tuple[list[float], list[float]]:
    """
    Порт calculatePivots из scripts.txt.
    highArr.unshift → index0=current; confirmation = get(lengthCalc).
    """
    n = len(h)
    top = [0.0] * n
    bot = [0.0] * n
    lc = max(1, int(length_calc))
    intra = 0
    for i in range(n):
        if i < lc + 1:
            continue
        # slice(0, lc) = бары i .. i-(lc-1); confirmation = i-lc
        up = max(h[i - lc + 1 : i + 1])
        dn = min(l[i - lc + 1 : i + 1])
        c_hi = h[i - lc]
        c_lo = l[i - lc]
        prev = intra
        if c_hi > up:
            intra = 0
        elif c_lo < dn:
            intra = 1
        if intra == 0 and prev != 0:
            top[i - lc] = float(c_hi)
        if intra == 1 and prev != 1:
            bot[i - lc] = float(c_lo)
    return top, bot


def calc_mxwll_structure(
    candles: list[Candle],
    *,
    int_sens: int = 5,
    ext_sens: int = 25,
    show_int: bool = True,
    show_ext: bool = True,
    int_stru: str = "All",
    ext_stru: str = "All",
    show_hhlh: bool = True,
    show_hlll: bool = True,
    bull_c: str = "#14D990",
    bear_c: str = "#F24968",
) -> dict[str, Any]:
    """Mxwll: pivots + HH/LH/LL/HL + BoS/CHoCH (internal/external)."""
    ts = times(candles)
    h, l, cl = highs(candles), lows(candles), closes(candles)
    n = len(cl)
    markers: list[dict[str, Any]] = []
    lines: dict[str, Any] = {}

    big_up, big_dn = _calc_pivots(h, l, ext_sens)
    small_up, small_dn = _calc_pivots(h, l, int_sens)

    upaxis = 0.0
    dnaxis = 0.0
    upside = 1.0
    downside = 1.0
    moving = 0.0
    last_ext_up_i = -1
    last_ext_dn_i = -1

    for i in range(n):
        if big_up[i] != 0:
            txt = "HH" if (upaxis == 0 or big_up[i] > upaxis) else "LH"
            if show_hhlh:
                markers.append(
                    {
                        "time": ts[i],
                        "position": "aboveBar",
                        "color": bear_c,
                        "shape": "arrowDown",
                        "text": txt,
                        "price": float(big_up[i]),
                    }
                )
            upaxis = big_up[i]
            upside = 1.0
            last_ext_up_i = i
            lines[f"ext_swing_hi_{i}"] = _level_line(ts, i, min(n - 1, i + max(3, ext_sens)), upaxis)

        if big_dn[i] != 0:
            txt = "LL" if (dnaxis == 0 or big_dn[i] < dnaxis) else "HL"
            if show_hlll:
                markers.append(
                    {
                        "time": ts[i],
                        "position": "belowBar",
                        "color": bull_c,
                        "shape": "arrowUp",
                        "text": txt,
                        "price": float(big_dn[i]),
                    }
                )
            dnaxis = big_dn[i]
            downside = 1.0
            last_ext_dn_i = i
            lines[f"ext_swing_lo_{i}"] = _level_line(ts, i, min(n - 1, i + max(3, ext_sens)), dnaxis)

        if show_ext and i > 0:
            if upaxis and upside != 0 and cl[i - 1] <= upaxis < cl[i]:
                label = ("CHoCH" if ext_stru != "BoS" else "") if moving < 0 else ("BoS" if ext_stru != "CHoCH" else "")
                if label and (ext_stru == "All" or label == ext_stru):
                    markers.append(
                        {
                            "time": ts[i],
                            "position": "belowBar",
                            "color": bull_c,
                            "shape": "circle",
                            "text": label,
                            "price": float(upaxis),
                        }
                    )
                    if last_ext_up_i >= 0:
                        lines[f"bos_up_{i}"] = _level_line(ts, last_ext_up_i, i, upaxis)
                upside = 0.0
                moving = 1.0
            if dnaxis and downside != 0 and cl[i - 1] >= dnaxis > cl[i]:
                label = ("CHoCH" if ext_stru != "BoS" else "") if moving > 0 else ("BoS" if ext_stru != "CHoCH" else "")
                if label and (ext_stru == "All" or label == ext_stru):
                    markers.append(
                        {
                            "time": ts[i],
                            "position": "aboveBar",
                            "color": bear_c,
                            "shape": "circle",
                            "text": label,
                            "price": float(dnaxis),
                        }
                    )
                    if last_ext_dn_i >= 0:
                        lines[f"bos_dn_{i}"] = _level_line(ts, last_ext_dn_i, i, dnaxis)
                downside = 0.0
                moving = -1.0

    if show_int:
        up_s = dn_s = 0.0
        up_s_i = dn_s_i = 0
        upside_s = downside_s = moving_s = 0.0
        for i in range(n):
            if small_up[i] != 0:
                up_s, up_s_i, upside_s = small_up[i], i, 1.0
            if small_dn[i] != 0:
                dn_s, dn_s_i, downside_s = small_dn[i], i, 1.0
            if i > 0 and up_s and upside_s != 0 and cl[i - 1] <= up_s < cl[i]:
                label = ("I-CHoCH" if int_stru != "BoS" else "") if moving_s < 0 else ("I-BoS" if int_stru != "CHoCH" else "")
                if label and (int_stru == "All" or int_stru in label):
                    markers.append(
                        {
                            "time": ts[i],
                            "position": "belowBar",
                            "color": bull_c,
                            "shape": "circle",
                            "text": label,
                            "price": float(up_s),
                        }
                    )
                    lines[f"ibos_up_{i}"] = _level_line(ts, up_s_i, i, up_s)
                upside_s, moving_s = 0.0, 1.0
            if i > 0 and dn_s and downside_s != 0 and cl[i - 1] >= dn_s > cl[i]:
                label = ("I-CHoCH" if int_stru != "BoS" else "") if moving_s > 0 else ("I-BoS" if int_stru != "CHoCH" else "")
                if label and (int_stru == "All" or int_stru in label):
                    markers.append(
                        {
                            "time": ts[i],
                            "position": "aboveBar",
                            "color": bear_c,
                            "shape": "circle",
                            "text": label,
                            "price": float(dn_s),
                        }
                    )
                    lines[f"ibos_dn_{i}"] = _level_line(ts, dn_s_i, i, dn_s)
                downside_s, moving_s = 0.0, -1.0

    if len(markers) > 120:
        markers = markers[-120:]
    swing_keys = [k for k in lines if k.startswith("ext_swing_")]
    if len(swing_keys) > 40:
        for k in swing_keys[:-40]:
            lines.pop(k, None)

    return {
        "lines": lines,
        "markers": markers,
        "zones": [],
        "meta": {"upaxis": upaxis, "dnaxis": dnaxis, "up_i": last_ext_up_i, "dn_i": last_ext_dn_i},
    }


def calc_auto_fibs(
    candles: list[Candle],
    *,
    show_fibs: bool = True,
    levels: list[tuple[str, float, bool, str]] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Auto Fibs от последнего внешнего свинга Mxwll (fallback — range 80 баров)."""
    if not show_fibs or not candles:
        return {"lines": {}, "markers": []}
    ts = times(candles)
    h, l = highs(candles), lows(candles)
    n = len(ts)
    meta = meta or {}
    y1 = float(meta.get("upaxis") or 0)
    y2 = float(meta.get("dnaxis") or 0)
    start_i = int(meta.get("up_i") or meta.get("dn_i") or 0)
    if not y1 or not y2:
        w = min(80, n)
        seg_h, seg_l = h[-w:], l[-w:]
        y1, y2 = max(seg_h), min(seg_l)
        start_i = n - w
    sub = y1 - y2
    if abs(sub) < 1e-12:
        return {"lines": {}, "markers": []}
    start_i = max(0, min(start_i, n - 1))
    lines: dict[str, Any] = {}
    markers: list[dict[str, Any]] = []
    for name, ratio, enabled, col in levels or []:
        if not enabled:
            continue
        price = sub * float(ratio) + y2
        lines[f"fib_{name}"] = _level_line(ts, start_i, n - 1, price)
        markers.append(
            {
                "time": ts[-1],
                "position": "aboveBar",
                "color": col,
                "shape": "circle",
                "text": f"{ratio:g}",
            }
        )
    return {"lines": lines, "markers": markers[-12:]}


def _bars_per_hours(interval: str, hours: float) -> int:
    mapping = {
        "1": 1,
        "3": 3,
        "5": 5,
        "15": 15,
        "30": 30,
        "60": 60,
        "120": 120,
        "240": 240,
        "D": 1440,
        "1D": 1440,
    }
    mins = mapping.get(str(interval), 5)
    return max(1, int(round(hours * 60 / mins)))


def calc_high_low_levels(
    candles: list[Candle],
    *,
    interval: str = "5",
    show_1d: bool = True,
    show_1d_lab: bool = True,
    show_4h: bool = True,
    show_4h_lab: bool = True,
) -> dict[str, Any]:
    """4H / 1D High-Low rolling окном текущего ТФ (без request.security)."""
    ts = times(candles)
    h, l = highs(candles), lows(candles)
    n = len(ts)
    lines: dict[str, Any] = {}
    markers: list[dict[str, Any]] = []
    if n < 5:
        return {"lines": lines, "markers": markers}

    def rolling(bars: int, prefix: str, show: bool, show_lab: bool) -> None:
        if not show:
            return
        hi_line: list[float | None] = [None] * n
        lo_line: list[float | None] = [None] * n
        for i in range(n):
            a = max(0, i - bars + 1)
            hi_line[i] = max(h[a : i + 1])
            lo_line[i] = min(l[a : i + 1])
        lines[f"{prefix}_high"] = series_points(ts, hi_line)
        lines[f"{prefix}_low"] = series_points(ts, lo_line)
        if show_lab and hi_line[-1] is not None:
            markers.append(
                {"time": ts[-1], "position": "aboveBar", "color": "#00E5FF", "shape": "circle", "text": f"{prefix}H"}
            )
            markers.append(
                {"time": ts[-1], "position": "belowBar", "color": "#00E5FF", "shape": "circle", "text": f"{prefix}L"}
            )

    rolling(_bars_per_hours(interval, 4), "h4", show_4h, show_4h_lab)
    rolling(_bars_per_hours(interval, 24), "d1", show_1d, show_1d_lab)
    return {"lines": lines, "markers": markers}


def _ny_hm(ts_sec: int) -> tuple[int, int]:
    """NY time ≈ UTC-4 (достаточно для сессионных зон)."""
    dt = datetime.fromtimestamp(int(ts_sec), tz=timezone.utc) - timedelta(hours=4)
    return dt.hour, dt.minute


def calc_sessions(
    candles: list[Candle],
    *,
    ny_col: str = "#f24968",
    as_col: str = "#14D990",
    lo_col: str = "#F2B807",
) -> dict[str, Any]:
    """Сессии NY/Asia/London как зоны по scripts.txt timeIsInRange."""
    ts = times(candles)
    h, l = highs(candles), lows(candles)
    zones: list[dict[str, Any]] = []
    markers: list[dict[str, Any]] = []
    if not ts:
        return {"zones": zones, "markers": markers, "lines": {}}

    def session_of(hour: int, minute: int) -> str | None:
        hm = hour * 60 + minute
        if 9 * 60 + 30 <= hm <= 16 * 60:
            return "NY"
        if hm >= 20 * 60 or hm <= 2 * 60:
            return "Asia"
        if 3 * 60 <= hm <= 11 * 60 + 30:
            return "London"
        return None

    colors = {"NY": ny_col, "Asia": as_col, "London": lo_col}
    cur: str | None = None
    start = 0
    hi = lo = 0.0

    def flush(end_i: int) -> None:
        nonlocal cur, start, hi, lo
        if cur is None or end_i < start:
            return
        zones.append(
            {
                "time_start": ts[start],
                "time_end": ts[end_i],
                "price_high": hi,
                "price_low": lo,
                "bull": cur != "NY",
                "border": colors[cur],
                "session": cur,
                "kind": f"session_{cur.lower()}",
                "label": cur,  # NY / Asia / London
            }
        )

    for i in range(len(ts)):
        hh, mm = _ny_hm(int(ts[i]))
        name = session_of(hh, mm)
        if name != cur:
            if cur is not None:
                flush(i - 1)
            if name:
                markers.append(
                    {
                        "time": ts[i],
                        "position": "aboveBar",
                        "color": colors[name],
                        "shape": "square",
                        "text": name,
                    }
                )
            cur = name
            start = i
            hi, lo = h[i], l[i]
        elif cur is not None:
            hi = max(hi, h[i])
            lo = min(lo, l[i])
    if cur is not None:
        flush(len(ts) - 1)
    return {"zones": zones[-12:], "markers": markers[-24:], "lines": {}}


def calc_reversal_signals(
    candles: list[Candle],
    *,
    show_rs: bool = True,
    show_sr: bool = True,
) -> dict[str, Any]:
    """Simplified Reversal Signals (TD-like count 9) из scripts.txt showRS."""
    if not show_rs or not candles:
        return {"lines": {}, "markers": []}
    ts = times(candles)
    h, l, cl = highs(candles), lows(candles), closes(candles)
    n = len(cl)
    b_count = s_count = 0
    resist: list[float | None] = [None] * n
    support: list[float | None] = [None] * n
    cur_res: float | None = None
    cur_sup: float | None = None
    markers: list[dict[str, Any]] = []
    for i in range(n):
        if i < 4:
            continue
        if cl[i] < cl[i - 4]:
            b_count = 1 if b_count == 9 else b_count + 1
            s_count = 0
        else:
            s_count = 1 if s_count == 9 else s_count + 1
            b_count = 0
        if b_count == 9:
            cur_res = max(h[i - 8 : i + 1])
            markers.append(
                {"time": ts[i], "position": "belowBar", "color": "#089981", "shape": "arrowUp", "text": "RS↑"}
            )
        elif cur_res is not None and cl[i] > cur_res:
            cur_res = None
        if s_count == 9:
            cur_sup = min(l[i - 8 : i + 1])
            markers.append(
                {"time": ts[i], "position": "aboveBar", "color": "#f23645", "shape": "arrowDown", "text": "RS↓"}
            )
        elif cur_sup is not None and cl[i] < cur_sup:
            cur_sup = None
        resist[i] = cur_res
        support[i] = cur_sup
    lines: dict[str, Any] = {}
    if show_sr:
        lines["rs_resistance"] = series_points(ts, resist)
        lines["rs_support"] = series_points(ts, support)
    return {"lines": lines, "markers": markers[-40:]}
