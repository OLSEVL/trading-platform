# Impulse Platform (Bybit)

Своя платформа под **Impulse LVL** для Bybit: dry-run / demo / live, страница бота с графиком и списком сканируемых инструментов.

Сигнальное ядро — порт логики из `/home/o/platform` (`ImpulseLvl1min*`) и `docs_need_release/1min`.  
CALL/PUT заменены на **long/short**; выход — SL/TP + `max_hold_bars`.  
Исполнение: `DryRunExecutor` + **`BybitExecutor`** (Bybit demo и live private API) в `execution/bybit.py`; без ключей `place_market` падает с `RuntimeError`, paper/dry-run ключи не требуют.

## Быстрый старт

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
- SQLite: боты, signals, trades; events ring для UI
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
