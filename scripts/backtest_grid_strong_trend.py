#!/usr/bin/env python3
"""Бэктест-сетка Strong Trend Telegram: streak_len + политика выхода.

Клонирует бота в памяти (MySQL не трогает), гоняет top-N пар за окно истории.
Печатает нетто PnL, gross, комиссию, WR и PF по каждому варианту.

Запуск:
  .venv/bin/python scripts/backtest_grid_strong_trend.py --symbols 40 --hours 24
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from impulse_platform.backtest.data import load_series  # noqa: E402
from impulse_platform.backtest.runner import run_symbols  # noqa: E402
from impulse_platform.domain import BotRecord, BotRiskSettings  # noqa: E402
from impulse_platform.marketdata.archive import FeatherCandleArchive  # noqa: E402
from impulse_platform.marketdata.bybit import BybitMarketData  # noqa: E402
from impulse_platform.marketdata.store import CandleStore  # noqa: E402
from impulse_platform.prefs import apply_to_archive, normalize_platform_settings  # noqa: E402
from impulse_platform.settings import get_settings  # noqa: E402


def _clone(base: BotRecord, st_cfg: dict[str, Any], risk: BotRiskSettings) -> BotRecord:
    settings = base.settings.model_copy(deep=True)
    settings.strong_trend_telegram = {**(settings.strong_trend_telegram or {}), **st_cfg}
    settings.risk = risk
    settings.strategy = "strong_trend_telegram"
    return BotRecord(
        id=base.id,
        settings=settings,
        status="stopped",
        selected_symbol=base.selected_symbol,
        scanned_symbols=list(base.scanned_symbols or []),
    )


def _risk(base: BotRiskSettings, **over: Any) -> BotRiskSettings:
    d = base.model_dump()
    d.update(over)
    return BotRiskSettings(**d)


def _fmt(row: dict[str, Any]) -> str:
    return (
        f"streak={row['streak_len']} {row['strictness']} body>={row['min_body']} "
        f"be={row['be_mode']} act={row['be_act']} trail={row['trail']} "
        f"SL/TP={row['sl']}/{row['tp']}  "
        f"n={row['trades']:<4} WR={row['winrate']}%  "
        f"gross={row['gross']:+.2f} fee={row['fee']:.2f} net={row['net']:+.2f}  "
        f"PF={row['pf']}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Strong Trend Telegram backtest grid")
    ap.add_argument("--bot-id", default="1ad27be6")
    ap.add_argument("--symbols", type=int, default=40)
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--out", default=str(ROOT / "data" / "scan_metrics" / "backtest_grid_strong_trend.json"))
    args = ap.parse_args()

    s = get_settings()
    from impulse_platform.bots_repo import BotsRepository

    repo = BotsRepository.from_settings(s)
    bot = repo.get(args.bot_id)
    if bot is None:
        print(f"bot {args.bot_id} not found", file=sys.stderr)
        return 1

    plat = normalize_platform_settings(repo.get_platform_settings())
    bybit = BybitMarketData()
    store = CandleStore(maxlen=s.candles_maxlen)
    archive = FeatherCandleArchive(
        s.candles_dir,
        maxlen=int(plat["archive_maxlen"]),
        history_days=int(plat["history_days"]),
    )
    apply_to_archive(archive, plat)

    symbols = [str(x).upper() for x in (bot.scanned_symbols or []) if x][: max(5, args.symbols)]
    if not symbols:
        print("no scanned_symbols", file=sys.stderr)
        return 1

    to_ts = int(time.time())
    from_ts = to_ts - max(1, args.hours) * 3600
    cache: dict[tuple[str, str, int, int], list[dict[str, Any]]] = {}

    def load_bars(sym: str, tf: str, a: int, b: int) -> list[dict[str, Any]]:
        key = (sym.upper(), str(tf), int(a), int(b))
        if key in cache:
            return cache[key]
        bars = load_series(
            bybit=bybit, archive=archive, store=store,
            symbol=sym, timeframe=tf, from_ts=a, to_ts=b,
        )
        cache[key] = bars
        return bars

    base_risk = bot.settings.risk
    base_st = dict(bot.settings.strong_trend_telegram or {})
    workers = None if int(args.workers) <= 0 else int(args.workers)

    print(
        f"Strong Trend grid · bot={bot.settings.name} · symbols={len(symbols)} · "
        f"hours={args.hours} · workers={workers or 'auto'}",
        flush=True,
    )
    print(f"symbols: {', '.join(symbols)}", flush=True)

    # Варианты выхода: (be_mode, be_act, trail, sl, tp)
    exit_variants = [
        ("breakeven", 70.0, True, 0.35, 0.55),   # текущий
        ("breakeven", 70.0, False, 0.35, 0.55),  # BE поздний, без трейла
        ("off", 0.0, False, 0.35, 0.55),         # BE выключен
    ]
    trail_variants = [0.2]

    results: list[dict[str, Any]] = []
    # Конфиги входа: текущий бот + вариант из docstring (#16: with_doji, min_body 0.4).
    input_variants = [
        {"streak_len": 5, "candle_strictness": "strict", "min_body_to_range_ratio": 0.0},
        {"streak_len": 6, "candle_strictness": "strict", "min_body_to_range_ratio": 0.0},
        {"streak_len": 5, "candle_strictness": "with_doji", "min_body_to_range_ratio": 0.4},
        {"streak_len": 6, "candle_strictness": "with_doji", "min_body_to_range_ratio": 0.4},
    ]
    for cfg_in in input_variants:
        for i, (be_mode, be_act, trail_on, sl, tp) in enumerate(exit_variants):
            # для последнего варианта прогоняем разные trail
            trails = trail_variants if (i == len(exit_variants) - 1) else [0.2]
            for trail in trails:
                if not trail_on and trail != 0.2:
                    continue
                risk = _risk(
                    base_risk,
                    sl_percent=sl,
                    tp_percent=tp,
                    sl_to_be_mode=be_mode,
                    sl_to_be_activate_pct=be_act,
                    sl_trail_after_be=bool(trail_on),
                    sl_trail_percent=trail,
                )
                st_cfg = {**base_st, **cfg_in}
                clone = _clone(bot, st_cfg, risk)
                t0 = time.perf_counter()
                trades, summary = run_symbols(
                    clone, load_bars, symbols=symbols,
                    from_ts=from_ts, to_ts=to_ts, workers=workers,
                )
                row = {
                    "streak_len": cfg_in["streak_len"],
                    "strictness": cfg_in["candle_strictness"],
                    "min_body": cfg_in["min_body_to_range_ratio"],
                    "be_mode": be_mode,
                    "be_act": be_act,
                    "trail": trail if trail_on else 0.0,
                    "sl": sl,
                    "tp": tp,
                    "trades": summary.get("trades", 0),
                    "winrate": summary.get("winrate"),
                    "gross": summary.get("gross_pnl_usdt", 0.0),
                    "fee": summary.get("fee_usdt", 0.0),
                    "net": summary.get("pnl_usdt", 0.0),
                    "pf": summary.get("profit_factor"),
                    "elapsed_s": round(time.perf_counter() - t0, 1),
                }
                results.append(row)
                print(_fmt(row), flush=True)

    # сортировка по net
    results.sort(key=lambda r: float(r["net"] or -1e9), reverse=True)
    print("\n=== TOP 10 by net ===")
    for r in results[:10]:
        print(_fmt(r))

    args.out = str(args.out)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({
        "bot_id": args.bot_id,
        "bot_name": bot.settings.name,
        "symbols": symbols,
        "from_ts": from_ts,
        "to_ts": to_ts,
        "hours": args.hours,
        "results": results,
        "best": results[0] if results else None,
    }, ensure_ascii=False, indent=2))
    print(f"saved {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
