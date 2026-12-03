"""Низкоуровневая отправка в один chat_id (не broadcast всем recipients)."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from impulse_platform.notify.telegram import API, _tg_error

log = logging.getLogger(__name__)


def send_message(
    token: str,
    chat_id: str,
    text: str,
    *,
    reply_markup: dict[str, Any] | None = None,
) -> dict[str, Any]:
    token = (token or "").strip()
    chat_id = str(chat_id or "").strip()
    if not token or not chat_id:
        return {"ok": False, "error": "token_or_chat_missing"}
    body: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        body["reply_markup"] = reply_markup
    try:
        r = httpx.post(
            API.format(token=token, method="sendMessage"),
            json=body,
            timeout=20.0,
        )
        if r.is_success:
            return {"ok": True}
        return {"ok": False, "error": _tg_error(r)}
    except Exception as exc:  # noqa: BLE001
        log.warning("tg_send message failed: %s", exc)
        return {"ok": False, "error": str(exc)}


def send_photo(
    token: str,
    chat_id: str,
    png: bytes,
    caption: str = "",
    *,
    reply_markup: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """sendPhoto с PNG (как HIT-алерты). caption до 1024 символов Telegram."""
    token = (token or "").strip()
    chat_id = str(chat_id or "").strip()
    if not token or not chat_id or not png:
        return {"ok": False, "error": "token_chat_or_png_missing"}
    data: dict[str, Any] = {
        "chat_id": chat_id,
        "caption": (caption or "")[:1024],
        "parse_mode": "HTML",
    }
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    try:
        r = httpx.post(
            API.format(token=token, method="sendPhoto"),
            data=data,
            files={"photo": ("chart.png", png, "image/png")},
            timeout=45.0,
        )
        if r.is_success:
            return {"ok": True}
        return {"ok": False, "error": _tg_error(r)}
    except Exception as exc:  # noqa: BLE001
        log.warning("tg_send photo failed: %s", exc)
        return {"ok": False, "error": str(exc)}


def esc(s: str) -> str:
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
