"""Тесты multi-recipients Telegram (как TelegramChatAccess на platform)."""

from __future__ import annotations

from impulse_platform.notify.chat_access import (
    auto_subscribe_enabled,
    merge_subscriber,
    normalize_subscribers,
    recipient_chat_ids,
    remove_subscriber,
)
from impulse_platform.notify.telegram import TelegramNotifier, apply_discovered_subscribers


def test_auto_subscribe_defaults_to_true() -> None:
    assert auto_subscribe_enabled({}) is True
    assert auto_subscribe_enabled({"telegram_auto_subscribe": True}) is True
    assert auto_subscribe_enabled({"telegram_auto_subscribe": False}) is False


def test_recipients_merge_primary_and_subscribers() -> None:
    ids = recipient_chat_ids(
        {
            "telegram_chat_id": "111",
            "telegram_subscribers": ["222", "111", " 333 "],
        }
    )
    assert ids == ["111", "222", "333"]


def test_normalize_subscribers_from_string() -> None:
    assert normalize_subscribers("a, b\nc") == ["a", "b", "c"]


def test_merge_and_remove_subscriber() -> None:
    cfg = {"telegram_chat_id": "100", "telegram_subscribers": []}
    cfg = merge_subscriber(cfg, "200")
    assert recipient_chat_ids(cfg) == ["100", "200"]
    cfg = merge_subscriber(cfg, "200")  # идемпотентно
    assert cfg["telegram_subscribers"] == ["200"]
    cfg = remove_subscriber(cfg, "100")  # primary не трогаем
    assert recipient_chat_ids(cfg) == ["100", "200"]
    cfg = remove_subscriber(cfg, "200")
    assert recipient_chat_ids(cfg) == ["100"]


def test_apply_discovered_respects_auto_flag() -> None:
    chats = [{"id": "9"}, {"id": "8"}]
    cfg_on, added = apply_discovered_subscribers(
        {"telegram_chat_id": "1", "telegram_auto_subscribe": True}, chats
    )
    assert set(added) == {"9", "8"}
    assert recipient_chat_ids(cfg_on) == ["1", "9", "8"]

    cfg_off, added_off = apply_discovered_subscribers(
        {"telegram_chat_id": "1", "telegram_auto_subscribe": False}, chats
    )
    assert added_off == []
    assert recipient_chat_ids(cfg_off) == ["1"]


def test_notifier_requires_recipients() -> None:
    assert TelegramNotifier(token="t", chat_id="").enabled is False
    assert TelegramNotifier(token="t", recipients=["1", "2"]).enabled is True
    assert TelegramNotifier.from_impulse_cfg(
        {
            "telegram_bot_token": "t",
            "telegram_chat_id": "1",
            "telegram_subscribers": ["2"],
        }
    ).recipients == ["1", "2"]
