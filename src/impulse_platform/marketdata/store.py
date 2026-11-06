"""In-memory / hot candle store для UI и сканера.

OHLCV архив для бэктеста — файлы feather (позже); сюда только рабочее окно.
"""

from __future__ import annotations

import threading
from collections import defaultdict, deque

from impulse_platform.domain import Candle


class CandleStore:
    def __init__(self, maxlen: int = 2000) -> None:
        self.maxlen = maxlen
        self._data: dict[str, dict[str, deque[Candle]]] = defaultdict(dict)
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

    def symbols(self) -> list[str]:
        with self._lock:
            return sorted(self._data.keys())
