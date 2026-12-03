"""PNG свечного графика + уровни chart_levels для ответа Telegram LLM-аналитика."""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

# Цвета уровней (как на старой TelegramChartImageRenderer)
_COL_SUPPORT = (61, 156, 240)
_COL_RESIST = (246, 70, 93)
_COL_PIVOT = (240, 185, 11)
_COL_ZONE = (61, 156, 240)
_COL_ENTRY_LONG = (14, 203, 129)
_COL_ENTRY_SHORT = (246, 70, 93)
_COL_TITLE = (234, 236, 239)


def render_analyst_chart_png(
    symbol: str,
    candles: list[dict[str, Any]],
    chart_levels: dict[str, Any] | None = None,
    *,
    width: int = 900,
    height: int = 520,
    max_bars: int = 90,
    title_suffix: str = "",
) -> bytes | None:
    """Свечи M1 + levels/zones/entry. Без Pillow → None (текст всё равно уйдёт)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        log.warning("Pillow missing — skip analyst PNG")
        return None

    rows = [_ohlc(c) for c in (candles or []) if c]
    rows = [r for r in rows if r.get("time")]
    if not rows:
        return None
    if len(rows) > max_bars:
        rows = rows[-max_bars:]

    levels = list((chart_levels or {}).get("levels") or [])
    zones = list((chart_levels or {}).get("zones") or [])
    entry = (chart_levels or {}).get("entry")

    highs = [float(c["high"]) for c in rows]
    lows = [float(c["low"]) for c in rows]
    for lvl in levels:
        p = _f(lvl.get("price"))
        if p is not None:
            highs.append(p)
            lows.append(p)
    for z in zones:
        hi = _f(z.get("price_high"))
        lo = _f(z.get("price_low"))
        if hi is not None:
            highs.append(hi)
        if lo is not None:
            lows.append(lo)
    if isinstance(entry, dict):
        ep = _f(entry.get("price"))
        if ep is not None:
            highs.append(ep)
            lows.append(ep)

    lo_p, hi_p = min(lows), max(highs)
    if hi_p <= lo_p:
        hi_p = lo_p + 1e-9
    pad_price = (hi_p - lo_p) * 0.08
    lo_p -= pad_price
    hi_p += pad_price

    margin_l, margin_r, margin_t, margin_b = 72, 88, 48, 36
    img = Image.new("RGBA", (width, height), (11, 14, 17, 255))
    draw = ImageDraw.Draw(img)
    font = _font(11)
    font_sm = _font(9)

    usable_w = width - margin_l - margin_r
    usable_h = height - margin_t - margin_b
    n = len(rows)
    slot = usable_w / max(1, n)
    bw = max(1, int(slot) - 1)

    def x_at(i: int) -> int:
        return int(margin_l + (i + 0.5) * slot)

    def y_at(price: float) -> int:
        return int(margin_t + (1.0 - (price - lo_p) / (hi_p - lo_p)) * usable_h)

    # Зоны (полупрозрачные)
    for z in zones:
        hi = _f(z.get("price_high"))
        lo = _f(z.get("price_low"))
        if hi is None or lo is None:
            continue
        y1, y2 = y_at(hi), y_at(lo)
        top, bot = min(y1, y2), max(y1, y2)
        draw.rectangle(
            (margin_l, top, width - margin_r, max(bot, top + 2)),
            fill=(*_COL_ZONE, 40),
        )
        label = str(z.get("label") or "").strip()
        if label and font_sm:
            draw.text((margin_l + 4, top + 2), label[:40], fill=(*_COL_ZONE, 220), font=font_sm)

    # Свечи
    for i, c in enumerate(rows):
        x = x_at(i)
        o, h, l, cl = float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"])
        up = cl >= o
        color = (14, 203, 129, 255) if up else (246, 70, 93, 255)
        draw.line((x, y_at(h), x, y_at(l)), fill=color, width=1)
        top, bot = y_at(max(o, cl)), y_at(min(o, cl))
        if bot - top < 1:
            bot = top + 1
        half = max(1, bw // 2)
        draw.rectangle((x - half, top, x + half, bot), fill=color)

    # Горизонтальные уровни
    for lvl in levels:
        price = _f(lvl.get("price"))
        if price is None:
            continue
        kind = str(lvl.get("kind") or "").lower()
        if kind in ("resistance", "range_high"):
            rgb = _COL_RESIST
        elif kind in ("support", "range_low"):
            rgb = _COL_SUPPORT
        else:
            rgb = _COL_PIVOT
        yy = y_at(price)
        dashed = str(lvl.get("style") or "").lower() == "dashed"
        x0, x1 = margin_l, width - margin_r
        if dashed:
            for xa in range(x0, x1, 10):
                draw.line((xa, yy, min(xa + 6, x1), yy), fill=(*rgb, 255), width=2)
        else:
            draw.line((x0, yy, x1, yy), fill=(*rgb, 255), width=2)
        label = str(lvl.get("label") or f"{price}").strip()[:42]
        if font_sm:
            # Подпись справа у оси
            draw.text((width - margin_r + 4, yy - 6), label, fill=(*rgb, 255), font=font_sm)

    # Entry маркер
    if isinstance(entry, dict):
        ep = _f(entry.get("price"))
        if ep is not None:
            side = str(entry.get("side") or "").lower()
            rgb = _COL_ENTRY_SHORT if side == "short" else _COL_ENTRY_LONG
            yy = y_at(ep)
            xi = x_at(n - 1)
            draw.ellipse((xi - 6, yy - 6, xi + 6, yy + 6), outline=(*rgb, 255), width=2)
            draw.line((margin_l, yy, width - margin_r, yy), fill=(*rgb, 180), width=1)
            label = str(entry.get("label") or f"Вход {side.upper()}").strip()[:40]
            if font_sm:
                draw.text((xi + 10, yy - 14), label, fill=(*rgb, 255), font=font_sm)

    title = f"{symbol} M1"
    if title_suffix:
        title = f"{title} · {title_suffix}"
    if font:
        draw.text((margin_l, 12), title, fill=(*_COL_TITLE, 255), font=font)

    # RGB без alpha для Telegram
    out = Image.new("RGB", img.size, (11, 14, 17))
    out.paste(img, mask=img.split()[3])
    from io import BytesIO

    buf = BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _ohlc(c: Any) -> dict[str, Any]:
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


def _f(v: Any) -> float | None:
    try:
        if v is None or v == "":
            return None
        f = float(v)
        return None if f != f else f
    except (TypeError, ValueError):
        return None


def _font(size: int):
    try:
        from PIL import ImageFont
        from impulse_platform.notify.orderbook_png import _load_font

        return _load_font(size)
    except Exception:  # noqa: BLE001
        try:
            from PIL import ImageFont

            return ImageFont.load_default()
        except Exception:  # noqa: BLE001
            return None
