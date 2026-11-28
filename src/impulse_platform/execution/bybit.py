"""Bybit private API executor (demo + live).

DEMO → https://api-demo.bybit.com
LIVE → https://api.bybit.com

Без ключей place_market бросает RuntimeError — paper/dry_run этим не пользуется.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import uuid
from typing import Any
from urllib.parse import urlencode

import httpx

from impulse_platform.domain import TradingMode
from impulse_platform.execution.base import ExecutionPort


class BybitExecutor(ExecutionPort):
    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        mode: TradingMode = TradingMode.DEMO,
        timeout: float = 15.0,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.api_secret = (api_secret or "").strip()
        self.mode = mode
        base = (
            "https://api-demo.bybit.com"
            if mode == TradingMode.DEMO
            else "https://api.bybit.com"
        )
        self._client = httpx.Client(base_url=base, timeout=timeout)
        # httpx.Client не thread-safe — сканер зовёт executor из ThreadPool.
        self._http_lock = threading.Lock()
        self._positions: dict[str, dict[str, Any]] = {}

    def close(self) -> None:
        self._client.close()

    # symbol → (expires_monotonic, lot dict). lotSizeFilter меняется редко → кэш на уровне класса,
    # т.к. _executor_for() создаёт новый BybitExecutor на каждый вызов.
    _lot_cache: dict[str, tuple[float, dict[str, float]]] = {}
    _LOT_TTL = 3600.0

    def lot_size(self, symbol: str) -> dict[str, float] | None:
        """
        qtyStep / minOrderQty / minNotionalValue из публичного instruments-info.
        Нужен, чтобы qty был кратен шагу (иначе Bybit 10001 "Qty invalid").
        Ошибка сети/неизвестный символ → исключение (не маскируем: вызывающий должен увидеть причину).
        """
        key = symbol.upper()
        now = time.monotonic()
        hit = self._lot_cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
        r = self._client.get(
            "/v5/market/instruments-info", params={"category": "linear", "symbol": key}
        )
        r.raise_for_status()
        data = r.json()
        if int(data.get("retCode") or 0) != 0:
            raise RuntimeError(f"Bybit error {data.get('retCode')}: {data.get('retMsg')}")
        rows = (data.get("result") or {}).get("list") or []
        if not rows:
            raise RuntimeError(f"unknown instrument {key}")
        lot = rows[0].get("lotSizeFilter") or {}
        out = {
            "qty_step": float(lot.get("qtyStep") or 0),
            "min_qty": float(lot.get("minOrderQty") or 0),
            "min_notional": float(lot.get("minNotionalValue") or 0),
        }
        self._lot_cache[key] = (now + self._LOT_TTL, out)
        return out

    def last_price(self, symbol: str) -> float | None:
        """Публичный last price из tickers (для пересчёта SL/TP по свежей цене)."""
        try:
            r = self._client.get(
                "/v5/market/tickers",
                params={"category": "linear", "symbol": symbol.upper()},
            )
            r.raise_for_status()
            data = r.json()
            if int(data.get("retCode") or 0) != 0:
                return None
            rows = (data.get("result") or {}).get("list") or []
            if not rows:
                return None
            px = float(rows[0].get("lastPrice") or 0)
            return px if px > 0 else None
        except Exception:  # noqa: BLE001
            return None

    def top_of_book(self, symbol: str) -> tuple[float, float] | None:
        """(bid1, ask1) из публичных tickers — пассивная цена для maker-входа."""
        try:
            r = self._client.get(
                "/v5/market/tickers",
                params={"category": "linear", "symbol": symbol.upper()},
            )
            r.raise_for_status()
            data = r.json()
            if int(data.get("retCode") or 0) != 0:
                return None
            rows = (data.get("result") or {}).get("list") or []
            if not rows:
                return None
            bid = float(rows[0].get("bid1Price") or 0)
            ask = float(rows[0].get("ask1Price") or 0)
            if bid > 0 and ask > 0:
                return bid, ask
            return None
        except Exception:  # noqa: BLE001
            return None

    def place_market(
        self,
        symbol: str,
        side: str,
        qty: float,
        *,
        sl: float | None = None,
        tp: float | None = None,
        client_order_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.api_key or not self.api_secret:
            raise RuntimeError("Bybit API keys missing")
        symbol = symbol.upper()
        bybit_side = "Buy" if side == "long" else "Sell"
        body: dict[str, Any] = {
            "category": "linear",
            "symbol": symbol,
            "side": bybit_side,
            "orderType": "Market",
            "qty": str(qty),
            "timeInForce": "IOC",
            "orderLinkId": client_order_id or str(uuid.uuid4())[:24],
        }
        if sl is not None:
            body["stopLoss"] = str(round(sl, 8))
        if tp is not None:
            body["takeProfit"] = str(round(tp, 8))
        resp = self._signed("POST", "/v5/order/create", body)
        result = resp.get("result") or {}
        # Фактическая средняя цена фила (для market IOC приходит сразу).
        avg_raw = result.get("avgPrice")
        try:
            avg_price = float(avg_raw) if avg_raw not in (None, "", "0", 0) else None
        except (TypeError, ValueError):
            avg_price = None
        order = {
            "id": str(result.get("orderId") or body["orderLinkId"]),
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "sl": sl,
            "tp": tp,
            "avg_price": avg_price,
            "status": "submitted",
            "mode": self.mode.value,
            "ts": int(time.time()),
            "raw": result,
        }
        self._positions[symbol] = {
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "sl": sl,
            "tp": tp,
            "opened_at": order["ts"],
            "order_id": order["id"],
        }
        return order

    def place_limit(
        self,
        symbol: str,
        side: str,
        qty: float,
        price: float,
        *,
        post_only: bool = True,
        timeout: float = 3.0,
        client_order_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Post-only лимитный вход (maker). Возвращает ордер или None (не залилось)."""
        if not self.api_key or not self.api_secret:
            raise RuntimeError("Bybit API keys missing")
        symbol = symbol.upper()
        bybit_side = "Buy" if side == "long" else "Sell"
        link = client_order_id or str(uuid.uuid4())[:24]
        body = {
            "category": "linear",
            "symbol": symbol,
            "side": bybit_side,
            "orderType": "Limit",
            "qty": str(qty),
            "price": str(round(float(price), 8)),
            "timeInForce": "PostOnly" if post_only else "GTC",
            "orderLinkId": link,
        }
        resp = self._signed("POST", "/v5/order/create", body)
        result = resp.get("result") or {}
        order_id = str(result.get("orderId") or link)
        avg_price = None
        deadline = time.time() + max(0.5, float(timeout))
        while time.time() < deadline:
            try:
                info = self._signed(
                    "GET",
                    "/v5/order/realtime",
                    {"category": "linear", "symbol": symbol, "orderId": order_id},
                )
                row = ((info.get("result") or {}).get("list") or [None])[0] or {}
            except Exception:  # noqa: BLE001
                row = {}
            status = str(row.get("orderStatus") or "")
            if status == "Filled":
                try:
                    avg_price = float(row.get("avgPrice") or 0) or None
                except (TypeError, ValueError):
                    avg_price = None
                break
            if status in ("Cancelled", "Rejected", "PartiallyFilledCanceled", "Deactivated"):
                return None
            time.sleep(0.3)
        if avg_price is None:
            # Не залилось за таймаут — снимаем лимитку и сообщаем наверх.
            try:
                self._signed(
                    "POST",
                    "/v5/order/cancel",
                    {"category": "linear", "symbol": symbol, "orderId": order_id},
                )
            except Exception:  # noqa: BLE001
                pass
            return None
        order = {
            "id": order_id,
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "sl": None,
            "tp": None,
            "avg_price": avg_price,
            "maker": True,
            "status": "submitted",
            "mode": self.mode.value,
            "ts": int(time.time()),
            "raw": result,
        }
        self._positions[symbol] = {
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "sl": None,
            "tp": None,
            "opened_at": order["ts"],
            "order_id": order_id,
        }
        return order

    def close_position(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.upper()
        if not self.api_key or not self.api_secret:
            raise RuntimeError("Bybit API keys missing")
        pos = self._positions.get(symbol)
        # Reduce-only market opposite side
        side = "Sell" if (pos and pos.get("side") == "long") else "Buy"
        qty = str(pos.get("qty") or 0) if pos else "0"
        if float(qty) <= 0:
            # Попробуем узнать позицию с биржи
            info = self._signed(
                "GET",
                "/v5/position/list",
                {"category": "linear", "symbol": symbol},
            )
            rows = ((info.get("result") or {}).get("list")) or []
            if not rows:
                return {"closed": False, "position": None}
            qty = str(abs(float(rows[0].get("size") or 0)))
            side = "Sell" if str(rows[0].get("side")) == "Buy" else "Buy"
        body = {
            "category": "linear",
            "symbol": symbol,
            "side": side,
            "orderType": "Market",
            "qty": qty,
            "reduceOnly": True,
            "timeInForce": "IOC",
        }
        resp = self._signed("POST", "/v5/order/create", body)
        self._positions.pop(symbol, None)
        return {"closed": True, "position": pos, "raw": resp.get("result")}

    def set_stop_loss(
        self,
        symbol: str,
        sl: float,
        *,
        tp: float | None = None,
        tp_maker: bool = False,
    ) -> dict[str, Any]:
        """Amend trading-stop на открытой позиции (Full TP/SL).

        tp_maker=True — TP выходит лимиткой (maker, ниже комиссия); при отказе
        биржи откатываемся на market, чтобы не оставить позицию без TP.
        """
        if not self.api_key or not self.api_secret:
            raise RuntimeError("Bybit API keys missing")
        symbol = symbol.upper()
        body: dict[str, Any] = {
            "category": "linear",
            "symbol": symbol,
            "tpslMode": "Full",
            "positionIdx": 0,
            "stopLoss": str(round(float(sl), 8)),
            "slTriggerBy": "LastPrice",
            "slOrderType": "Market",
        }
        if tp is not None and float(tp) > 0:
            body["takeProfit"] = str(round(float(tp), 8))
            body["tpTriggerBy"] = "LastPrice"
            body["tpOrderType"] = "Limit" if tp_maker else "Market"
        try:
            resp = self._signed("POST", "/v5/position/trading-stop", body)
        except Exception:
            if tp_maker and tp is not None and float(tp) > 0:
                body["tpOrderType"] = "Market"
                resp = self._signed("POST", "/v5/position/trading-stop", body)
            else:
                raise
        if symbol in self._positions:
            self._positions[symbol]["sl"] = float(sl)
            if tp is not None:
                self._positions[symbol]["tp"] = float(tp)
        return {"ok": True, "symbol": symbol, "sl": sl, "tp": tp, "raw": resp.get("result")}

    def positions(self) -> list[dict[str, Any]]:
        return list(self._positions.values())

    def _signed(self, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        ts = str(int(time.time() * 1000))
        # recv_window. Было 5000 — при малейшем дрейфе часов/задержке сети Bybit
        # отвечал 10002 (timestamp). 20000 терпит дрейф до ~20 с.
        recv = "20000"
        if method == "GET":
            query = urlencode(payload)
            body_str = query
            url = f"{path}?{query}" if query else path
            content = ""
        else:
            content = json.dumps(payload)
            body_str = content
            url = path
        prehash = f"{ts}{self.api_key}{recv}{body_str}"
        sign = hmac.new(
            self.api_secret.encode(), prehash.encode(), hashlib.sha256
        ).hexdigest()
        headers = {
            "X-BAPI-API-KEY": self.api_key,
            "X-BAPI-SIGN": sign,
            "X-BAPI-TIMESTAMP": ts,
            "X-BAPI-RECV-WINDOW": recv,
            "Content-Type": "application/json",
        }
        with self._http_lock:
            if method == "GET":
                r = self._client.get(url, headers=headers)
            else:
                r = self._client.post(url, headers=headers, content=content)
            r.raise_for_status()
            data = r.json()
        if int(data.get("retCode") or 0) != 0:
            raise RuntimeError(f"Bybit error {data.get('retCode')}: {data.get('retMsg')}")
        return data
