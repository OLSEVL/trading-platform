"""PNG-снимок стакана с подписями, почему сработал бот.

Используется в Telegram HIT-алерте и в модалке карточек.
Цвета/смысл маркеров:
  • ask-бары — красные (предложение сверху)
  • bid-бары — зелёные (спрос снизу)
  • стена / плотность — жёлтая обводка + подпись «СТЕНА»
  • mid/last — белая линия «цена»
  • entry / SL / TP — как на графике сделки
Справа — легенда: какие поля сигнала дали HIT.
"""

from __future__ import annotations

import io
from typing import Any

# Палитра под тёмный UI платформы
_BG = (11, 14, 17, 255)
_ASK = (246, 70, 93, 220)
_BID = (14, 203, 129, 220)
_ASK_DIM = (120, 40, 50, 180)
_BID_DIM = (20, 90, 60, 180)
_WALL = (240, 185, 11, 255)
_MID = (230, 232, 235, 255)
_ENTRY = (240, 185, 11, 255)
_SL = (246, 70, 93, 255)
_TP = (14, 203, 129, 255)
_TEXT = (200, 205, 210, 255)
_MUTED = (130, 138, 148, 255)
_PANEL = (18, 22, 28, 255)


def _g(obj: Any, *keys: str, default: Any = None) -> Any:
    """getattr / dict.get по цепочке ключей."""
    for k in keys:
        if obj is None:
            return default
        if isinstance(obj, dict):
            if k in obj and obj[k] is not None:
                return obj[k]
        else:
            v = getattr(obj, k, None)
            if v is not None:
                return v
    return default


def _f(v: Any, default: float = 0.0) -> float:
    try:
        x = float(v)
        return x if x == x else default  # noqa: PLR0124 — NaN check
    except (TypeError, ValueError):
        return default


def _fmt_px(px: float) -> str:
    if px <= 0:
        return "—"
    if px >= 1000:
        return f"{px:,.2f}"
    if px >= 1:
        return f"{px:.4g}"
    return f"{px:.6g}"


def _fmt_sz(sz: float) -> str:
    if sz <= 0:
        return "—"
    if sz >= 1_000_000:
        return f"{sz/1_000_000:.2f}M"
    if sz >= 1000:
        return f"{sz/1000:.1f}k"
    return f"{sz:.4g}"


def _load_font(size: int = 12):
    """Шрифт с кириллицей (DejaVu/Noto); иначе bitmap default."""
    try:
        from PIL import ImageFont
    except ImportError:
        return None
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        try:
            return ImageFont.truetype(path, size=size)
        except Exception:  # noqa: BLE001
            continue
    try:
        return ImageFont.load_default()
    except Exception:  # noqa: BLE001
        return None


