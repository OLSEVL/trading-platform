"""Фоновый getUpdates для callback_query кнопок LLM-анализа.

Один поток на процесс: собирает токены running llm_analyst (+ source-ботов
с telegram_analyst_llm_enabled), long-pollит getUpdates, на iall:… запускает analyze.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

import httpx

from impulse_platform.llm_analyst.hybrid import is_analyst, llm_cfg
from impulse_platform.llm_analyst.telegram_btn import (
    answer_and_reply_analysis,
    answer_callback,
    parse_callback,
)
from impulse_platform.notify.telegram import API, delete_webhook

log = logging.getLogger(__name__)


class TelegramLlmPoller:
    """Daemon-поток: getUpdates → callback iall → LLM → reply."""

    def __init__(self, app_state: Any) -> None:
        self._state = app_state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # token → last update_id
        self._offsets: dict[str, int] = {}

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
        """Уникальные telegram_bot_token у running llm_analyst и source с кнопкой."""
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
            # Аналитик running — всегда слушаем его токен (кнопки на его ответах)
            if is_analyst(bot) and bot.status == "running":
                seen.add(token)
                out.append(token)
                continue
            # Source: кнопка включена и указан/есть аналитик
            if bot.status != "running":
                continue
            if imp.get("telegram_analyst_llm_enabled") is False:
                continue
            if not imp.get("telegram_enabled"):
                continue
            # Нужен хоть один аналитик, иначе callback бесполезен
            from impulse_platform.llm_analyst.hybrid import resolve_analyst_for_telegram_button

            if resolve_analyst_for_telegram_button(repo, bot) is None:
                continue
            seen.add(token)
            out.append(token)
        return out

    def _poll_token(self, token: str) -> None:
        delete_webhook(token)
        offset = self._offsets.get(token)
        params: dict[str, Any] = {"timeout": 8, "limit": 50}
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
            return
        payload = r.json() if r.content else {}
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, list):
            return
        for update in result:
            if not isinstance(update, dict):
                continue
            uid = update.get("update_id")
            if isinstance(uid, int):
                self._offsets[token] = uid + 1
            cq = update.get("callback_query")
            if isinstance(cq, dict):
                self._handle_callback(token, cq)

    def _handle_callback(self, token: str, cq: dict[str, Any]) -> None:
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

        cfg = llm_cfg(analyst)
        from impulse_platform.llm_analyst.service import LlmAnalyzeRequest, analyze_symbol_llm

        try:
            result = analyze_symbol_llm(
                LlmAnalyzeRequest(
                    bot=analyst,
                    symbol=symbol,
                    user_question=cfg.user_question_default,
                    hybrid_source_signal=None,  # кнопка = самостоятельный анализ
                    scanner=getattr(self._state, "scanner", None),
                )
            )
        except Exception as exc:  # noqa: BLE001
            answer_and_reply_analysis(
                token=token,
                chat_id=chat_id,
                callback_query_id=None,
                analysis_text=f"Ошибка LLM: {exc}",
                symbol=symbol,
                side="none",
                analyst_bot_id=analyst_id,
                button_enabled=cfg.telegram_llm_button_enabled,
            )
            return

        if not result.get("ok"):
            text = f"Ошибка: {result.get('error') or 'unknown'}"
        else:
            text = str(result.get("analysis_text") or "")

        answer_and_reply_analysis(
            token=token,
            chat_id=chat_id,
            callback_query_id=None,  # уже ответили «Анализирую…»
            analysis_text=text,
            symbol=symbol,
            side=result.get("side"),
            analyst_bot_id=analyst_id,
            button_enabled=cfg.telegram_llm_button_enabled,
            billing_label=str(result.get("billing_label") or ""),
        )
