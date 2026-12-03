"""Парсер chart_levels + PNG рендер (без OpenRouter)."""

from __future__ import annotations

import time

from impulse_platform.llm_analyst.chart_levels import normalize, split_assistant_response
from impulse_platform.llm_analyst.chart_png import render_analyst_chart_png


SAMPLE = """Рекомендация: LONG
Вероятность успеха: 68%
Причина: H1 up + M15 retest

```chart_levels
{
  "levels": [
    {"price": 100.5, "kind": "support", "timeframe": "H1", "label": "H1 поддержка · 100.5", "style": "solid"},
    {"price": 102.0, "kind": "resistance", "timeframe": "M15", "label": "M15 сопротивление · 102", "style": "dashed"}
  ],
  "zones": [
    {"price_high": 101.2, "price_low": 100.8, "timeframe": "M5", "label": "M5 зона"}
  ],
  "entry": {"price": 100.9, "side": "LONG", "label": "Вход LONG · 100.9"}
}
```
"""


def test_split_and_normalize_chart_levels():
    split = split_assistant_response(SAMPLE)
    assert split["fence_found"] is True
    assert "Рекомендация: LONG" in split["analysis_text"]
    assert "chart_levels" not in (split["analysis_text"] or "")
    parsed = normalize(split["chart_levels_raw"], True)
    assert parsed["ok"] is True
    data = parsed["data"]
    assert len(data["levels"]) == 2
    assert data["levels"][0]["kind"] == "support"
    assert data["entry"]["side"] == "long"
    assert data["zones"][0]["price_high"] >= data["zones"][0]["price_low"]


def test_call_put_mapped_to_long_short():
    raw = '{"levels":[],"zones":[],"entry":{"price":1.23,"side":"PUT","label":"x"}}'
    parsed = normalize(raw, True)
    assert parsed["ok"] is True
    assert parsed["data"]["entry"]["side"] == "short"


def test_render_png_with_levels_perf():
    candles = []
    t0 = 1_700_000_000
    px = 100.0
    for i in range(80):
        o = px
        c = px + (0.1 if i % 2 == 0 else -0.08)
        candles.append(
            {
                "time": t0 + i * 60,
                "open": o,
                "high": max(o, c) + 0.15,
                "low": min(o, c) - 0.15,
                "close": c,
                "volume": 1000,
            }
        )
        px = c
    levels = normalize(
        split_assistant_response(SAMPLE)["chart_levels_raw"], True
    )["data"]
    t_start = time.perf_counter()
    png = render_analyst_chart_png("BTCUSDT", candles, levels)
    elapsed_ms = (time.perf_counter() - t_start) * 1000
    assert png is not None
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png) > 2000
    # Pillow-рендер должен укладываться в разумный бюджет на CI/dev
    assert elapsed_ms < 1500, f"PNG too slow: {elapsed_ms:.0f}ms"
