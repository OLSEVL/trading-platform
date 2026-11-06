"""HTTP API + раздача статического UI.

URL-схема страниц (HTML):
  /                      — график (инструменты + live-свечи)
  /bots                  — список ботов
  /bots/{id}             — рабочая страница бота (universe / скан / сигналы)
  /bots/{id}/settings    — настройки этого бота (отдельная форма)

JSON API лежит под /api (боты, market/candles, tickers).
Статика (JS/CSS/HTML-ассеты) — /static/...

Запуск:
  cd trading-platform && .venv/bin/uvicorn impulse_platform.api.app:app --reload --port 8090
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from impulse_platform.api.routes_bots import router as bots_router
from impulse_platform.api.routes_market import router as market_router
from impulse_platform.bots_repo import BotsRepository
from impulse_platform.domain import BotSettings
from impulse_platform.marketdata.bybit import BybitMarketData
from impulse_platform.marketdata.store import CandleStore
from impulse_platform.scanner import BotScannerManager
from impulse_platform.settings import get_settings

# Каталог web/static: index.html, bots.html, bot.html, bot-settings.html, *.js, app.css
STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Поднимает репозиторий ботов, кэш свечей и клиент Bybit на время жизни процесса."""
    settings = get_settings()
    repo = BotsRepository(settings.db_path)
    # Пустая БД → создаём первого бота, чтобы UI сразу открывался.
    if not repo.list_bots():
        repo.create(BotSettings(name="Impulse Bybit #1"))
    app.state.repo = repo
    app.state.candles = CandleStore()
    app.state.bybit = BybitMarketData()
    # Фоновый continuous-scan + кольцевой лог для UI страницы бота
    app.state.scanner = BotScannerManager(repo, app.state.bybit, app.state.candles)
    # После рестарта процесса поднимаем сканеры у ботов, у которых status=running
    for b in repo.list_bots():
        if b.status == "running":
            app.state.scanner.log(b.id, "Resume: процесс перезапущен, продолжаем скан", "warn")
            app.state.scanner.start(b.id)
    yield
    # При остановке uvicorn гасим все scan-потоки
    app.state.scanner.stop_all()


app = FastAPI(title="Impulse Platform", version="0.1.0", lifespan=lifespan)
# REST: CRUD ботов, scan/start/stop; market: тикеры и история свечей.
app.include_router(bots_router, prefix="/api")
app.include_router(market_router, prefix="/api")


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


@app.get("/bots")
def bots_list_page() -> FileResponse:
    """Список всех ботов (bots.html)."""
    return FileResponse(STATIC_DIR / "bots.html")


@app.get("/bots/{bot_id}/settings")
def bot_settings_page(bot_id: str) -> FileResponse:
    """Настройки одного бота — отдельный URL, без графика (bot-settings.html)."""
    _ = bot_id  # id читает фронт из pathname
    return FileResponse(STATIC_DIR / "bot-settings.html")


@app.get("/bots/{bot_id}")
def bot_page(bot_id: str) -> FileResponse:
    """Рабочая страница бота: universe, скан, сигналы, мини-график пары (bot.html)."""
    _ = bot_id
    return FileResponse(STATIC_DIR / "bot.html")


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
