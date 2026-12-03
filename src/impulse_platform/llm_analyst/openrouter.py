"""Минимальный OpenRouter HTTP-клиент (OpenAI-compatible chat/completions)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from impulse_platform.settings import get_settings

log = logging.getLogger(__name__)


class OpenRouterError(RuntimeError):
    """Ошибка ключа / HTTP / пустого ответа OpenRouter."""


def resolve_timeout_sec(bot_timeout: int | None = None) -> int:
    """Таймаут chat: из настроек бота или IMPULSE_OPENROUTER_TIMEOUT_SEC."""
    s = get_settings()
    mx = max(60, int(s.openrouter_timeout_sec_max or 600))
    if bot_timeout and int(bot_timeout) > 0:
        return max(30, min(mx, int(bot_timeout)))
    env = int(s.openrouter_timeout_sec or 120)
    return max(60, min(mx, env))


def chat_completion(
    *,
    model: str,
    messages: list[dict[str, str]],
    temperature: float = 0.2,
    max_tokens: int = 900,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """POST /chat/completions. Бросает OpenRouterError при сбое."""
    s = get_settings()
    api_key = (s.openrouter_api_key or "").strip()
    if not api_key:
        raise OpenRouterError(
            "IMPULSE_OPENROUTER_API_KEY не задан — добавьте ключ в .env"
        )

    base = (s.openrouter_base_url or "https://openrouter.ai/api/v1").rstrip("/")
    timeout = resolve_timeout_sec(timeout_sec)
    connect = min(30, max(10, int(timeout / 4)))

    headers: dict[str, str] = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if (s.openrouter_referer or "").strip():
        headers["HTTP-Referer"] = s.openrouter_referer.strip()
    if (s.openrouter_title or "").strip():
        headers["X-OpenRouter-Title"] = s.openrouter_title.strip()

    body = {
        "model": model,
        "messages": messages,
        "temperature": max(0.0, min(2.0, float(temperature))),
        "max_tokens": max(32, min(8192, int(max_tokens))),
        "stream": False,
    }
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=connect)) as client:
            r = client.post(f"{base}/chat/completions", headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise OpenRouterError(f"OpenRouter network error: {exc}") from exc

    if r.status_code >= 400:
        raise OpenRouterError(f"OpenRouter HTTP {r.status_code}: {r.text[:400]}")

    data = r.json() if r.content else None
    if not isinstance(data, dict):
        raise OpenRouterError("OpenRouter вернул не-JSON ответ")
    return data


def extract_assistant_content(response: dict[str, Any]) -> str | None:
    """Текст ассистента; учитывает reasoning-модели (content=null → reasoning)."""
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    if not isinstance(first, dict):
        return None
    message = first.get("message")
    if not isinstance(message, dict):
        return None

    content = _normalize_content(message.get("content"))
    if content:
        return content

    reasoning = str(message.get("reasoning") or "").strip()
    if reasoning:
        return reasoning

    details = message.get("reasoning_details")
    if isinstance(details, list):
        parts = [
            str(d.get("text") or "").strip()
            for d in details
            if isinstance(d, dict) and str(d.get("text") or "").strip()
        ]
        if parts:
            return "\n".join(parts)
    return None


def list_models() -> list[dict[str, Any]]:
    """Каталог моделей OpenRouter для UI select.

    Как на старой platform: id, name, pricing (USD/токен), pricing_label
    (USD за 1M in/out) и готовый label для <option>.
    """
    s = get_settings()
    base = (s.openrouter_base_url or "https://openrouter.ai/api/v1").rstrip("/")
    # /models большой — запасной таймаут
    timeout = max(30, min(120, int(s.openrouter_timeout_sec or 120)))
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.get(f"{base}/models")
            r.raise_for_status()
            payload = r.json()
    except Exception as exc:  # noqa: BLE001
        raise OpenRouterError(f"list models failed: {exc}") from exc

    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        mid = str(row.get("id") or "").strip()
        if not mid:
            continue
        name = str(row.get("name") or "").strip() or mid
        pricing = _normalize_pricing(row.get("pricing") if isinstance(row.get("pricing"), dict) else None)
        pricing_label = _format_pricing_label(pricing)
        out.append(
            {
                "id": mid,
                "name": name,
                "pricing": pricing,
                "pricing_label": pricing_label,
                # Готовая подпись option: «Name — id · in $X/M · out $Y/M»
                "label": _model_select_label(mid, name, pricing_label),
            }
        )
    out.sort(key=lambda x: str(x["name"]).lower())
    return out


def _normalize_pricing(raw: dict[str, Any] | None) -> dict[str, float | None] | None:
    """OpenRouter pricing: USD за 1 токен (prompt/completion)."""
    if not raw:
        return None
    prompt = _pricing_to_float(raw.get("prompt"))
    completion = _pricing_to_float(raw.get("completion"))
    if prompt is None and completion is None:
        return None
    return {"prompt": prompt, "completion": completion}


def _pricing_to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _format_usd_per_million(usd_per_token: float | None) -> str:
    if usd_per_token is None:
        return "—"
    per_m = float(usd_per_token) * 1_000_000
    if per_m == 0.0:
        return "$0"
    if per_m >= 1:
        s = f"{per_m:.2f}"
    elif per_m >= 0.01:
        s = f"{per_m:.3f}"
    else:
        s = f"{per_m:.4f}"
    s = s.rstrip("0").rstrip(".")
    return f"${s}"


def _format_pricing_label(pricing: dict[str, float | None] | None) -> str:
    """USD за 1M токенов: «in $X/M · out $Y/M» или «бесплатно»."""
    if not pricing:
        return ""
    prompt = pricing.get("prompt")
    completion = pricing.get("completion")
    if prompt is None and completion is None:
        return ""
    if (prompt or 0.0) == 0.0 and (completion or 0.0) == 0.0:
        return "бесплатно"
    return (
        f"in {_format_usd_per_million(prompt)}/M · "
        f"out {_format_usd_per_million(completion)}/M"
    )


def _model_select_label(model_id: str, name: str, pricing_label: str) -> str:
    label = f"{name} — {model_id}"
    if pricing_label:
        label = f"{label} · {pricing_label}"
    return label


def _normalize_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict):
                t = str(item.get("text") or "").strip()
                if t:
                    parts.append(t)
        return "\n".join(parts).strip()
    return ""
