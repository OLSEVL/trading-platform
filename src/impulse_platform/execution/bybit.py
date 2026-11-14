"""Bybit private API executor (demo + live).

DEMO → https://api-demo.bybit.com
LIVE → https://api.bybit.com

Без ключей place_market бросает RuntimeError — paper/dry_run этим не пользуется.
"""

from __future__ import annotations

import hashlib
import hmac
import json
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
        self._positions: dict[str, dict[str, Any]] = {}

    def close(self) -> None:
        self._client.close()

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
        order = {
            "id": str(result.get("orderId") or body["orderLinkId"]),
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "sl": sl,
            "tp": tp,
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

    def positions(self) -> list[dict[str, Any]]:
        return list(self._positions.values())

    def _signed(self, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        ts = str(int(time.time() * 1000))
        recv = "5000"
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
        if method == "GET":
            r = self._client.get(url, headers=headers)
        else:
            r = self._client.post(url, headers=headers, content=content)
        r.raise_for_status()
        data = r.json()
        if int(data.get("retCode") or 0) != 0:
            raise RuntimeError(f"Bybit error {data.get('retCode')}: {data.get('retMsg')}")
        return data
