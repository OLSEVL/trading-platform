"""Аналитика ботов Impulse — порт UX platform /bots/analytics.

Win/loss по знаку pnl_usdt закрытых сделок (PO-зеркало не используется).
Временные бакеты — по entry_ts (unix seconds), как FLOOR(ts/step)*step на platform.
Кривая баланса — тот же бакет: депозит + накопленный реализованный PnL.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

# Пресеты периода (часы) и интервала агрегации (секунды) — как на platform.
PERIOD_PRESETS: dict[int, str] = {
    1: "Последний час",
    3: "Последние 3 часа",
    6: "Последние 6 часов",
    24: "Последние сутки",
    72: "Последние 3 дня",
    168: "Последняя неделя",
}

INTERVAL_PRESETS: dict[int, str] = {
    60: "1 минута",
    300: "5 минут",
    900: "15 минут",
    1800: "30 минут",
    3600: "1 час",
}

MAX_CHART_BUCKETS = 600
# Таймзона подписей оси X (как config('app.timezone') на platform).
DISPLAY_TZ = ZoneInfo("Europe/Kyiv")


def clamp_hours(hours: int) -> int:
    return max(1, min(168, int(hours)))


def resolve_bucket_seconds(hours: int, interval: int | None) -> int:
    """Явный interval из пресета или авто по длине периода."""
    hours = clamp_hours(hours)
    if interval is not None and int(interval) in INTERVAL_PRESETS:
        return int(interval)
    if hours <= 1:
        return 300
    if hours <= 6:
        return 900
    return 3600


def _wr(wins: int, losses: int) -> float | None:
    total = wins + losses
    if total <= 0:
        return None
    return round(100.0 * wins / total, 2)


def _label_ts(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=DISPLAY_TZ).strftime("%d.%m %H:%M")


def _outcome(pnl: float | None) -> str | None:
    """win / loss / None (breakeven или нет PnL)."""
    if pnl is None:
        return None
    if pnl > 0:
        return "win"
    if pnl < 0:
        return "loss"
    return None


def _starting_balance(bot: dict[str, Any]) -> float:
    """Стартовый депозит бота. 0 и мусор → 100, как в paper_balance."""
    raw = bot.get("starting_balance_usdt", 100.0)
    try:
        value = float(100.0 if raw is None else raw)
    except (TypeError, ValueError):
        value = 100.0
    if value <= 0:
        return 100.0
    return value


def _trade_metrics(
    wins: int, losses: int, sum_wins: float, sum_losses: float
) -> dict[str, Any]:
    """Качество сделок, а не только winrate.

    При асимметричных TP/SL winrate > 50% не гарантирует плюс: важны средние
    размеры выигрыша/проигрыша. Profit factor = Σвыигрышей / |Σпроигрышей|;
    порог безубытка — winrate, при котором ожидание равно нулю:
    WR·avg_win = (1−WR)·|avg_loss|.
    """
    avg_win = (sum_wins / wins) if wins else None
    avg_loss = (sum_losses / losses) if losses else None  # отрицательный
    rr = None
    if avg_win is not None and avg_loss:
        rr = round(avg_win / abs(avg_loss), 2)
    profit_factor = round(sum_wins / abs(sum_losses), 2) if sum_losses else None
    breakeven_winrate = None
    if avg_win is not None and avg_loss is not None and (avg_win + abs(avg_loss)) > 0:
        breakeven_winrate = round(100.0 * abs(avg_loss) / (avg_win + abs(avg_loss)), 1)
    return {
        "avg_win": round(avg_win, 4) if avg_win is not None else None,
        "avg_loss": round(avg_loss, 4) if avg_loss is not None else None,
        "rr": rr,
        "profit_factor": profit_factor,
        "breakeven_winrate": breakeven_winrate,
    }


def _balance_curve(
    timeline: list[int],
    by_ts: dict[int, dict[str, float]],
    *,
    starting: float,
    prior_pnl: float,
) -> tuple[float, float, list[float]]:
    """Реализованный баланс на каждом бакете видимой шкалы.

    Точка = депозит + PnL до окна + PnL бакетов, которые шкала обрезала
    слева (лимит MAX_CHART_BUCKETS) + сумма pnl с начала видимого окна
    по текущий бакет включительно. Пустой бакет повторяет предыдущее
    значение, чтобы линия не рвалась. Возвращает (баланс до первой
    видимой точки, баланс последней точки, ряд).
    """
    carried = float(prior_pnl or 0.0)
    if timeline:
        first = timeline[0]
        for bk, cell in by_ts.items():
            if bk < first:
                carried += float(cell.get("pnl") or 0.0)
    open_bal = round(float(starting) + carried, 4)
    running = float(starting) + carried
    series: list[float] = []
    for bk in timeline:
        cell = by_ts.get(bk)
        if cell is not None:
            running += float(cell.get("pnl") or 0.0)
        series.append(round(running, 4))
    close_bal = series[-1] if series else open_bal
    return open_bal, close_bal, series


def _fee_for_trade(t: dict[str, Any], fee_rate: float) -> float:
    """Комиссия за круг по номиналу сделки (qty × entry_price).

    Нет qty/entry_price (старые вызовы, тесты) → 0: тогда net == gross.
    """
    try:
        notional = float(t.get("qty") or 0) * float(t.get("entry_price") or 0)
    except (TypeError, ValueError):
        return 0.0
    return 2.0 * float(fee_rate or 0.0) * notional


def _net_parts(t: dict[str, Any], fee_rate: float) -> tuple[float, float, float]:
    """Разложить сделку на (gross, fee, net).

    Новые строки несут ``fee_usdt`` (pnl_usdt уже нетто). Исторические строки
    (fee_usdt=NULL) трактуют pnl_usdt как gross и считают комиссию по номиналу.
    """
    pnl = float(t["pnl_usdt"])
    fee_stored = t.get("fee_usdt")
    if fee_stored is not None:
        fee = float(fee_stored)
        gross = (
            float(t["gross_pnl_usdt"])
            if t.get("gross_pnl_usdt") is not None
            else pnl + fee
        )
        return gross, fee, pnl
    fee = _fee_for_trade(t, fee_rate)
    return pnl, fee, pnl - fee


def build_bots_analytics(
    bots: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    *,
    hours: int = 24,
    interval: int | None = None,
    now_ts: int | None = None,
    prior_pnl: dict[str, float] | None = None,
    fee_rate_by_bot: dict[str, float] | None = None,
    default_fee_rate: float = 0.0,
) -> dict[str, Any]:
    """Сводка + серии winrate и баланса по ботам.

    bots: [{id, name, starting_balance_usdt?, fee_rate?}, ...]
    trades: закрытые [{bot_id, symbol, entry_ts, pnl_usdt, qty?, entry_price?}, ...]
            уже отфильтрованные по периоду или любые — функция отрежет по from_ts.
    prior_pnl: {bot_id: net PnL сделок с entry_ts < from_ts}. Без этого кривая
            внутри окна верная по форме, но стартует от депозита, а не от
            фактического баланса на левом краю.
    fee_rate_by_bot / default_fee_rate: taker-комиссия на сторону. Комиссия
            за круг = 2 × rate × qty × entry_price вычитается из pnl_usdt.
            Все денежные метрики (баланс, PnL, avg win/loss, PF, порог WR)
            считаются нетто; winrate — тоже по нетто-знаку. gross_* — до комиссии.
    """
    hours = clamp_hours(hours)
    bucket = resolve_bucket_seconds(hours, interval)
    now = int(now_ts if now_ts is not None else datetime.now(tz=timezone.utc).timestamp())
    from_ts = now - hours * 3600
    fee_by_id = {str(k): float(v or 0.0) for k, v in (fee_rate_by_bot or {}).items()}
    default_fee = float(default_fee_rate or 0.0)

    # Только закрытые с win/loss по нетто-PnL внутри окна.
    closed: list[dict[str, Any]] = []
    for t in trades:
        ets = int(t.get("entry_ts") or 0)
        if ets < from_ts:
            continue
        bid = str(t["bot_id"])
        gross, fee, net = _net_parts(t, fee_by_id.get(bid, default_fee))
        oc = _outcome(net)
        if oc is None:
            continue
        closed.append(
            {
                "bot_id": bid,
                "symbol": str(t.get("symbol") or ""),
                "entry_ts": ets,
                "pnl_usdt": net,
                "gross_pnl_usdt": gross,
                "fee_usdt": fee,
                "gross_outcome": _outcome(gross),
                "outcome": oc,
            }
        )

    bot_names = {str(b["id"]): str(b.get("name") or b["id"]) for b in bots}
    # Депозит на бота. Ключ может отсутствовать у старых вызовов и тестов.
    start_by_id = {str(b["id"]): _starting_balance(b) for b in bots}
    prior_by_id = {str(k): float(v or 0.0) for k, v in (prior_pnl or {}).items()}
    # Боты для графиков: все переданные + те, у кого были сделки (на случай удалённых имён).
    chart_ids: list[str] = []
    seen: set[str] = set()
    for b in bots:
        bid = str(b["id"])
        if bid not in seen:
            chart_ids.append(bid)
            seen.add(bid)
    for t in closed:
        bid = t["bot_id"]
        if bid not in seen:
            chart_ids.append(bid)
            bot_names.setdefault(bid, bid)
            seen.add(bid)
    chart_ids.sort(key=lambda i: bot_names.get(i, i).lower())

    from_bucket = (from_ts // bucket) * bucket
    end_bucket = (now // bucket) * bucket
    timeline: list[int] = []
    if from_bucket <= end_bucket:
        timeline = list(range(from_bucket, end_bucket + 1, bucket))
    if len(timeline) > MAX_CHART_BUCKETS:
        timeline = timeline[-MAX_CHART_BUCKETS:]

    # bot_id → bucket_ts → {w,l,pnl,gross_pnl,fee}. w/l/pnl — нетто.
    bucket_stats: dict[str, dict[int, dict[str, float]]] = {}
    overall_w = overall_l = 0
    overall_gross_w = overall_gross_l = 0
    overall_pnl = 0.0
    overall_gross_pnl = 0.0
    overall_fee = 0.0
    overall_sum_w = overall_sum_l = 0.0
    # Нетто w/l/pnl + суммы (sum_w>0, sum_l<0) для avg win/loss, R:R, PF.
    # gross_* и fee — для прозрачности «сколько съела комиссия».
    period_stats: dict[str, dict[str, float]] = {}

    def _empty_period() -> dict[str, float]:
        return {
            "w": 0,
            "l": 0,
            "pnl": 0.0,
            "sum_w": 0.0,
            "sum_l": 0.0,
            "gw": 0,
            "gl": 0,
            "gross_pnl": 0.0,
            "fee": 0.0,
        }

    for t in closed:
        bid = t["bot_id"]
        bk = (t["entry_ts"] // bucket) * bucket
        cell = bucket_stats.setdefault(bid, {}).setdefault(
            bk, {"w": 0, "l": 0, "pnl": 0.0, "gross_pnl": 0.0, "fee": 0.0}
        )
        ps = period_stats.setdefault(bid, _empty_period())
        net = float(t["pnl_usdt"])
        gross = float(t["gross_pnl_usdt"])
        fee = float(t["fee_usdt"])
        if t["outcome"] == "win":
            cell["w"] += 1
            overall_w += 1
            ps["w"] += 1
            ps["sum_w"] += net
            overall_sum_w += net
        else:
            cell["l"] += 1
            overall_l += 1
            ps["l"] += 1
            ps["sum_l"] += net
            overall_sum_l += net
        if t["gross_outcome"] == "win":
            ps["gw"] += 1
            overall_gross_w += 1
        elif t["gross_outcome"] == "loss":
            ps["gl"] += 1
            overall_gross_l += 1
        cell["pnl"] += net
        cell["gross_pnl"] += gross
        cell["fee"] += fee
        ps["pnl"] += net
        ps["gross_pnl"] += gross
        ps["fee"] += fee
        overall_pnl += net
        overall_gross_pnl += gross
        overall_fee += fee

    # Лучший бот в последнем бакете шкалы.
    latest = timeline[-1] if timeline else None
    best_bot: dict[str, Any] | None = None
    if latest is not None:
        min_trades = 2 if bucket <= 60 else 3 if bucket <= 300 else 5 if bucket <= 900 else 8
        best_wr = -1.0
        best_total = 0
        for bid in chart_ids:
            cell = bucket_stats.get(bid, {}).get(latest, {"w": 0, "l": 0})
            w, l = int(cell["w"]), int(cell["l"])
            total = w + l
            if total < min_trades:
                continue
            wr = 100.0 * w / total
            if wr > best_wr or (abs(wr - best_wr) < 1e-9 and total > best_total):
                best_wr = wr
                best_total = total
                best_bot = {
                    "bot_id": bid,
                    "name": bot_names.get(bid, bid),
                    "wins": w,
                    "losses": l,
                    "winrate": round(best_wr, 2),
                    "pnl_usdt": round(float(cell.get("pnl") or 0), 4),
                    "bucket_from": _label_ts(latest),
                    "bucket_to": datetime.fromtimestamp(latest + bucket, tz=DISPLAY_TZ).strftime("%H:%M"),
                    "interval_label": INTERVAL_PRESETS.get(bucket, f"{bucket} сек"),
                    "min_trades": min_trades,
                }

    chart_labels = [_label_ts(ts) for ts in timeline]
    chart_series: list[dict[str, Any]] = []
    for bid in chart_ids:
        by_ts = bucket_stats.get(bid, {})
        values: list[float | None] = []
        bucket_wins: list[int] = []
        bucket_losses: list[int] = []
        bucket_pnl: list[float] = []
        for bk in timeline:
            cell = by_ts.get(bk, {"w": 0, "l": 0, "pnl": 0.0})
            w, l = int(cell["w"]), int(cell["l"])
            total = w + l
            bucket_wins.append(w)
            bucket_losses.append(l)
            bucket_pnl.append(round(float(cell.get("pnl") or 0), 4))
            values.append(round(100.0 * w / total, 2) if total > 0 else None)
        ps = period_stats.get(bid, _empty_period())
        bw, bl = int(ps["w"]), int(ps["l"])
        gw, gl = int(ps["gw"]), int(ps["gl"])
        # Кривая баланса на той же шкале X, что и winrate (нетто, с комиссией).
        balance_open, balance_close, balance = _balance_curve(
            timeline,
            by_ts,
            starting=start_by_id.get(bid, 100.0),
            prior_pnl=prior_by_id.get(bid, 0.0),
        )
        series: dict[str, Any] = {
            "bot_id": bid,
            "name": bot_names.get(bid, bid),
            "values": values,
            "bucket_wins": bucket_wins,
            "bucket_losses": bucket_losses,
            "bucket_pnl": bucket_pnl,
            "wins": bw,
            "losses": bl,
            # winrate и деньги — нетто (после комиссии); gross_* — до неё.
            "winrate": _wr(bw, bl),
            "gross_wins": gw,
            "gross_losses": gl,
            "gross_winrate": _wr(gw, gl),
            "pnl_usdt": round(float(ps["pnl"]), 4),
            "gross_pnl_usdt": round(float(ps["gross_pnl"]), 4),
            "fee_usdt": round(float(ps["fee"]), 4),
            "balance": balance,
            "balance_open": balance_open,
            "balance_close": balance_close,
        }
        # avg win/loss, R:R, profit factor, порог безубыточного winrate (нетто).
        series.update(
            _trade_metrics(bw, bl, float(ps["sum_w"]), float(ps["sum_l"]))
        )
        chart_series.append(series)

    # Таблица: строки с ненулевыми сделками по бакету (новые сверху).
    rows: list[dict[str, Any]] = []
    for bid, by_ts in bucket_stats.items():
        for bk, cell in by_ts.items():
            w, l = int(cell["w"]), int(cell["l"])
            total = w + l
            if total <= 0:
                continue
            rows.append(
                {
                    "bucket_ts": bk,
                    "time_label": _label_ts(bk),
                    "bot_id": bid,
                    "bot_name": bot_names.get(bid, bid),
                    "trades_total": total,
                    "wins": w,
                    "losses": l,
                    "winrate": round(100.0 * w / total, 1),
                    "pnl_usdt": round(float(cell.get("pnl") or 0), 4),
                    "gross_pnl_usdt": round(float(cell.get("gross_pnl") or 0), 4),
                    "fee_usdt": round(float(cell.get("fee") or 0), 4),
                }
            )
    rows.sort(key=lambda r: (-r["bucket_ts"], r["bot_name"]))

    return {
        "hours": hours,
        "interval": bucket,
        "interval_presets": INTERVAL_PRESETS,
        "period_presets": PERIOD_PRESETS,
        "chart_labels": chart_labels,
        "chart_series": chart_series,
        "rows": rows,
        "overall_wins": overall_w,
        "overall_losses": overall_l,
        "overall_winrate": _wr(overall_w, overall_l),
        "overall_gross_wins": overall_gross_w,
        "overall_gross_losses": overall_gross_l,
        "overall_gross_winrate": _wr(overall_gross_w, overall_gross_l),
        "overall_pnl_usdt": round(overall_pnl, 4),
        "overall_gross_pnl_usdt": round(overall_gross_pnl, 4),
        "overall_fee_usdt": round(overall_fee, 4),
        # Те же метрики, но по всем ботам вместе (ключи с префиксом overall_).
        "overall_metrics": _trade_metrics(overall_w, overall_l, overall_sum_w, overall_sum_l),
        "best_bot_in_interval": best_bot,
        "from_ts": from_ts,
        "now_ts": now,
    }


def build_pairs_analytics(
    bot_id: str,
    bot_name: str,
    trades: list[dict[str, Any]],
    *,
    hours: int = 24,
    interval: int | None = None,
    now_ts: int | None = None,
    bots_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Winrate по символам одного бота (порт /bots/analytics/pairs)."""
    hours = clamp_hours(hours)
    bucket = resolve_bucket_seconds(hours, interval)
    now = int(now_ts if now_ts is not None else datetime.now(tz=timezone.utc).timestamp())
    from_ts = now - hours * 3600

    closed: list[dict[str, Any]] = []
    for t in trades:
        if str(t.get("bot_id") or bot_id) != str(bot_id):
            continue
        ets = int(t.get("entry_ts") or 0)
        if ets < from_ts:
            continue
        sym = str(t.get("symbol") or "").upper()
        if not sym:
            continue
        oc = _outcome(t.get("pnl_usdt"))
        if oc is None:
            continue
        closed.append(
            {
                "symbol": sym,
                "entry_ts": ets,
                "pnl_usdt": float(t["pnl_usdt"]),
                "outcome": oc,
            }
        )

    from_bucket = (from_ts // bucket) * bucket
    end_bucket = (now // bucket) * bucket
    timeline: list[int] = []
    if from_bucket <= end_bucket:
        timeline = list(range(from_bucket, end_bucket + 1, bucket))
    if len(timeline) > MAX_CHART_BUCKETS:
        timeline = timeline[-MAX_CHART_BUCKETS:]

    bucket_stats: dict[str, dict[int, dict[str, int]]] = {}
    period_stats: dict[str, dict[str, float]] = {}
    overall_w = overall_l = 0
    overall_pnl = 0.0

    for t in closed:
        sym = t["symbol"]
        bk = (t["entry_ts"] // bucket) * bucket
        cell = bucket_stats.setdefault(sym, {}).setdefault(bk, {"w": 0, "l": 0})
        ps = period_stats.setdefault(sym, {"w": 0, "l": 0, "pnl": 0.0})
        if t["outcome"] == "win":
            cell["w"] += 1
            ps["w"] += 1
            overall_w += 1
        else:
            cell["l"] += 1
            ps["l"] += 1
            overall_l += 1
        ps["pnl"] += t["pnl_usdt"]
        overall_pnl += t["pnl_usdt"]

    instruments = sorted(bucket_stats.keys())
    chart_labels = [_label_ts(ts) for ts in timeline]
    chart_series: list[dict[str, Any]] = []
    for sym in instruments:
        by_ts = bucket_stats[sym]
        values: list[float | None] = []
        bucket_wins: list[int] = []
        bucket_losses: list[int] = []
        for bk in timeline:
            cell = by_ts.get(bk, {"w": 0, "l": 0})
            w, l = int(cell["w"]), int(cell["l"])
            total = w + l
            bucket_wins.append(w)
            bucket_losses.append(l)
            values.append(round(100.0 * w / total, 2) if total > 0 else None)
        ps = period_stats[sym]
        pw, pl = int(ps["w"]), int(ps["l"])
        slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in sym) or "pair"
        chart_series.append(
            {
                "instrument": sym,
                "slug": slug,
                "values": values,
                "bucket_wins": bucket_wins,
                "bucket_losses": bucket_losses,
                "wins": pw,
                "losses": pl,
                "winrate": _wr(pw, pl),
                "pnl_usdt": round(float(ps["pnl"]), 4),
            }
        )

    rows: list[dict[str, Any]] = []
    for sym, by_ts in bucket_stats.items():
        for bk, cell in by_ts.items():
            w, l = int(cell["w"]), int(cell["l"])
            total = w + l
            if total <= 0:
                continue
            rows.append(
                {
                    "bucket_ts": bk,
                    "time_label": _label_ts(bk),
                    "instrument": sym,
                    "trades_total": total,
                    "wins": w,
                    "losses": l,
                    "winrate": round(100.0 * w / total, 1),
                }
            )
    rows.sort(key=lambda r: (-r["bucket_ts"], r["instrument"]))

    return {
        "bot_id": bot_id,
        "bot_name": bot_name,
        "bots": bots_list or [{"id": bot_id, "name": bot_name}],
        "hours": hours,
        "interval": bucket,
        "interval_presets": INTERVAL_PRESETS,
        "period_presets": PERIOD_PRESETS,
        "chart_labels": chart_labels,
        "chart_series": chart_series,
        "rows": rows,
        "overall_wins": overall_w,
        "overall_losses": overall_l,
        "overall_winrate": _wr(overall_w, overall_l),
        "overall_pnl_usdt": round(overall_pnl, 4),
        "from_ts": from_ts,
        "now_ts": now,
    }
