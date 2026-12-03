"""Очередь LLM-задач: общий ThreadPoolExecutor вместо голых daemon-thread.

Длинные OpenRouter-вызовы (15–120 сек) не блокируют getUpdates-поллер.
При нагрузке задачи ждут свободный worker, а не плодят неограниченные потоки.
"""

from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

log = logging.getLogger(__name__)

# Сколько параллельных OpenRouter-запросов на процесс (hybrid + Telegram).
_MAX_WORKERS = 4
_executor: ThreadPoolExecutor | None = None


def start(*, max_workers: int = _MAX_WORKERS) -> None:
    """Поднять пул при lifespan API. Идемпотентно."""
    global _executor
    if _executor is not None:
        return
    n = max(1, min(16, int(max_workers or _MAX_WORKERS)))
    _executor = ThreadPoolExecutor(max_workers=n, thread_name_prefix="llm-analyst")
    log.info("llm_analyst queue started workers=%s", n)


def stop(*, wait: bool = False) -> None:
    """Остановить пул при shutdown API."""
    global _executor
    if _executor is None:
        return
    try:
        _executor.shutdown(wait=wait, cancel_futures=not wait)
    except TypeError:
        # Python <3.9 cancel_futures нет
        _executor.shutdown(wait=wait)
    _executor = None
    log.info("llm_analyst queue stopped")


def submit(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future[Any]:
    """Поставить задачу в очередь. Если пул ещё не стартовал — ленивый start."""
    if _executor is None:
        start()
    assert _executor is not None
    return _executor.submit(fn, *args, **kwargs)


def stats() -> dict[str, Any]:
    ex = _executor
    return {
        "running": ex is not None,
        "max_workers": getattr(ex, "_max_workers", None) if ex else 0,
    }
