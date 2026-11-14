"""In-memory / hot candle store для UI и сканера.

Долгий OHLCV-архив — feather (`archive.FeatherCandleArchive`);
сюда только рабочее окно + live upserts из Bybit public WS.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from impulse_platform.domain import Candle
from impulse_platform.marketdata.archive import merge_candles


class CandleStore:
    def __init__(self, maxlen: int = 2000) -> None:
        self.maxlen = maxlen
        self._data: dict[str, dict[str, deque[Candle]]] = defaultdict(dict)
        # unix time последнего upsert/set по (symbol, tf) — для «свежести» перед REST
        self._touched: dict[tuple[str, str], float] = {}
        self._lock = threading.RLock()

    def _key(self, symbol: str, timeframe: str) -> tuple[str, str]:
        return symbol.upper(), str(timeframe)

    def set_series(self, symbol: str, timeframe: str, candles: list[Candle]) -> None:
        symbol, timeframe = self._key(symbol, timeframe)
        with self._lock:
            q: deque[Candle] = deque(maxlen=self.maxlen)
            for c in sorted(candles, key=lambda x: x.time):
                q.append(c)
            self._data[symbol][timeframe] = q
            self._touched[(symbol, timeframe)] = time.time()

    def merge_series(self, symbol: str, timeframe: str, candles: list[Candle]) -> list[Candle]:
        """Влить входящие бары в существующую серию (по time), вернуть итог."""
        if not candles:
            return self.get_series(symbol, timeframe)
        existing = self.get_series(symbol, timeframe)
        merged = merge_candles(existing, candles, self.maxlen)
        self.set_series(symbol, timeframe, merged)
        return merged

    def upsert(self, symbol: str, timeframe: str, candle: Candle) -> None:
        symbol, timeframe = self._key(symbol, timeframe)
        with self._lock:
            q = self._data[symbol].get(timeframe)
            if q is None:
                q = deque(maxlen=self.maxlen)
                self._data[symbol][timeframe] = q
            if q and q[-1].time == candle.time:
                q[-1] = candle
            elif q and q[-1].time > candle.time:
                # редкий out-of-order — перезапишем серию точечно
                replaced = False
                for i in range(len(q) - 1, -1, -1):
                    if q[i].time == candle.time:
                        q[i] = candle
                        replaced = True
                        break
                if not replaced:
                    q.append(candle)
            else:
                q.append(candle)
            self._touched[(symbol, timeframe)] = time.time()

    def get_series(self, symbol: str, timeframe: str, limit: int | None = None) -> list[Candle]:
        symbol, timeframe = self._key(symbol, timeframe)
        with self._lock:
            q = self._data.get(symbol, {}).get(timeframe)
            if not q:
                return []
            items = list(q)
        if limit is not None:
            return items[-limit:]
        return items

    def last_time(self, symbol: str, timeframe: str) -> int | None:
        """Unix-sec открытия последнего бара или None."""
        series = self.get_series(symbol, timeframe, limit=1)
        return series[-1].time if series else None

    def age_sec(self, symbol: str, timeframe: str) -> float | None:
        """Секунды с последнего upsert/set; None если серии нет."""
        key = self._key(symbol, timeframe)
        with self._lock:
            ts = self._touched.get(key)
            if ts is None:
                return None
            return max(0.0, time.time() - ts)

    def symbols(self) -> list[str]:
        with self._lock:
            return sorted(self._data.keys())
