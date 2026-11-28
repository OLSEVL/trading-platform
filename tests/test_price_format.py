"""priceScale/tickSize → знаки после запятой как на Bybit."""

from impulse_platform.marketdata.bybit import BybitMarketData


def test_decimals_from_tick():
    assert BybitMarketData.decimals_from_tick(0.1) == 1
    assert BybitMarketData.decimals_from_tick(0.10) == 1
    assert BybitMarketData.decimals_from_tick(0.01) == 2
    assert BybitMarketData.decimals_from_tick(0.000001) == 6
    assert BybitMarketData.decimals_from_tick(0.0001) == 4


def test_price_format_uses_bybit_price_scale(monkeypatch):
    md = BybitMarketData()

    def fake_get(path, params=None):
        assert path == "/v5/market/instruments-info"
        assert params["symbol"] == "TUTUSDT"
        return {
            "result": {
                "list": [
                    {
                        "symbol": "TUTUSDT",
                        "priceScale": 6,
                        "priceFilter": {"tickSize": "0.000001"},
                    }
                ]
            }
        }

    monkeypatch.setattr(md, "_get", fake_get)
    out = md.price_format("tutusdt")
    assert out["symbol"] == "TUTUSDT"
    assert out["precision"] == 6
    assert out["min_move"] == 0.000001
    md.close()
