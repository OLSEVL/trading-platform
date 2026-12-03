"""Telegram alerts + простой PNG-чарт (Pillow, опционально).

Настройки в settings.impulse (как на platform):
  telegram_enabled, telegram_bot_token, telegram_chat_id,
  telegram_subscribers, telegram_auto_subscribe,
  telegram_send_chart, telegram_chart_candles

Рассылка идёт всем recipients = primary chat_id + subscribers.
"""

from __future__ import annotations

import io
import logging
from typing import Any

import httpx

from impulse_platform.domain import ImpulseSignal
from impulse_platform.notify.chat_access import (
    auto_subscribe_enabled,
    merge_subscriber,
    recipient_chat_ids,
)

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"


class TelegramNotifier:
    """Отправка алертов одному или нескольким chat_id."""

    def __init__(
        self,
        token: str = "",
        chat_id: str = "",
        *,
        recipients: list[str] | None = None,
    ) -> None:
        self.token = (token or "").strip()
        # Обратная совместимость: один chat_id
        primary = str(chat_id or "").strip()
        if recipients is not None:
            self.recipients = [
                c for c in (str(x).strip() for x in recipients) if c
            ]
        elif primary:
            self.recipients = [primary]
        else:
            self.recipients = []
        # Уникальные с сохранением порядка
        seen: set[str] = set()
        uniq: list[str] = []
        for c in self.recipients:
            if c not in seen:
                seen.add(c)
                uniq.append(c)
        self.recipients = uniq

    @classmethod
    def from_impulse_cfg(cls, imp: dict[str, Any] | None) -> TelegramNotifier:
        """Собрать notifier из settings.impulse / config-словаря."""
        imp = imp or {}
        return cls(
            token=str(imp.get("telegram_bot_token") or ""),
            recipients=recipient_chat_ids(imp),
        )

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.recipients)

    def send_signal(
        self,
        signal: ImpulseSignal,
        *,
        candles: list[dict[str, Any]] | None = None,
        book: dict[str, Any] | None = None,
        send_chart: bool = True,
        chart_candles: int = 50,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        if not self.enabled:
            return False
        from impulse_platform.notify.orderbook_png import (
            render_orderbook_png,
            signal_trigger_notes,
        )

        color = getattr(signal, "color", None) or getattr(signal, "signal_type", "") or ""
        lvl = getattr(signal, "lvl_labels", None) or []
        emoji = getattr(signal, "emoji", None) or ""
        sl = getattr(signal, "sl", None)
        tp = getattr(signal, "tp", None)
        # Rdn: без LVL-строки — показываем signal_type + SL/TP
        is_rdn = str(getattr(signal, "strategy_id", "") or "").startswith("rdn_") or str(
            getattr(signal, "signal_type", "") or ""
        ).startswith("rdn_")
        head = (
            f"<b>{signal.symbol}</b> {signal.side.upper()} · "
            f"{emoji + ' ' if emoji else ''}{signal.label or signal.strategy_id}\n"
            f"{color} · conf={float(getattr(signal, 'confidence', 0) or 0):.2f} · close={signal.close}"
        )
        if is_rdn:
            sl_s = f"{float(sl):g}" if sl not in (None, 0, 0.0) else "—"
            tp_s = f"{float(tp):g}" if tp not in (None, 0, 0.0) else "—"
            text = head + f"\nSL: {sl_s} · TP: {tp_s}"
        else:
            text = (
                head
                + f"\nLVL: {' '.join(lvl) or '—'}"
                + (" · prev" if getattr(signal, "is_prev", False) else "")
            )
        # Краткие «почему» — дублируют легенду на PNG стакана
        notes = signal_trigger_notes(signal)
        if notes:
            text += "\n" + "\n".join(f"• {_escape_html(n)}" for n in notes[:6])
        # Кнопку вешаем на текст; PNG без markup (Telegram photo + keyboard тоже ок —
        # но текст надёжнее для callback).
        msg = self.broadcast_message(text, reply_markup=reply_markup)
        ok = bool(msg.get("ok"))
        if ok and send_chart and candles:
            png = render_chart_png(candles[-max(20, min(80, chart_candles)) :], signal)
            if png:
                self.broadcast_photo(png, caption=f"{signal.symbol} {signal.label}")
        # Вторая картинка — стакан с подписями стены/entry/SL/TP и легендой триггера
        if ok and send_chart and book:
            book_png = render_orderbook_png(
                book,
                signal,
                entry=float(getattr(signal, "close", 0) or 0) or None,
                sl=float(sl) if sl not in (None, 0, 0.0) else None,
                tp=float(tp) if tp not in (None, 0, 0.0) else None,
            )
            if book_png:
                self.broadcast_photo(
                    book_png,
                    caption=f"{signal.symbol} стакан · {signal.label or signal.strategy_id}",
                )
        return ok

    def send_test(self, bot_name: str = "") -> dict[str, Any]:
        """Тестовое сообщение всем recipients (как sendTestMessage на platform)."""
        n = len(self.recipients)
        text = (
            "✅ <b>Тест Telegram</b>\n\n"
            f"Бот: { _escape_html(bot_name) or '—' }\n"
            f"Получателей: {n}"
        )
        return self.broadcast_message(text)

    def broadcast_message(
        self, text: str, *, reply_markup: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Рассылка текста; reply_markup — inline keyboard (LLM-кнопка и т.п.)."""
        return self._broadcast(
            lambda chat_id: self._send_message(chat_id, text, reply_markup=reply_markup)
        )

    def broadcast_photo(
        self,
        png: bytes,
        caption: str = "",
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self._broadcast(
            lambda chat_id: self._send_photo(
                chat_id, png, caption, reply_markup=reply_markup
            )
        )

    def _broadcast(self, send_one) -> dict[str, Any]:
        """Рассылка: успех, если хотя бы один получатель принял сообщение."""
        if not self.token or not self.recipients:
            return {
                "ok": False,
                "error": "telegram_token_or_chat_id_missing",
                "recipients_count": 0,
                "ok_count": 0,
            }
        ok_count = 0
        last_err = "telegram_broadcast_all_failed"
        for chat_id in self.recipients:
            result = send_one(chat_id)
            if result.get("ok"):
                ok_count += 1
            else:
                last_err = str(result.get("error") or last_err)
                log.warning(
                    "telegram_broadcast_recipient_failed chat_id=%s err=%s",
                    chat_id,
                    last_err,
                )
        if ok_count == 0:
            return {
                "ok": False,
                "error": last_err,
                "recipients_count": len(self.recipients),
                "ok_count": 0,
            }
        return {
            "ok": True,
            "recipients_count": len(self.recipients),
            "ok_count": ok_count,
        }

    def _send_message(
        self,
        chat_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            body: dict[str, Any] = {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            # Inline keyboard для LLM-кнопки / гибрид-ответа
            if reply_markup:
                body["reply_markup"] = reply_markup
            r = httpx.post(
                API.format(token=self.token, method="sendMessage"),
                json=body,
                timeout=15.0,
            )
            if r.is_success:
                return {"ok": True}
            return {"ok": False, "error": _tg_error(r)}
        except Exception as exc:  # noqa: BLE001
            log.warning("telegram message failed: %s", exc)
            return {"ok": False, "error": str(exc)}

    def _send_photo(
        self,
        chat_id: str,
        png: bytes,
        caption: str = "",
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            data: dict[str, Any] = {
                "chat_id": chat_id,
                "caption": (caption or "")[:200],
            }
            # reply_markup в multipart — JSON-строка (Telegram Bot API)
            if reply_markup:
                import json as _json

                data["reply_markup"] = _json.dumps(reply_markup, ensure_ascii=False)
            r = httpx.post(
                API.format(token=self.token, method="sendPhoto"),
                data=data,
                files={"photo": ("chart.png", png, "image/png")},
                timeout=30.0,
            )
            if r.is_success:
                return {"ok": True}
            return {"ok": False, "error": _tg_error(r)}
        except Exception as exc:  # noqa: BLE001
            log.warning("telegram photo failed: %s", exc)
            return {"ok": False, "error": str(exc)}


def delete_webhook(token: str) -> dict[str, Any]:
    """Перед getUpdates нужно снять webhook, иначе очередь пустая."""
    token = (token or "").strip()
    if not token:
        return {"ok": False, "error": "telegram_token_missing"}
    try:
        r = httpx.post(
            API.format(token=token, method="deleteWebhook"),
            json={"drop_pending_updates": False},
            timeout=15.0,
        )
        if r.is_success:
            return {"ok": True}
        return {"ok": False, "error": _tg_error(r)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def discover_chat_ids(token: str, wait_sec: int = 0) -> dict[str, Any]:
    """
    Читает getUpdates и возвращает уникальные chat_id (как discoverChatIds на platform).
    wait_sec > 0 — long poll до появления сообщений (макс 30 с).
    """
    token = (token or "").strip()
    if not token:
        return {"ok": False, "error": "telegram_token_missing"}

    delete_webhook(token)

    import time

    wait_sec = max(0, min(30, int(wait_sec or 0)))
    deadline = time.time() + wait_sec if wait_sec else time.time()
    chats: dict[str, dict[str, Any]] = {}

    while True:
        timeout = min(10, max(1, int(deadline - time.time()))) if wait_sec else 0
        try:
            r = httpx.get(
                API.format(token=token, method="getUpdates"),
                params={"limit": 100, "timeout": timeout},
                timeout=max(15.0, float(timeout + 5)),
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

        if not r.is_success:
            return {"ok": False, "error": _tg_error(r)}

        payload = r.json() if r.content else {}
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, list):
            break

        for update in result:
            if not isinstance(update, dict):
                continue
            chat = None
            for key in ("message", "edited_message"):
                msg = update.get(key)
                if isinstance(msg, dict) and isinstance(msg.get("chat"), dict):
                    chat = msg["chat"]
                    break
            if chat is None:
                cq = update.get("callback_query")
                if isinstance(cq, dict):
                    msg = cq.get("message")
                    if isinstance(msg, dict) and isinstance(msg.get("chat"), dict):
                        chat = msg["chat"]
            if not isinstance(chat, dict) or chat.get("id") is None:
                continue
            chat_id = str(chat["id"])
            chats[chat_id] = {
                "id": chat_id,
                "type": str(chat["type"]) if chat.get("type") else None,
                "title": str(chat["title"]) if chat.get("title") else None,
                "username": str(chat["username"]) if chat.get("username") else None,
                "first_name": str(chat["first_name"]) if chat.get("first_name") else None,
            }

        if chats or wait_sec <= 0 or time.time() >= deadline:
            break

    return {"ok": True, "chats": list(chats.values())}


def apply_discovered_subscribers(
    impulse_cfg: dict[str, Any],
    chats: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    """
    Если auto_subscribe включён — добавить найденные chat_id в subscribers.
    Возвращает (новый impulse cfg, список добавленных id).
    """
    cfg = dict(impulse_cfg or {})
    added: list[str] = []
    if not auto_subscribe_enabled(cfg):
        return cfg, added
    for chat in chats:
        chat_id = str((chat or {}).get("id") or "").strip()
        if not chat_id:
            continue
        before = set(recipient_chat_ids(cfg))
        cfg = merge_subscriber(cfg, chat_id)
        if chat_id not in before:
            added.append(chat_id)
    return cfg, added


def _tg_error(r: httpx.Response) -> str:
    try:
        body = r.json()
        if isinstance(body, dict):
            desc = body.get("description")
            if desc:
                return str(desc)
    except Exception:  # noqa: BLE001
        pass
    return f"telegram_http_{r.status_code}"


def _escape_html(s: str) -> str:
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# Цвета зоны сделки — как chart-trade-overlay.js (PO/Bybit).
_COL_ENTRY = (240, 185, 11)  # #f0b90b
_COL_SL = (246, 70, 93)  # #f6465d
_COL_TP = (14, 203, 129)  # #0ecb81
_COL_BE = (192, 132, 252)  # #c084fc — как chart-trade-overlay COL_BE
_FILL_SL = (246, 70, 93, 46)  # rgba(..., 0.18)
_FILL_TP = (14, 203, 129, 46)


def _snap_entry_index(candles: list[dict[str, Any]], entry_time: int | None) -> int | None:
    """Индекс бара входа: точное time, иначе последний бар с time <= entry_time."""
    if not entry_time or not candles:
        return None
    et = int(entry_time)
    best: int | None = None
    for i, c in enumerate(candles):
        try:
            t = int(c["time"])
        except (KeyError, TypeError, ValueError):
            continue
        if t == et:
            return i
        if t <= et:
            best = i
        elif best is not None:
            break
    return best


def _fmt_entry_clock(ts: int | None) -> str:
    """Локальные часы входа для подписи на thumb (HH:MM)."""
    if not ts:
        return ""
    try:
        from datetime import datetime

        return datetime.fromtimestamp(int(ts)).strftime("%H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


def render_chart_png(
    candles: list[dict[str, Any]],
    signal: ImpulseSignal | None = None,
    width: int = 640,
    height: int = 360,
    *,
    entry: float | None = None,
    sl: float | None = None,
    tp: float | None = None,
    be: float | None = None,
    entry_time: int | None = None,
) -> bytes | None:
    """OHLC PNG + заливка SL/TP с бара активации ордера (не на весь холст).

    Как chart-trade-overlay: зона от x(входа) → вправо + линия BE. Pillow опционален.
    """
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    if not candles:
        return None
    # RGBA: полупрозрачные зоны SL/TP (как FILL_SL / FILL_TP на LWC).
    img = Image.new("RGBA", (width, height), (11, 14, 17, 255))
    draw = ImageDraw.Draw(img)
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    for px in (entry, sl, tp, be):
        if px is not None and float(px) > 0:
            highs.append(float(px))
            lows.append(float(px))
    # Уровни триггера Rdn — чтобы стена/зона попали в масштаб оси
    if signal is not None:
        for attr in ("wall_price", "level_price", "stall_price", "zone_low", "zone_high", "target_price"):
            try:
                v = float(getattr(signal, attr, 0) or 0)
            except (TypeError, ValueError):
                continue
            if v > 0:
                highs.append(v)
                lows.append(v)
    lo, hi = min(lows), max(highs)
    if hi <= lo:
        hi = lo + 1e-9
    pad_price = (hi - lo) * 0.04
    lo -= pad_price
    hi += pad_price
    n = len(candles)
    pad = 20
    usable_w = width - 2 * pad
    usable_h = height - 2 * pad
    bw = max(1, usable_w // max(1, n) - 1)

    def x_at(i: int) -> int:
        return pad + int(i * usable_w / n) + bw // 2

    def y(price: float) -> int:
        return int(pad + (1.0 - (price - lo) / (hi - lo)) * usable_h)

    entry_f = float(entry) if entry is not None and float(entry) > 0 else None
    sl_f = float(sl) if sl is not None and float(sl) > 0 else None
    tp_f = float(tp) if tp is not None and float(tp) > 0 else None
    be_f = float(be) if be is not None and float(be) > 0 else None
    # Время входа: явный entry_time → signal_timestamp → None.
    et = entry_time
    if et is None and signal is not None and signal.signal_timestamp:
        et = int(signal.signal_timestamp)
    entry_i = _snap_entry_index(candles, et)
    # Заливка/линии начинаются с бара, где ордер стал активным (не с левого края).
    if entry_i is not None:
        x_zone0 = max(pad, x_at(entry_i) - max(1, bw // 2))
    else:
        x_zone0 = pad
    x_right = width - pad

    if entry_f is not None:
        y_e = y(entry_f)
        if tp_f is not None:
            y_t = y(tp_f)
            top, bot = min(y_e, y_t), max(y_e, y_t)
            draw.rectangle((x_zone0, top, x_right, max(bot, top + 2)), fill=_FILL_TP)
        if sl_f is not None:
            y_s = y(sl_f)
            top, bot = min(y_e, y_s), max(y_e, y_s)
            draw.rectangle((x_zone0, top, x_right, max(bot, top + 2)), fill=_FILL_SL)

    for i, c in enumerate(candles):
        x = x_at(i)
        o, h, l, cl = float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"])
        up = cl >= o
        color = (14, 203, 129, 255) if up else (246, 70, 93, 255)
        draw.line((x, y(h), x, y(l)), fill=color, width=1)
        top, bot = y(max(o, cl)), y(min(o, cl))
        if bot - top < 1:
            bot = top + 1
        draw.rectangle((x - max(1, bw // 2), top, x + max(1, bw // 2), bot), fill=color)

    def _h_line(y_px: int, rgb: tuple[int, int, int], dashed: bool, x0: int) -> None:
        if dashed:
            step = 10
            for xa in range(x0, x_right, step):
                draw.line((xa, y_px, min(xa + 6, x_right), y_px), fill=(*rgb, 255), width=2)
        else:
            draw.line((x0, y_px, x_right, y_px), fill=(*rgb, 255), width=2)

    if entry_f is not None:
        _h_line(y(entry_f), _COL_ENTRY, dashed=False, x0=x_zone0)
        # BE чуть чаще штрих, чем SL/TP (как COL_BE dash [3,3] на overlay).
        if be_f is not None:
            _h_line(y(be_f), _COL_BE, dashed=True, x0=x_zone0)
        if tp_f is not None:
            _h_line(y(tp_f), _COL_TP, dashed=True, x0=x_zone0)
        if sl_f is not None:
            _h_line(y(sl_f), _COL_SL, dashed=True, x0=x_zone0)

    # Вертикаль + подпись «Вход HH:MM» в точке активации ордера.
    if entry_i is not None and entry_f is not None:
        xv = x_at(entry_i)
        ye = y(entry_f)
        for yy in range(pad, height - pad, 8):
            draw.line((xv, yy, xv, min(yy + 4, height - pad)), fill=(240, 185, 11, 160), width=1)
        side = (signal.side if signal is not None else "") or ""
        col = (14, 203, 129, 255) if side == "long" else (246, 70, 93, 255)
        if side not in ("long", "short"):
            col = (240, 185, 11, 255)
        draw.ellipse((xv - 5, ye - 5, xv + 5, ye + 5), outline=col, width=2)
        clock = _fmt_entry_clock(int(candles[entry_i]["time"]) if entry_i is not None else et)
        label = f"Вход {clock}".strip() if clock else "Вход"
        try:
            font = ImageFont.load_default()
        except Exception:  # noqa: BLE001
            font = None
        # Плашка подписи слева/справа от маркера, чтобы не уезжать за край.
        tw = 6 * len(label) + 8
        lx = xv + 8 if xv + tw < width - pad else max(pad, xv - tw - 4)
        ly = max(pad, ye - 18)
        draw.rectangle((lx - 3, ly - 2, lx + tw, ly + 12), fill=(11, 14, 17, 210))
        draw.text((lx, ly), label, fill=_COL_ENTRY + (255,), font=font)

    if signal is not None and entry_i is None:
        # Фолбэк маркера, если бар входа не в окне свечей.
        for i, c in enumerate(candles):
            if int(c["time"]) == int(signal.signal_timestamp):
                x = x_at(i)
                cy = y(float(signal.close))
                col = (14, 203, 129, 255) if signal.side == "long" else (246, 70, 93, 255)
                draw.ellipse((x - 4, cy - 4, x + 4, cy + 4), outline=col, width=2)
                break
        for z in signal.lvl_zones or []:
            try:
                zmin = float(z.get("zone_min") or z.get("min") or 0)
                zmax = float(z.get("zone_max") or z.get("max") or 0)
            except (TypeError, ValueError):
                continue
            if zmin and zmax:
                draw.line((pad, y(zmin), width - pad, y(zmin)), fill=(61, 156, 240, 255), width=1)
                draw.line((pad, y(zmax), width - pad, y(zmax)), fill=(61, 156, 240, 255), width=1)

    # Аннотации триггера на свечном PNG: стена / уровень / зона + короткие подписи
    if signal is not None:
        try:
            from impulse_platform.notify.orderbook_png import _load_font

            font_a = _load_font(12)
        except Exception:  # noqa: BLE001
            try:
                font_a = ImageFont.load_default()
            except Exception:  # noqa: BLE001
                font_a = None

        def _anno_line(price: float, rgb: tuple[int, int, int], tag: str) -> None:
            if price <= 0:
                return
            # Не рисуем за пределами масштаба (уже расширен highs/lows выше — доп. цены
            # могли не попасть; подстрахуемся clamp).
            if price < lo or price > hi:
                return
            yy = y(price)
            draw.line((pad, yy, width - pad, yy), fill=(*rgb, 200), width=1)
            tw = 6 * len(tag) + 6
            draw.rectangle((pad, yy - 12, pad + tw, yy - 1), fill=(11, 14, 17, 200))
            draw.text((pad + 2, yy - 11), tag, fill=(*rgb, 255), font=font_a)

        wall = float(getattr(signal, "wall_price", 0) or 0)
        if wall > 0:
            # Стену добавляем в масштаб, если её ещё нет
            if wall < lo or wall > hi:
                # пересчитать нельзя дёшево — просто clamp label у края
                pass
            _anno_line(wall, _COL_ENTRY, f"СТЕНА {wall:g}")
        level = float(getattr(signal, "level_price", 0) or 0)
        if level > 0:
            _anno_line(level, (61, 156, 240), f"LVL {level:g}")
        stall = float(getattr(signal, "stall_price", 0) or 0)
        if stall > 0:
            _anno_line(stall, (180, 120, 255), f"STALL {stall:g}")
        zlo = float(getattr(signal, "zone_low", 0) or 0)
        zhi = float(getattr(signal, "zone_high", 0) or 0)
        if zlo > 0 and zhi > 0:
            _anno_line(zlo, (61, 156, 240), "ZONE↓")
            _anno_line(zhi, (61, 156, 240), "ZONE↑")
        # Нижняя плашка: краткое «почему»
        from impulse_platform.notify.orderbook_png import signal_trigger_notes

        notes = signal_trigger_notes(signal)
        if notes:
            tip = notes[0][:70]
            draw.rectangle((0, height - 18, width, height), fill=(18, 22, 28, 230))
            draw.text((8, height - 14), tip, fill=(200, 205, 210, 255), font=font_a)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
