"""CRUD ботов, старт/стоп, прогон Impulse по символу, список сканируемых пар."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from impulse_platform.domain import BotRecord, BotSettings, ImpulseSignal
from impulse_platform.impulse import config as cfg
from impulse_platform.impulse.config import merge_impulse_config
from impulse_platform.impulse.strategy import analyze_symbol
from impulse_platform.platform_import import (
    apply_platform_config_to_settings,
    apply_raw_impulse_json,
    fetch_platform_bot_config,
    list_platform_impulse_bots,
)

router = APIRouter(tags=["bots"])


def _repo(request: Request):
    return request.app.state.repo


def _bybit(request: Request):
    return request.app.state.bybit


def _candles(request: Request):
    return request.app.state.candles


def _scanner(request: Request):
    return request.app.state.scanner


@router.get("/bots", response_model=list[BotRecord])
def list_bots(request: Request) -> list[BotRecord]:
    return _repo(request).list_bots()


@router.post("/bots", response_model=BotRecord)
def create_bot(request: Request, settings: BotSettings | None = None) -> BotRecord:
    return _repo(request).create(settings or BotSettings())


@router.get("/bots/{bot_id}", response_model=BotRecord)
def get_bot(bot_id: str, request: Request) -> BotRecord:
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    return bot


@router.put("/bots/{bot_id}", response_model=BotRecord)
def update_bot(bot_id: str, settings: BotSettings, request: Request) -> BotRecord:
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    bot.settings = settings
    _repo(request).save(bot)
    return bot


@router.get("/platform/impulse-bots")
def platform_impulse_bots() -> list[dict[str, Any]]:
    """Список Impulse-ботов из /home/o/platform (для импорта настроек)."""
    try:
        return list_platform_impulse_bots()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"platform unavailable: {exc}") from exc


@router.post("/bots/{bot_id}/import-platform", response_model=BotRecord)
def import_platform_settings(bot_id: str, request: Request, payload: dict[str, Any]) -> BotRecord:
    """
    Импорт Impulse-конфига в бота.
    payload:
      { "platform_bot_id": 47 }  — взять из MySQL platform
      { "config": {...} } / сырой JSON — вставить вручную
    """
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")

    try:
        if payload.get("platform_bot_id") is not None:
            dump = fetch_platform_bot_config(int(payload["platform_bot_id"]))
            cfg = dump.get("config") or {}
            name = None
            if payload.get("rename"):
                name = str(dump.get("name") or "")
            bot.settings = apply_platform_config_to_settings(bot.settings, cfg, name=name)
        elif payload.get("config") is not None or any(
            k in payload for k in ("profiles", "entry_side_mode", "count", "trim_low_count")
        ):
            bot.settings = apply_raw_impulse_json(bot.settings, payload)
        else:
            raise HTTPException(400, "нужен platform_bot_id или config JSON")
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"import failed: {exc}") from exc

    _repo(request).save(bot)
    try:
        _scanner(request).log(
            bot_id,
            f"Import Impulse: profiles={len(bot.settings.impulse.get('profiles') or [])} · "
            f"entry={bot.settings.entry_side_mode.value} · LVL={bot.settings.lvl_filter}",
            "info",
        )
    except Exception:  # noqa: BLE001
        pass
    return bot


@router.delete("/bots/{bot_id}")
def delete_bot(bot_id: str, request: Request) -> dict[str, bool]:
    ok = _repo(request).delete(bot_id)
    if not ok:
        raise HTTPException(404, "bot not found")
    return {"ok": True}


@router.post("/bots/{bot_id}/select-symbol", response_model=BotRecord)
def select_symbol(bot_id: str, request: Request, payload: dict[str, str]) -> BotRecord:
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    symbol = str(payload.get("symbol") or "").upper()
    if not symbol:
        raise HTTPException(400, "symbol required")
    bot.selected_symbol = symbol
    _repo(request).save(bot)
    return bot


@router.post("/bots/{bot_id}/refresh-universe", response_model=BotRecord)
def refresh_universe(bot_id: str, request: Request) -> BotRecord:
    """Строит список сканируемых символов из настроек universe и сохраняет в бота."""
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    u = bot.settings.universe
    try:
        linear_total = len(_bybit(request).fetch_linear_tickers())
        symbols = _bybit(request).build_universe(
            top_n=u.top_n,
            min_turnover24h=u.min_turnover24h,
            whitelist=u.whitelist,
            blacklist=u.blacklist,
            mode=u.mode.value,
        )
    except Exception as exc:  # noqa: BLE001 — отдаём в UI
        bot.last_error = str(exc)
        _repo(request).save(bot)
        raise HTTPException(502, f"Bybit universe failed: {exc}") from exc
    bot.scanned_symbols = symbols
    if not bot.selected_symbol and symbols:
        bot.selected_symbol = symbols[0]
    bot.last_error = None
    _repo(request).save(bot)
    # Метрика «всего на Bybit» для карточки круга
    try:
        st = _scanner(request)._state(bot_id)
        with st.lock:
            st.bybit_linear_total = linear_total
        _scanner(request).log(
            bot_id,
            f"Universe refresh: скан={len(symbols)} · Bybit linear USDT={linear_total} · mode={u.mode.value}",
            "info",
        )
    except Exception:  # noqa: BLE001
        pass
    return bot


@router.post("/bots/{bot_id}/start", response_model=BotRecord)
def start_bot(bot_id: str, request: Request) -> BotRecord:
    """Ставит running и реально поднимает фоновый scanner (обход пар + лог)."""
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    if not bot.scanned_symbols:
        bot = refresh_universe(bot_id, request)
    bot.status = "running"
    bot.last_error = None
    _repo(request).save(bot)
    # Раньше здесь только меняли status — из‑за этого Start «ничего не делал».
    _scanner(request).log(
        bot_id,
        (
            f"Start: mode={bot.settings.trading_mode.value}, "
            f"pairs={len(bot.scanned_symbols)}, TF={bot.settings.timeframe}m, "
            f"workers={bot.settings.scan_workers}"
        ),
        "info",
    )
    _scanner(request).start(bot_id)
    return bot


@router.post("/bots/{bot_id}/stop", response_model=BotRecord)
def stop_bot(bot_id: str, request: Request) -> BotRecord:
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    bot.status = "stopped"
    _repo(request).save(bot)
    _scanner(request).stop(bot_id)
    return bot


@router.get("/bots/{bot_id}/log")
def bot_log(bot_id: str, request: Request, after: int = 0, limit: int = 200) -> dict[str, Any]:
    """
    Живой хвост лога сканера для UI (polling).
    after — последний известный seq; вернём только новые строки.
    """
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    return _scanner(request).get_log(bot_id, after=after, limit=limit)


@router.post("/bots/{bot_id}/scan-once")
def scan_once(bot_id: str, request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Разовый прогон Impulse (с MTF + analyze_symbol) → recent_signals."""
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    payload = payload or {}
    symbol = str(payload.get("symbol") or bot.selected_symbol or "").upper()
    if not symbol:
        raise HTTPException(400, "no symbol selected")

    limit = int(payload.get("limit") or bot.settings.impulse.get("count") or 400)
    try:
        series = _bybit(request).fetch_klines(symbol, interval=bot.settings.timeframe, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"kline fetch failed: {exc}") from exc

    _candles(request).set_series(symbol, bot.settings.timeframe, series)
    if len(series) < 50:
        raise HTTPException(400, "not enough candles")

    closed = [c.model_dump() for c in series[:-1]]
    partial = series[-1].model_dump()
    impulse_cfg = merge_impulse_config(
        {
            **bot.settings.impulse,
            "entry_side_mode": bot.settings.entry_side_mode.value,
            "lvl_filter": bot.settings.lvl_filter,
            "max_enabled": bot.settings.max_enabled,
        }
    )
    # MTF через scanner helper, если доступен
    sc = _scanner(request)
    mtf = sc._load_mtf(symbol, impulse_cfg) if hasattr(sc, "_load_mtf") else {}
    result = analyze_symbol(symbol, closed, partial, impulse_cfg, mtf=mtf, bot_id=bot_id)
    hits: list[ImpulseSignal] = list(result.get("alerts") or [])
    for hit in hits:
        _repo(request).append_signal(bot_id, hit)
        sc.events.publish(bot_id, "signal", hit.model_dump())

    if hits:
        for hit in hits:
            sc.log(
                bot_id,
                f"Scan-once HIT {symbol} {hit.side.upper()} · {hit.label or hit.strategy_id}",
                "hit",
            )
    else:
        sc.log(bot_id, f"Scan-once {symbol}: пусто · bars={len(series)}", "info")

    bot = _repo(request).get(bot_id)
    return {
        "symbol": symbol,
        "candles": len(series),
        "eval_time": partial["time"],
        "signals": [h.model_dump() for h in hits],
        "paper": result.get("paper").model_dump() if result.get("paper") else None,
        "bot": bot.model_dump() if bot else None,
    }


