"""Парсинг блока ```chart_levels``` из ответа LLM (порт OpenRouterChartLevelsParser)."""

from __future__ import annotations

import json
import re
from typing import Any

FENCE_TAG = "chart_levels"

_KIND_MAP = {
    "support": "support",
    "resistance": "resistance",
    "pivot": "pivot",
    "range_high": "range_high",
    "range_low": "range_low",
    "entry": "entry",
    "sup": "support",
    "res": "resistance",
}


def split_assistant_response(raw: str) -> dict[str, Any]:
    """Отделить analysis_text от JSON chart_levels."""
    trimmed = (raw or "").strip()
    if not trimmed:
        return {"analysis_text": "", "chart_levels_raw": None, "fence_found": False}

    tag = re.escape(FENCE_TAG)
    closed = re.search(
        rf"```(?:{tag}|json\s+{tag})\s*\r?\n([\s\S]*?)\r?\n```",
        trimmed,
        flags=re.I,
    )
    if closed:
        return _split_result(trimmed, closed.start(), closed.group(1) or "")

    open_fence = re.search(
        rf"```(?:{tag}|json\s+{tag})\s*\r?\n([\s\S]*)$",
        trimmed,
        flags=re.I,
    )
    if open_fence:
        return _split_result(trimmed, open_fence.start(), open_fence.group(1) or "")

    plain = re.search(
        rf"\r?\n\s*#*\s*{tag}\s*:?\s*\r?\n([\s\S]+)$",
        trimmed,
        flags=re.I,
    )
    if plain:
        return _split_result(trimmed, plain.start(), plain.group(1) or "")

    return {"analysis_text": trimmed, "chart_levels_raw": None, "fence_found": False}


def normalize(json_raw: str | None, fence_found: bool) -> dict[str, Any]:
    """Нормализовать levels/zones/entry. side: long|short (CALL/PUT → long/short)."""
    empty = {"levels": [], "zones": [], "entry": None}
    if not fence_found:
        return {"ok": False, "message": None, "data": empty}
    if not (json_raw or "").strip():
        return {"ok": False, "message": "уровни: не распознаны", "data": empty}

    decoded = _decode_payload(json_raw or "")
    if decoded is None:
        return {"ok": False, "message": "уровни: не распознаны", "data": empty}

    data = {
        "levels": _normalize_levels(decoded.get("levels")),
        "zones": _normalize_zones(decoded.get("zones")),
        "entry": _normalize_entry(decoded.get("entry")),
    }
    ok = bool(data["levels"] or data["zones"] or data["entry"])
    return {
        "ok": ok,
        "message": None if ok else "уровни: пустой блок",
        "data": data,
    }


def chart_levels_prompt_section() -> str:
    """Дописать к system prompt (полный режим / include_chart_levels)."""
    return """

ОБЯЗАТЕЛЬНО после текста вердикта добавь закрытый блок ```chart_levels ... ```.
Без этого блока ответ считается неполным. Не пиши JSON вместо текста вердикта —
сначала строки Рекомендация / Вероятность / Причина (или развёрнутый разбор),
затем fence.

```chart_levels
{
  "levels": [
    {"price": 0.0, "kind": "support", "timeframe": "H1", "label": "H1 поддержка · 0.0", "style": "solid"}
  ],
  "zones": [
    {"price_high": 0.0, "price_low": 0.0, "timeframe": "M15", "label": "M15 зона · 0.0–0.0"}
  ],
  "entry": {"price": 0.0, "side": "LONG", "label": "Вход LONG · 0.0"}
}
```

Правила chart_levels:
- Только внутри ```chart_levels ... ``` (закрывающие ``` обязательны).
- price — из переданных свечей, не выдумывай далёкие уровни.
- kind: support | resistance | pivot | range_high | range_low | entry
- timeframe: H1 | M15 | M5 | M1
- style: solid | dashed
- entry.side: LONG | SHORT (или long/short); при NONE — entry: null.
- label на русском, цифры в label = price.
- Минимум 1–3 levels по ближайшим support/resistance.
"""


def _split_result(full: str, offset: int, json_raw: str) -> dict[str, Any]:
    return {
        "analysis_text": full[:offset].strip(),
        "chart_levels_raw": json_raw.strip() or None,
        "fence_found": True,
    }


def _decode_payload(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    # Срезать markdown/мусор вокруг JSON
    if not text.startswith("{"):
        i = text.find("{")
        j = text.rfind("}")
        if i < 0 or j <= i:
            return None
        text = text[i : j + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _to_float(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return f


def _normalize_levels(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        price = _to_float(item.get("price") or item.get("price_level") or item.get("level"))
        if price is None:
            continue
        kind = _normalize_kind(str(item.get("kind") or item.get("type") or item.get("role") or "level"))
        tf = _normalize_tf(item.get("timeframe"))
        label = str(item.get("label") or item.get("name") or "").strip()
        if not label:
            label = f"{tf or ''} {kind} · {price}".strip()
        out.append(
            {
                "price": price,
                "kind": kind,
                "timeframe": tf,
                "label": label,
                "style": "dashed" if str(item.get("style") or "").lower() == "dashed" else "solid",
            }
        )
    return out


def _normalize_zones(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        high = _to_float(item.get("price_high") or item.get("high"))
        low = _to_float(item.get("price_low") or item.get("low"))
        if high is None or low is None:
            continue
        if high < low:
            high, low = low, high
        tf = _normalize_tf(item.get("timeframe"))
        label = str(item.get("label") or item.get("name") or "").strip()
        if not label:
            label = f"{tf or 'зона'} · {low}–{high}"
        out.append(
            {
                "price_high": high,
                "price_low": low,
                "timeframe": tf,
                "label": label,
            }
        )
    return out


def _normalize_entry(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    price = _to_float(raw.get("price") or raw.get("price_level"))
    if price is None:
        return None
    side_raw = str(raw.get("side") or "").strip().lower()
    side = None
    if side_raw in ("long", "call", "buy"):
        side = "long"
    elif side_raw in ("short", "put", "sell"):
        side = "short"
    label = str(raw.get("label") or "").strip()
    if not label and side:
        label = f"Вход {side.upper()} · {price}"
    return {"price": price, "side": side, "label": label or f"Вход · {price}"}


def _normalize_kind(kind: str) -> str:
    k = kind.strip().lower()
    return _KIND_MAP.get(k, "support" if "sup" in k else ("resistance" if "res" in k else "pivot"))


def _normalize_tf(tf: Any) -> str | None:
    if tf is None:
        return None
    s = str(tf).strip().upper().replace(" ", "")
    aliases = {"60": "H1", "1H": "H1", "15": "M15", "5": "M5", "1": "M1"}
    s = aliases.get(s, s)
    return s if s in {"H1", "M30", "M15", "M5", "M1"} else None
