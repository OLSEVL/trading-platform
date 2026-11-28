#!/usr/bin/env python3
"""Бэктест-сетка Strong Level на истории (feather/REST).

Не трогает live-настройки бота: клонирует BotRecord в памяти и крутит
min_sources / min_level_strength / block_h1_flat / SL/TP на top-N парах.

Запуск:
  .venv/bin/python scripts/backtest_grid_strong_level.py
  .venv/bin/python scripts/backtest_grid_strong_level.py --symbols 40 --hours 48
"""

from __future__ import annotations

import argparse
import copy
import itertools
import json
import sys
import time
from pathlib import Path
from typing import Any

# Корень репо → src на PYTHONPATH
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from impulse_platform.backtest.data import load_series  # noqa: E402
from impulse_platform.backtest.engine import build_summary  # noqa: E402
from impulse_platform.backtest.runner import run_symbols  # noqa: E402
from impulse_platform.domain import BotRecord, BotRiskSettings  # noqa: E402
from impulse_platform.marketdata.archive import FeatherCandleArchive  # noqa: E402
from impulse_platform.marketdata.bybit import BybitMarketData  # noqa: E402
from impulse_platform.marketdata.store import CandleStore  # noqa: E402
from impulse_platform.prefs import apply_to_archive, normalize_platform_settings  # noqa: E402
from impulse_platform.risk.sizing import stake_to_qty  # noqa: E402
from impulse_platform.settings import get_settings  # noqa: E402


def _resim_risk(
    entries: list[dict[str, Any]],
    bars_m1: dict[str, list[dict[str, Any]]],
    risk: BotRiskSettings,
    *,
    to_ts: int,
) -> list[dict[str, Any]]:
    """Те же входы, другой SL/TP — без повторного analyze (фаза 2 сетки)."""
    sl_pct = float(risk.sl_percent) / 100.0
    tp_pct = float(risk.tp_percent) / 100.0
    out: list[dict[str, Any]] = []
    for e in entries:
        sym = str(e.get("symbol") or "").upper()
        bars = bars_m1.get(sym) or []
        entry = float(e["entry_price"])
        side = e["side"]
        entry_ts = int(e["entry_ts"])
        qty = stake_to_qty(float(risk.stake_usdt), entry, int(risk.leverage))
        if qty <= 0 or not bars:
            continue
        if side == "long":
            sl, tp = entry * (1.0 - sl_pct), entry * (1.0 + tp_pct)
        else:
            sl, tp = entry * (1.0 + sl_pct), entry * (1.0 - tp_pct)
        exit_px = float(bars[-1]["close"])
        exit_ts = int(bars[-1]["time"])
        reason = "end_of_data"
        for bar in bars:
            t = int(bar["time"])
            if t <= entry_ts:
                continue
            if t > to_ts:
                break
            high, low = float(bar["high"]), float(bar["low"])
            if side == "long":
                if low <= sl:
                    exit_px, exit_ts, reason = sl, t, "sl"
                    break
                if high >= tp:
                    exit_px, exit_ts, reason = tp, t, "tp"
                    break
            else:
                if high >= sl:
                    exit_px, exit_ts, reason = sl, t, "sl"
                    break
                if low <= tp:
                    exit_px, exit_ts, reason = tp, t, "tp"
                    break
        pnl = (exit_px - entry) * qty if side == "long" else (entry - exit_px) * qty
        out.append(
            {
                **e,
                "qty": qty,
                "sl": sl,
                "tp": tp,
                "exit_price": exit_px,
                "exit_ts": exit_ts,
                "exit_reason": reason,
                "pnl_usdt": round(pnl, 4),
                "status": "closed",
            }
        )
    return out


def _clone_bot(base: BotRecord, *, sl_cfg: dict[str, Any], risk: BotRiskSettings) -> BotRecord:
    """Глубокая копия бота с подменой strong_level + risk (без записи в MySQL)."""
    settings = base.settings.model_copy(deep=True)
    settings.strong_level = {**(settings.strong_level or {}), **sl_cfg}
    settings.risk = risk
    settings.strategy = "strong_level"
    return BotRecord(
        id=base.id,
        settings=settings,
        status="stopped",
        selected_symbol=base.selected_symbol,
        scanned_symbols=list(base.scanned_symbols or []),
    )


