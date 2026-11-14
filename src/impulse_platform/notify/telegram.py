"""Telegram alerts + простой PNG-чарт (Pillow, опционально).

Настройки в settings.impulse / bot.settings (не PO-expiry):
  telegram_enabled, telegram_bot_token, telegram_chat_id,
  telegram_send_chart, telegram_chart_candles
"""

from __future__ import annotations

import io
import logging
from typing import Any

import httpx

from impulse_platform.domain import ImpulseSignal

log = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, token: str = "", chat_id: str = "") -> None:
        self.token = (token or "").strip()
        self.chat_id = str(chat_id or "").strip()

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def send_signal(
        self,
        signal: ImpulseSignal,
        *,
        candles: list[dict[str, Any]] | None = None,
        send_chart: bool = True,
        chart_candles: int = 50,
    ) -> bool:
        if not self.enabled:
            return False
        text = (
            f"<b>{signal.symbol}</b> {signal.side.upper()} · {signal.label or signal.strategy_id}\n"
            f"{signal.color} · conf={signal.confidence:.2f} · close={signal.close}\n"
            f"LVL: {' '.join(signal.lvl_labels) or '—'}"
            + (" · prev" if signal.is_prev else "")
        )
        ok = self._send_message(text)
        if ok and send_chart and candles:
            png = render_chart_png(candles[-max(20, min(80, chart_candles)) :], signal)
            if png:
                self._send_photo(png, caption=f"{signal.symbol} {signal.label}")
        return ok

    def _send_message(self, text: str) -> bool:
        try:
            r = httpx.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=15.0,
            )
            return r.is_success
        except Exception as exc:  # noqa: BLE001
            log.warning("telegram message failed: %s", exc)
            return False

    def _send_photo(self, png: bytes, caption: str = "") -> bool:
        try:
            r = httpx.post(
                f"https://api.telegram.org/bot{self.token}/sendPhoto",
                data={"chat_id": self.chat_id, "caption": caption[:200]},
                files={"photo": ("chart.png", png, "image/png")},
                timeout=30.0,
            )
            return r.is_success
        except Exception as exc:  # noqa: BLE001
            log.warning("telegram photo failed: %s", exc)
            return False


def render_chart_png(
    candles: list[dict[str, Any]],
    signal: ImpulseSignal | None = None,
    width: int = 640,
    height: int = 360,
) -> bytes | None:
    """Минимальный OHLC PNG. Pillow опционален — без него None."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    if not candles:
        return None
    img = Image.new("RGB", (width, height), (11, 14, 17))
    draw = ImageDraw.Draw(img)
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    lo, hi = min(lows), max(highs)
    if hi <= lo:
        hi = lo + 1e-9
    n = len(candles)
    pad = 20
    usable_w = width - 2 * pad
    usable_h = height - 2 * pad
    bw = max(1, usable_w // max(1, n) - 1)

    def y(price: float) -> int:
        return int(pad + (1.0 - (price - lo) / (hi - lo)) * usable_h)

    for i, c in enumerate(candles):
        x = pad + int(i * usable_w / n) + bw // 2
        o, h, l, cl = float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"])
        up = cl >= o
        color = (14, 203, 129) if up else (246, 70, 93)
        draw.line((x, y(h), x, y(l)), fill=color, width=1)
        top, bot = y(max(o, cl)), y(min(o, cl))
        if bot - top < 1:
            bot = top + 1
        draw.rectangle((x - max(1, bw // 2), top, x + max(1, bw // 2), bot), fill=color)

    if signal is not None:
        # Маркер по signal_timestamp
        for i, c in enumerate(candles):
            if int(c["time"]) == int(signal.signal_timestamp):
                x = pad + int(i * usable_w / n) + bw // 2
                cy = y(float(signal.close))
                col = (14, 203, 129) if signal.side == "long" else (246, 70, 93)
                draw.ellipse((x - 4, cy - 4, x + 4, cy + 4), outline=col, width=2)
                # LVL зоны — горизонтальные линии
                for z in signal.lvl_zones or []:
                    try:
                        zmin = float(z.get("zone_min") or z.get("min") or 0)
                        zmax = float(z.get("zone_max") or z.get("max") or 0)
                    except (TypeError, ValueError):
                        continue
                    if zmin and zmax:
                        draw.line((pad, y(zmin), width - pad, y(zmin)), fill=(61, 156, 240), width=1)
                        draw.line((pad, y(zmax), width - pad, y(zmax)), fill=(61, 156, 240), width=1)
                break

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
