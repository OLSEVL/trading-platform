"""Каталог индикаторов OsEngine (Include + Script) + TradingView SMC Flow + схемы параметров."""

from __future__ import annotations

import inspect
import time
from typing import Any, Callable

from impulse_platform.indicators.indicator_help import summary_for
from impulse_platform.indicators.osengine_full import INCLUDE_CALC, OSE_FULL_CALC, SCRIPT_CALC
from impulse_platform.indicators.price_action_dgt import PA_DGT_ID, PA_DGT_TITLE
from impulse_platform.indicators.smc_flow_schema import SMC_FLOW_ID, SMC_FLOW_PARAMS, SMC_FLOW_TITLE
from impulse_platform.indicators.tradingview_smc import TV_CALC

Candle = dict[str, Any]
CalcFn = Callable[..., dict[str, Any]]

# Titles как в IndicarotCreateUi.xaml.cs (вкладка Include)
_INCLUDE_TITLES: list[tuple[str, str, str]] = [
    ("adaptive_look_back", "Adaptive Look Back", "sub"),
    ("adx", "ADX", "sub"),
    ("atr", "ATR", "sub"),
    ("atrchannel", "AtrChannel", "main"),
    ("alligator", "Alligator", "main"),
    ("ao", "AO", "sub"),
    ("ac", "AC", "sub"),
    ("accumulationdistribution", "AccumulationDistribution", "sub"),
    ("bollinger", "Bollinger", "main"),
    ("bfmfi", "BFMFI", "sub"),
    ("bullspower", "BullsPower", "sub"),
    ("bearspower", "BearsPower", "sub"),
    ("cmo", "CMO", "sub"),
    ("cci", "CCI", "sub"),
    ("dtd", "DTD", "main"),
    ("donchianchannel", "DonchianChannel", "main"),
    ("envelops", "Envelops", "main"),
    ("efficiency_ratio", "Efficiency Ratio", "sub"),
    ("fractal", "Fractal", "main"),
    ("force_index", "Force Index", "sub"),
    ("onbalancevolume", "OnBalanceVolume", "sub"),
    ("ichimoku", "Ichimoku", "main"),
    ("ivashovrange", "IvashovRange", "sub"),
    ("kalmanfilter", "KalmanFilter", "main"),
    ("linearregressioncurve", "LinearRegressionCurve", "main"),
    ("moving_average", "Moving Average", "main"),
    ("macd_histogram", "MACD Histogram", "sub"),
    ("macd_line", "MACD Line", "sub"),
    ("momentum", "Momentum", "sub"),
    ("moneyflowindex", "MoneyFlowIndex", "sub"),
    ("parabolic_sar", "Parabolic SAR", "main"),
    ("price_channel", "Price Channel", "main"),
    ("price_oscillator", "Price Oscillator", "sub"),
    ("pivot", "Pivot", "main"),
    ("pivot_points", "Pivot Points", "main"),
    ("rsi", "RSI", "sub"),
    ("roc", "ROC", "sub"),
    ("rvi", "RVI", "sub"),
    ("simplevwap", "SimpleVWAP", "main"),
    ("standard_deviation", "Standard Deviation", "sub"),
    ("stochastic_oscillator", "Stochastic Oscillator", "sub"),
    ("stochastic_rsi", "Stochastic Rsi", "sub"),
    ("tickvolume", "TickVolume", "sub"),
    ("trix", "Trix", "sub"),
    ("tradethread", "TradeThread", "sub"),
    ("ultimateoscillator", "UltimateOscillator", "sub"),
    ("verticalhorizontalfilter", "VerticalHorizontalFilter", "sub"),
    ("volume_oscillator", "Volume Oscillator", "sub"),
    ("volume", "Volume", "sub"),
    ("vwap", "VWAP", "main"),
    ("williams_range", "WilliamsRange", "sub"),
]

# TV: SMC Flow + Price Action DGT (S&R).
_TV_TITLES: list[tuple[str, str, str]] = [
    (SMC_FLOW_ID, SMC_FLOW_TITLE, "main"),
    (PA_DGT_ID, PA_DGT_TITLE, "main"),
]

