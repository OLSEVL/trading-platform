"""Компактные снимки индикаторов для LLM (без огромных line-series)."""

from __future__ import annotations

from typing import Any

from impulse_platform.indicators import INDICATOR_CATALOG, compute_indicators

# id → {title, summary} из UI-каталога (ленивый индекс на первый вызов)
_CATALOG_BY_ID: dict[str, dict[str, str]] | None = None


def _catalog_index() -> dict[str, dict[str, str]]:
    """Индекс каталога: полный id и short_id → name/description для промпта."""
    global _CATALOG_BY_ID
    if _CATALOG_BY_ID is not None:
        return _CATALOG_BY_ID
    idx: dict[str, dict[str, str]] = {}
    for meta in INDICATOR_CATALOG:
        if not isinstance(meta, dict):
            continue
        cid = str(meta.get("id") or "").strip()
        if not cid:
            continue
        entry = {
            "name": str(meta.get("title") or "").strip(),
            "description": str(meta.get("summary") or "").strip(),
        }
        idx[cid] = entry
        # short_id / хвост после "tv:" — чтобы smc_flow и tv:smc_flow находили одно и то же
        short = str(meta.get("short_id") or "").strip()
        if short and short not in idx:
            idx[short] = entry
        if ":" in cid:
            tail = cid.split(":", 1)[1]
            if tail and tail not in idx:
                idx[tail] = entry
    _CATALOG_BY_ID = idx
    return idx


def _attach_catalog_labels(out: dict[str, Any], indicator_id: Any) -> None:
    """Добавить name/description из каталога UI, не затирая уже заданные ключи."""
    meta = _catalog_index().get(str(indicator_id or "").strip()) or {}
    name = meta.get("name") or ""
    desc = meta.get("description") or ""
    # Не перетираем, если calc уже положил свои поля
    if name and not out.get("name"):
        out["name"] = name
    if desc and not out.get("description"):
        out["description"] = desc


def build_indicator_summaries(
    candles: list[dict[str, Any]],
    indicator_ids: list[str],
    *,
    interval: str = "1",
) -> dict[str, Any]:
    """Посчитать выбранные индикаторы и сжать результат под промпт.

    Пустой indicator_ids → {}. SMC Flow и прочие id из каталога
    (`tv:smc_flow`, `include:rsi`, …) — без отдельного флага.
    """
    ids = [str(x).strip() for x in (indicator_ids or []) if str(x).strip()]
    if not ids or not candles:
        return {}
    raw = compute_indicators(candles, ids=ids, interval=interval)
    # compute_indicators → {"items": [ {id, lines|zones|…}, … ], "calc_ms": …}
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return {}
    summaries: dict[str, Any] = {}
    for payload in items:
        if not isinstance(payload, dict):
            continue
        iid = str(payload.get("id") or "")
        if not iid:
            continue
        summaries[iid] = compact_indicator(payload)
    return summaries


def compact_indicator(payload: dict[str, Any]) -> dict[str, Any]:
    """Урезать series/lines до хвоста и метаданных — экономия токенов.

    Дополнительно подмешивает name/description из INDICATOR_CATALOG
    (title/summary UI), чтобы модель видела человекочитаемое имя в промпте.
    """
    out: dict[str, Any] = {
        "id": payload.get("id"),
        "pane": payload.get("pane"),
        "source": payload.get("source"),
    }
    _attach_catalog_labels(out, payload.get("id"))
    # SMC Flow: зоны + последние маркеры (без всех line points)
    if payload.get("id") == "smc_flow" or "zones" in payload or "markers" in payload:
        zones = payload.get("zones")
        if isinstance(zones, list):
            out["zones_count"] = len(zones)
            # последние 12 зон — достаточно для bias/OB/FVG
            out["zones_tail"] = [_compact_zone(z) for z in zones[-12:] if isinstance(z, dict)]
        markers = payload.get("markers")
        if isinstance(markers, list):
            out["markers_tail"] = markers[-40:]
        params = payload.get("params")
        if isinstance(params, dict):
            out["params"] = {
                k: params[k]
                for k in ("a", "c", "length", "modeSwitch", "blocks", "__interval")
                if k in params
            }
        return out

    # Обычные OsEngine: lines / values — хвост
    lines = payload.get("lines")
    if isinstance(lines, dict):
        out["lines_tail"] = {
            k: (v[-8:] if isinstance(v, list) else v) for k, v in lines.items()
        }
    elif isinstance(lines, list):
        out["lines"] = [_compact_line(x) for x in lines[:12] if isinstance(x, dict)]

    for key in ("values", "series", "histogram"):
        val = payload.get(key)
        if isinstance(val, list):
            out[f"{key}_tail"] = val[-16:]
        elif val is not None and not isinstance(val, (dict, list)):
            out[key] = val

    params = payload.get("params")
    if isinstance(params, dict):
        out["params"] = params
    return out


def _compact_zone(z: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "kind",
        "type",
        "side",
        "top",
        "bottom",
        "price",
        "start",
        "end",
        "label",
        "time",
    )
    return {k: z[k] for k in keys if k in z}


def _compact_line(line: dict[str, Any]) -> dict[str, Any]:
    pts = line.get("points") or line.get("values")
    tail = pts[-8:] if isinstance(pts, list) else pts
    return {
        "id": line.get("id") or line.get("name"),
        "name": line.get("name"),
        "tail": tail,
    }
