"""Обработчик Telegram LLM-аналитика: /start → меню пар → вопрос → анализ.

Порт TelegramAnalystHandler со старой platform под Bybit long/short.
"""

from __future__ import annotations

import logging
from typing import Any

from impulse_platform.domain import BotRecord
from impulse_platform.llm_analyst.hybrid import is_analyst, llm_cfg
from impulse_platform.llm_analyst import jobs as llm_jobs
from impulse_platform.llm_analyst import tg_keyboard as kb
from impulse_platform.llm_analyst import tg_state as state
from impulse_platform.llm_analyst.tg_instruments import (
    build_instrument_keyboard,
    keyboard_items,
    kind_selector_rows,
    menu_caption,
    parse_instrument_callback,
    parse_kind_callback,
    resolve_symbol,
    skip_user_question,
)
from impulse_platform.llm_analyst.tg_send import esc, send_message, send_photo
from impulse_platform.llm_analyst.telegram_btn import (
    answer_callback,
    parse_callback as parse_iall_callback,
)
from impulse_platform.notify.chat_access import (
    auto_subscribe_enabled,
    is_chat_allowed,
    merge_subscriber,
    remove_subscriber,
)

log = logging.getLogger(__name__)


class TelegramAnalystHandler:
    """Один хендлер на процесс; bybit/repo/scanner из app.state."""

    def __init__(self, app_state: Any) -> None:
        self._state = app_state

    # ---- entry points -------------------------------------------------

    def handle_update(self, bot: BotRecord, token: str, update: dict[str, Any]) -> None:
        if not is_analyst(bot):
            return
        token = (token or "").strip()
        if not token:
            return
        cq = update.get("callback_query")
        if isinstance(cq, dict):
            self.handle_callback(bot, token, cq)
            return
        msg = update.get("message") or update.get("edited_message")
        if isinstance(msg, dict):
            self.handle_message(bot, token, msg)

    def handle_message(self, bot: BotRecord, token: str, message: dict[str, Any]) -> None:
        chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        chat_id = str(chat.get("id") or "").strip()
        if not chat_id:
            return
        text = str(message.get("text") or "").strip()
        if not text:
            return

        command = text.split()[0].split("@")[0].lower()

        # /stop — отписка (primary chat_id не трогаем)
        if command == "/stop":
            self._unsubscribe(bot, chat_id)
            send_message(
                token,
                chat_id,
                "🔕 Подписка отключена. /start — подписаться снова (если автоподписка включена).",
                reply_markup=kb.main_markup(),
            )
            return

        if not self._authorize(bot, chat_id):
            if command == "/start" or kb.is_menu_trigger(text):
                send_message(
                    token,
                    chat_id,
                    "🔒 Автоподписка выключена. Добавьте этот chat_id в настройках бота на платформе.",
                    reply_markup=kb.main_markup(),
                )
            return

        if kb.is_menu_trigger(text):
            self._open_instrument_menu(bot, token, chat_id)
            return

        cur = state.get(bot.id, chat_id)
        if cur["step"] == state.STEP_AWAIT_QUESTION and cur.get("instrument"):
            question = "" if kb.is_skip_trigger(text) else text
            self._start_analysis(bot, token, chat_id, str(cur["instrument"]), question)
            return

        if cur["step"] == state.STEP_ANALYZING:
            send_message(
                token,
                chat_id,
                f"⏳ Анализ ещё выполняется. Подождите или {kb.menu_hint()} для нового выбора.",
                reply_markup=kb.main_markup(),
            )
            return

        # Любое другое сообщение → приветствие + меню
        name = bot.settings.name or "LLM Analyst"
        send_message(
            token,
            chat_id,
            f"Привет! Я <b>{esc(name)}</b> (Bybit long/short).\n\n"
            f"{kb.menu_hint()} — выбрать инструмент для анализа.",
            reply_markup=kb.main_markup(),
        )
        self._send_instrument_menu(bot, token, chat_id)

    def handle_callback(self, bot: BotRecord, token: str, callback: dict[str, Any]) -> None:
        callback_id = str(callback.get("id") or "")
        data = str(callback.get("data") or "")
        msg = callback.get("message") if isinstance(callback.get("message"), dict) else {}
        chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
        chat_id = str(chat.get("id") or "").strip()

        if not chat_id or not self._authorize(bot, chat_id):
            answer_callback(token, callback_id, "Нет доступа")
            return

        if data == "cmd:menu":
            self._open_instrument_menu(bot, token, chat_id)
            answer_callback(token, callback_id)
            return

        # Вид списка: товары / форекс / оба / топ+новые. Тот же хендлер, что рисует меню.
        kind = parse_kind_callback(data)
        if kind is not None:
            state.put(bot.id, chat_id, {"step": state.STEP_MENU, "menu_kind": kind})
            self._send_instrument_menu(bot, token, chat_id)
            answer_callback(token, callback_id)
            return

        if data == "cmd:skip":
            cur = state.get(bot.id, chat_id)
            if cur["step"] == state.STEP_AWAIT_QUESTION and cur.get("instrument"):
                self._start_analysis(bot, token, chat_id, str(cur["instrument"]), "")
                answer_callback(token, callback_id, "Без вопроса")
            else:
                answer_callback(token, callback_id, "Сначала выберите инструмент")
            return

        # Выбор пары: ins:BTCUSDT
        raw_ins = parse_instrument_callback(data)
        if raw_ins is not None:
            symbol = resolve_symbol(raw_ins)
            if symbol is None:
                answer_callback(token, callback_id, "Инструмент недоступен")
                self._send_instrument_menu(bot, token, chat_id)
                return

            cfg = llm_cfg(bot)
            if skip_user_question(cfg):
                self._start_analysis(bot, token, chat_id, symbol, "")
                answer_callback(token, callback_id, symbol)
                return

            state.put(
                bot.id,
                chat_id,
                {"step": state.STEP_AWAIT_QUESTION, "instrument": symbol},
            )
            send_message(
                token,
                chat_id,
                f"❓ <b>Ваш вопрос по {esc(symbol)}</b>?\n\n"
                f"Напишите текст, {kb.skip_hint()} — анализ без вопроса. "
                f"{kb.menu_hint()} — вернуться к списку.",
                reply_markup=kb.await_question_markup(),
            )
            # Дублируем inline skip/menu под вопросом
            send_message(
                token,
                chat_id,
                "Быстрые действия:",
                reply_markup={"inline_keyboard": kb.inline_await_question_rows()},
            )
            answer_callback(token, callback_id, symbol)
            return

        # iall: — повторный анализ с кнопки под ответом / гибридом
        parsed = parse_iall_callback(data)
        if parsed is not None:
            analyst_id, symbol = parsed
            target = self._state.repo.get(analyst_id) if analyst_id != bot.id else bot
            if target is None or not is_analyst(target):
                target = bot
            answer_callback(token, callback_id, "Запускаю LLM…")
            self._start_analysis(
                target,
                token,
                chat_id,
                symbol,
                llm_cfg(target).user_question_default or "",
            )
            return

        answer_callback(token, callback_id)

    # ---- internals ----------------------------------------------------

    def _authorize(self, bot: BotRecord, chat_id: str) -> bool:
        """Подписчик или автоподписка → True. При автоподписке пишем в MySQL."""
        imp = dict(bot.settings.impulse or {})
        if is_chat_allowed(imp, chat_id):
            return True
        if not auto_subscribe_enabled(imp):
            return False
        bot.settings.impulse = merge_subscriber(imp, chat_id)
        try:
            self._state.repo.save(bot)
        except Exception as exc:  # noqa: BLE001
            log.warning("tg authorize save failed: %s", exc)
        return True

    def _unsubscribe(self, bot: BotRecord, chat_id: str) -> None:
        imp = dict(bot.settings.impulse or {})
        bot.settings.impulse = remove_subscriber(imp, chat_id)
        try:
            self._state.repo.save(bot)
        except Exception as exc:  # noqa: BLE001
            log.warning("tg unsubscribe save failed: %s", exc)

    def _open_instrument_menu(self, bot: BotRecord, token: str, chat_id: str) -> None:
        state.put(bot.id, chat_id, {"step": state.STEP_MENU, "instrument": None})
        send_message(
            token,
            chat_id,
            f"📋 Выберите инструмент из списка ниже ({kb.menu_hint()} — обновить).",
            reply_markup=kb.main_markup(),
        )
        self._send_instrument_menu(bot, token, chat_id)

    def _send_instrument_menu(self, bot: BotRecord, token: str, chat_id: str) -> None:
        # bybit — тот же BybitMarketData, что создаёт api.app на app.state.
        bybit = getattr(self._state, "bybit", None)
        kind = state.get(bot.id, chat_id).get("menu_kind") or "all"
        menu = keyboard_items(bot, bybit=bybit, kind=str(kind))
        if int(menu.get("total") or 0) == 0:
            send_message(
                token,
                chat_id,
                "Нет инструментов для меню. Задайте whitelist в Universe "
                "или уменьшите фильтры / дождитесь Bybit tickers.",
                reply_markup=kb.main_markup(),
            )
            return
        keyboard = kind_selector_rows(str(menu.get("kind") or kind))
        keyboard.extend(build_instrument_keyboard(menu))
        keyboard.append(kb.inline_instrument_footer_row())
        result = send_message(
            token,
            chat_id,
            f"{menu_caption(str(menu.get('kind') or kind), int(menu['total']))}\n"
            f"{kb.menu_hint()} — обновить список",
            reply_markup={"inline_keyboard": keyboard},
        )
        if not result.get("ok"):
            send_message(
                token,
                chat_id,
                f"❌ Не удалось показать список: {esc(str(result.get('error') or 'ошибка'))}",
                reply_markup=kb.main_markup(),
            )

    def _start_analysis(
        self,
        bot: BotRecord,
        token: str,
        chat_id: str,
        symbol: str,
        question: str,
    ) -> None:
        symbol = resolve_symbol(symbol) or symbol.upper()
        state.put(bot.id, chat_id, {"step": state.STEP_ANALYZING, "instrument": symbol})
        send_message(
            token,
            chat_id,
            f"⏳ Анализирую <b>{esc(symbol)}</b>… (обычно 15–90 сек)",
            reply_markup=kb.main_markup(),
        )
        # Очередь worker'ов (не unbounded daemon-thread) — см. llm_analyst.jobs
        llm_jobs.submit(
            self._run_analysis_job,
            bot_id=bot.id,
            token=token,
            chat_id=chat_id,
            symbol=symbol,
            question=question,
        )

    def _run_analysis_job(
        self,
        *,
        bot_id: str,
        token: str,
        chat_id: str,
        symbol: str,
        question: str,
    ) -> None:
        from impulse_platform.llm_analyst.chart_png import render_analyst_chart_png
        from impulse_platform.llm_analyst.service import LlmAnalyzeRequest, analyze_symbol_llm
        from impulse_platform.llm_analyst.telegram_btn import inline_keyboard_for_self

        bot = self._state.repo.get(bot_id)
        if bot is None or not is_analyst(bot):
            send_message(token, chat_id, "❌ Аналитик не найден.", reply_markup=kb.main_markup())
            state.put(bot_id, chat_id, {"step": state.STEP_MENU})
            return

        cfg = llm_cfg(bot)
        q = (question or "").strip() or (cfg.user_question_default or "")
        try:
            result = analyze_symbol_llm(
                LlmAnalyzeRequest(
                    bot=bot,
                    symbol=symbol,
                    user_question=q,
                    hybrid_source_signal=None,
                    scanner=getattr(self._state, "scanner", None),
                    repo=getattr(self._state, "repo", None),
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("tg analysis failed bot=%s sym=%s: %s", bot_id, symbol, exc)
            send_message(
                token,
                chat_id,
                f"❌ Ошибка анализа <b>{esc(symbol)}</b>\n{esc(str(exc))}",
                reply_markup=kb.main_markup(),
            )
            state.put(bot_id, chat_id, {"step": state.STEP_MENU, "instrument": None})
            return

        if not result.get("ok"):
            send_message(
                token,
                chat_id,
                f"❌ Ошибка анализа <b>{esc(symbol)}</b>\n"
                f"{esc(str(result.get('error') or 'unknown'))}",
                reply_markup=kb.main_markup(),
            )
            state.put(bot_id, chat_id, {"step": state.STEP_MENU, "instrument": None})
            return

        side = str(result.get("side") or "?").upper()
        body = esc(str(result.get("analysis_text") or ""))
        billing = str(result.get("billing_label") or "")
        header = f"🧠 <b>LLM анализ {esc(symbol)}</b> · {side}\n\n"
        footer = f"\n\n💰 {esc(billing)}" if billing else ""
        caption = header + body + footer
        markup = None
        if cfg.telegram_llm_button_enabled:
            markup = inline_keyboard_for_self(bot.id, symbol)

        # PNG со свечами + chart_levels (как на старой platform)
        sent_photo = False
        if bool(getattr(cfg, "telegram_send_chart", True)):
            candles = result.get("_candles_for_chart") or []
            levels = result.get("chart_levels") if isinstance(result.get("chart_levels"), dict) else {}
            png = render_analyst_chart_png(
                symbol,
                candles,
                levels,
                title_suffix=side,
            )
            if png:
                # caption Telegram ≤1024; длинный текст — отдельным сообщением
                if len(caption) <= 1024:
                    photo_res = send_photo(
                        token, chat_id, png, caption, reply_markup=kb.main_markup()
                    )
                    sent_photo = bool(photo_res.get("ok"))
                    if sent_photo and markup:
                        send_message(token, chat_id, "Повторить анализ:", reply_markup=markup)
                else:
                    photo_res = send_photo(token, chat_id, png, header[:200])
                    sent_photo = bool(photo_res.get("ok"))
                    send_message(token, chat_id, caption, reply_markup=kb.main_markup())
                    if markup:
                        send_message(token, chat_id, "Повторить анализ:", reply_markup=markup)

        if not sent_photo:
            send_message(token, chat_id, caption, reply_markup=kb.main_markup())
            if markup:
                send_message(token, chat_id, "Повторить анализ:", reply_markup=markup)

        state.put(bot_id, chat_id, {"step": state.STEP_MENU, "instrument": None})
