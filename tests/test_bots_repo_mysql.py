"""Smoke-тест MySQL BotsRepository.

Ждёт ручного CREATE DATABASE + IMPULSE_MYSQL_* в .env.
Если БД ещё нет / не настроена — тест пропускается (не красный).
"""

from __future__ import annotations

import uuid

import pytest

from impulse_platform.bots_repo import BotsRepository
from impulse_platform.domain import BotSettings, BotTrade, ImpulseSignal, TradingMode
from impulse_platform.settings import get_settings

pytestmark = pytest.mark.mysql  # маркер: требует живую MySQL-БД


def _repo_or_skip() -> BotsRepository:
    """Подключиться к MySQL или skip — пока пользователь не создал БД."""
    s = get_settings()
    if not s.mysql_configured():
        pytest.skip(
            "MySQL ещё не настроен: задайте IMPULSE_MYSQL_USER и "
            "IMPULSE_MYSQL_DATABASE после CREATE DATABASE + GRANT (см. README)."
        )
    try:
        return BotsRepository.from_settings(s)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MySQL БД недоступна (ждите создания БД): {exc}")


def test_bots_repo_roundtrip_mysql() -> None:
    repo = _repo_or_skip()
    name = f"pytest-{uuid.uuid4().hex[:8]}"
    bot = repo.create(BotSettings(name=name, trading_mode=TradingMode.DRY_RUN))
    try:
        got = repo.get(bot.id)
        assert got is not None
        assert got.settings.name == name

        sig = ImpulseSignal(
            symbol="BTCUSDT",
            strategy_id="pytest",
            kind="profile",
            color="green",
            side="long",
            entry_regime="continuation",
            close=100.0,
            signal_timestamp=1_700_000_000,
            label="t",
        )
        assert repo.append_signal(bot.id, sig) is True
        assert repo.append_signal(bot.id, sig) is False  # dedupe
        assert len(repo.list_signals(bot.id, limit=10)) >= 1

        trade = BotTrade(
            id=uuid.uuid4().hex[:12],
            bot_id=bot.id,
            symbol="BTCUSDT",
            side="long",
            mode="dry_run",
            status="open",
            qty=0.01,
            entry_price=100.0,
            entry_ts=1_700_000_000,
            entry_bar_time=1_700_000_000,
        )
        repo.insert_trade(trade)
        opens = repo.list_trades(bot.id, status="open")
        assert any(t.id == trade.id for t in opens)
    finally:
        repo.delete(bot.id)


def test_list_bots_overview_mysql() -> None:
    repo = _repo_or_skip()
    cards = repo.list_bots_overview(from_ts=0)
    assert isinstance(cards, list)
    if cards:
        assert "name" in cards[0]
        assert "pairs_count" in cards[0]
        assert "winrate" in cards[0] or cards[0]["winrate"] is None


def test_platform_settings_roundtrip_mysql() -> None:
    repo = _repo_or_skip()
    saved = repo.save_platform_settings({"history_days": 30})
    assert saved["history_days"] == 30
    got = repo.get_platform_settings()
    assert got["history_days"] == 30
    assert got["archive_maxlen"] == 30 * 1440


def test_list_trade_history_mysql() -> None:
    """История: пагинация + фильтр bot_id по всей таблице (не окно ленты)."""
    repo = _repo_or_skip()
    name = f"hist-{uuid.uuid4().hex[:8]}"
    bot = repo.create(BotSettings(name=name, trading_mode=TradingMode.DRY_RUN))
    tid = uuid.uuid4().hex[:12]
    try:
        repo.insert_trade(
            BotTrade(
                id=tid,
                bot_id=bot.id,
                symbol="ETHUSDT",
                side="long",
                mode="dry_run",
                status="closed",
                qty=1.0,
                entry_price=100.0,
                exit_price=101.0,
                pnl_usdt=1.0,
                entry_ts=1_700_000_100,
                exit_ts=1_700_000_200,
                entry_bar_time=1_700_000_100,
                exit_reason="tp",
            )
        )
        rows, total = repo.list_trade_history(bot_id=bot.id, page=1, per_page=50)
        assert total >= 1
        assert any(t.id == tid for t in rows)
        wins, wtotal = repo.list_trade_history(
            bot_id=bot.id, result="win", page=1, per_page=50
        )
        assert wtotal >= 1
        assert any(t.id == tid for t in wins)
        one, one_total = repo.list_trade_history(trade_id=tid)
        assert one_total == 1
        assert one[0].id == tid
    finally:
        repo.delete(bot.id)
