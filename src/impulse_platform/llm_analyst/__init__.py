"""Гибридный LLM-аналитик для Bybit (порт Chart Analyst со старой platform).

Возможности:
- самостоятельный разбор символа (API / Telegram-кнопка);
- гибрид: HIT source-бота → LLM с hybrid_source_signal;
- подмешивание индикаторов из каталога (tv:smc_flow и др.) в payload;
- inline-кнопка в Telegram → callback poller.

Стороны: long / short / none (не CALL/PUT).
"""

from impulse_platform.llm_analyst.service import LlmAnalyzeRequest, analyze_symbol_llm

__all__ = ["LlmAnalyzeRequest", "analyze_symbol_llm"]
