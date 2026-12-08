"""HTTP API + раздача статического UI.

URL-схема страниц (HTML):
  /                      — график (инструменты + live-свечи)
  /settings              — общие настройки платформы
  /bots                  — список ботов
  /bots/analytics        — аналитика winrate по ботам
  /bots/live-trades      — лента сделок (все боты, poll, окно 2ч)
  /bots/trades           — история сделок (вся БД, фильтр bot/result, пагинация)
  /bots/{id}/analytics/pairs — winrate по парам бота
  /bots/{id}             — рабочая страница бота (universe / скан / сигналы)
  /bots/{id}/cards       — карточки открытых сделок (сетка + poll)
  /bots/{id}/log         — лог скана + метрики круга
  /bots/{id}/settings    — настройки этого бота (отдельная форма)
  WS /extension-live     — Chrome-расширение: live-сигналы всех ботов

JSON API лежит под /api (боты, market/candles, tickers).
Статика (JS/CSS/HTML-ассеты) — /static/...

Запуск:
  cd trading-platform && .venv/bin/uvicorn impulse_platform.api.app:app --reload --port 8090
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from impulse_platform.api.routes_bots import router as bots_router
from impulse_platform.api.routes_extension import router as extension_router
from impulse_platform.api.routes_market import router as market_router
from impulse_platform.api.routes_platform import router as platform_router
from impulse_platform.prefs import apply_to_archive, normalize_platform_settings
from impulse_platform.bots_repo import BotsRepository
from impulse_platform.domain import BotSettings
from impulse_platform.marketdata.archive import FeatherCandleArchive
from impulse_platform.marketdata.chart_cache import ChartSeriesCache
from impulse_platform.marketdata.bybit import BybitMarketData
from impulse_platform.marketdata.store import CandleStore
from impulse_platform.marketdata.ws_kline import BybitKlineWsHub
from impulse_platform.scanner import BotScannerManager
from impulse_platform.settings import get_settings

# Каталог web/static: index.html, bots.html, bot.html, bot-settings.html, *.js, app.css
STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "static"
# HTML страниц не кэшировать: иначе браузер держит старый <script src="?v=…"> и «мёртвый» клик.
_HTML_NO_STORE = {"Cache-Control": "no-store, no-cache, must-revalidate"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Поднимает репозиторий ботов, кэш свечей, feather-архив, REST/WS Bybit."""
    settings = get_settings()
    # MySQL: bots / signals / trades (ключи Bybit — в settings_json.credentials)
    repo = BotsRepository.from_settings(settings)
    # Пустая БД → создаём первого бота, чтобы UI сразу открывался.
    if not repo.list_bots():
        repo.create(BotSettings(name="Impulse Bybit #1"))
    app.state.repo = repo
    # Горячий RAM-кэш + feather на диске (между рестартами / кругами)
    app.state.candles = CandleStore(maxlen=settings.candles_maxlen)
    # Готовые JSON-ряды для графика: смена пары без повторного feather/Bybit.
    app.state.chart_cache = ChartSeriesCache(max_entries=256)
    # Глубина диска — из platform_settings (по умолчанию 30 суток), env только fallback.
    plat = normalize_platform_settings(repo.get_platform_settings())
    app.state.archive = FeatherCandleArchive(
        settings.candles_dir,
        maxlen=int(plat["archive_maxlen"]),
        history_days=int(plat["history_days"]),
    )
    apply_to_archive(app.state.archive, plat)
    # Shared HTTP pool (не Client-на-запрос) — критично для скорости скана
    app.state.bybit = BybitMarketData()
    # Тикеры: один Bybit REST/s → RAM; UI/scanner/HTTP читают кэш (не биржу).
    from impulse_platform.marketdata.ticker_cache import TickerCache, TickerCacheRefresher

    app.state.ticker_cache = TickerCache()
    app.state.bybit.ticker_cache = app.state.ticker_cache
    app.state.ticker_refresher = TickerCacheRefresher(
        app.state.bybit.fetch_linear_tickers_remote,
        app.state.ticker_cache,
        interval_sec=1.0,
    )
    app.state.ticker_refresher.start()
    # Один ряд M1. Дыру закрывает фоновый догон, клик его не ждёт.
    from impulse_platform.marketdata.m1_heal import M1Healer

    healer = M1Healer(
        app.state.candles,
        app.state.bybit,
        app.state.archive,
        app.state.chart_cache,
        workers=2,
    )
    healer.start()
    app.state.m1_heal = healer

    def _ws_reconnect_backfill(symbols: list[str], interval: str) -> None:
        # Обрыв шарда: проверяем M1 этих пар. REST уйдёт только туда, где есть дыра.
        _ = interval
        healer.schedule(symbols)

    from impulse_platform.marketdata.chart_cache import bar_seconds, candle_row

    def _on_ws_bar(sym: str, tf: str, candle) -> None:
        # Тик обновляет хвост графика в RAM. Прыжок времени — сигнал догону, не клику.
        status = app.state.chart_cache.note_bar(sym, tf, candle_row(candle), bar_seconds(tf))
        if str(tf) == "1" and status == "gap":
            healer.schedule([sym])

    def _on_closed_bar(sym: str, tf: str, _candle) -> None:
        # В feather попадает только закрытая M1. Живая минута остаётся в RAM.
        if str(tf) != "1":
            return
        app.state.archive.mark_dirty(sym, "1")

    app.state.ws = BybitKlineWsHub(
        app.state.candles,
        on_bar=_on_ws_bar,
        on_closed_bar=_on_closed_bar,
        on_reconnect=_ws_reconnect_backfill,
    )
    app.state.ws.start()
    # Фоновый continuous-scan + кольцевой лог для UI страницы бота
    from impulse_platform.events import EventBus
    from impulse_platform.extension_hub import ExtensionHub

    app.state.events = EventBus()
    # Chrome-расширение: fan-out signal → WS /extension-live
    app.state.extension_hub = ExtensionHub(history=200)
    app.state.extension_hub.bind(loop=asyncio.get_running_loop(), repo=repo)
    app.state.extension_hub.attach_event_bus(app.state.events)
    app.state.scanner = BotScannerManager(
        repo,
        app.state.bybit,
        app.state.candles,
        archive=app.state.archive,
        ws=app.state.ws,
        events=app.state.events,
    )
    # Список пар сменился — один проход догона M1, пока график ещё никто не открыл.
    app.state.scanner.on_m1_watch = healer.schedule
    from impulse_platform.backtest.manager import BacktestManager

    app.state.backtest = BacktestManager(
        repo, app.state.bybit, app.state.archive, app.state.candles
    )
    # После рестарта процесса поднимаем сканеры у ботов, у которых status=running
    for b in repo.list_bots():
        if b.status == "running":
            app.state.scanner.log(b.id, "Resume: процесс перезапущен, продолжаем скан", "warn")
            app.state.scanner.start(b.id)
    # Очередь OpenRouter-задач (Telegram / гибрид) — до поллера
    from impulse_platform.llm_analyst import jobs as llm_jobs
    from impulse_platform.llm_analyst.poller import TelegramLlmPoller

    llm_jobs.start(max_workers=4)
    # Фоновый getUpdates для inline-кнопок LLM-аналитика
    app.state.telegram_llm_poller = TelegramLlmPoller(app.state)
    app.state.telegram_llm_poller.start()
    yield
    # При остановке uvicorn: poller → очередь LLM → скан → WS → feather → REST
    try:
        app.state.telegram_llm_poller.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        llm_jobs.stop(wait=False)
    except Exception:  # noqa: BLE001
        pass
    app.state.scanner.stop_all()
    try:
        app.state.m1_heal.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        app.state.ws.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        app.state.ticker_refresher.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        app.state.archive.flush_from_store(app.state.candles)
    except Exception:  # noqa: BLE001
        pass
    try:
        app.state.bybit.close()
    except Exception:  # noqa: BLE001
        pass


