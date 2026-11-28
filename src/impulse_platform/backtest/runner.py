"""Сборка analyze-fn по стратегии бота + прогон списка пар.

Параллелизм:
  - загрузка свечей — ThreadPool (I/O, feather/REST);
  - replay/analyze — ProcessPool (CPU). ThreadPool на Strong Level почти
    не масштабируется из‑за GIL: 8 воркеров ≈ 1 ядро.
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from typing import Any, Callable

from impulse_platform.backtest.engine import build_summary, replay_bars
from impulse_platform.domain import BotRecord, BotRiskSettings
from impulse_platform.impulse import config as cfg
from impulse_platform.impulse.config import merge_impulse_config
from impulse_platform.impulse.strategy import analyze_symbol
from impulse_platform.strategies.strong_level import analyze_strong_level
from impulse_platform.strategies.strong_trend_telegram import analyze_strong_trend_telegram


def timeframe_seconds(tf: str) -> int:
    t = str(tf).strip().upper()
    if t.isdigit():
        return max(60, int(t) * 60)
    return {"D": 86400, "W": 604800, "M": 2592000}.get(t, 60)


def default_workers() -> int:
    """CPU-воркеры для ProcessPool (не путать с I/O-потоками загрузки)."""
    cpu = os.cpu_count() or 4
    # Оставляем запас под impulse-api / UI; слишком много процессов → swap.
    return max(2, min(cpu - 1, 6))


def _pool_mode() -> str:
    """process (по умолчанию) | thread.

    ProcessPool нельзя поднять из daemon-потока (BacktestManager в API) —
    Python запрещает дочерние процессы у daemon; тогда fallback на threads.
    Скрипты из CLI (main thread) получают настоящий параллелизм по CPU.
    """
    forced = (os.environ.get("IMPULSE_BT_POOL") or "").strip().lower()
    if forced in ("process", "thread"):
        return forced
    if threading.current_thread().daemon:
        return "thread"
    return "process"


def make_analyze(bot: BotRecord) -> tuple[Callable[..., dict[str, Any]], int, int]:
    """(analyze_fn, warmup bars, lookback bars)."""
    strategy = str(getattr(bot.settings, "strategy", None) or "impulse")
    if strategy == "strong_trend_telegram":
        st = dict(bot.settings.strong_trend_telegram or {})
        warmup = max(30, int(st.get("streak_len") or 6) + 5)
        lookback = max(warmup, 40)

        def fn(symbol, closed, partial, **kw):
            return analyze_strong_trend_telegram(symbol, closed, partial, cfg=st)

        return fn, warmup, lookback
    if strategy == "strong_level":
        sl = dict(bot.settings.strong_level or {})
        # analyze_strong_level молча выходит при len(closed) < min_closed_bars (200)
        # и DGT S/R смотрит 360 баров. lookback=160 давал completed с 0 сделок.
        min_bars = max(200, int(sl.get("min_closed_bars") or 200))
        warmup = max(min_bars, 400)
        lookback = warmup

        def fn(symbol, closed, partial, **kw):
            return analyze_strong_level(symbol, closed, partial, mtf=kw.get("mtf") or {}, cfg=sl)

        return fn, warmup, lookback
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
    warmup = cfg.history_period(impulse_cfg) + 5
    lookback = warmup + 20

    def fn(symbol, closed, partial, **kw):
        return analyze_symbol(
            symbol, closed, partial, impulse_cfg, mtf=kw.get("mtf") or {}, bot_id=bot.id
        )

    return fn, warmup, lookback


def _settings_blob(bot: BotRecord) -> dict[str, Any]:
    """Сериализуемые настройки для ProcessPool (без живых сокетов/репо)."""
    s = bot.settings
    return {
        "id": bot.id,
        "strategy": str(getattr(s, "strategy", None) or "impulse"),
        "timeframe": str(s.timeframe or "1"),
        "entry_side_mode": s.entry_side_mode.value,
        "lvl_filter": bool(s.lvl_filter),
        "max_enabled": bool(s.max_enabled),
        "impulse": dict(s.impulse or {}),
        "strong_level": dict(s.strong_level or {}),
        "strong_trend_telegram": dict(s.strong_trend_telegram or {}),
        "risk": s.risk.model_dump(),
    }


def _analyze_from_blob(blob: dict[str, Any]) -> tuple[Callable[..., dict[str, Any]], int, int]:
    """Тот же make_analyze, но из dict — можно вызывать в дочернем процессе."""
    strategy = str(blob.get("strategy") or "impulse")
    if strategy == "strong_trend_telegram":
        st = dict(blob.get("strong_trend_telegram") or {})
        warmup = max(30, int(st.get("streak_len") or 6) + 5)
        lookback = max(warmup, 40)

        def fn(symbol, closed, partial, **kw):
            return analyze_strong_trend_telegram(symbol, closed, partial, cfg=st)

        return fn, warmup, lookback
    if strategy == "strong_level":
        sl = dict(blob.get("strong_level") or {})
        min_bars = max(200, int(sl.get("min_closed_bars") or 200))
        warmup = max(min_bars, 400)
        lookback = warmup

        def fn(symbol, closed, partial, **kw):
            return analyze_strong_level(symbol, closed, partial, mtf=kw.get("mtf") or {}, cfg=sl)

        return fn, warmup, lookback
    impulse_cfg = merge_impulse_config(
        {
            **(blob.get("impulse") or {}),
            "entry_side_mode": blob.get("entry_side_mode") or "continuation",
            "lvl_filter": bool(blob.get("lvl_filter", True)),
            "max_enabled": bool(blob.get("max_enabled", True)),
            "signal_timing": "closed",
            "eval_prev_candle": False,
            "live_candle_wick_signals": False,
        }
    )
    warmup = cfg.history_period(impulse_cfg) + 5
    lookback = warmup + 20
    bot_id = str(blob.get("id") or "")

    def fn(symbol, closed, partial, **kw):
        return analyze_symbol(
            symbol, closed, partial, impulse_cfg, mtf=kw.get("mtf") or {}, bot_id=bot_id
        )

    return fn, warmup, lookback


def _replay_job(job: dict[str, Any]) -> tuple[str, list[dict[str, Any]], str | None]:
    """Точка входа ProcessPool: уже загруженные бары + blob настроек."""
    sym = str(job["symbol"])
    try:
        blob = job["blob"]
        analyze_fn, warmup, lookback = _analyze_from_blob(blob)
        risk = BotRiskSettings(**(blob.get("risk") or {}))
        bars = job["bars"]
        mtf = job.get("mtf") or {}
        bar_sec = int(job["bar_sec"])
        from_ts = int(job["from_ts"])
        to_ts = int(job["to_ts"])

        def _fn(symbol, closed, partial, _mtf=mtf, _base=analyze_fn):
            return _base(symbol, closed, partial, mtf=_mtf)

        trades = replay_bars(
            sym,
            bars,
            analyze_fn=_fn,
            risk=risk,
            bar_seconds=bar_sec,
            from_ts=from_ts,
            to_ts=to_ts,
            warmup=min(warmup, max(2, len(bars) - 2)),
            max_open=int(risk.max_open_trades),
            one_per_symbol=True,
            lookback=lookback,
            should_cancel=None,
        )
        return sym, trades, None
    except Exception as exc:  # noqa: BLE001
        return sym, [], f"{sym}: {exc}"


def run_symbols(
    bot: BotRecord,
    load_bars: Callable[[str, str, int, int], list[dict[str, Any]]],
    *,
    symbols: list[str],
    from_ts: int,
    to_ts: int,
    on_progress: Callable[[float, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    workers: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Прогон пар: preload (threads) → replay (processes по умолчанию)."""
    analyze_fn, warmup, lookback = make_analyze(bot)
    tf = str(bot.settings.timeframe or "1")
    bar_sec = timeframe_seconds(tf)
    risk: BotRiskSettings = bot.settings.risk
    strategy = str(getattr(bot.settings, "strategy", None) or "impulse")
    need_mtf = strategy in ("impulse", "strong_level")
    warmup_sec = warmup * bar_sec
    n = max(1, len(symbols))
    workers = max(1, int(workers if workers is not None else default_workers()))
    # При живом API (сканеры) не плодим процессы сверх разумного — иначе swap.
    workers = min(workers, n, max(1, (os.cpu_count() or 4) - 1))
    errors: list[str] = []
    blob = _settings_blob(bot)
    mode = _pool_mode()

    def load_one(sym: str) -> dict[str, Any] | None:
        if should_cancel and should_cancel():
            return None
        bars = load_bars(sym, tf, from_ts - warmup_sec, to_ts)
        mtf: dict[str, list] = {}
        if need_mtf:
            for tf_need in ("5", "15", "60"):
                try:
                    mtf[tf_need] = load_bars(sym, tf_need, from_ts - warmup_sec * 2, to_ts)
                except Exception:  # noqa: BLE001
                    mtf[tf_need] = []
        return {
            "symbol": sym,
            "bars": bars,
            "mtf": mtf,
            "blob": blob,
            "bar_sec": bar_sec,
            "from_ts": from_ts,
            "to_ts": to_ts,
        }

    # --- 1) Preload свечей (I/O) ---
    jobs: list[dict[str, Any]] = []
    io_workers = min(max(4, workers * 2), n, 16)
    if n == 1 or io_workers == 1:
        for i, sym in enumerate(symbols):
            if should_cancel and should_cancel():
                break
            if on_progress:
                on_progress(10.0 * i / n, f"load {sym}")
            job = load_one(sym)
            if job is not None:
                jobs.append(job)
    else:
        done = 0
        with ThreadPoolExecutor(max_workers=io_workers, thread_name_prefix="bt-io") as pool:
            futs = {pool.submit(load_one, s): s for s in symbols}
            for fut in as_completed(futs):
                if should_cancel and should_cancel():
                    break
                job = fut.result()
                if job is not None:
                    jobs.append(job)
                done += 1
                if on_progress:
                    on_progress(10.0 * done / n, f"load {futs[fut]}")

    if should_cancel and should_cancel():
        return [], build_summary([])

    # --- 2) Replay (CPU) ---
    all_trades: list[dict[str, Any]] = []

    def run_job_inline(job: dict[str, Any]) -> tuple[str, list[dict[str, Any]], str | None]:
        # Thread-режим / workers=1: тот же код пути, что ProcessPool.
        if mode == "thread":
            # Старый путь: analyze_fn из замыкания родителя (чуть меньше pickle).
            sym = str(job["symbol"])
            try:
                bars = job["bars"]
                mtf = job.get("mtf") or {}

                def _fn(symbol, closed, partial, _mtf=mtf, _base=analyze_fn):
                    return _base(symbol, closed, partial, mtf=_mtf)

                trades = replay_bars(
                    sym,
                    bars,
                    analyze_fn=_fn,
                    risk=risk,
                    bar_seconds=bar_sec,
                    from_ts=from_ts,
                    to_ts=to_ts,
                    warmup=min(warmup, max(2, len(bars) - 2)),
                    max_open=int(risk.max_open_trades),
                    one_per_symbol=True,
                    lookback=lookback,
                    should_cancel=should_cancel,
                )
                return sym, trades, None
            except Exception as exc:  # noqa: BLE001
                return sym, [], f"{sym}: {exc}"
        return _replay_job(job)

    if len(jobs) <= 1 or workers == 1 or mode == "thread":
        Pool = ThreadPoolExecutor if mode == "thread" and len(jobs) > 1 and workers > 1 else None
        if Pool is not None:
            done = 0
            with Pool(max_workers=min(workers, len(jobs)), thread_name_prefix="bt") as pool:
                futs = {pool.submit(run_job_inline, j): j["symbol"] for j in jobs}
                for fut in as_completed(futs):
                    if should_cancel and should_cancel():
                        break
                    sym, trades, err = fut.result()
                    if err:
                        errors.append(err)
                    all_trades.extend(trades)
                    done += 1
                    if on_progress:
                        on_progress(10.0 + 90.0 * done / max(1, len(jobs)), sym)
        else:
            for i, job in enumerate(jobs):
                if should_cancel and should_cancel():
                    break
                sym, trades, err = run_job_inline(job)
                if err:
                    errors.append(err)
                all_trades.extend(trades)
                if on_progress:
                    on_progress(10.0 + 90.0 * (i + 1) / max(1, len(jobs)), sym)
    else:
        # ProcessPool: настоящий параллелизм CPU (обход GIL).
        done = 0
        with ProcessPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
            futs = {pool.submit(_replay_job, j): j["symbol"] for j in jobs}
            for fut in as_completed(futs):
                if should_cancel and should_cancel():
                    break
                sym, trades, err = fut.result()
                if err:
                    errors.append(err)
                all_trades.extend(trades)
                done += 1
                if on_progress:
                    on_progress(10.0 + 90.0 * done / max(1, len(jobs)), sym)

    if on_progress:
        on_progress(100.0, "done")
    if errors and not all_trades:
        raise RuntimeError("бэктест: " + "; ".join(errors[:8]))
    return all_trades, build_summary(all_trades)
