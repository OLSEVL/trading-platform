"""RAM-кэш серий графика — LRU и сериализация без model_dump."""

from impulse_platform.domain import Candle
from impulse_platform.marketdata.chart_cache import ChartSeriesCache, candle_row


def test_lru_evicts_oldest():
    c = ChartSeriesCache(max_entries=2)
    c.put("BTCUSDT", "1", [{"time": 1}])
    c.put("ETHUSDT", "1", [{"time": 2}])
    c.put("SOLUSDT", "1", [{"time": 3}])
    assert c.get("BTCUSDT", "1") is None
    assert c.get("ETHUSDT", "1")[0]["time"] == 2
    assert c.get("SOLUSDT", "1")[0]["time"] == 3


def test_get_promotes_recent():
    c = ChartSeriesCache(max_entries=2)
    c.put("A", "1", [{"time": 1}])
    c.put("B", "1", [{"time": 2}])
    assert c.get("A", "1") is not None
    c.put("C", "1", [{"time": 3}])
    assert c.get("B", "1") is None
    assert c.get("A", "1") is not None


def test_note_bar_gap_drops_snapshot():
    """Прыжок времени выбрасывает снимок и сообщает догону, а не рисует дыру."""
    c = ChartSeriesCache(max_entries=4)
    c.put("BTCUSDT", "1", [{"time": 60}, {"time": 120}])
    assert c.note_bar("BTCUSDT", "1", {"time": 120, "close": 2}, 60) == "replace"
    assert c.note_bar("BTCUSDT", "1", {"time": 180, "close": 3}, 60) == "append"
    assert c.note_bar("BTCUSDT", "1", {"time": 360, "close": 4}, 60) == "gap"
    assert c.get("BTCUSDT", "1") is None


def test_candle_row_from_model():
    row = candle_row(Candle(time=10, open=1, high=2, low=0.5, close=1.5, volume=9))
    assert row["time"] == 10
    assert row["close"] == 1.5
    assert row["volume"] == 9.0
