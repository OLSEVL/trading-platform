"""Простой in-process event bus для live WS push в UI."""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

# Подписчик: (bot_id, kind, payload, event_meta) → None
EventListener = Callable[[str, str, dict[str, Any], dict[str, Any]], None]


class EventBus:
    """Кольцо событий на бота; UI забирает через /api/bots/{id}/events?after=seq.

    Глобальные listeners — для Chrome-расширения (/extension-live) и др. fan-out.
    """

    def __init__(self, maxlen: int = 500) -> None:
        self._maxlen = maxlen
        self._seqs: dict[str, int] = defaultdict(int)
        self._rings: dict[str, deque[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._listeners: list[EventListener] = []

    def subscribe(self, listener: EventListener) -> None:
        """Подписка на все publish (вызывается синхронно в потоке publish)."""
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    def unsubscribe(self, listener: EventListener) -> None:
        with self._lock:
            self._listeners = [x for x in self._listeners if x is not listener]

    def publish(self, bot_id: str, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._seqs[bot_id] = int(self._seqs[bot_id]) + 1
            seq = self._seqs[bot_id]
            ev = {
                "seq": seq,
                "ts": time.time(),
                "kind": kind,  # signal | trade_open | trade_close | log
                "payload": payload,
            }
            ring = self._rings.setdefault(bot_id, deque(maxlen=self._maxlen))
            ring.append(ev)
            listeners = list(self._listeners)
        # Вне lock — listener не должен блокировать publish надолго
        for fn in listeners:
            try:
                fn(str(bot_id), str(kind), payload if isinstance(payload, dict) else {}, ev)
            except Exception:  # noqa: BLE001
                log.exception("EventBus listener failed kind=%s bot=%s", kind, bot_id)
        return ev

    def since(self, bot_id: str, after: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            ring = list(self._rings.get(bot_id) or [])
        out = [e for e in ring if int(e["seq"]) > int(after)]
        return out[: max(1, min(500, limit))]
