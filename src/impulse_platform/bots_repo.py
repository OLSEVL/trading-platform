"""Хранилище ботов / сигналов / сделок в MySQL.

Таблицы: bots, signals, trades.
Ключи Bybit лежат в bots.settings_json → credentials.
Подключение — только через параметры из AppSettings (без хардкода пароля).
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any, Mapping

import pymysql
from pymysql.cursors import DictCursor
from pymysql.err import IntegrityError

from impulse_platform.domain import (
    BotRecord,
    BotSettings,
    BotSignal,
    BotTrade,
    ImpulseSignal,
    parse_bot_signal,
)
from impulse_platform.prefs import HISTORY_DAYS_DEFAULT, normalize_platform_settings


class BotsRepository:
    """CRUD ботов + персист сигналов/сделок. Потокобезопасно через RLock."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        database: str,
    ) -> None:
        # Параметры коннекта сохраняем как есть — каждый запрос открывает короткое соединение
        self._cfg: dict[str, Any] = {
            "host": host,
            "port": int(port),
            "user": user,
            "password": password or "",
            "database": database,
            "charset": "utf8mb4",
            "autocommit": False,
            "cursorclass": DictCursor,
        }
        self._lock = threading.RLock()
        self._init_db()

    @classmethod
    def from_settings(cls, settings: Any) -> BotsRepository:
        """Собрать репозиторий из AppSettings (IMPULSE_MYSQL_*).

        Не создаёт MySQL-пользователя и не CREATE DATABASE — только коннект
        к уже выданной БД и CREATE TABLE IF NOT EXISTS.
        """
        user = (getattr(settings, "mysql_user", None) or "").strip()
        database = (getattr(settings, "mysql_database", None) or "").strip()
        if not user or not database:
            raise RuntimeError(
                "MySQL не настроен: задайте IMPULSE_MYSQL_USER и "
                "IMPULSE_MYSQL_DATABASE в .env (БД и права — вручную, см. README)."
            )
        return cls(
            host=settings.mysql_host,
            port=settings.mysql_port,
            user=user,
            password=settings.mysql_password or "",
            database=database,
        )

    def _connect(self) -> pymysql.Connection:
        """Новое соединение к MySQL (DictCursor → row['col'])."""
        return pymysql.connect(**self._cfg)

    def _init_db(self) -> None:
        """CREATE TABLE IF NOT EXISTS — идемпотентный bootstrap схемы."""
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    # bots: settings_json хранит весь BotSettings включая credentials
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS bots (
                            id VARCHAR(32) PRIMARY KEY,
                            settings_json MEDIUMTEXT NOT NULL,
                            status VARCHAR(32) NOT NULL DEFAULT 'stopped',
                            selected_symbol VARCHAR(64) NULL,
                            last_error TEXT NULL,
                            scanned_json MEDIUMTEXT NOT NULL,
                            signals_json MEDIUMTEXT NOT NULL
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                        """
                    )
                    # Персистентные сигналы (дедуп UNIQUE bot_id+dedupe_key)
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS signals (
                            id VARCHAR(32) PRIMARY KEY,
                            bot_id VARCHAR(32) NOT NULL,
                            dedupe_key VARCHAR(255) NOT NULL,
                            created_at DOUBLE NOT NULL,
                            payload_json MEDIUMTEXT NOT NULL,
                            UNIQUE KEY uq_signals_bot_dedupe (bot_id, dedupe_key),
                            KEY idx_signals_bot (bot_id, created_at)
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                        """
                    )
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS trades (
                            id VARCHAR(32) PRIMARY KEY,
                            bot_id VARCHAR(32) NOT NULL,
                            symbol VARCHAR(64) NOT NULL,
                            side VARCHAR(16) NOT NULL,
                            mode VARCHAR(16) NOT NULL,
                            status VARCHAR(16) NOT NULL,
                            qty DOUBLE NOT NULL,
                            entry_price DOUBLE NOT NULL,
                            exit_price DOUBLE NULL,
                            sl DOUBLE NULL,
                            tp DOUBLE NULL,
                            pnl_usdt DOUBLE NULL,
                            entry_ts BIGINT NOT NULL,
                            exit_ts BIGINT NULL,
                            exit_bar_time BIGINT NULL,
                            entry_bar_time BIGINT NOT NULL,
                            exit_reason VARCHAR(64) NULL,
                            strategy_id VARCHAR(128) NULL,
                            signal_label VARCHAR(255) NULL,
                            exchange_order_id VARCHAR(128) NULL,
                            KEY idx_trades_bot_status (bot_id, status)
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                        """
                    )
                    # Индексы для ленты/аналитики (идемпотентно — игнор duplicate key name).
                    for ddl in (
                        "CREATE INDEX idx_trades_entry_ts ON trades (entry_ts)",
                        "CREATE INDEX idx_trades_status_entry ON trades (status, entry_ts)",
                        # История /bots/trades: фильтр bot_id + ORDER BY entry_ts DESC.
                        "CREATE INDEX idx_trades_bot_entry ON trades (bot_id, entry_ts)",
                    ):
                        try:
                            cur.execute(ddl)
                        except Exception:  # noqa: BLE001
                            pass
                    # Колонки защиты SL (BE / two_step / trail) — идемпотентно.
                    for ddl in (
                        "ALTER TABLE trades ADD COLUMN sl_be_moved TINYINT NOT NULL DEFAULT 0",
                        "ALTER TABLE trades ADD COLUMN sl_be_step TINYINT NOT NULL DEFAULT 0",
                        "ALTER TABLE trades ADD COLUMN sl_be_moved_ts BIGINT NULL",
                        "ALTER TABLE trades ADD COLUMN initial_sl DOUBLE NULL",
                        "ALTER TABLE trades ADD COLUMN sl_trail_extreme DOUBLE NULL",
                        # Комиссия и gross — pnl_usdt хранит нетто (см. domain.BotTrade).
                        "ALTER TABLE trades ADD COLUMN fee_usdt DOUBLE NULL",
                        "ALTER TABLE trades ADD COLUMN gross_pnl_usdt DOUBLE NULL",
                        # Ставка комиссии на сторону входа (maker/taker), фактически применённая.
                        "ALTER TABLE trades ADD COLUMN entry_fee_rate DOUBLE NULL",
                        # Время бара выхода (exit_ts теперь wall-clock, как entry_ts).
                        "ALTER TABLE trades ADD COLUMN exit_bar_time BIGINT NULL",
                    ):
                        try:
                            cur.execute(ddl)
                        except Exception:  # noqa: BLE001 — колонка уже есть
                            pass
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS backtest_runs (
                            id VARCHAR(32) PRIMARY KEY,
                            bot_id VARCHAR(32) NOT NULL,
                            status VARCHAR(32) NOT NULL,
                            progress_pct DOUBLE NOT NULL DEFAULT 0,
                            from_ts BIGINT NOT NULL,
                            to_ts BIGINT NOT NULL,
                            params_json MEDIUMTEXT NOT NULL,
                            summary_json MEDIUMTEXT NULL,
                            error_text TEXT NULL,
                            created_at BIGINT NOT NULL,
                            updated_at BIGINT NOT NULL,
                            KEY idx_bt_runs_bot (bot_id, created_at)
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                        """
                    )
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS backtest_trades (
                            id VARCHAR(32) PRIMARY KEY,
                            run_id VARCHAR(32) NOT NULL,
                            bot_id VARCHAR(32) NOT NULL,
                            symbol VARCHAR(64) NOT NULL,
                            side VARCHAR(16) NOT NULL,
                            entry_price DOUBLE NOT NULL,
                            exit_price DOUBLE NULL,
                            qty DOUBLE NOT NULL,
                            sl DOUBLE NULL,
                            tp DOUBLE NULL,
                            pnl_usdt DOUBLE NULL,
                            entry_ts BIGINT NOT NULL,
                            exit_ts BIGINT NULL,
                            entry_bar_time BIGINT NOT NULL,
                            exit_reason VARCHAR(64) NULL,
                            strategy_id VARCHAR(128) NULL,
                            signal_label VARCHAR(255) NULL,
                            KEY idx_bt_trades_run (run_id, entry_ts)
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                        """
                    )
                    # Одна строка id=1 — общие настройки платформы (глубина истории и т.д.).
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS platform_settings (
                            id TINYINT PRIMARY KEY,
                            settings_json MEDIUMTEXT NOT NULL,
                            updated_at BIGINT NOT NULL
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                        """
                    )
                    # История OpenRouter-запросов LLM-аналитика (как bot_llm_logs на старой platform).
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS bot_llm_logs (
                            id VARCHAR(32) PRIMARY KEY,
                            bot_id VARCHAR(32) NOT NULL,
                            instrument VARCHAR(64) NULL,
                            provider VARCHAR(32) NOT NULL DEFAULT 'openrouter',
                            model VARCHAR(128) NULL,
                            status VARCHAR(16) NOT NULL DEFAULT 'ok',
                            latency_ms INT NULL,
                            request_json MEDIUMTEXT NULL,
                            response_text MEDIUMTEXT NULL,
                            usage_json TEXT NULL,
                            error_message TEXT NULL,
                            chart_levels_json MEDIUMTEXT NULL,
                            side VARCHAR(16) NULL,
                            confidence DOUBLE NULL,
                            created_at DOUBLE NOT NULL,
                            KEY idx_llm_logs_bot_created (bot_id, created_at),
                            KEY idx_llm_logs_bot_status (bot_id, status, created_at),
                            KEY idx_llm_logs_created (created_at)
                        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                        """
                    )
                conn.commit()
            finally:
                conn.close()

    def create(self, settings: BotSettings | None = None) -> BotRecord:
        bot_id = str(uuid.uuid4())[:8]
        record = BotRecord(id=bot_id, settings=settings or BotSettings())
        self.save(record)
        return record

    def save(self, record: BotRecord) -> None:
        """Upsert бота (INSERT … ON DUPLICATE KEY UPDATE)."""
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO bots (
                            id, settings_json, status, selected_symbol, last_error,
                            scanned_json, signals_json
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE
                            settings_json=VALUES(settings_json),
                            status=VALUES(status),
                            selected_symbol=VALUES(selected_symbol),
                            last_error=VALUES(last_error),
                            scanned_json=VALUES(scanned_json),
                            signals_json=VALUES(signals_json)
                        """,
                        (
                            record.id,
                            record.settings.model_dump_json(),
                            record.status,
                            record.selected_symbol,
                            record.last_error,
                            json.dumps(record.scanned_symbols),
                            json.dumps([s.model_dump() for s in record.recent_signals[-100:]]),
                        ),
                    )
                conn.commit()
            finally:
                conn.close()

    def save_runtime(self, record: BotRecord) -> None:
        """Обновить status/universe/signals БЕЗ settings_json.

        Скан и universe-refresh держат BotRecord в памяти; полный save() иначе
        может затереть свежие настройки, сохранённые из UI/API параллельно.
        """
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE bots SET
                            status=%s,
                            selected_symbol=%s,
                            last_error=%s,
                            scanned_json=%s,
                            signals_json=%s
                        WHERE id=%s
                        """,
                        (
                            record.status,
                            record.selected_symbol,
                            record.last_error,
                            json.dumps(record.scanned_symbols),
                            json.dumps([s.model_dump() for s in record.recent_signals[-100:]]),
                            record.id,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()

    def get(self, bot_id: str) -> BotRecord | None:
        # Read-only без RLock — скан держит lock на save() большого scanned_json.
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bots WHERE id = %s", (bot_id,))
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return self._row_to_record(row)

    def list_bots(self) -> list[BotRecord]:
        """Список без scanned_json/signals_json — они раздувают /api/bots до сотен КБ."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, settings_json, status, selected_symbol, last_error FROM bots ORDER BY id"
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        return [self._row_to_record(r) for r in rows]

    def list_bots_overview(self, *, from_ts: int) -> list[dict[str, Any]]:
        """Карточки /bots: имя/статус/число пар + WR 24ч, без тяжёлой аналитики и без lock."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                try:
                    cur.execute(
                        """
                        SELECT id, settings_json, status,
                               COALESCE(JSON_LENGTH(scanned_json), 0) AS pairs_count
                        FROM bots ORDER BY id
                        """
                    )
                except Exception:  # noqa: BLE001 — TEXT без JSON-типа
                    cur.execute(
                        "SELECT id, settings_json, status, 0 AS pairs_count FROM bots ORDER BY id"
                    )
                bots = cur.fetchall() or []
                cur.execute(
                    """
                    SELECT bot_id,
                           SUM(pnl_usdt > 0) AS wins,
                           SUM(pnl_usdt < 0) AS losses
                    FROM trades
                    WHERE status = 'closed' AND pnl_usdt IS NOT NULL AND entry_ts >= %s
                    GROUP BY bot_id
                    """,
                    (int(from_ts),),
                )
                wr_rows = cur.fetchall() or []
                # Сколько сделок сейчас в работе (status=open) — для карточек /bots
                cur.execute(
                    """
                    SELECT bot_id, COUNT(*) AS open_count
                    FROM trades
                    WHERE status = 'open'
                    GROUP BY bot_id
                    """
                )
                open_rows = cur.fetchall() or []
                # Реализованный PnL за всё время — для эмулируемого баланса на /bots
                # (без live MTM открытых: иначе N× last_price на каждый обзор).
                cur.execute(
                    """
                    SELECT bot_id, COALESCE(SUM(pnl_usdt), 0) AS realized_pnl
                    FROM trades
                    WHERE status = 'closed' AND pnl_usdt IS NOT NULL
                    GROUP BY bot_id
                    """
                )
                pnl_rows = cur.fetchall() or []
        finally:
            conn.close()
        wr_map = {r["bot_id"]: r for r in wr_rows}
        open_map = {r["bot_id"]: int(r.get("open_count") or 0) for r in open_rows}
        realized_map = {
            r["bot_id"]: float(r.get("realized_pnl") or 0.0) for r in pnl_rows
        }
        out: list[dict[str, Any]] = []
        for row in bots:
            settings = BotSettings.model_validate_json(row["settings_json"])
            w = wr_map.get(row["id"]) or {}
            wins = int(w.get("wins") or 0)
            losses = int(w.get("losses") or 0)
            tot = wins + losses
            start = float(getattr(settings.risk, "starting_balance_usdt", 100.0) or 100.0)
            if start <= 0:
                start = 100.0
            realized = float(realized_map.get(row["id"], 0.0))
            equity = start + realized
            equity_pct = ((equity - start) / start) * 100.0 if start > 0 else 0.0
            out.append(
                {
                    "id": row["id"],
                    "name": settings.name,
                    "status": row["status"],
                    "trading_mode": settings.trading_mode.value
                    if hasattr(settings.trading_mode, "value")
                    else str(settings.trading_mode),
                    "strategy": getattr(settings, "strategy", None) or "impulse",
                    "pairs_count": int(row.get("pairs_count") or 0),
                    # Реальный COUNT(*) open — не «последние N сделок»
                    "open_count": open_map.get(row["id"], 0),
                    # Лимит риска для подписи «2/2 в работе» на /bots (0 = без лимита)
                    "max_open_trades": int(
                        getattr(settings.risk, "max_open_trades", 0) or 0
                    ),
                    "wins": wins,
                    "losses": losses,
                    "winrate": round(100.0 * wins / tot, 1) if tot else None,
                    # Эмулируемый баланс (старт + Σ closed PnL; без MTM открытых)
                    "starting_balance_usdt": round(start, 4),
                    "realized_pnl_usdt": round(realized, 4),
                    "equity_usdt": round(equity, 4),
                    "equity_pct": round(equity_pct, 2),
                }
            )
        return out

    def delete(self, bot_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM bots WHERE id = %s", (bot_id,))
                    deleted = cur.rowcount > 0
                    cur.execute("DELETE FROM signals WHERE bot_id = %s", (bot_id,))
                    cur.execute("DELETE FROM trades WHERE bot_id = %s", (bot_id,))
                conn.commit()
                return deleted
            finally:
                conn.close()

    def append_signal(self, bot_id: str, signal: BotSignal | ImpulseSignal) -> bool:
        """
        Дедуп по (symbol, strategy_id, signal_timestamp, side, is_prev).
        Пишет в кольцо recent_signals И в таблицу signals.
        Принимает ImpulseSignal и расширенные Rdn*-сигналы (BotSignal).
        """
        bot = self.get(bot_id)
        if bot is None:
            return False
        is_prev = bool(getattr(signal, "is_prev", False))
        dedupe = (
            f"{signal.symbol}|{signal.strategy_id}|{int(signal.signal_timestamp)}|"
            f"{signal.side}|{'p' if is_prev else 'l'}"
        )
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    try:
                        cur.execute(
                            """
                            INSERT INTO signals (id, bot_id, dedupe_key, created_at, payload_json)
                            VALUES (%s, %s, %s, %s, %s)
                            """,
                            (
                                str(uuid.uuid4())[:12],
                                bot_id,
                                dedupe,
                                time.time(),
                                signal.model_dump_json(),
                            ),
                        )
                    except IntegrityError:
                        # Уже есть такой dedupe_key у бота — не дублируем
                        return False
                conn.commit()
            finally:
                conn.close()

        bot.recent_signals = (bot.recent_signals + [signal])[-100:]
        # Только runtime: полный save() затирал бы settings_json (risk из UI/API).
        self.save_runtime(bot)
        return True

    def list_signals(self, bot_id: str, *, limit: int = 200) -> list[BotSignal]:
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT payload_json FROM signals
                        WHERE bot_id = %s
                        ORDER BY created_at DESC
                        LIMIT %s
                        """,
                        (bot_id, max(1, min(2000, limit))),
                    )
                    rows = cur.fetchall()
            finally:
                conn.close()
        out: list[BotSignal] = []
        for r in rows:
            try:
                out.append(parse_bot_signal(r["payload_json"]))
            except Exception:  # noqa: BLE001
                continue
        return out

    # --- trades ---

    def insert_trade(self, trade: BotTrade) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO trades (
                            id, bot_id, symbol, side, mode, status, qty, entry_price, exit_price,
                            sl, tp, pnl_usdt, gross_pnl_usdt, fee_usdt, entry_fee_rate,
                            entry_ts, exit_ts, exit_bar_time, entry_bar_time, exit_reason,
                            strategy_id, signal_label, exchange_order_id,
                            sl_be_moved, sl_be_step, sl_be_moved_ts, initial_sl, sl_trail_extreme
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        """,
                        (
                            trade.id,
                            trade.bot_id,
                            trade.symbol,
                            trade.side,
                            trade.mode,
                            trade.status,
                            trade.qty,
                            trade.entry_price,
                            trade.exit_price,
                            trade.sl,
                            trade.tp,
                            trade.pnl_usdt,
                            trade.gross_pnl_usdt,
                            trade.fee_usdt,
                            trade.entry_fee_rate,
                            trade.entry_ts,
                            trade.exit_ts,
                            trade.exit_bar_time,
                            trade.entry_bar_time,
                            trade.exit_reason,
                            trade.strategy_id,
                            trade.signal_label,
                            trade.exchange_order_id,
                            1 if trade.sl_be_moved else 0,
                            int(trade.sl_be_step or 0),
                            trade.sl_be_moved_ts,
                            trade.initial_sl,
                            trade.sl_trail_extreme,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()

    def update_trade(self, trade: BotTrade) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE trades SET
                            status=%s, exit_price=%s, pnl_usdt=%s, gross_pnl_usdt=%s, fee_usdt=%s,
                            entry_fee_rate=%s, exit_ts=%s, exit_bar_time=%s, exit_reason=%s,
                            exchange_order_id=%s, sl=%s, sl_be_moved=%s, sl_be_step=%s,
                            sl_be_moved_ts=%s, initial_sl=%s, sl_trail_extreme=%s
                        WHERE id=%s
                        """,
                        (
                            trade.status,
                            trade.exit_price,
                            trade.pnl_usdt,
                            trade.gross_pnl_usdt,
                            trade.fee_usdt,
                            trade.entry_fee_rate,
                            trade.exit_ts,
                            trade.exit_bar_time,
                            trade.exit_reason,
                            trade.exchange_order_id,
                            trade.sl,
                            1 if trade.sl_be_moved else 0,
                            int(trade.sl_be_step or 0),
                            trade.sl_be_moved_ts,
                            trade.initial_sl,
                            trade.sl_trail_extreme,
                            trade.id,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()

    def get_trade(self, trade_id: str) -> BotTrade | None:
        """Одна сделка по id (для ручного закрытия)."""
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM trades WHERE id = %s LIMIT 1", (trade_id,))
                    row = cur.fetchone()
            finally:
                conn.close()
        return self._row_to_trade(row) if row else None

    def list_trades(
        self,
        bot_id: str,
        *,
        status: str | None = None,
        symbol: str | None = None,
        limit: int = 200,
    ) -> list[BotTrade]:
        q = "SELECT * FROM trades WHERE bot_id = %s"
        args: list[Any] = [bot_id]
        if status:
            q += " AND status = %s"
            args.append(status)
        if symbol:
            q += " AND symbol = %s"
            args.append(symbol.upper())
        q += " ORDER BY entry_ts DESC LIMIT %s"
        args.append(max(1, min(2000, limit)))
        # Read-only без RLock: скан 3 ботов × 8 workers × 830 пар иначе
        # сериализуется в ~7 мин круг (было ~7с на тёплом cache). Каждое
        # чтение — своё короткое соединение, как overview/analytics.
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(q, args)
                rows = cur.fetchall()
        finally:
            conn.close()
        return [self._row_to_trade(r) for r in rows]

    def count_open_trades(self, bot_id: str) -> int:
        """Сколько сделок status=open у бота (без LIMIT — для счётчиков UI/риска)."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS c FROM trades "
                    "WHERE bot_id = %s AND status = 'open'",
                    (bot_id,),
                )
                row = cur.fetchone() or {}
        finally:
            conn.close()
        return int(row.get("c") or 0)

    def daily_realized_pnl(self, bot_id: str) -> float:
        """Сумма pnl_usdt закрытых сделок за текущие UTC-сутки."""
        day_start = int(time.time()) // 86400 * 86400
        # Read-only без RLock — can_open из scan-workers не должен сериализоваться.
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COALESCE(SUM(pnl_usdt), 0) AS s FROM trades
                    WHERE bot_id = %s AND status = 'closed' AND exit_ts >= %s
                    """,
                    (bot_id, day_start),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        return float(row["s"] if row else 0)

    def total_realized_pnl(self, bot_id: str) -> float:
        """Сумма pnl_usdt всех закрытых сделок бота (для эмуляции баланса)."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COALESCE(SUM(pnl_usdt), 0) AS s FROM trades
                    WHERE bot_id = %s AND status = 'closed' AND pnl_usdt IS NOT NULL
                    """,
                    (bot_id,),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        return float(row["s"] if row else 0)

    def list_closed_trades_for_analytics(
        self,
        *,
        from_ts: int,
        bot_id: str | None = None,
        limit: int = 50000,
    ) -> list[dict[str, Any]]:
        """Закрытые сделки с PnL для аналитики (лёгкий dict, без полной модели).

        from_ts — unix entry_ts нижней границы окна. bot_id=None → все боты.
        """
        q = (
            "SELECT bot_id, symbol, entry_ts, pnl_usdt, gross_pnl_usdt, fee_usdt, "
            "qty, entry_price FROM trades "
            "WHERE status = 'closed' AND pnl_usdt IS NOT NULL AND entry_ts >= %s"
        )
        args: list[Any] = [int(from_ts)]
        if bot_id:
            q += " AND bot_id = %s"
            args.append(bot_id)
        q += " ORDER BY entry_ts ASC LIMIT %s"
        args.append(max(1, min(200000, int(limit))))
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(q, args)
                rows = cur.fetchall()
        finally:
            conn.close()
        return [
            {
                "bot_id": r["bot_id"],
                "symbol": r["symbol"],
                "entry_ts": int(r["entry_ts"] or 0),
                "pnl_usdt": float(r["pnl_usdt"]),
                # fee_usdt задан у новых строк (pnl_usdt=нетто); NULL у исторических (gross).
                "gross_pnl_usdt": (
                    float(r["gross_pnl_usdt"])
                    if r.get("gross_pnl_usdt") is not None
                    else None
                ),
                "fee_usdt": float(r["fee_usdt"]) if r.get("fee_usdt") is not None else None,
                # Нужны для комиссии: notional = qty × entry_price.
                "qty": float(r.get("qty") or 0.0),
                "entry_price": float(r.get("entry_price") or 0.0),
            }
            for r in rows
        ]

    def sum_closed_pnl_before(
        self, before_ts: int, fee_rate_by_bot: dict[str, float] | None = None
    ) -> dict[str, float]:
        """Нетто-PnL закрытых сделок с entry_ts < before_ts, по bot_id.

        Это левый край кривой баланса на /bots/analytics: стартовый депозит
        плюс всё, что уже реализовано до окна. Одним GROUP BY, без выгрузки
        строк истории (окно и так тянет list_closed_trades_for_analytics).
        entry_ts, а не exit_ts — та же ось, что у бакетов winrate.

        Комиссия за круг = 2 × fee_rate × Σ(qty×entry_price); ставка берётся
        из fee_rate_by_bot[bot_id], иначе 0 (тогда возвращается gross-PnL).
        """
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT bot_id, COALESCE(SUM(pnl_usdt), 0) AS s,
                           COALESCE(SUM(COALESCE(qty, 0) * COALESCE(entry_price, 0)), 0) AS notional
                    FROM trades
                    WHERE status = 'closed' AND pnl_usdt IS NOT NULL AND entry_ts < %s
                    GROUP BY bot_id
                    """,
                    (int(before_ts),),
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        fees = {str(k): float(v or 0.0) for k, v in (fee_rate_by_bot or {}).items()}
        return {
            str(r["bot_id"]): float(r["s"] or 0.0)
            - 2.0 * fees.get(str(r["bot_id"]), 0.0) * float(r["notional"] or 0.0)
            for r in rows
        }

    def list_live_trades(
        self,
        *,
        from_ts: int,
        limit: int = 200,
    ) -> list[BotTrade]:
        """Лента сделок: open + закрытые с entry_ts ≥ from_ts (все боты).

        Сортировка: сначала по entry_ts DESC (как platform latest created_at).
        """
        # Два запроса по индексам вместо OR full-scan: окно + все open.
        # Без self._lock: read-only + своё соединение — иначе continuous-scan
        # держит RLock и poll ленты (1с) ждёт секунды.
        lim = max(1, min(500, int(limit)))
        from_ts_i = int(from_ts)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM trades WHERE entry_ts >= %s "
                    "ORDER BY entry_ts DESC LIMIT %s",
                    (from_ts_i, lim),
                )
                recent = cur.fetchall()
                cur.execute(
                    "SELECT * FROM trades WHERE status = 'open' AND entry_ts < %s "
                    "ORDER BY entry_ts DESC LIMIT %s",
                    (from_ts_i, lim),
                )
                opens = cur.fetchall()
        finally:
            conn.close()
        by_id: dict[str, Any] = {}
        for r in list(opens) + list(recent):
            by_id[str(r["id"])] = r
        rows = sorted(
            by_id.values(),
            key=lambda r: int(r.get("entry_ts") or 0),
            reverse=True,
        )[:lim]
        return [self._row_to_trade(r) for r in rows]

    def list_trade_history(
        self,
        *,
        bot_id: str | None = None,
        result: str | None = None,
        trade_id: str | None = None,
        page: int = 1,
        per_page: int = 50,
    ) -> tuple[list[BotTrade], int]:
        """История сделок (порт platform /bots/trades): вся БД, пагинация.

        Фильтры на SQL (не клиент):
        - bot_id — один бот;
        - result — pending|win|loss|draw по status/pnl_usdt (как live-trades);
        - trade_id — точечный переход с графика (?trade_id=).

        Возвращает (строки страницы, total). Без RLock — read-only.
        """
        page_i = max(1, int(page))
        per_i = max(1, min(200, int(per_page)))
        offset = (page_i - 1) * per_i

        where: list[str] = ["1=1"]
        args: list[Any] = []

        # Точечный id — как platform whereKey: одна строка, фильтры бота/result не нужны.
        tid = (trade_id or "").strip()
        if tid:
            where = ["id = %s"]
            args = [tid]
        else:
            if bot_id:
                where.append("bot_id = %s")
                args.append(str(bot_id))
            r = (result or "").strip().lower()
            if r == "pending":
                # Open или closed без PnL — ещё нет итога.
                where.append("(status = 'open' OR (status = 'closed' AND pnl_usdt IS NULL))")
            elif r == "win":
                where.append("status = 'closed' AND pnl_usdt > 0")
            elif r == "loss":
                where.append("status = 'closed' AND pnl_usdt < 0")
            elif r == "draw":
                where.append("status = 'closed' AND pnl_usdt = 0")

        where_sql = " AND ".join(where)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) AS c FROM trades WHERE {where_sql}", args)
                total = int((cur.fetchone() or {}).get("c") or 0)
                cur.execute(
                    f"SELECT * FROM trades WHERE {where_sql} "
                    f"ORDER BY entry_ts DESC LIMIT %s OFFSET %s",
                    [*args, per_i, offset],
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        return [self._row_to_trade(r) for r in rows], total

    def bot_name_map(self) -> dict[str, str]:
        """id → name без глобального RLock (для ленты/аналитики UI)."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT id, settings_json FROM bots")
                rows = cur.fetchall()
        finally:
            conn.close()
        out: dict[str, str] = {}
        for r in rows:
            try:
                settings = BotSettings.model_validate_json(r["settings_json"] or "{}")
                out[str(r["id"])] = settings.name
            except Exception:  # noqa: BLE001
                out[str(r["id"])] = str(r["id"])
        return out

    def create_backtest_run(
        self,
        bot_id: str,
        *,
        from_ts: int,
        to_ts: int,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        now = int(time.time())
        run_id = str(uuid.uuid4())[:12]
        row = {
            "id": run_id,
            "bot_id": bot_id,
            "status": "queued",
            "progress_pct": 0.0,
            "from_ts": int(from_ts),
            "to_ts": int(to_ts),
            "params_json": json.dumps(params),
            "summary_json": None,
            "error_text": None,
            "created_at": now,
            "updated_at": now,
        }
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO backtest_runs
                    (id, bot_id, status, progress_pct, from_ts, to_ts, params_json,
                     summary_json, error_text, created_at, updated_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        row["id"],
                        row["bot_id"],
                        row["status"],
                        row["progress_pct"],
                        row["from_ts"],
                        row["to_ts"],
                        row["params_json"],
                        None,
                        None,
                        now,
                        now,
                    ),
                )
            conn.commit()
        finally:
            conn.close()
        return self.get_backtest_run(run_id) or row

    def get_backtest_run(self, run_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM backtest_runs WHERE id = %s LIMIT 1", (run_id,))
                row = cur.fetchone()
        finally:
            conn.close()
        return self._row_to_bt_run(row) if row else None

    def list_backtest_runs(self, bot_id: str, limit: int = 30) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM backtest_runs WHERE bot_id = %s "
                    "ORDER BY created_at DESC LIMIT %s",
                    (bot_id, max(1, min(100, int(limit)))),
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        return [self._row_to_bt_run(r) for r in rows]

    def update_backtest_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields = {**fields, "updated_at": int(time.time())}
        if "params" in fields and "params_json" not in fields:
            fields["params_json"] = json.dumps(fields.pop("params"))
        if "summary" in fields and "summary_json" not in fields:
            fields["summary_json"] = json.dumps(fields.pop("summary"))
        cols = []
        args: list[Any] = []
        for k, v in fields.items():
            cols.append(f"{k}=%s")
            args.append(v)
        args.append(run_id)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"UPDATE backtest_runs SET {', '.join(cols)} WHERE id=%s",
                    args,
                )
            conn.commit()
        finally:
            conn.close()

    def insert_backtest_trades(self, run_id: str, bot_id: str, trades: list[dict[str, Any]]) -> None:
        if not trades:
            return
        sql = """
            INSERT INTO backtest_trades
            (id, run_id, bot_id, symbol, side, entry_price, exit_price, qty,
             sl, tp, pnl_usdt, entry_ts, exit_ts, entry_bar_time, exit_reason,
             strategy_id, signal_label)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """
        rows = [
            (
                str(uuid.uuid4())[:12],
                run_id,
                bot_id,
                t.get("symbol"),
                t.get("side"),
                t.get("entry_price"),
                t.get("exit_price"),
                t.get("qty") or 0,
                t.get("sl"),
                t.get("tp"),
                t.get("pnl_usdt"),
                int(t.get("entry_ts") or 0),
                t.get("exit_ts"),
                int(t.get("entry_bar_time") or 0),
                t.get("exit_reason"),
                t.get("strategy_id") or "",
                t.get("signal_label") or "",
            )
            for t in trades
        ]
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.executemany(sql, rows)
            conn.commit()
        finally:
            conn.close()

    def list_backtest_trades(self, run_id: str, limit: int = 500) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM backtest_trades WHERE run_id = %s "
                    "ORDER BY entry_ts DESC LIMIT %s",
                    (run_id, max(1, min(2000, int(limit)))),
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        return [dict(r) for r in rows]

    def delete_backtest_run(self, run_id: str) -> None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM backtest_trades WHERE run_id = %s", (run_id,))
                cur.execute("DELETE FROM backtest_runs WHERE id = %s", (run_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _row_to_bt_run(row: Mapping[str, Any]) -> dict[str, Any]:
        params = {}
        summary = None
        try:
            params = json.loads(row["params_json"] or "{}")
        except Exception:  # noqa: BLE001
            params = {}
        try:
            if row.get("summary_json"):
                summary = json.loads(row["summary_json"])
        except Exception:  # noqa: BLE001
            summary = None
        return {
            "id": row["id"],
            "bot_id": row["bot_id"],
            "status": row["status"],
            "progress_pct": float(row["progress_pct"] or 0),
            "from_ts": int(row["from_ts"]),
            "to_ts": int(row["to_ts"]),
            "params": params,
            "summary": summary,
            "error_text": row.get("error_text"),
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        }

    @staticmethod
    def _row_to_trade(row: Mapping[str, Any]) -> BotTrade:
        return BotTrade(
            id=row["id"],
            bot_id=row["bot_id"],
            symbol=row["symbol"],
            side=row["side"],
            mode=row["mode"],
            status=row["status"],
            qty=row["qty"],
            entry_price=row["entry_price"],
            exit_price=row["exit_price"],
            sl=row["sl"],
            tp=row["tp"],
            pnl_usdt=row["pnl_usdt"],
            gross_pnl_usdt=(
                float(row["gross_pnl_usdt"]) if row.get("gross_pnl_usdt") is not None else None
            ),
            fee_usdt=float(row["fee_usdt"]) if row.get("fee_usdt") is not None else None,
            entry_fee_rate=(
                float(row["entry_fee_rate"]) if row.get("entry_fee_rate") is not None else None
            ),
            entry_ts=row["entry_ts"],
            exit_ts=row["exit_ts"],
            exit_bar_time=(
                int(row["exit_bar_time"]) if row.get("exit_bar_time") is not None else None
            ),
            entry_bar_time=row["entry_bar_time"],
            exit_reason=row["exit_reason"],
            strategy_id=row["strategy_id"] or "",
            signal_label=row["signal_label"] or "",
            exchange_order_id=row["exchange_order_id"],
            sl_be_moved=bool(row.get("sl_be_moved") or 0),
            sl_be_step=int(row.get("sl_be_step") or 0),
            sl_be_moved_ts=int(row["sl_be_moved_ts"]) if row.get("sl_be_moved_ts") else None,
            initial_sl=float(row["initial_sl"]) if row.get("initial_sl") is not None else None,
            sl_trail_extreme=(
                float(row["sl_trail_extreme"]) if row.get("sl_trail_extreme") is not None else None
            ),
        )

    @staticmethod
    def _row_to_record(row: Mapping[str, Any]) -> BotRecord:
        settings = BotSettings.model_validate_json(row["settings_json"])
        signals_raw = json.loads(row.get("signals_json") or "[]")
        scanned = json.loads(row.get("scanned_json") or "[]")
        return BotRecord(
            id=row["id"],
            settings=settings,
            status=row["status"],
            selected_symbol=row["selected_symbol"],
            last_error=row["last_error"],
            scanned_symbols=list(scanned),
            recent_signals=[parse_bot_signal(s) for s in signals_raw if isinstance(s, dict)],
        )

    def insert_llm_log(
        self,
        *,
        bot_id: str,
        instrument: str | None = None,
        provider: str = "openrouter",
        model: str | None = None,
        status: str = "ok",
        latency_ms: int | None = None,
        request_json: dict[str, Any] | None = None,
        response_text: str | None = None,
        usage_json: dict[str, Any] | None = None,
        error_message: str | None = None,
        chart_levels_json: dict[str, Any] | None = None,
        side: str | None = None,
        confidence: float | None = None,
    ) -> str:
        """Записать строку bot_llm_logs. Возвращает id."""
        log_id = str(uuid.uuid4())[:12]
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO bot_llm_logs (
                            id, bot_id, instrument, provider, model, status,
                            latency_ms, request_json, response_text, usage_json,
                            error_message, chart_levels_json, side, confidence, created_at
                        ) VALUES (
                            %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
                        )
                        """,
                        (
                            log_id,
                            bot_id,
                            (instrument or "")[:64] or None,
                            (provider or "openrouter")[:32],
                            (model or "")[:128] or None,
                            (status or "ok")[:16],
                            int(latency_ms) if latency_ms is not None else None,
                            json.dumps(request_json, ensure_ascii=False)
                            if request_json is not None
                            else None,
                            response_text,
                            json.dumps(usage_json, ensure_ascii=False)
                            if usage_json is not None
                            else None,
                            error_message,
                            json.dumps(chart_levels_json, ensure_ascii=False)
                            if chart_levels_json is not None
                            else None,
                            (side or "")[:16] or None,
                            float(confidence) if confidence is not None else None,
                            now,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        return log_id

    def list_llm_logs(
        self,
        bot_id: str,
        *,
        limit: int = 50,
        instrument: str | None = None,
        status: str | None = None,
        compact: bool = True,
    ) -> list[dict[str, Any]]:
        """История LLM-запросов бота (новые сверху).

        compact=True — для списка на UI: messages ужимаются в request_display,
        чтобы 50 логов с полным OHLC не раздували JSON.
        """
        limit = max(1, min(200, int(limit or 50)))
        status_f = (status or "").strip().lower()
        if status_f not in ("ok", "error"):
            status_f = ""
        inst = (instrument or "").strip().upper() or None
        clauses = ["bot_id=%s"]
        args: list[Any] = [bot_id]
        if inst:
            clauses.append("instrument=%s")
            args.append(inst)
        if status_f:
            clauses.append("status=%s")
            args.append(status_f)
        where = " AND ".join(clauses)
        args.append(limit)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT * FROM bot_llm_logs
                    WHERE {where}
                    ORDER BY created_at DESC LIMIT %s
                    """,
                    tuple(args),
                )
                rows = cur.fetchall() or []
            return [self._row_to_llm_log(r, compact=compact) for r in rows]
        finally:
            conn.close()

    def get_llm_log(self, bot_id: str, log_id: str) -> dict[str, Any] | None:
        """Один лог целиком (полный request/messages для details)."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT * FROM bot_llm_logs
                    WHERE bot_id=%s AND id=%s
                    LIMIT 1
                    """,
                    (bot_id, log_id),
                )
                row = cur.fetchone()
            return self._row_to_llm_log(row, compact=False) if row else None
        finally:
            conn.close()

    def llm_log_instruments(self, bot_id: str) -> list[str]:
        """Уникальные инструменты в логах бота (для фильтра)."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT DISTINCT instrument FROM bot_llm_logs
                    WHERE bot_id=%s AND instrument IS NOT NULL AND instrument <> ''
                    ORDER BY instrument
                    """,
                    (bot_id,),
                )
                rows = cur.fetchall() or []
            return [str(r["instrument"]) for r in rows if r.get("instrument")]
        finally:
            conn.close()

    def llm_log_stats(self, bot_id: str) -> dict[str, Any]:
        """Сводка как на старой platform: ok / error / avg latency (быстрый SQL).

        Стоимость токенов — в billing каждой строки; Σ по странице считает UI,
        чтобы не сканировать сотни usage_json на каждый refresh.
        """
        page = self.list_llm_logs_page(bot_id, limit=1)
        return page["stats"]

    def list_llm_logs_page(
        self,
        bot_id: str,
        *,
        limit: int = 50,
        instrument: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Один коннект: строки + stats + instruments (быстрее 3× round-trip)."""
        limit = max(1, min(200, int(limit or 50)))
        status_f = (status or "").strip().lower()
        if status_f not in ("ok", "error"):
            status_f = ""
        inst = (instrument or "").strip().upper() or None
        clauses = ["bot_id=%s"]
        args: list[Any] = [bot_id]
        if inst:
            clauses.append("instrument=%s")
            args.append(inst)
        if status_f:
            clauses.append("status=%s")
            args.append(status_f)
        where = " AND ".join(clauses)

        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT * FROM bot_llm_logs
                    WHERE {where}
                    ORDER BY created_at DESC LIMIT %s
                    """,
                    tuple(args + [limit]),
                )
                rows = cur.fetchall() or []
                cur.execute(
                    """
                    SELECT
                      SUM(CASE WHEN status='ok' THEN 1 ELSE 0 END) AS ok_n,
                      SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) AS err_n,
                      AVG(latency_ms) AS avg_lat,
                      COUNT(*) AS total_n
                    FROM bot_llm_logs
                    WHERE bot_id=%s
                    """,
                    (bot_id,),
                )
                agg = cur.fetchone() or {}
                cur.execute(
                    """
                    SELECT DISTINCT instrument FROM bot_llm_logs
                    WHERE bot_id=%s AND instrument IS NOT NULL AND instrument <> ''
                    ORDER BY instrument
                    """,
                    (bot_id,),
                )
                inst_rows = cur.fetchall() or []
        finally:
            conn.close()

        avg_lat = agg.get("avg_lat")
        return {
            "logs": [self._row_to_llm_log(r, compact=True) for r in rows],
            "stats": {
                "ok": int(agg.get("ok_n") or 0),
                "error": int(agg.get("err_n") or 0),
                "total": int(agg.get("total_n") or 0),
                "avg_latency_ms": float(avg_lat) if avg_lat is not None else None,
            },
            "instruments": [
                str(r["instrument"]) for r in inst_rows if r.get("instrument")
            ],
        }

    def latest_llm_log(
        self, bot_id: str, *, instrument: str | None = None
    ) -> dict[str, Any] | None:
        rows = self.list_llm_logs(bot_id, limit=1, instrument=instrument, compact=False)
        return rows[0] if rows else None

    @staticmethod
    def _parse_json_field(raw: Any) -> Any:
        if raw is None or raw == "":
            return None
        if isinstance(raw, (dict, list)):
            return raw
        try:
            return json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return None

    @staticmethod
    def _usage_costs(usage: Mapping[str, Any]) -> dict[str, Any]:
        """Разбор OpenRouter usage: токены + cost in/out (как на старой platform)."""
        details = usage.get("cost_details") if isinstance(usage.get("cost_details"), dict) else {}
        prompt_cost = details.get("upstream_inference_prompt_cost")
        completion_cost = details.get("upstream_inference_completions_cost")
        total_cost = usage.get("cost")
        if total_cost is None:
            total_cost = details.get("upstream_inference_cost")
        pt = usage.get("prompt_tokens") or usage.get("promptTokens")
        ct = usage.get("completion_tokens") or usage.get("completionTokens")
        tt = usage.get("total_tokens") or usage.get("totalTokens")

        def _f(v: Any) -> float | None:
            try:
                return float(v) if v is not None and v != "" else None
            except (TypeError, ValueError):
                return None

        def _i(v: Any) -> int | None:
            try:
                return int(v) if v is not None and v != "" else None
            except (TypeError, ValueError):
                return None

        return {
            "prompt_tokens": _i(pt),
            "completion_tokens": _i(ct),
            "total_tokens": _i(tt),
            "prompt_cost_usd": _f(prompt_cost),
            "completion_cost_usd": _f(completion_cost),
            "total_cost_usd": _f(total_cost),
        }

    @staticmethod
    def _format_request_display(request: dict[str, Any] | None, *, max_chars: int = 12000) -> str:
        """Текст запроса для UI: роли messages, как OpenRouterLlmLogFormatter на platform."""
        if not isinstance(request, dict):
            return ""
        messages = request.get("messages")
        parts: list[str] = []
        if isinstance(messages, list) and messages:
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                role = str(msg.get("role") or "unknown").strip() or "unknown"
                content = str(msg.get("content") or "")
                parts.append(f"--- {role} ---\n{content}")
        elif request.get("payload_meta"):
            parts.append(
                "--- meta ---\n"
                + json.dumps(request.get("payload_meta"), ensure_ascii=False, indent=2)
            )
        text = "\n\n".join(parts).strip()
        if max_chars > 0 and len(text) > max_chars:
            return text[:max_chars] + f"\n… truncated ({len(text)} chars)"
        return text

    def _row_to_llm_log(self, row: Mapping[str, Any], *, compact: bool = True) -> dict[str, Any]:
        request = self._parse_json_field(row.get("request_json"))
        usage = self._parse_json_field(row.get("usage_json"))
        costs = self._usage_costs(usage) if isinstance(usage, dict) else {
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "prompt_cost_usd": None,
            "completion_cost_usd": None,
            "total_cost_usd": None,
        }
        # В списке не тащим полные messages (OHLC) — только display + meta
        request_out: Any = request
        request_display = self._format_request_display(
            request if isinstance(request, dict) else None,
            max_chars=12000 if compact else 0,
        )
        if compact and isinstance(request, dict):
            request_out = {
                "model": request.get("model"),
                "temperature": request.get("temperature"),
                "max_tokens": request.get("max_tokens"),
                "timeout_sec": request.get("timeout_sec"),
                "payload_meta": request.get("payload_meta"),
                "has_messages": isinstance(request.get("messages"), list)
                and bool(request.get("messages")),
            }

        return {
            "id": row["id"],
            "bot_id": row["bot_id"],
            "instrument": row.get("instrument"),
            "provider": row.get("provider") or "openrouter",
            "model": row.get("model"),
            "status": row.get("status") or "ok",
            "latency_ms": row.get("latency_ms"),
            "request": request_out,
            "request_display": request_display,
            "response_text": row.get("response_text"),
            "usage": usage,
            "billing": costs,
            "error_message": row.get("error_message"),
            "chart_levels": self._parse_json_field(row.get("chart_levels_json")),
            "side": row.get("side"),
            "confidence": (
                float(row["confidence"]) if row.get("confidence") is not None else None
            ),
            "created_at": float(row["created_at"]) if row.get("created_at") is not None else None,
        }

    def get_platform_settings(self) -> dict[str, Any]:
        """Читает singleton id=1; пусто → дефолт 30 суток и запись в БД."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT settings_json FROM platform_settings WHERE id=1")
                row = cur.fetchone()
            if not row:
                prefs = normalize_platform_settings({"history_days": HISTORY_DAYS_DEFAULT})
                self.save_platform_settings(prefs)
                return prefs
            try:
                raw = json.loads(row["settings_json"] or "{}")
            except json.JSONDecodeError:
                raw = {}
            return normalize_platform_settings(raw)
        finally:
            conn.close()

    def save_platform_settings(self, prefs: dict[str, Any]) -> dict[str, Any]:
        """UPSERT общих настроек. Возвращает нормализованный dict."""
        out = normalize_platform_settings(prefs)
        now = int(time.time())
        payload = json.dumps(out, ensure_ascii=False)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO platform_settings (id, settings_json, updated_at)
                    VALUES (1, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        settings_json=VALUES(settings_json),
                        updated_at=VALUES(updated_at)
                    """,
                    (payload, now),
                )
            conn.commit()
        finally:
            conn.close()
        return out
