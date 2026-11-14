"""Paper / dry-run lifecycle: open on signal, settle by SL/TP/max_hold_bars.

Также риск-гейты: max_open_trades, daily_loss_usdt, occupancy.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from impulse_platform.domain import BotRiskSettings, BotTrade, ImpulseSignal, TradingMode
from impulse_platform.impulse import config as cfg
from impulse_platform.risk.sizing import stake_to_qty


class PaperEngine:
    """Открытие/закрытие сделок через repo + optional ExecutionPort."""

    def __init__(self, repo, executor=None) -> None:
        self.repo = repo
        self.executor = executor  # DryRunExecutor | BybitExecutor | None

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
        if len(open_trades) >= max(1, int(risk.max_open_trades)):
            return False, "max_open_trades"
        daily = self.repo.daily_realized_pnl(bot_id)
        if daily <= -abs(float(risk.daily_loss_usdt)):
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
        signal: ImpulseSignal,
        *,
        mode: TradingMode,
        risk: BotRiskSettings,
        bar_seconds: int = 60,
    ) -> BotTrade | None:
        """Открыть paper/demo/live по сигналу. None если риск запретил."""
        impulse_cfg = {}  # occupancy уже проверен снаружи; тут только sizing
        entry = float(signal.close)
        qty = stake_to_qty(risk.stake_usdt, entry, risk.leverage)
        if qty <= 0 or entry <= 0:
            return None
        sl_pct = abs(float(risk.sl_percent)) / 100.0
        tp_pct = abs(float(risk.tp_percent)) / 100.0
        if signal.side == "long":
            sl = entry * (1.0 - sl_pct) if sl_pct > 0 else None
            tp = entry * (1.0 + tp_pct) if tp_pct > 0 else None
        else:
            sl = entry * (1.0 + sl_pct) if sl_pct > 0 else None
            tp = entry * (1.0 - tp_pct) if tp_pct > 0 else None

        exchange_order_id = None
        if self.executor is not None and mode != TradingMode.DRY_RUN:
            try:
                order = self.executor.place_market(
                    signal.symbol,
                    signal.side,
                    qty,
                    sl=sl,
                    tp=tp,
                )
                exchange_order_id = str(order.get("id") or "") or None
                if order.get("avg_price"):
                    entry = float(order["avg_price"])
            except Exception:  # noqa: BLE001
                # Не открываем локальную позицию без ордера на бирже
                return None
        elif self.executor is not None and mode == TradingMode.DRY_RUN:
            order = self.executor.place_market(
                signal.symbol, signal.side, qty, sl=sl, tp=tp
            )
            exchange_order_id = str(order.get("id") or "") or None

        trade = BotTrade(
            id=str(uuid.uuid4())[:12],
            bot_id=bot_id,
            symbol=signal.symbol,
            side=signal.side,
            mode=mode.value,
            status="open",
            qty=qty,
            entry_price=entry,
            sl=sl,
            tp=tp,
            entry_ts=int(time.time()),
            entry_bar_time=int(signal.signal_timestamp),
            strategy_id=signal.strategy_id,
            signal_label=signal.label,
            exchange_order_id=exchange_order_id,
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
    ) -> list[BotTrade]:
        """Проверить SL/TP/max_hold для открытых по символу. Возвращает закрытые."""
        closed: list[BotTrade] = []
        for trade in self.repo.list_trades(bot_id, status="open", symbol=symbol):
            reason = self._exit_reason(trade, last_price, last_bar_time, risk, bar_seconds)
            if not reason:
                continue
            updated = self._close(trade, last_price, reason)
            closed.append(updated)
        return closed

    def _exit_reason(
        self,
        trade: BotTrade,
        price: float,
        bar_time: int,
        risk: BotRiskSettings,
        bar_seconds: int,
    ) -> str | None:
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
        hold_bars = max(1, int(risk.max_hold_bars))
        # Сколько баров прошло с entry_bar_time
        if bar_seconds > 0 and trade.entry_bar_time > 0:
            elapsed = max(0, int(bar_time) - int(trade.entry_bar_time))
            bars = elapsed // bar_seconds
            if bars >= hold_bars:
                return "max_hold"
        return None

    def _close(self, trade: BotTrade, price: float, reason: str) -> BotTrade:
        if self.executor is not None and trade.mode != "dry_run":
            try:
                self.executor.close_position(trade.symbol)
            except Exception:  # noqa: BLE001
                pass
        elif self.executor is not None and trade.mode == "dry_run":
            try:
                self.executor.close_position(trade.symbol)
            except Exception:  # noqa: BLE001
                pass
        pnl = self._pnl(trade.side, trade.entry_price, price, trade.qty)
        trade.status = "closed"
        trade.exit_price = price
        trade.exit_ts = int(time.time())
        trade.exit_reason = reason
        trade.pnl_usdt = round(pnl, 4)
        self.repo.update_trade(trade)
        return trade

    @staticmethod
    def _pnl(side: str, entry: float, exit_px: float, qty: float) -> float:
        if side == "long":
            return (exit_px - entry) * qty
        return (entry - exit_px) * qty