app = FastAPI(title="Impulse Platform", version="0.1.0", lifespan=lifespan)
# REST: CRUD ботов, scan/start/stop; market: тикеры и история свечей.
app.include_router(bots_router, prefix="/api")
app.include_router(market_router, prefix="/api")
app.include_router(platform_router, prefix="/api")
# WS /extension-live + HTTP /api/extension/bots (без prefix — пути абсолютные в роутере)
app.include_router(extension_router)


@app.get("/health")
def health() -> dict[str, str]:
    """Проверка живости процесса (для мониторинга / smoke)."""
    return {"status": "ok"}


if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# --- HTML-страницы UI ---


@app.get("/")
def index_page() -> FileResponse:
    """График: сайдбар инструментов + full-bleed candlestick (index.html / dashboard.js)."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/settings")
def platform_settings_page() -> FileResponse:
    """Общие настройки платформы (история свечей и т.д.)."""
    return FileResponse(STATIC_DIR / "platform-settings.html")


@app.get("/bots")
def bots_list_page() -> FileResponse:
    """Список всех ботов (bots.html)."""
    # no-store: иначе браузер держит старый inline-JS без «N в работе».
    return FileResponse(STATIC_DIR / "bots.html", headers=_HTML_NO_STORE)


@app.get("/bots/analytics")
def bots_analytics_page() -> FileResponse:
    """Аналитика winrate по ботам (порт platform /bots/analytics)."""
    return FileResponse(STATIC_DIR / "bots-analytics.html")


@app.get("/bots/live-trades")
def live_trades_page() -> FileResponse:
    """Лента сделок всех ботов (порт platform /bots/live-trades).

    no-store: HTML тянет ?v= у JS/CSS; без заголовка браузер мог держать старую разметку
    без тулбара сортировки по ботам.
    """
    return FileResponse(STATIC_DIR / "bots-live-trades.html", headers=_HTML_NO_STORE)


@app.get("/bots/trades")
def trades_history_page() -> FileResponse:
    """История сделок (порт platform /bots/trades) — вся БД, фильтр по боту/result.

    Статичный путь до /bots/{bot_id}.
    """
    return FileResponse(STATIC_DIR / "bots-trades.html", headers=_HTML_NO_STORE)


@app.get("/bots/{bot_id}/analytics/pairs")
def bot_analytics_pairs_page(bot_id: str) -> FileResponse:
    """Аналитика winrate по парам одного бота."""
    _ = bot_id
    return FileResponse(STATIC_DIR / "bot-analytics-pairs.html")


@app.get("/bots/{bot_id}/settings")
def bot_settings_page(bot_id: str) -> FileResponse:
    """Настройки одного бота — отдельный URL, без графика (bot-settings.html)."""
    _ = bot_id  # id читает фронт из pathname
    # no-store: иначе браузер держит старый HTML без чекбоксов индикаторов LLM
    return FileResponse(STATIC_DIR / "bot-settings.html", headers=_HTML_NO_STORE)


@app.get("/bots/{bot_id}/log")
def bot_log_page(bot_id: str) -> FileResponse:
    """Лог скана + метрики круга — отдельная страница (bot-log.html)."""
    _ = bot_id
    return FileResponse(STATIC_DIR / "bot-log.html")


@app.get("/bots/{bot_id}/llm-logs")
def bot_llm_logs_page(bot_id: str) -> FileResponse:
    """История OpenRouter bot_llm_logs — как «Логи LLM» на старой platform."""
    _ = bot_id
    return FileResponse(STATIC_DIR / "bot-llm-logs.html", headers=_HTML_NO_STORE)


@app.get("/bots/{bot_id}/cards")
def bot_cards_page(bot_id: str) -> FileResponse:
    """Сетка карточек открытых сделок (порт platform /bots/{id}/cards)."""
    _ = bot_id
    return FileResponse(STATIC_DIR / "bot-cards.html")


@app.get("/bots/{bot_id}/backtest")
def bot_backtest_page(bot_id: str) -> FileResponse:
    """Страница бэктеста бота (порт platform /bots/{id}/backtest)."""
    _ = bot_id
    return FileResponse(STATIC_DIR / "bot-backtest.html", headers=_HTML_NO_STORE)


@app.get("/bots/{bot_id}")
def bot_page(bot_id: str) -> FileResponse:
    """Рабочая страница бота: universe, скан, сигналы, график (bot.html).

    no-store: иначе браузер держит старый HTML со старыми ?v= у bot.js / overlay.
    """
    _ = bot_id
    return FileResponse(STATIC_DIR / "bot.html", headers=_HTML_NO_STORE)


def main() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "impulse_platform.api.app:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
