"""CRUD ботов, старт/стоп, прогон Impulse по символу, список сканируемых пар."""

from __future__ import annotations

import time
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


@router.get("/bots/overview")
def bots_overview(request: Request, hours: int = 24) -> dict[str, Any]:
    """Лёгкие карточки /bots: без scanned_json и без полного /analytics."""
    hours = max(1, min(168, int(hours)))
    from_ts = int(time.time()) - hours * 3600
    cards = _repo(request).list_bots_overview(from_ts=from_ts)
    return {"hours": hours, "bots": cards}


@router.post("/bots", response_model=BotRecord)
def create_bot(request: Request, settings: BotSettings | None = None) -> BotRecord:
    return _repo(request).create(settings or BotSettings())


@router.get("/bots/analytics")
def bots_analytics(
    request: Request,
    hours: int = 24,
    interval: int | None = None,
) -> dict[str, Any]:
    """Winrate по ботам во времени (порт platform /bots/analytics).

    Важно: путь статичный — регистрируется до /bots/{bot_id}.
    Win = pnl_usdt > 0, Loss = pnl_usdt < 0 (без PO-зеркала).
    """
    from impulse_platform.analytics import build_bots_analytics, clamp_hours

    hours = clamp_hours(hours)
    now = int(time.time())
    # Левый край кривой баланса и окно winrate — один и тот же from_ts.
    window_from = now - hours * 3600
    # Запас +1ч к выборке сделок, чтобы бакет на границе не обрезался.
    fetch_from = window_from - 3600
    repo = _repo(request)
    bots = [
        {
            "id": b.id,
            "name": b.settings.name,
            # Депозит для кривой баланса. 0 в настройках трактует analytics как 100.
            "starting_balance_usdt": float(
                getattr(b.settings.risk, "starting_balance_usdt", 100.0) or 0.0
            ),
            # Taker-комиссия на сторону для нетто-PnL (круг = ×2).
            "fee_rate": float(getattr(b.settings.risk, "taker_fee_rate", 0.00055) or 0.00055),
        }
        for b in repo.list_bots()
    ]
    fee_map = {str(b["id"]): float(b["fee_rate"]) for b in bots}
    trades = repo.list_closed_trades_for_analytics(from_ts=fetch_from)
    # PnL до окна — отдельный SUM (уже нетто, с комиссией), строк не перечитываем.
    prior = repo.sum_closed_pnl_before(window_from, fee_rate_by_bot=fee_map)
    return build_bots_analytics(
        bots,
        trades,
        hours=hours,
        interval=interval,
        now_ts=now,
        prior_pnl=prior,
        fee_rate_by_bot=fee_map,
    )


def _trade_result(pnl: float | None, status: str) -> str:
    """Win/loss/draw/pending по знаку pnl_usdt (без PO-колонок)."""
    if status == "open":
        return "pending"
    if pnl is None:
        return "pending"
    if pnl > 0:
        return "win"
    if pnl < 0:
        return "loss"
    return "draw"


def _trade_card(t: Any, names: dict[str, str], fmt_ts) -> dict[str, Any]:
    """Общая карточка сделки для ленты и истории."""
    pnl = t.pnl_usdt
    return {
        "id": t.id,
        "bot_id": t.bot_id,
        "bot_name": names.get(t.bot_id, t.bot_id),
        "symbol": t.symbol,
        "side": t.side,
        "mode": t.mode,
        "status": t.status,
        "result": _trade_result(pnl, t.status),
        "entry_price": round(float(t.entry_price), 6) if t.entry_price else None,
        "exit_price": round(float(t.exit_price), 6) if t.exit_price is not None else None,
        "qty": round(float(t.qty), 6) if t.qty else None,
        "entry_ts": int(t.entry_ts or 0),
        "exit_ts": int(t.exit_ts) if t.exit_ts else None,
        "entry_bar_time": int(t.entry_bar_time or 0) or None,
        "exit_bar_time": (int(t.exit_bar_time) if getattr(t, "exit_bar_time", None) else None),
        "entry_time": fmt_ts(t.entry_ts),
        "exit_time": fmt_ts(t.exit_ts),
        "pnl": round(float(pnl), 4) if pnl is not None else None,
        "exit_reason": t.exit_reason,
        "strategy_id": t.strategy_id or "",
        "signal_label": t.signal_label or "",
        "show_url": f"/bots/{t.bot_id}?symbol={t.symbol}",
    }


@router.get("/bots/live-trades")
def live_trades_data(
    request: Request,
    hours: float = 2.0,
    limit: int = 200,
) -> dict[str, Any]:
    """Лента сделок всех ботов (порт platform /bots/live-trades/data).

    Окно по умолчанию — 2 часа по entry_ts; open всегда включены.
    Без PO-колонок: результат = знак pnl_usdt.
    Фильтр по боту на этой странице — только клиентский (окно ≤200),
    полная история — GET /api/bots/trades-history.
    """
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    hours = max(0.25, min(48.0, float(hours)))
    limit = max(1, min(500, int(limit)))
    now = int(time.time())
    from_ts = now - int(hours * 3600)
    repo = _repo(request)
    # Имена без list_bots() — не ждём RLock сканера.
    names = repo.bot_name_map()
    tz = ZoneInfo("Europe/Kyiv")

    def fmt_ts(ts: int | None) -> str | None:
        if not ts:
            return None
        return datetime.fromtimestamp(int(ts), tz=tz).strftime("%Y-%m-%d %H:%M:%S")

    cards = [
        _trade_card(t, names, fmt_ts)
        for t in repo.list_live_trades(from_ts=from_ts, limit=limit)
    ]

    return {
        "from_ts": from_ts,
        "hours": hours,
        "count": len(cards),
        "trades": cards,
        "server_time": datetime.now(tz=timezone.utc).isoformat(),
    }


