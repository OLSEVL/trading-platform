"""Список Bybit-пар для inline-меню LLM-аналитика (порт InstrumentService).

Вместо Pocket Options + payout — universe бота / top по обороту Bybit linear USDT.
callback_data: «ins:BTCUSDT» (лимит Telegram 64 байта).
"""

from __future__ import annotations

import logging
from typing import Any

from impulse_platform.domain import BotRecord, LlmAnalystSettings
from impulse_platform.llm_analyst.hybrid import llm_cfg

log = logging.getLogger(__name__)

CALLBACK_PREFIX = "ins:"
KIND_CALLBACK_PREFIX = "kind:"
CALLBACK_MAX_BYTES = 64
# Жёсткий потолок кнопок в одном сообщении (Telegram UX + payload)
MENU_HARD_CAP = 90

# Виды меню аналитика. all — текущий топ фьючерсов плюс закреплённые типы.
# Остальные — полный набор symbolType, без среза menu_top_n (как all_linear).
KIND_ALL = "all"
KIND_COMMODITY = "commodity"
KIND_FOREX = "forex"
KIND_BOTH = "both"
MENU_KINDS = (KIND_ALL, KIND_COMMODITY, KIND_FOREX, KIND_BOTH)

# Подписи известных пар. В список пара попадает по symbolType с Bybit,
# а не потому что она есть в этой таблице.
PIN_LABELS = {
    "XAUUSDT": "XAU золото",
    "XAGUSDT": "XAG серебро",
    "CLUSDT": "CL нефть WTI",
    "BZUSDT": "BZ нефть Brent",
    "EURUSDUSDT": "EURUSD",
    "GBPUSDUSDT": "GBPUSD",
    "USDJPYUSDT": "USDJPY",
    "USDBRLUSDT": "USDBRL",
}


def encode_instrument_callback(symbol: str) -> str | None:
    symbol = str(symbol or "").strip().upper()
    if not symbol:
        return None
    data = f"{CALLBACK_PREFIX}{symbol}"
    if len(data.encode("utf-8")) > CALLBACK_MAX_BYTES:
        return None
    return data


def parse_instrument_callback(data: str) -> str | None:
    raw = str(data or "").strip()
    if not raw.startswith(CALLBACK_PREFIX):
        return None
    sym = raw[len(CALLBACK_PREFIX) :].strip().upper()
    return sym or None


def parse_kind_callback(data: str) -> str | None:
    """kind:commodity → commodity. Чужой callback (ins:, cmd:) не трогаем."""
    raw = str(data or "").strip()
    if not raw.startswith(KIND_CALLBACK_PREFIX):
        return None
    kind = raw[len(KIND_CALLBACK_PREFIX) :].strip().lower()
    return kind if kind in MENU_KINDS else None


def kind_symbol_types(kind: str) -> tuple[str, ...]:
    """Какие symbolType Bybit linear читает выбранный вид меню.

    commodity — золото, серебро, нефть. forex — валютные пары.
    all и both берут оба типа; all ещё добавляет топ фьючерсов.
    """
    if kind == KIND_COMMODITY:
        return ("commodity",)
    if kind == KIND_FOREX:
        return ("forex",)
    return ("commodity", "forex")


def normalize_menu_kind(kind: str | None) -> str:
    value = str(kind or "").strip().lower()
    return value if value in MENU_KINDS else KIND_ALL


def resolve_symbol(symbol: str) -> str | None:
    """Нормализация символа Bybit (*USDT). Без БД PO — доверяем формату."""
    sym = str(symbol or "").strip().upper().replace("/", "").replace("-", "")
    if not sym or not sym.endswith("USDT"):
        # допускаем и без суффикса, если уже BTCUSDT-like
        if sym.isalpha() and 3 <= len(sym) <= 20:
            return sym
        return None
    if not sym.replace("USDT", "").isalnum():
        return None
    return sym


