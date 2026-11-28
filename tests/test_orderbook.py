"""REST-снимок стакана linear USDT (прокси Bybit /v5/market/orderbook)."""

from impulse_platform.marketdata.bybit import BybitMarketData


def test_fetch_orderbook_parses_bids_asks(monkeypatch):
    md = BybitMarketData()

    def fake_get(path, params=None):
        assert path == "/v5/market/orderbook"
        assert params["category"] == "linear"
        assert params["symbol"] == "BTCUSDT"
        assert params["limit"] == 50
        return {
            "retCode": 0,
            "result": {
                "s": "BTCUSDT",
                "b": [["65000.1", "1.5"], ["64999.0", "0"], ["x", "1"]],
                "a": [["65001.2", "0.4"], ["65002", "2"]],
                "ts": 1,
                "u": 9,
                "seq": 42,
            },
        }

    monkeypatch.setattr(md, "_get", fake_get)
    out = md.fetch_orderbook("btcusdt", limit=50)
    assert out["symbol"] == "BTCUSDT"
    assert out["seq"] == 42
    assert out["bids"] == [{"price": 65000.1, "size": 1.5}]
    assert out["asks"] == [{"price": 65001.2, "size": 0.4}, {"price": 65002.0, "size": 2.0}]
    md.close()
