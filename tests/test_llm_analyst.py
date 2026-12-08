"""Каркас LLM-аналитика: промпты, compact indicators, callback, parse verdict."""

from __future__ import annotations

from impulse_platform.domain import BotSettings, LlmAnalystSettings
from impulse_platform.llm_analyst.hybrid import (
    extract_recommendation_side,
    passes_publish_filter,
    source_signal_payload,
)
from impulse_platform.llm_analyst.indicators_ctx import compact_indicator
from impulse_platform.llm_analyst.prompts import default_system_prompt, hybrid_system_section
from impulse_platform.llm_analyst.service import _fold_mtf_local, _parse_verdict
from impulse_platform.llm_analyst.telegram_btn import (
    callback_data,
    inline_keyboard_for_self,
    parse_callback,
)


def test_bot_settings_accepts_llm_analyst_strategy():
    s = BotSettings(strategy="llm_analyst", name="Analyst")
    assert s.strategy == "llm_analyst"
    assert isinstance(s.llm_analyst, LlmAnalystSettings)
    assert s.llm_analyst.model.startswith("openai/") or s.llm_analyst.model


def test_default_prompts_mention_long_short():
    short = default_system_prompt(short=True).lower()
    full = default_system_prompt(short=False).lower()
    assert "long" in short and "short" in short
    assert "call" not in short or "long" in short  # не требуем CALL
    assert "long" in full
    hy = hybrid_system_section(short=True)
    assert "LONG" in hy and "SHORT" in hy


def test_callback_roundtrip():
    data = callback_data("abcd1234", "BTCUSDT")
    assert data.startswith("iall:")
    assert len(data) <= 64
    parsed = parse_callback(data)
    assert parsed == ("abcd1234", "BTCUSDT")
    assert parse_callback("junk") is None


def test_inline_keyboard_shape():
    kb = inline_keyboard_for_self("abcd1234", "ETHUSDT")
    assert "inline_keyboard" in kb
    btn = kb["inline_keyboard"][0][0]
    assert "callback_data" in btn
    assert parse_callback(btn["callback_data"])[1] == "ETHUSDT"


def test_parse_verdict_short_russian():
    text = "Рекомендация: LONG\nВероятность успеха: 72%\nПричина: H1 up + M5 reject"
    side, conf, _ = _parse_verdict(text, short=True)
    assert side == "long"
    assert conf == 0.72


def test_parse_verdict_json():
    text = '{"side":"short","confidence":0.61,"analysis_text":"H1 down"}'
    side, conf, analysis = _parse_verdict(text, short=False)
    assert side == "short"
    assert conf == 0.61
    assert "H1" in analysis


def test_publish_filter_agree_source():
    cfg = LlmAnalystSettings(hybrid_publish="agree_source")
    ok = passes_publish_filter(cfg, "Рекомендация: LONG\nВероятность успеха: 60%", "long")
    assert ok is True
    bad = passes_publish_filter(cfg, "Рекомендация: SHORT\nВероятность успеха: 60%", "long")
    assert bad is False


def test_extract_recommendation_side():
    assert extract_recommendation_side("Рекомендация: NONE\n") == "none"
    assert extract_recommendation_side('{"side":"long"}') == "long"


def test_compact_smc_flow_keeps_markers_tail():
    raw = {
        "id": "smc_flow",
        "zones": [{"kind": "ob", "top": 1, "bottom": 0}] * 20,
        "markers": [{"t": i} for i in range(100)],
        "params": {"a": 1, "blocks": ["ob"]},
        "lines": [{"points": list(range(500))}],
    }
    c = compact_indicator(raw)
    assert c["zones_count"] == 20
    assert len(c["zones_tail"]) == 12
    assert len(c["markers_tail"]) == 40
    assert "lines" not in c  # серии отбрасываем у SMC
    # name/description из UI-каталога (title/summary), чтобы LLM знала индикатор
    assert c.get("name") == "SMC Flow System"
    assert "SMC Flow" in (c.get("description") or "")


def test_compact_tv_smc_flow_catalog_labels():
    """Каталожный id tv:smc_flow тоже получает name/description."""
    c = compact_indicator(
        {
            "id": "tv:smc_flow",
            "pane": "main",
            "source": "tradingview_smc",
            "zones": [],
            "markers": [],
            "params": {"__interval": "1"},
        }
    )
    assert c["id"] == "tv:smc_flow"
    assert c.get("name") == "SMC Flow System"
    desc = c.get("description") or ""
    assert "order blocks" in desc and "fair value gaps" in desc
    assert "zones_tail" in desc


def test_fold_mtf_local_builds_htf():
    # 120 минут M1 → несколько M5/M15/H1
    m1 = [
        {
            "time": 1_700_000_000 + i * 60,
            "open": 100 + i * 0.01,
            "high": 101 + i * 0.01,
            "low": 99 + i * 0.01,
            "close": 100.5 + i * 0.01,
            "volume": 1.0,
        }
        for i in range(120)
    ]
    cfg = LlmAnalystSettings(m5_take=20, m15_take=10, h1_take=5)
    mtf = _fold_mtf_local(m1, cfg)
    assert len(mtf["5"]) <= 20 and len(mtf["5"]) >= 10
    assert len(mtf["15"]) <= 10
    assert "60" in mtf


def test_source_signal_payload_shape():
    from impulse_platform.domain import BotRecord, ImpulseSignal

    bot = BotRecord(id="src00001", settings=BotSettings(name="Src", strategy="impulse"))
    hit = ImpulseSignal(
        symbol="BTCUSDT",
        side="long",
        close=50000.0,
        confidence=0.8,
        label="test",
        strategy_id="impulse",
        kind="profile",
        entry_regime="continuation",
        signal_timestamp=1_700_000_000,
        color="green",
    )
    p = source_signal_payload(hit, source_bot=bot)
    assert p["source_bot_id"] == "src00001"
    assert p["symbol"] == "BTCUSDT"
    assert p["side"] == "long"
