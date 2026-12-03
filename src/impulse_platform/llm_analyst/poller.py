"""Фоновый getUpdates: меню пар /start + callback ins:/iall: + LLM-анализ.

Один поток на процесс. Для токена llm_analyst — полный TelegramAnalystHandler.
Для токена source-бота — только iall: (кнопка «Доп. анализ» на HIT).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import httpx

from impulse_platform.llm_analyst.hybrid import is_analyst, llm_cfg, resolve_analyst_for_telegram_button
from impulse_platform.llm_analyst.telegram_btn import (
    answer_and_reply_analysis,
    answer_callback,
    parse_callback,
)
from impulse_platform.llm_analyst.tg_handler import TelegramAnalystHandler
from impulse_platform.notify.telegram import API, delete_webhook

log = logging.getLogger(__name__)


class TelegramLlmPoller:
    """Daemon: getUpdates → handler (/start, меню, анализ) или iall: на source."""

    def __init__(self, app_state: Any) -> None:
        self._state = app_state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._offsets: dict[str, int] = {}
        self._handler = TelegramAnalystHandler(app_state)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="telegram-llm-poller", daemon=True
        )
        self._thread.start()
        log.info("TelegramLlmPoller started")

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=5.0)
        log.info("TelegramLlmPoller stopped")

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                tokens = self._collect_tokens()
                if not tokens:
                    self._stop.wait(3.0)
                    continue
                for token in tokens:
                    if self._stop.is_set():
                        break
                    self._poll_token(token)
            except Exception as exc:  # noqa: BLE001
                log.warning("TelegramLlmPoller loop error: %s", exc)
                self._stop.wait(2.0)

    def _collect_tokens(self) -> list[str]:
        repo = getattr(self._state, "repo", None)
        if repo is None:
            return []
        seen: set[str] = set()
        out: list[str] = []
        for bot in repo.list_bots():
            imp = dict(bot.settings.impulse or {})
            token = str(imp.get("telegram_bot_token") or "").strip()
            if not token or token in seen:
                continue
            if is_analyst(bot) and bot.status == "running" and imp.get("telegram_enabled"):
                seen.add(token)
                out.append(token)
                continue
            if bot.status != "running":
                continue
            if imp.get("telegram_analyst_llm_enabled") is False:
                continue
            if not imp.get("telegram_enabled"):
                continue
            if resolve_analyst_for_telegram_button(repo, bot) is None:
                continue
            seen.add(token)
            out.append(token)
        return out

    def _resolve_analyst_for_token(self, token: str) -> Any | None:
        """Running llm_analyst с этим telegram_bot_token."""
        for bot in self._state.repo.list_bots():
            if not is_analyst(bot) or bot.status != "running":
                continue
            imp = dict(bot.settings.impulse or {})
            if str(imp.get("telegram_bot_token") or "").strip() == token:
                return bot
        return None

    def _poll_token(self, token: str) -> None:
        # webhook снимаем редко — иначе лишний RTT каждый цикл
        if token not in self._offsets:
            delete_webhook(token)
        offset = self._offsets.get(token)
        import json as _json

        params: dict[str, Any] = {
            "timeout": 8,
            "limit": 50,
            # JSON-строка: httpx list → repeated keys Telegram не всегда ест
            "allowed_updates": _json.dumps(["message", "callback_query"]),
        }
        if offset is not None:
            params["offset"] = offset
        try:
            r = httpx.get(
                API.format(token=token, method="getUpdates"),
                params=params,
                timeout=20.0,
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("getUpdates failed: %s", exc)
            return
        if not r.is_success:
            err = ""
            try:
                err = r.text[:200]
            except Exception:  # noqa: BLE001
                pass
            log.warning("getUpdates HTTP %s: %s", r.status_code, err)
            return
        payload = r.json() if r.content else {}
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, list):
            return

        analyst = self._resolve_analyst_for_token(token)
        for update in result:
            if not isinstance(update, dict):
                continue
            uid = update.get("update_id")
            if isinstance(uid, int):
                self._offsets[token] = uid + 1
            try:
                if analyst is not None:
                    # Полный UX Chart Analyst на токене аналитика
                    self._handler.handle_update(analyst, token, update)
                else:
                    # Только iall: на токене source-бота
                    cq = update.get("callback_query")
                    if isinstance(cq, dict):
                        self._handle_iall_only(token, cq)
            except Exception as exc:  # noqa: BLE001
                log.warning("telegram update handle failed: %s", exc)

    def _handle_iall_only(self, token: str, cq: dict[str, Any]) -> None:
        data = str(cq.get("data") or "")
        parsed = parse_callback(data)
        if parsed is None:
            return
        analyst_id, symbol = parsed
        cq_id = str(cq.get("id") or "")
        msg = cq.get("message") if isinstance(cq.get("message"), dict) else {}
        chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
        chat_id = str(chat.get("id") or "")
        if not chat_id:
            return

        answer_callback(token, cq_id, text="Анализирую…")
        repo = self._state.repo
        analyst = repo.get(analyst_id)
        if analyst is None or not is_analyst(analyst):
            answer_and_reply_analysis(
                token=token,
                chat_id=chat_id,
                callback_query_id=None,
                analysis_text="Аналитик не найден или strategy≠llm_analyst.",
                symbol=symbol,
                side="none",
                analyst_bot_id=analyst_id,
                button_enabled=False,
            )
            return

        # Не блокируем getUpdates — та же очередь, что у /start меню
        cfg = llm_cfg(analyst)
        self._handler._start_analysis(
            analyst,
            token,
            chat_id,
            symbol,
            cfg.user_question_default or "",
        )
