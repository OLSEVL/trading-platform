"""Ядро анализа: свечи → индикаторы → OpenRouter → вердикт long/short/none + chart_levels."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from impulse_platform.domain import BotRecord, LlmAnalystSettings
from impulse_platform.llm_analyst.chart_levels import (
    chart_levels_prompt_section,
    normalize as normalize_chart_levels,
    split_assistant_response,
)
from impulse_platform.llm_analyst.hybrid import llm_cfg
from impulse_platform.llm_analyst.indicators_ctx import build_indicator_summaries
from impulse_platform.llm_analyst.openrouter import (
    OpenRouterError,
    chat_completion,
    extract_assistant_content,
)
from impulse_platform.llm_analyst.prompts import (
    DEFAULT_USER_QUESTION,
    default_system_prompt,
    hybrid_system_section,
)

log = logging.getLogger(__name__)


@dataclass
class LlmAnalyzeRequest:
    """Вход analyze_symbol_llm.

    scanner опционален: если есть — берём M1/MTF из его кэша/архива;
    иначе нужны m1_candles (или пустой анализ упадёт с ошибкой).
    repo — для записи bot_llm_logs (если llm_logs_enabled).
    """

    bot: BotRecord
    symbol: str
    user_question: str | None = None
    hybrid_source_signal: dict[str, Any] | None = None
    m1_candles: list[dict[str, Any]] | None = None
    scanner: Any = None
    # Переопределение indicator_ids на один запрос (иначе из settings)
    indicator_ids: list[str] | None = None
    # BotsRepository — опционально; если нет, пробуем scanner.repo
    repo: Any = None


@dataclass
class LlmAnalyzeResult:
    ok: bool
    symbol: str
    side: str | None = None
    confidence: float | None = None
    analysis_text: str = ""
    model: str = ""
    latency_ms: int = 0
    billing_label: str = ""
    error: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    # Нормализованные уровни для PNG / UI (levels/zones/entry)
    chart_levels: dict[str, Any] = field(
        default_factory=lambda: {"levels": [], "zones": [], "entry": None}
    )
    chart_levels_ok: bool = False
    chart_levels_message: str | None = None
    # Свечи для рендера PNG (последние N M1)
    candles_for_chart: list[dict[str, Any]] = field(default_factory=list)
    llm_log_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "symbol": self.symbol,
            "side": self.side,
            "confidence": self.confidence,
            "analysis_text": self.analysis_text,
            "model": self.model,
            "latency_ms": self.latency_ms,
            "billing_label": self.billing_label,
            "error": self.error,
            "raw": self.raw,
            "chart_levels": self.chart_levels,
            "chart_levels_ok": self.chart_levels_ok,
            "chart_levels_message": self.chart_levels_message,
            # candles_for_chart не отдаём в API по умолчанию (объём) — только внутри процесса
            "llm_log_id": self.llm_log_id,
        }


def analyze_symbol_llm(req: LlmAnalyzeRequest) -> dict[str, Any]:
    """Полный цикл LLM-анализа. Возвращает dict (удобно для API/Telegram).

    В dict дополнительно кладём _candles_for_chart для Telegram PNG
    (подчёркивание — не для сериализации наружу без нужды).
    """
    result = _analyze(req)
    out = result.as_dict()
    out["_candles_for_chart"] = result.candles_for_chart
    return out


def _analyze(req: LlmAnalyzeRequest) -> LlmAnalyzeResult:
    bot = req.bot
    symbol = str(req.symbol or "").upper().strip()
    if not symbol:
        return LlmAnalyzeResult(ok=False, symbol="", error="symbol_required")

    cfg = llm_cfg(bot)
    t0 = time.perf_counter()
    want_levels = bool(getattr(cfg, "include_chart_levels", True))

    try:
        m1, mtf = _load_candles(req, cfg)
    except Exception as exc:  # noqa: BLE001
        return LlmAnalyzeResult(ok=False, symbol=symbol, error=f"candles: {exc}")

    if len(m1) < 20:
        return LlmAnalyzeResult(
            ok=False, symbol=symbol, error=f"мало M1 свечей ({len(m1)})"
        )

    # Индикаторы по M1 (компактный снимок для промпта)
    ind_ids = (
        list(req.indicator_ids)
        if req.indicator_ids is not None
        else list(cfg.indicator_ids or [])
    )
    indicator_summaries = build_indicator_summaries(m1, ind_ids, interval="1")

    closed = m1[:-1] if len(m1) > 1 else m1
    partial = m1[-1] if m1 else None

    system = (cfg.system_prompt or "").strip() or default_system_prompt(
        short=bool(cfg.short_prompt_mode)
    )
    if req.hybrid_source_signal:
        system = system + hybrid_system_section(short=bool(cfg.short_prompt_mode))
    # Уровни для PNG/UI — секция в конце system (как на старой platform)
    if want_levels:
        system = system + chart_levels_prompt_section()

    question = (req.user_question or "").strip() or (
        cfg.user_question_default or DEFAULT_USER_QUESTION
    )

    payload: dict[str, Any] = {
        "instrument": symbol,
        "market": "bybit_usdt_perp",
        "user_question": question,
        "closed_candles_m1": _trim_ohlc(closed, cfg.m1_take),
        "partial_candle_m1": _ohlc_one(partial) if partial else None,
        "mtf": {
            "enabled": bool(cfg.mtf_enabled),
            "m1_closed": _trim_ohlc(mtf.get("1") or closed, cfg.m1_take),
            "m5_closed": _trim_ohlc(mtf.get("5") or [], cfg.m5_take),
            "m15_closed": _trim_ohlc(mtf.get("15") or [], cfg.m15_take),
            "h1_closed": _trim_ohlc(mtf.get("60") or [], cfg.h1_take),
        },
        "indicator_summaries": indicator_summaries or None,
        "response_format": (
            "short_verdict_russian" if cfg.short_prompt_mode else "text_plus_chart_levels"
        ),
    }
    if req.hybrid_source_signal:
        payload["hybrid_source_signal"] = req.hybrid_source_signal

    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        },
    ]

    # Для bot_llm_logs / страницы логов: messages как ушло в OpenRouter + meta.
    # User JSON с OHLC может быть большим — MEDIUMTEXT выдержит; UI при списке ужимает.
    request_log = {
        "model": cfg.model,
        "temperature": float(cfg.temperature),
        "max_tokens": int(cfg.max_tokens),
        "timeout_sec": int(cfg.timeout_sec),
        "messages": messages,
        "payload_meta": {
            "instrument": symbol,
            "user_question": question,
            "m1_n": len(payload["closed_candles_m1"] or []),
            "mtf_enabled": bool(cfg.mtf_enabled),
            "indicator_ids": ind_ids,
            "short_prompt_mode": bool(cfg.short_prompt_mode),
            "include_chart_levels": want_levels,
            "hybrid": bool(req.hybrid_source_signal),
        },
    }

    try:
        resp = chat_completion(
            model=cfg.model,
            messages=messages,
            temperature=float(cfg.temperature),
            max_tokens=int(cfg.max_tokens),
            timeout_sec=int(cfg.timeout_sec),
        )
    except OpenRouterError as exc:
        latency = int((time.perf_counter() - t0) * 1000)
        log_id = _persist_log(
            req,
            cfg,
            symbol=symbol,
            status="error",
            latency_ms=latency,
            request_json=request_log,
            response_text=None,
            usage=None,
            error_message=str(exc),
            chart_levels=None,
            side=None,
            confidence=None,
        )
        return LlmAnalyzeResult(
            ok=False,
            symbol=symbol,
            error=str(exc),
            model=cfg.model,
            latency_ms=latency,
            llm_log_id=log_id,
        )

    text = extract_assistant_content(resp) or ""
    latency = int((time.perf_counter() - t0) * 1000)
    if not text.strip():
        log_id = _persist_log(
            req,
            cfg,
            symbol=symbol,
            status="error",
            latency_ms=latency,
            request_json=request_log,
            response_text=text,
            usage=resp.get("usage") if isinstance(resp.get("usage"), dict) else None,
            error_message="empty_llm_content",
            chart_levels=None,
            side=None,
            confidence=None,
        )
        return LlmAnalyzeResult(
            ok=False,
            symbol=symbol,
            error="empty_llm_content",
            model=cfg.model,
            latency_ms=latency,
            llm_log_id=log_id,
        )

    # Отделить chart_levels от читаемого текста
    split = split_assistant_response(text)
    analysis_body = split["analysis_text"] or text
    parsed_levels = (
        normalize_chart_levels(split["chart_levels_raw"], split["fence_found"])
        if want_levels
        else {"ok": False, "message": None, "data": {"levels": [], "zones": [], "entry": None}}
    )

    side, confidence, analysis_text = _parse_verdict(
        analysis_body, short=bool(cfg.short_prompt_mode)
    )
    usage = resp.get("usage") if isinstance(resp.get("usage"), dict) else {}
    billing = _billing_label(usage)

    chart_data = parsed_levels.get("data") or {"levels": [], "zones": [], "entry": None}
    log_id = _persist_log(
        req,
        cfg,
        symbol=symbol,
        status="ok",
        latency_ms=latency,
        request_json=request_log,
        response_text=text,
        usage=usage,
        error_message=None,
        chart_levels=chart_data if parsed_levels.get("ok") else None,
        side=side,
        confidence=confidence,
    )

    return LlmAnalyzeResult(
        ok=True,
        symbol=symbol,
        side=side,
        confidence=confidence,
        analysis_text=analysis_text,
        model=cfg.model,
        latency_ms=latency,
        billing_label=billing,
        raw={"usage": usage, "finish_reason": _finish_reason(resp)},
        chart_levels=chart_data,
        chart_levels_ok=bool(parsed_levels.get("ok")),
        chart_levels_message=parsed_levels.get("message"),
        candles_for_chart=_trim_ohlc(m1, 90),
        llm_log_id=log_id,
    )


def _persist_log(
    req: LlmAnalyzeRequest,
    cfg: LlmAnalystSettings,
    *,
    symbol: str,
    status: str,
    latency_ms: int,
    request_json: dict[str, Any],
    response_text: str | None,
    usage: dict[str, Any] | None,
    error_message: str | None,
    chart_levels: dict[str, Any] | None,
    side: str | None,
    confidence: float | None,
) -> str | None:
    """Запись в bot_llm_logs. Ошибки логирования не валят анализ."""
    if not bool(getattr(cfg, "llm_logs_enabled", True)):
        return None
    repo = req.repo
    if repo is None and req.scanner is not None:
        repo = getattr(req.scanner, "repo", None)
    if repo is None or not hasattr(repo, "insert_llm_log"):
        return None
    try:
        return repo.insert_llm_log(
            bot_id=req.bot.id,
            instrument=symbol,
            provider="openrouter",
            model=cfg.model,
            status=status,
            latency_ms=latency_ms,
            request_json=request_json,
            response_text=response_text,
            usage_json=usage,
            error_message=error_message,
            chart_levels_json=chart_levels,
            side=side,
            confidence=confidence,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("llm_log insert failed: %s", exc)
        return None


def _load_candles(
    req: LlmAnalyzeRequest, cfg: LlmAnalystSettings
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """M1 + свёрнутый MTF. Предпочитаем scanner (тот же кэш, что у HIT)."""
    need = max(int(cfg.m1_take) + 5, 80)
    m1: list[dict[str, Any]] = []
    if req.m1_candles:
        m1 = [_ohlc_one(c) for c in req.m1_candles if c]
    elif req.scanner is not None:
        series, _src = req.scanner._ensure_series(req.symbol.upper(), "1", need)
        m1 = [
            c.model_dump() if hasattr(c, "model_dump") else dict(c)  # type: ignore[arg-type]
            for c in series
        ]
    if not m1:
        raise RuntimeError("нет M1 свечей (передайте m1_candles или scanner)")

    mtf: dict[str, list[dict[str, Any]]] = {}
    if cfg.mtf_enabled:
        takes = {
            "5": int(cfg.m5_take),
            "15": int(cfg.m15_take),
            "60": int(cfg.h1_take),
        }
        if req.scanner is not None:
            try:
                # Тот же fold, что у сканера (aggregate_m1_to_tf)
                folded = req.scanner._mtf_from_m1(m1, takes)
                mtf = {str(k): [_ohlc_one(x) for x in v] for k, v in folded.items()}
            except Exception:  # noqa: BLE001
                mtf = _fold_mtf_local(m1, cfg)
        else:
            mtf = _fold_mtf_local(m1, cfg)
    return m1, mtf


def _fold_mtf_local(
    m1: list[dict[str, Any]], cfg: LlmAnalystSettings
) -> dict[str, list[dict[str, Any]]]:
    """Простой fold M1→HTF без scanner (для тестов / API без кэша)."""
    out: dict[str, list[dict[str, Any]]] = {}
    for tf, take in (("5", cfg.m5_take), ("15", cfg.m15_take), ("60", cfg.h1_take)):
        sec = int(tf) * 60
        buckets: dict[int, dict[str, Any]] = {}
        for c in m1:
            t = int(c.get("time") or 0)
            if t <= 0:
                continue
            bt = t - (t % sec)
            b = buckets.get(bt)
            o, h, l, cl, v = (
                float(c["open"]),
                float(c["high"]),
                float(c["low"]),
                float(c["close"]),
                float(c.get("volume") or 0),
            )
            if b is None:
                buckets[bt] = {
                    "time": bt,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": cl,
                    "volume": v,
                }
            else:
                b["high"] = max(b["high"], h)
                b["low"] = min(b["low"], l)
                b["close"] = cl
                b["volume"] = float(b.get("volume") or 0) + v
        rows = [buckets[k] for k in sorted(buckets)]
        out[tf] = rows[-int(take) :] if take else rows
    return out


def _trim_ohlc(rows: list[dict[str, Any]], take: int) -> list[dict[str, Any]]:
    take = max(0, int(take or 0))
    slim = [_ohlc_one(r) for r in rows if r]
    if take and len(slim) > take:
        return slim[-take:]
    return slim


def _ohlc_one(c: Any) -> dict[str, Any]:
    if hasattr(c, "model_dump"):
        c = c.model_dump()
    if not isinstance(c, dict):
        return {}
    return {
        "time": int(c.get("time") or 0),
        "open": float(c.get("open") or 0),
        "high": float(c.get("high") or 0),
        "low": float(c.get("low") or 0),
        "close": float(c.get("close") or 0),
        "volume": float(c.get("volume") or 0),
    }


def _parse_verdict(
    text: str, *, short: bool
) -> tuple[str | None, float | None, str]:
    """Достаёт side/confidence из краткого текста или JSON."""
    analysis = text.strip()
    side: str | None = None
    confidence: float | None = None

    # JSON полный режим (legacy)
    if not short or analysis.startswith("{"):
        try:
            blob = analysis
            fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", analysis, re.S)
            if fence:
                blob = fence.group(1)
            elif analysis.lstrip().startswith("{"):
                blob = analysis[analysis.find("{") : analysis.rfind("}") + 1]
            data = json.loads(blob)
            if isinstance(data, dict) and ("side" in data or "analysis_text" in data):
                raw_side = str(data.get("side") or "").lower().strip()
                if raw_side in ("long", "short", "none"):
                    side = raw_side
                elif raw_side in ("call", "buy"):
                    side = "long"
                elif raw_side in ("put", "sell"):
                    side = "short"
                conf = data.get("confidence")
                if conf is not None:
                    try:
                        confidence = max(0.0, min(1.0, float(conf)))
                    except (TypeError, ValueError):
                        confidence = None
                analysis = str(data.get("analysis_text") or analysis)
        except (json.JSONDecodeError, ValueError):
            pass

    if side is None:
        m = re.search(
            r"(?:Рекомендация|Независимый вердикт)\s*:\s*(LONG|SHORT|NONE|long|short|none|CALL|PUT)",
            analysis,
            re.I,
        )
        if m:
            raw = m.group(1).lower()
            side = {"call": "long", "put": "short"}.get(raw, raw)

    if confidence is None:
        m = re.search(r"Вероятность успеха\s*:\s*(\d{1,3})\s*%", analysis, re.I)
        if m:
            confidence = max(0.0, min(1.0, int(m.group(1)) / 100.0))

    return side, confidence, analysis


def _billing_label(usage: dict[str, Any]) -> str:
    pt = usage.get("prompt_tokens") or usage.get("promptTokens")
    ct = usage.get("completion_tokens") or usage.get("completionTokens")
    if pt is None and ct is None:
        return ""
    return f"tokens in={pt or 0} out={ct or 0}"


def _finish_reason(resp: dict[str, Any]) -> str | None:
    choices = resp.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        r = choices[0].get("finish_reason") or choices[0].get("native_finish_reason")
        return str(r) if r else None
    return None
