"""Гибрид: HIT source-бота → LLM-аналитик с hybrid_source_signal."""

from __future__ import annotations

import logging
from typing import Any

from impulse_platform.domain import BotRecord, BotSignal, ImpulseSignal, LlmAnalystSettings
from impulse_platform.llm_analyst import jobs as llm_jobs

log = logging.getLogger(__name__)


def llm_cfg(bot: BotRecord) -> LlmAnalystSettings:
    """Нормализованные настройки llm_analyst (даже если в JSON лежит dict)."""
    raw = getattr(bot.settings, "llm_analyst", None)
    if isinstance(raw, LlmAnalystSettings):
        return raw
    if isinstance(raw, dict):
        return LlmAnalystSettings.model_validate(raw)
    return LlmAnalystSettings()


def is_analyst(bot: BotRecord) -> bool:
    return str(getattr(bot.settings, "strategy", "") or "") == "llm_analyst"


def find_hybrid_targets(repo: Any, source_bot_id: str) -> list[BotRecord]:
    """Running llm_analyst с hybrid_enabled и matching hybrid_source_bot_id."""
    source_bot_id = str(source_bot_id or "").strip()
    if not source_bot_id:
        return []
    out: list[BotRecord] = []
    for bot in repo.list_bots():
        if not is_analyst(bot):
            continue
        if bot.status != "running":
            continue
        cfg = llm_cfg(bot)
        if not cfg.hybrid_enabled:
            continue
        if str(cfg.hybrid_source_bot_id or "").strip() != source_bot_id:
            continue
        out.append(bot)
    return out


def resolve_analyst_for_telegram_button(repo: Any, source_bot: BotRecord) -> BotRecord | None:
    """Кого звать с inline-кнопки на алерте source-бота.

    1) impulse.telegram_analyst_bot_id (явный id аналитика);
    2) иначе первый running llm_analyst.
    """
    if is_analyst(source_bot):
        return source_bot
    imp = dict(source_bot.settings.impulse or {})
    configured = str(imp.get("telegram_analyst_bot_id") or "").strip()
    if configured:
        bot = repo.get(configured)
        if bot is not None and is_analyst(bot):
            return bot
    for bot in repo.list_bots():
        if is_analyst(bot) and bot.status == "running":
            return bot
    return None


def source_signal_payload(hit: BotSignal | ImpulseSignal, *, source_bot: BotRecord) -> dict[str, Any]:
    """Компактный hybrid_source_signal для LLM (без лишних полей)."""
    dump = hit.model_dump() if hasattr(hit, "model_dump") else dict(hit)  # type: ignore[arg-type]
    return {
        "source_bot_id": source_bot.id,
        "source_bot_name": source_bot.settings.name,
        "source_strategy": str(getattr(source_bot.settings, "strategy", "") or ""),
        "symbol": dump.get("symbol"),
        "side": dump.get("side"),
        "confidence": dump.get("confidence"),
        "label": dump.get("label"),
        "emoji": dump.get("emoji"),
        "strategy_id": dump.get("strategy_id") or dump.get("signal_type"),
        "close": dump.get("close"),
        "sl": dump.get("sl"),
        "tp": dump.get("tp"),
        "color": dump.get("color"),
        "lvl_labels": dump.get("lvl_labels"),
        "entry_ts": dump.get("entry_ts") or dump.get("ts"),
    }


def extract_recommendation_side(analysis_text: str) -> str | None:
    """Парсит «Рекомендация: LONG|SHORT|NONE» из текста LLM."""
    import re

    m = re.search(
        r"Рекомендация\s*:\s*(LONG|SHORT|NONE|long|short|none)",
        analysis_text or "",
        flags=re.IGNORECASE,
    )
    if not m:
        # JSON-контракт полного режима
        m2 = re.search(r'"side"\s*:\s*"(long|short|none)"', analysis_text or "", re.I)
        if not m2:
            return None
        return m2.group(1).lower()
    return m.group(1).lower()


def passes_publish_filter(
    cfg: LlmAnalystSettings,
    analysis_text: str,
    source_side: str | None,
) -> bool:
    """Фильтр публикации гибрид-ответа (как HybridAnalystConfig на platform)."""
    mode = str(cfg.hybrid_publish or "always")
    llm_side = extract_recommendation_side(analysis_text)
    if mode == "always":
        return True
    if mode == "long_short_only":
        return llm_side in ("long", "short")
    if mode == "agree_source":
        src = (source_side or "").lower().strip()
        # маппинг старых CALL/PUT на всякий случай
        if src in ("call", "buy"):
            src = "long"
        if src in ("put", "sell"):
            src = "short"
        return bool(llm_side and src and llm_side == src)
    return True


