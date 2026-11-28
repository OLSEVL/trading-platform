"""Inline-кнопка «Доп. анализ нейросетью» и разбор callback_data.

Формат callback (лимит Telegram 64 байта):
  iall:{analyst_id}:{SYMBOL}
analyst_id — 8 символов (uuid префикс бота).
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from impulse_platform.notify.telegram import API

log = logging.getLogger(__name__)

CALLBACK_PREFIX = "iall:"
BUTTON_LABEL = "📊 Доп. анализ нейросетью"


def callback_data(analyst_bot_id: str, symbol: str) -> str:
    """Собрать callback_data; обрезаем symbol если вдруг длиннее лимита."""
    aid = str(analyst_bot_id or "").strip()[:8]
    sym = str(symbol or "").upper().strip().replace(" ", "")
    raw = f"{CALLBACK_PREFIX}{aid}:{sym}"
    # Telegram hard limit
    return raw[:64]


def parse_callback(data: str) -> tuple[str, str] | None:
    """Вернуть (analyst_bot_id, symbol) или None."""
    raw = str(data or "").strip()
    if not raw.startswith(CALLBACK_PREFIX):
        return None
    rest = raw[len(CALLBACK_PREFIX) :]
    if ":" not in rest:
        return None
    aid, sym = rest.split(":", 1)
    aid = aid.strip()
    sym = sym.strip().upper()
    if not aid or not sym:
        return None
    return aid, sym


def inline_keyboard_for_self(analyst_bot_id: str, symbol: str) -> dict[str, Any]:
    """reply_markup для sendMessage / editMessage."""
    return {
        "inline_keyboard": [
            [
                {
                    "text": BUTTON_LABEL,
                    "callback_data": callback_data(analyst_bot_id, symbol),
                }
            ]
        ]
    }


def inline_keyboard_for_source(
    analyst_bot_id: str, symbol: str, *, enabled: bool = True
) -> dict[str, Any] | None:
    """Кнопка на алерте source-бота; None если выключена."""
    if not enabled:
        return None
    return inline_keyboard_for_self(analyst_bot_id, symbol)


def answer_callback(token: str, callback_query_id: str, text: str = "Анализ…") -> None:
    """answerCallbackQuery — убрать «часики» у кнопки."""
    token = (token or "").strip()
    if not token or not callback_query_id:
        return
    try:
        httpx.post(
            API.format(token=token, method="answerCallbackQuery"),
            json={
                "callback_query_id": callback_query_id,
                "text": (text or "")[:180],
                "show_alert": False,
            },
            timeout=10.0,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("answerCallbackQuery failed: %s", exc)


def answer_and_reply_analysis(
    *,
    token: str,
    chat_id: str,
    callback_query_id: str | None,
    analysis_text: str,
    symbol: str,
    side: str | None,
    analyst_bot_id: str,
    button_enabled: bool = True,
    billing_label: str = "",
) -> dict[str, Any]:
    """Ответ в чат после callback (или повторной кнопки)."""
    if callback_query_id:
        answer_callback(token, callback_query_id, text="Готово")

    side_s = (side or "?").upper()
    header = f"🧠 <b>LLM анализ { _esc(symbol) }</b> · {side_s}\n\n"
    body = _esc(analysis_text)
    footer = f"\n\n💰 {_esc(billing_label)}" if billing_label else ""
    markup = (
        inline_keyboard_for_self(analyst_bot_id, symbol) if button_enabled else None
    )

    from impulse_platform.notify.telegram import TelegramNotifier

    tg = TelegramNotifier(token=token, recipients=[str(chat_id)])
    return tg.broadcast_message(header + body + footer, reply_markup=markup)


def _esc(s: str) -> str:
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