@router.get("/bots/trades-history")
def trades_history_data(
    request: Request,
    bot_id: str | None = None,
    result: str | None = None,
    trade_id: str | None = None,
    page: int = 1,
    per_page: int = 50,
) -> dict[str, Any]:
    """История сделок (порт platform /bots/trades).

    Вся таблица trades, серверные фильтры bot_id / result / trade_id, пагинация 50.
    Статичный путь — до /bots/{bot_id}/trades.
    """
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    repo = _repo(request)
    names = repo.bot_name_map()
    tz = ZoneInfo("Europe/Kyiv")

    def fmt_ts(ts: int | None) -> str | None:
        if not ts:
            return None
        return datetime.fromtimestamp(int(ts), tz=tz).strftime("%Y-%m-%d %H:%M:%S")

    bot_f = (bot_id or "").strip() or None
    res_f = (result or "").strip().lower() or None
    if res_f and res_f not in {"pending", "win", "loss", "draw"}:
        res_f = None
    tid = (trade_id or "").strip() or None

    rows, total = repo.list_trade_history(
        bot_id=bot_f,
        result=res_f,
        trade_id=tid,
        page=page,
        per_page=per_page,
    )
    per = max(1, min(200, int(per_page)))
    page_i = max(1, int(page))
    pages = max(1, (total + per - 1) // per) if total else 1

    # Список ботов для селекта — все из БД, не только с сделками на странице.
    bots = [
        {"id": bid, "name": names.get(bid, bid)}
        for bid in sorted(names.keys(), key=lambda i: names.get(i, i).lower())
    ]

    return {
        "page": page_i,
        "per_page": per,
        "pages": pages,
        "total": total,
        "bot_id": bot_f,
        "result": res_f,
        "trade_id": tid,
        "bots": bots,
        "trades": [_trade_card(t, names, fmt_ts) for t in rows],
        "server_time": datetime.now(tz=timezone.utc).isoformat(),
    }


@router.get("/bots/{bot_id}/analytics/pairs")
def bot_analytics_pairs(
    bot_id: str,
    request: Request,
    hours: int = 24,
    interval: int | None = None,
) -> dict[str, Any]:
    """Winrate по парам одного бота (порт platform /bots/analytics/pairs)."""
    from impulse_platform.analytics import build_pairs_analytics, clamp_hours

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    hours = clamp_hours(hours)
    from_ts = int(time.time()) - hours * 3600 - 3600
    repo = _repo(request)
    bots = [{"id": b.id, "name": b.settings.name} for b in repo.list_bots()]
    trades = repo.list_closed_trades_for_analytics(from_ts=from_ts, bot_id=bot_id)
    return build_pairs_analytics(
        bot.id,
        bot.settings.name,
        trades,
        hours=hours,
        interval=interval,
        bots_list=bots,
    )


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
    prev_universe = bot.settings.universe.model_dump()
    bot.settings = settings
    _repo(request).save(bot)
    # Смена universe (top_n / mode) сразу пересобирает scanned_symbols.
    prev_u = prev_universe
    if settings.universe.model_dump() != prev_u:
        return refresh_universe(bot_id, request)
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


@router.post("/bots/{bot_id}/telegram/discover")
def telegram_discover(bot_id: str, request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Discover chat_id через getUpdates (как на platform).
    Если telegram_auto_subscribe=true — найденные чаты пишутся в telegram_subscribers.
    payload: { wait_sec?: 0..30, token?: override }
    """
    from impulse_platform.notify.chat_access import recipient_chat_ids
    from impulse_platform.notify.telegram import apply_discovered_subscribers, discover_chat_ids

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")

    payload = payload or {}
    imp = dict(bot.settings.impulse or {})
    token = str(payload.get("token") or imp.get("telegram_bot_token") or "").strip()
    if not token:
        raise HTTPException(400, "telegram_bot_token пуст — сохраните токен в настройках")

    wait_sec = int(payload.get("wait_sec") or 0)
    result = discover_chat_ids(token, wait_sec=wait_sec)
    if not result.get("ok"):
        raise HTTPException(502, str(result.get("error") or "telegram discover failed"))

    chats = list(result.get("chats") or [])
    imp2, added = apply_discovered_subscribers(imp, chats)
    if added:
        bot.settings.impulse = imp2
        _repo(request).save(bot)

    return {
        "ok": True,
        "chats": chats,
        "added": added,
        "recipients": recipient_chat_ids(imp2),
        "subscribers": list(imp2.get("telegram_subscribers") or []),
        "hint": (
            "Пусто: напишите боту /start в Telegram и нажмите Discover ещё раз."
            if not chats
            else f"Найдено чатов: {len(chats)}" + (f", добавлено подписчиков: {len(added)}" if added else "")
        ),
    }


@router.post("/bots/{bot_id}/telegram/test")
def telegram_test(bot_id: str, request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Тестовая рассылка всем recipients (primary + subscribers)."""
    from impulse_platform.notify.chat_access import recipient_chat_ids
    from impulse_platform.notify.telegram import TelegramNotifier

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")

    payload = payload or {}
    imp = dict(bot.settings.impulse or {})
    # Позволяем переопределить токен/получателей из формы до сохранения
    if payload.get("token"):
        imp["telegram_bot_token"] = str(payload["token"]).strip()
    if payload.get("chat_id") is not None:
        imp["telegram_chat_id"] = str(payload.get("chat_id") or "").strip()
    if payload.get("subscribers") is not None:
        imp["telegram_subscribers"] = payload["subscribers"]

    tg = TelegramNotifier.from_impulse_cfg(imp)
    if not tg.token:
        raise HTTPException(400, "telegram_bot_token пуст")
    if not tg.recipients:
        raise HTTPException(400, "нет получателей: укажите Chat ID или подписчиков")

    result = tg.send_test(bot.settings.name or bot_id)
    return {
        **result,
        "recipients": recipient_chat_ids(imp),
    }


@router.get("/openrouter/models")
def openrouter_models() -> dict[str, Any]:
    """Каталог моделей OpenRouter для select в настройках llm_analyst."""
    from impulse_platform.llm_analyst.openrouter import OpenRouterError, list_models

    try:
        models = list_models()
    except OpenRouterError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"ok": True, "models": models}


@router.post("/bots/{bot_id}/llm/analyze")
def llm_analyze(
    bot_id: str, request: Request, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Ручной / самостоятельный LLM-анализ символа (strategy=llm_analyst).

    Body: { symbol, user_question?, hybrid_source_signal?, indicator_ids? }
    """
    from impulse_platform.llm_analyst.hybrid import is_analyst
    from impulse_platform.llm_analyst.service import LlmAnalyzeRequest, analyze_symbol_llm

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    if not is_analyst(bot):
        raise HTTPException(
            400,
            "strategy должна быть llm_analyst — смените в настройках бота",
        )

    payload = payload or {}
    symbol = str(payload.get("symbol") or bot.selected_symbol or "").upper().strip()
    if not symbol:
        raise HTTPException(400, "symbol required")

    hybrid = payload.get("hybrid_source_signal")
    if hybrid is not None and not isinstance(hybrid, dict):
        raise HTTPException(400, "hybrid_source_signal must be object")

    ind_ids = payload.get("indicator_ids")
    if ind_ids is not None and not isinstance(ind_ids, list):
        raise HTTPException(400, "indicator_ids must be list")

    result = analyze_symbol_llm(
        LlmAnalyzeRequest(
            bot=bot,
            symbol=symbol,
            user_question=str(payload.get("user_question") or "") or None,
            hybrid_source_signal=hybrid,
            indicator_ids=ind_ids,
            scanner=_scanner(request),
            repo=_repo(request),
        )
    )
    if not result.get("ok"):
        err = str(result.get("error") or "llm_failed")
        # Нет ключа OpenRouter — 503, чтобы UI подсказал .env
        if "OPENROUTER_API_KEY" in err or "не задан" in err:
            raise HTTPException(503, err)
        raise HTTPException(502, err)
    # Свечи для PNG — только внутренние; в API отдаём chart_levels
    result.pop("_candles_for_chart", None)
    return result


@router.get("/bots/{bot_id}/llm/logs")
def llm_logs(
    bot_id: str,
    request: Request,
    limit: int = 50,
    instrument: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """История запросов OpenRouter (таблица bot_llm_logs) + сводка для страницы логов."""
    repo = _repo(request)
    bot = repo.get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    # Один MySQL-коннект: logs + stats + instruments
    page = repo.list_llm_logs_page(
        bot_id,
        limit=limit,
        instrument=(instrument or None),
        status=(status or None),
    )
    rows = page["logs"]
    return {
        "ok": True,
        "logs": rows,
        "total": len(rows),
        "stats": page["stats"],
        "instruments": page["instruments"],
    }


@router.get("/bots/{bot_id}/llm/logs/latest")
def llm_log_latest(
    bot_id: str,
    request: Request,
    instrument: str | None = None,
) -> dict[str, Any]:
    """Последний LLM-лог (для оверлея chart_levels на графике бота)."""
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    row = _repo(request).latest_llm_log(bot_id, instrument=instrument)
    return {"ok": True, "log": row}


@router.get("/bots/{bot_id}/llm/logs/{log_id}")
def llm_log_one(bot_id: str, log_id: str, request: Request) -> dict[str, Any]:
    """Полный лог (messages без усечения) — раскрытие «Запрос» на странице логов."""
    row = _repo(request).get_llm_log(bot_id, log_id)
    if row is None:
        raise HTTPException(404, "llm log not found")
    return {"ok": True, "log": row}


@router.post("/bots/{bot_id}/select-symbol", response_model=BotRecord)
def select_symbol(bot_id: str, request: Request, payload: dict[str, str]) -> BotRecord:
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    symbol = str(payload.get("symbol") or "").upper()
    if not symbol:
        raise HTTPException(400, "symbol required")
    bot.selected_symbol = symbol
    # Только selected_symbol — settings_json не трогаем (параллельный Save risk из UI).
    _repo(request).save_runtime(bot)
    return bot


def _sym_csv(raw: Any, fallback: list[str] | None = None) -> list[str]:
    """Whitelist/blacklist: строка через запятую, список, или fallback из настроек бота."""
    if raw is None:
        return [str(s).upper() for s in (fallback or []) if s]
    if isinstance(raw, str):
        return [s.strip().upper() for s in raw.replace(";", ",").split(",") if s.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(s).upper() for s in raw if s]
    return [str(s).upper() for s in (fallback or []) if s]


def _universe_kwargs(bot: BotRecord, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Те же аргументы, что refresh-universe / настройки бота → BybitMarketData.build_universe."""
    u = bot.settings.universe
    p = payload or {}
    mode = str(p.get("mode") or getattr(u.mode, "value", u.mode) or "all_linear")
    top_n = p.get("top_n")
    turn = p.get("min_turnover24h")
    return {
        "top_n": int(top_n if top_n is not None else u.top_n),
        "min_turnover24h": float(turn if turn is not None else u.min_turnover24h or 0),
        "whitelist": _sym_csv(p.get("whitelist"), u.whitelist),
        "blacklist": _sym_csv(p.get("blacklist"), u.blacklist),
        "mode": mode,
    }


def _resolve_universe(request: Request, bot: BotRecord, payload: dict[str, Any] | None = None) -> list[str]:
    """Собрать список пар тем же build_universe, что и кнопка «Обновить universe»."""
    return _bybit(request).build_universe(**_universe_kwargs(bot, payload))


@router.post("/bots/{bot_id}/universe-preview")
def universe_preview(bot_id: str, request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Список пар по mode/top_n/фильтрам — без записи в scanned_symbols бота.

    Форма бэктеста резолвит universe сюда, затем шлёт symbols[] в POST /backtests.
    """
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    try:
        symbols = _resolve_universe(request, bot, payload or {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"Bybit universe failed: {exc}") from exc
    kw = _universe_kwargs(bot, payload or {})
    return {"symbols": symbols, "count": len(symbols), "mode": kw["mode"]}


@router.post("/bots/{bot_id}/refresh-universe", response_model=BotRecord)
def refresh_universe(bot_id: str, request: Request) -> BotRecord:
    """Строит список сканируемых символов из настроек universe и сохраняет в бота."""
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    u = bot.settings.universe
    try:
        linear_total = len(_bybit(request).fetch_linear_tickers())
        symbols = _resolve_universe(request, bot, None)
    except Exception as exc:  # noqa: BLE001 — отдаём в UI
        bot.last_error = str(exc)
        # Runtime-only: не затираем settings_json при ошибке universe.
        _repo(request).save_runtime(bot)
        raise HTTPException(502, f"Bybit universe failed: {exc}") from exc
    bot.scanned_symbols = symbols
    if not bot.selected_symbol and symbols:
        bot.selected_symbol = symbols[0]
    bot.last_error = None
    # Universe/scanned — без перезаписи risk/настроек из параллельного UI Save.
    _repo(request).save_runtime(bot)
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
    u = bot.settings.universe
    mode = u.mode.value if hasattr(u.mode, "value") else str(u.mode)
    limit = int(u.top_n or 0)
    # Пустой список или top_n не совпадает с уже сохранённым scanned_symbols.
    if (not bot.scanned_symbols) or (mode == "top_n" and limit > 0 and len(bot.scanned_symbols) != limit):
        bot = refresh_universe(bot_id, request)
    bot.status = "running"
    bot.last_error = None
    # Status only — полный save() мог откатить свежий risk из UI.
    _repo(request).save_runtime(bot)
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
    # Status only — не трогаем settings_json.
    _repo(request).save_runtime(bot)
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
    """Разовый прогон стратегии бота → recent_signals.

    Impulse/Strong Level — MTF + analyze_symbol/analyze_strong_level.
    Strong Trend Telegram — только N одноцветных M1, без Impulse.
    """
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    payload = payload or {}
    symbol = str(payload.get("symbol") or bot.selected_symbol or "").upper()
    if not symbol:
        raise HTTPException(400, "no symbol selected")

    strategy = str(getattr(bot.settings, "strategy", None) or "impulse")
    sc = _scanner(request)
    if strategy == "strong_trend_telegram":
        from impulse_platform.strategies.strong_trend_telegram import (
            analyze_strong_trend_telegram,
        )

        st_cfg = dict(bot.settings.strong_trend_telegram or {})
        streak = max(2, int(st_cfg.get("streak_len") or 6))
        limit = int(payload.get("limit") or max(80, streak + 40))
        try:
            series = _bybit(request).fetch_klines(symbol, interval=bot.settings.timeframe, limit=limit)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"kline fetch failed: {exc}") from exc
        _candles(request).set_series(symbol, bot.settings.timeframe, series)
        if len(series) < max(20, streak + 5):
            raise HTTPException(400, "not enough candles")
        closed = [c.model_dump() for c in series[:-1]]
        partial = series[-1].model_dump()
        result = analyze_strong_trend_telegram(symbol, closed, partial, cfg=st_cfg)
    else:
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


def _last_price(request: Request, symbol: str) -> float:
    """Последняя цена linear: ticker → fallback последняя M1-свеча."""
    symbol = symbol.upper()
    try:
        rows = _bybit(request).fetch_linear_tickers()
        for t in rows or []:
            if str(t.get("symbol") or "").upper() == symbol:
                px = float(t.get("last_price") or 0)
                if px > 0:
                    return px
    except Exception:  # noqa: BLE001
        pass
    try:
        series = _bybit(request).fetch_klines(symbol, interval="1", limit=1)
        if series:
            c = series[-1]
            px = float(getattr(c, "close", None) or (c.get("close") if isinstance(c, dict) else 0) or 0)
            if px > 0:
                return px
    except Exception:  # noqa: BLE001
        pass
    return 0.0


@router.post("/bots/{bot_id}/trades/manual")
def manual_open_trade(bot_id: str, request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    """
    Ручная покупка/продажа: side=long|short (buy|sell), symbol, опционально stake/sl/tp %.
    Идёт через PaperEngine + executor режима бота (dry_run / demo / live).
    """
    from impulse_platform.trading.paper import PaperEngine

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")

    raw_side = str(payload.get("side") or "").lower().strip()
    # UI: buy/sell → long/short
    if raw_side in ("buy", "long"):
        side = "long"
    elif raw_side in ("sell", "short"):
        side = "short"
    else:
        raise HTTPException(400, "side: buy|sell|long|short")

    symbol = str(payload.get("symbol") or bot.selected_symbol or "").upper().strip()
    if not symbol:
        raise HTTPException(400, "symbol required")

    price = float(payload.get("price") or 0)
    if price <= 0:
        price = _last_price(request, symbol)
    if price <= 0:
        raise HTTPException(400, f"не удалось получить цену для {symbol}")

    stake = payload.get("stake_usdt")
    sl_pct = payload.get("sl_percent")
    tp_pct = payload.get("tp_percent")

    executor = _scanner(request)._executor_for(bot)
    # log=… → отказы биржи (retCode/retMsg) попадают в лог бота, который читает UI
    paper = PaperEngine(_repo(request), executor, log=_scanner(request).log)
    trade, err = paper.open_manual(
        bot_id,
        symbol=symbol,
        side=side,
        entry=price,
        mode=bot.settings.trading_mode,
        risk=bot.settings.risk,
        stake_usdt=float(stake) if stake is not None and stake != "" else None,
        sl_percent=float(sl_pct) if sl_pct is not None and sl_pct != "" else None,
        tp_percent=float(tp_pct) if tp_pct is not None and tp_pct != "" else None,
        skip_occupancy=bool(payload.get("skip_occupancy", True)),
        impulse_cfg=bot.settings.impulse or {},
    )
    if trade is None:
        # Конкретная причина (Bybit 10001 и т.п.) вместо общего "open failed"
        raise HTTPException(400, paper.last_error or err or "open failed")

    try:
        _scanner(request).log(
            bot_id,
            f"MANUAL OPEN {trade.symbol} {trade.side.upper()} @ {trade.entry_price} · "
            f"qty={trade.qty} · mode={trade.mode}",
            "hit",
        )
        request.app.state.events.publish(bot_id, "trade_open", trade.model_dump())
    except Exception:  # noqa: BLE001
        pass

    return {"ok": True, "trade": trade.model_dump()}


@router.post("/bots/{bot_id}/trades/{trade_id}/close")
def manual_close_trade(
    bot_id: str, trade_id: str, request: Request, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Ручное закрытие открытой сделки (exit_reason=manual)."""
    from impulse_platform.trading.paper import PaperEngine

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    trade = _repo(request).get_trade(trade_id)
    if trade is None or trade.bot_id != bot_id:
        raise HTTPException(404, "trade not found")
    if trade.status != "open":
        raise HTTPException(400, "trade already closed")

    payload = payload or {}
    price = float(payload.get("price") or 0)
    if price <= 0:
        price = _last_price(request, trade.symbol)
    if price <= 0:
        raise HTTPException(400, f"не удалось получить цену для {trade.symbol}")

    executor = _scanner(request)._executor_for(bot)
    paper = PaperEngine(_repo(request), executor)
    closed = paper.close_manual(trade, price)

    try:
        _scanner(request).log(
            bot_id,
            f"MANUAL CLOSE {closed.symbol} {closed.side.upper()} · pnl={closed.pnl_usdt}",
            "hit" if (closed.pnl_usdt or 0) >= 0 else "warn",
        )
        request.app.state.events.publish(bot_id, "trade_close", closed.model_dump())
    except Exception:  # noqa: BLE001
        pass

    return {"ok": True, "trade": closed.model_dump()}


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
    repo = _repo(request)
    trades = repo.list_trades(bot_id, status=status, limit=limit)
    open_pnl = sum(float(t.pnl_usdt or 0) for t in trades if t.status == "closed")

    # Эмулируемый баланс: start + все closed PnL + MTM открытых (один проход тикеров).
    from impulse_platform.trading.paper_balance import build_paper_balance

    # open_count / MTM всегда по полной выборке open — иначе при ?limit=40
    # (как на странице бота) старые open выпадают из хвоста и счётчик занижается.
    if status == "open":
        open_rows = [t for t in trades if t.status == "open"]
        open_count = len(open_rows)
    else:
        open_rows = repo.list_trades(bot_id, status="open", limit=2000)
        open_count = repo.count_open_trades(bot_id)
    price_cache: dict[str, float] = {}
    if open_rows:
        wanted = {t.symbol.upper() for t in open_rows}
        try:
            for row in _bybit(request).fetch_linear_tickers() or []:
                sym = str(row.get("symbol") or "").upper()
                if sym in wanted:
                    px = float(row.get("last_price") or 0)
                    if px > 0:
                        price_cache[sym] = px
        except Exception:  # noqa: BLE001
            pass

    def _mark(sym: str) -> float | None:
        return price_cache.get((sym or "").upper())

    start = float(getattr(bot.settings.risk, "starting_balance_usdt", 100.0) or 100.0)
    paper = build_paper_balance(
        starting_balance_usdt=start,
        realized_pnl_usdt=repo.total_realized_pnl(bot_id),
        open_trades=open_rows,
        mark_price=_mark,
    )
    return {
        "trades": [t.model_dump() for t in trades],
        "open_count": open_count,
        "closed_pnl_shown": round(open_pnl, 4),
        "daily_pnl": repo.daily_realized_pnl(bot_id),
        "paper_balance": paper,
    }


# Кэш PNG-thumb карточек: trade_id → (minute_bucket, ver, data_uri)
# minute_bucket = wall-clock // 60 — вариант A: картинка обновляется раз в минуту.
# ver бампать при смене визуала thumb (заливка с бара входа и т.п.).
_CARD_THUMB_VER = 5  # якорь PNG = entry_ts→1m, как зона на графике бота
_CARD_THUMB_CACHE: dict[str, tuple[int, int, str]] = {}


def _interval_seconds(tf: str) -> int:
    """Секунды бара по Bybit interval (1/3/5/15/60…)."""
    try:
        m = int(tf)
        return max(60, m * 60) if m >= 1 else 60
    except (TypeError, ValueError):
        return 60


def _candles_for_card(request: Request, symbol: str, interval: str, limit: int = 100) -> list[dict]:
    """Свечи из CandleStore; если пусто — короткий REST Bybit."""
    store = _candles(request)
    series = store.get_series(symbol, interval, limit=limit)
    if len(series) < 10:
        try:
            fetched = _bybit(request).fetch_klines(symbol, interval=interval, limit=limit)
            if fetched:
                store.merge_series(symbol, interval, fetched)
                series = store.get_series(symbol, interval, limit=limit)
        except Exception:  # noqa: BLE001
            pass
    out: list[dict] = []
    for c in series:
        if hasattr(c, "model_dump"):
            out.append(c.model_dump())
        elif isinstance(c, dict):
            out.append(c)
        else:
            out.append(
                {
                    "time": int(getattr(c, "time", 0)),
                    "open": float(getattr(c, "open", 0)),
                    "high": float(getattr(c, "high", 0)),
                    "low": float(getattr(c, "low", 0)),
                    "close": float(getattr(c, "close", 0)),
                    "volume": float(getattr(c, "volume", 0) or 0),
                }
            )
    return out


def _thumb_for_trade(
    request: Request,
    trade,
    interval: str,
    *,
    fee_rate: float = 0.00055,
) -> str | None:
    """Thumb data-URI: кэш на текущую минуту (график на карточке «двигается» раз/мин).

    Раньше ключ был entry_bar_time — картинка замирала на весь срок сделки.
    Теперь bucket = floor(now/60): на каждом новом minute poll пересобираем PNG
    из свежих свечей, между минутами отдаём кэш (poll UI чаще, PNG тяжёлый).
    """
    import time as _time

    from impulse_platform.trading.card_presenter import build_thumb_data_uri

    key = trade.id
    # Вариант A: один PNG на wall-clock минуту, независимо от ТФ бота.
    minute_bucket = int(_time.time()) // 60
    cached = _CARD_THUMB_CACHE.get(key)
    if (
        cached
        and cached[0] == minute_bucket
        and cached[1] == _CARD_THUMB_VER
        and cached[2]
    ):
        return cached[2]
    candles = _candles_for_card(request, trade.symbol, interval, limit=100)
    uri = build_thumb_data_uri(candles, trade, fee_rate=float(fee_rate))
    if uri:
        _CARD_THUMB_CACHE[key] = (minute_bucket, _CARD_THUMB_VER, uri)
        # Не раздувать кэш закрытыми сделками (лимит выше: все open, не 50).
        if len(_CARD_THUMB_CACHE) > 500:
            for old in list(_CARD_THUMB_CACHE.keys())[:100]:
                _CARD_THUMB_CACHE.pop(old, None)
    return uri


@router.get("/bots/{bot_id}/cards")
def list_trade_cards(bot_id: str, request: Request, thumbs: int = 1) -> dict[str, Any]:
    """
    Карточки открытых сделок (порт platform /bots/{id}/cards/data).
    Poll UI ~2s. thumbs=0 — без PNG (быстрее).
    """
    import time as _time

    from fastapi.responses import JSONResponse

    from impulse_platform.trading.card_presenter import card_payload, server_time_iso

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")

    now = int(_time.time())
    tf = str(bot.settings.timeframe or "1")
    bar_sec = _interval_seconds(tf)
    risk = bot.settings.risk
    # Все open (потолок list_trades = 2000), уже ORDER BY entry_ts DESC — новые первые.
    trades = _repo(request).list_trades(bot_id, status="open", limit=2000)

    # Один проход тикеров для всех символов карточек
    price_cache: dict[str, float] = {}
    try:
        rows = _bybit(request).fetch_linear_tickers()
        wanted = {t.symbol.upper() for t in trades}
        for row in rows or []:
            sym = str(row.get("symbol") or "").upper()
            if sym in wanted:
                px = float(row.get("last_price") or 0)
                if px > 0:
                    price_cache[sym] = px
    except Exception:  # noqa: BLE001
        pass

    cards: list[dict[str, Any]] = []
    for trade in trades:
        sym = trade.symbol.upper()
        px = price_cache.get(sym)
        if not px:
            px = _last_price(request, sym) or None
        # focus = минутный бар wall-clock entry_ts (якорь зоны на графике).
        # entry_bar_time в БД не меняем — это бар сигнала, может быть на 15–20м раньше.
        ets = int(trade.entry_ts or 0)
        focus = (ets // 60) * 60 if ets > 0 else int(trade.entry_bar_time or 0)
        # trade=id — overlay рисует зону этой сделки, не все open по паре.
        show_url = f"/bots/{bot_id}?symbol={sym}&trade={trade.id}"
        if focus:
            show_url += f"&focus={focus}"
        chart_url = f"/api/bots/{bot_id}/cards/{trade.id}/chart?tf={tf}"
        # Стакан с аннотациями стены/entry/SL/TP — для модалки карточки
        orderbook_url = f"/api/bots/{bot_id}/cards/{trade.id}/orderbook"
        fee = float(getattr(risk, "taker_fee_rate", 0.00055) or 0.00055)
        thumb = (
            _thumb_for_trade(request, trade, tf, fee_rate=fee) if thumbs else None
        )
        cards.append(
            card_payload(
                trade,
                px,
                risk,
                now_ts=now,
                timeframe=tf,
                bar_seconds=bar_sec,
                show_url=show_url,
                chart_thumb_data_uri=thumb,
                chart_url=chart_url,
                orderbook_url=orderbook_url,
            )
        )

    body = {
        "bot_id": bot.id,
        "bot_name": bot.settings.name,
        "count": len(cards),
        "cards": cards,
        "server_time": server_time_iso(now),
        "server_ts": now,
    }
    return JSONResponse(
        content=body,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


def _signal_proxy_for_trade(trade: Any) -> Any:
    """Лёгкий объект сигнала из сделки: label/strategy + попытка вытащить wall из label.

    Нужен для PNG стакана/графика в карточке (полные Rdn*-поля в trades не хранятся).
    """
    from types import SimpleNamespace

    from impulse_platform.trading.card_presenter import chart_entry_bar_time

    label = str(trade.signal_label or "")
    wall_price = 0.0
    book_side = ""
    # Типичные label: "wall bid 99.96", "spoof ask 1.23", "knife↓ move=..."
    try:
        parts = label.replace("→", " ").replace("↑", " ").replace("↓", " ").split()
        for i, p in enumerate(parts):
            if p in ("bid", "ask") and i + 1 < len(parts):
                book_side = p
                wall_price = float(parts[i + 1])
                break
            if p not in ("wall", "spoof", "knife", "pull", "sweep", "tl", "ibreak", "vol:") and i == len(parts) - 1:
                try:
                    wall_price = float(p)
                except ValueError:
                    pass
    except (TypeError, ValueError, IndexError):
        wall_price = 0.0
    return SimpleNamespace(
        symbol=trade.symbol,
        strategy_id=trade.strategy_id or "manual",
        signal_type=trade.strategy_id or "",
        side=trade.side,
        close=float(trade.entry_price or 0),
        # Маркер PNG — минутный бар открытия, как на графике бота, не бар сигнала.
        signal_timestamp=chart_entry_bar_time(trade),
        label=label,
        confidence=0.0,
        sl=trade.sl,
        tp=trade.tp,
        wall_price=wall_price,
        wall_size=0.0,
        book_side=book_side,
        stall_price=0.0,
        level_price=wall_price if str(trade.strategy_id or "").startswith("rdn_impulse") else 0.0,
        zone_low=0.0,
        zone_high=0.0,
        move24h_pct=0.0,
        touch_count=0,
        target_price=0.0,
        burst_sec=0.0,
        sub_pattern="",
        discount_pct=0.0,
        emoji="",
        color="green" if trade.side == "long" else "red",
        lvl_labels=[],
        lvl_zones=[],
        is_prev=False,
        kind="profile",
        entry_regime="card",
    )


@router.get("/bots/{bot_id}/cards/{trade_id}/orderbook")
def trade_card_orderbook(bot_id: str, trade_id: str, request: Request):
    """PNG стакана с легендой триггера для модалки карточки."""
    from fastapi.responses import Response

    from impulse_platform.notify.orderbook_png import render_orderbook_png

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    trade = _repo(request).get_trade(trade_id)
    if trade is None or trade.bot_id != bot_id:
        raise HTTPException(404, "trade not found")

    try:
        book = _bybit(request).fetch_orderbook(trade.symbol, limit=50)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"orderbook unavailable: {exc}") from exc

    sig = _signal_proxy_for_trade(trade)
    png = render_orderbook_png(
        book,
        sig,
        entry=float(trade.entry_price) if trade.entry_price else None,
        sl=float(trade.sl) if trade.sl is not None else None,
        tp=float(trade.tp) if trade.tp is not None else None,
    )
    if not png:
        raise HTTPException(503, "orderbook png unavailable (Pillow?)")
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/bots/{bot_id}/cards/{trade_id}/chart")
def trade_card_chart(
    bot_id: str,
    trade_id: str,
    request: Request,
    tf: str | None = None,
):
    """PNG-график для модалки карточки (Pillow)."""
    from fastapi.responses import Response

    from impulse_platform.notify.telegram import render_chart_png

    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    trade = _repo(request).get_trade(trade_id)
    if trade is None or trade.bot_id != bot_id:
        raise HTTPException(404, "trade not found")

    interval = str(tf or bot.settings.timeframe or "1")
    candles = _candles_for_card(request, trade.symbol, interval, limit=120)
    signal = _signal_proxy_for_trade(trade)
    # Модалка: заливка SL/TP + линия BE с бара входа, как на основном графике.
    from impulse_platform.risk.breakeven import break_even_price

    from impulse_platform.trading.card_presenter import chart_entry_bar_time

    # Модалка и график бота стартуют с одной минуты: floor(entry_ts), не entry_bar_time.
    entry_t = chart_entry_bar_time(trade)
    entry_px = float(trade.entry_price) if trade.entry_price else None
    fee = float(getattr(bot.settings.risk, "taker_fee_rate", 0.00055) or 0.00055)
    be_px = (
        break_even_price(entry_px, trade.side, fee_rate=fee)
        if entry_px and entry_px > 0
        else None
    )
    png = render_chart_png(
        candles,
        signal,
        width=640,
        height=360,
        entry=entry_px,
        sl=float(trade.sl) if trade.sl is not None else None,
        tp=float(trade.tp) if trade.tp is not None else None,
        be=be_px,
        entry_time=entry_t or None,
    )
    if not png:
        raise HTTPException(503, "chart unavailable (Pillow or no candles)")
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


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


@router.get("/bots/{bot_id}/backtests")
def list_backtests(bot_id: str, request: Request, limit: int = 50) -> dict[str, Any]:
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    runs = _repo(request).list_backtest_runs(bot_id, limit=limit)
    return {"runs": runs, "strategy": getattr(bot.settings, "strategy", "impulse")}


@router.post("/bots/{bot_id}/backtests")
def start_backtest(bot_id: str, request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Создаёт прогон и запускает фоновый candle-replay (SL/TP)."""
    bot = _repo(request).get(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    payload = payload or {}
    now = int(time.time())
    hours = payload.get("hours")
    if hours is not None:
        hours = max(1, min(168, int(hours)))
        to_ts = now
        from_ts = now - hours * 3600
    else:
        from_ts = int(payload.get("from_ts") or now - 86400)
        to_ts = int(payload.get("to_ts") or now)
    if to_ts <= from_ts:
        raise HTTPException(400, "from_ts < to_ts required")
    # Список пар: symbols[] или symbol (строка / список). Непустой список — не selected_symbol.
    raw_syms = payload.get("symbols")
    if raw_syms is None:
        raw_syms = payload.get("symbol")
    if isinstance(raw_syms, str):
        raw_syms = [s.strip() for s in raw_syms.replace(";", ",").split(",") if s.strip()]
    elif isinstance(raw_syms, (list, tuple)):
        raw_syms = list(raw_syms)
    else:
        raw_syms = []
    symbols = [str(s).upper() for s in raw_syms if s]
    if not symbols:
        one = str(bot.selected_symbol or "").upper()
        if one:
            symbols = [one]
        else:
            symbols = list(bot.scanned_symbols or [])[:20]
    if not symbols:
        raise HTTPException(400, "no symbol — выберите пары или режим universe")
    # all_linear ~800 USDT perp; режем только явный абсурд
    symbols = symbols[:1000]
    run = _repo(request).create_backtest_run(
        bot_id,
        from_ts=from_ts,
        to_ts=to_ts,
        params={
            "symbols": symbols,
            "strategy": getattr(bot.settings, "strategy", "impulse"),
            "hours": hours,
        },
    )
    request.app.state.backtest.start(run["id"])
    return run


@router.get("/bots/{bot_id}/backtests/{run_id}")
def get_backtest(bot_id: str, run_id: str, request: Request) -> dict[str, Any]:
    run = _repo(request).get_backtest_run(run_id)
    if run is None or run["bot_id"] != bot_id:
        raise HTTPException(404, "run not found")
    trades = []
    if run["status"] in ("completed", "cancelled"):
        trades = _repo(request).list_backtest_trades(run_id, limit=200)
    return {**run, "trades": trades}


@router.post("/bots/{bot_id}/backtests/{run_id}/cancel")
def cancel_backtest(bot_id: str, run_id: str, request: Request) -> dict[str, Any]:
    run = _repo(request).get_backtest_run(run_id)
    if run is None or run["bot_id"] != bot_id:
        raise HTTPException(404, "run not found")
    request.app.state.backtest.cancel(run_id)
    return _repo(request).get_backtest_run(run_id) or run


@router.delete("/bots/{bot_id}/backtests/{run_id}")
def delete_backtest(bot_id: str, run_id: str, request: Request) -> dict[str, str]:
    run = _repo(request).get_backtest_run(run_id)
    if run is None or run["bot_id"] != bot_id:
        raise HTTPException(404, "run not found")
    _repo(request).delete_backtest_run(run_id)
    return {"ok": "deleted"}
