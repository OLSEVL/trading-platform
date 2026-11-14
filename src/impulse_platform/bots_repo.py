"""Хранилище ботов / сигналов / сделок в SQLite."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from impulse_platform.domain import BotRecord, BotSettings, BotTrade, ImpulseSignal


class BotsRepository:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS bots (
                        id TEXT PRIMARY KEY,
                        settings_json TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'stopped',
                        selected_symbol TEXT,
                        last_error TEXT,
                        scanned_json TEXT NOT NULL DEFAULT '[]',
                        signals_json TEXT NOT NULL DEFAULT '[]'
                    )
                    """
                )
                # Персистентные сигналы (не только кольцо recent_signals)
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS signals (
                        id TEXT PRIMARY KEY,
                        bot_id TEXT NOT NULL,
                        dedupe_key TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        payload_json TEXT NOT NULL,
                        UNIQUE(bot_id, dedupe_key)
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_signals_bot ON signals(bot_id, created_at DESC)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS trades (
                        id TEXT PRIMARY KEY,
                        bot_id TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        side TEXT NOT NULL,
                        mode TEXT NOT NULL,
                        status TEXT NOT NULL,
                        qty REAL NOT NULL,
                        entry_price REAL NOT NULL,
                        exit_price REAL,
                        sl REAL,
                        tp REAL,
                        pnl_usdt REAL,
                        entry_ts INTEGER NOT NULL,
                        exit_ts INTEGER,
                        entry_bar_time INTEGER NOT NULL,
                        exit_reason TEXT,
                        strategy_id TEXT,
                        signal_label TEXT,
                        exchange_order_id TEXT
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_trades_bot_status ON trades(bot_id, status)"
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
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO bots (id, settings_json, status, selected_symbol, last_error, scanned_json, signals_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        settings_json=excluded.settings_json,
                        status=excluded.status,
                        selected_symbol=excluded.selected_symbol,
                        last_error=excluded.last_error,
                        scanned_json=excluded.scanned_json,
                        signals_json=excluded.signals_json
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
                row = conn.execute("SELECT * FROM bots WHERE id = ?", (bot_id,)).fetchone()
            finally:
                conn.close()
        if row is None:
            return None
        return self._row_to_record(row)

    def list_bots(self) -> list[BotRecord]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM bots ORDER BY id").fetchall()
            finally:
                conn.close()
        return [self._row_to_record(r) for r in rows]

    def delete(self, bot_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM bots WHERE id = ?", (bot_id,))
                conn.execute("DELETE FROM signals WHERE bot_id = ?", (bot_id,))
                conn.execute("DELETE FROM trades WHERE bot_id = ?", (bot_id,))
                conn.commit()
                return cur.rowcount > 0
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
                try:
                    conn.execute(
                        """
                        INSERT INTO signals (id, bot_id, dedupe_key, created_at, payload_json)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4())[:12],
                            bot_id,
                            dedupe,
                            time.time(),
                            signal.model_dump_json(),
                        ),
                    )
                except sqlite3.IntegrityError:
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
                rows = conn.execute(
                    """
                    SELECT payload_json FROM signals
                    WHERE bot_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (bot_id, max(1, min(2000, limit))),
                ).fetchall()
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
                conn.execute(
                    """
                    INSERT INTO trades (
                        id, bot_id, symbol, side, mode, status, qty, entry_price, exit_price,
                        sl, tp, pnl_usdt, entry_ts, exit_ts, entry_bar_time, exit_reason,
                        strategy_id, signal_label, exchange_order_id
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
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
                conn.execute(
                    """
                    UPDATE trades SET
                        status=?, exit_price=?, pnl_usdt=?, exit_ts=?, exit_reason=?,
                        exchange_order_id=?
                    WHERE id=?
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
        q = "SELECT * FROM trades WHERE bot_id = ?"
        args: list[Any] = [bot_id]
        if status:
            q += " AND status = ?"
            args.append(status)
        if symbol:
            q += " AND symbol = ?"
            args.append(symbol.upper())
        q += " ORDER BY entry_ts DESC LIMIT ?"
        args.append(max(1, min(2000, limit)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(q, args).fetchall()
            finally:
                conn.close()
        return [self._row_to_trade(r) for r in rows]

    def daily_realized_pnl(self, bot_id: str) -> float:
        """Сумма pnl_usdt закрытых сделок за текущие UTC-сутки."""
        day_start = int(time.time()) // 86400 * 86400
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(pnl_usdt), 0) AS s FROM trades
                    WHERE bot_id = ? AND status = 'closed' AND exit_ts >= ?
                    """,
                    (bot_id, day_start),
                ).fetchone()
            finally:
                conn.close()
        return float(row["s"] if row else 0)

    @staticmethod
    def _row_to_trade(row: sqlite3.Row) -> BotTrade:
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
    def _row_to_record(row: sqlite3.Row) -> BotRecord:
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
