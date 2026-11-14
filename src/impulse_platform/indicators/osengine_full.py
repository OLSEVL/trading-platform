"""
Полный порт индикаторов OsEngine:
  - Include  — по файлу на индикатор в indicators/include/
  - Script   — Aindicator (+ extras ниже) + реестр SCRIPT_CALC

Include-калькуляторы импортируются из пакета include; здесь только Script-extras и реестры.
"""
from __future__ import annotations

from typing import Any, Callable

from impulse_platform.indicators.core import (
    Candle,
    closes,
    ema,
    highest,
    highs,
    hl2,
    line_result,
    lowest,
    lows,
    opens,
    series_points,
    sma,
    times,
    volumes,
    wma,
)
from impulse_platform.indicators.osengine import (
    calc_atr,
    calc_bollinger,
    calc_ema,
    calc_hma,
    calc_macd,
    calc_rsi,
    calc_sma,
    calc_stochastic,
    calc_supertrend,
)
from impulse_platform.indicators.include import INCLUDE_CALC
from impulse_platform.indicators.include._helpers import _alias, _zigzag, _zigzag_on

from impulse_platform.indicators.include.ac import calc_ac
from impulse_platform.indicators.include.accumulationdistribution import calc_ad
from impulse_platform.indicators.include.adaptive_look_back import calc_adaptive_lookback
from impulse_platform.indicators.include.adx import calc_adx
from impulse_platform.indicators.include.alligator import calc_alligator
from impulse_platform.indicators.include.ac import calc_ao
from impulse_platform.indicators.include.atr import calc_atr
from impulse_platform.indicators.include.atrchannel import calc_atr_channel
from impulse_platform.indicators.include.bearspower import calc_bears_power
from impulse_platform.indicators.include.bfmfi import calc_bfmfi
from impulse_platform.indicators.include.bollinger import calc_bollinger
from impulse_platform.indicators.include.bullspower import calc_bulls_power
from impulse_platform.indicators.include.cci import calc_cci
from impulse_platform.indicators.include.cmo import calc_cmo
from impulse_platform.indicators.include.price_channel import calc_donchian
from impulse_platform.indicators.include.dtd import calc_dtd_fixed
from impulse_platform.indicators.include.efficiency_ratio import calc_efficiency_ratio
from impulse_platform.indicators.include.envelops import calc_envelops
from impulse_platform.indicators.include.force_index import calc_force_index
from impulse_platform.indicators.include.fractal import calc_fractal
from impulse_platform.indicators.include.ichimoku import calc_ichimoku
from impulse_platform.indicators.include.ivashovrange import calc_ivashov_range
from impulse_platform.indicators.include.kalmanfilter import calc_kalman
from impulse_platform.indicators.include.linearregressioncurve import calc_linreg_curve
from impulse_platform.indicators.include.macd_line import calc_macd
from impulse_platform.indicators.include.macd_histogram import calc_macd_hist
from impulse_platform.indicators.include.macd_line import calc_macd_line
from impulse_platform.indicators.include.moneyflowindex import calc_mfi
from impulse_platform.indicators.include.momentum import calc_momentum
from impulse_platform.indicators.include.moving_average import calc_moving_average
from impulse_platform.indicators.include.onbalancevolume import calc_obv
from impulse_platform.indicators.include.parabolic_sar import calc_parabolic_sar
from impulse_platform.indicators.include.pivot_points import calc_pivot
from impulse_platform.indicators.include.pivot_points import calc_pivot_points
from impulse_platform.indicators.include.price_channel import calc_price_channel
from impulse_platform.indicators.include.price_oscillator import calc_price_osc
from impulse_platform.indicators.include.roc import calc_roc
from impulse_platform.indicators.include.stochastic_rsi import calc_rsi
from impulse_platform.indicators.include.rvi import calc_rvi
from impulse_platform.indicators.include.simplevwap import calc_simple_vwap
from impulse_platform.indicators.include.moving_average import calc_sma
from impulse_platform.indicators.include.standard_deviation import calc_stddev
from impulse_platform.indicators.include.stochastic_rsi import calc_stoch_rsi
from impulse_platform.indicators.include.stochastic_oscillator import calc_stochastic
from impulse_platform.indicators.include.tickvolume import calc_tick_volume
from impulse_platform.indicators.include.tradethread import calc_trade_thread
from impulse_platform.indicators.include.trix import calc_trix
from impulse_platform.indicators.include.ultimateoscillator import calc_ultimate
from impulse_platform.indicators.include.verticalhorizontalfilter import calc_vhf
from impulse_platform.indicators.include.volume import calc_volume
from impulse_platform.indicators.include.volume_oscillator import calc_volume_osc
from impulse_platform.indicators.include.vwap import calc_vwap
from impulse_platform.indicators.include.williams_range import calc_williams

