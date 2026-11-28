"""RAM-кэш серий для графика: не читать feather и не сериализовать 43k баров на каждый клик.

Ключ: (SYMBOL, timeframe). LRU, чтобы не раздувать процесс (одна M1-серия ~ несколько МБ).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any


def bar_seconds(timeframe: str) -> int:
    """Длина бара в секундах. Совпадает с tf_seconds, без импорта бэктеста на горячем пути."""
    t = str(timeframe or "").strip().upper()
    if t.isdigit():
        return max(60, int(t) * 60)
    return {"D": 86400, "W": 604800, "M": 2592000}.get(t, 60)


def is_contiguous(rows: list[dict[str, Any]], bar_sec: int) -> bool:
    """True, если соседние time отличаются ровно на один бар. Дырка — False."""
    if bar_sec <= 0 or len(rows) < 2:
        return True
    prev = int(rows[0]["time"])
    for row in rows[1:]:
        cur = int(row["time"])
        if cur - prev != bar_sec:
            return False
        prev = cur
    return True


def candle_row(c: Any) -> dict[str, Any]:
    """Словарь для JSON/LWC без pydantic model_dump (быстрее на 40k барах)."""
    if isinstance(c, dict):
        return c
    return {
        "time": int(c.time),
        "open": float(c.open),
        "high": float(c.high),
        "low": float(c.low),
        "close": float(c.close),
        "volume": float(getattr(c, "volume", 0) or 0),
    }


class ChartSeriesCache:
    """Потокобезопасный LRU готовых list[dict] для GET /market/candles."""

    def __init__(self, max_entries: int = 12) -> None:
        self.max_entries = max(2, int(max_entries))
        self._lock = threading.Lock()
        self._data: OrderedDict[tuple[str, str], list[dict[str, Any]]] = OrderedDict()

    def get(self, symbol: str, timeframe: str) -> list[dict[str, Any]] | None:
        k = (str(symbol).upper(), str(timeframe))
        with self._lock:
            rows = self._data.get(k)
            if rows is None:
                return None
            self._data.move_to_end(k)
            return rows

    def put(self, symbol: str, timeframe: str, rows: list[dict[str, Any]]) -> None:
        k = (str(symbol).upper(), str(timeframe))
        with self._lock:
            self._data[k] = rows
            self._data.move_to_end(k)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def invalidate(self, symbol: str, timeframe: str) -> None:
        k = (str(symbol).upper(), str(timeframe))
        with self._lock:
            self._data.pop(k, None)

    def note_bar(self, symbol: str, timeframe: str, row: dict[str, Any], bar_sec: int) -> str:
        """Дописать бар в уже лежащий хвост. Тот же time — замена последней свечи.

        Скачок времени больше одного бара — снимок выбрасываем и возвращаем "gap":
        фоновый догон M1 закроет пропуск, клик этот снимок больше не увидит.
        Пустой ключ не создаём: иначе один тик закроет чтение файла.
        """
        k = (str(symbol).upper(), str(timeframe))
        try:
            t = int(row["time"])
        except (KeyError, TypeError, ValueError):
            return "skip"
        with self._lock:
            rows = self._data.get(k)
            if not rows:
                return "miss"
            last = int(rows[-1]["time"])
            if t == last:
                rows[-1] = row
                return "replace"
            if bar_sec > 0 and t == last + bar_sec:
                rows.append(row)
                if len(rows) > 500:
                    del rows[: len(rows) - 500]
                return "append"
            self._data.pop(k, None)
            return "gap"
