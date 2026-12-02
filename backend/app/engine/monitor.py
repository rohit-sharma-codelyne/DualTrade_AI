"""Server-side group monitor: combined P&L targets, remaining-leg closure, global loss limits.

Runs independently of any browser session. Uses broker-reported position P&L; estimated
net P&L = profit + swap + entry commission + estimated exit commission (equal to entry).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select

from app.config import get_settings
from app.db import session_factory
from app.engine import risk as risk_mod
from app.engine.execution import ExecutionEngine
from app.gateway.base import GatewayError, Position
from app.models import TradeGroup, TradeOrder
from app.services.events import hub
from app.services.notify import notify, risk_event

log = logging.getLogger("dualtrade.monitor")
D = Decimal
MONITORED = ("Active", "Partially Executed")


class GroupMonitor:
    def __init__(self, engine: ExecutionEngine):
        self.engine = engine
        self._task: asyncio.Task | None = None
        self._closing: set[int] = set()
        self._limit_flags: set[str] = set()

    async def _positions_by_account(self, account_ids: set[int]) -> dict[int, list[Position] | None]:
        async def fetch(aid: int):
            try:
                return aid, await self.engine.accounts.gateway(aid).positions()
            except (GatewayError, KeyError):
                return aid, None
        return dict(await asyncio.gather(*(fetch(a) for a in account_ids)))

    async def tick(self) -> list[dict]:
        async with session_factory()() as s:
            groups = (await s.execute(select(TradeGroup).where(TradeGroup.status.in_(MONITORED)))).scalars().all()
            legs_by_group: dict[int, list[TradeOrder]] = {}
            for g in groups:
                legs_by_group[g.id] = [o for o in g.orders if o.purpose in ("open", "retry") and o.position_ticket]
        accounts = {o.account_id for legs in legs_by_group.values() for o in legs}
        positions = await self._positions_by_account(accounts)
        updates = []
        for g in groups:
            legs = legs_by_group[g.id]
            if not legs:
                continue
            if any(positions.get(o.account_id) is None for o in legs):
                continue  # account unreachable: never act on incomplete data
            net = D(0)
            open_legs, closed_legs, leg_view = [], [], []
            for o in legs:
                p = next((p for p in positions[o.account_id] if p.ticket == o.position_ticket), None)
                if p is None:
                    closed_legs.append(o)
                    # Include realized P&L of already-closed legs so combined target/max-loss
                    # decisions use the full group result, not only still-open positions.
                    try:
                        deals = await self.engine.accounts.gateway(o.account_id).deals_by_position(o.position_ticket)
                        realized = sum((d.profit + d.swap + d.commission + d.fee for d in deals), D(0))
                        net += realized
                        leg_view.append({"label": o.leg_label, "account_id": o.account_id,
                                         "ticket": o.position_ticket, "profit": realized, "est_net": realized,
                                         "price": None, "closed": True})
                    except (GatewayError, KeyError):
                        leg_view.append({"label": o.leg_label, "account_id": o.account_id,
                                         "ticket": o.position_ticket, "closed": True, "profit": None})
                    continue
                pnl = p.profit + p.swap + p.commission * 2
                net += pnl
                open_legs.append(o)
                leg_view.append({"label": o.leg_label, "account_id": o.account_id, "ticket": p.ticket,
                                 "profit": p.profit, "est_net": pnl, "price": p.price_current})
            upd = {"floating_pnl": net}
            if g.max_floating_profit is None or net > g.max_floating_profit:
                upd["max_floating_profit"] = net
            if g.max_floating_loss is None or net < g.max_floating_loss:
                upd["max_floating_loss"] = net
            async with session_factory()() as s:
                row = await s.get(TradeGroup, g.id)
                for k, v in upd.items():
                    setattr(row, k, v)
                await s.commit()
            updates.append({"id": g.id, "group_code": g.group_code, "net": net, "legs": leg_view})

            if g.id in self._closing:
                continue
            reason = None
            if not open_legs:
                asyncio.create_task(self._finalize(g.id, "All legs closed at broker (TP/SL or external)"))
                continue
            if closed_legs and g.close_remaining_leg:
                reason = f"Leg(s) {','.join(o.leg_label for o in closed_legs)} closed at broker — closing remaining leg(s)"
            elif g.combined_target is not None and net >= g.combined_target:
                reason = f"Combined profit target {g.combined_target} reached (est. net {net:.2f})"
                await notify("combined_target", f"{g.group_code}: combined target reached", reason)
            elif g.combined_max_loss is not None and net <= -g.combined_max_loss:
                reason = f"Combined maximum loss {g.combined_max_loss} reached (est. net {net:.2f})"
                await notify("max_loss", f"{g.group_code}: combined max loss reached", reason, severity="warning")
            if reason:
                self._closing.add(g.id)
                asyncio.create_task(self._close(g.id, reason))
        if updates:
            hub.publish("group_pnl", updates)
        await self._global_limits()
        return updates

    async def _close(self, group_id: int, reason: str) -> None:
        try:
            await self.engine.close_group(group_id, reason)
        finally:
            self._closing.discard(group_id)

    async def _finalize(self, group_id: int, reason: str) -> None:
        self._closing.add(group_id)
        try:
            async with self.engine.group_lock(group_id):
                await self.engine.finalize_group(group_id, "Closed", reason)
        finally:
            self._closing.discard(group_id)

    async def _global_limits(self) -> None:
        rs = await risk_mod.load_risk_settings()
        totals = self.engine.accounts.totals()
        day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        daily = await risk_mod.realized_since(day_start) + totals["floating"]
        st = self.engine.state
        if daily <= -rs.max_daily_loss and "daily_loss" not in self._limit_flags:
            self._limit_flags.add("daily_loss")
            st.state.paused = True
            await st.save()
            await risk_event("daily_loss_limit", f"Daily loss limit reached ({daily:.2f}); trading paused", "critical")
            await notify("max_loss", "Daily loss limit reached — trading paused", f"Daily P&L {daily:.2f}", severity="critical")
        if totals["floating"] <= -rs.max_floating_loss and "floating" not in self._limit_flags:
            self._limit_flags.add("floating")
            st.state.paused = True
            await st.save()
            await risk_event("floating_loss_limit", f"Maximum floating loss reached ({totals['floating']:.2f})", "critical")
            await notify("max_loss", "Maximum floating loss reached — trading paused", severity="critical")
        if rs.daily_profit_target is not None and daily >= rs.daily_profit_target and "daily_target" not in self._limit_flags:
            self._limit_flags.add("daily_target")
            await notify("daily_target", "Daily profit target reached", f"Daily P&L {daily:.2f}")
        for rt in self.engine.accounts.runtimes.values():
            snap = rt.snapshot
            key = f"margin:{rt.account_id}"
            if snap and snap.margin_level is not None and snap.margin_level < rs.min_margin_level_pct:
                if key not in self._limit_flags:
                    self._limit_flags.add(key)
                    await notify("low_margin", f"Account {rt.account_id}: low margin level {snap.margin_level}%",
                                 severity="warning")
            else:
                self._limit_flags.discard(key)
        if datetime.now(timezone.utc) < day_start.replace(minute=1):
            self._limit_flags -= {"daily_loss", "daily_target"}

    async def run(self) -> None:
        interval = get_settings().monitor_interval_ms / 1000
        while True:
            try:
                if not self.engine.state.state.recovering:
                    await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("monitor tick failed")
            await asyncio.sleep(interval)

    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self.run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
