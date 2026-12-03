"""FSM диалога Telegram-аналитика: menu → await_question → analyzing.

In-memory (процесс API). TTL 1ч. После рестарта диалог начинается с меню.
"""

from __future__ import annotations

import threading
import time
from typing import Any

STEP_MENU = "menu"
STEP_AWAIT_QUESTION = "await_question"
STEP_ANALYZING = "analyzing"

_TTL_SEC = 3600
_lock = threading.Lock()
# key → (expires_ts, state)
_store: dict[str, tuple[float, dict[str, Any]]] = {}


def _key(bot_id: str, chat_id: str) -> str:
    return f"{bot_id}:{str(chat_id).strip()}"


def _default() -> dict[str, Any]:
    return {"step": STEP_MENU, "instrument": None}


def get(bot_id: str, chat_id: str) -> dict[str, Any]:
    k = _key(bot_id, chat_id)
    now = time.time()
    with _lock:
        row = _store.get(k)
        if not row or row[0] < now:
            _store.pop(k, None)
            return _default()
        st = dict(row[1])
    return {
        "step": str(st.get("step") or STEP_MENU),
        "instrument": str(st["instrument"]) if st.get("instrument") else None,
    }


def put(bot_id: str, chat_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    cur = get(bot_id, chat_id)
    merged = {**cur, **patch}
    with _lock:
        _store[_key(bot_id, chat_id)] = (time.time() + _TTL_SEC, merged)
    return merged


def clear(bot_id: str, chat_id: str) -> None:
    with _lock:
        _store.pop(_key(bot_id, chat_id), None)
