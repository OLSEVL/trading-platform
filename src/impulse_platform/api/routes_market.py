"""Marketdata endpoints для UI: свечи, тикеры и индикаторы."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from impulse_platform.domain import Candle
from impulse_platform.indicators import INDICATOR_CATALOG, compute_indicators

router = APIRouter(tags=["market"])


@router.get("/market/tickers")
def tickers(request: Request, top: int = 50) -> list[dict]:
    """
    Linear USDT tickers для UI.
    top>0 — обрезать список; top<=0 — все пары (нужно сайдбару бота с all_linear ~800).
    """
    try:
        rows = request.app.state.bybit.fetch_linear_tickers()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, str(exc)) from exc
    if int(top) <= 0:
        return rows
    return rows[: max(1, min(2000, int(top)))]


@router.get("/market/candles/{symbol}")
def candles(
    symbol: str,
    request: Request,
    interval: str = "1",
    limit: int = 300,
    refresh: bool = True,
) -> list[dict]:
    """
    Свечи для графика. refresh=true — догрузить с Bybit в store;
    иначе отдать кэш (если есть).
    """
    store = request.app.state.candles
    symbol = symbol.upper()
    cached = store.get_series(symbol, interval, limit=limit)
    if refresh or len(cached) < 10:
        try:
            series = request.app.state.bybit.fetch_klines(symbol, interval=interval, limit=limit)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, str(exc)) from exc
        store.set_series(symbol, interval, series)
        cached = store.get_series(symbol, interval, limit=limit)
    return [c.model_dump() if isinstance(c, Candle) else c for c in cached]


@router.get("/market/indicators/catalog")
def indicators_catalog() -> dict[str, Any]:
    """Список доступных индикаторов (OsEngine + TradingView SMC Flow)."""
    return {"items": INDICATOR_CATALOG}


@router.get("/market/indicators/{symbol}")
def indicators(
    symbol: str,
    request: Request,
    interval: str = "5",
    limit: int = 300,
    ids: str = "",
    refresh: bool = False,
    params: str = "",
) -> dict[str, Any]:
    """
    Рассчитать индикаторы по свечам символа.

    ids — через запятую (include:rsi,script:sma,tv:smc_flow,...) или 'all'.
    params — JSON: {"include:bollinger":{"length":20,"mult":2.0}, ...}
    """
    import json

    symbol = symbol.upper()
    store = request.app.state.candles
    cached = store.get_series(symbol, interval, limit=limit)
    if refresh or len(cached) < 10:
        try:
            series = request.app.state.bybit.fetch_klines(symbol, interval=interval, limit=limit)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, str(exc)) from exc
        store.set_series(symbol, interval, series)
        cached = store.get_series(symbol, interval, limit=limit)

    rows = [c.model_dump() if isinstance(c, Candle) else c for c in cached]
    id_list = [x.strip() for x in ids.split(",") if x.strip()] if ids else []
    params_map: dict[str, dict[str, Any]] = {}
    if params:
        try:
            raw = json.loads(params)
            if isinstance(raw, dict):
                params_map = {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
        except json.JSONDecodeError as exc:
            raise HTTPException(400, f"params must be JSON object: {exc}") from exc
    # interval нужен SMC Flow Visibility (vis_1 / vis_5 / …)
    result = compute_indicators(rows, ids=id_list, params=params_map, interval=interval)
    result["symbol"] = symbol
    result["interval"] = interval
    result["bars"] = len(rows)
    result["catalog"] = INDICATOR_CATALOG
    return result