def maybe_dispatch_hybrid(
    *,
    repo: Any,
    scanner: Any,
    source_bot: BotRecord,
    hit: BotSignal | ImpulseSignal,
    candles: list[dict[str, Any]] | None = None,
) -> None:
    """Фоновый запуск гибрид-анализа для всех подходящих аналитиков.

    Не блокирует круг скана source-бота.
    """
    targets = find_hybrid_targets(repo, source_bot.id)
    if not targets:
        return
    payload = source_signal_payload(hit, source_bot=source_bot)
    symbol = str(payload.get("symbol") or "")
    if not symbol:
        return

    for analyst in targets:
        # Общая очередь llm_analyst (не daemon-thread на каждый HIT)
        llm_jobs.submit(
            _run_one_hybrid,
            repo=repo,
            scanner=scanner,
            analyst=analyst,
            symbol=symbol,
            hybrid_source=payload,
            candles=candles,
        )


def _run_one_hybrid(
    *,
    repo: Any,
    scanner: Any,
    analyst: BotRecord,
    symbol: str,
    hybrid_source: dict[str, Any],
    candles: list[dict[str, Any]] | None,
) -> None:
    from impulse_platform.llm_analyst.chart_png import render_analyst_chart_png
    from impulse_platform.llm_analyst.service import LlmAnalyzeRequest, analyze_symbol_llm
    from impulse_platform.llm_analyst.telegram_btn import inline_keyboard_for_self
    from impulse_platform.notify.telegram import TelegramNotifier

    cfg = llm_cfg(analyst)
    try:
        result = analyze_symbol_llm(
            LlmAnalyzeRequest(
                bot=analyst,
                symbol=symbol,
                user_question=cfg.user_question_default,
                hybrid_source_signal=hybrid_source,
                m1_candles=candles,
                scanner=scanner,
                repo=repo,
            )
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("hybrid_llm_failed analyst=%s symbol=%s err=%s", analyst.id, symbol, exc)
        try:
            scanner.log(analyst.id, f"hybrid {symbol}: ошибка LLM — {exc}", "error")
        except Exception:  # noqa: BLE001
            pass
        return

    text = str(result.get("analysis_text") or "")
    source_side = str(hybrid_source.get("side") or "")
    if not passes_publish_filter(cfg, text, source_side):
        try:
            scanner.log(
                analyst.id,
                f"hybrid {symbol}: пропуск публикации (filter={cfg.hybrid_publish})",
                "info",
            )
        except Exception:  # noqa: BLE001
            pass
        return

    # Telegram: рассылка гибрид-ответа + кнопка повторного самостоятельного анализа
    imp = dict(analyst.settings.impulse or {})
    if not imp.get("telegram_enabled"):
        try:
            scanner.log(analyst.id, f"hybrid {symbol}: LLM ok, TG выкл", "info")
        except Exception:  # noqa: BLE001
            pass
        return

    tg = TelegramNotifier.from_impulse_cfg(imp)
    if not tg.enabled:
        return

    llm_side = extract_recommendation_side(text) or str(result.get("side") or "?")
    header = (
        f"🔀 <b>Гибридный анализ {symbol}</b>\n"
        f"LLM: {llm_side.upper()} · Source: {hybrid_source.get('source_bot_name')} "
        f"→ {source_side}\n\n"
    )
    body = _escape(text)
    caption = header + body
    markup = (
        inline_keyboard_for_self(analyst.id, symbol)
        if cfg.telegram_llm_button_enabled
        else None
    )

    # PNG с уровнями, если включено
    if bool(getattr(cfg, "telegram_send_chart", True)):
        png = render_analyst_chart_png(
            symbol,
            result.get("_candles_for_chart") or candles or [],
            result.get("chart_levels") if isinstance(result.get("chart_levels"), dict) else {},
            title_suffix=str(llm_side).upper(),
        )
        if png:
            # broadcast_photo — через recipients; фолбэк на текст
            try:
                tg.broadcast_photo(png, caption[:200] if len(caption) > 1024 else caption)
                if len(caption) > 1024:
                    tg.broadcast_message(caption, reply_markup=markup)
                elif markup:
                    tg.broadcast_message("Повторить анализ:", reply_markup=markup)
                scanner.log(
                    analyst.id, f"hybrid {symbol}: PNG+TG ({llm_side})", "info"
                )
                return
            except Exception as exc:  # noqa: BLE001
                log.warning("hybrid png broadcast failed: %s", exc)

    tg.broadcast_message(caption, reply_markup=markup)
    try:
        scanner.log(analyst.id, f"hybrid {symbol}: отправлено в Telegram ({llm_side})", "info")
    except Exception:  # noqa: BLE001
        pass


def _escape(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
