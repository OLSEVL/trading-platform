# Impulse Platform (Bybit)

Своя платформа под **Impulse LVL** для Bybit: dry-run / demo / live, страница бота с графиком и списком сканируемых инструментов.

Сигнальное ядро — порт логики из `/home/o/platform` (`ImpulseLvl1min*`) и `docs_need_release/1min`.  
CALL/PUT заменены на **long/short**; выход — SL/TP + `max_hold_bars`.  
Исполнение: `DryRunExecutor` + **`BybitExecutor`** (Bybit demo и live private API) в `execution/bybit.py`; без ключей `place_market` падает с `RuntimeError`, paper/dry-run ключи не требуют.

## Быстрый старт

### 1. MySQL (вручную)

Боты, signals и trades — в **MySQL**. Приложение **не** создаёт пользователя и **не** создаёт базу: нужен уже существующий MySQL-user и новая БД под эту платформу.

Не используйте Laravel-схему `platform` как `IMPULSE_MYSQL_DATABASE` — там уже есть своя таблица `bots`.

Пример (подставьте своего пользователя, напр. `platform`):

```bash
# от пользователя с правами CREATE (или через панель хостинга)
mysql -u root -p -e "
CREATE DATABASE impulse_trading CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
GRANT ALL PRIVILEGES ON impulse_trading.* TO 'platform'@'localhost';
GRANT ALL PRIVILEGES ON impulse_trading.* TO 'platform'@'%';
FLUSH PRIVILEGES;
"
```

Затем `.env` (из `.env.example`):

```env
IMPULSE_MYSQL_HOST=127.0.0.1
IMPULSE_MYSQL_PORT=3306
IMPULSE_MYSQL_USER=platform
IMPULSE_MYSQL_PASSWORD=…          # пароль существующего user
IMPULSE_MYSQL_DATABASE=impulse_trading
```

Таблицы `bots` / `signals` / `trades` создаёт `BotsRepository` при старте API (`CREATE TABLE IF NOT EXISTS`).

### 2. Python

```bash
cd /home/o/trading-platform
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
.venv/bin/uvicorn impulse_platform.api.app:app --host 127.0.0.1 --port 8090
```

Открыть: http://127.0.0.1:8090/

| URL | Содержание |
|---|---|
| `/` | График: все инструменты + анализ свечей |
| `/bots` | Список ботов |
| `/bots/{id}` | Страница бота (настройки с подсказками, скан, сигналы) |

## Возможности v0.1+

- Impulse evaluator + LVL (M5/M15/M30 MTF) + signal_timing / prev / live-wick
- Bybit public REST + WS kline; feather-архив; continuous scan + occupancy/risk
- Paper lifecycle (SL/TP/max_hold) + DryRun / Bybit demo|live executor
- MySQL: боты, signals, trades; events ring для UI; feather/scan_metrics на диске
- UI: график + LVL price lines, сигналы/prev, позиции/PnL, настройки, Telegram PNG
- Backtest closed-only (`POST /api/bots/{id}/backtest`)
- S15 / PO expiry·payout·OTC — намеренно не портим

## Структура

```
src/impulse_platform/
  impulse/       # config, evaluator, levels, strategy, live_wick
  marketdata/    # Bybit REST pool, WS kline, CandleStore, feather archive
  execution/     # DryRun + BybitExecutor (demo/live)
  trading/       # PaperEngine (open/settle/risk)
  notify/        # Telegram + PNG chart
  scanner.py     # continuous scan + log/events
  api/           # FastAPI
  web/static/    # UI
```
