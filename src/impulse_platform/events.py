"""Простой in-process event bus для live WS push в UI."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Any


class EventBus:
    """Кольцо событий на бота; UI забирает через /api/bots/{id}/events?after=seq."""

    def __init__(self, maxlen: int = 500) -> None:
        self._maxlen = maxlen
        self._seqs: dict[str, int] = defaultdict(int)
        self._rings: dict[str, deque[dict[str, Any]]] = {}
        self._lock = threading.Lock()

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
            return ev

    def since(self, bot_id: str, after: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            ring = list(self._rings.get(bot_id) or [])
        out = [e for e in ring if int(e["seq"]) > int(after)]
        return out[: max(1, min(500, limit))]
