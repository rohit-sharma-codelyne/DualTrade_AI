"""Owns one persistent gateway per MT5 account, heartbeats, and live account snapshots."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import session_factory
from app.gateway.base import AccountSnapshot, BrokerGateway, GatewayError, Position, SymbolSpec
from app.gateway.remote import RemoteWorkerGateway
from app.gateway.simulator import SimulatedGateway
from app.models import MT5Account, SymbolMapping, WorkerHealthStatus
from app.security.crypto import get_cipher
from app.services.events import hub
from app.services.notify import notify

log = logging.getLogger("dualtrade.manager")


@dataclass
class AccountRuntime:
    account_id: int
    gateway: BrokerGateway
    status: str = "disconnected"  # connected | disconnected | error | connecting
    last_heartbeat: float | None = None  # monotonic
    last_sync_wall: datetime | None = None
    latency_ms: float | None = None
    snapshot: AccountSnapshot | None = None
    positions: list[Position] = field(default_factory=list)
    specs: dict[str, tuple[float, SymbolSpec]] = field(default_factory=dict)
    error: str | None = None
    want_connected: bool = False
    op_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def healthy(self) -> bool:
        s = get_settings()
        return (self.status == "connected" and self.last_heartbeat is not None
                and time.monotonic() - self.last_heartbeat < s.worker_heartbeat_timeout_seconds)


class AccountManager:
    def __init__(self) -> None:
        self.runtimes: dict[int, AccountRuntime] = {}
        self._task: asyncio.Task | None = None
        self.gateway_factory = self._default_factory

    # -------------------------------------------------------------- construction
    def _default_factory(self, acct: MT5Account) -> BrokerGateway:
        s = get_settings()
        if acct.connector == "mt5_worker":
            if not (acct.worker_url and acct.worker_secret_enc):
                raise ValueError("Worker URL and secret are required for MT5 worker accounts")
            secret = get_cipher().decrypt(acct.worker_secret_enc, f"worker:{acct.id}")
            return RemoteWorkerGateway(acct.id, acct.worker_url, secret, timeout=s.order_timeout_seconds)
        return SimulatedGateway(acct.id, acct.server, acct.login, acct.currency,
                                latency_ms=(s.sim_latency_ms_min, s.sim_latency_ms_max))

    def runtime(self, account_id: int) -> AccountRuntime:
        rt = self.runtimes.get(account_id)
        if rt is None:
            raise KeyError(f"account {account_id} not loaded")
        return rt

    def gateway(self, account_id: int) -> BrokerGateway:
        return self.runtime(account_id).gateway

    async def load(self, acct: MT5Account) -> AccountRuntime:
        if acct.id in self.runtimes:
            return self.runtimes[acct.id]
        rt = AccountRuntime(acct.id, self.gateway_factory(acct))
        self.runtimes[acct.id] = rt
        return rt

    async def unload(self, account_id: int) -> None:
        rt = self.runtimes.pop(account_id, None)
        if rt:
            try:
                await rt.gateway.disconnect()
            except Exception:  # noqa: BLE001
                pass

    # -------------------------------------------------------------- connect
    async def connect(self, acct: MT5Account) -> AccountRuntime:
        rt = await self.load(acct)
        rt.want_connected = True
        rt.status = "connecting"
        try:
            password = get_cipher().decrypt(acct.password_enc, f"mt5:{acct.login}:{acct.server}")
            h = await rt.gateway.connect(acct.login, password, acct.server, acct.terminal_path)
            del password
            rt.status = "connected" if h.connected else "error"
            rt.last_heartbeat = time.monotonic()
            rt.latency_ms = h.ping_ms
            rt.error = None
            await self.refresh(rt)
        except (GatewayError, ValueError) as exc:
            rt.status = "error"
            rt.error = str(exc)
            host = urlparse(acct.worker_url or "").hostname
            if (acct.connector == "mt5_worker" and not get_settings().workers_on_app_host
                    and host in {"127.0.0.1", "localhost", "::1"}):
                rt.error = ("Worker URL is 127.0.0.1, which is this server, not your PC. "
                            "Use the simulated demo accounts to test buy/sell, or set a worker URL this server can reach.")
        except Exception as exc:  # noqa: BLE001  never leak credentials through unexpected errors
            rt.status = "error"
            rt.error = f"connection failed ({type(exc).__name__})"
        await self._persist_health(rt)
        return rt

    async def disconnect(self, account_id: int) -> None:
        rt = self.runtimes.get(account_id)
        if not rt:
            return
        rt.want_connected = False
        try:
            await rt.gateway.disconnect()
        except Exception:  # noqa: BLE001
            pass
        rt.status = "disconnected"
        await self._persist_health(rt)

    async def symbol_spec(self, account_id: int, symbol: str, max_age: float = 60) -> SymbolSpec:
        rt = self.runtime(account_id)
        cached = rt.specs.get(symbol)
        if cached and time.monotonic() - cached[0] < max_age:
            return cached[1]
        spec = await rt.gateway.symbol_spec(symbol)
        rt.specs[symbol] = (time.monotonic(), spec)
        return spec

    async def broker_symbol(self, account_id: int, instrument: str) -> str:
        async with session_factory()() as s:
            m = (await s.execute(select(SymbolMapping).where(SymbolMapping.account_id == account_id,
                                                              SymbolMapping.instrument == instrument))).scalar_one_or_none()
        if m is None:
            return instrument  # identical naming
        if not m.validated:
            raise ValueError(f"Symbol mapping {instrument}->{m.broker_symbol} has not been validated")
        return m.broker_symbol

    # -------------------------------------------------------------- sync loop
    async def refresh(self, rt: AccountRuntime) -> None:
        t0 = time.perf_counter()
        h = await rt.gateway.health()
        rt.latency_ms = h.ping_ms if h.ping_ms is not None else round((time.perf_counter() - t0) * 1000, 2)
        rt.snapshot = await rt.gateway.account_info()
        rt.positions = await rt.gateway.positions()
        rt.last_heartbeat = time.monotonic()
        rt.last_sync_wall = datetime.now(timezone.utc)
        rt.status = "connected" if h.terminal_connected else "error"

    async def _sync_one(self, rt: AccountRuntime) -> None:
        if not rt.want_connected:
            return
        was = rt.status
        try:
            await self.refresh(rt)
            rt.error = None
        except Exception as exc:  # noqa: BLE001
            rt.status = "error"
            rt.error = str(exc) if isinstance(exc, GatewayError) else type(exc).__name__
        if was != rt.status:
            if rt.status == "connected" and was in ("error", "disconnected"):
                await notify("account_reconnected", f"Account {rt.account_id} reconnected", severity="info")
            elif rt.status == "error":
                await notify("account_disconnected", f"Account {rt.account_id} disconnected",
                             rt.error or "", severity="critical")
                asyncio.create_task(self._reconnect(rt.account_id))
            await self._persist_health(rt)
        hub.publish("account", self.public(rt))

    async def _reconnect(self, account_id: int) -> None:
        for delay in (1, 2, 5, 10, 30):
            await asyncio.sleep(delay)
            rt = self.runtimes.get(account_id)
            if not rt or not rt.want_connected or rt.status == "connected":
                return
            async with session_factory()() as s:
                acct = await s.get(MT5Account, account_id)
            if acct:
                await self.connect(acct)
                if rt.status == "connected":
                    return

    async def sync_all(self) -> None:
        await asyncio.gather(*(self._sync_one(rt) for rt in list(self.runtimes.values())))

    async def run(self) -> None:
        interval = get_settings().account_sync_interval_ms / 1000
        n = 0
        while True:
            try:
                await self.sync_all()
                n += 1
                if n % 30 == 0:
                    await self._snapshot_equity()
                    for rt in self.runtimes.values():
                        await self._persist_health(rt)
            except Exception:  # noqa: BLE001
                log.exception("sync loop error")
            await asyncio.sleep(interval)

    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self.run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    async def _snapshot_equity(self) -> None:
        from app.models import AccountBalanceSnapshot, EquitySnapshot

        async with session_factory()() as s:
            for rt in self.runtimes.values():
                if rt.snapshot:
                    s.add(EquitySnapshot(account_id=rt.account_id, equity=rt.snapshot.equity, floating=rt.snapshot.profit))
                    s.add(AccountBalanceSnapshot(account_id=rt.account_id, balance=rt.snapshot.balance,
                                                 credit=rt.snapshot.credit))
            await s.commit()

    async def _persist_health(self, rt: AccountRuntime) -> None:
        # Concurrent connect + sync can race on first insert; retry as update.
        for _ in range(3):
            try:
                async with session_factory()() as s:
                    row = await s.get(WorkerHealthStatus, rt.account_id)
                    if row is None:
                        row = WorkerHealthStatus(account_id=rt.account_id, status=rt.status)
                        s.add(row)
                    row.status = rt.status
                    row.terminal_connected = rt.status == "connected"
                    row.latency_ms = rt.latency_ms
                    row.last_heartbeat_at = rt.last_sync_wall
                    row.details = {"error": rt.error}
                    row.updated_at = datetime.now(timezone.utc)
                    await s.commit()
                return
            except IntegrityError:
                continue

    # -------------------------------------------------------------- views
    def public(self, rt: AccountRuntime) -> dict:
        snap = rt.snapshot
        return {
            "account_id": rt.account_id, "status": rt.status, "healthy": rt.healthy(), "error": rt.error,
            "latency_ms": rt.latency_ms,
            "last_sync": rt.last_sync_wall.isoformat() if rt.last_sync_wall else None,
            "balance": snap.balance if snap else None, "credit": snap.credit if snap else None,
            "equity": snap.equity if snap else None, "floating": snap.profit if snap else None,
            "margin": snap.margin if snap else None, "margin_free": snap.margin_free if snap else None,
            "margin_level": snap.margin_level if snap else None, "leverage": snap.leverage if snap else None,
            "currency": snap.currency if snap else None,
            "trade_mode": snap.trade_mode if snap else None,
            "open_positions": len(rt.positions), "pending_orders": 0,
        }

    def totals(self) -> dict:
        tot = {k: Decimal(0) for k in ("balance", "credit", "equity", "floating", "margin_free")}
        n_pos = 0
        for rt in self.runtimes.values():
            if rt.snapshot:
                tot["balance"] += rt.snapshot.balance
                tot["credit"] += rt.snapshot.credit
                tot["equity"] += rt.snapshot.equity
                tot["floating"] += rt.snapshot.profit
                tot["margin_free"] += rt.snapshot.margin_free
            n_pos += len(rt.positions)
        return {**tot, "open_positions": n_pos,
                "connected": sum(1 for r in self.runtimes.values() if r.status == "connected"),
                "loaded": len(self.runtimes)}


manager = AccountManager()