def signal_trigger_notes(signal: Any | None) -> list[str]:
    """Человекочитаемые строки «почему HIT» из полей сигнала."""
    if signal is None:
        return []
    notes: list[str] = []
    sid = str(_g(signal, "strategy_id", "signal_type", default="") or "")
    label = str(_g(signal, "label", default="") or "").strip()
    side = str(_g(signal, "side", default="") or "").upper()
    if sid or label:
        notes.append(f"Сигнал: {sid or '—'} · {side or '—'} · {label or 'без label'}")

    wall_px = _f(_g(signal, "wall_price"))
    wall_sz = _f(_g(signal, "wall_size"))
    book_side = str(_g(signal, "book_side", default="") or "")
    if wall_px > 0:
        notes.append(
            f"Стена/плотность: {book_side or '?'} @ {_fmt_px(wall_px)} · size={_fmt_sz(wall_sz)}"
        )

    stall = _f(_g(signal, "stall_price"))
    if stall > 0:
        notes.append(f"Стоп-цена (stall): {_fmt_px(stall)}")

    level = _f(_g(signal, "level_price"))
    if level > 0:
        notes.append(f"Уровень пробоя: {_fmt_px(level)}")

    zlo = _f(_g(signal, "zone_low"))
    zhi = _f(_g(signal, "zone_high"))
    if zlo > 0 and zhi > 0:
        notes.append(f"Зона ретеста: {_fmt_px(zlo)} … {_fmt_px(zhi)}")

    disc = _f(_g(signal, "discount_pct"))
    if disc > 0:
        notes.append(f"Дисконт к стене: {disc:.3g}%")

    move = _f(_g(signal, "move24h_pct"))
    if move != 0:
        notes.append(f"Ход (окно): {move:+.2f}%")

    touches = _g(signal, "touch_count")
    if touches not in (None, 0, "0"):
        notes.append(f"Касаний наклонки: {touches}")

    target = _f(_g(signal, "target_price"))
    if target > 0:
        notes.append(f"Цель линии: {_fmt_px(target)}")

    burst = _f(_g(signal, "burst_sec"))
    if burst > 0:
        notes.append(f"Импульс-burst: {burst:.2g}s")

    sub = str(_g(signal, "sub_pattern", default="") or "")
    if sub:
        notes.append(f"Под-паттерн: {sub}")

    conf = _f(_g(signal, "confidence"))
    if conf > 0:
        notes.append(f"Уверенность: {conf:.2f}")

    sl = _g(signal, "sl")
    tp = _g(signal, "tp")
    if sl not in (None, 0, 0.0) or tp not in (None, 0, 0.0):
        notes.append(
            f"SL {_fmt_px(_f(sl))} · TP {_fmt_px(_f(tp))}"
        )
    return notes


def _levels(book: dict[str, Any] | None, side: str, n: int) -> list[tuple[float, float]]:
    raw = list((book or {}).get(side) or [])[: max(1, n)]
    out: list[tuple[float, float]] = []
    for row in raw:
        if isinstance(row, dict):
            px, sz = _f(row.get("price")), _f(row.get("size"))
        elif isinstance(row, (list, tuple)) and len(row) >= 2:
            px, sz = _f(row[0]), _f(row[1])
        else:
            continue
        if px > 0 and sz > 0:
            out.append((px, sz))
    return out


