"""Paper / dry-run lifecycle: open on signal, settle by SL/TP (без max_hold).

Также риск-гейты: max_open_trades, daily_loss_usdt, occupancy.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from impulse_platform.domain import BotRiskSettings, BotSignal, BotTrade, ImpulseSignal, TradingMode
from impulse_platform.impulse import config as cfg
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


class PaperEngine:
    """Открытие/закрытие сделок через repo + optional ExecutionPort."""

    def __init__(self, repo, executor=None, log=None) -> None:
        self.repo = repo
        self.executor = executor  # DryRunExecutor | BybitExecutor | None
        # log(bot_id, msg, level) — тот же лог бота, что читает UI (BotScannerManager.log).
        # None → логирование выключено (юнит-тесты / бэктест).
        self._log_fn = log
        # Текст последней ошибки открытия: API отдаёт его вместо общего "open failed".
        self.last_error: str = ""
        # Локальный кэш skip; плюс делим set на executor (новые PaperEngine каждый settle).
        self._skip_sl_amend: set[str] = set()
        if executor is not None:
            shared = getattr(executor, "_skip_sl_amend", None)
            if shared is None:
                shared = set()
                try:
                    setattr(executor, "_skip_sl_amend", shared)
                except Exception:  # noqa: BLE001
                    shared = self._skip_sl_amend
            self._skip_sl_amend = shared

    def _fail(self, bot_id: str, msg: str) -> None:
        """Запомнить причину отказа и записать её в лог бота (level=error). Никогда не бросает."""
        self.last_error = msg
        if self._log_fn is None:
            return
        try:
            self._log_fn(bot_id, msg, "error")
        except Exception:  # noqa: BLE001 — сбой логгера не должен ломать торговый путь
            pass

    def can_open(
        self,
        bot_id: str,
        symbol: str,
        impulse_cfg: dict[str, Any],
        risk: BotRiskSettings,
    ) -> tuple[bool, str]:
        """Occupancy + max_open + daily_loss."""
        open_trades = self.repo.list_trades(bot_id, status="open")
        if cfg.flag(impulse_cfg, "occupancy_blocks_paper", True):
            scope = cfg.occupancy_scope(impulse_cfg)
            if scope == "bot" and open_trades:
                return False, "occupancy:bot"
            if scope == "instrument" and any(t.symbol == symbol for t in open_trades):
                return False, "occupancy:instrument"
        # 0 / отрицательное = неограниченно (дефолт продукта).
        lim = int(risk.max_open_trades)
        if lim > 0 and len(open_trades) >= lim:
            return False, "max_open_trades"
        daily = self.repo.daily_realized_pnl(bot_id)
        # 0 / отрицательное = без лимита (как max_open_trades).
        loss_limit = float(risk.daily_loss_usdt)
        if loss_limit > 0 and daily <= -loss_limit:
            return False, "daily_loss"
        return True, ""

    def can_alert(
        self,
        bot_id: str,
        symbol: str,
        impulse_cfg: dict[str, Any],
    ) -> bool:
        if not cfg.flag(impulse_cfg, "occupancy_blocks_alerts", False):
            return True
        open_trades = self.repo.list_trades(bot_id, status="open")
        scope = cfg.occupancy_scope(impulse_cfg)
        if scope == "bot":
            return not open_trades
        return not any(t.symbol == symbol for t in open_trades)

    def open_from_signal(
        self,
        bot_id: str,
        signal: BotSignal | ImpulseSignal,
        *,
        mode: TradingMode,
        risk: BotRiskSettings,
        bar_seconds: int = 60,
    ) -> BotTrade | None:
        """Открыть paper/demo/live по сигналу. None если риск запретил."""
        # Rdn-сигналы могут нести явные sl/tp; иначе — %% из risk
        sl_px = getattr(signal, "sl", None)
        tp_px = getattr(signal, "tp", None)
        return self._open_trade(
            bot_id=bot_id,
            symbol=signal.symbol,
            side=signal.side,
            entry=float(signal.close),
            mode=mode,
            risk=risk,
            entry_bar_time=int(signal.signal_timestamp),
            strategy_id=signal.strategy_id,
            signal_label=signal.label or "",
            sl_override=float(sl_px) if sl_px not in (None, 0, 0.0) else None,
            tp_override=float(tp_px) if tp_px not in (None, 0, 0.0) else None,
        )

    def open_manual(
        self,
        bot_id: str,
        *,
        symbol: str,
        side: str,
        entry: float,
        mode: TradingMode,
        risk: BotRiskSettings,
        stake_usdt: float | None = None,
        sl_percent: float | None = None,
        tp_percent: float | None = None,
        skip_occupancy: bool = True,
        impulse_cfg: dict[str, Any] | None = None,
    ) -> tuple[BotTrade | None, str]:
        """
        Ручная покупка (long) / продажа (short).
        Возвращает (trade, error). error пустой при успехе.
        По умолчанию occupancy не блокирует (явный клик пользователя),
        но max_open_trades и daily_loss остаются в силе.
        """
        symbol = str(symbol or "").upper().strip()
        side = str(side or "").lower().strip()
        if side not in ("long", "short"):
            return None, "side must be long|short"
        if not symbol:
            return None, "symbol required"
        entry = float(entry or 0)
        if entry <= 0:
            return None, "invalid entry price"

        # Риск: max_open + daily_loss (+ occupancy если не skip)
        if skip_occupancy:
            open_trades = self.repo.list_trades(bot_id, status="open")
            lim = int(risk.max_open_trades)
            if lim > 0 and len(open_trades) >= lim:
                return None, "max_open_trades"
            daily = self.repo.daily_realized_pnl(bot_id)
            # 0 / отрицательное = без лимита (как max_open_trades).
            loss_limit = float(risk.daily_loss_usdt)
            if loss_limit > 0 and daily <= -loss_limit:
                return None, "daily_loss"
        else:
            ok, reason = self.can_open(bot_id, symbol, impulse_cfg or {}, risk)
            if not ok:
                return None, reason

        # Локальный risk с опциональным stake/sl/tp из UI
        risk_use = risk.model_copy(deep=True)
        if stake_usdt is not None and float(stake_usdt) > 0:
            risk_use.stake_usdt = float(stake_usdt)
        if sl_percent is not None:
            risk_use.sl_percent = float(sl_percent)
        if tp_percent is not None:
            risk_use.tp_percent = float(tp_percent)

        trade = self._open_trade(
            bot_id=bot_id,
            symbol=symbol,
            side=side,
            entry=entry,
            mode=mode,
            risk=risk_use,
            entry_bar_time=int(time.time()),
            strategy_id="manual",
            signal_label="manual",
        )
        if trade is None:
            return None, "open failed (qty/exchange)"
        return trade, ""

    def close_manual(self, trade: BotTrade, price: float) -> BotTrade:
        """Закрыть открытую сделку вручную (exit_reason=manual)."""
        return self._close(trade, float(price), "manual")

    def _open_trade(
        self,
        *,
        bot_id: str,
        symbol: str,
        side: str,
        entry: float,
        mode: TradingMode,
        risk: BotRiskSettings,
        entry_bar_time: int,
        strategy_id: str,
        signal_label: str,
        sl_override: float | None = None,
        tp_override: float | None = None,
    ) -> BotTrade | None:
        """Общий путь открытия: sizing → executor → insert_trade."""
        # Для demo/live берём lotSizeFilter биржи: qty округляется вниз до qtyStep
        # (иначе Bybit 10001 "Qty invalid"). dry_run — без биржи, прежнее округление.
        lot: dict[str, float] | None = None
        if self.executor is not None and mode != TradingMode.DRY_RUN:
            try:
                lot = self.executor.lot_size(symbol)
            except Exception as exc:  # noqa: BLE001
                # Не знаем шаг → не рискуем отправить заведомо невалидный qty (но причину логируем)
                self._fail(
                    bot_id,
                    f"ORDER REJECTED {symbol} {side.upper()} [{mode.value}]: "
                    f"lot size lookup failed — {exc}",
                )
                return None
        # Свежая цена для demo/live: сигнал может быть старше (круг скана 90+ с),
        # и SL/TP от устаревшего close приходят не с той стороны → Bybit 10001
        # (StopLoss set for Sell should greater base_price).
        ref_price = float(entry)
        if self.executor is not None and mode != TradingMode.DRY_RUN:
            try:
                px = self.executor.last_price(symbol)
                if px and float(px) > 0:
                    ref_price = float(px)
            except Exception:  # noqa: BLE001
                pass
        qty = stake_to_qty(
            risk.stake_usdt,
            ref_price,
            risk.leverage,
            qty_step=(lot or {}).get("qty_step"),
            min_qty=(lot or {}).get("min_qty"),
            min_notional=(lot or {}).get("min_notional"),
        )
        if qty <= 0 or ref_price <= 0:
            self._fail(
                bot_id,
                f"ORDER SKIPPED {symbol} {side.upper()} [{mode.value}]: qty=0 "
                f"(stake={risk.stake_usdt} lev={risk.leverage} entry={ref_price} lot={lot}) — "
                "ниже minQty/minNotional или qtyStep",
            )
            return None
        sl_pct = abs(float(risk.sl_percent)) / 100.0
        tp_pct = abs(float(risk.tp_percent)) / 100.0
        if side == "long":
            sl = ref_price * (1.0 - sl_pct) if sl_pct > 0 else None
            tp = ref_price * (1.0 + tp_pct) if tp_pct > 0 else None
        else:
            sl = ref_price * (1.0 + sl_pct) if sl_pct > 0 else None
            tp = ref_price * (1.0 - tp_pct) if tp_pct > 0 else None
        # Явные уровни из Rdn-сигнала (если валидны относительно стороны)
        if sl_override and sl_override > 0:
            if (side == "long" and sl_override < ref_price) or (
                side == "short" and sl_override > ref_price
            ):
                sl = float(sl_override)
        if tp_override and tp_override > 0:
            if (side == "long" and tp_override > ref_price) or (
                side == "short" and tp_override < ref_price
            ):
                tp = float(tp_override)

        taker_rate = float(getattr(risk, "taker_fee_rate", DEFAULT_TAKER_FEE) or DEFAULT_TAKER_FEE)
        maker_rate = float(getattr(risk, "maker_fee_rate", 0.0002) or 0.0002)
        want_maker_entry = bool(getattr(risk, "maker_entry", False))
        tp_maker = bool(getattr(risk, "maker_exit_tp", False))

        exchange_order_id = None
        fill_entry = entry
        entry_maker = False
        if self.executor is not None and mode != TradingMode.DRY_RUN:
            order = None
            # Maker-вход: post-only лимитка по свежей цене; не залилось → market (taker).
            if want_maker_entry:
                # Пассивная цена (bid для long / ask для short), чтобы post-only
                # не пересекал спред и реально набирал maker-комиссию.
                maker_px = ref_price
                tob = getattr(self.executor, "top_of_book", None)
                if tob is not None:
                    try:
                        tb = tob(symbol)
                        if tb:
                            bid, ask = tb
                            maker_px = float(ask if side == "short" else bid) or ref_price
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    order = self.executor.place_limit(
                        symbol, side, qty, maker_px, post_only=True, timeout=1.0
                    )
                except Exception:  # noqa: BLE001
                    order = None
                if order is not None and order.get("avg_price"):
                    entry_maker = True
                else:
                    order = None
            if order is None:
                try:
                    # Ордер без вложенных SL/TP: их цена привязана к пред-филловой цене
                    # (может оказаться не с той стороны → Bybit 10001). Уровни ставим
                    # после фила по фактической средней цене.
                    order = self.executor.place_market(symbol, side, qty)
                except Exception as exc:  # noqa: BLE001
                    self._fail(
                        bot_id,
                        f"ORDER REJECTED {symbol} {side.upper()} [{mode.value}] qty={qty}: "
                        f"{type(exc).__name__}: {exc}",
                    )
                    return None
            exchange_order_id = str(order.get("id") or "") or None
            if order.get("avg_price"):
                fill_entry = float(order["avg_price"])
            # Уровни от фактической цены входа (консистентно с entry_price).
            if side == "long":
                sl = fill_entry * (1.0 - sl_pct) if sl_pct > 0 else None
                tp = fill_entry * (1.0 + tp_pct) if tp_pct > 0 else None
            else:
                sl = fill_entry * (1.0 + sl_pct) if sl_pct > 0 else None
                tp = fill_entry * (1.0 - tp_pct) if tp_pct > 0 else None
            if sl_override and sl_override > 0 and (
                (side == "long" and sl_override < fill_entry)
                or (side == "short" and sl_override > fill_entry)
            ):
                sl = float(sl_override)
            if tp_override and tp_override > 0 and (
                (side == "long" and tp_override > fill_entry)
                or (side == "short" and tp_override < fill_entry)
            ):
                tp = float(tp_override)
            # Ставим защиту на бирже по факту фила (TP может быть maker-лимиткой).
            setter = getattr(self.executor, "set_stop_loss", None)
            if setter is not None and sl is not None:
                try:
                    setter(
                        symbol,
                        float(sl),
                        tp=float(tp) if tp is not None else None,
                        tp_maker=tp_maker,
                    )
                except Exception as exc:  # noqa: BLE001
                    self._fail(
                        bot_id,
                        f"SL/TP set failed {symbol} {side.upper()} [{mode.value}]: {exc}",
                    )
        elif self.executor is not None and mode == TradingMode.DRY_RUN:
            order = None
            if want_maker_entry:
                try:
                    order = self.executor.place_limit(symbol, side, qty, ref_price, post_only=True)
                except Exception:  # noqa: BLE001
                    order = None
                if order is not None and order.get("avg_price"):
                    entry_maker = True
                else:
                    order = None
            if order is None:
                order = self.executor.place_market(symbol, side, qty, sl=sl, tp=tp)
            exchange_order_id = str(order.get("id") or "") or None

        entry_fee_rate = maker_rate if entry_maker else taker_rate

        trade = BotTrade(
            id=str(uuid.uuid4())[:12],
            bot_id=bot_id,
            symbol=symbol,
            side=side,  # type: ignore[arg-type]
            mode=mode.value,
            status="open",
            qty=qty,
            entry_price=fill_entry,
            sl=sl,
            tp=tp,
            entry_ts=int(time.time()),
            entry_bar_time=int(entry_bar_time),
            strategy_id=strategy_id,
            signal_label=signal_label,
            exchange_order_id=exchange_order_id,
            initial_sl=sl,
            entry_fee_rate=entry_fee_rate,
        )
        self.repo.insert_trade(trade)
        return trade

    def settle_open(
        self,
        bot_id: str,
        symbol: str,
        last_price: float,
        last_bar_time: int,
        *,
        risk: BotRiskSettings,
        bar_seconds: int = 60,
        bars: list[dict[str, Any]] | None = None,
    ) -> list[BotTrade]:
        """Проверить SL/TP для открытых по символу. Возвращает закрытые.

        Важно: при передаче ``bars`` выход считается по high/low (как бэктест и график),
        а не по одному last/close — иначе wick/пробой TP на закрытом баре «отскакивает»
        и сделка остаётся open. Без bars — фолбэк на last_price (тикер).

        До выхода: политика SL→BE (буфер / close|wick / порог %%·R / two_step / trail).

        bar_seconds / last_bar_time — совместимость вызовов сканера.
        """
        _ = (last_bar_time, bar_seconds)
        closed: list[BotTrade] = []
        for trade in self.repo.list_trades(bot_id, status="open", symbol=symbol):
            # Старые сделки без initial_sl — фиксируем текущий как «исходный» один раз.
            if trade.initial_sl is None and trade.sl is not None and not trade.sl_be_moved:
                trade.initial_sl = float(trade.sl)
                self.repo.update_trade(trade)
            hit: tuple[str, float, int | None] | None = None
            if bars:
                # Позиция реально существует с момента филла (wall-clock entry_ts).
                # Бары, открывшиеся до него (в т.ч. бар входа), проверять по high/low
                # нельзя: их экстремумы были ДО входа → look-ahead ложные стопы.
                # Бэктест по этой же причине начинает проверку со следующего бара.
                fill_ts = int(trade.entry_ts or 0)
                entry_t = int(trade.entry_bar_time or 0)
                start_after = max(fill_ts, entry_t)
                for bar in bars:
                    bt = int(bar.get("time") or 0)
                    if start_after and bt <= start_after:
                        continue
                    # SL до переноса: на баре, где только что вооружили BE, low/high ещё
                    # могут быть «по ту сторону» нового SL — иначе мгновенный stop-out
                    # на том же баре (классическая ошибка BE intrabar).
                    sl_before = float(trade.sl) if trade.sl is not None else None
                    armed_now = self._manage_sl_protection(
                        trade, risk, bar=bar, bar_ts=bt or None
                    )
                    if armed_now:
                        self.repo.update_trade(trade)
                        self._sync_exchange_sl(trade)
                    # Выход по SL на баре вооружения — ещё по старому SL; TP — как обычно.
                    bar_hit = self._exit_on_bar(
                        trade,
                        bar,
                        sl_override=sl_before if armed_now else None,
                    )
                    if bar_hit:
                        reason, px = bar_hit
                        hit = (reason, px, bt or None)
                        break
            if hit is None and last_price and float(last_price) > 0:
                # Ticker/mark: вооружаем BE даже когда cache-бары плоские (vol=0).
                if self._manage_sl_protection(trade, risk, price=float(last_price)):
                    self.repo.update_trade(trade)
                    self._sync_exchange_sl(trade)
                reason = self._exit_reason(trade, float(last_price))
                if reason:
                    if reason == "tp" and trade.tp is not None:
                        px = float(trade.tp)
                    elif reason == "sl" and trade.sl is not None:
                        px = float(trade.sl)
                    else:
                        px = float(last_price)
                    hit = (reason, px, None)
            if hit is None:
                continue
            reason, px, exit_bar_time = hit
            taker = float(getattr(risk, "taker_fee_rate", DEFAULT_TAKER_FEE) or DEFAULT_TAKER_FEE)
            maker = float(getattr(risk, "maker_fee_rate", 0.0002) or 0.0002)
            # maker-комиссия выхода — только у TP (лимитка); SL/manual всегда market (taker).
            exit_rate = (
                maker
                if (reason == "tp" and bool(getattr(risk, "maker_exit_tp", False)))
                else taker
            )
            updated = self._close(
                trade, px, reason, exit_bar_time=exit_bar_time, fee_rate=exit_rate
            )
            closed.append(updated)
        return closed

    def _sync_exchange_sl(self, trade: BotTrade) -> None:
        """Demo/live: amend SL на бирже (синхронно, под lock executor).

        При ``10001 zero position`` символ в skip — не долбим trading-stop снова.
        Fast settle обычно идёт с executor=None (только DB); sync — из _scan_symbol.
        """
        if self.executor is None or trade.mode == "dry_run":
            return
        fn = getattr(self.executor, "set_stop_loss", None)
        if not callable(fn) or trade.sl is None:
            return
        sym = str(trade.symbol or "").upper()
        if sym in self._skip_sl_amend:
            return
        try:
            fn(sym, float(trade.sl), tp=trade.tp)
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "10001" in msg or "zero position" in msg.lower():
                self._skip_sl_amend.add(sym)
            if self._log_fn is not None:
                try:
                    self._log_fn(trade.bot_id, f"SL amend fail {sym}: {exc}", "warn")
                except Exception:  # noqa: BLE001
                    pass

    def _manage_sl_protection(
        self,
        trade: BotTrade,
        risk: BotRiskSettings,
        *,
        bar: dict[str, Any] | None = None,
        price: float | None = None,
        bar_ts: int | None = None,
    ) -> bool:
        """Перенос SL (entry/BE/two_step) + опциональный trail. True если SL изменили."""
        mode = normalize_sl_to_be_mode(getattr(risk, "sl_to_be_mode", None))
        if mode == "off":
            return False
        entry = float(trade.entry_price or 0)
        if entry <= 0:
            return False
        fee = float(getattr(risk, "taker_fee_rate", DEFAULT_TAKER_FEE) or DEFAULT_TAKER_FEE)
        buffer = float(getattr(risk, "sl_to_be_buffer_percent", 0) or 0)
        trigger = normalize_sl_to_be_trigger(getattr(risk, "sl_to_be_trigger", None))
        be = break_even_price(entry, trade.side, fee_rate=fee)
        be_buf = be_with_buffer(entry, trade.side, fee_rate=fee, buffer_percent=buffer)
        entry_buf = apply_profit_buffer(trade.side, entry, buffer)
        fav = favorable_extreme(trade.side, bar, price)
        trig = trigger_price(trade.side, bar, price, trigger)
        if fav is None or trig is None:
            return False

        changed = False
        old = float(trade.sl) if trade.sl is not None else None
        init_sl = (
            float(trade.initial_sl)
            if trade.initial_sl is not None
            else old
        )
        act_pct = float(getattr(risk, "sl_to_be_activate_pct", 0) or 0)
        act_r = float(getattr(risk, "sl_to_be_activate_r", 0) or 0)
        can_arm = crossed_level(trade.side, trig, be) and activation_ok(
            trade.side,
            entry,
            trade.tp,
            init_sl,
            fav,
            activate_pct=act_pct,
            activate_r=act_r,
        )

        step = int(trade.sl_be_step or 0)

        def _apply(new_sl: float, new_step: int, final: bool) -> bool:
            nonlocal changed, old
            if not is_tighter(trade.side, new_sl, old):
                if final:
                    trade.sl_be_moved = True
                    trade.sl_be_step = max(step, new_step)
                    changed = True
                return False
            trade.sl = float(new_sl)
            trade.sl_be_step = new_step
            trade.sl_be_moved = bool(final)
            trade.sl_be_moved_ts = int(bar_ts or time.time())
            if trade.sl_trail_extreme is None:
                trade.sl_trail_extreme = fav
            old = float(new_sl)
            changed = True
            if self._log_fn is not None:
                try:
                    self._log_fn(
                        trade.bot_id,
                        (
                            f"SL→{mode}/step{new_step} {trade.symbol} {trade.side.upper()} · "
                            f"sl→{trade.sl:.6g} · be={be:.6g}"
                        ),
                        "info",
                    )
                except Exception:  # noqa: BLE001
                    pass
            return True

        if can_arm and not trade.sl_be_moved:
            if mode == "two_step":
                if step < 1:
                    _apply(entry_buf, 1, final=False)
                # Второй шаг — когда цена уже за BE (trig) и step>=1
                if trade.sl_be_step >= 1 and crossed_level(trade.side, trig, be):
                    _apply(be_buf, 2, final=True)
            elif mode == "entry":
                _apply(entry_buf, 1, final=True)
            else:  # breakeven
                _apply(be_buf, 2, final=True)

        # Трейл после lock
        trail_on = bool(getattr(risk, "sl_trail_after_be", False))
        trail_pct = float(getattr(risk, "sl_trail_percent", 0) or 0)
        if trail_on and trade.sl_be_moved and trail_pct > 0:
            ext = trade.sl_trail_extreme
            if ext is None:
                ext = fav
            else:
                if trade.side == "long":
                    ext = max(float(ext), float(fav))
                else:
                    ext = min(float(ext), float(fav))
            trade.sl_trail_extreme = ext
            trailed = trail_stop(trade.side, float(ext), trail_pct)
            if is_tighter(trade.side, trailed, float(trade.sl) if trade.sl is not None else None):
                trade.sl = float(trailed)
                changed = True
                if self._log_fn is not None:
                    try:
                        self._log_fn(
                            trade.bot_id,
                            f"SL trail {trade.symbol} → {trade.sl:.6g} (ext={ext:.6g})",
                            "info",
                        )
                    except Exception:  # noqa: BLE001
                        pass

        return changed

    def _exit_on_bar(
        self,
        trade: BotTrade,
        bar: dict[str, Any],
        *,
        sl_override: float | None = None,
    ) -> tuple[str, float] | None:
        """SL/TP по high/low бара. Если оба в одном баре — SL (консервативно), как бэктест.

        sl_override: проверить SL по этой цене (бар вооружения BE — старый SL),
        чтобы не стопаться сразу о только что перенесённый BE внутри того же бара.
        """
        try:
            high = float(bar["high"])
            low = float(bar["low"])
        except (KeyError, TypeError, ValueError):
            return None
        sl_px = sl_override if sl_override is not None else (
            float(trade.sl) if trade.sl is not None else None
        )
        if trade.side == "long":
            sl_hit = sl_px is not None and low <= float(sl_px)
            tp_hit = trade.tp is not None and high >= float(trade.tp)
            if sl_hit:
                return "sl", float(sl_px)
            if tp_hit:
                return "tp", float(trade.tp)
        else:
            sl_hit = sl_px is not None and high >= float(sl_px)
            tp_hit = trade.tp is not None and low <= float(trade.tp)
            if sl_hit:
                return "sl", float(sl_px)
            if tp_hit:
                return "tp", float(trade.tp)
        return None

    def _exit_reason(self, trade: BotTrade, price: float) -> str | None:
        """Фолбэк: одна цена (тикер/close) vs SL/TP. Без выхода по числу баров."""
        if trade.side == "long":
            if trade.sl is not None and price <= trade.sl:
                return "sl"
            if trade.tp is not None and price >= trade.tp:
                return "tp"
        else:
            if trade.sl is not None and price >= trade.sl:
                return "sl"
            if trade.tp is not None and price <= trade.tp:
                return "tp"
        return None

    def _close(
        self,
        trade: BotTrade,
        price: float,
        reason: str,
        *,
        exit_ts: int | None = None,
        exit_bar_time: int | None = None,
        fee_rate: float | None = None,
    ) -> BotTrade:
        # Биржевой close в фоне с коротким join — иначе settle одного символа
        # с «нулевой» demo-позицией может висеть до httpx timeout (15s).
        if self.executor is not None:
            ex = self.executor
            sym = trade.symbol

            def _ex_close() -> None:
                try:
                    ex.close_position(sym)
                except Exception:  # noqa: BLE001
                    pass

            # Синхронно, но коротко: httpx.Client не thread-safe — не плодим потоки.
            try:
                _ex_close()
            except Exception:  # noqa: BLE001
                pass
        gross = self._pnl(trade.side, trade.entry_price, price, trade.qty)
        # Комиссия за круг (вход+выход) от номинала входа. Ставка входа — из сделки
        # (maker/taker, фактически применённая), ставка выхода — из fee_rate.
        exit_rate = float(DEFAULT_TAKER_FEE if fee_rate is None else fee_rate)
        entry_rate = (
            float(trade.entry_fee_rate)
            if trade.entry_fee_rate is not None
            else exit_rate
        )
        fee = (entry_rate + exit_rate) * float(trade.qty) * float(trade.entry_price)
        trade.status = "closed"
        trade.exit_price = price
        # exit_ts — wall-clock закрытия (та же ось, что entry_ts). Время бара выхода —
        # в exit_bar_time (график/оверлей); раньше bar-время писали в exit_ts,
        # из-за чего exit_ts < entry_ts у части сделок.
        trade.exit_ts = int(exit_ts) if exit_ts else int(time.time())
        trade.exit_bar_time = int(exit_bar_time) if exit_bar_time else None
        trade.exit_reason = reason
        # pnl_usdt — нетто; gross/fee — разложение для аналитики.
        trade.gross_pnl_usdt = round(gross, 4)
        trade.fee_usdt = round(fee, 4)
        trade.pnl_usdt = round(gross - fee, 4)
        self.repo.update_trade(trade)
        return trade

    @staticmethod
    def _pnl(side: str, entry: float, exit_px: float, qty: float) -> float:
        if side == "long":
            return (exit_px - entry) * qty
        return (entry - exit_px) * qty
