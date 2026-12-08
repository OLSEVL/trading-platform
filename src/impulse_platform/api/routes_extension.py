"""WebSocket для Chrome-расширения сигналов: /extension-live.

Протокол (JSON):
  server → client: {op:hello, bots:[...]} затем последние signal
  server → client: {op:signal, ...}
  client → server: {op:ping} → {op:pong}
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect

log = logging.getLogger(__name__)
router = APIRouter(tags=["extension"])


def _hub(request_or_ws: Any) -> Any:
    return request_or_ws.app.state.extension_hub


@router.websocket("/extension-live")
async def extension_live(ws: WebSocket) -> None:
    """Live-лента сигналов для Chrome-расширения (без auth, LAN/локальный host)."""
    await ws.accept()
    hub = ws.app.state.extension_hub
    # Привязка loop на первом клиенте (если lifespan не успел)
    try:
        loop = asyncio.get_running_loop()
        hub.bind(loop=loop, repo=ws.app.state.repo)
    except Exception:  # noqa: BLE001
        pass

    q: asyncio.Queue = asyncio.Queue(maxsize=256)
    hub.register_client(q)
    log.info("extension-live: client connected")

    stop = asyncio.Event()

    async def _sender() -> None:
        while not stop.is_set():
            try:
                msg = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            await ws.send_json(msg)

    async def _receiver() -> None:
        while not stop.is_set():
            raw = await ws.receive_json()
            if not isinstance(raw, dict):
                continue
            if str(raw.get("op") or "") == "ping":
                await ws.send_json({"op": "pong", "ts": raw.get("ts")})

    try:
        bots = hub.bots_snapshot()
        await ws.send_json({"op": "hello", "bots": bots})
        # История: от старых к новым
        for msg in reversed(hub.recent_signals(100)):
            await ws.send_json(msg)

        sender = asyncio.create_task(_sender(), name="ext-sender")
        receiver = asyncio.create_task(_receiver(), name="ext-receiver")
        done, pending = await asyncio.wait(
            {sender, receiver},
            return_when=asyncio.FIRST_COMPLETED,
        )
        stop.set()
        for t in pending:
            t.cancel()
        for t in done:
            exc = t.exception() if not t.cancelled() else None
            if exc and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                log.warning("extension-live task error: %s", exc)
    except WebSocketDisconnect:
        log.info("extension-live: client disconnected")
    except Exception:  # noqa: BLE001
        log.exception("extension-live: connection error")
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass
    finally:
        stop.set()
        hub.unregister_client(q)


@router.get("/api/extension/bots")
def extension_bots(request: Request) -> dict[str, Any]:
    """HTTP-снимок списка ботов (options/debug)."""
    return {"bots": _hub(request).bots_snapshot()}


@router.post("/api/extension/test-signal")
def extension_test_signal(request: Request) -> dict[str, Any]:
    """Смоук: опубликовать тестовый сигнал в EventBus → WS-клиентам."""
    repo = request.app.state.repo
    bots = repo.list_bots()
    bot = next((b for b in bots if b.status == "running"), None) or (
        bots[0] if bots else None
    )
    if bot is None:
        return {"ok": False, "error": "no_bots"}
    payload = {
        "signal_type": "impulse",
        "symbol": str(bot.selected_symbol or "BTCUSDT"),
        "strategy_id": str(getattr(bot.settings, "strategy", "") or "test"),
        "kind": "max",
        "color": "green",
        "side": "long",
        "entry_regime": "test",
        "close": 1.0,
        "signal_timestamp": int(time.time()),
        "label": "extension test",
        "confidence": 0.91,
        "lvl_labels": ["TEST"],
    }
    # Через EventBus — тот же путь, что у сканера
    ev = request.app.state.events.publish(bot.id, "signal", payload)
    return {"ok": True, "bot_id": bot.id, "event": {"seq": ev.get("seq"), "kind": ev.get("kind")}}
