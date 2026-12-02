"""Gateway that talks to an independent Windows MT5 worker process (one per account)."""
from __future__ import annotations

import json
import time
from datetime import datetime
from decimal import Decimal

import httpx

from app.gateway.base import (
    AccountSnapshot,
    BrokerGateway,
    Deal,
    GatewayError,
    HealthInfo,
    OrderCheck,
    OrderRequest,
    OrderResult,
    Position,
    Side,
    SymbolSpec,
    Tick,
)
from app.gateway.protocol import make_headers


class RemoteWorkerGateway(BrokerGateway):
    def __init__(self, account_id: int, base_url: str, secret: str, timeout: float = 8.0,
                 verify_tls: bool | str = True, transport: httpx.AsyncBaseTransport | None = None):
        self.account_id = account_id
        self.secret = secret
        self.timeout = timeout
        # Persistent HTTP/1.1 keep-alive connection: avoids TLS handshakes on the order path.
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, verify=verify_tls,
                                        limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
                                        transport=transport)
        self.last_rtt_ms: float | None = None

    async def _rpc(self, method: str, timeout: float | None = None, **params):
        body = json.dumps({"method": method, "params": params}, default=str).encode()
        t0 = time.perf_counter()
        try:
            resp = await self.client.post("/rpc", content=body, headers=make_headers(self.secret, body),
                                          timeout=timeout or self.timeout)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise GatewayError(f"worker unreachable: {type(exc).__name__}") from None
        self.last_rtt_ms = (time.perf_counter() - t0) * 1000
        if resp.status_code == 401:
            raise GatewayError("worker rejected signature")
        data = resp.json()
        if not data.get("ok"):
            err = data.get("error", "worker error")
            if data.get("kind") == "value":
                raise ValueError(err)
            raise GatewayError(err)
        return data["result"]

    async def connect(self, login, password, server, terminal_path) -> HealthInfo:
        return HealthInfo.from_dict(await self._rpc("connect", timeout=60, login=login, password=password,
                                                    server=server, terminal_path=terminal_path))

    async def disconnect(self) -> None:
        try:
            await self._rpc("disconnect")
        finally:
            await self.client.aclose()

    async def health(self) -> HealthInfo:
        h = HealthInfo.from_dict(await self._rpc("health", timeout=5))
        h.ping_ms = round(self.last_rtt_ms or 0, 2)
        return h

    async def account_info(self) -> AccountSnapshot:
        return AccountSnapshot.from_dict(await self._rpc("account_info"))

    async def symbol_spec(self, symbol: str) -> SymbolSpec:
        return SymbolSpec.from_dict(await self._rpc("symbol_spec", symbol=symbol))

    async def tick(self, symbol: str) -> Tick:
        return Tick.from_dict(await self._rpc("tick", symbol=symbol))

    async def calc_profit(self, side: Side, symbol, volume, price_open, price_close) -> Decimal:
        return Decimal(await self._rpc("calc_profit", side=side.value, symbol=symbol, volume=str(volume),
                                       price_open=str(price_open), price_close=str(price_close)))

    async def calc_margin(self, side: Side, symbol, volume, price) -> Decimal:
        return Decimal(await self._rpc("calc_margin", side=side.value, symbol=symbol, volume=str(volume),
                                       price=str(price)))

    async def order_check(self, req: OrderRequest) -> OrderCheck:
        return OrderCheck.from_dict(await self._rpc("order_check", request=req.to_dict()))

    async def order_send(self, req: OrderRequest) -> OrderResult:
        return OrderResult.from_dict(await self._rpc("order_send", request=req.to_dict()))

    async def positions(self, symbol: str | None = None) -> list[Position]:
        return [Position.from_dict(p) for p in await self._rpc("positions", symbol=symbol)]

    async def deals_by_tag(self, tag: str, since: datetime) -> list[Deal]:
        return [Deal.from_dict(d) for d in await self._rpc("deals_by_tag", tag=tag, since=since.isoformat())]

    async def deals_since(self, since: datetime) -> list[Deal]:
        return [Deal.from_dict(d) for d in await self._rpc("deals_since", since=since.isoformat())]

    async def deals_by_position(self, position: int) -> list[Deal]:
        return [Deal.from_dict(d) for d in await self._rpc("deals_by_position", position=position)]

    async def modify_position(self, ticket, sl, tp) -> OrderResult:
        return OrderResult.from_dict(await self._rpc("modify_position", ticket=ticket,
                                                     sl=None if sl is None else str(sl),
                                                     tp=None if tp is None else str(tp)))

    async def close_position(self, ticket, volume, tag, magic, deviation) -> OrderResult:
        return OrderResult.from_dict(await self._rpc("close_position", ticket=ticket,
                                                     volume=None if volume is None else str(volume),
                                                     tag=tag, magic=magic, deviation=deviation))
