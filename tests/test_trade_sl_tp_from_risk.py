"""Сделка берёт SL/TP из risk бота, даже если RDN-сигнал принёс свои уровни."""

from __future__ import annotations

import time
from types import SimpleNamespace

from impulse_platform.domain import BotRiskSettings, TradingMode
from impulse_platform.trading.paper import PaperEngine


class _MemRepo:
    def insert_trade(self, trade):
        self.trade = trade


def test_signal_levels_do_not_replace_risk_percents():
    repo = _MemRepo()
    paper = PaperEngine(repo, None)
    # Как Structure: стоп далеко за импульсом, тейк — зеркало. В сделку не идёт.
    signal = SimpleNamespace(
        symbol="JTOUSDT",
        side="short",
        close=0.1565,
        signal_timestamp=1_700_000_000,
        strategy_id="rdn_structure",
        label="struct↓",
        sl=0.158558,
        tp=0.154442,
    )
    risk = BotRiskSettings(stake_usdt=10, leverage=1, sl_percent=0.2, tp_percent=0.6)
    entry = 0.1565
    t0 = time.perf_counter()
    trade = None
    for _ in range(300):
        trade = paper.open_from_signal("b", signal, mode=TradingMode.DRY_RUN, risk=risk)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert trade is not None
    assert abs(trade.sl - entry * 1.002) < 1e-9
    assert abs(trade.tp - entry * 0.994) < 1e-9
    assert trade.sl != signal.sl
    assert trade.tp != signal.tp
    assert elapsed_ms < 500, elapsed_ms


def test_long_uses_risk_percents():
    repo = _MemRepo()
    paper = PaperEngine(repo, None)
    signal = SimpleNamespace(
        symbol="BTCUSDT",
        side="long",
        close=100.0,
        signal_timestamp=1_700_000_000,
        strategy_id="rdn_pull",
        label="pull",
        sl=90.0,
        tp=130.0,
    )
    risk = BotRiskSettings(stake_usdt=10, leverage=1, sl_percent=0.2, tp_percent=0.6)
    trade = paper.open_from_signal("b", signal, mode=TradingMode.DRY_RUN, risk=risk)
    assert trade is not None
    assert abs(trade.sl - 99.8) < 1e-9
    assert abs(trade.tp - 100.6) < 1e-9