def _fmt(row: dict[str, Any]) -> str:
    return (
        f"src={row['min_sources']} str={row['min_level_strength']:<4} "
        f"h1flat={int(row['block_h1_flat'])} "
        f"SL={row['sl_percent']}/{row['tp_percent']}  "
        f"n={row['trades']:<4} WR={str(row['winrate'])+'%' if row['winrate'] is not None else '—':<7} "
        f"PnL={row['pnl_usdt']:>8.2f}  PF={row['profit_factor'] if row['profit_factor'] is not None else '—'}  "
        f"DD={row['max_drawdown_usdt']:.2f}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Strong Level backtest grid")
    ap.add_argument("--bot-id", default="f900995c", help="id бота Strong Level")
    ap.add_argument("--symbols", type=int, default=12, help="сколько top-пар из scanned")
    ap.add_argument("--hours", type=int, default=24, help="окно истории, часов")
    ap.add_argument(
        "--workers",
        type=int,
        default=0,
        help="CPU-процессов на replay (0 = auto: cpu-1, max 6). Threads почти не ускоряют Strong Level (GIL).",
    )
    ap.add_argument(
        "--out",
        default=str(ROOT / "data" / "scan_metrics" / "backtest_grid_strong_level.json"),
        help="куда сохранить JSON результатов",
    )
    args = ap.parse_args()

    # --- инфраструктура как у BacktestManager (feather + REST + RAM store) ---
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
        print("no scanned_symbols — сначала Start/Scan бота", file=sys.stderr)
        return 1

    now = int(time.time())
    to_ts = now
    from_ts = now - max(1, args.hours) * 3600

    # Кэш свечей: один REST/feather на (sym,tf), дальше сетка только CPU
    cache: dict[tuple[str, str, int, int], list[dict[str, Any]]] = {}

    def load_bars(sym: str, tf: str, a: int, b: int) -> list[dict[str, Any]]:
        key = (sym.upper(), str(tf), int(a), int(b))
        hit = cache.get(key)
        if hit is not None:
            return hit
        bars = load_series(
            bybit=bybit,
            archive=archive,
            store=store,
            symbol=sym,
            timeframe=tf,
            from_ts=a,
            to_ts=b,
        )
        cache[key] = bars
        return bars

    base_sl = dict(bot.settings.strong_level or {})
    base_risk = bot.settings.risk

    # Фаза 1: фильтры входа при текущем SL/TP
    # strength 0 = как в боте сейчас; 68 = дефолт стратегии (см. default_strong_level_cfg)
    filter_grid = list(
        itertools.product(
            [2, 3],  # min_sources
            [0.0, 68.0],  # min_level_strength
            [False, True],  # block_h1_flat
        )
    )
    # Фаза 2: SL/TP на лучших фильтрах
    risk_grid = [
        (0.35, 0.55),  # текущие
        (0.40, 0.80),
        (0.50, 1.00),
        (0.30, 0.90),
    ]

    # 0 → пусть runner.default_workers() сам выберет (process pool)
    workers = None if int(args.workers) <= 0 else int(args.workers)
    print(
        f"Strong Level grid · bot={bot.settings.name} · symbols={len(symbols)} · "
        f"hours={args.hours} · filter_combos={len(filter_grid)} · "
        f"workers={workers or 'auto'} · pool=process"
    )
    print(f"window {from_ts} → {to_ts}  base_sl={base_sl}")
    print(f"symbols: {', '.join(symbols)}", flush=True)

    t0 = time.perf_counter()
    phase1: list[dict[str, Any]] = []
    # Входы лучших фильтров — для быстрой фазы SL/TP без повторного analyze
    entries_by_key: dict[str, list[dict[str, Any]]] = {}

    for i, (src, strength, h1flat) in enumerate(filter_grid, 1):
        sl_cfg = {
            "entry_mode": base_sl.get("entry_mode") or "bounce",
            "min_sources": int(src),
            "min_level_strength": float(strength),
            "block_h1_flat": bool(h1flat),
        }
        risk = BotRiskSettings(
            stake_usdt=float(base_risk.stake_usdt),
            max_open_trades=int(base_risk.max_open_trades),
            daily_loss_usdt=float(base_risk.daily_loss_usdt),
            leverage=int(base_risk.leverage),
            sl_percent=float(base_risk.sl_percent),
            tp_percent=float(base_risk.tp_percent),
        )
        clone = _clone_bot(bot, sl_cfg=sl_cfg, risk=risk)
        t1 = time.perf_counter()
        print(f"[{i}/{len(filter_grid)}] running src={src} str={strength} h1flat={h1flat}…", flush=True)
        trades, summary = run_symbols(
            clone,
            load_bars,
            symbols=symbols,
            from_ts=from_ts,
            to_ts=to_ts,
            workers=workers,
        )
        fkey = f"{src}|{strength}|{int(h1flat)}"
        entries_by_key[fkey] = [
            {
                "symbol": t.get("symbol"),
                "side": t.get("side"),
                "entry_price": t.get("entry_price"),
                "entry_ts": t.get("entry_ts"),
                "strategy_id": t.get("strategy_id"),
                "signal_label": t.get("signal_label"),
            }
            for t in trades
        ]
        row = {
            **sl_cfg,
            "sl_percent": risk.sl_percent,
            "tp_percent": risk.tp_percent,
            "phase": 1,
            **{k: summary.get(k) for k in (
                "trades", "wins", "losses", "draws", "winrate",
                "pnl_usdt", "profit_factor", "max_drawdown_usdt",
            )},
            "elapsed_s": round(time.perf_counter() - t1, 2),
            "_fkey": fkey,
        }
        phase1.append(row)
        print(f"[{i}/{len(filter_grid)}] {_fmt(row)}  ({row['elapsed_s']}s)", flush=True)

    ranked = sorted(
        phase1,
        key=lambda r: (
            float(r.get("pnl_usdt") or -1e9),
            float(r.get("winrate") or 0),
            int(r.get("trades") or 0),
        ),
        reverse=True,
    )
    top_filters = ranked[:3]
    print("\n=== TOP filters (phase1) ===")
    for r in top_filters:
        print(_fmt(r))

    # M1 бары из кэша для resim SL/TP (берём любой ключ tf=1 на символ)
    bars_m1: dict[str, list[dict[str, Any]]] = {}
    for (sym, tf, _a, _b), bars in cache.items():
        if str(tf) == "1" and sym not in bars_m1:
            bars_m1[sym] = bars
        elif str(tf) == "1" and len(bars) > len(bars_m1.get(sym) or []):
            bars_m1[sym] = bars

    phase2: list[dict[str, Any]] = []
    for fr in top_filters:
        fkey = fr["_fkey"]
        entries = entries_by_key.get(fkey) or []
        for sl_p, tp_p in risk_grid:
            if (
                abs(sl_p - float(base_risk.sl_percent)) < 1e-9
                and abs(tp_p - float(base_risk.tp_percent)) < 1e-9
            ):
                phase2.append({**{k: v for k, v in fr.items() if k != "_fkey"}, "phase": 2})
                continue
            risk = BotRiskSettings(
                stake_usdt=float(base_risk.stake_usdt),
                max_open_trades=int(base_risk.max_open_trades),
                daily_loss_usdt=float(base_risk.daily_loss_usdt),
                leverage=int(base_risk.leverage),
                sl_percent=float(sl_p),
                tp_percent=float(tp_p),
            )
            t1 = time.perf_counter()
            trades2 = _resim_risk(entries, bars_m1, risk, to_ts=to_ts)
            summary = build_summary(trades2)
            row = {
                "entry_mode": fr["entry_mode"],
                "min_sources": fr["min_sources"],
                "min_level_strength": fr["min_level_strength"],
                "block_h1_flat": fr["block_h1_flat"],
                "sl_percent": sl_p,
                "tp_percent": tp_p,
                "phase": 2,
                **{k: summary.get(k) for k in (
                    "trades", "wins", "losses", "draws", "winrate",
                    "pnl_usdt", "profit_factor", "max_drawdown_usdt",
                )},
                "elapsed_s": round(time.perf_counter() - t1, 2),
            }
            phase2.append(row)
            print(f"[risk] {_fmt(row)}  ({row['elapsed_s']}s)", flush=True)

    uniq: dict[str, dict[str, Any]] = {}
    for r in phase1 + phase2:
        key = (
            f"{r['min_sources']}|{r['min_level_strength']}|{int(r['block_h1_flat'])}|"
            f"{r['sl_percent']}|{r['tp_percent']}"
        )
        clean = {k: v for k, v in r.items() if k != "_fkey"}
        uniq[key] = clean
    final = sorted(
        uniq.values(),
        key=lambda r: (float(r.get("pnl_usdt") or -1e9), float(r.get("winrate") or 0)),
        reverse=True,
    )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "bot_id": args.bot_id,
        "bot_name": bot.settings.name,
        "symbols": symbols,
        "from_ts": from_ts,
        "to_ts": to_ts,
        "hours": args.hours,
        "baseline_settings": {
            "strong_level": base_sl,
            "risk": base_risk.model_dump(),
        },
        "results": final,
        "best": final[0] if final else None,
        "elapsed_total_s": round(time.perf_counter() - t0, 2),
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))

    print("\n=== BEST overall ===")
    if final:
        print(_fmt(final[0]))
    print(f"saved {out_path}  total {payload['elapsed_total_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
