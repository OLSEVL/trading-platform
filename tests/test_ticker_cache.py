"""Unit-тесты TickerCache (без сети)."""

from impulse_platform.marketdata.ticker_cache import TickerCache, TickerCacheRefresher


def test_replace_and_get_top():
    c = TickerCache()
    assert c.get_all() == []
    gen = c.replace_all(
        [
            {"symbol": "BTCUSDT", "turnover24h": 100, "bid": 1},
            {"symbol": "ETHUSDT", "turnover24h": 50, "bid": 2},
            {"symbol": "SOLUSDT", "turnover24h": 10, "bid": 3},
        ]
    )
    assert gen == 1
    assert len(c.get_all()) == 3
    assert c.get_top(2)[0]["symbol"] == "BTCUSDT"
    assert c.get("ethusdt")["bid"] == 2
    g2, _, rows = c.snapshot()
    assert g2 == 1
    assert len(rows) == 3


def test_refresher_once():
    c = TickerCache()
    calls = {"n": 0}

    def fetch():
        calls["n"] += 1
        return [{"symbol": "BTCUSDT", "turnover24h": 1, "bid": 9}]

    r = TickerCacheRefresher(fetch, c, interval_sec=60)
    rows = r.refresh_once()
    assert rows[0]["bid"] == 9
    assert calls["n"] == 1
    assert c.get_all()[0]["symbol"] == "BTCUSDT"