# Простая схема параметров DGT для модалки настроек
_DGT_PARAMS: list[dict[str, Any]] = [
    {"name": "sr_source", "label": "S&R Source", "type": "string", "default": "volume", "options": ["volume", "price"]},
    {"name": "sr_fixed_lookback_bars", "label": "S&R Lookback", "type": "int", "default": 360},
    {"name": "volume_sma_length", "label": "Volume SMA", "type": "int", "default": 89},
    {"name": "v_spike_threshold", "label": "Volume Spike ×", "type": "float", "default": 4.669},
    {"name": "vp_fixed_lookback_bars", "label": "VP Lookback", "type": "int", "default": 360},
    {"name": "vp_profile_levels", "label": "VP Levels", "type": "int", "default": 100},
]

# Подписи параметров как в OsEngine (LabelIndicatorPeriod и т.п.)
_PARAM_LABELS: dict[str, str] = {
    "length": "Period / Length",
    "mult": "Deviation / Mult",
    "multiplier": "Multiplier",
    "atr_period": "ATR Period",
    "key_value": "Key Value",
    "max_signals": "Max Signals",
    "fast": "Fast",
    "slow": "Slow",
    "signal": "Signal",
    "k_period": "K Period",
    "d_period": "D Period",
    "k": "K Period",
    "d": "D Period",
    "rsi_len": "RSI Length",
    "stoch_len": "Stoch Length",
    "tenkan": "Tenkan",
    "kijun": "Kijun",
    "senkou": "Senkou",
    "step": "Step",
    "max_af": "Max AF",
    "pct": "Percent",
    "offset": "Offset",
    "mode": "Mode",
    "length_mult": "Length Mult",
    "threshold_pct": "Threshold %",
    "extend": "Extend",
    "max_zones": "Max Zones",
    "pivot_len": "Pivot Length",
    "bull_count": "Bull Count",
    "bear_count": "Bear Count",
    "mitigation": "Mitigation",
    "process": "Process Noise",
    "measure": "Measure Noise",
    "ma": "MA Length",
    "s1": "Short",
    "s2": "Middle",
    "s3": "Long",
    "short": "Short",
    "long": "Long",
    "ema_len": "EMA Length",
    "smooth": "Smooth",
    "deviation": "Deviation %",
}

_PARAM_OPTIONS: dict[str, list[str]] = {
    "mode": ["Hma", "Thma", "Ehma"],
    "mitigation": ["Wick", "Close"],
}


def _schema_from_fn(fn: CalcFn | None) -> list[dict[str, Any]]:
    """Схема параметров из signature калькулятора (как CreateParameterInt/Decimal в OsEngine)."""
    if fn is None:
        return []
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return []
    out: list[dict[str, Any]] = []
    for name, p in sig.parameters.items():
        if name == "candles":
            continue
        if p.kind not in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY):
            continue
        if p.default is inspect.Parameter.empty:
            continue
        d = p.default
        label = _PARAM_LABELS.get(name, name.replace("_", " ").title())
        if isinstance(d, bool):
            out.append({"name": name, "type": "bool", "default": d, "label": label})
        elif isinstance(d, int) and not isinstance(d, bool):
            out.append({"name": name, "type": "int", "default": int(d), "min": 1, "label": label})
        elif isinstance(d, float):
            out.append(
                {
                    "name": name,
                    "type": "float",
                    "default": float(d),
                    "min": 0,
                    "step": 0.01,
                    "label": label,
                }
            )
        elif isinstance(d, str):
            item: dict[str, Any] = {"name": name, "type": "string", "default": d, "label": label}
            if name in _PARAM_OPTIONS:
                item["options"] = _PARAM_OPTIONS[name]
            out.append(item)
        else:
            out.append({"name": name, "type": "string", "default": str(d), "label": label})
    return out


