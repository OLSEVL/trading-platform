"""In-memory кэш linear USDT тикеров (один фид с Bybit → все читатели / WS UI).

Зачем: раньше каждый GET /market/tickers и секундный poll бота били в Bybit REST.
Теперь один фоновый refresh ~1/s пишет сюда; HTTP/WS/scanner читают RAM.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

log = logging.getLogger(__name__)


class TickerCache:
    """Потокобезопасный снимок тикеров + generation для WS push."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: list[dict[str, Any]] = []
        self._by_sym: dict[str, dict[str, Any]] = {}
        self._updated_at: float = 0.0
        self._generation: int = 0

    @property
    def updated_at(self) -> float:
        with self._lock:
            return self._updated_at

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    def replace_all(self, rows: list[dict[str, Any]]) -> int:
        """Полная замена снимка. Возвращает новый generation."""
        cleaned = [dict(r) for r in (rows or []) if r and r.get("symbol")]
        by_sym = {str(r["symbol"]).upper(): r for r in cleaned}
        with self._lock:
            self._rows = cleaned
            self._by_sym = by_sym
            self._updated_at = time.time()
            self._generation += 1
            return self._generation

    def get_all(self) -> list[dict[str, Any]]:
        """Копия списка (уже отсортирован по turnover при ingest)."""
        with self._lock:
            return list(self._rows)

    def get_top(self, n: int) -> list[dict[str, Any]]:
        want = max(1, min(2000, int(n)))
        with self._lock:
            return list(self._rows[:want])

    def get(self, symbol: str) -> dict[str, Any] | None:
        key = (symbol or "").upper()
        with self._lock:
            row = self._by_sym.get(key)
            return dict(row) if row else None

    def snapshot(self) -> tuple[int, float, list[dict[str, Any]]]:
        """(generation, updated_at_unix, rows) для WS fan-out."""
        with self._lock:
            return self._generation, self._updated_at, list(self._rows)


class TickerCacheRefresher:
    """Фон: раз в interval_sec один Bybit REST → cache.replace_all."""

    def __init__(
        self,
        fetch_remote: Callable[[], list[dict[str, Any]]],
        cache: TickerCache,
        *,
        interval_sec: float = 1.0,
    ) -> None:
        self._fetch_remote = fetch_remote
        self.cache = cache
        self.interval_sec = max(0.25, float(interval_sec))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._stats = {"ok": 0, "errors": 0, "last_error": ""}

    def stats(self) -> dict[str, Any]:
        return {
            **self._stats,
            "generation": self.cache.generation,
            "updated_at": self.cache.updated_at,
            "count": len(self.cache.get_all()),
            "alive": bool(self._thread and self._thread.is_alive()),
        }

    def refresh_once(self) -> list[dict[str, Any]]:
        """Синхронный ingest (старт lifespan / cold miss)."""
        rows = self._fetch_remote()
        self.cache.replace_all(rows)
        self._stats["ok"] += 1
        self._stats["last_error"] = ""
        return rows

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        # Первый снимок до accept трафика — UI не ловит пустой кэш.
        try:
            self.refresh_once()
        except Exception as exc:  # noqa: BLE001
            self._stats["errors"] += 1
            self._stats["last_error"] = str(exc)
            log.warning("ticker cache bootstrap failed: %s", exc)
        self._thread = threading.Thread(
            target=self._loop,
            name="ticker-cache-refresh",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=3.0)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_sec):
            try:
                self.refresh_once()
            except Exception as exc:  # noqa: BLE001
                self._stats["errors"] += 1
                self._stats["last_error"] = str(exc)
                log.warning("ticker cache refresh failed: %s", exc)
