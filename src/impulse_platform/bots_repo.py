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

from impulse_platform.domain import BotRecord, BotSettings, BotTrade, ImpulseSignal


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
                            entry_bar_time BIGINT NOT NULL,
                            exit_reason VARCHAR(64) NULL,
                            strategy_id VARCHAR(128) NULL,
                            signal_label VARCHAR(255) NULL,
                            exchange_order_id VARCHAR(128) NULL,
                            KEY idx_trades_bot_status (bot_id, status)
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

    def get(self, bot_id: str) -> BotRecord | None:
        with self._lock:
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
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM bots ORDER BY id")
                    rows = cur.fetchall()
            finally:
                conn.close()
        return [self._row_to_record(r) for r in rows]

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

    def append_signal(self, bot_id: str, signal: ImpulseSignal) -> bool:
        """
        Дедуп по (symbol, strategy_id, signal_timestamp, side, is_prev).
        Пишет в кольцо recent_signals И в таблицу signals.
        """
        bot = self.get(bot_id)
        if bot is None:
            return False
        dedupe = (
            f"{signal.symbol}|{signal.strategy_id}|{int(signal.signal_timestamp)}|"
            f"{signal.side}|{'p' if signal.is_prev else 'l'}"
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
        self.save(bot)
        return True

    def list_signals(self, bot_id: str, *, limit: int = 200) -> list[ImpulseSignal]:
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
        out: list[ImpulseSignal] = []
        for r in rows:
            try:
                out.append(ImpulseSignal.model_validate_json(r["payload_json"]))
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
                            sl, tp, pnl_usdt, entry_ts, exit_ts, entry_bar_time, exit_reason,
                            strategy_id, signal_label, exchange_order_id
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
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
                            trade.entry_ts,
                            trade.exit_ts,
                            trade.entry_bar_time,
                            trade.exit_reason,
                            trade.strategy_id,
                            trade.signal_label,
                            trade.exchange_order_id,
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
                            status=%s, exit_price=%s, pnl_usdt=%s, exit_ts=%s, exit_reason=%s,
                            exchange_order_id=%s
                        WHERE id=%s
                        """,
                        (
                            trade.status,
                            trade.exit_price,
                            trade.pnl_usdt,
                            trade.exit_ts,
                            trade.exit_reason,
                            trade.exchange_order_id,
                            trade.id,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()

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
        with self._lock:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(q, args)
                    rows = cur.fetchall()
            finally:
                conn.close()
        return [self._row_to_trade(r) for r in rows]

    def daily_realized_pnl(self, bot_id: str) -> float:
        """Сумма pnl_usdt закрытых сделок за текущие UTC-сутки."""
        day_start = int(time.time()) // 86400 * 86400
        with self._lock:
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
            entry_ts=row["entry_ts"],
            exit_ts=row["exit_ts"],
            entry_bar_time=row["entry_bar_time"],
            exit_reason=row["exit_reason"],
            strategy_id=row["strategy_id"] or "",
            signal_label=row["signal_label"] or "",
            exchange_order_id=row["exchange_order_id"],
        )

    @staticmethod
    def _row_to_record(row: Mapping[str, Any]) -> BotRecord:
        settings = BotSettings.model_validate_json(row["settings_json"])
        signals_raw = json.loads(row["signals_json"] or "[]")
        scanned = json.loads(row["scanned_json"] or "[]")
        return BotRecord(
            id=row["id"],
            settings=settings,
            status=row["status"],
            selected_symbol=row["selected_symbol"],
            last_error=row["last_error"],
            scanned_symbols=list(scanned),
            recent_signals=[ImpulseSignal.model_validate(s) for s in signals_raw],
        )
