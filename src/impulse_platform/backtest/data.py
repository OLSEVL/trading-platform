"""История свечей для бэктеста: feather на диске; Bybit только если файла ещё нет."""

from __future__ import annotations

import threading
import time
from typing import Any

from impulse_platform.domain import Candle

# Один REST на (symbol, tf) на процесс — параллельные воркеры не долбят Bybit повторно.
_rest_locks: dict[tuple[str, str], threading.Lock] = {}
_rest_locks_guard = threading.Lock()
_rested: set[tuple[str, str]] = set()


def tf_seconds(tf: str) -> int:
    t = str(tf).strip().upper()
    if t.isdigit():
        return max(60, int(t) * 60)
    return {"D": 86400, "W": 604800, "M": 2592000}.get(t, 60)


def _c_dict(c: Any) -> dict[str, Any]:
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


def _key_lock(symbol: str, timeframe: str) -> threading.Lock:
    k = (symbol.upper(), str(timeframe))
    with _rest_locks_guard:
        lock = _rest_locks.get(k)
        if lock is None:
            lock = threading.Lock()
            _rest_locks[k] = lock
        return lock


def fetch_klines_range(
    bybit,
    symbol: str,
    interval: str,
    *,
    from_ts: int,
    to_ts: int,
    max_bars: int = 15000,
) -> list[Candle]:
    """Пагинация Bybit kline (лимит 1000) от to_ts назад до from_ts."""
    symbol = symbol.upper()
    out: dict[int, Candle] = {}
    end_ms = int(to_ts) * 1000
    start_ms = int(from_ts) * 1000
    prev_oldest: int | None = None
    for _ in range(60):  # 60×1000 ≥ 30 суток M1 (43200)
        batch = bybit.fetch_klines(
            symbol,
            interval=str(interval),
            limit=1000,
            start_ms=start_ms,
            end_ms=end_ms,
        )
        if not batch:
            break
        for c in batch:
            out[int(c.time)] = c
        oldest = min(int(c.time) for c in batch)
        if oldest <= from_ts or len(out) >= max_bars:
            break
        # Тот же хвост — дальше пагинация не сдвинется.
        if prev_oldest is not None and oldest >= prev_oldest:
            break
        prev_oldest = oldest
        end_ms = oldest * 1000 - 1
        if end_ms <= start_ms:
            break
    candles = [out[t] for t in sorted(out)]
    return [c for c in candles if from_ts <= int(c.time) <= to_ts][-max_bars:]


def _collect_local(archive, store, symbol: str, timeframe: str) -> tuple[dict[int, Candle], bool]:
    by_t: dict[int, Candle] = {}
    had_disk = False
    if store is not None:
        try:
            for c in store.get_series(symbol, str(timeframe)) or []:
                by_t[int(c.time)] = c
        except Exception:  # noqa: BLE001
            pass
    if archive is not None:
        try:
            disk = archive.load(symbol, str(timeframe), limit=None) or []
            if disk:
                had_disk = True
            for c in disk:
                by_t[int(c.time)] = c
        except Exception:  # noqa: BLE001
            pass
    return by_t, had_disk


def _persist(archive, by_t: dict[int, Candle], symbol: str, timeframe: str) -> None:
    if archive is None or not by_t:
        return
    try:
        archive.save(symbol, str(timeframe), [by_t[t] for t in sorted(by_t)])
    except Exception:  # noqa: BLE001
        pass


def load_series(
    *,
    bybit,
    archive,
    store,
    symbol: str,
    timeframe: str,
    from_ts: int,
    to_ts: int,
    max_bars: int = 15000,
) -> list[dict[str, Any]]:
    """Локально (RAM + feather). Bybit — только если в окне нет ни одного бара.

    После первой загрузки файл на диске; повторные прогоны REST не вызывают.
    """
    symbol = symbol.upper()
    tf = str(timeframe)
    key = (symbol, tf)
    lock = _key_lock(symbol, tf)
    with lock:
        by_t, had_disk = _collect_local(archive, store, symbol, tf)
        have = [c for t, c in sorted(by_t.items()) if from_ts <= t <= to_ts]
        # Есть локальные бары в запрошенном окне → никогда не ходим в Bybit.
        if have:
            if archive is not None and not had_disk:
                _persist(archive, by_t, symbol, tf)
            out = [c for t, c in sorted(by_t.items()) if from_ts <= t <= to_ts]
            return [_c_dict(c) for c in out[-max_bars:]]
        # Пусто: один REST на ключ, сразу на диск.
        if bybit is not None and key not in _rested:
            _rested.add(key)
            rest = fetch_klines_range(
                bybit, symbol, tf, from_ts=from_ts, to_ts=to_ts, max_bars=max_bars
            )
            for c in rest:
                by_t[int(c.time)] = c
            _persist(archive, by_t, symbol, tf)
        out = [c for t, c in sorted(by_t.items()) if from_ts <= t <= to_ts]
        return [_c_dict(c) for c in out[-max_bars:]]


def ensure_history(
    *,
    bybit,
    archive,
    store,
    symbol: str,
    timeframe: str,
    days: int | None = None,
    max_bars: int | None = None,
) -> list[Candle]:
    """RAM + feather; если окно короче history_days — догон Bybit и запись в feather.

    Для графика: не останавливаемся на «есть хоть один локальный бар» (как load_series).
    """
    symbol = str(symbol or "").upper()
    tf = str(timeframe)
    days_i = int(days if days is not None else getattr(archive, "history_days", 0) or 30)
    cap = int(max_bars if max_bars is not None else getattr(archive, "maxlen", 0) or 43200)
    now = int(time.time())
    from_ts = now - max(1, days_i) * 86400
    bar = tf_seconds(tf)
    lock = _key_lock(symbol, tf)
    with lock:
        by_t, _had = _collect_local(archive, store, symbol, tf)
        times = sorted(by_t)
        oldest = times[0] if times else None
        newest = times[-1] if times else None
        # Дыра слева (старше history_days) или хвост отстал от live — догон REST.
        need = (
            not times
            or oldest > from_ts + bar * 3
            or newest < now - bar * 5
        )
        if need and bybit is not None:
            rest = fetch_klines_range(
                bybit, symbol, tf, from_ts=from_ts, to_ts=now, max_bars=cap
            )
            for c in rest:
                by_t[int(c.time)] = c
            _persist(archive, by_t, symbol, tf)
            if store is not None:
                tail = [by_t[t] for t in sorted(by_t)][-getattr(store, "maxlen", 2000) :]
                try:
                    store.merge_series(symbol, tf, tail)
                except Exception:  # noqa: BLE001
                    pass
        out = [by_t[t] for t in sorted(by_t) if from_ts <= t <= now]
        return out[-cap:]
