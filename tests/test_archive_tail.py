"""Хвост feather без разворота всей серии в Candle."""

from pathlib import Path

from impulse_platform.domain import Candle
from impulse_platform.marketdata.archive import FeatherCandleArchive


def _bars(n: int, t0: int = 1_700_000_000) -> list[Candle]:
    return [
        Candle(time=t0 + i * 60, open=1, high=1.1, low=0.9, close=1.05, volume=1)
        for i in range(n)
    ]


def test_load_limit_is_tail(tmp_path: Path) -> None:
    arch = FeatherCandleArchive(tmp_path, maxlen=50_000, history_days=0)
    arch.save("AAAUSDT", "1", _bars(500))
    out = arch.load("AAAUSDT", "1", limit=140)
    assert len(out) == 140
    assert out[0].time == 1_700_000_000 + (500 - 140) * 60
    assert out[-1].time == 1_700_000_000 + 499 * 60


def test_load_before_skips_newer(tmp_path: Path) -> None:
    arch = FeatherCandleArchive(tmp_path, maxlen=50_000, history_days=0)
    bars = _bars(200)
    arch.save("AAAUSDT", "1", bars)
    before = bars[-10].time
    out = arch.load("AAAUSDT", "1", limit=20, before=before)
    assert len(out) == 20
    assert out[-1].time < before
    assert out[-1].time == bars[-11].time
