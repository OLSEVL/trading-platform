"""Презентер карточек открытых сделок Impulse (порт UX с platform /bots/{id}/cards).

Адаптация под Bybit long/short + SL/TP вместо binary CALL/PUT и экспирации.
Мини-график: Pillow render_chart_png (опционально).
"""

from __future__ import annotations

import base64
import time
from datetime import datetime, timezone
from typing import Any

from impulse_platform.domain import BotRiskSettings, BotTrade, ImpulseSignal
from impulse_platform.notify.telegram import render_chart_png
from impulse_platform.risk.breakeven import break_even_price


def format_price(v: float | None) -> str | None:
    """Короткая цена для UI (как на platform)."""
    if v is None or not isinstance(v, (int, float)) or v <= 0:
        return None
    x = float(v)
    abs_x = abs(x)
    if abs_x >= 1000:
        return f"{x:,.2f}"
    if abs_x >= 1:
        return f"{x:.4f}".rstrip("0").rstrip(".")
    return f"{x:.6f}".rstrip("0").rstrip(".")


def format_active_sec(sec: int) -> str:
    sec = max(0, int(sec))
    if sec < 60:
        return f"{sec}с назад"
    m = sec // 60
    if m < 60:
        return f"{m}м назад"
    return f"{m // 60}ч назад"


