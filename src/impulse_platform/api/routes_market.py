"""Marketdata endpoints для UI: свечи, тикеры и индикаторы."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from impulse_platform.domain import Candle
from impulse_platform.indicators import INDICATOR_CATALOG, compute_indicators
from impulse_platform.marketdata.chart_cache import bar_seconds, candle_row, is_contiguous

log = logging.getLogger(__name__)
router = APIRouter(tags=["market"])


def _tickers_from_state(request_or_ws: Request | WebSocket, top: int = 0) -> list[dict]:
    """Снимок из TickerCache (RAM); fallback — bybit.fetch_linear_tickers (тоже кэш)."""
    cache = getattr(request_or_ws.app.state, "ticker_cache", None)
    if cache is not None:
        rows = cache.get_all() if int(top) <= 0 else cache.get_top(int(top))
        if rows:
            return rows
    rows = request_or_ws.app.state.bybit.fetch_linear_tickers()
    if int(top) <= 0:
        return rows
    return rows[: max(1, min(2000, int(top)))]


@router.get("/market/tickers")
def tickers(request: Request, top: int = 50) -> list[dict]:
    """
    Linear USDT tickers для UI — из серверного кэша (не прямой Bybit на каждый запрос).
    top>0 — обрезать список; top<=0 — все пары (нужно сайдбару бота с all_linear ~800).
    """
    try:
        return _tickers_from_state(request, top)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, str(exc)) from exc


@router.websocket("/market/tickers-live")
async def tickers_live(ws: WebSocket) -> None:
    """Пуш снимка тикеров из RAM (~1/s при смене generation). Браузер не поллит REST."""
    await ws.accept()
    cache = getattr(ws.app.state, "ticker_cache", None)
    last_gen = -1
    try:
        while True:
            if cache is None:
                await ws.send_json({"op": "error", "message": "ticker_cache unavailable"})
                await asyncio.sleep(2.0)
                continue
            gen, updated_at, rows = cache.snapshot()
            if gen != last_gen:
                await ws.send_json(
                    {
                        "op": "tickers",
                        "generation": gen,
                        "updated_at": updated_at,
                        "tickers": rows,
                    }
                )
                last_gen = gen
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        log.debug("tickers-live: client disconnected")
    except Exception:  # noqa: BLE001
        log.exception("tickers-live: connection error")
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass


@router.get("/market/price-format/{symbol}")
def price_format(symbol: str, request: Request) -> dict[str, Any]:
    """TickSize/priceScale пары с Bybit — для шкалы цены LWC как на бирже."""
    try:
        return request.app.state.bybit.price_format(symbol)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, str(exc)) from exc


@router.get("/market/orderbook/{symbol}")
def orderbook(symbol: str, request: Request, limit: int = 50) -> dict[str, Any]:
    """Снимок стакана linear USDT (REST). Live-дельты — WS orderbook.50.{symbol} в браузере."""
    try:
        return request.app.state.bybit.fetch_orderbook(symbol, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, str(exc)) from exc


@router.get("/market/candles/{symbol}")
def candles(
    symbol: str,
    request: Request,
    interval: str = "1",
    limit: int = 140,
    refresh: bool = True,
    before: int = 0,
) -> list[dict]:
    """Хвост графика: RAM/диск limit баров, без полного M1-файла и без лока сканера.

    refresh=true — догон Bybit только этого окна, если локально меньше want.
    Короткий хвост (до 500 баров) держим в RAM на сотни пар: клик не читает feather заново.
    """
    symbol = symbol.upper()
    before_i = int(before or 0)
    want = max(1, int(limit) if int(limit) > 0 else 140)
    # Старший ТФ не хранится. Берём M1 (тот же быстрый путь) и складываем бакеты.
    # Клик по 1m сюда не заходит и по-прежнему читает хвост из памяти.
    if str(interval) != "1":
        step_tf = bar_seconds(interval)
        ratio = max(1, step_tf // 60)
        archive = getattr(request.app.state, "archive", None)
        cap = int(getattr(archive, "maxlen", 0) or 43200)
        m1_limit = min(cap, want * ratio + ratio)
        m1_rows = candles(
            symbol,
            request,
            interval="1",
            limit=m1_limit,
            refresh=refresh,
            before=before_i,
        )
        from impulse_platform.marketdata.m1_book import aggregate_rows

        agg = aggregate_rows(m1_rows, step_tf)
        if before_i > 0:
            agg = [r for r in agg if int(r["time"]) < before_i]
        return agg[-want:]
    cache = getattr(request.app.state, "chart_cache", None)
    store = getattr(request.app.state, "candles", None)
    step = bar_seconds(interval)

    def _store_last() -> int | None:
        if store is None:
            return None
        try:
            last = store.last_time(symbol, interval)
        except Exception:  # noqa: BLE001
            return None
        return int(last) if last is not None else None

    def _cache_tail(rows: list[dict]) -> list[dict] | None:
        """Хвост из снимка, только если он сплошной и не старее CandleStore."""
        if not rows or len(rows) < want or not is_contiguous(rows, step):
            return None
        tail = rows[-want:]
        store_last = _store_last()
        if store_last is not None and store_last > int(tail[-1]["time"]):
            return None
        return tail

    # Попадание в RAM — до импортов и чтения файла. Смена пары не ждёт диск и Bybit.
    # Дырявый или отставший от store снимок не отдаём: клик возьмёт живой ряд.
    if cache is not None and not refresh:
        hit = cache.get(symbol, interval)
        if hit and before_i <= 0:
            tail = _cache_tail(hit)
            if tail is not None:
                return tail
        if hit and before_i > 0:
            older = [r for r in hit if int(r["time"]) < before_i]
            tail = _cache_tail(older)
            if tail is not None:
                return tail
        # Store уже держит сплошной хвост — без feather и без Bybit.
        if store is not None and before_i <= 0:
            try:
                local_rows = [candle_row(c) for c in store.get_series(symbol, interval, limit=want)]
            except Exception:  # noqa: BLE001
                local_rows = []
            if len(local_rows) >= want and is_contiguous(local_rows[-want:], step):
                tail = local_rows[-want:]
                cache.put(symbol, interval, tail)
                return tail

    import time as time_mod

    from impulse_platform.backtest.data import fetch_klines_range, tf_seconds
    from impulse_platform.marketdata.archive import merge_candles

    archive = request.app.state.archive
    cap = int(getattr(archive, "maxlen", 0) or 43200)
    want = min(cap, want)

    def _slice_rows(rows: list[dict]) -> list[dict]:
        out = rows
        if before_i > 0:
            out = [r for r in out if int(r["time"]) < before_i]
        return out[-want:]

    def _put_cache(rows: list[dict]) -> None:
        if cache is None or not rows:
            return
        prev = cache.get(symbol, interval) or []
        merged = {int(r["time"]): r for r in prev}
        for r in rows:
            merged[int(r["time"])] = r
        stored = [merged[t] for t in sorted(merged)][-500:]
        # Слияние со старым снимком не должно вернуть дырку в память клика.
        if is_contiguous(stored, step):
            cache.put(symbol, interval, stored)
        else:
            cache.invalidate(symbol, interval)

    bar = tf_seconds(interval)
    now_ts = int(time_mod.time())

    def _tail_stale_or_gappy(rows: list[dict]) -> bool:
        """True → нужен REST: хвост старше 1.5 бара или дыры >1 интервала.

        Раньше refresh срабатывал только при len < want: при WS reconnect
        график показывал разрывы vs Bybit, хотя «баров хватает».
        """
        if len(rows) < want:
            return True
        try:
            last_t = int(rows[-1]["time"])
        except (KeyError, TypeError, ValueError, IndexError):
            return True
        # Хвост старше ~1 бара + 20с → REST (раньше *2 давал минуту отставания vs Bybit).
        if now_ts - last_t > bar + 20:
            return True
        prev = int(rows[0]["time"])
        for r in rows[1:]:
            t = int(r["time"])
            # Любая дыра >1 интервала (WS reconnect) — догон REST.
            if t - prev > bar:
                return True
            prev = t
        return False

    hit = cache.get(symbol, interval) if cache is not None else None
    if hit and not refresh:
        sliced = _slice_rows(hit)
        # Короткий или дырявый снимок не подменяет чтение store/файла.
        tail = _cache_tail(sliced)
        if tail is not None:
            return tail
    if hit and refresh:
        sliced = _slice_rows(hit)
        tail = _cache_tail(sliced)
        if tail is not None and not _tail_stale_or_gappy(tail):
            return tail

    # RAM store (окно сканера) + хвост feather — без _key_lock / без полного persist.
    local: list = []
    if store is not None:
        try:
            local = list(store.get_series(symbol, interval, limit=want * 2) or [])
        except Exception:  # noqa: BLE001
            local = []
    if archive is not None:
        try:
            disk = archive.load(symbol, interval, limit=want, before=before_i) or []
            if disk:
                local = merge_candles(local, disk, max(want * 2, len(local) + len(disk)))
        except Exception:  # noqa: BLE001
            pass

    def _tail() -> list:
        rows = local
        if before_i > 0:
            rows = [c for c in rows if int(c.time) < before_i]
        return rows[-want:]

    out = _tail()
    out_rows = [candle_row(c) for c in out]
    need_rest = refresh and _tail_stale_or_gappy(out_rows)
    if need_rest:
        to_ts = (before_i - 1) if before_i > 0 else now_ts
        from_ts = to_ts - want * bar
        bybit = request.app.state.bybit
        try:
            rest = fetch_klines_range(
                bybit, symbol, interval, from_ts=from_ts, to_ts=to_ts, max_bars=want
            )
        except Exception as exc:  # noqa: BLE001
            if not out:
                raise HTTPException(502, str(exc)) from exc
            rest = []
        if rest:
            local = merge_candles(local, rest, max(want * 2, len(local) + len(rest)))
            if store is not None:
                try:
                    store.merge_series(symbol, interval, rest)
                except Exception:  # noqa: BLE001
                    pass
            if archive is not None:
                try:
                    archive.mark_dirty(symbol, interval)
                except Exception:  # noqa: BLE001
                    pass
            out = _tail()

    rows = [candle_row(c) for c in out]
    # В снимок кладём только сплошной ряд. Дырка не должна переживать следующий клик.
    if is_contiguous(rows, step):
        _put_cache(rows)
    elif cache is not None:
        cache.invalidate(symbol, interval)
        # Дыру закрывает фон. Этот ответ её не ждёт и на график не рисуется.
        healer = getattr(request.app.state, "m1_heal", None)
        if healer is not None:
            try:
                healer.schedule([symbol])
            except Exception:  # noqa: BLE001
                pass
    return rows


@router.post("/market/candles/{symbol}/upsert")
def upsert_candle(symbol: str, request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """
    Live-бар с UI WebSocket → CandleStore.
    Нужен, чтобы /market/indicators считал по той же формирующейся свече, что на графике.
    """
    symbol = symbol.upper()
    interval = str(payload.get("interval") or "1")
    try:
        candle = Candle(
            time=int(payload["time"]),
            open=float(payload["open"]),
            high=float(payload["high"]),
            low=float(payload["low"]),
            close=float(payload["close"]),
            volume=float(payload.get("volume") or 0),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(400, f"invalid candle: {exc}") from exc
    request.app.state.candles.upsert(symbol, interval, candle)
    cache = getattr(request.app.state, "chart_cache", None)
    if cache is not None:
        cache.note_bar(symbol, interval, candle_row(candle), bar_seconds(interval))
    return {"ok": True, "symbol": symbol, "interval": interval, "time": candle.time}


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
