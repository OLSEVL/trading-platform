"""Candle-replay бэктест Impulse (порт идеи platform BotBacktestEngine).

Отличия от PO: вход по close закрытого бара, выход SL/TP (как PaperEngine),
не expiry + payout. Сделки живут только в backtest_trades, не в live trades.
"""

from __future__ import annotations

from typing import Any, Callable

from impulse_platform.domain import BotRiskSettings, ImpulseSignal
from impulse_platform.risk.breakeven import (
    DEFAULT_TAKER_FEE,
    activation_ok,
    apply_profit_buffer,
    be_with_buffer,
    break_even_price,
    crossed_level,
    favorable_extreme,
    is_tighter,
    normalize_sl_to_be_mode,
    normalize_sl_to_be_trigger,
    trail_stop,
    trigger_price,
)
from impulse_platform.risk.sizing import stake_to_qty


AnalyzeFn = Callable[..., dict[str, Any]]


def _wr(wins: int, losses: int) -> float | None:
    tot = wins + losses
    if tot <= 0:
        return None
    return round(100.0 * wins / tot, 2)


def _exit_on_bar(
    pos: dict[str, Any], bar: dict[str, Any], risk: BotRiskSettings, bar_seconds: int
) -> tuple[str, float] | None:
    """SL/TP по high/low бара (если оба в одном баре — SL, консервативно). Без max_hold."""
    _ = (risk, bar_seconds)  # risk/bar_seconds оставлены для совместимости вызовов
    high = float(bar["high"])
    low = float(bar["low"])
    sl = pos.get("sl")
    tp = pos.get("tp")
    side = pos["side"]
    if side == "long":
        sl_hit = sl is not None and low <= float(sl)
        tp_hit = tp is not None and high >= float(tp)
        if sl_hit:
            return "sl", float(sl)
        if tp_hit:
            return "tp", float(tp)
    else:
        sl_hit = sl is not None and high >= float(sl)
        tp_hit = tp is not None and low <= float(tp)
        if sl_hit:
            return "sl", float(sl)
        if tp_hit:
            return "tp", float(tp)
    return None


def _maybe_move_sl_be(pos: dict[str, Any], bar: dict[str, Any], risk: BotRiskSettings) -> None:
    """Политика SL→BE как в PaperEngine (буфер / close|wick / порог / two_step / trail)."""
    mode = normalize_sl_to_be_mode(getattr(risk, "sl_to_be_mode", None))
    if mode == "off":
        return
    side = str(pos.get("side") or "long")
    entry = float(pos.get("entry_price") or 0)
    if entry <= 0:
        return
    fee = float(getattr(risk, "taker_fee_rate", DEFAULT_TAKER_FEE) or DEFAULT_TAKER_FEE)
    buffer = float(getattr(risk, "sl_to_be_buffer_percent", 0) or 0)
    trigger = normalize_sl_to_be_trigger(getattr(risk, "sl_to_be_trigger", None))
    be = break_even_price(entry, side, fee_rate=fee)
    be_buf = be_with_buffer(entry, side, fee_rate=fee, buffer_percent=buffer)
    entry_buf = apply_profit_buffer(side, entry, buffer)
    fav = favorable_extreme(side, bar, None)
    trig = trigger_price(side, bar, None, trigger)
    if fav is None or trig is None:
        return
    init_sl = pos.get("initial_sl")
    if init_sl is None:
        init_sl = pos.get("sl")
        pos["initial_sl"] = init_sl
    can_arm = crossed_level(side, trig, be) and activation_ok(
        side,
        entry,
        pos.get("tp"),
        float(init_sl) if init_sl is not None else None,
        fav,
        activate_pct=float(getattr(risk, "sl_to_be_activate_pct", 0) or 0),
        activate_r=float(getattr(risk, "sl_to_be_activate_r", 0) or 0),
    )
    step = int(pos.get("sl_be_step") or 0)
    old = float(pos["sl"]) if pos.get("sl") is not None else None

    def _apply(new_sl: float, new_step: int, final: bool) -> None:
        nonlocal old
        if not is_tighter(side, new_sl, old):
            if final:
                pos["sl_be_moved"] = True
                pos["sl_be_step"] = max(step, new_step)
            return
        pos["sl"] = float(new_sl)
        pos["sl_be_step"] = new_step
        pos["sl_be_moved"] = bool(final)
        pos["sl_be_moved_ts"] = int(bar.get("time") or 0)
        if pos.get("sl_trail_extreme") is None:
            pos["sl_trail_extreme"] = fav
        old = float(new_sl)

    if can_arm and not pos.get("sl_be_moved"):
        if mode == "two_step":
            if step < 1:
                _apply(entry_buf, 1, final=False)
            if int(pos.get("sl_be_step") or 0) >= 1 and crossed_level(side, trig, be):
                _apply(be_buf, 2, final=True)
        elif mode == "entry":
            _apply(entry_buf, 1, final=True)
        else:
            _apply(be_buf, 2, final=True)

    if bool(getattr(risk, "sl_trail_after_be", False)) and pos.get("sl_be_moved"):
        trail_pct = float(getattr(risk, "sl_trail_percent", 0) or 0)
        if trail_pct > 0:
            ext = pos.get("sl_trail_extreme")
            if ext is None:
                ext = fav
            else:
                ext = max(float(ext), float(fav)) if side == "long" else min(float(ext), float(fav))
            pos["sl_trail_extreme"] = ext
            trailed = trail_stop(side, float(ext), trail_pct)
            if is_tighter(side, trailed, float(pos["sl"]) if pos.get("sl") is not None else None):
                pos["sl"] = float(trailed)