def chart_entry_bar_time(trade: Any) -> int:
    """Бар, с которого рисуется вход на картинке карточки.

    Совпадает с chart-trade-overlay.zoneEntryTime: wall-clock entry_ts,
    обрезанный до открытой минуты. entry_bar_time — бар сигнала и часто
    на 10–20 минут раньше реального открытия, из-за этого PNG и график бота
    показывают разное «начало сделки». Цена линии остаётся entry_price.
    Нет entry_ts — откат на бар сигнала, чтобы старые строки не остались без маркера.
    """
    ets = int(getattr(trade, "entry_ts", 0) or 0)
    if ets > 0:
        return (ets // 60) * 60
    return int(getattr(trade, "entry_bar_time", 0) or 0)


def format_entry_clock(ts: int | None) -> str | None:
    """Время активации ордера HH:MM (локаль сервера) — для бейджа на карточке."""
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%H:%M")
    except (OSError, OverflowError, ValueError):
        return None


def side_label_ru(side: str) -> str:
    s = (side or "").lower()
    if s == "long":
        return "Лонг"
    if s == "short":
        return "Шорт"
    return side.upper() if side else "—"


def unrealized_pnl_pct(trade: BotTrade, current_price: float | None) -> float | None:
    """Нереализованный PnL в % от цены входа (без плеча)."""
    entry = float(trade.entry_price or 0)
    if entry <= 0 or current_price is None or current_price <= 0:
        return None
    if trade.side == "long":
        return (float(current_price) - entry) / entry * 100.0
    return (entry - float(current_price)) / entry * 100.0


def progress_pct(
    trade: BotTrade,
    current_price: float | None,
    risk: BotRiskSettings,
    *,
    now_ts: int | None = None,
    bar_seconds: int = 60,
) -> int:
    """Прогресс к TP по цене (0–100). Без таймера max_hold — если TP нет, 0."""
    _ = (risk, now_ts, bar_seconds)
    entry = float(trade.entry_price or 0)
    tp = float(trade.tp) if trade.tp is not None else None
    if entry > 0 and tp is not None and current_price is not None and current_price > 0:
        span = abs(tp - entry)
        if span <= 0:
            return 0
        if trade.side == "long":
            moved = float(current_price) - entry
        else:
            moved = entry - float(current_price)
        return int(max(0, min(100, round(moved / span * 100.0))))
    return 0


def card_payload(
    trade: BotTrade,
    current_price: float | None,
    risk: BotRiskSettings,
    *,
    now_ts: int | None = None,
    timeframe: str = "1",
    bar_seconds: int = 60,
    show_url: str = "",
    chart_thumb_data_uri: str | None = None,
    chart_url: str | None = None,
    orderbook_url: str | None = None,
) -> dict[str, Any]:
    """JSON одной карточки для UI (поля совместимы по смыслу с platform cards)."""
    now = int(now_ts if now_ts is not None else time.time())
    entry_ts = int(trade.entry_ts or 0)
    active_sec = max(0, now - entry_ts) if entry_ts > 0 else 0
    is_up = trade.side == "long"
    pnl_pct = unrealized_pnl_pct(trade, current_price)
    pct = progress_pct(trade, current_price, risk, now_ts=now, bar_seconds=bar_seconds)

    title = (trade.signal_label or trade.strategy_id or "Impulse").strip() or "Impulse"
    teaser_parts = [
        f"{trade.side.upper()}",
        f"entry {format_price(trade.entry_price) or '—'}",
    ]
    if trade.sl is not None:
        teaser_parts.append(f"SL {format_price(trade.sl)}")
    if trade.tp is not None:
        teaser_parts.append(f"TP {format_price(trade.tp)}")
    narrative = (
        f"Открыта {side_label_ru(trade.side).lower()} по {trade.symbol}. "
        f"Режим {trade.mode}. "
        + (" · ".join(teaser_parts))
    )
    technical = (
        f"qty={trade.qty} · bar={trade.entry_bar_time} · "
        f"strategy={trade.strategy_id or '—'} · order={trade.exchange_order_id or '—'}"
    )

    # BE Bybit-style (open+close taker) — та же формула, что chart-trade-overlay / paper.
    entry_px = float(trade.entry_price or 0)
    fee = float(getattr(risk, "taker_fee_rate", 0.00055) or 0.00055)
    be_px = break_even_price(entry_px, trade.side, fee_rate=fee) if entry_px > 0 else None

    # hold_* оставлены в JSON для совместимости UI карточек — без дедлайна max_hold.
    return {
        "id": trade.id,
        "symbol": trade.symbol,
        "instrument": trade.symbol,  # алиас как в platform UI
        "side": trade.side,
        "side_ru": side_label_ru(trade.side),
        "is_up": is_up,
        "mode": trade.mode,
        "timeframe": f"{timeframe}м" if str(timeframe).isdigit() else str(timeframe),
        "timeframe_raw": str(timeframe),
        "entry_price": format_price(trade.entry_price),
        "entry_price_raw": float(trade.entry_price or 0) or None,
        "entry_time_label": format_entry_clock(entry_ts),
        "current_price": format_price(current_price) if current_price else None,
        "current_price_raw": float(current_price) if current_price else None,
        "sl": format_price(trade.sl) if trade.sl is not None else None,
        "sl_raw": float(trade.sl) if trade.sl is not None else None,
        "tp": format_price(trade.tp) if trade.tp is not None else None,
        "tp_raw": float(trade.tp) if trade.tp is not None else None,
        # Цена безубыточности (не путать с меткой SL→BE после переноса стопа).
        "be": format_price(be_px) if be_px else None,
        "be_raw": float(be_px) if be_px else None,
        "sl_be_moved": bool(trade.sl_be_moved),
        "sl_be_step": int(trade.sl_be_step or 0),
        "sl_protect_label": (
            "SL→BE"
            if trade.sl_be_moved and int(trade.sl_be_step or 0) >= 2
            else (
                "SL→вход"
                if trade.sl_be_moved or int(trade.sl_be_step or 0) >= 1
                else None
            )
        ),
        "qty": trade.qty,
        "pnl_pct": round(pnl_pct, 3) if pnl_pct is not None else None,
        "pnl_pct_label": (
            f"{pnl_pct:+.2f}%" if pnl_pct is not None else "—"
        ),
        "active_sec": active_sec,
        "active_label": format_active_sec(active_sec),
        "hold_left_sec": None,
        "hold_left_label": "до SL/TP",
        "hold_deadline_ts": None,
        "progress_pct": pct,
        "strategy_title": title,
        "strategy_teaser": " · ".join(teaser_parts),
        "strategy_narrative": narrative,
        "technical_details": technical,
        "entry_ts": entry_ts or None,
        "entry_bar_time": int(trade.entry_bar_time or 0) or None,
        "created_ts": entry_ts or None,
        "status": "active",
        "status_label": "Активна",
        "show_url": show_url,
        "chart_thumb_data_uri": chart_thumb_data_uri,
        "chart_url": chart_url,
        # PNG стакана с легендой триггера (модалка карточки / Telegram)
        "orderbook_url": orderbook_url,
        "close_url": f"/api/bots/{trade.bot_id}/trades/{trade.id}/close",
    }


def _window_candles_around_entry(
    candles: list[dict[str, Any]],
    entry_time: int,
    *,
    bars_before: int = 16,
) -> list[dict[str, Any]]:
    """Обрезать серию так, чтобы бар входа был слева от центра: видно старт заливки."""
    if not candles or not entry_time:
        return candles
    et = int(entry_time)
    idx = None
    best = None
    for i, c in enumerate(candles):
        try:
            t = int(c["time"])
        except (KeyError, TypeError, ValueError):
            continue
        if t == et:
            idx = i
            break
        if t <= et:
            best = i
    if idx is None:
        idx = best
    if idx is None:
        return candles
    start = max(0, int(idx) - int(bars_before))
    return candles[start:]


def build_thumb_data_uri(
    candles: list[dict[str, Any]],
    trade: BotTrade,
    *,
    width: int = 420,
    height: int = 230,
    fee_rate: float = 0.00055,
) -> str | None:
    """PNG thumb → data URI. Без Pillow вернёт None."""
    if not candles:
        return None
    # Тот же минутный бар, что зона на графике бота (entry_ts→1m), не бар сигнала.
    entry_t = chart_entry_bar_time(trade)
    entry_px = float(trade.entry_price) if trade.entry_price else None
    # Линия BE на thumb — как на LWC overlay (#c084fc).
    be_px = (
        break_even_price(entry_px, trade.side, fee_rate=float(fee_rate))
        if entry_px and entry_px > 0
        else None
    )
    # Окно вокруг входа: заливка SL/TP стартует с маркера «Вход HH:MM», не с левого края.
    view = _window_candles_around_entry(candles, entry_t, bars_before=16)
    signal = ImpulseSignal(
        symbol=trade.symbol,
        strategy_id=trade.strategy_id or "manual",
        kind="profile",
        color="green" if trade.side == "long" else "red",
        side=trade.side,  # type: ignore[arg-type]
        entry_regime="manual",
        close=float(trade.entry_price or 0),
        signal_timestamp=entry_t,
        label=trade.signal_label or "",
    )
    png = render_chart_png(
        view,
        signal,
        width=width,
        height=height,
        entry=entry_px,
        sl=float(trade.sl) if trade.sl is not None else None,
        tp=float(trade.tp) if trade.tp is not None else None,
        be=be_px,
        entry_time=entry_t or None,
    )
    if not png:
        return None
    b64 = base64.b64encode(png).decode("ascii")
    return f"data:image/png;base64,{b64}"


def server_time_iso(now_ts: int | None = None) -> str:
    ts = int(now_ts if now_ts is not None else time.time())
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
