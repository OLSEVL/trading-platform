"""Хранилище ботов в SQLite (метаданные; свечи — в CandleStore / файлах)."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path

from impulse_platform.domain import BotRecord, BotSettings, ImpulseSignal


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
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def append_signal(self, bot_id: str, signal: ImpulseSignal) -> BotRecord | None:
        bot = self.get(bot_id)
        if bot is None:
            return None
        bot.recent_signals = (bot.recent_signals + [signal])[-100:]
        self.save(bot)
        return bot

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
