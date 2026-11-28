"""Получатели Telegram-алертов (как TelegramChatAccess на platform).

- telegram_chat_id — основной (ручной) chat id из настроек.
- telegram_subscribers — list chat_id (из /start, discover или вручную).
- telegram_auto_subscribe — если true (дефолт), новый чат при discover/poll
  добавляется в subscribers; если false — только уже сохранённые id.
"""

from __future__ import annotations

from typing import Any


CONFIG_SUBSCRIBERS = "telegram_subscribers"
CONFIG_AUTO_SUBSCRIBE = "telegram_auto_subscribe"


def auto_subscribe_enabled(cfg: dict[str, Any] | None) -> bool:
    """Автоподписка включена по умолчанию (ключ отсутствует → True)."""
    if not cfg or CONFIG_AUTO_SUBSCRIBE not in cfg:
        return True
    return bool(cfg.get(CONFIG_AUTO_SUBSCRIBE))


def normalize_subscribers(raw: Any) -> list[str]:
    """Нормализация списка chat_id: trim, без пустых, уникальные с сохранением порядка."""
    if raw is None:
        return []
    items: list[Any]
    if isinstance(raw, str):
        # Удобный ввод: строки через запятую / перевод строки
        items = [p for p in raw.replace(";", ",").replace("\n", ",").split(",")]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        chat_id = str(item).strip()
        if not chat_id or chat_id in seen:
            continue
        seen.add(chat_id)
        out.append(chat_id)
    return out


def recipient_chat_ids(cfg: dict[str, Any] | None) -> list[str]:
    """Уникальный список chat_id: primary + subscribers."""
    cfg = cfg or {}
    ids: list[str] = []
    seen: set[str] = set()

    primary = str(cfg.get("telegram_chat_id") or "").strip()
    if primary:
        ids.append(primary)
        seen.add(primary)

    for chat_id in normalize_subscribers(cfg.get(CONFIG_SUBSCRIBERS)):
        if chat_id in seen:
            continue
        seen.add(chat_id)
        ids.append(chat_id)
    return ids


def is_chat_allowed(cfg: dict[str, Any] | None, chat_id: str) -> bool:
    chat_id = str(chat_id or "").strip()
    if not chat_id:
        return False
    return chat_id in recipient_chat_ids(cfg)


def merge_subscriber(cfg: dict[str, Any], chat_id: str) -> dict[str, Any]:
    """Идемпотентно добавить chat_id в telegram_subscribers; вернуть новый cfg."""
    chat_id = str(chat_id or "").strip()
    out = dict(cfg or {})
    if not chat_id:
        return out
    if is_chat_allowed(out, chat_id):
        return out
    subs = normalize_subscribers(out.get(CONFIG_SUBSCRIBERS))
    subs.append(chat_id)
    out[CONFIG_SUBSCRIBERS] = normalize_subscribers(subs)
    return out


def remove_subscriber(cfg: dict[str, Any], chat_id: str) -> dict[str, Any]:
    """Убрать chat_id из subscribers. Primary (telegram_chat_id) не трогаем."""
    chat_id = str(chat_id or "").strip()
    out = dict(cfg or {})
    if not chat_id:
        return out
    subs = [s for s in normalize_subscribers(out.get(CONFIG_SUBSCRIBERS)) if s != chat_id]
    out[CONFIG_SUBSCRIBERS] = subs
    return out
