"""M1 — единственный хранимый ряд: закрытые бары, сложение ТФ, окно догона."""

import time

from impulse_platform.domain import Candle
from impulse_platform.marketdata.m1_book import (
    aggregate_candles,
    aggregate_rows,
    closed_for_archive,
    heal_window,
)


def _m1(n: int, start: int = 1_700_000_000) -> list[Candle]:
    start = (start // 60) * 60
    return [
        Candle(time=start + i * 60, open=1, high=2, low=0.5, close=1.5, volume=1)
        for i in range(n)
    ]


def test_closed_bar_stays_forming_bar_dropped():
    series = _m1(3)
    # «Сейчас» внутри последней минуты — её на диск не пишем.
    now = series[-1].time + 10
    kept = closed_for_archive(series, "1", now=now)
    assert [c.time for c in kept] == [c.time for c in series[:-1]]
    # Минута уже закрылась — бар остаётся.
    later = series[-1].time + 60
    assert closed_for_archive(series, "1", now=later) == series


def test_aggregate_five_minutes_from_m1():
    rows = aggregate_rows(_m1(10), 300)
    assert 2 <= len(rows) <= 3
    assert sum(r["volume"] for r in rows) == 10
    candles = aggregate_candles(_m1(10), 300)
    assert all(c.time % 300 == 0 for c in candles)
    assert candles[-1].close == 1.5


def test_heal_window_finds_hole_and_stale_tail():
    base = (int(time.time()) // 60) * 60 - 10 * 60
    times = [base + i * 60 for i in range(6)]
    # Минута 3 пропущена.
    gappy = times[:3] + times[4:]
    window = heal_window(gappy, now=times[-1] + 10)
    assert window is not None
    assert window[0] == times[2] + 60
    assert window[1] == times[4]
    whole = heal_window(times, now=times[-1] + 10)
    assert whole is None
    stale = heal_window(times, now=times[-1] + 300)
    assert stale is not None
    assert stale[0] == times[-1] + 60


def test_aggregate_8000_m1_is_cheap():
    """Сложение 8000 M1 в 5m — путь графика старшего ТФ, не клика по 1m."""
    series = _m1(8000)
    aggregate_rows(series[:30], 300)
    t0 = time.perf_counter()
    out = aggregate_rows(series, 300)
    elapsed = time.perf_counter() - t0
    assert 1600 <= len(out) <= 1601
    assert elapsed < 0.08