def _script_title(key: str) -> str:
    special = {
        "supertrend_indicator": "SuperTrend_indicator",
        "cog_centreofgravity_oscr": "COG_CentreOfGravity_Oscr",
        "demarker_dem": "DeMarker_DeM",
        "dpo_detrended_price_oscillator": "DPO_Detrended_Price_Oscillator",
        "mass_index_mi": "Mass_Index_MI",
        "nrtr_watr": "NRTR_WATR",
        "ultimateoscilator": "UltimateOscilator",
        "volumeoscilator": "VolumeOscilator",
        "vhfilter": "VHFilter",
        "zzbullspower": "ZZBullsPower",
        "linearregressionchannelfast_indicator": "LinearRegressionChannelFast_Indicator",
        "parabolicbollinger_indicator": "ParabolicBollinger_indicator",
        "parabolicpricechannel_indicator": "ParabolicPriceChannel_indicator",
        "vangerchik_indicator": "VanGerchik_indicator",
        "zigzagchannel_indicator": "ZigZagChannel_indicator",
        "stochasticmomentumindex": "StochasticMomentumIndex",
        "adaptivelookback": "AdaptiveLookBack",
        "chaikinosc": "ChaikinOsc",
        "easeofmovement": "EaseOfMovement",
        "easeofmovement_watcher": "EaseOfMovement_Watcher",
        "efficiencyratio": "EfficiencyRatio",
        "keltnerchannel": "KeltnerChannel",
        "lastdaymiddle": "LastDayMiddle",
        "linearregressionchannel": "LinearRegressionChannel",
        "linearregressionline": "LinearRegressionLine",
        "macdline": "MacdLine",
        "offsetsma": "OffsetSma",
        "offsetema": "OffsetEma",
        "offsetssma": "OffsetSsma",
        "offsetvwma": "OffsetVwma",
        "openinterest": "OpenInterest",
        "pivotfloor": "PivotFloor",
        "pricechannel": "PriceChannel",
        "pricechanneladaptive": "PriceChannelAdaptive",
        "pricechanneloffset": "PriceChannelOffset",
        "smachannel": "SmaChannel",
        "smarestricted": "SmaRestricted",
        "volatilityaverage": "VolatilityAverage",
        "volatilityaveragechannel": "VolatilityAverageChannel",
        "volatilityaveragetwice": "VolatilityAverageTwice",
        "volatilitybase": "VolatilityBase",
        "volatilitycandles": "VolatilityCandles",
        "volatilitystagesaw": "VolatilityStagesAW",
        "deltabycandles": "DeltaByCandles",
        "minmaxpriceforecaster": "MinMaxPriceForecaster",
        "minmaxpriceforecasterbootstrap": "MinMaxPriceForecasterBootstrap",
        "williamsrange": "WilliamsRange",
        "accumulationdistribution": "AccumulationDistribution",
        "ivashovrange": "IvashovRange",
        "kalmanfilter": "KalmanFilter",
        "parabolicsar": "ParabolicSAR",
    }
    if key in special:
        return special[key]
    return "".join(p.capitalize() if p else "" for p in key.replace("__", "_").split("_")) or key


def _build_catalog() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for iid, title, pane in _INCLUDE_TITLES:
        fn = INCLUDE_CALC.get(iid)
        catalog_id = f"include:{iid}"
        items.append(
            {
                "id": catalog_id,
                "short_id": iid,
                "title": title,
                "tab": "Include",
                "group": "Include",
                "pane": pane,
                "default": False,
                "available": iid in INCLUDE_CALC or iid in OSE_FULL_CALC,
                "params": _schema_from_fn(fn),
                # Краткая подпись сбоку в окне выбора (как short в platform)
                "summary": summary_for(catalog_id, iid, title, "Include"),
            }
        )
    for key in sorted(SCRIPT_CALC.keys()):
        title = _script_title(key)
        pane = (
            "sub"
            if key
            in {
                "rsi",
                "macd",
                "atr",
                "cci",
                "cmo",
                "ao",
                "ac",
                "mfi",
                "obv",
                "roc",
                "momentum",
                "williamsrange",
                "trix",
                "rvi",
                "vhfilter",
                "volume",
                "volumeoscilator",
                "osma",
                "chaikinosc",
                "demarker_dem",
                "dpo_detrended_price_oscillator",
                "easeofmovement",
                "mass_index_mi",
                "qstick",
                "ravi",
                "cog_centreofgravity_oscr",
                "stochastic",
                "stochasticmomentumindex",
                "forceindex",
                "stddev",
                "ultimateoscilator",
                "volatilityaverage",
                "deltabycandles",
                "openinterest",
                "aroon",
            }
            else "main"
        )
        fn = SCRIPT_CALC.get(key)
        catalog_id = f"script:{key}"
        items.append(
            {
                "id": catalog_id,
                "short_id": key,
                "title": title,
                "tab": "Script",
                "group": "Script",
                "pane": pane,
                "default": False,
                "available": True,
                "params": _schema_from_fn(fn),
                "summary": summary_for(catalog_id, key, title, "Script"),
            }
        )
    for iid, title, pane in _TV_TITLES:
        catalog_id = f"tv:{iid}"
        if iid == SMC_FLOW_ID:
            tab, group, params, settings_ui = "TV SMC", "TV SMC", list(SMC_FLOW_PARAMS), "tradingview"
        else:
            tab, group, params, settings_ui = "TV", "TV", list(_DGT_PARAMS), "osengine"
        items.append(
            {
                "id": catalog_id,
                "short_id": iid,
                "title": title,
                "tab": tab,
                "group": group,
                "pane": pane,
                "default": False,
                "available": iid in TV_CALC,
                "settings_ui": settings_ui,
                "params": params,
                "summary": summary_for(catalog_id, iid, title, tab),
            }
        )
    return items


