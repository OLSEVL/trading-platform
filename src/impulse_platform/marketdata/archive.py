"""Feather-архив OHLCV на диске (горячий кэш между рестартами и кругами скана).

Формат: Apache Arrow IPC / Feather v2 через pyarrow.
Путь: `{root}/{timeframe}/{SYMBOL}.feather`

Сканер:
  1) RAM CandleStore
  2) feather (этот модуль)
  3) REST Bybit (полный или инкремент)
  → обратно в RAM + dirty → flush feather в конце круга
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.feather as feather

from impulse_platform.domain import Candle

# Колонки строго фиксированы — проще мержить и читать без pandas.
_SCHEMA = pa.schema(
    [
        ("time", pa.int64()),
        ("open", pa.float64()),
        ("high", pa.float64()),
        ("low", pa.float64()),
        ("close", pa.float64()),
        ("volume", pa.float64()),
    ]
)


def merge_candles(existing: list[Candle], incoming: list[Candle], maxlen: int) -> list[Candle]:
    """Слияние двух серий по time (incoming побеждает); обрезка с хвоста."""
    by_t: dict[int, Candle] = {c.time: c for c in existing}
    for c in incoming:
        by_t[c.time] = c
    merged = sorted(by_t.values(), key=lambda c: c.time)
    if maxlen > 0 and len(merged) > maxlen:
        merged = merged[-maxlen:]
    return merged


class FeatherCandleArchive:
    """Потокобезопасный feather-архив по символам."""

    def __init__(self, root: str | Path, maxlen: int = 2000, history_days: int = 0) -> None:
        self.root = Path(root)
        self.maxlen = int(maxlen)
        # 0 = не режем по календарю (тесты / пока БД не подхватилась).
        self.history_days = int(history_days)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # Символы, изменённые в RAM/скане и ещё не сброшенные на диск.
        self._dirty: set[tuple[str, str]] = set()

    def _path(self, symbol: str, timeframe: str) -> Path:
        # Каталог на TF, чтобы не мешать 1m и 5m одного символа.
        tf = str(timeframe)
        d = self.root / tf
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{symbol.upper()}.feather"

    def load(
        self,
        symbol: str,
        timeframe: str,
        limit: int | None = None,
        before: int = 0,
    ) -> list[Candle]:
        """Читает серию с диска. Нет файла / битый → [].

        limit/before режут хвост ДО создания Candle — график не разворачивает весь M1-файл.
        """
        path = self._path(symbol, timeframe)
        if not path.is_file():
            return []
        try:
            table = feather.read_table(path)
        except Exception:  # noqa: BLE001
            return []
        n = table.num_rows
        if n == 0:
            return []
        times = table.column("time").to_pylist()
        end = n
        before_i = int(before or 0)
        if before_i > 0:
            end = 0
            for i in range(n - 1, -1, -1):
                if int(times[i]) < before_i:
                    end = i + 1
                    break
            if end == 0:
                return []
        start = 0
        if limit is not None:
            start = max(0, end - int(limit))
        # В Candle только окно — не 43k OHLC.
        win = table.slice(start, end - start)
        times_s = times[start:end]
        opens = win.column("open").to_pylist()
        highs = win.column("high").to_pylist()
        lows = win.column("low").to_pylist()
        closes = win.column("close").to_pylist()
        if "volume" in win.column_names:
            vols = win.column("volume").to_pylist()
        else:
            vols = [0.0] * len(times_s)
        return [
            Candle(
                time=int(t),
                open=float(o),
                high=float(h),
                low=float(lo),
                close=float(c),
                volume=float(v or 0.0),
            )
            for t, o, h, lo, c, v in zip(times_s, opens, highs, lows, closes, vols, strict=False)
        ]

    def save(self, symbol: str, timeframe: str, candles: list[Candle]) -> None:
        """Полная перезапись файла (после merge снаружи). Обрезка — archive maxlen, не RAM."""
        if not candles:
            return
        days = int(self.history_days or 0)
        if days > 0:
            cut = int(time.time()) - days * 86400
            candles = [c for c in candles if int(c.time) >= cut]
            if not candles:
                return
        trimmed = candles[-self.maxlen :] if self.maxlen > 0 else candles
        table = pa.Table.from_pydict(
            {
                "time": [int(c.time) for c in trimmed],
                "open": [float(c.open) for c in trimmed],
                "high": [float(c.high) for c in trimmed],
                "low": [float(c.low) for c in trimmed],
                "close": [float(c.close) for c in trimmed],
                "volume": [float(c.volume) for c in trimmed],
            },
            schema=_SCHEMA,
        )
        path = self._path(symbol, timeframe)
        # Пишем во временный файл рядом, затем replace — меньше шансов битого feather
        # при kill -9 посреди записи.
        tmp = path.with_suffix(".feather.tmp")
        with self._lock:
            feather.write_feather(table, tmp, compression="lz4")
            tmp.replace(path)
            self._dirty.discard((symbol.upper(), str(timeframe)))

    def mark_dirty(self, symbol: str, timeframe: str) -> None:
        with self._lock:
            self._dirty.add((symbol.upper(), str(timeframe)))

    def dirty_keys(self) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._dirty)

    def flush_from_store(self, store, keys: list[tuple[str, str]] | None = None) -> int:
        """
        Сбрасывает dirty (или явный список) из CandleStore на диск.
        Мержит с уже лежащим feather — иначе скан (RAM 2000) стёр бы хвост бэктеста.
        """
        to_flush = keys if keys is not None else self.dirty_keys()
        written = 0
        from impulse_platform.marketdata.m1_book import closed_for_archive

        for symbol, timeframe in to_flush:
            series = store.get_series(symbol, timeframe)
            # Формирующаяся M1 в файл не пишется: на диске только закрытые минуты.
            series = closed_for_archive(series, timeframe)
            if not series:
                continue
            try:
                disk = self.load(symbol, timeframe)
                merged = merge_candles(disk, series, self.maxlen)
                self.save(symbol, timeframe, merged)
                written += 1
            except Exception:  # noqa: BLE001
                # Не валим скан из‑за I/O; следующий круг попробует снова.
                self.mark_dirty(symbol, timeframe)
        return written
