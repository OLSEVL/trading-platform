"""Локальное покрытие свечей — без REST."""

from __future__ import annotations

from impulse_platform.backtest import data as bt_data
from impulse_platform.backtest.data import load_series
from impulse_platform.domain import Candle


class _FakeStore:
    def __init__(self, candles):
        self.candles = candles

    def get_series(self, symbol, timeframe):
        return self.candles


class _BoomBybit:
    def fetch_klines(self, *a, **k):
        raise AssertionError("REST не должен вызываться при полном локальном покрытии")


def test_load_series_skips_rest_when_local_covers():
    bt_data._rested.clear()
    now = 1_700_100_000
    candles = [
        Candle(time=now + i * 60, open=1, high=1.1, low=0.9, close=1.05, volume=1)
        for i in range(100)
    ]
    out = load_series(
        bybit=_BoomBybit(),
        archive=None,
        store=_FakeStore(candles),
        symbol="BTCUSDT",
        timeframe="1",
        from_ts=now,
        to_ts=now + 99 * 60,
    )
    assert len(out) == 100
    assert out[0]["time"] == now


class _MemArchive:
    def __init__(self):
        self.saved: list = []

    def load(self, symbol, timeframe, limit=None):
        return self.saved

    def save(self, symbol, timeframe, candles):
        self.saved = list(candles)


class _RangeBybit:
    def fetch_klines(self, symbol, interval="1", limit=200, category="linear", start_ms=None, end_ms=None):
        start = int((start_ms or 0) // 1000)
        end = int((end_ms or start_ms or 0) // 1000)
        out = []
        t = start
        while t <= end and len(out) < min(limit, 1000):
            out.append(
                Candle(time=t, open=1, high=1.1, low=0.9, close=1.05, volume=1)
            )
            t += 60
        return out


def test_load_series_persists_rest_into_archive():
    bt_data._rested.clear()
    now = 1_700_100_000
    arch = _MemArchive()
    out = load_series(
        bybit=_RangeBybit(),
        archive=arch,
        store=_FakeStore([]),
        symbol="BTCUSDT",
        timeframe="1",
        from_ts=now,
        to_ts=now + 9 * 60,
    )
    assert len(out) == 10
    assert len(arch.saved) == 10
    # Повтор без Bybit — берём с диска.
    out2 = load_series(
        bybit=_BoomBybit(),
        archive=arch,
        store=_FakeStore([]),
        symbol="BTCUSDT",
        timeframe="1",
        from_ts=now,
        to_ts=now + 9 * 60,
    )
    assert len(out2) == 10


class _CountBybit:
    def __init__(self):
        self.n = 0

    def fetch_klines(self, *a, **k):
        self.n += 1
        return _RangeBybit().fetch_klines(*a, **k)


def test_second_load_does_not_call_bybit_even_if_window_longer():
    """Файл уже есть → повторный прогон без REST, даже если окно шире."""
    bt_data._rested.clear()
    now = 1_800_000_000
    arch = _MemArchive()
    arch.saved = [
        Candle(time=now + i * 60, open=1, high=1, low=1, close=1, volume=1) for i in range(10)
    ]
    boom = _BoomBybit()
    out = load_series(
        bybit=boom,
        archive=arch,
        store=_FakeStore([]),
        symbol="ETHUSDT",
        timeframe="1",
        from_ts=now,
        to_ts=now + 99 * 60,
    )
    assert len(out) == 10


def test_empty_local_rests_once_then_local():
    bt_data._rested.clear()
    now = 1_800_100_000
    arch = _MemArchive()
    bybit = _CountBybit()
    a = load_series(
        bybit=bybit,
        archive=arch,
        store=_FakeStore([]),
        symbol="SOLUSDT",
        timeframe="5",
        from_ts=now,
        to_ts=now + 9 * 60,
    )
    n1 = bybit.n
    assert n1 >= 1
    assert a
    b = load_series(
        bybit=bybit,
        archive=arch,
        store=_FakeStore([]),
        symbol="SOLUSDT",
        timeframe="5",
        from_ts=now,
        to_ts=now + 9 * 60,
    )
    assert bybit.n == n1
    assert len(b) == len(a)


def test_ensure_history_backfills_when_local_is_short():
    """График: короткий feather → REST догоняет окно days, пишет на диск."""
    import time as _t

    from impulse_platform.backtest.data import ensure_history

    now = int(_t.time())
    arch = _MemArchive()
    arch.saved = [
        Candle(time=now - i * 60, open=1, high=1, low=1, close=1, volume=1)
        for i in range(80)
    ]
    bybit = _CountBybit()
    out = ensure_history(
        bybit=bybit,
        archive=arch,
        store=_FakeStore([]),
        symbol="TUTUSDT",
        timeframe="1",
        days=1,
        max_bars=2000,
    )
    assert bybit.n >= 1
    assert len(out) > 80
    assert len(arch.saved) > 80


def test_ensure_history_skips_rest_when_window_full():
    """Полные 24ч M1 локально — Bybit не трогаем."""
    import time as _t

    from impulse_platform.backtest.data import ensure_history

    now = int(_t.time())
    arch = _MemArchive()
    arch.saved = [
        Candle(time=now - i * 60, open=1, high=1, low=1, close=1, volume=1)
        for i in range(1500)
    ]
    boom = _BoomBybit()
    out = ensure_history(
        bybit=boom,
        archive=arch,
        store=_FakeStore([]),
        symbol="ETHUSDT",
        timeframe="1",
        days=1,
        max_bars=2000,
    )
    assert 1400 <= len(out) <= 1500
