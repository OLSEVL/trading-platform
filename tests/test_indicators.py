"""Юнит-тесты каталога OsEngine Include/Script + TV SMC."""

from __future__ import annotations

import time

from impulse_platform.indicators import INDICATOR_CATALOG, compute_indicators


def _candles(n: int = 120, start: float = 100.0) -> list[dict]:
    rows = []
    px = start
    t0 = 1_700_000_000
    for i in range(n):
        o = px
        c = px * (1.0 + ((i % 7) - 3) * 0.002)
        h = max(o, c) * 1.004
        l = min(o, c) * 0.996
        rows.append(
            {
                "time": t0 + i * 300,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": 1000 + i * 10,
            }
        )
        px = c
    return rows


def test_catalog_has_include_script_tv():
    tabs = {m["tab"] for m in INDICATOR_CATALOG}
    assert "Include" in tabs and "Script" in tabs and "TV SMC" in tabs
    include_n = sum(1 for m in INDICATOR_CATALOG if m["tab"] == "Include")
    script_n = sum(1 for m in INDICATOR_CATALOG if m["tab"] == "Script")
    assert include_n == 51
    assert script_n >= 90
    assert len(INDICATOR_CATALOG) >= 150
    # TV SMC — только SMC Flow; отдельных кусков в каталоге нет
    tv_ids = [m["id"] for m in INDICATOR_CATALOG if m["tab"] == "TV SMC"]
    assert tv_ids == ["tv:smc_flow"]
    for m in INDICATOR_CATALOG:
        if m["tab"] == "Include":
            assert m.get("summary"), m["id"]


def test_compute_sample_set():
    rows = _candles(200)
    ids = [
        "include:rsi",
        "include:bollinger",
        "include:adx",
        "script:supertrend_indicator",
        "script:sma",
        "tv:smc_flow",
    ]
    t0 = time.perf_counter()
    out = compute_indicators(rows, ids=ids)
    ms = (time.perf_counter() - t0) * 1000
    assert out["count"] == len(ids)
    assert ms < 200
    for it in out["items"]:
        assert "error" not in it, it
    # Старые id кусков больше не считаются
    gone = compute_indicators(rows, ids=["tv:ut_bot", "tv:fvg"])
    assert all(it.get("error") == "unknown indicator" for it in gone["items"])


def test_tv_calc_only_smc_flow():
    from impulse_platform.indicators.tradingview_smc import TV_CALC

    assert list(TV_CALC.keys()) == ["smc_flow"]


def test_smc_flow_has_mxwll_fibs_sessions_rs():
    """Новые блоки из scripts.txt должны отдавать линии/зоны/маркеры."""
    rows = _candles(250)
    # искусственные свинги, чтобы Mxwll/фибы сработали
    for i in range(40, 48):
        rows[i]["high"] = 130
        rows[i]["close"] = 128
    for i in range(90, 98):
        rows[i]["low"] = 70
        rows[i]["close"] = 72
    out = compute_indicators(rows, ids=["tv:smc_flow"], params={"tv:smc_flow": {"__interval": "5"}})
    item = out["items"][0]
    assert "error" not in item, item
    lines = item.get("lines") or {}
    assert any(k.startswith("fib_") for k in lines) or any(k.startswith("h4_") for k in lines)
    assert any(k.startswith("ut_") for k in lines)
    assert any(k.startswith("hull_") for k in lines)
    blocks = (item.get("params") or {}).get("blocks") or []
    for name in ("mxwll", "fibs", "hl", "sessions", "ut", "hull", "fvg", "ob", "3br", "rs"):
        assert name in blocks
    assert out["calc_ms"] < 250


def test_include_accept_batch_fast():
    rows = _candles(150)
    ids = [m["id"] for m in INDICATOR_CATALOG if m["tab"] == "Include"]
    out = compute_indicators(rows, ids=ids)
    assert out["count"] == 51
    assert out["calc_ms"] < 200
    assert all("error" not in it for it in out["items"])


def test_include_calc_covers_catalog():
    """Каждый Include в каталоге имеет модуль в indicators/include/."""
    from impulse_platform.indicators.include import INCLUDE_CALC

    for m in INDICATOR_CATALOG:
        if m["tab"] != "Include":
            continue
        assert m["short_id"] in INCLUDE_CALC, m["id"]