def _pnl(side: str, entry: float, exit_px: float, qty: float) -> float:
    if side == "long":
        return (exit_px - entry) * qty
    return (entry - exit_px) * qty


def _round_trip_fee(qty: float, entry: float, fee_rate: float) -> float:
    """Комиссия за круг (вход+выход) от номинала: 2 × taker × qty × entry."""
    return 2.0 * float(fee_rate or 0.0) * float(qty or 0.0) * float(entry or 0.0)


def replay_bars(
    symbol: str,
    bars: list[dict[str, Any]],
    *,
    analyze_fn: AnalyzeFn,
    analyze_kwargs: dict[str, Any] | None = None,
    risk: BotRiskSettings,
    fee_rate: float | None = None,
    bar_seconds: int = 60,
    from_ts: int = 0,
    to_ts: int | None = None,
    warmup: int = 30,
    max_open: int = 3,
    one_per_symbol: bool = True,
    lookback: int | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> list[dict[str, Any]]:
    """Прогон одной пары. Возвращает закрытые сделки (dict).

    lookback — сколько последних баров отдавать в analyze (вместо O(n²) срезов).
    fee_rate — taker-комиссия на сторону; None → из risk.taker_fee_rate.
    По каждой сделке: pnl_usdt — нетто (с комиссией), gross_pnl_usdt — до неё,
    fee_usdt — удержанная комиссия.
    """
    kwargs = dict(analyze_kwargs or {})
    fee_rate_eff = float(
        getattr(risk, "taker_fee_rate", 0.0) if fee_rate is None else fee_rate
    ) or 0.0
    n = len(bars)
    if n < warmup + 2:
        return []
    open_pos: list[dict[str, Any]] = []
    closed: list[dict[str, Any]] = []
    last_signal_bar = -10**9

    def settle(bar: dict[str, Any]) -> None:
        keep: list[dict[str, Any]] = []
        for pos in open_pos:
            # Сначала SL/TP по текущему стопу; затем (если живы) перенос SL на BE/entry.
            hit = _exit_on_bar(pos, bar, risk, bar_seconds)
            if hit:
                reason, px = hit
                gross = round(_pnl(pos["side"], pos["entry_price"], px, pos["qty"]), 4)
                fee = round(
                    _round_trip_fee(pos["qty"], pos["entry_price"], fee_rate_eff), 4
                )
                closed.append(
                    {
                        **pos,
                        "status": "closed",
                        "exit_price": px,
                        "exit_ts": int(bar["time"]),
                        "exit_reason": reason,
                        "pnl_usdt": round(gross - fee, 4),
                        "gross_pnl_usdt": gross,
                        "fee_usdt": fee,
                    }
                )
                continue
            _maybe_move_sl_be(pos, bar, risk)
            keep.append(pos)
        open_pos[:] = keep

    end_i = n - 1
    for i in range(warmup, n):
        if should_cancel and should_cancel():
            break
        bar = bars[i]
        t = int(bar["time"])
        if to_ts is not None and t > int(to_ts):
            end_i = i
            break
        settle(bar)
        if t < int(from_ts):
            continue
        if one_per_symbol and open_pos:
            continue
        # max_open <= 0 → без лимита на число одновременных позиций в прогоне.
        if int(max_open) > 0 and len(open_pos) >= int(max_open):
            continue
        # Не два сигнала на одном баре
        if i == last_signal_bar:
            continue
        if lookback and lookback > 0:
            closed_slice = bars[max(0, i + 1 - lookback) : i + 1]
        else:
            closed_slice = bars[: i + 1]
        result = analyze_fn(symbol, closed_slice, None, **kwargs)
        sig: ImpulseSignal | None = result.get("paper") if result else None
        if sig is None:
            continue
        last_signal_bar = i
        entry = float(sig.close or bar["close"])
        qty = stake_to_qty(float(risk.stake_usdt), entry, int(risk.leverage))
        if qty <= 0:
            continue
        sl_pct = float(risk.sl_percent) / 100.0
        tp_pct = float(risk.tp_percent) / 100.0
        if sig.side == "long":
            sl = entry * (1.0 - sl_pct)
            tp = entry * (1.0 + tp_pct)
        else:
            sl = entry * (1.0 + sl_pct)
            tp = entry * (1.0 - tp_pct)
        open_pos.append(
            {
                "symbol": symbol.upper(),
                "side": sig.side,
                "entry_price": entry,
                "qty": qty,
                "sl": sl,
                "tp": tp,
                "entry_ts": t,
                "entry_bar_time": t,
                "strategy_id": sig.strategy_id,
                "signal_label": sig.label or "",
                "status": "open",
                "sl_be_moved": False,
                "sl_be_step": 0,
                "initial_sl": sl,
                "sl_trail_extreme": None,
            }
        )

    # Хвост: закрыть оставшиеся по последнему бару окна
    last = bars[min(end_i, n - 1)]
    for pos in list(open_pos):
        px = float(last["close"])
        gross = round(_pnl(pos["side"], pos["entry_price"], px, pos["qty"]), 4)
        fee = round(_round_trip_fee(pos["qty"], pos["entry_price"], fee_rate_eff), 4)
        closed.append(
            {
                **pos,
                "status": "closed",
                "exit_price": px,
                "exit_ts": int(last["time"]),
                "exit_reason": "end_of_data",
                "pnl_usdt": round(gross - fee, 4),
                "gross_pnl_usdt": gross,
                "fee_usdt": fee,
            }
        )
    open_pos.clear()
    return closed


def build_summary(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Метрики как на platform (без payout-юнитов — PnL в USDT)."""
    wins = losses = draws = 0
    gross_win = gross_loss = 0.0
    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    curve: list[dict[str, Any]] = []
    win_streak = loss_streak = 0
    max_win_streak = max_loss_streak = 0
    ordered = sorted(trades, key=lambda t: int(t.get("entry_ts") or 0))
    for t in ordered:
        pnl = float(t.get("pnl_usdt") or 0)
        equity += pnl
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
        curve.append({"t": int(t.get("exit_ts") or t.get("entry_ts") or 0), "equity": round(equity, 4)})
        if pnl > 0:
            wins += 1
            gross_win += pnl
            win_streak += 1
            loss_streak = 0
            max_win_streak = max(max_win_streak, win_streak)
        elif pnl < 0:
            losses += 1
            gross_loss += pnl
            loss_streak += 1
            win_streak = 0
            max_loss_streak = max(max_loss_streak, loss_streak)
        else:
            draws += 1
            win_streak = loss_streak = 0
    pf = None
    if gross_loss < 0:
        pf = round(gross_win / abs(gross_loss), 3)
    elif wins > 0:
        pf = None  # бесконечность → «—» в UI
    gross_total = sum(
        float(t.get("gross_pnl_usdt", t.get("pnl_usdt") or 0)) for t in ordered
    )
    fee_total = sum(float(t.get("fee_usdt") or 0) for t in ordered)
    if len(curve) > 400:
        step = max(1, len(curve) // 400)
        last_pt = curve[-1]
        curve = curve[::step]
        if curve[-1] != last_pt:
            curve.append(last_pt)
    return {
        "trades": len(ordered),
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "winrate": _wr(wins, losses),
        # pnl_usdt — нетто (с комиссией); gross/fee — для прозрачности.
        "pnl_usdt": round(sum(float(t.get("pnl_usdt") or 0) for t in ordered), 4),
        "gross_pnl_usdt": round(gross_total, 4),
        "fee_usdt": round(fee_total, 4),
        "profit_factor": pf,
        "max_drawdown_usdt": round(max_dd, 4),
        "max_win_streak": max_win_streak,
        "max_loss_streak": max_loss_streak,
        "equity_curve": curve,
    }
