"""Регрессии settle_open: look-ahead на баре входа и ось времени exit_ts.

Баг 1: выход проверялся по high/low бара входа (и баров до филла), хотя движение
там было ДО открытия позиции → ложные стопы. Бэктест так себя не ведёт.
Баг 2: exit_ts хранил время бара и мог быть < entry_ts (wall-clock).
"""

from __future__ import annotations

from impulse_platform.domain import BotRiskSettings, TradingMode
from impulse_platform.trading.paper import PaperEngine


class _MemRepo:
    def __init__(self) -> None:
        self.trades = []

    def list_trades(self, bot_id, status=None, symbol=None, limit=200):
        rows = [t for t in self.trades if t.bot_id == bot_id]
        if status:
            rows = [t for t in rows if t.status == status]
        if symbol:
            rows = [t for t in rows if t.symbol == symbol.upper()]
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


def _open_long(repo: _MemRepo, *, entry=100.0, sl_pct=1.0, tp_pct=2.0):
    paper = PaperEngine(repo, None)
    risk = BotRiskSettings(stake_usdt=10, leverage=1, sl_percent=sl_pct, tp_percent=tp_pct)
    t = paper._open_trade(
        bot_id="b",
        symbol="BTCUSDT",
        side="long",
        entry=entry,
        mode=TradingMode.DRY_RUN,
        risk=risk,
        entry_bar_time=1000,
        strategy_id="s",
        signal_label="l",
    )
    assert t is not None
    return paper, risk, t


def _bar(ts: int, low: float, high: float, close: float, open_: float = 100.0):
    return {"time": ts, "open": open_, "high": high, "low": low, "close": close}


def test_entry_bar_does_not_stop_out_lookahead() -> None:
    """Бар входа пробивает SL, но позиции тогда ещё не было — не закрываем."""
    repo = _MemRepo()
    paper, risk, t = _open_long(repo)
    # Сигнал на баре 1000, фактический филл — позже (wall-clock 1600).
    t.entry_bar_time = 1000
    t.entry_ts = 1600
    repo.update_trade(t)

    bars = [
        # Бар входа: low=98 < SL(99). Старое поведение закрывало сделку ЗДЕСЬ.
        _bar(1000, low=98.0, high=100.2, close=99.0),
        # Бары между сигналом и филлом — тоже до открытия позиции.
        _bar(1060, low=97.0, high=99.5, close=97.5, open_=99.0),
        # Первый бар ПОСЛЕ филла — только он и должен сработать.
        _bar(1660, low=96.5, high=98.0, close=96.8, open_=97.5),
    ]
    closed = paper.settle_open("b", "BTCUSDT", 0.0, 0, risk=risk, bar_seconds=60, bars=bars)

    assert len(closed) == 1
    c = closed[0]
    assert c.exit_reason == "sl"
    # Закрыт на баре после филла, а не на баре входа.
    assert c.exit_bar_time == 1660
    # exit_ts — wall-clock (та же ось, что entry_ts), не время бара.
    assert c.exit_ts is not None and c.exit_ts >= c.entry_ts


def test_entry_bar_alone_leaves_trade_open() -> None:
    """Если adverse-движение только на баре входа — сделка остаётся открытой."""
    repo = _MemRepo()
    paper, risk, t = _open_long(repo)
    t.entry_bar_time = 1000
    t.entry_ts = 1000
    repo.update_trade(t)

    bars = [_bar(1000, low=98.0, high=100.2, close=99.0)]
    closed = paper.settle_open("b", "BTCUSDT", 0.0, 0, risk=risk, bar_seconds=60, bars=bars)

    assert closed == []
    assert repo.list_trades("b", status="open")


def test_exit_on_bar_after_fill_sets_bar_time_and_wallclock() -> None:
    """Выход на баре после филла: exit_bar_time = время бара, exit_ts = wall-clock."""
    repo = _MemRepo()
    paper, risk, t = _open_long(repo)
    t.entry_bar_time = 1000
    t.entry_ts = 1000
    repo.update_trade(t)

    bars = [
        _bar(1000, low=99.5, high=100.2, close=100.0),
        _bar(1060, low=96.0, high=100.0, close=96.5),
    ]
    closed = paper.settle_open("b", "BTCUSDT", 0.0, 0, risk=risk, bar_seconds=60, bars=bars)

    assert len(closed) == 1
    c = closed[0]
    assert c.exit_bar_time == 1060
    assert c.exit_ts is not None and c.exit_ts >= 1000


def test_tp_on_bar_after_fill() -> None:
    """TP тоже не ловится на баре входа, только после филла."""
    repo = _MemRepo()
    paper, risk, t = _open_long(repo, sl_pct=1.0, tp_pct=2.0)  # tp=102
    t.entry_bar_time = 1000
    t.entry_ts = 1000
    repo.update_trade(t)

    bars = [
        _bar(1000, low=99.0, high=103.0, close=102.5),  # high>=TP, но бар входа → skip
        _bar(1060, low=101.0, high=103.0, close=102.8),  # первый после филла → TP
    ]
    closed = paper.settle_open("b", "BTCUSDT", 0.0, 0, risk=risk, bar_seconds=60, bars=bars)

    assert len(closed) == 1
    assert closed[0].exit_reason == "tp"
    assert closed[0].exit_bar_time == 1060


def test_legacy_zero_entry_ts_falls_back_to_entry_bar_time() -> None:
    """Сделки без entry_ts не должны проверять бар входа (фолбэк на entry_bar_time)."""
    repo = _MemRepo()
    paper, risk, t = _open_long(repo)
    t.entry_bar_time = 1000
    t.entry_ts = 0
    repo.update_trade(t)

    bars = [_bar(1000, low=98.0, high=100.2, close=99.0)]
    closed = paper.settle_open("b", "BTCUSDT", 0.0, 0, risk=risk, bar_seconds=60, bars=bars)
    assert closed == []


def test_row_to_trade_maps_exit_bar_time() -> None:
    """bots_repo._row_to_trade подхватывает exit_bar_time (и не падает на legacy NULL)."""
    from impulse_platform.bots_repo import BotsRepository

    base = {
        "id": "t1",
        "bot_id": "b",
        "symbol": "BTCUSDT",
        "side": "long",
        "mode": "dry_run",
        "status": "closed",
        "qty": 1.0,
        "entry_price": 100.0,
        "exit_price": 101.0,
        "sl": 99.0,
        "tp": 102.0,
        "pnl_usdt": 1.0,
        "gross_pnl_usdt": 1.1,
        "fee_usdt": 0.1,
        "entry_fee_rate": 0.0002,
        "entry_ts": 1000,
        "exit_ts": 2000,
        "exit_bar_time": 1980,
        "entry_bar_time": 1000,
        "exit_reason": "tp",
        "strategy_id": "s",
        "signal_label": "l",
        "exchange_order_id": None,
        "sl_be_moved": 0,
        "sl_be_step": 0,
        "sl_be_moved_ts": None,
        "initial_sl": 99.0,
        "sl_trail_extreme": None,
    }
    tr = BotsRepository._row_to_trade(base)
    assert tr.exit_bar_time == 1980
    assert tr.exit_ts == 2000

    legacy = {**base, "exit_bar_time": None}
    tr2 = BotsRepository._row_to_trade(legacy)
    assert tr2.exit_bar_time is None
