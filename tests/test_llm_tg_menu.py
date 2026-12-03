"""Telegram menu UX: keyboard triggers, ins: callback, state FSM."""

from __future__ import annotations

from impulse_platform.domain import BotRecord, BotSettings, LlmAnalystSettings
from impulse_platform.llm_analyst import tg_keyboard as kb
from impulse_platform.llm_analyst import tg_state as state
from impulse_platform.llm_analyst.tg_instruments import (
    build_instrument_keyboard,
    encode_instrument_callback,
    keyboard_items,
    parse_instrument_callback,
    resolve_symbol,
)


def test_menu_and_skip_triggers():
    assert kb.is_menu_trigger("/start")
    assert kb.is_menu_trigger("📋 Меню")
    assert kb.is_menu_trigger("/menu")
    assert kb.is_skip_trigger("/skip")
    assert kb.is_skip_trigger("⏭ Пропустить")
    assert not kb.is_menu_trigger("hello")


def test_ins_callback_roundtrip():
    cb = encode_instrument_callback("btcusdt")
    assert cb == "ins:BTCUSDT"
    assert parse_instrument_callback(cb) == "BTCUSDT"
    assert parse_instrument_callback("iall:x:BTC") is None


def test_resolve_symbol():
    assert resolve_symbol("ethusdt") == "ETHUSDT"
    assert resolve_symbol("") is None


def test_state_fsm():
    state.clear("b1", "c1")
    assert state.get("b1", "c1")["step"] == state.STEP_MENU
    state.put("b1", "c1", {"step": state.STEP_AWAIT_QUESTION, "instrument": "BTCUSDT"})
    cur = state.get("b1", "c1")
    assert cur["step"] == state.STEP_AWAIT_QUESTION
    assert cur["instrument"] == "BTCUSDT"
    state.clear("b1", "c1")


def test_keyboard_items_from_whitelist():
    bot = BotRecord(
        id="a1",
        settings=BotSettings(
            strategy="llm_analyst",
            universe={"mode": "manual", "whitelist": ["BTCUSDT", "ETHUSDT"], "blacklist": []},
            llm_analyst=LlmAnalystSettings(menu_top_n=60),
        ),
    )
    menu = keyboard_items(bot, bybit=None)
    assert menu["total"] == 2
    assert menu["items"][0]["callback_data"] == "ins:BTCUSDT"
    rows = build_instrument_keyboard(menu)
    assert len(rows) == 1
    assert len(rows[0]) == 2


def test_reply_markup_shapes():
    m = kb.main_markup()
    assert "keyboard" in m and m["resize_keyboard"] is True
    a = kb.await_question_markup()
    assert len(a["keyboard"][0]) == 2
