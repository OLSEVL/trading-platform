# Impulse Platform (Bybit)

Своя платформа под **Impulse LVL** для Bybit: dry-run / demo / live, страница бота с графиком и списком сканируемых инструментов.

Сигнальное ядро — порт логики из `/home/o/platform` (`ImpulseLvl1min*`) и `docs_need_release/1min`.  
CALL/PUT заменены на **long/short**; выход — SL/TP + `max_hold_bars` (executor live — следующий этап).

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

## Возможности v0.1

- Impulse evaluator + LVL (Python)
- Bybit public REST: klines, tickers, universe top_n
- SQLite: боты и настройки (режим dry/demo/live, universe whitelist)
- UI как в platform: главная=график, отдельно боты, у каждого бота своя страница + подробные hint’ы полей
- Dry-run executor stub

## Структура

```
src/impulse_platform/
  impulse/       # config, evaluator, levels, strategy
  marketdata/    # Bybit REST + CandleStore
  execution/     # DryRun (+ Bybit demo/live later)
  api/           # FastAPI
  web/static/    # UI
```

## Дальше

1. Фоновый scanner (WS kline + шарды)
2. Bybit demo/live execution (`api-demo.bybit.com`)
3. Маркеры LVL-зон на графике
4. Feather-архив свечей для бэктеста
