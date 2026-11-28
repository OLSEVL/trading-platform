"""Bybit public linear WS: поток kline → CandleStore.

Зачем: после REST-bootstrap не тянуть 400 баров на каждую из ~800 пар каждый круг.
Хабы шардируют подписки (Bybit: ≤10 args на один subscribe; много топиков на сокет).

URL: wss://stream.bybit.com/v5/public/linear
Topic: kline.{interval}.{SYMBOL}  (interval как в REST: "1","5",…)
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable

from websockets.sync.client import connect

from impulse_platform.domain import Candle
from impulse_platform.marketdata.store import CandleStore

log = logging.getLogger(__name__)

BYBIT_PUBLIC_LINEAR_WS = "wss://stream.bybit.com/v5/public/linear"
# Bybit docs: max 10 args per subscribe request
_SUBSCRIBE_BATCH = 10
# Топиков на один TCP. Было 180 → при 3 сканерах CPU не успевал читать сокет,
# Bybit рвал по «keepalive ping timeout» → минуты дыр на графике vs REST.
# Меньше топиков / больше шардов = стабильнее поток kline.
_TOPICS_PER_SHARD = 100


class BybitKlineWsHub:
    """
    Фоновые WS-шарды: set_watchlist(symbols, interval) → upsert в CandleStore.
    Потокобезопасен: set_watchlist можно звать из scanner-потока.
    """

    def __init__(
        self,
        store: CandleStore,
        *,
        url: str = BYBIT_PUBLIC_LINEAR_WS,
        on_closed_bar: Callable[[str, str, Candle], None] | None = None,
        on_bar: Callable[[str, str, Candle], None] | None = None,
        on_reconnect: Callable[[list[str], str], None] | None = None,
    ) -> None:
        self.store = store
        self.url = url
        # Опциональный хук: закрытый бар (confirm=true) — для dirty-архива
        self.on_closed_bar = on_closed_bar
        # Каждый тик kline: тот же хвост, который отдаёт график, без REST.
        self.on_bar = on_bar
        # После обрыва сокета: REST-дозаполнение дыр в CandleStore (иначе минуты без баров)
        self.on_reconnect = on_reconnect
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._symbols: list[str] = []
        self._interval: str = "1"
        self._generation = 0  # bump → шарды выходят и пересоздаются
        self._shard_threads: list[threading.Thread] = []
        self._stats = {
            "msgs": 0,
            "upserts": 0,
            "closed": 0,
            "reconnects": 0,
            "shards": 0,
            "backfills": 0,
        }

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._stats,
                "symbols": len(self._symbols),
                "interval": self._interval,
                "alive_shards": sum(1 for t in self._shard_threads if t.is_alive()),
            }

    def start(self) -> None:
        """Идемпотентный старт (потоки шардов поднимает set_watchlist)."""
        self._stop.clear()

    def stop(self) -> None:
        """Остановить все шарды (lifespan / Stop бота)."""
        self._stop.set()
        with self._lock:
            self._generation += 1
            threads = list(self._shard_threads)
            self._shard_threads.clear()
        for t in threads:
            t.join(timeout=3)

    def set_watchlist(self, symbols: list[str], interval: str = "1") -> None:
        """
        Обновить список пар для WS. При смене — пересоздаём шарды.
        Вызывать после refresh universe / Start бота.
        """
        cleaned = sorted({s.upper() for s in symbols if s})
        interval = str(interval)
        with self._lock:
            if cleaned == self._symbols and interval == self._interval and self._shard_threads:
                # Уже слушаем то же — ничего не делаем
                if any(t.is_alive() for t in self._shard_threads):
                    return
            self._symbols = cleaned
            self._interval = interval
            self._generation += 1
            gen = self._generation
            # Гасим старые шарды
            old = list(self._shard_threads)
            self._shard_threads.clear()
        for t in old:
            # generation bump заставит циклы выйти; join коротко
            t.join(timeout=1.5)

        if self._stop.is_set() or not cleaned:
            return

        # Нарезаем символы на шарды
        shards: list[list[str]] = []
        for i in range(0, len(cleaned), _TOPICS_PER_SHARD):
            shards.append(cleaned[i : i + _TOPICS_PER_SHARD])

        threads: list[threading.Thread] = []
        for idx, chunk in enumerate(shards):
            t = threading.Thread(
                target=self._run_shard,
                args=(gen, idx, chunk, interval),
                name=f"bybit-kline-ws-{idx}",
                daemon=True,
            )
            threads.append(t)
            t.start()
        with self._lock:
            self._shard_threads = threads
            self._stats["shards"] = len(threads)

    def _run_shard(self, generation: int, shard_id: int, symbols: list[str], interval: str) -> None:
        """Один WS: subscribe батчами + чтение до stop/смены generation."""
        topics = [f"kline.{interval}.{s}" for s in symbols]
        backoff = 1.0
        # Первый успешный connect — без REST; backfill только после обрыва (дыры vs Bybit)
        had_session = False
        while not self._stop.is_set():
            with self._lock:
                if generation != self._generation:
                    return
            try:
                with connect(
                    self.url,
                    open_timeout=15,
                    close_timeout=3,
                    # При высокой нагрузке скана 20s ping_timeout давал ложные
                    # reconnect и пропуски M1 на графике. 45s — запас на CPU spike.
                    ping_interval=20,
                    ping_timeout=45,
                    max_size=8 * 1024 * 1024,
                ) as ws:
                    # Подписка пачками по 10 args
                    for i in range(0, len(topics), _SUBSCRIBE_BATCH):
                        batch = topics[i : i + _SUBSCRIBE_BATCH]
                        ws.send(json.dumps({"op": "subscribe", "args": batch}))
                    backoff = 1.0
                    log.info("WS shard %s online: %s topics tf=%s", shard_id, len(topics), interval)
                    # После reconnect — фоновый REST-хвост, пока WS снова не прогреется
                    if had_session and self.on_reconnect is not None:
                        with self._lock:
                            self._stats["backfills"] += 1
                        try:
                            self.on_reconnect(list(symbols), interval)
                        except Exception:  # noqa: BLE001
                            pass
                    had_session = True
                    while not self._stop.is_set():
                        with self._lock:
                            if generation != self._generation:
                                return
                        try:
                            raw = ws.recv(timeout=30)
                        except TimeoutError:
                            # keepalive: Bybit шлёт ping сам; просто ждём дальше
                            continue
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", errors="ignore")
                        self._handle_message(raw, interval)
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    if generation != self._generation:
                        return
                    self._stats["reconnects"] += 1
                log.warning("WS shard %s reconnect: %s", shard_id, exc)
                # Экспоненциальный backoff, чтобы не долбить при outage
                time.sleep(min(30.0, backoff))
                backoff = min(30.0, backoff * 1.7)

    def _handle_message(self, raw: str, interval: str) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return
        with self._lock:
            self._stats["msgs"] += 1
        topic = str(msg.get("topic") or "")
        if not topic.startswith("kline."):
            return
        # topic = kline.1.BTCUSDT
        parts = topic.split(".")
        if len(parts) < 3:
            return
        symbol = parts[-1].upper()
        data = msg.get("data") or []
        if isinstance(data, dict):
            data = [data]
        for row in data:
            candle = self._row_to_candle(row)
            if candle is None:
                continue
            self.store.upsert(symbol, interval, candle)
            if self.on_bar is not None:
                try:
                    self.on_bar(symbol, interval, candle)
                except Exception:  # noqa: BLE001
                    pass
            with self._lock:
                self._stats["upserts"] += 1
            # confirm=true → бар закрыт; полезно пометить архив dirty
            if bool(row.get("confirm")):
                with self._lock:
                    self._stats["closed"] += 1
                if self.on_closed_bar is not None:
                    try:
                        self.on_closed_bar(symbol, interval, candle)
                    except Exception:  # noqa: BLE001
                        pass

    @staticmethod
    def _row_to_candle(row: dict[str, Any]) -> Candle | None:
        try:
            # Bybit WS kline: start в ms, поля open/high/low/close/volume — строки
            start = int(row.get("start") or 0)
            if start <= 0:
                return None
            return Candle(
                time=start // 1000,
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row.get("volume") or 0),
            )
        except (KeyError, TypeError, ValueError):
            return None
