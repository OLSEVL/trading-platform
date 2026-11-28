"""Ручная покупка/продажа через PaperEngine + DryRunExecutor."""

from __future__ import annotations

from impulse_platform.domain import BotRiskSettings, TradingMode
from impulse_platform.execution.dry_run import DryRunExecutor
from impulse_platform.trading.paper import PaperEngine


class _MemRepo:
    def __init__(self) -> None:
        self.trades = []

    def list_trades(self, bot_id, status=None, symbol=None, limit=200):
        rows = [t for t in self.trades if t.bot_id == bot_id]
        if status:
            rows = [t for t in rows if t.status == status]
        return rows

    def daily_realized_pnl(self, bot_id):
        return 0.0

    def insert_trade(self, trade):
        self.trades.append(trade)

    def update_trade(self, trade):
        for i, t in enumerate(self.trades):
            if t.id == trade.id:
                self.trades[i] = trade
                return


def test_manual_buy_and_close() -> None:
    repo = _MemRepo()
    paper = PaperEngine(repo, DryRunExecutor())
    risk = BotRiskSettings(stake_usdt=10, leverage=2, sl_percent=1, tp_percent=2, max_open_trades=3)

    trade, err = paper.open_manual(
        "bot1",
        symbol="BTCUSDT",
        side="long",
        entry=100.0,
        mode=TradingMode.DRY_RUN,
        risk=risk,
    )
    assert err == ""
    assert trade is not None
    assert trade.side == "long"
    assert trade.signal_label == "manual"
    assert trade.status == "open"
    assert trade.qty > 0

    closed = paper.close_manual(trade, 110.0)
    assert closed.status == "closed"
    assert closed.exit_reason == "manual"
    assert closed.pnl_usdt is not None and closed.pnl_usdt > 0


def test_manual_sell_respects_max_open() -> None:
    repo = _MemRepo()
    paper = PaperEngine(repo, DryRunExecutor())
    risk = BotRiskSettings(stake_usdt=10, leverage=1, max_open_trades=1)

    t1, e1 = paper.open_manual(
        "bot1",
        symbol="ETHUSDT",
        side="short",
        entry=50.0,
        mode=TradingMode.DRY_RUN,
        risk=risk,
    )
    assert e1 == "" and t1 is not None

    t2, e2 = paper.open_manual(
        "bot1",
        symbol="ETHUSDT",
        side="short",
        entry=50.0,
        mode=TradingMode.DRY_RUN,
        risk=risk,
    )
    assert t2 is None
    assert e2 == "max_open_trades"


class _LossRepo(_MemRepo):
    """Репозиторий с уже зафиксированным дневным убытком."""

    def __init__(self, daily_pnl: float = -500.0) -> None:
        super().__init__()
        self.daily_pnl = daily_pnl

    def daily_realized_pnl(self, bot_id):
        return self.daily_pnl


def test_can_open_daily_loss_zero_means_no_limit() -> None:
    """0 = без лимита: дневной убыток не блокирует вход."""
    repo = _LossRepo(daily_pnl=-500.0)
    paper = PaperEngine(repo, DryRunExecutor())
    risk = BotRiskSettings(stake_usdt=10, leverage=1, daily_loss_usdt=0)

    ok, reason = paper.can_open("bot1", "BTCUSDT", {}, risk)
    assert ok is True
    assert reason == ""


def test_can_open_daily_loss_positive_blocks() -> None:
    """Положительный лимит по-прежнему работает как kill-switch."""
    repo = _LossRepo(daily_pnl=-500.0)
    paper = PaperEngine(repo, DryRunExecutor())
    risk = BotRiskSettings(stake_usdt=10, leverage=1, daily_loss_usdt=100)

    ok, reason = paper.can_open("bot1", "BTCUSDT", {}, risk)
    assert ok is False
    assert reason == "daily_loss"


def test_manual_open_daily_loss_zero_means_no_limit() -> None:
    """open_manual тоже трактует 0 как «без лимита»."""
    repo = _LossRepo(daily_pnl=-500.0)
    paper = PaperEngine(repo, DryRunExecutor())
    risk = BotRiskSettings(stake_usdt=10, leverage=1, daily_loss_usdt=0)

    trade, err = paper.open_manual(
        "bot1",
        symbol="BTCUSDT",
        side="long",
        entry=100.0,
        mode=TradingMode.DRY_RUN,
        risk=risk,
    )
    assert err == ""
    assert trade is not None


def test_maker_entry_records_maker_fee_rate() -> None:
    """maker_entry=True: вход идёт лимиткой, ставка входа = maker, fee учитывается."""
    repo = _MemRepo()
    paper = PaperEngine(repo, DryRunExecutor())
    risk = BotRiskSettings(
        stake_usdt=10,
        leverage=1,
        maker_entry=True,
        maker_fee_rate=0.0002,
        taker_fee_rate=0.00055,
    )
    trade, err = paper.open_manual(
        "bot1", symbol="BTCUSDT", side="long", entry=100.0,
        mode=TradingMode.DRY_RUN, risk=risk,
    )
    assert err == "" and trade is not None
    assert trade.entry_fee_rate == 0.0002

    closed = paper.close_manual(trade, 101.0)
    # entry maker (0.0002) + exit по умолчанию taker (0.00055) от номинала входа.
    expected_fee = (0.0002 + 0.00055) * float(closed.qty) * float(closed.entry_price)
    assert closed.fee_usdt is not None
    assert abs(float(closed.fee_usdt) - expected_fee) < 1e-3
    assert closed.pnl_usdt is not None
    assert abs(float(closed.pnl_usdt) - (float(closed.gross_pnl_usdt) - float(closed.fee_usdt))) < 1e-4


class _RejectingExecutor(DryRunExecutor):
    """Фейковый demo-executor: биржа отклоняет ордер (как Bybit 10001). Сеть не используется."""

    def lot_size(self, symbol):
        return {"qty_step": 0.1, "min_qty": 0.1, "min_notional": 5.0}

    def place_market(self, *a, **k):
        raise RuntimeError("Bybit error 10001: Qty invalid")


def test_rejected_order_is_logged_not_swallowed() -> None:
    repo = _MemRepo()
    logs: list[tuple[str, str, str]] = []
    paper = PaperEngine(repo, _RejectingExecutor(), log=lambda b, m, lv="info": logs.append((b, m, lv)))
    risk = BotRiskSettings(stake_usdt=7, leverage=3, max_open_trades=3)

    trade, err = paper.open_manual(
        "bot1", symbol="XRPUSDT", side="long", entry=0.9571, mode=TradingMode.DEMO, risk=risk
    )
    # Поведение прежнее: None, сделка в репозиторий не пишется…
    assert trade is None and repo.trades == []
    # …но причина теперь в логе бота (level=error) и в last_error.
    assert len(logs) == 1
    bot_id, msg, level = logs[0]
    assert bot_id == "bot1" and level == "error"
    assert "XRPUSDT" in msg and "10001" in msg and "Qty invalid" in msg
    assert "10001" in paper.last_error
