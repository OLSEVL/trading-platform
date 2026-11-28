"""Тесты feather-архива, merge и свежести серии (без живого Bybit)."""

from __future__ import annotations

import time
from pathlib import Path

from impulse_platform.domain import Candle
from impulse_platform.marketdata.archive import FeatherCandleArchive, merge_candles
from impulse_platform.marketdata.store import CandleStore
from impulse_platform.scanner import BotScannerManager, _timeframe_seconds


def _bars(n: int, start: int = 1_700_000_000, step: int = 60) -> list[Candle]:
    out: list[Candle] = []
    for i in range(n):
        t = start + i * step
        out.append(Candle(time=t, open=1.0, high=1.1, low=0.9, close=1.05, volume=10.0 + i))
    return out


def test_merge_candles_prefers_incoming_and_trims():
    a = _bars(5, start=1000)
    b = [
        Candle(time=1000 + 3 * 60, open=2, high=2, low=2, close=2, volume=99),
        Candle(time=1000 + 5 * 60, open=3, high=3, low=3, close=3, volume=1),
    ]
    m = merge_candles(a, b, maxlen=4)
    assert len(m) == 4
    # Последние 4 по времени; бар t=1000+180 перезаписан close=2
    by_t = {c.time: c for c in m}
    assert by_t[1000 + 3 * 60].close == 2.0
    assert max(by_t) == 1000 + 5 * 60


def test_save_drops_bars_older_than_history_days(tmp_path: Path):
    arch = FeatherCandleArchive(tmp_path, maxlen=5000, history_days=2)
    now = int(time.time())
    old = _bars(10, start=now - 10 * 86400)
    fresh = _bars(5, start=now - 3 * 3600)
    arch.save("BTCUSDT", "1", old + fresh)
    loaded = arch.load("BTCUSDT", "1")
    assert len(loaded) == 5
    assert loaded[0].time >= now - 2 * 86400


def test_feather_roundtrip(tmp_path: Path):
    arch = FeatherCandleArchive(tmp_path, maxlen=100)
    series = _bars(40)
    arch.save("BTCUSDT", "1", series)
    loaded = arch.load("BTCUSDT", "1")
    assert len(loaded) == 40
    assert loaded[0].time == series[0].time
    assert loaded[-1].close == series[-1].close
    assert loaded[-1].volume == series[-1].volume


def test_archive_flush_from_store(tmp_path: Path):
    store = CandleStore(maxlen=200)
    arch = FeatherCandleArchive(tmp_path, maxlen=200)
    store.set_series("ETHUSDT", "1", _bars(60))
    arch.mark_dirty("ETHUSDT", "1")
    n = arch.flush_from_store(store)
    assert n == 1
    assert arch.load("ETHUSDT", "1", limit=10)[-1].time == store.last_time("ETHUSDT", "1")


def test_flush_keeps_older_disk_bars(tmp_path: Path):
    """RAM-хвост не должен стирать более длинную историю на диске."""
    store = CandleStore(maxlen=20)
    arch = FeatherCandleArchive(tmp_path, maxlen=200)
    old = _bars(80, start=1_700_000_000)
    arch.save("BTCUSDT", "1", old)
    # В RAM только последние 20 баров (как после скана)
    store.set_series("BTCUSDT", "1", old[-20:])
    arch.mark_dirty("BTCUSDT", "1")
    arch.flush_from_store(store)
    loaded = arch.load("BTCUSDT", "1")
    assert len(loaded) == 80
    assert loaded[0].time == old[0].time
    assert loaded[-1].time == old[-1].time


def test_store_merge_and_age():
    store = CandleStore(maxlen=100)
    store.set_series("SOLUSDT", "1", _bars(20))
    assert store.last_time("SOLUSDT", "1") == 1_700_000_000 + 19 * 60
    extra = _bars(3, start=1_700_000_000 + 18 * 60)
    merged = store.merge_series("SOLUSDT", "1", extra)
    assert len(merged) == 21  # 0..19 + новый 20-й (start+18*60 overlaps 2)
    age = store.age_sec("SOLUSDT", "1")
    assert age is not None and age < 2.0


def test_timeframe_seconds():
    assert _timeframe_seconds("1") == 60
    assert _timeframe_seconds("5") == 300
    assert _timeframe_seconds("D") == 86400


def test_scanner_is_fresh_uses_bar_time_not_touch():
    """Feather, загруженный сейчас, но со старым last bar — НЕ fresh."""
    mgr = BotScannerManager(repo=None, bybit=None, candles=CandleStore())
    now = int(time.time())
    # Последний бар час назад → не fresh (порог ~2.5 мин на TF=1)
    old = _bars(100, start=now - 3600 - 99 * 60)
    assert old[-1].time == now - 3600
    assert mgr._is_fresh(old, "1", need=50) is False
    # Последний бар ≈ сейчас → fresh
    recent = _bars(100, start=now - 99 * 60)
    assert mgr._is_fresh(recent, "1", need=50) is True
