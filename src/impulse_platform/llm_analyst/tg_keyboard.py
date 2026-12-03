"""Reply / inline-клавиатуры Telegram LLM-аналитика (порт TelegramAnalystReplyKeyboard)."""

from __future__ import annotations

from typing import Any

CMD_MENU = "/menu"
CMD_SKIP = "/skip"
BTN_MENU = "📋 Меню"
BTN_SKIP = "⏭ Пропустить"
BTN_REFRESH = "🔄 Обновить"


def normalize(text: str) -> str:
    return str(text or "").strip().lower()


def is_menu_trigger(text: str) -> bool:
    n = normalize(text)
    return n in {CMD_MENU, "/start", "меню", "start", normalize(BTN_MENU)}


def is_skip_trigger(text: str) -> bool:
    n = normalize(text)
    return n in {CMD_SKIP, "skip", "пропустить", "-", normalize(BTN_SKIP)}


def menu_hint() -> str:
    return f"«{BTN_MENU}» или {CMD_MENU}"


def skip_hint() -> str:
    return f"«{BTN_SKIP}» или {CMD_SKIP}"


def _reply_keyboard(rows: list[list[str]]) -> dict[str, Any]:
    keyboard = [[{"text": label} for label in row] for row in rows]
    return {
        "keyboard": keyboard,
        "resize_keyboard": True,
        "is_persistent": True,
    }


def main_markup() -> dict[str, Any]:
    """Постоянная reply-клавиатура: вернуться к меню пар."""
    return _reply_keyboard([[BTN_MENU]])


def await_question_markup() -> dict[str, Any]:
    """На шаге вопроса: пропустить или меню."""
    return _reply_keyboard([[BTN_SKIP, BTN_MENU]])


def inline_instrument_footer_row() -> list[dict[str, str]]:
    return [{"text": BTN_REFRESH, "callback_data": "cmd:menu"}]


def inline_await_question_rows() -> list[list[dict[str, str]]]:
    return [
        [
            {"text": BTN_SKIP, "callback_data": "cmd:skip"},
            {"text": BTN_MENU, "callback_data": "cmd:menu"},
        ]
    ]
