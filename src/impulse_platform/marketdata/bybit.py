"""Публичный Bybit v5 marketdata (REST).

Держим один httpx.Client на экземпляр — connection pool / keepalive.
Раньше `_get` открывал Client на каждый запрос: ~3 pps на 30 пар;
с пулом + workers ≈ 20+ pps на тех же 30.

Live WS kline — отдельный модуль `ws_kline.py`; здесь только REST.
Demo/live private endpoints — в execution-слое, не здесь.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import httpx

from impulse_platform.domain import Candle

MAINNET_REST = "https://api.bybit.com"
# Public kline одинаков по цене с mainnet; demo private — отдельно.


class BybitMarketData:
    """
    Thread-safe REST клиент Bybit public.
    httpx.Client можно шарить между потоками (документация encode/httpx).
    """

    def __init__(
        self,
        base_url: str = MAINNET_REST,
        timeout: float = 20.0,
        *,
        max_connections: int = 64,
        max_keepalive: int = 32,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        # Пул соединений: keepalive снижает TLS/handshake на каждый kline.
        # max_connections >= scan_workers, иначе воркеры ждут слот в пуле.
        limits = httpx.Limits(
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive,
            keepalive_expiry=30.0,
        )
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            limits=limits,
            headers={"User-Agent": "impulse-platform/0.1"},
        )
        # symbol → (expires_at, {precision, min_move}) — tickSize с Bybit instruments-info
        self._price_fmt_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._price_fmt_ttl = 3600.0
        # symbol → symbolType для USDT linear. Меню аналитика читает это на каждый
        # «Обновить», поэтому держим справочник 10 минут, а не ходим в API каждый раз.
        self._linear_type_lock = threading.Lock()
        self._linear_type_cache: tuple[float, dict[str, str]] | None = None
        self._linear_type_ttl = 600.0
        # Подключается из lifespan: TickerCache. Без него — прямой REST (тесты/CLI).
        self.ticker_cache: Any = None

    def close(self) -> None:
        """Закрыть пул при остановке uvicorn (lifespan shutdown)."""
        try:
            self._client.close()
        except Exception:  # noqa: BLE001
            pass

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self._client.get(path, params=params or {})
        resp.raise_for_status()
        data = resp.json()
        if int(data.get("retCode", -1)) != 0:
            raise RuntimeError(f"Bybit error {data.get('retCode')}: {data.get('retMsg')}")
        return data

    def fetch_linear_tickers_remote(self) -> list[dict[str, Any]]:
        """Прямой Bybit REST (только refresher кэша / cold miss)."""
        data = self._get("/v5/market/tickers", {"category": "linear"})
        rows = data.get("result", {}).get("list") or []
        out: list[dict[str, Any]] = []
        for row in rows:
            symbol = str(row.get("symbol") or "")
            if not symbol.endswith("USDT"):
                continue
            try:
                turnover = float(row.get("turnover24h") or 0)
            except (TypeError, ValueError):
                turnover = 0.0
            # bid1/ask1 — для сайдбара «котировки» в стиле Tiger.com
            # (колонки Спрос / Объём спроса / Предл.), не только lastPrice.
            def _f(key: str) -> float:
                try:
                    return float(row.get(key) or 0)
                except (TypeError, ValueError):
                    return 0.0

            out.append(
                {
                    "symbol": symbol,
                    "last_price": _f("lastPrice"),
                    "turnover24h": turnover,
                    "price24h_pcnt": _f("price24hPcnt"),
                    "bid": _f("bid1Price"),
                    "ask": _f("ask1Price"),
                    "bid_size": _f("bid1Size"),
                    "ask_size": _f("ask1Size"),
                }
            )
        out.sort(key=lambda x: x["turnover24h"], reverse=True)
        return out

    def fetch_linear_tickers(self) -> list[dict[str, Any]]:
        """USDT linear tickers: из TickerCache, иначе один remote + запись в кэш."""
        cache = self.ticker_cache
        if cache is not None:
            rows = cache.get_all()
            if rows:
                return rows
            # Холодный старт / сбой bootstrap — один blocking fill.
            rows = self.fetch_linear_tickers_remote()
            cache.replace_all(rows)
            return rows
        return self.fetch_linear_tickers_remote()

    def fetch_linear_symbol_types(self) -> dict[str, str]:
        """USDT linear symbol → symbolType (commodity, forex, пусто = крипто-фьючерс).

        Только GET /v5/market/instruments-info?category=linear.
        Spot, inverse и option не запрашиваются.

        Кэш 10 минут на экземпляр клиента: меню Telegram дергает справочник
        при каждой перерисовке, а типы инструментов меняются редко.
        """
        now = time.monotonic()
        with self._linear_type_lock:
            hit = self._linear_type_cache
            if hit and hit[0] > now:
                return dict(hit[1])

        mapping: dict[str, str] = {}
        cursor = ""
        # У linear сейчас <1000 инструментов, одной страницы хватает.
        # Цикл оставлен на случай, если Bybit начнёт отдавать nextPageCursor.
        for _ in range(5):
            params: dict[str, Any] = {"category": "linear", "limit": 1000}
            if cursor:
                params["cursor"] = cursor
            data = self._get("/v5/market/instruments-info", params)
            result = data.get("result") or {}
            for row in result.get("list") or []:
                if str(row.get("quoteCoin") or "") != "USDT":
                    continue
                if str(row.get("status") or "") != "Trading":
                    continue
                symbol = str(row.get("symbol") or "").upper()
                if not symbol.endswith("USDT"):
                    continue
                mapping[symbol] = str(row.get("symbolType") or "")
            cursor = str(result.get("nextPageCursor") or "")
            if not cursor:
                break

        with self._linear_type_lock:
            self._linear_type_cache = (time.monotonic() + self._linear_type_ttl, dict(mapping))
        return dict(mapping)

    def linear_symbols_by_types(self, types: list[str] | tuple[str, ...] | set[str]) -> list[str]:
        """Все USDT-linear с symbolType из `types`, без среза по обороту.

        Это полный набор вида, как all_linear, но только для запрошенных
        symbolType (commodity / forex). Порядок кнопок фиксированный:
        золото, серебро, нефти, затем форекс. Новый символ того же типа
        тоже попадёт в список — отбор идёт по полю API, не по жёсткому списку.
        """
        wanted = {str(item) for item in types if item}
        if not wanted:
            return []
        mapping = self.fetch_linear_symbol_types()
        found = [symbol for symbol, kind in mapping.items() if kind in wanted]
        # Сортировка, не фильтр: символы вне таблицы остаются, в конце по алфавиту.
        preferred = (
            "XAUUSDT",
            "XAGUSDT",
            "CLUSDT",
            "BZUSDT",
            "EURUSDUSDT",
            "GBPUSDUSDT",
            "USDJPYUSDT",
            "USDBRLUSDT",
        )
        order = {symbol: index for index, symbol in enumerate(preferred)}
        found.sort(key=lambda symbol: (order.get(symbol, 1000), symbol))
        return found

    @staticmethod
    def decimals_from_tick(tick: float) -> int:
        """Число знаков после запятой по tickSize ('0.000001' → 6)."""
        try:
            t = float(tick)
        except (TypeError, ValueError):
            return 4
        if t <= 0:
            return 4
        s = f"{t:.16f}".rstrip("0")
        if "." not in s:
            return 0
        return min(12, len(s.split(".")[1]))

    def price_format(self, symbol: str) -> dict[str, Any]:
        """
        Точность шкалы как на Bybit: priceScale + tickSize из instruments-info.
        Кэш 1 ч — фильтры меняются редко.
        """
        key = str(symbol or "").upper()
        now = time.monotonic()
        hit = self._price_fmt_cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
        data = self._get(
            "/v5/market/instruments-info",
            {"category": "linear", "symbol": key},
        )
        row = (data.get("result") or {}).get("list") or []
        if not row:
            raise RuntimeError(f"unknown instrument {key}")
        info = row[0]
        pf = info.get("priceFilter") or {}
        try:
            tick = float(pf.get("tickSize") or 0)
        except (TypeError, ValueError):
            tick = 0.0
        try:
            scale = int(info.get("priceScale"))
        except (TypeError, ValueError):
            scale = 0
        if scale <= 0:
            scale = self.decimals_from_tick(tick) if tick > 0 else 4
        if tick <= 0:
            tick = 10 ** (-scale)
        out = {"symbol": key, "precision": scale, "min_move": tick}
        self._price_fmt_cache[key] = (now + self._price_fmt_ttl, out)
        return out

    def fetch_orderbook(self, symbol: str, *, limit: int = 50) -> dict[str, Any]:
        """Снимок стакана linear USDT: GET /v5/market/orderbook.

        bids (b) — цена по убыванию, asks (a) — по возрастанию; [price, size].
        """
        key = str(symbol or "").upper()
        depth = max(1, min(1000, int(limit or 50)))
        data = self._get(
            "/v5/market/orderbook",
            {"category": "linear", "symbol": key, "limit": depth},
        )
        result = data.get("result") or {}

        def _levels(raw: Any) -> list[dict[str, float]]:
            out: list[dict[str, float]] = []
            for row in raw or []:
                if not row or len(row) < 2:
                    continue
                try:
                    price = float(row[0])
                    size = float(row[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if price <= 0 or size <= 0:
                    continue
                out.append({"price": price, "size": size})
            return out

        return {
            "symbol": str(result.get("s") or key),
            "bids": _levels(result.get("b")),
            "asks": _levels(result.get("a")),
            "ts": int(result.get("ts") or 0),
            "u": int(result.get("u") or 0),
            "seq": int(result.get("seq") or 0),
        }

    def fetch_klines(
        self,
        symbol: str,
        interval: str = "1",
        limit: int = 200,
        category: str = "linear",
        *,
        start_ms: int | None = None,
        end_ms: int | None = None,
    ) -> list[Candle]:
        """
        Исторические свечи. interval: 1,3,5,15,60,... (минуты Bybit).
        Ответ Bybit: [start, open, high, low, close, volume, turnover] — start в ms.

        start_ms / end_ms — для инкрементального догона (не тянуть все 400 баров
        каждый круг, если в CandleStore/feather уже есть хвост).
        """
        limit = max(1, min(1000, int(limit)))
        params: dict[str, Any] = {
            "category": category,
            "symbol": symbol,
            "interval": interval,
            "limit": limit,
        }
        if start_ms is not None:
            params["start"] = int(start_ms)
        if end_ms is not None:
            params["end"] = int(end_ms)
        data = self._get("/v5/market/kline", params)
        rows = data.get("result", {}).get("list") or []
        candles: list[Candle] = []
        for row in rows:
            candles.append(
                Candle(
                    time=int(int(row[0]) // 1000),
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]) if len(row) > 5 else 0.0,
                )
            )
        candles.sort(key=lambda c: c.time)
        return candles

    def build_universe(
        self,
        *,
        top_n: int = 300,
        min_turnover24h: float = 0.0,
        whitelist: list[str] | None = None,
        blacklist: list[str] | None = None,
        mode: str = "all_linear",
        min_abs_change24h_pct: float = 0.0,
    ) -> list[str]:
        """
        Собирает список пар для скана.
        Источник: только Bybit category=linear, символы *USDT (spot не берём).
        mode:
          all_linear — все linear USDT минус blacklist (и min_turnover, если >0)
          top_n      — топ по обороту, лимит top_n (0 = без лимита)
          manual / manual_plus_filters — как раньше
        min_abs_change24h_pct — |price24hPcnt|*100 ≥ порога (0 = не резать).
        """
        blacklist_set = {s.upper() for s in (blacklist or [])}
        whitelist = [s.upper() for s in (whitelist or [])]
        min_chg = float(min_abs_change24h_pct or 0)

        if mode == "manual":
            return [s for s in whitelist if s not in blacklist_set]

        tickers = self.fetch_linear_tickers()  # уже только *USDT linear
        filtered = []
        for t in tickers:
            if t["symbol"] in blacklist_set:
                continue
            if t["turnover24h"] < float(min_turnover24h or 0):
                continue
            # Bybit price24hPcnt — доля (0.03 = 3%); сравниваем в процентах
            if min_chg > 0 and abs(float(t.get("price24h_pcnt") or 0) * 100.0) < min_chg:
                continue
            filtered.append(t["symbol"])
        if mode == "manual_plus_filters":
            allowed = set(filtered)
            return [s for s in whitelist if s in allowed or s not in blacklist_set]

        # all_linear: полный список после фильтров (whitelist в начало, без обрезки)
        if mode == "all_linear":
            picked: list[str] = []
            for s in whitelist:
                if s not in blacklist_set and s not in picked:
                    picked.append(s)
            for s in filtered:
                if s not in picked:
                    picked.append(s)
            return picked

        # top_n (+ optional force-include whitelist first); top_n<=0 → без лимита
        picked = []
        for s in whitelist:
            if s not in blacklist_set and s not in picked:
                picked.append(s)
        limit = int(top_n or 0)
        for s in filtered:
            if s in picked:
                continue
            picked.append(s)
            if limit > 0 and len(picked) >= limit:
                break
        return picked if limit <= 0 else picked[:limit]