def keyboard_items(
    bot: BotRecord,
    *,
    bybit: Any = None,
    kind: str = KIND_ALL,
) -> dict[str, Any]:
    """Собрать items для inline-меню работающего LLM-аналитика.

    Эту функцию вызывает TelegramAnalystHandler._send_instrument_menu
    (поллер getUpdates). Отдельного списка для меню нет.

    kind=all (то, что открывается по /menu):
      топ menu_top_n фьючерсов, как раньше, и ПОВЕРХ них все linear
      symbolType=commodity и symbolType=forex. Срез menu_top_n применяется
      только к топу. Закреплённые пары не выкидываются, даже если их
      оборот ниже топа. Дубли (если пара уже в топе) не повторяются.
    kind=commodity / forex / both:
      полный набор этого symbolType, без топа и без среза menu_top_n.
      Аналог all_linear, но внутри одного или двух типов.
    """
    cfg = llm_cfg(bot)
    u = bot.settings.universe
    blacklist = {str(s).upper() for s in (u.blacklist or [])}
    whitelist = [str(s).upper() for s in (u.whitelist or []) if s]
    kind = normalize_menu_kind(kind)
    menu_n = max(10, min(MENU_HARD_CAP, int(getattr(cfg, "menu_top_n", 60) or 60)))

    symbols: list[str] = []
    if kind == KIND_ALL:
        # Прежний источник топа. Whitelist и scanned_symbols не ломаем:
        # закреплённые пары добавятся ниже и срезом не обрежутся.
        if whitelist:
            symbols = [s for s in whitelist if s not in blacklist]
        elif bot.scanned_symbols:
            symbols = [
                str(s).upper()
                for s in bot.scanned_symbols
                if s and str(s).upper() not in blacklist
            ]
        elif bybit is not None:
            symbols = _universe_symbols(bybit, u, whitelist, blacklist, menu_n)
        # menu_top_n режет только этот список. Товары и форекс сюда не входят.
        symbols = symbols[:menu_n]

    pinned = _pinned_symbols(bybit, kind_symbol_types(kind), blacklist)
    # Сначала закреплённые (поверх кнопок), потом топ. Повтор символа пропускаем,
    # чтобы XAU не оказался и в топе, и отдельной кнопкой.
    merged: list[str] = []
    seen: set[str] = set()
    for sym in pinned + symbols:
        if sym in seen:
            continue
        seen.add(sym)
        merged.append(sym)

    items: list[dict[str, Any]] = []
    for sym in merged:
        cb = encode_instrument_callback(sym)
        if not cb:
            continue
        items.append(
            {
                "instrument": sym,
                "label": PIN_LABELS.get(sym, sym),
                "callback_data": cb,
            }
        )
    return {"items": items, "total": len(items), "kind": kind}


def _universe_symbols(
    bybit: Any,
    universe: Any,
    whitelist: list[str],
    blacklist: set[str],
    menu_n: int,
) -> list[str]:
    """Топ linear USDT через BybitMarketData.build_universe. Ошибку не роняем."""
    try:
        mode = getattr(universe.mode, "value", universe.mode) or "top_n"
        # all_linear в меню → top_n с лимитом menu_n, иначе сотни кнопок
        build_mode = "top_n" if mode == "all_linear" else str(mode)
        top_n = menu_n if build_mode == "top_n" else int(getattr(universe, "top_n", None) or menu_n)
        return list(
            bybit.build_universe(
                top_n=max(1, min(MENU_HARD_CAP, top_n or menu_n)),
                min_turnover24h=float(getattr(universe, "min_turnover24h", 0) or 0),
                whitelist=whitelist or None,
                blacklist=list(blacklist) or None,
                mode=build_mode
                if build_mode in ("top_n", "manual", "manual_plus_filters", "all_linear")
                else "top_n",
            )
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("tg_instruments universe failed: %s", exc)
        return []


def _pinned_symbols(bybit: Any, types: tuple[str, ...], blacklist: set[str]) -> list[str]:
    """Пары symbolType с Bybit. Без клиента или при ошибке API — пусто, меню топа живо."""
    if bybit is None or not hasattr(bybit, "linear_symbols_by_types"):
        return []
    try:
        return [s for s in bybit.linear_symbols_by_types(types) if s not in blacklist]
    except Exception as exc:  # noqa: BLE001
        log.warning("tg_instruments symbolType failed: %s", exc)
        return []


def kind_selector_rows(active: str) -> list[list[dict[str, str]]]:
    """Две строки над списком: общий список и отдельные виды.

    callback_data kind:* короче лимита Telegram в 64 байта.
    """
    active = normalize_menu_kind(active)
    options = (
        (KIND_ALL, "Топ + новые"),
        (KIND_BOTH, "Товары и форекс"),
        (KIND_COMMODITY, "Товары"),
        (KIND_FOREX, "Форекс"),
    )
    buttons = []
    for kind, label in options:
        text = f"• {label}" if kind == active else label
        buttons.append({"text": text, "callback_data": f"{KIND_CALLBACK_PREFIX}{kind}"})
    return [buttons[:2], buttons[2:]]


def menu_caption(kind: str, total: int) -> str:
    """Заголовок сообщения со списком. HTML, как остальные ответы хендлера."""
    kind = normalize_menu_kind(kind)
    titles = {
        KIND_ALL: "Топ фьючерсов и товары/форекс",
        KIND_COMMODITY: "Товары",
        KIND_FOREX: "Форекс",
        KIND_BOTH: "Товары и форекс",
    }
    return f"📋 <b>{titles[kind]}</b> (всего {total})"


def build_instrument_keyboard(menu_data: dict[str, Any]) -> list[list[dict[str, str]]]:
    """Сетка 3 кнопки в ряд + footer «Обновить» снаружи."""
    rows: list[list[dict[str, str]]] = []
    row: list[dict[str, str]] = []
    for item in menu_data.get("items") or []:
        label = str(item.get("label") or item.get("instrument") or "")
        if len(label) > 48:
            label = label[:45] + "…"
        row.append({"text": label, "callback_data": str(item["callback_data"])})
        if len(row) >= 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def skip_user_question(cfg: LlmAnalystSettings) -> bool:
    return bool(getattr(cfg, "telegram_skip_user_question", False))
