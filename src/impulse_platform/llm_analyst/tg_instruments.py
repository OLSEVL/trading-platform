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
CALLBACK_MAX_BYTES = 64
# Жёсткий потолок кнопок в одном сообщении (Telegram UX + payload)
MENU_HARD_CAP = 90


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
) -> dict[str, Any]:
    """Собрать items для inline-меню.

    Приоритет:
    1) universe.whitelist (если не пуст);
    2) bot.scanned_symbols (если уже есть);
    3) Bybit build_universe по настройкам universe + menu_top_n.
    """
    cfg = llm_cfg(bot)
    u = bot.settings.universe
    blacklist = {str(s).upper() for s in (u.blacklist or [])}
    whitelist = [str(s).upper() for s in (u.whitelist or []) if s]

    symbols: list[str] = []
    if whitelist:
        symbols = [s for s in whitelist if s not in blacklist]
    elif bot.scanned_symbols:
        symbols = [str(s).upper() for s in bot.scanned_symbols if s and str(s).upper() not in blacklist]
    elif bybit is not None:
        try:
            # Для меню режем all_linear до top_n / menu_top_n — иначе сотни кнопок
            menu_n = max(10, min(MENU_HARD_CAP, int(getattr(cfg, "menu_top_n", 60) or 60)))
            mode = getattr(u.mode, "value", u.mode) or "top_n"
            # all_linear в меню → top_n с лимитом menu_n
            build_mode = "top_n" if mode == "all_linear" else str(mode)
            top_n = menu_n if build_mode == "top_n" else int(u.top_n or menu_n)
            symbols = bybit.build_universe(
                top_n=max(1, min(MENU_HARD_CAP, top_n or menu_n)),
                min_turnover24h=float(u.min_turnover24h or 0),
                whitelist=whitelist or None,
                blacklist=list(blacklist) or None,
                mode=build_mode if build_mode in ("top_n", "manual", "manual_plus_filters", "all_linear") else "top_n",
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("tg_instruments universe failed: %s", exc)
            symbols = []

    menu_n = max(10, min(MENU_HARD_CAP, int(getattr(cfg, "menu_top_n", 60) or 60)))
    symbols = symbols[:menu_n]

    items: list[dict[str, Any]] = []
    for sym in symbols:
        cb = encode_instrument_callback(sym)
        if not cb:
            continue
        items.append(
            {
                "instrument": sym,
                "label": sym,
                "callback_data": cb,
            }
        )
    return {"items": items, "total": len(items)}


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