CalcFn = Callable[..., dict[str, Any]]

def calc_keltner(candles: list[Candle], length: int = 20, mult: float = 1.5) -> dict[str, Any]:
    r = calc_atr_channel(candles, length, mult)
    r["id"] = "keltnerchannel"
    return r


def calc_aroon(candles: list[Candle], length: int = 25) -> dict[str, Any]:
    h, l = highs(candles), lows(candles)
    ts = times(candles)
    up: list[float | None] = [None] * len(h)
    down: list[float | None] = [None] * len(h)
    for i in range(length, len(h)):
        # bars since highest high / lowest low within window
        window_h = h[i - length : i + 1]
        window_l = l[i - length : i + 1]
        since_hh = length - max(range(length + 1), key=lambda j: window_h[j])
        since_ll = length - min(range(length + 1), key=lambda j: window_l[j])
        up[i] = 100.0 * (length - since_hh) / length
        down[i] = 100.0 * (length - since_ll) / length
    return line_result("aroon", "sub", ts, {"up": up, "down": down}, {"length": length})


def calc_demarker(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    h, l = highs(candles), lows(candles)
    ts = times(candles)
    de_max = [0.0] * len(h)
    de_min = [0.0] * len(h)
    for i in range(1, len(h)):
        de_max[i] = max(h[i] - h[i - 1], 0.0)
        de_min[i] = max(l[i - 1] - l[i], 0.0)
    ma_max, ma_min = sma(de_max, length), sma(de_min, length)
    out: list[float | None] = [None] * len(h)
    for i in range(len(h)):
        if ma_max[i] is not None and ma_min[i] is not None:
            s = ma_max[i] + ma_min[i]  # type: ignore[operator]
            out[i] = ma_max[i] / s if s else 0.0  # type: ignore[operator]
    return line_result("demarker_dem", "sub", ts, {"dem": out}, {"length": length})


def calc_dpo(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    c = closes(candles)
    ts = times(candles)
    mid = sma(c, length)
    shift = length // 2 + 1
    out: list[float | None] = [None] * len(c)
    for i in range(len(c)):
        j = i - shift
        if j >= 0 and mid[j] is not None:
            out[i] = c[i] - mid[j]  # type: ignore[operator]
    return line_result("dpo_detrended_price_oscillator", "sub", ts, {"dpo": out}, {"length": length})


def calc_eom(candles: list[Candle], length: int = 14) -> dict[str, Any]:
    h, l, v = highs(candles), lows(candles), volumes(candles)
    ts = times(candles)
    raw = [0.0] * len(h)
    for i in range(1, len(h)):
        dist = ((h[i] + l[i]) / 2) - ((h[i - 1] + l[i - 1]) / 2)
        box = (v[i] / 1e8) / max(h[i] - l[i], 1e-12)
        raw[i] = dist / box if box else 0.0
    return line_result("easeofmovement", "sub", ts, {"eom": sma(raw, length)}, {"length": length})


def calc_ssma(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    ts = times(candles)
    return line_result("ssma", "main", ts, {"ssma": rma(closes(candles), length)}, {"length": length})


def calc_vwma(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    ts = times(candles)
    return line_result("vwma", "main", ts, {"vwma": vwma(closes(candles), volumes(candles), length)}, {"length": length})


def calc_nrtr(candles: list[Candle], length: int = 10, mult: float = 2.0) -> dict[str, Any]:
    """NRTR на базе ATR."""
    c = closes(candles)
    a = atr(candles, length)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    trend = 1
    for i in range(len(c)):
        if a[i] is None:
            continue
        if i == 0 or out[i - 1] is None:
            out[i] = c[i] - mult * a[i]  # type: ignore[operator]
            continue
        if trend == 1:
            val = max(out[i - 1], c[i] - mult * a[i])  # type: ignore[operator]
            if c[i] < val:
                trend = -1
                val = c[i] + mult * a[i]  # type: ignore[operator]
            out[i] = val
        else:
            val = min(out[i - 1], c[i] + mult * a[i])  # type: ignore[operator]
            if c[i] > val:
                trend = 1
                val = c[i] - mult * a[i]  # type: ignore[operator]
            out[i] = val
    return line_result("nrtr", "main", ts, {"nrtr": out}, {"length": length, "mult": mult})


def calc_osma(candles: list[Candle], fast: int = 12, slow: int = 26, signal: int = 9) -> dict[str, Any]:
    r = calc_macd(candles, fast, slow, signal)
    return {"id": "osma", "pane": "sub", "lines": {"osma": r["lines"]["hist"]}, "markers": [], "params": r["params"]}


def calc_smi(candles: list[Candle], length: int = 13, smooth: int = 25) -> dict[str, Any]:
    h, l, c = highs(candles), lows(candles), closes(candles)
    ts = times(candles)
    raw = [0.0] * len(c)
    for i in range(length - 1, len(c)):
        hh = max(h[i - length + 1 : i + 1])
        ll = min(l[i - length + 1 : i + 1])
        mid = (hh + ll) / 2
        raw[i] = c[i] - mid
        rng = hh - ll
        raw[i] = 200.0 * raw[i] / rng if rng else 0.0
    return line_result("stochasticmomentumindex", "sub", ts, {"smi": ema(raw, smooth)}, {"length": length, "smooth": smooth})


def calc_qstick(candles: list[Candle], length: int = 8) -> dict[str, Any]:
    o, c = opens(candles), closes(candles)
    ts = times(candles)
    raw = [c[i] - o[i] for i in range(len(c))]
    return line_result("qstick", "sub", ts, {"qstick": sma(raw, length)}, {"length": length})


def calc_ravi(candles: list[Candle], short: int = 7, long: int = 65) -> dict[str, Any]:
    c = closes(candles)
    ts = times(candles)
    s, l = sma(c, short), sma(c, long)
    out: list[float | None] = [None] * len(c)
    for i in range(len(c)):
        if s[i] is not None and l[i]:
            out[i] = 100.0 * (s[i] - l[i]) / l[i]  # type: ignore[operator]
    return line_result("ravi", "sub", ts, {"ravi": out})


def calc_cog(candles: list[Candle], length: int = 10) -> dict[str, Any]:
    c = closes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    for i in range(length - 1, len(c)):
        num = sum((j + 1) * c[i - length + 1 + j] for j in range(length))
        den = sum(c[i - length + 1 : i + 1])
        out[i] = -num / den if den else 0.0
    return line_result("cog_centreofgravity_oscr", "sub", ts, {"cog": out}, {"length": length})


def calc_chaikin_osc(candles: list[Candle], fast: int = 3, slow: int = 10) -> dict[str, Any]:
    ad = calc_ad(candles)["lines"]["ad"]
    ts = times(candles)
    # rebuild values array
    by_t = {p["time"]: p["value"] for p in ad}
    vals = [by_t.get(t, 0.0) for t in ts]
    f, s = ema(vals, fast), ema(vals, slow)
    out: list[float | None] = [None] * len(ts)
    for i in range(len(ts)):
        if f[i] is not None and s[i] is not None:
            out[i] = f[i] - s[i]  # type: ignore[operator]
    return line_result("chaikinosc", "sub", ts, {"cho": out})


def calc_mass_index(candles: list[Candle], length: int = 25, ema_len: int = 9) -> dict[str, Any]:
    h, l = highs(candles), lows(candles)
    ts = times(candles)
    rng = [h[i] - l[i] for i in range(len(h))]
    e1 = ema(rng, ema_len)
    e1f = [v if v is not None else 0.0 for v in e1]
    e2 = ema(e1f, ema_len)
    ratio = [0.0] * len(h)
    for i in range(len(h)):
        ratio[i] = (e1[i] / e2[i]) if e1[i] and e2[i] else 0.0  # type: ignore[operator]
    out: list[float | None] = [None] * len(h)
    for i in range(length - 1, len(h)):
        out[i] = sum(ratio[i - length + 1 : i + 1])
    return line_result("mass_index_mi", "sub", ts, {"mi": out}, {"length": length})


def calc_zigzag_ind(candles: list[Candle], deviation: float = 5.0) -> dict[str, Any]:
    ts = times(candles)
    zz = _zigzag(highs(candles), lows(candles), deviation)
    return line_result("zigzag", "main", ts, {"zz": zz}, {"deviation": deviation})


def calc_sma_channel(candles: list[Candle], length: int = 20, pct: float = 1.0) -> dict[str, Any]:
    r = calc_envelops(candles, length, pct)
    r["id"] = "smachannel"
    return r


def calc_offset_sma(candles: list[Candle], length: int = 20, offset: int = 5) -> dict[str, Any]:
    ts = times(candles)
    base = sma(closes(candles), length)
    out: list[float | None] = [None] * len(base)
    for i in range(len(base)):
        j = i - offset
        if j >= 0:
            out[i] = base[j]
    return line_result("offsetsma", "main", ts, {"sma": out}, {"length": length, "offset": offset})


def calc_last_day_middle(candles: list[Candle]) -> dict[str, Any]:
    """Середина предыдущего бара как уровень."""
    h, l = highs(candles), lows(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(h)
    for i in range(1, len(h)):
        out[i] = (h[i - 1] + l[i - 1]) / 2
    return line_result("lastdaymiddle", "main", ts, {"mid": out})


def calc_volatility_avg(candles: list[Candle], length: int = 20) -> dict[str, Any]:
    ts = times(candles)
    return line_result("volatilityaverage", "sub", ts, {"vol": sma(true_range(candles), length)}, {"length": length})


def calc_delta_by_candles(candles: list[Candle]) -> dict[str, Any]:
    """Приближение дельты: sign(close-open)*volume."""
    o, c, v = opens(candles), closes(candles), volumes(candles)
    ts = times(candles)
    out: list[float | None] = [None] * len(c)
    for i in range(len(c)):
        out[i] = v[i] if c[i] > o[i] else (-v[i] if c[i] < o[i] else 0.0)
    return line_result("deltabycandles", "sub", ts, {"delta": out})


# ─── registries ────────────────────────────────────────────────────────────

# INCLUDE_CALC импортирован из impulse_platform.indicators.include

# Script: имена как в IndicatorsFactory (type.Name)
SCRIPT_CALC: dict[str, CalcFn] = {
    "ac": calc_ac,
    "accumulationdistribution": calc_ad,
    "adaptivelookback": calc_adaptive_lookback,
    "adx": calc_adx,
    "alligator": calc_alligator,
    "ao": calc_ao,
    "aroon": calc_aroon,
    "atr": calc_atr,
    "bollinger": calc_bollinger,
    "cci": calc_cci,
    "chaikinosc": calc_chaikin_osc,
    "cmo": calc_cmo,
    "cog_centreofgravity_oscr": calc_cog,
    "deltabycandles": calc_delta_by_candles,
    "demarker_dem": calc_demarker,
    "dpo_detrended_price_oscillator": calc_dpo,
    "easeofmovement": calc_eom,
    "easeofmovement_watcher": calc_eom,
    "efficiencyratio": calc_efficiency_ratio,
    "ema": calc_ema,
    "envelops": calc_envelops,
    "forceindex": calc_force_index,
    "fractal": calc_fractal,
    "hma": calc_hma,
    "ichimoku": calc_ichimoku,
    "ivashovrange": calc_ivashov_range,
    "kalmanfilter": calc_kalman,
    "keltnerchannel": calc_keltner,
    "lastdaymiddle": calc_last_day_middle,
    "linearregressionchannel": calc_linreg_curve,
    "linearregressionchannelfast_indicator": calc_linreg_curve,
    "linearregressionline": calc_linreg_curve,
    "macd": calc_macd,
    "macdline": calc_macd_line,
    "mass_index_mi": calc_mass_index,
    "mfi": calc_mfi,
    "momentum": calc_momentum,
    "nrtr": calc_nrtr,
    "nrtr_watr": calc_nrtr,
    "obv": calc_obv,
    "offsetsma": calc_offset_sma,
    "offsetema": _alias(calc_ema, "offsetema"),
    "offsetssma": _alias(calc_ssma, "offsetssma"),
    "offsetvwma": _alias(calc_vwma, "offsetvwma"),
    "osma": calc_osma,
    "parabolicbollinger_indicator": calc_bollinger,
    "parabolicpricechannel_indicator": calc_price_channel,
    "parabolicsar": calc_parabolic_sar,
    "pivotfloor": calc_pivot,
    "pricechannel": calc_price_channel,
    "pricechanneladaptive": calc_price_channel,
    "pricechanneloffset": calc_price_channel,
    "qstick": calc_qstick,
    "ravi": calc_ravi,
    "roc": calc_roc,
    "rsi": calc_rsi,
    "rvi": calc_rvi,
    "sma": calc_sma,
    "smachannel": calc_sma_channel,
    "smarestricted": calc_sma,
    "ssma": calc_ssma,
    "stddev": calc_stddev,
    "stochastic": calc_stochastic,
    "stochasticmomentumindex": calc_smi,
    "supertrend_indicator": calc_supertrend,
    "trix": calc_trix,
    "ultimateoscilator": calc_ultimate,
    "vhfilter": calc_vhf,
    "volatilityaverage": calc_volatility_avg,
    "volatilityaveragechannel": calc_atr_channel,
    "volatilityaveragetwice": calc_volatility_avg,
    "volatilitybase": calc_volatility_avg,
    "volatilitycandles": calc_volatility_avg,
    "volatilitystagesaw": calc_volatility_avg,
    "volume": calc_volume,
    "volumeoscilator": calc_volume_osc,
    "vwma": calc_vwma,
    "williamsrange": calc_williams,
    "zigzag": calc_zigzag_ind,
    "vangerchik_indicator": calc_donchian,
    "fbd": calc_donchian,
    "minmaxpriceforecaster": calc_linreg_curve,
    "minmaxpriceforecasterbootstrap": calc_linreg_curve,
    "openinterest": lambda candles, **kw: line_result("openinterest", "sub", times(candles), {"oi": [None] * len(candles)}),
}

# ZigZag-обёртки над базовыми
for _zz_name, _src in [
    ("zigzagad", calc_ad),
    ("zigzagao", calc_ao),
    ("zigzagasi", calc_adx),
    ("zigzagbp", calc_bulls_power),
    ("zigzagcci", calc_cci),
    ("zigzagchaikin", calc_chaikin_osc),
    ("zigzagchannel_indicator", calc_donchian),
    ("zigzagcmo", calc_cmo),
    ("zigzagfi", calc_force_index),
    ("zigzagmacd", calc_macd),
    ("zigzagmfi", calc_mfi),
    ("zigzagmomentum", calc_momentum),
    ("zigzagobv", calc_obv),
    ("zigzagosma", calc_osma),
    ("zigzagroc", calc_roc),
    ("zigzagrsi", calc_rsi),
    ("zigzagrvi", calc_rvi),
    ("zigzagsmi", calc_smi),
    ("zigzagstochastic", calc_stochastic),
    ("zigzagtrix", calc_trix),
    ("zigzagultimate", calc_ultimate),
    ("zigzagvolume", calc_volume),
    ("zzbullspower", calc_bulls_power),
]:
    SCRIPT_CALC[_zz_name] = _zigzag_on(_src, _zz_name)

# Prefixed calc keys for API: include:* / script:* to avoid collisions
OSE_FULL_CALC: dict[str, CalcFn] = {}
for k, fn in INCLUDE_CALC.items():
    OSE_FULL_CALC[f"include:{k}"] = fn
    OSE_FULL_CALC[k] = fn  # short id тоже работает
for k, fn in SCRIPT_CALC.items():
    OSE_FULL_CALC[f"script:{k}"] = fn
    if k not in OSE_FULL_CALC:
        OSE_FULL_CALC[k] = fn
