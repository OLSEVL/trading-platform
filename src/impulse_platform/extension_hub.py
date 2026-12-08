"""Fan-out торговых сигналов в Chrome-расширение (WS /extension-live).

Без Redis: scanner → EventBus → ExtensionHub → asyncio.Queue клиентов.
Формат сообщений совместим со старым float.js (op=hello|signal|pong),
но без Pocket Option (instrument = Bybit symbol, side = long/short).
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque
from typing import Any

log = logging.getLogger(__name__)


def _safe_float(v: Any) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


class ExtensionHub:
    """История сигналов + рассылка в подключённые WS-клиенты расширения."""

    def __init__(self, *, history: int = 200) -> None:
        self._history: deque[dict[str, Any]] = deque(maxlen=max(20, int(history)))
        self._clients: list[asyncio.Queue] = []
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        # repo подставляется из lifespan (для имён ботов в hello/signal)
        self._repo: Any = None

    def bind(self, *, loop: asyncio.AbstractEventLoop, repo: Any) -> None:
        """Привязать event loop процесса и репозиторий ботов."""
        self._loop = loop
        self._repo = repo

    def attach_event_bus(self, events: Any) -> None:
        """Подписка на EventBus.publish — только kind=signal."""
        events.subscribe(self._on_bus_event)

    def _on_bus_event(
        self,
        bot_id: str,
        kind: str,
        payload: dict[str, Any],
        _ev: dict[str, Any],
    ) -> None:
        if kind != "signal":
            return
        msg = self._normalize_signal(bot_id, payload)
        if msg is None:
            return
        self._push(msg)

    def _bot_meta(self, bot_id: str) -> tuple[str, str]:
        """(name, strategy) из MySQL; при ошибке — пустые строки."""
        repo = self._repo
        if repo is None:
            return "", ""
        try:
            bot = repo.get(bot_id)
            if bot is None:
                return "", ""
            name = str(getattr(bot.settings, "name", "") or "")
            strat = str(getattr(bot.settings, "strategy", "") or "")
            return name, strat
        except Exception:  # noqa: BLE001
            return "", ""

    def _normalize_signal(
        self, bot_id: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        symbol = str(
            payload.get("symbol")
            or payload.get("instrument")
            or ""
        ).strip().upper()
        side = str(payload.get("side") or "").strip().lower()
        if not symbol or side not in ("long", "short", "call", "put", "buy", "sell"):
            return None
        # На всякий случай нормализуем устаревшие алиасы
        if side in ("call", "buy"):
            side = "long"
        elif side in ("put", "sell"):
            side = "short"

        name, strat = self._bot_meta(bot_id)
        label = str(payload.get("label") or payload.get("signal_type") or "").strip()
        strategy = str(payload.get("strategy_id") or strat or "").strip()
        conf = _safe_float(payload.get("confidence"))
        close = _safe_float(payload.get("close"))
        sl = _safe_float(payload.get("sl"))
        tp = _safe_float(payload.get("tp"))
        ts_raw = payload.get("signal_timestamp") or payload.get("ts")
        try:
            ts = int(ts_raw) if ts_raw is not None else int(time.time())
        except (TypeError, ValueError):
            ts = int(time.time())
        # signal_id: стабильный ключ для дедупа в UI
        sig_key = (
            f"{bot_id}:{symbol}:{side}:{ts}:"
            f"{payload.get('signal_type') or strategy}:{label}"
        )
        reason_parts: list[str] = []
        if label:
            reason_parts.append(label)
        if strategy and strategy not in reason_parts:
            reason_parts.append(strategy)
        lvl = payload.get("lvl_labels")
        if isinstance(lvl, list) and lvl:
            reason_parts.append(" ".join(str(x) for x in lvl[:4] if x))

        return {
            "op": "signal",
            "signal_id": sig_key,
            "bot_id": str(bot_id),
            "bot_name": name or str(bot_id),
            "bot_type": strategy,
            # instrument — как в старом расширении; symbol — явное поле Bybit
            "instrument": symbol,
            "symbol": symbol,
            "display_name": symbol,
            "side": side,
            "confidence": round(conf, 4) if conf is not None else None,
            "close": close,
            "sl": sl,
            "tp": tp,
            "reason": "; ".join(reason_parts) if reason_parts else None,
            "label": label or None,
            "strategy": strategy or None,
            "ts": ts,
            "lvl_labels": (
                [str(x) for x in lvl[:8]] if isinstance(lvl, list) else []
            ),
            "ui_url": f"/bots/{bot_id}?symbol={symbol}",
        }

    def _push(self, msg: dict[str, Any]) -> None:
        with self._lock:
            self._history.appendleft(msg)
            clients = list(self._clients)
            loop = self._loop
        if not clients:
            return
        if loop is None:
            log.warning("extension hub: no event loop, drop signal")
            return
        for q in clients:
            try:
                loop.call_soon_threadsafe(self._safe_put, q, msg)
            except Exception:  # noqa: BLE001
                log.exception("extension hub: schedule put failed")

    @staticmethod
    def _safe_put(q: asyncio.Queue, msg: dict[str, Any]) -> None:
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            # Переполненную очередь не блокируем — клиент отстаёт
            try:
                _ = q.get_nowait()
                q.put_nowait(msg)
            except Exception:  # noqa: BLE001
                pass

    def register_client(self, q: asyncio.Queue) -> None:
        with self._lock:
            if q not in self._clients:
                self._clients.append(q)

    def unregister_client(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._clients = [c for c in self._clients if c is not q]

    def recent_signals(self, limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit)))
        with self._lock:
            return list(self._history)[:lim]

    def bots_snapshot(self) -> list[dict[str, Any]]:
        """Список ботов для фильтра в UI расширения."""
        repo = self._repo
        if repo is None:
            return []
        try:
            bots = repo.list_bots()
        except Exception:  # noqa: BLE001
            return []
        out: list[dict[str, Any]] = []
        for b in bots:
            try:
                out.append(
                    {
                        "id": str(b.id),
                        "name": str(getattr(b.settings, "name", "") or b.id),
                        "status": str(b.status or "stopped"),
                        "strategy": str(getattr(b.settings, "strategy", "") or ""),
                    }
                )
            except Exception:  # noqa: BLE001
                continue
        return out
