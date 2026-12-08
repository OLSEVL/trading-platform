"""Telegram menu UX: keyboard triggers, ins: callback, state FSM."""

from __future__ import annotations

from impulse_platform.domain import BotRecord, BotSettings, LlmAnalystSettings
from impulse_platform.llm_analyst import tg_keyboard as kb
from impulse_platform.llm_analyst import tg_state as state
from impulse_platform.llm_analyst.tg_instruments import (
    KIND_ALL,
    KIND_BOTH,
    KIND_COMMODITY,
    KIND_FOREX,
    build_instrument_keyboard,
    encode_instrument_callback,
    keyboard_items,
    kind_selector_rows,
    parse_instrument_callback,
    parse_kind_callback,
    resolve_symbol,
)


COMMODITY = ["XAUUSDT", "XAGUSDT", "CLUSDT", "BZUSDT"]
FOREX = ["EURUSDUSDT", "GBPUSDUSDT", "USDJPYUSDT", "USDBRLUSDT"]


class _FakeBybit:
    """Топ из 100 фьючерсов и фиксированные symbolType. Сеть не нужна."""

    def __init__(self, top: list[str] | None = None) -> None:
        self.top = top or [f"T{i:02d}USDT" for i in range(100)]
        self.calls: list[tuple[str, ...]] = []

    def build_universe(self, **kwargs: object) -> list[str]:
        limit = int(kwargs.get("top_n") or 60)
        return list(self.top[:limit])

    def linear_symbols_by_types(self, types: object) -> list[str]:
        wanted = set(types)  # type: ignore[arg-type]
        self.calls.append(tuple(sorted(wanted)))
        out: list[str] = []
        if "commodity" in wanted:
            out.extend(COMMODITY)
        if "forex" in wanted:
            out.extend(FOREX)
        return out


def _bot(*, menu_top_n: int = 60, whitelist: list[str] | None = None, mode: str = "top_n") -> BotRecord:
    return BotRecord(
        id="a1",
        settings=BotSettings(
            strategy="llm_analyst",
            universe={"mode": mode, "whitelist": whitelist or [], "blacklist": []},
            llm_analyst=LlmAnalystSettings(menu_top_n=menu_top_n),
        ),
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


def test_top60_plus_eight_pins_ignore_turnover_cap():
    """menu_top_n режет только топ. 8 пар symbolType остаются, даже если их нет в топе."""
    bybit = _FakeBybit()
    menu = keyboard_items(_bot(menu_top_n=60), bybit=bybit, kind=KIND_ALL)
    symbols = [item["instrument"] for item in menu["items"]]
    assert symbols[:8] == COMMODITY + FOREX
    assert symbols[8:] == [f"T{i:02d}USDT" for i in range(60)]
    assert menu["total"] == 68
    assert "XAU золото" == menu["items"][0]["label"]
    assert menu["items"][0]["callback_data"] == "ins:XAUUSDT"


def test_pin_already_in_top_is_not_duplicated_and_not_dropped():
    top = ["XAUUSDT"] + [f"T{i:02d}USDT" for i in range(80)]
    menu = keyboard_items(_bot(menu_top_n=60), bybit=_FakeBybit(top), kind=KIND_ALL)
    symbols = [item["instrument"] for item in menu["items"]]
    assert symbols.count("XAUUSDT") == 1
    assert set(COMMODITY + FOREX) <= set(symbols)
    # Топ из 60 не заменён: все его символы на месте, плюс недостающие закреплённые.
    assert set(top[:60]) <= set(symbols)
    assert menu["total"] == 67


def test_menu_top_n_does_not_slice_kind_views():
    bybit = _FakeBybit()
    commodity = keyboard_items(_bot(menu_top_n=10), bybit=bybit, kind=KIND_COMMODITY)
    forex = keyboard_items(_bot(menu_top_n=10), bybit=bybit, kind=KIND_FOREX)
    both = keyboard_items(_bot(menu_top_n=10), bybit=bybit, kind=KIND_BOTH)
    assert [i["instrument"] for i in commodity["items"]] == COMMODITY
    assert [i["instrument"] for i in forex["items"]] == FOREX
    assert [i["instrument"] for i in both["items"]] == COMMODITY + FOREX
    assert bybit.calls[0] == ("commodity",)


def test_whitelist_still_kept_and_pins_added_after_cap():
    whitelist = [f"W{i:02d}USDT" for i in range(80)]
    menu = keyboard_items(
        _bot(menu_top_n=60, whitelist=whitelist, mode="manual"),
        bybit=_FakeBybit(),
        kind=KIND_ALL,
    )
    symbols = [item["instrument"] for item in menu["items"]]
    assert symbols[:8] == COMMODITY + FOREX
    assert symbols[8:] == whitelist[:60]
    assert menu["total"] == 68


def test_kind_callback_roundtrip():
    assert parse_kind_callback("kind:forex") == "forex"
    assert parse_kind_callback("ins:BTCUSDT") is None
    rows = kind_selector_rows("commodity")
    flat = [btn["callback_data"] for row in rows for btn in row]
    assert flat == ["kind:all", "kind:both", "kind:commodity", "kind:forex"]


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
