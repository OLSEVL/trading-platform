"""Unit-тесты агрегации аналитики ботов (без MySQL)."""

from __future__ import annotations

from impulse_platform.analytics import (
    build_bots_analytics,
    build_pairs_analytics,
    resolve_bucket_seconds,
)


def test_resolve_bucket_auto():
    assert resolve_bucket_seconds(1, None) == 300
    assert resolve_bucket_seconds(24, None) == 3600
    assert resolve_bucket_seconds(24, 900) == 900


def test_bots_analytics_winrate_and_best():
    now = 1_700_000_000
    bucket = 3600
    # Последний бакет шкалы
    latest = (now // bucket) * bucket
    bots = [{"id": "a", "name": "Alpha"}, {"id": "b", "name": "Beta"}]
    trades = []
    # Alpha: 8 wins в последнем бакете
    for i in range(8):
        trades.append(
            {
                "bot_id": "a",
                "symbol": "BTCUSDT",
                "entry_ts": latest + 10 + i,
                "pnl_usdt": 1.0,
            }
        )
    # Beta: 3 wins / 5 losses
    for i in range(3):
        trades.append(
            {
                "bot_id": "b",
                "symbol": "ETHUSDT",
                "entry_ts": latest + 20 + i,
                "pnl_usdt": 0.5,
            }
        )
    for i in range(5):
        trades.append(
            {
                "bot_id": "b",
                "symbol": "ETHUSDT",
                "entry_ts": latest + 40 + i,
                "pnl_usdt": -0.5,
            }
        )
    # Breakeven игнорируется
    trades.append(
        {"bot_id": "a", "symbol": "BTCUSDT", "entry_ts": latest + 50, "pnl_usdt": 0.0}
    )

    out = build_bots_analytics(
        bots, trades, hours=24, interval=3600, now_ts=now
    )
    assert out["overall_wins"] == 11
    assert out["overall_losses"] == 5
    assert out["overall_winrate"] == round(100.0 * 11 / 16, 2)
    alpha = next(s for s in out["chart_series"] if s["bot_id"] == "a")
    assert alpha["wins"] == 8
    assert alpha["losses"] == 0
    assert alpha["winrate"] == 100.0
    best = out["best_bot_in_interval"]
    assert best is not None
    assert best["bot_id"] == "a"
    assert best["winrate"] == 100.0
    # Без prior и без своего депозита кривая стартует со 100 и копится по бакетам.
    assert alpha["balance_open"] == 100.0
    assert alpha["balance_close"] == 108.0
    assert alpha["balance"][-1] == 108.0


def test_bots_analytics_balance_prior_and_truncated_window():
    """PnL до окна и сделки левее видимых 600 бакетов входят в левый край."""
    now = 1_700_000_000
    hours = 168
    from_ts = now - hours * 3600
    bots = [{"id": "a", "name": "Alpha", "starting_balance_usdt": 50}]
    trades = [
        # Далеко слева: шкала 1m за неделю обрежется до последних 600 минут.
        {"bot_id": "a", "symbol": "BTCUSDT", "entry_ts": from_ts + 120, "pnl_usdt": 5.0},
        {"bot_id": "a", "symbol": "BTCUSDT", "entry_ts": now - 30, "pnl_usdt": -1.0},
        # Ноль не двигает баланс и не попадает в winrate.
        {"bot_id": "a", "symbol": "BTCUSDT", "entry_ts": now - 20, "pnl_usdt": 0.0},
    ]
    out = build_bots_analytics(
        bots,
        trades,
        hours=hours,
        interval=60,
        now_ts=now,
        prior_pnl={"a": -3.0},
    )
    alpha = next(s for s in out["chart_series"] if s["bot_id"] == "a")
    assert len(alpha["balance"]) == len(out["chart_labels"])
    assert len(alpha["balance"]) <= 600
    # 50 депозит − 3 до окна + 5 обрезанный бакет. Минус 1 — на последней точке.
    assert alpha["balance_open"] == 52.0
    assert alpha["balance_close"] == 51.0
    # Пустые минуты держат предыдущий уровень, линия без дыр.
    assert all(v is not None for v in alpha["balance"])
    assert any(
        alpha["balance"][i] == alpha["balance"][i + 1]
        for i in range(len(alpha["balance"]) - 1)
    )


def test_bots_analytics_trade_metrics():
    """avg win/loss, R:R, profit factor и порог безубытка.

    Кейс из вопроса «winrate 60%, а баланс падает»: 3 микро-выигрыша по +0.1
    против 2 полных проигрышей по -0.5. WR 60% > 50%, но PF 0.3 (Σвыигрышей
    0.3 / Σпроигрышей 1.0) и порог безубытка 83.3% — стратегия убыточна.
    """
    now = 1_700_000_000
    bucket = 3600
    latest = (now // bucket) * bucket
    bots = [{"id": "a", "name": "Alpha"}]
    trades = [
        {"bot_id": "a", "symbol": "BTCUSDT", "entry_ts": latest + 10 + i, "pnl_usdt": 0.1}
        for i in range(3)
    ] + [
        {"bot_id": "a", "symbol": "BTCUSDT", "entry_ts": latest + 20 + i, "pnl_usdt": -0.5}
        for i in range(2)
    ]

    out = build_bots_analytics(bots, trades, hours=24, interval=3600, now_ts=now)
    s = out["chart_series"][0]
    assert s["winrate"] == 60.0
    assert s["avg_win"] == 0.1
    assert s["avg_loss"] == -0.5
    assert s["rr"] == 0.2
    assert s["profit_factor"] == 0.3
    assert s["breakeven_winrate"] == 83.3
    assert s["pnl_usdt"] == -0.7
    # Те же метрики по всем ботам вместе.
    m = out["overall_metrics"]
    assert m["avg_win"] == 0.1 and m["avg_loss"] == -0.5
    assert m["profit_factor"] == 0.3 and m["breakeven_winrate"] == 83.3


def test_bots_analytics_fees_net():
    """Комиссия (taker×2) переводит gross-выигрыши в нетто-убытки.

    notional = qty×entry = 100, fee на сделку = 2×0.00055×100 = 0.11.
    Три gross-«победы» по +0.1 дают нетто −0.01 → это уже loss; две потери
    по −0.5 → нетто −0.61. Winrate честно падает с 60% до 0%.
    """
    now = 1_700_000_000
    bucket = 3600
    latest = (now // bucket) * bucket
    bots = [
        {
            "id": "a",
            "name": "Alpha",
            "starting_balance_usdt": 100,
            "fee_rate": 0.00055,
        }
    ]
    trades = [
        {
            "bot_id": "a",
            "symbol": "BTCUSDT",
            "entry_ts": latest + 10 + i,
            "pnl_usdt": 0.1,
            "qty": 10,
            "entry_price": 10,
        }
        for i in range(3)
    ] + [
        {
            "bot_id": "a",
            "symbol": "BTCUSDT",
            "entry_ts": latest + 20 + i,
            "pnl_usdt": -0.5,
            "qty": 10,
            "entry_price": 10,
        }
        for i in range(2)
    ]

    out = build_bots_analytics(
        bots,
        trades,
        hours=24,
        interval=3600,
        now_ts=now,
        fee_rate_by_bot={"a": 0.00055},
    )
    s = out["chart_series"][0]
    assert s["fee_usdt"] == 0.55
    assert s["gross_pnl_usdt"] == -0.7
    assert s["pnl_usdt"] == -1.25
    # Нетто: все 5 сделок убыточны; gross-классификация даёт 3/2 и 60%.
    assert s["wins"] == 0 and s["losses"] == 5
    assert s["winrate"] == 0.0
    assert s["gross_wins"] == 3 and s["gross_losses"] == 2
    assert s["gross_winrate"] == 60.0
    assert s["avg_loss"] == -0.25
    assert s["avg_win"] is None
    assert s["profit_factor"] == 0.0
    # Баланс — тоже нетто.
    assert s["balance_open"] == 100.0
    assert s["balance_close"] == 98.75
    # Сводка по всем ботам.
    assert out["overall_fee_usdt"] == 0.55
    assert out["overall_pnl_usdt"] == -1.25
    assert out["overall_winrate"] == 0.0
    assert out["overall_gross_winrate"] == 60.0


def test_pairs_analytics_per_symbol():
    now = 1_700_000_000
    trades = [
        {"bot_id": "x", "symbol": "BTCUSDT", "entry_ts": now - 100, "pnl_usdt": 2.0},
        {"bot_id": "x", "symbol": "BTCUSDT", "entry_ts": now - 90, "pnl_usdt": -1.0},
        {"bot_id": "x", "symbol": "SOLUSDT", "entry_ts": now - 80, "pnl_usdt": 1.0},
        {"bot_id": "other", "symbol": "ETHUSDT", "entry_ts": now - 70, "pnl_usdt": 9.0},
    ]
    out = build_pairs_analytics(
        "x", "Bot X", trades, hours=1, interval=300, now_ts=now
    )
    assert out["overall_wins"] == 2
    assert out["overall_losses"] == 1
    instruments = {s["instrument"] for s in out["chart_series"]}
    assert instruments == {"BTCUSDT", "SOLUSDT"}
    btc = next(s for s in out["chart_series"] if s["instrument"] == "BTCUSDT")
    assert btc["wins"] == 1 and btc["losses"] == 1
    assert btc["winrate"] == 50.0
