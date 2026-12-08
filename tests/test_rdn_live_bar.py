"""RDN-сигнал ставится на формирующуюся свечу, не на closed[-1]."""

from __future__ import annotations

import time

from impulse_platform.strategies.rdn.common import live_bar
from impulse_platform.strategies.rdn.structure import analyze_rdn_structure


def _bar(t: int, o: float, h: float, lo: float, c: float) -> dict:
    return {"time": t, "open": o, "high": h, "low": lo, "close": c, "volume": 1.0}


def test_live_bar_prefers_partial_close():
    closed = [_bar(100, 1, 1, 1, 1)]
    partial = _bar(160, 2, 2, 2, 2.5)
    assert live_bar(closed, partial)["time"] == 160
    assert live_bar(closed, None)["time"] == 100
    assert live_bar(closed, {"time": 160, "close": 0})["time"] == 100


def test_structure_signal_timestamp_is_partial_not_last_closed():
    # Импульс вверх, коррекция, слом хая коррекции уже на forming-баре.
    bars: list[dict] = []
    t = 1_700_000_000
    for i in range(12):
        px = 100 + i * 0.2
        bars.append(_bar(t + i * 60, px, px + 0.15, px - 0.05, px + 0.12))
    impulse_i = len(bars)
    bars.append(_bar(t + impulse_i * 60, 102.4, 104.2, 102.3, 104.0))
    # Коррекция: 4 красных бара ниже хая импульса.
    base = 103.2
    for j in range(4):
        o = base - j * 0.15
        bars.append(_bar(t + (impulse_i + 1 + j) * 60, o, o + 0.05, o - 0.25, o - 0.2))
    closed_last_t = bars[-1]["time"]
    # Формирующаяся свеча закрывается выше хая коррекции.
    corr_high = max(b["high"] for b in bars[-4:-1])
    partial_t = closed_last_t + 60
    partial = _bar(partial_t, corr_high - 0.1, corr_high + 0.4, corr_high - 0.15, corr_high + 0.25)
    t0 = time.perf_counter()
    for _ in range(200):
        result = analyze_rdn_structure("TESTUSDT", bars, partial)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    sig = result["paper"]
    assert sig is not None, "structure must fire on the forming break"
    assert int(sig.signal_timestamp) == partial_t
    assert int(sig.signal_timestamp) != closed_last_t
    assert float(sig.close) == float(partial["close"])
    # 200 прогонов — бюджет с запасом: детектор линейный по окну ~40 баров.
    assert elapsed_ms < 500, elapsed_ms
