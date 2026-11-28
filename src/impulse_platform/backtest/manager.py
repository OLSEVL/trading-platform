"""Фоновый прогон бэктеста (поток на run), без Laravel queue."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from impulse_platform.backtest.data import load_series
from impulse_platform.backtest.runner import run_symbols


class BacktestManager:
    def __init__(self, repo, bybit, archive, store) -> None:
        self.repo = repo
        self.bybit = bybit
        self.archive = archive
        self.store = store
        self._cancel: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def start(self, run_id: str) -> None:
        # Не daemon: иначе ProcessPool в runner (обход GIL) запрещён Python'ом,
        # и Strong Level крутится на потоках ≈ в 1 ядро при «простаивающем» CPU.
        t = threading.Thread(target=self._execute, args=(run_id,), daemon=False, name=f"bt-{run_id}")
        t.start()

    def cancel(self, run_id: str) -> None:
        with self._lock:
            ev = self._cancel.setdefault(run_id, threading.Event())
            ev.set()
        self.repo.update_backtest_run(run_id, status="cancelled")

    def _execute(self, run_id: str) -> None:
        run = self.repo.get_backtest_run(run_id)
        if run is None:
            return
        bot = self.repo.get(run["bot_id"])
        if bot is None:
            self.repo.update_backtest_run(run_id, status="failed", error_text="bot not found")
            return
        with self._lock:
            ev = self._cancel.setdefault(run_id, threading.Event())
        self.repo.update_backtest_run(run_id, status="running", progress_pct=0)
        params = run["params"] or {}
        symbols = [str(s).upper() for s in (params.get("symbols") or []) if s]
        from_ts = int(run["from_ts"])
        to_ts = int(run["to_ts"])

        def load_bars(sym: str, tf: str, a: int, b: int) -> list[dict[str, Any]]:
            return load_series(
                bybit=self.bybit,
                archive=self.archive,
                store=self.store,
                symbol=sym,
                timeframe=tf,
                from_ts=a,
                to_ts=b,
            )

        last_prog = [0.0]

        def on_progress(pct: float, label: str) -> None:
            now = time.monotonic()
            # Не долбить MySQL на каждую пару — иначе UI poll и прогон дерутся за диск.
            if pct < 100 and now - last_prog[0] < 0.4:
                return
            last_prog[0] = now
            p = dict(params)
            p["current_symbol"] = label
            self.repo.update_backtest_run(
                run_id, progress_pct=round(pct, 1), params_json=json.dumps(p)
            )

        try:
            trades, summary = run_symbols(
                bot,
                load_bars,
                symbols=symbols,
                from_ts=from_ts,
                to_ts=to_ts,
                on_progress=on_progress,
                should_cancel=ev.is_set,
            )
            if ev.is_set():
                self.repo.update_backtest_run(run_id, status="cancelled", progress_pct=100)
                return
            self.repo.insert_backtest_trades(run_id, bot.id, trades)
            self.repo.update_backtest_run(
                run_id,
                status="completed",
                progress_pct=100,
                summary=summary,
            )
        except Exception as exc:  # noqa: BLE001
            self.repo.update_backtest_run(
                run_id, status="failed", error_text=str(exc)[:2000]
            )
        finally:
            with self._lock:
                self._cancel.pop(run_id, None)