def render_orderbook_png(
    book: dict[str, Any] | None,
    signal: Any | None = None,
    *,
    entry: float | None = None,
    sl: float | None = None,
    tp: float | None = None,
    mid: float | None = None,
    depth: int = 18,
    width: int = 720,
    height: int = 520,
) -> bytes | None:
    """Нарисовать стакан + легенду триггера. None если Pillow/book пусты."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None

    asks = _levels(book, "asks", depth)  # низкая ask сверху ближе к mid
    bids = _levels(book, "bids", depth)
    if not asks and not bids:
        return None

    wall_px = _f(_g(signal, "wall_price"))
    wall_side = str(_g(signal, "book_side", default="") or "")
    wall_sz = _f(_g(signal, "wall_size"))
    last = _f(_g(signal, "close"))
    entry_f = _f(entry) if entry is not None else 0.0
    if entry_f <= 0:
        entry_f = last
    sl_f = _f(sl) if sl is not None else _f(_g(signal, "sl"))
    tp_f = _f(tp) if tp is not None else _f(_g(signal, "tp"))

    # Если стена ушла из текущего REST-снимка — вставляем её уровень явно,
    # иначе на карточке/Telegram не видно «где сработало».
    if wall_px > 0:
        side_list = asks if wall_side != "bid" else bids
        other = bids if wall_side != "bid" else asks
        if not any(abs(p - wall_px) / max(wall_px, 1e-12) < 0.0002 for p, _ in side_list):
            inj_sz = wall_sz if wall_sz > 0 else (
                max((s for _p, s in side_list), default=1.0) * 1.5
            )
            side_list = list(side_list) + [(wall_px, inj_sz)]
            side_list.sort(key=lambda t: t[0], reverse=(wall_side == "bid"))
            if wall_side == "bid":
                bids = side_list
            else:
                asks = side_list
            _ = other  # noqa: F841 — retained for clarity of sides

    # Asks рисуем: дальние сверху, у спреда — близкие; затем mid; затем bids вниз.
    asks_cut = asks[:depth]
    bids_cut = bids[:depth]

    def _ensure_wall(levels: list[tuple[float, float]], *, is_bid: bool) -> list[tuple[float, float]]:
        """Гарантировать, что цена стены видна в окне depth (иначе СТЕНА пропадает)."""
        if wall_px <= 0:
            return levels
        want_bid = wall_side == "bid"
        if wall_side and want_bid != is_bid:
            return levels
        if any(abs(p - wall_px) / max(wall_px, 1e-12) < 0.0002 for p, _ in levels):
            return levels
        inj = (
            wall_px,
            wall_sz if wall_sz > 0 else (max((s for _p, s in levels), default=1.0) * 1.8),
        )
        # depth-1 ближайших к mid + обязательная стена (даже если далеко от спреда)
        base = list(levels)[: max(0, depth - 1)]
        out = base + [inj]
        out.sort(key=lambda t: t[0], reverse=is_bid)
        return out

    asks_cut = _ensure_wall(asks_cut, is_bid=False)
    bids_cut = _ensure_wall(bids_cut, is_bid=True)
    asks_view = list(reversed(asks_cut))
    bids_view = bids_cut

    best_ask = asks[0][0] if asks else 0.0
    best_bid = bids[0][0] if bids else 0.0
    mid_f = _f(mid)
    if mid_f <= 0 and best_ask > 0 and best_bid > 0:
        mid_f = (best_ask + best_bid) / 2.0
    if mid_f <= 0:
        mid_f = last or entry_f

    max_sz = max((sz for _p, sz in asks_view + bids_view), default=1.0) or 1.0

    # Правая колонка — легенда (~38% ширины)
    legend_w = int(width * 0.38)
    book_w = width - legend_w
    img = Image.new("RGBA", (width, height), _BG)
    draw = ImageDraw.Draw(img)
    font = _load_font(12)
    font_sm = _load_font(11)

    # Заголовок
    sym = str((book or {}).get("symbol") or _g(signal, "symbol", default="") or "")
    title = f"Стакан {sym}".strip()
    draw.text((12, 8), title, fill=_TEXT, font=font)
    draw.text((12, 22), "ask↑  mid  ↓bid · жёлтый = стена/триггер", fill=_MUTED, font=font_sm)

    rows = len(asks_view) + 1 + len(bids_view)  # + mid row
    top = 40
    bottom = height - 12
    usable_h = max(40, bottom - top)
    row_h = max(10, usable_h // max(1, rows))
    bar_max_w = book_w - 110  # место под цену слева

    def _draw_bar(i: int, px: float, sz: float, *, is_ask: bool, is_wall: bool) -> None:
        y0 = top + i * row_h
        y1 = y0 + row_h - 1
        bw = int(max(2, (sz / max_sz) * bar_max_w))
        x1 = book_w - 8
        x0 = x1 - bw
        col = _ASK if is_ask else _BID
        if is_wall:
            col = _WALL
        elif sz < max_sz * 0.15:
            col = _ASK_DIM if is_ask else _BID_DIM
        draw.rectangle((x0, y0 + 1, x1, y1 - 1), fill=col)
        # Цена слева
        draw.text((8, y0 + max(0, (row_h - 10) // 2)), _fmt_px(px), fill=_TEXT, font=font)
        # Size у конца бара
        draw.text((x0 - 2, y0 + max(0, (row_h - 10) // 2)), _fmt_sz(sz), fill=_MUTED, font=font)
        if is_wall:
            draw.rectangle((4, y0, book_w - 4, y1), outline=_WALL, width=2)
            draw.text((book_w - 52, y0 + max(0, (row_h - 10) // 2)), "СТЕНА", fill=_WALL, font=font)

    # Asks (сверху)
    def _is_wall_row(px: float, side: str) -> bool:
        if wall_px <= 0 or px <= 0:
            return False
        near = abs(px - wall_px) / max(wall_px, 1e-12) < 0.0002
        if wall_side and wall_side != side:
            return False
        return near

    for i, (px, sz) in enumerate(asks_view):
        _draw_bar(i, px, sz, is_ask=True, is_wall=_is_wall_row(px, "ask"))

    # Mid row
    mid_i = len(asks_view)
    y0 = top + mid_i * row_h
    y1 = y0 + row_h - 1
    draw.rectangle((4, y0, book_w - 4, y1), fill=(40, 44, 52, 255))
    draw.line((8, (y0 + y1) // 2, book_w - 8, (y0 + y1) // 2), fill=_MID, width=2)
    draw.text(
        (12, y0 + max(0, (row_h - 10) // 2)),
        f"MID {_fmt_px(mid_f)}",
        fill=_MID,
        font=font,
    )

    # Bids
    for j, (px, sz) in enumerate(bids_view):
        _draw_bar(mid_i + 1 + j, px, sz, is_ask=False, is_wall=_is_wall_row(px, "bid"))

    # Горизонтальные маркеры entry/SL/TP — ищем ближайший ряд по цене
    all_rows: list[tuple[int, float]] = []
    for i, (px, _sz) in enumerate(asks_view):
        all_rows.append((i, px))
    all_rows.append((mid_i, mid_f))
    for j, (px, _sz) in enumerate(bids_view):
        all_rows.append((mid_i + 1 + j, px))

    def _mark(price: float, rgb: tuple[int, int, int], tag: str) -> None:
        if price <= 0 or not all_rows:
            return
        best_i, _ = min(all_rows, key=lambda t: abs(t[1] - price))
        yy = top + best_i * row_h + row_h // 2
        draw.line((book_w - 6, yy, book_w + 4, yy), fill=(*rgb, 255), width=2)
        draw.text((book_w + 6, yy - 5), f"{tag} {_fmt_px(price)}", fill=(*rgb, 255), font=font)

    # Маркеры у границы легенды (чтобы не перекрывать бары)
    # Рисуем в легенде списком — надёжнее на мелком row_h.

    # ——— Легенда справа ———
    lx = book_w + 10
    draw.rectangle((book_w, 0, width, height), fill=_PANEL)
    draw.line((book_w, 0, book_w, height), fill=(50, 56, 64, 255), width=1)
    draw.text((lx, 10), "Почему сработал", fill=_TEXT, font=font)
    draw.text((lx, 24), "данные сигнала / стакана", fill=_MUTED, font=font)

    y = 48
    # Цветовые ключи
    keys = [
        (_WALL, "Жёлтый — стена/плотность"),
        (_ASK, "Красный — asks (продажи)"),
        (_BID, "Зелёный — bids (покупки)"),
        (_ENTRY, "Entry — цена входа"),
        (_SL, "SL — стоп"),
        (_TP, "TP — тейк"),
    ]
    for rgb, txt in keys:
        # rgb уже RGBA (4 int) — не добавлять пятый alpha
        draw.rectangle((lx, y + 2, lx + 10, y + 12), fill=rgb)
        draw.text((lx + 16, y), txt, fill=_MUTED, font=font)
        y += 16

    y += 8
    draw.text((lx, y), "Маркеры сделки", fill=_TEXT, font=font)
    y += 16
    for rgb, tag, px in (
        (_ENTRY, "ENTRY", entry_f),
        (_SL, "SL", sl_f),
        (_TP, "TP", tp_f),
        (_MID, "MID", mid_f),
    ):
        if px <= 0:
            continue
        draw.text((lx, y), f"{tag}: {_fmt_px(px)}", fill=rgb, font=font)
        y += 14
        _mark(px, rgb[:3], tag)

    y += 10
    draw.text((lx, y), "Триггер бота", fill=_TEXT, font=font)
    y += 16
    for line in signal_trigger_notes(signal):
        # Перенос длинных строк
        chunk = line
        while chunk:
            part = chunk[:42]
            chunk = chunk[42:]
            if y > height - 16:
                break
            draw.text((lx, y), part, fill=_TEXT if not chunk else _MUTED, font=font)
            y += 13
        if y > height - 16:
            draw.text((lx, y), "…", fill=_MUTED, font=font)
            break

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
