"""Include-индикаторы OsEngine: по одному модулю на индикатор."""
from __future__ import annotations

from typing import Any, Callable

CalcFn = Callable[..., dict[str, Any]]

INCLUDE_CALC: dict[str, CalcFn] = {}

from impulse_platform.indicators.include import adaptive_look_back as _adaptive_look_back
INCLUDE_CALC["adaptive_look_back"] = _adaptive_look_back.calc
from impulse_platform.indicators.include import adx as _adx
INCLUDE_CALC["adx"] = _adx.calc
from impulse_platform.indicators.include import atr as _atr
INCLUDE_CALC["atr"] = _atr.calc
from impulse_platform.indicators.include import atrchannel as _atrchannel
INCLUDE_CALC["atrchannel"] = _atrchannel.calc
from impulse_platform.indicators.include import alligator as _alligator
INCLUDE_CALC["alligator"] = _alligator.calc
from impulse_platform.indicators.include import ao as _ao
INCLUDE_CALC["ao"] = _ao.calc
from impulse_platform.indicators.include import ac as _ac
INCLUDE_CALC["ac"] = _ac.calc
from impulse_platform.indicators.include import accumulationdistribution as _accumulationdistribution
INCLUDE_CALC["accumulationdistribution"] = _accumulationdistribution.calc
from impulse_platform.indicators.include import bollinger as _bollinger
INCLUDE_CALC["bollinger"] = _bollinger.calc
from impulse_platform.indicators.include import bfmfi as _bfmfi
INCLUDE_CALC["bfmfi"] = _bfmfi.calc
from impulse_platform.indicators.include import bullspower as _bullspower
INCLUDE_CALC["bullspower"] = _bullspower.calc
from impulse_platform.indicators.include import bearspower as _bearspower
INCLUDE_CALC["bearspower"] = _bearspower.calc
from impulse_platform.indicators.include import cmo as _cmo
INCLUDE_CALC["cmo"] = _cmo.calc
from impulse_platform.indicators.include import cci as _cci
INCLUDE_CALC["cci"] = _cci.calc
from impulse_platform.indicators.include import dtd as _dtd
INCLUDE_CALC["dtd"] = _dtd.calc
from impulse_platform.indicators.include import donchianchannel as _donchianchannel
INCLUDE_CALC["donchianchannel"] = _donchianchannel.calc
from impulse_platform.indicators.include import envelops as _envelops
INCLUDE_CALC["envelops"] = _envelops.calc
from impulse_platform.indicators.include import efficiency_ratio as _efficiency_ratio
INCLUDE_CALC["efficiency_ratio"] = _efficiency_ratio.calc
from impulse_platform.indicators.include import fractal as _fractal
INCLUDE_CALC["fractal"] = _fractal.calc
from impulse_platform.indicators.include import force_index as _force_index
INCLUDE_CALC["force_index"] = _force_index.calc
from impulse_platform.indicators.include import onbalancevolume as _onbalancevolume
INCLUDE_CALC["onbalancevolume"] = _onbalancevolume.calc
from impulse_platform.indicators.include import ichimoku as _ichimoku
INCLUDE_CALC["ichimoku"] = _ichimoku.calc
from impulse_platform.indicators.include import ivashovrange as _ivashovrange
INCLUDE_CALC["ivashovrange"] = _ivashovrange.calc
from impulse_platform.indicators.include import kalmanfilter as _kalmanfilter
INCLUDE_CALC["kalmanfilter"] = _kalmanfilter.calc
from impulse_platform.indicators.include import linearregressioncurve as _linearregressioncurve
INCLUDE_CALC["linearregressioncurve"] = _linearregressioncurve.calc
from impulse_platform.indicators.include import moving_average as _moving_average
INCLUDE_CALC["moving_average"] = _moving_average.calc
from impulse_platform.indicators.include import macd_histogram as _macd_histogram
INCLUDE_CALC["macd_histogram"] = _macd_histogram.calc
from impulse_platform.indicators.include import macd_line as _macd_line
INCLUDE_CALC["macd_line"] = _macd_line.calc
from impulse_platform.indicators.include import momentum as _momentum
INCLUDE_CALC["momentum"] = _momentum.calc
from impulse_platform.indicators.include import moneyflowindex as _moneyflowindex
INCLUDE_CALC["moneyflowindex"] = _moneyflowindex.calc
from impulse_platform.indicators.include import parabolic_sar as _parabolic_sar
INCLUDE_CALC["parabolic_sar"] = _parabolic_sar.calc
from impulse_platform.indicators.include import price_channel as _price_channel
INCLUDE_CALC["price_channel"] = _price_channel.calc
from impulse_platform.indicators.include import price_oscillator as _price_oscillator
INCLUDE_CALC["price_oscillator"] = _price_oscillator.calc
from impulse_platform.indicators.include import pivot as _pivot
INCLUDE_CALC["pivot"] = _pivot.calc
from impulse_platform.indicators.include import pivot_points as _pivot_points
INCLUDE_CALC["pivot_points"] = _pivot_points.calc
from impulse_platform.indicators.include import rsi as _rsi
INCLUDE_CALC["rsi"] = _rsi.calc
from impulse_platform.indicators.include import roc as _roc
INCLUDE_CALC["roc"] = _roc.calc
from impulse_platform.indicators.include import rvi as _rvi
INCLUDE_CALC["rvi"] = _rvi.calc
from impulse_platform.indicators.include import simplevwap as _simplevwap
INCLUDE_CALC["simplevwap"] = _simplevwap.calc
from impulse_platform.indicators.include import standard_deviation as _standard_deviation
INCLUDE_CALC["standard_deviation"] = _standard_deviation.calc
from impulse_platform.indicators.include import stochastic_oscillator as _stochastic_oscillator
INCLUDE_CALC["stochastic_oscillator"] = _stochastic_oscillator.calc
from impulse_platform.indicators.include import stochastic_rsi as _stochastic_rsi
INCLUDE_CALC["stochastic_rsi"] = _stochastic_rsi.calc
from impulse_platform.indicators.include import tickvolume as _tickvolume
INCLUDE_CALC["tickvolume"] = _tickvolume.calc
from impulse_platform.indicators.include import trix as _trix
INCLUDE_CALC["trix"] = _trix.calc
from impulse_platform.indicators.include import tradethread as _tradethread
INCLUDE_CALC["tradethread"] = _tradethread.calc
from impulse_platform.indicators.include import ultimateoscillator as _ultimateoscillator
INCLUDE_CALC["ultimateoscillator"] = _ultimateoscillator.calc
from impulse_platform.indicators.include import verticalhorizontalfilter as _verticalhorizontalfilter
INCLUDE_CALC["verticalhorizontalfilter"] = _verticalhorizontalfilter.calc
from impulse_platform.indicators.include import volume_oscillator as _volume_oscillator
INCLUDE_CALC["volume_oscillator"] = _volume_oscillator.calc
from impulse_platform.indicators.include import volume as _volume
INCLUDE_CALC["volume"] = _volume.calc
from impulse_platform.indicators.include import vwap as _vwap
INCLUDE_CALC["vwap"] = _vwap.calc
from impulse_platform.indicators.include import williams_range as _williams_range
INCLUDE_CALC["williams_range"] = _williams_range.calc

__all__ = ["INCLUDE_CALC"]
