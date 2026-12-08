"""PNG карточки стартует с той же минуты, что зона на графике бота."""

from __future__ import annotations

import time
from types import SimpleNamespace

from impulse_platform.trading.card_presenter import (
    build_thumb_data_uri,
    chart_entry_bar_time,
)


def test_chart_anchor_is_entry_ts_minute_not_signal_bar():
    # MAGICUSDT-подобный разрыв: сигнал 19:08, открытие 19:22:12.
    trade = SimpleNamespace(entry_ts=1_796_750_532, entry_bar_time=1_796_749_680)
    assert chart_entry_bar_time(trade) == (1_796_750_532 // 60) * 60
    assert chart_entry_bar_time(trade) != trade.entry_bar_time


def test_missing_entry_ts_falls_back_to_signal_bar():
    trade = SimpleNamespace(entry_ts=0, entry_bar_time=1_700_000_000)
    assert chart_entry_bar_time(trade) == 1_700_000_000


def test_thumb_passes_entry_ts_minute_to_png(monkeypatch):
    seen: dict = {}

    def fake(candles, signal, **kw):
        seen["entry_time"] = kw.get("entry_time")
        seen["signal_ts"] = int(signal.signal_timestamp)
        seen["first"] = int(candles[0]["time"])
        seen["n"] = len(candles)
        return b"\x89PNG"

    monkeypatch.setattr(
        "impulse_platform.trading.card_presenter.render_chart_png",
        fake,
    )
    ets = 1_796_750_532
    ebt = 1_796_749_680
    anchor = (ets // 60) * 60
    candles = [
        {"time": anchor - i * 60, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}
        for i in range(40, -5, -1)
    ]
    trade = SimpleNamespace(
        entry_ts=ets,
        entry_bar_time=ebt,
        entry_price=1.25,
        side="long",
        strategy_id="rdn_structure",
        signal_label="struct",
        sl=1.2,
        tp=1.3,
        symbol="MAGICUSDT",
    )
    t0 = time.perf_counter()
    for _ in range(200):
        uri = build_thumb_data_uri(candles, trade)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert uri and uri.startswith("data:image/png;base64,")
    assert seen["entry_time"] == anchor
    assert seen["signal_ts"] == anchor
    # Окно: 16 баров до минуты открытия, не до бара сигнала.
    assert seen["first"] == anchor - 16 * 60
    assert elapsed_ms < 500, elapsed_ms
