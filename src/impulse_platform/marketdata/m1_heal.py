"""Фоновый догон пропущенных M1. Клик графика этот поток не ждёт.

Сокет пишет только пришедшие минуты. Если между ними дыра или хвост затих,
сюда ставится символ. REST забирает только окно дыры и вливает его в ту же
очередь M1 и в feather. Пока дыры нет, запроса на Bybit нет.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Any

from impulse_platform.marketdata.m1_book import HEAL_LOOKBACK, heal_window


class M1Healer:
    """Очередь символов и несколько воркеров. Повторный символ не копится."""

    def __init__(self, store: Any, bybit: Any, archive: Any, cache: Any, workers: int = 2) -> None:
        self.store = store
        self.bybit = bybit
        self.archive = archive
        self.cache = cache
        self._workers = max(1, int(workers))
        self._q: queue.Queue[str] = queue.Queue()
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        if self._threads:
            return
        self._stop.clear()
        for i in range(self._workers):
            t = threading.Thread(target=self._loop, name=f"m1-heal-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()

    def schedule(self, symbols: list[str]) -> None:
        """Поставить пары в очередь. Уже стоящие в ней второй раз не добавляются."""
        for raw in symbols:
            sym = str(raw or "").upper()
            if not sym:
                continue
            with self._lock:
                if sym in self._pending:
                    continue
                self._pending.add(sym)
            self._q.put(sym)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                sym = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._heal_one(sym)
            except Exception:  # noqa: BLE001
                pass
            finally:
                with self._lock:
                    self._pending.discard(sym)

    def _heal_one(self, symbol: str) -> None:
        """Один символ: RAM-проверка хвоста, REST только если окно дыры непустое."""
        series = self.store.get_series(symbol, "1", limit=HEAL_LOOKBACK)
        times = [int(c.time) for c in series]
        window = heal_window(times, int(time.time()))
        if window is None:
            return
        from_ts, to_ts = window
        span = max(1, (to_ts - from_ts) // 60 + 2)
        from impulse_platform.backtest.data import fetch_klines_range

        bars = fetch_klines_range(
            self.bybit,
            symbol,
            "1",
            from_ts=from_ts,
            to_ts=to_ts,
            max_bars=min(HEAL_LOOKBACK, span),
        )
        if not bars:
            return
        self.store.merge_series(symbol, "1", bars)
        # Снимок графика мог быть дырявым — следующий клик соберёт уже слитый хвост.
        if self.cache is not None:
            try:
                self.cache.invalidate(symbol, "1")
            except Exception:  # noqa: BLE001
                pass
        if self.archive is not None:
            try:
                self.archive.mark_dirty(symbol, "1")
            except Exception:  # noqa: BLE001
                pass