# _CALC заполняется ниже — нужен для _resolve_fn fallback; сначала пустой
_CALC: dict[str, CalcFn] = {}

INDICATOR_CATALOG: list[dict[str, Any]] = _build_catalog()

_CALC.update(OSE_FULL_CALC)
_CALC.update(TV_CALC)
for k, fn in TV_CALC.items():
    _CALC[f"tv:{k}"] = fn


def compute_indicators(
    candles: list[Candle],
    ids: list[str] | None = None,
    params: dict[str, dict[str, Any]] | None = None,
    interval: str | None = None,
) -> dict[str, Any]:
    """Считает выбранные индикаторы. params: {catalog_id: {length: 14, ...}}."""
    params = params or {}
    want = ids or []
    if len(want) == 1 and want[0] == "all":
        want = [m["id"] for m in INDICATOR_CATALOG if m.get("available")]

    t0 = time.perf_counter()
    items: list[dict[str, Any]] = []
    for iid in want:
        fn = _CALC.get(iid)
        if not fn and ":" in iid:
            fn = _CALC.get(iid.split(":", 1)[1])
        if not fn:
            items.append({"id": iid, "error": "unknown indicator", "pane": "main", "lines": {}})
            continue
        kw = dict(params.get(iid) or params.get(iid.split(":")[-1]) or {})
        if interval is not None:
            kw["__interval"] = str(interval)
        # привести типы по схеме каталога
        meta = next((m for m in INDICATOR_CATALOG if m["id"] == iid), None)
        if meta and meta.get("params"):
            typed: dict[str, Any] = {}
            by_name = {p["name"]: p for p in meta["params"]}
            for k, v in kw.items():
                if k.startswith("__"):
                    typed[k] = v
                    continue
                spec = by_name.get(k)
                if not spec:
                    continue
                try:
                    if spec["type"] == "int":
                        typed[k] = int(v)
                    elif spec["type"] == "float":
                        typed[k] = float(v)
                    elif spec["type"] == "bool":
                        typed[k] = bool(v) if not isinstance(v, str) else v.lower() in ("1", "true", "yes")
                    else:
                        typed[k] = str(v)
                except (TypeError, ValueError):
                    continue
            kw = typed
        # не слать лишние kwargs в узкие calc_* (кроме **params у smc_flow)
        try:
            sig = inspect.signature(fn)
            if not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                allowed = {
                    n
                    for n, p in sig.parameters.items()
                    if n != "candles" and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
                }
                kw = {k: v for k, v in kw.items() if k in allowed}
        except (TypeError, ValueError):
            pass
        try:
            result = fn(candles, **kw)
            result["id"] = iid
            items.append(result)
        except TypeError:
            try:
                result = fn(candles)
                result["id"] = iid
                items.append(result)
            except Exception as exc:  # noqa: BLE001
                items.append({"id": iid, "error": str(exc), "pane": "main", "lines": {}})
        except Exception as exc:  # noqa: BLE001
            items.append({"id": iid, "error": str(exc), "pane": "main", "lines": {}})
    calc_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "items": items,
        "calc_ms": calc_ms,
        "count": len(items),
        "ids": [it.get("id") for it in items],
    }
