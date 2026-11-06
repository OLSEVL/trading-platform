"""Marketdata endpoints для UI: свечи и тикеры."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from impulse_platform.domain import Candle

router = APIRouter(tags=["market"])


@router.get("/market/tickers")
def tickers(request: Request, top: int = 50) -> list[dict]:
    try:
        rows = request.app.state.bybit.fetch_linear_tickers()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, str(exc)) from exc
    return rows[: max(1, min(200, top))]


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