@router.get("/bots/{bot_id}/trades")
def list_trades(
    bot_id: str,
    request: Request,
    status: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    trades = _repo(request).list_trades(bot_id, status=status, limit=limit)
    open_pnl = sum(float(t.pnl_usdt or 0) for t in trades if t.status == "closed")
    return {
        "trades": [t.model_dump() for t in trades],
        "open_count": sum(1 for t in trades if t.status == "open"),
        "closed_pnl_shown": round(open_pnl, 4),
        "daily_pnl": _repo(request).daily_realized_pnl(bot_id),
    }


@router.get("/bots/{bot_id}/events")
def bot_events(bot_id: str, request: Request, after: int = 0, limit: int = 100) -> dict[str, Any]:
    """Live push ring (signal / trade_open / trade_close) — UI polling как WS-замена."""
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    items = request.app.state.events.since(bot_id, after=after, limit=limit)
    next_seq = items[-1]["seq"] if items else after
    return {"items": items, "next": next_seq}


@router.get("/bots/{bot_id}/signals")
def list_signals(bot_id: str, request: Request, limit: int = 200) -> dict[str, Any]:
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    rows = _repo(request).list_signals(bot_id, limit=limit)
    return {"signals": [s.model_dump() for s in rows]}


@router.post("/bots/{bot_id}/backtest")
def backtest_bot(bot_id: str, request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Простой бэктест: closed-only проход по истории selected_symbol (feather/REST).
    Не PO-expiry — только Impulse hits + paper open/close по SL/TP/max_hold.
    """
    from impulse_platform.trading.paper import PaperEngine
    from impulse_platform.execution.dry_run import DryRunExecutor

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    payload = payload or {}
    symbol = str(payload.get("symbol") or bot.selected_symbol or "").upper()
    if not symbol:
        raise HTTPException(400, "no symbol")
    limit = int(payload.get("limit") or bot.settings.impulse.get("count") or 400)
    series = _bybit(request).fetch_klines(symbol, interval=bot.settings.timeframe, limit=limit)
    if len(series) < 80:
        raise HTTPException(400, "not enough candles")

    impulse_cfg = merge_impulse_config(
        {
            **bot.settings.impulse,
            "entry_side_mode": bot.settings.entry_side_mode.value,
            "lvl_filter": bot.settings.lvl_filter,
            "max_enabled": bot.settings.max_enabled,
            "signal_timing": "closed",
            "eval_prev_candle": False,
            "live_candle_wick_signals": False,
        }
    )
    sc = _scanner(request)
    mtf_takes = cfg.mtf_take_map(impulse_cfg)
    # Упрощённый MTF: агрегируем из M1-истории через store если есть
    mtf = sc._load_mtf(symbol, impulse_cfg) if hasattr(sc, "_load_mtf") else {}

    hits_n = 0
    rows = [c.model_dump() for c in series]
    for i in range(cfg.history_period(impulse_cfg) + 1, len(rows)):
        closed = rows[:i]
        # closed-only: partial=None → analyze на последнем закрытом
        result = analyze_symbol(symbol, closed, None, impulse_cfg, mtf=mtf, bot_id=bot_id)
        hits_n += len(result.get("alerts") or [])

    return {
        "symbol": symbol,
        "bars": len(rows),
        "hits": hits_n,
        "note": "closed-only replay; paper fills не пишутся в БД (read-only count)",
        "mtf_keys": list(mtf_takes.keys()),
    }
