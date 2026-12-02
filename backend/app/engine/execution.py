"""Parallel order execution engine with reconciliation and unmatched-exposure handling.

Deterministic: no AI is involved anywhere on this path.

Invariants
- A timed-out / ambiguous order is NEVER treated as rejected. It is reconciled against the
  broker (positions + deals carrying the leg's unique tag) before any retry or replacement.
- Retries happen only after the broker confirms no position exists for the leg.
- Every leg carries a unique tag (MT5 comment) and the application magic number so that
  application-managed positions are distinguishable from external ones.
- Success of a close is only reported after the broker confirms the position is gone.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import string
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import session_factory
from app.engine import risk as risk_mod
from app.engine.calc import (
    CalcError,
    ProtectionInput,
    ProtectionMode,
    compute_protection,
    normalize_volume,
    round_to_tick,
    slippage_points,
    spread_points,
)
from app.engine.manager import AccountManager, manager
from app.engine.state import StateStore
from app.gateway.base import (
    FillStatus,
    GatewayError,
    OrderRequest,
    OrderResult,
    Retcode,
    Side,
    SymbolSpec,
    Tick,
)
from app.models import MT5Account, TradeGroup, TradeOrder, TradePosition, TradeRequest, TradeDeal
from app.schemas import ExecuteTradeIn, Protection, QuickTradeIn
from app.services.events import hub
from app.services.notify import exec_log, notify, risk_event

log = logging.getLogger("dualtrade.execution")
D = Decimal
TERMINAL = {"Closed", "Failed"}
OPEN_STATUSES = {"Active", "Partially Executed", "Closing", "Reconciliation Required"}


class ExecutionRejected(Exception):
    def __init__(self, message: str, errors: list[str] | None = None, group_code: str | None = None):
        super().__init__(message)
        self.errors = errors or [message]
        self.group_code = group_code


class DuplicateRequest(Exception):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class PreparedLeg:
    label: str
    account: MT5Account
    side: Side
    volume: Decimal
    tp_in: Protection | None
    sl_in: Protection | None
    broker_symbol: str | None = None
    spec: SymbolSpec | None = None
    tick: Tick | None = None
    entry_est: Decimal | None = None
    sl: Decimal | None = None
    tp: Decimal | None = None
    sl_money: Decimal | None = None
    tp_money: Decimal | None = None
    margin: Decimal | None = None
    free_margin_after: Decimal | None = None
    margin_level_after: Decimal | None = None
    equity: Decimal | None = None
    balance: Decimal | None = None
    spread_points: int | None = None
    spread_cost: Decimal | None = None
    usd_rate: Decimal = D(1)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def public(self) -> dict:
        return {
            "label": self.label, "account_id": self.account.id, "account_name": self.account.display_name,
            "broker": self.account.broker_name, "currency": self.account.currency,
            "symbol": self.broker_symbol, "side": self.side.value, "volume": self.volume,
            "bid": self.tick.bid if self.tick else None, "ask": self.tick.ask if self.tick else None,
            "entry_est": self.entry_est, "tp": self.tp, "sl": self.sl, "tp_money_est": self.tp_money,
            "sl_money_est": self.sl_money, "margin_required": self.margin,
            "free_margin_after": self.free_margin_after, "spread_points": self.spread_points,
            "spread_cost_est": self.spread_cost,
            "commission_note": "Commission is charged by the broker and reported after execution",
            "errors": self.errors, "warnings": self.warnings,
        }


@dataclass
class LegOutcome:
    order_id: int
    leg: PreparedLeg
    request: OrderRequest
    result: OrderResult | None
    status: FillStatus
    req_wall: datetime
    resp_wall: datetime
    t_start: float
    t_end: float
    filled: Decimal = D(0)
    price: Decimal | None = None
    position: int | None = None
    deal: int | None = None


class ExecutionEngine:
    PREVIEW_TTL_SECONDS = 120

    def __init__(self, accounts: AccountManager, state: StateStore):
        self.accounts = accounts
        self.state = state
        self._key_locks: dict[str, asyncio.Lock] = {}
        self._group_locks: dict[int, asyncio.Lock] = {}
        self._risk_lock = asyncio.Lock()  # serialize aggregate risk checks across concurrent new groups
        self._reserved_open_legs = 0  # legs validated but not yet reflected in live position totals
        self._previews: dict[str, tuple[float, str]] = {}  # token -> (expiry_monotonic, request_hash)

    @property
    def magic(self) -> int:
        return get_settings().magic_number

    def group_lock(self, group_id: int) -> asyncio.Lock:
        return self._group_locks.setdefault(group_id, asyncio.Lock())

    def request_hash(self, req: ExecuteTradeIn) -> str:
        raw = json.dumps(req.model_dump(mode="json", exclude={"confirm_live", "preview_token"}), sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()

    def issue_preview_token(self, req: ExecuteTradeIn) -> str:
        token = secrets.token_urlsafe(24)
        self._previews[token] = (time.monotonic() + self.PREVIEW_TTL_SECONDS, self.request_hash(req))
        # Drop expired tokens opportunistically
        now = time.monotonic()
        dead = [k for k, (exp, _) in self._previews.items() if exp < now]
        for k in dead:
            self._previews.pop(k, None)
        return token

    def consume_preview_token(self, token: str | None, req: ExecuteTradeIn) -> None:
        if not token:
            return  # optional for API/tests; UI always supplies one after Preview
        entry = self._previews.pop(token, None)
        if entry is None or time.monotonic() > entry[0]:
            raise ExecutionRejected("Preview expired or already used — click Preview again before executing")
        if entry[1] != self.request_hash(req):
            raise ExecutionRejected("Trade changed since preview — click Preview again before executing")

    # ================================================================== request building
    async def quick_to_execute(self, q: QuickTradeIn) -> ExecuteTradeIn:
        async with session_factory()() as s:
            a = await s.get(MT5Account, q.account_a)
            b = await s.get(MT5Account, q.account_b)
        if not a or not b or a.removed_at or b.removed_at:
            raise ExecutionRejected("Selected account not found")
        lot_a = q.lot_a or q.lot
        lot_b = q.lot_b or q.lot
        if q.apply_account_multiplier:
            lot_a, lot_b = lot_a * a.lot_multiplier, lot_b * b.lot_multiplier
        side_a = Side.BUY if q.direction == "A_BUY_B_SELL" else Side.SELL
        return ExecuteTradeIn(
            mode="reverse_2", instrument=q.instrument,
            legs=[{"account_id": a.id, "side": side_a, "volume": lot_a, "label": "A", "tp": q.tp_a, "sl": q.sl_a},
                  {"account_id": b.id, "side": side_a.opposite, "volume": lot_b, "label": "B", "tp": q.tp_b, "sl": q.sl_b}],
            tp=q.tp, sl=q.sl, combined_target=q.combined_target, combined_max_loss=q.combined_max_loss,
            close_remaining_leg=q.close_remaining_leg, unmatched_policy=q.unmatched_policy,
            max_spread_points=q.max_spread_points, max_exec_delay_ms=q.max_exec_delay_ms,
            confirm_live=q.confirm_live, preview_token=q.preview_token)

    async def _usd_rate(self, account_id: int, currency: str) -> Decimal:
        if currency == "USD":
            return D(1)
        gw = self.accounts.gateway(account_id)
        for sym, invert in ((f"USD{currency}", False), (f"{currency}USD", True)):
            try:
                t = await gw.tick(sym)
            except Exception:  # noqa: BLE001
                continue
            if (utcnow() - t.time).total_seconds() > get_settings().stale_tick_seconds:
                raise CalcError(f"Conversion rate {sym} is stale")
            mid = (t.bid + t.ask) / 2
            return (D(1) / mid) if invert else mid
        raise CalcError(f"No validated USD→{currency} conversion symbol available on this account")

    async def _prepare_leg(self, req: ExecuteTradeIn, leg_in, label: str, acct: MT5Account) -> PreparedLeg:
        leg = PreparedLeg(label=label, account=acct, side=leg_in.side, volume=leg_in.volume,
                          tp_in=leg_in.tp or req.tp, sl_in=leg_in.sl or req.sl)
        s = get_settings()
        try:
            rt = self.accounts.runtime(acct.id)
        except KeyError:
            leg.errors.append(f"{label}: account is not connected")
            return leg
        if not rt.healthy():
            leg.errors.append(f"{label}: connection unhealthy ({rt.status})")
            return leg
        try:
            leg.broker_symbol = await self.accounts.broker_symbol(acct.id, req.instrument)
            spec = leg.spec = await self.accounts.symbol_spec(acct.id, leg.broker_symbol)
            if not spec.trade_allowed:
                leg.errors.append(f"{label}: trading disabled for {spec.name}")
            if not spec.session_open:
                leg.errors.append(f"{label}: market closed for {spec.name}")
            leg.volume = normalize_volume(leg.volume, spec)
            tick = leg.tick = await rt.gateway.tick(leg.broker_symbol)
            age = (utcnow() - tick.time).total_seconds()
            if age > s.stale_tick_seconds:
                leg.errors.append(f"{label}: market data is stale ({age:.1f}s old)")
            leg.entry_est = tick.ask if leg.side == Side.BUY else tick.bid
            leg.spread_points = spread_points(tick.bid, tick.ask, spec)
            leg.spread_cost = (tick.ask - tick.bid) / spec.tick_size * spec.tick_value * leg.volume
            snap = await rt.gateway.account_info()
            if int(snap.login) != int(acct.login):
                leg.errors.append(f"{label}: terminal login {snap.login} does not match stored login {acct.login}")
            if snap.server and acct.server and str(snap.server) != str(acct.server):
                leg.errors.append(f"{label}: terminal server '{snap.server}' does not match stored '{acct.server}'")
            trade_mode = (snap.trade_mode or "unknown").lower()
            if acct.is_live and trade_mode == "demo":
                leg.errors.append(f"{label}: account is marked Live but MT5 reports DEMO — refusing trade")
            if not acct.is_live and trade_mode == "real":
                leg.errors.append(f"{label}: account is marked Demo but MT5 reports REAL/live — refusing trade")
            leg.equity, leg.balance = snap.equity, snap.balance
            needs_money = any(p and p.mode.value == "money" for p in (leg.tp_in, leg.sl_in))
            leg.usd_rate = await self._usd_rate(acct.id, acct.currency) if needs_money else D(1)
            for p, kind in ((leg.tp_in, "TP"), (leg.sl_in, "SL")):
                if p and p.mode == ProtectionMode.POINTS and spec.point > 0:
                    price_move = (p.value * spec.point).quantize(D("0.0001"))
                    leg.warnings.append(
                        f"{label}: {kind} {p.value} points = {price_move} price units "
                        f"(point size {spec.point}). Use 'Gold/price distance ($)' for dollar price moves.")
            prot = await compute_protection(
                rt.gateway, spec, leg.side, leg.entry_est, leg.volume, snap.balance,
                ProtectionInput(leg.tp_in.mode, leg.tp_in.value) if leg.tp_in else None,
                ProtectionInput(leg.sl_in.mode, leg.sl_in.value) if leg.sl_in else None,
                money_to_account_rate=leg.usd_rate)
            leg.sl, leg.tp, leg.sl_money, leg.tp_money = prot.sl, prot.tp, prot.sl_money, prot.tp_money
            check = await rt.gateway.order_check(OrderRequest(
                symbol=leg.broker_symbol, side=leg.side, volume=leg.volume, tag="CHECK", magic=self.magic,
                sl=leg.sl, tp=leg.tp, price=leg.entry_est))
            leg.margin, leg.free_margin_after = check.margin, check.margin_free_after
            if check.margin is not None:
                total_margin = snap.margin + check.margin
                leg.margin_level_after = (snap.equity / total_margin * 100) if total_margin > 0 else None
            if not check.ok:
                leg.errors.append(f"{label}: broker pre-check failed — {Retcode.TEXT.get(check.retcode, check.comment)}")
            if not leg.sl_in:
                leg.warnings.append("No broker-side stop loss configured for this leg")
        except CalcError as exc:
            leg.errors.append(f"{label}: {exc}")
        except ValueError as exc:
            leg.errors.append(f"{label}: {exc}")
        except GatewayError as exc:
            leg.errors.append(f"{label}: broker connection error ({exc})")
        return leg

    async def prepare(self, req: ExecuteTradeIn) -> list[PreparedLeg]:
        async with session_factory()() as s:
            accts = {a.id: a for a in (await s.execute(
                select(MT5Account).where(MT5Account.id.in_([leg.account_id for leg in req.legs])))).scalars()}
        labels = iter(string.ascii_uppercase)
        tasks = []
        for leg_in in req.legs:
            label = leg_in.label or next(labels)
            acct = accts.get(leg_in.account_id)
            if acct is None or acct.removed_at:
                raise ExecutionRejected(f"Account {leg_in.account_id} not found")
            tasks.append(self._prepare_leg(req, leg_in, label, acct))
        return list(await asyncio.gather(*tasks))

    async def preview(self, req: ExecuteTradeIn) -> dict:
        legs = await self.prepare(req)
        rs = await risk_mod.load_risk_settings()
        totals = self.accounts.totals()
        risk_errors = await risk_mod.pre_trade_checks(req, legs, rs, self.state.state, totals["open_positions"],
                                                     totals["floating"])
        can, reason = self.state.state.can_open_new_trades()
        errors = [e for leg in legs for e in leg.errors] + risk_errors + ([reason] if not can else [])
        warnings = [w for leg in legs for w in leg.warnings]
        # Explicit residual directional exposure for unequal hedged lots
        buy = sum((leg.volume for leg in legs if leg.side == Side.BUY and leg.spec), D(0))
        sell = sum((leg.volume for leg in legs if leg.side == Side.SELL and leg.spec), D(0))
        residual = abs(buy - sell)
        if residual > 0:
            warnings.append(
                f"Residual net exposure {residual} lots (buy {buy} / sell {sell}) — not a perfect hedge; "
                f"raise max_net_exposure_lots only if you intentionally accept this risk "
                f"(limit is {rs.max_net_exposure_lots}).")
        token = self.issue_preview_token(req) if not errors else None
        return {"mode": self.state.state.mode, "legs": [leg.public() for leg in legs], "errors": errors,
                "warnings": warnings, "executable": not errors, "preview_token": token,
                "preview_expires_seconds": self.PREVIEW_TTL_SECONDS if token else 0,
                "net_exposure_lots": str(residual),
                "disclaimer": "Estimates only. Fills, slippage, spreads and costs are determined by each broker; "
                              "simultaneous execution across accounts is not guaranteed."}

    # ================================================================== execution
    @staticmethod
    def payload_hash(user_id: int | None, req: ExecuteTradeIn) -> str:
        raw = json.dumps({"u": user_id, "r": req.model_dump(mode="json", exclude={"confirm_live", "preview_token"})},
                         sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()

    async def _next_group_code(self, s) -> str:
        day = utcnow().strftime("%Y%m%d")
        prefix = f"DT-{day}-"
        n = (await s.execute(select(func.count(TradeGroup.id)).where(TradeGroup.group_code.like(prefix + "%")))).scalar_one()
        return f"{prefix}{n + 1:06d}"

    async def execute(self, req: ExecuteTradeIn, user_id: int | None, idempotency_key: str) -> TradeGroup:
        lock = self._key_locks.setdefault(idempotency_key, asyncio.Lock())
        async with lock:
            phash = self.payload_hash(user_id, req)
            async with session_factory()() as s:
                existing = (await s.execute(select(TradeRequest).where(
                    TradeRequest.idempotency_key == idempotency_key))).scalar_one_or_none()
                if existing:
                    if existing.payload_hash != phash:
                        raise DuplicateRequest("Idempotency key reused with a different request")
                    if existing.trade_group_id:
                        return await s.get(TradeGroup, existing.trade_group_id)
                    raise ExecutionRejected(existing.error or "Original request was rejected", group_code=None)
                window = utcnow() - timedelta(seconds=get_settings().duplicate_window_seconds)
                dup = (await s.execute(select(TradeRequest.id).where(
                    TradeRequest.payload_hash == phash, TradeRequest.created_at >= window,
                    TradeRequest.status != "rejected"))).first()
                if dup:
                    raise DuplicateRequest("Identical trade submitted moments ago; blocked as a probable duplicate")
                treq = TradeRequest(idempotency_key=idempotency_key, user_id=user_id,
                                    payload=req.model_dump(mode="json"), payload_hash=phash)
                s.add(treq)
                try:
                    await s.commit()
                except IntegrityError:
                    raise DuplicateRequest("Duplicate idempotency key") from None
                treq_id = treq.id
            try:
                group = await self._execute(req, user_id)
                status, err = "accepted", None
            except ExecutionRejected as exc:
                group, status, err = None, "rejected", "; ".join(exc.errors)
                if exc.group_code:
                    async with session_factory()() as s:
                        group = (await s.execute(select(TradeGroup).where(TradeGroup.group_code == exc.group_code))).scalar_one()
                async with session_factory()() as s:
                    tr = await s.get(TradeRequest, treq_id)
                    tr.status, tr.error = status, err
                    tr.trade_group_id = group.id if group else None
                    await s.commit()
                raise
            async with session_factory()() as s:
                tr = await s.get(TradeRequest, treq_id)
                tr.status, tr.trade_group_id = status, group.id
                await s.commit()
            return group

    async def _set_group(self, group_id: int, **fields) -> TradeGroup:
        async with session_factory()() as s:
            g = await s.get(TradeGroup, group_id)
            for k, v in fields.items():
                setattr(g, k, v)
            await s.commit()
            await s.refresh(g)
        hub.publish("trade_group", {"id": g.id, "group_code": g.group_code, "status": g.status,
                                    "reason": g.status_reason})
        return g

    async def _execute(self, req: ExecuteTradeIn, user_id: int | None) -> TradeGroup:
        self.consume_preview_token(req.preview_token, req)
        can, reason = self.state.state.can_open_new_trades()
        if not can:
            raise ExecutionRejected(reason or "Trading not allowed")
        rs = await risk_mod.load_risk_settings()
        policy = req.unmatched_policy or rs.default_unmatched_policy

        # Step 2: Trade Group ID
        async with session_factory()() as s:
            for _ in range(5):
                g = TradeGroup(group_code=await self._next_group_code(s), mode=req.mode, instrument=req.instrument,
                               status="Created", created_by=user_id, combined_target=req.combined_target,
                               combined_max_loss=req.combined_max_loss, close_remaining_leg=req.close_remaining_leg,
                               unmatched_policy=policy, is_live=self.state.state.mode == "live")
                s.add(g)
                try:
                    await s.commit()
                    break
                except IntegrityError:
                    await s.rollback()
            group_id, code = g.id, g.group_code
        await exec_log("group_created", f"{code} created ({req.mode}, {req.instrument})", group_id)

        # Steps 3-7: validation under a global risk lock so concurrent groups cannot race exposure limits
        await self._set_group(group_id, status="Validating")
        reserved = 0
        async with self._risk_lock:
            legs = await self.prepare(req)
            totals = self.accounts.totals()
            errors = [e for leg in legs for e in leg.errors]
            errors += await risk_mod.pre_trade_checks(
                req, legs, rs, self.state.state,
                totals["open_positions"] + self._reserved_open_legs, totals["floating"])
            if errors:
                await self._set_group(group_id, status="Failed", status_reason="; ".join(errors))
                await exec_log("validation_failed", "; ".join(errors), group_id, level="warning")
                raise ExecutionRejected("Trade validation failed", errors, group_code=code)
            reserved = len(legs)
            self._reserved_open_legs += reserved

        try:
            # Step 8: concurrent dispatch
            await self._set_group(group_id, status="Executing")
            requests: list[tuple[PreparedLeg, OrderRequest, int]] = []
            async with session_factory()() as s:
                for leg in legs:
                    oreq = OrderRequest(symbol=leg.broker_symbol, side=leg.side, volume=leg.volume,
                                        tag=f"{code}-{leg.label}", magic=self.magic, sl=leg.sl, tp=leg.tp,
                                        deviation=get_settings().default_deviation_points, price=leg.entry_est)
                    row = TradeOrder(trade_group_id=group_id, account_id=leg.account.id, leg_label=leg.label,
                                     purpose="open", tag=oreq.tag, broker_symbol=leg.broker_symbol, side=leg.side.value,
                                     requested_volume=leg.volume, requested_price=leg.entry_est, sl=leg.sl, tp=leg.tp,
                                     status="pending")
                    s.add(row)
                    await s.flush()
                    requests.append((leg, oreq, row.id))
                await s.commit()

            outcomes = await self._dispatch(requests)
        finally:
            if reserved:
                async with self._risk_lock:
                    self._reserved_open_legs = max(0, self._reserved_open_legs - reserved)

        # Steps 9-10: capture responses, reconcile anything not definitive
        since = min(o.req_wall for o in outcomes) - timedelta(seconds=5)
        await asyncio.gather(*(self._resolve(o, since) for o in outcomes))
        await self._persist_outcomes(group_id, outcomes)

        filled = [o for o in outcomes if o.filled > 0]
        if len(filled) >= 2:
            diff = (max(o.t_end for o in filled) - min(o.t_end for o in filled)) * 1000
            await self._set_group(group_id, exec_time_diff_ms=round(diff, 3))
            max_delay = req.max_exec_delay_ms or rs.max_execution_delay_ms
            if diff > max_delay:
                await risk_event("execution_delay", f"{code}: execution time difference {diff:.0f} ms exceeded "
                                 f"{max_delay} ms", "warning", trade_group_id=group_id)

        complete = all(o.status == FillStatus.FILLED and o.filled >= o.leg.volume for o in outcomes)
        if complete:
            # Step 11: verify / recalc protective SL/TP from actual fill
            await self._verify_protection(group_id, outcomes, req.recalc_protection_after_fill)
            g = await self._set_group(group_id, status="Active", opened_at=utcnow(), status_reason=None)
            await notify("both_executed", f"{code}: all legs executed",
                         ", ".join(f"{o.leg.label} {o.leg.side.value} {o.filled} @ {o.price}" for o in outcomes))
        elif not filled and all(o.status == FillStatus.REJECTED for o in outcomes):
            reason = "; ".join(f"{o.leg.label}: {o.result.comment if o.result else 'rejected'}" for o in outcomes)
            g = await self._set_group(group_id, status="Failed", status_reason=reason)
            await notify("order_failure", f"{code}: all legs rejected", reason, severity="warning")
        else:
            g = await self._handle_unmatched(group_id, code, outcomes, policy)
        # Steps 12-13 are covered by hub events and the persisted records.
        await exec_log("execution_complete", f"{code} → {g.status}", group_id,
                       data={o.leg.label: {"status": o.status.value, "filled": str(o.filled),
                                           "latency_ms": round((o.t_end - o.t_start) * 1000, 3)} for o in outcomes})
        return g

    async def _dispatch(self, requests: list[tuple[PreparedLeg, OrderRequest, int]]) -> list[LegOutcome]:
        start = asyncio.Event()
        timeout = get_settings().order_timeout_seconds

        async def send(leg: PreparedLeg, oreq: OrderRequest, order_id: int) -> LegOutcome:
            gw = self.accounts.gateway(leg.account.id)
            await start.wait()
            req_wall, t0 = utcnow(), time.perf_counter()
            try:
                res = await asyncio.wait_for(gw.order_send(oreq), timeout)
            except asyncio.TimeoutError:
                res = OrderResult(Retcode.LOCAL_TIMEOUT, Retcode.TEXT[Retcode.LOCAL_TIMEOUT])
            except GatewayError as exc:
                res = OrderResult(Retcode.LOCAL_CONNECTION, f"{Retcode.TEXT[Retcode.LOCAL_CONNECTION]}: {exc}")
            except Exception as exc:  # noqa: BLE001
                res = OrderResult(Retcode.LOCAL_CONNECTION, f"unexpected {type(exc).__name__}")
            t1 = time.perf_counter()
            status = Retcode.classify(res.retcode, oreq.volume, res.volume_filled)
            return LegOutcome(order_id, leg, oreq, res, status, req_wall, utcnow(), t0, t1,
                              filled=res.volume_filled if status in (FillStatus.FILLED, FillStatus.PARTIAL) else D(0),
                              price=res.price, position=res.position, deal=res.deal)

        tasks = [asyncio.create_task(send(*r)) for r in requests]
        await asyncio.sleep(0)  # let every task reach the barrier
        start.set()
        return list(await asyncio.gather(*tasks))

    async def reconcile_leg(self, account_id: int, tag: str, since: datetime, symbol: str | None = None,
                            expected_volume: Decimal | None = None
                            ) -> tuple[FillStatus, Decimal, Decimal | None, int | None, int | None]:
        """Query the broker for evidence of a leg. Returns (status, filled, avg_price, position, deal).

        Primary match is the unique order comment (tag). If a broker strips or alters comments,
        fall back to magic + symbol + volume + time-window matching.
        """
        s = get_settings()
        gw = self.accounts.gateway(account_id)
        reachable_empty = 0
        for attempt in range(s.reconcile_attempts):
            try:
                deals = [d for d in await gw.deals_by_tag(tag, since) if d.entry == "in" and d.magic == self.magic]
                if deals:
                    vol = sum((d.volume for d in deals), D(0))
                    price = sum((d.price * d.volume for d in deals), D(0)) / vol
                    return FillStatus.FILLED, vol, price, deals[0].position, deals[0].ticket
                positions = [p for p in await gw.positions(symbol) if p.comment == tag and p.magic == self.magic]
                if positions:
                    vol = sum((p.volume for p in positions), D(0))
                    return FillStatus.FILLED, vol, positions[0].price_open, positions[0].ticket, None

                # Fallback: comment stripped/altered — match by magic (+ symbol/volume/time)
                window_start = since - timedelta(minutes=2)
                candidates = [p for p in await gw.positions(symbol)
                              if p.magic == self.magic and p.time >= window_start]
                if expected_volume is not None:
                    tight = [p for p in candidates if p.volume == expected_volume]
                    if tight:
                        candidates = tight
                if len(candidates) == 1:
                    p = candidates[0]
                    return FillStatus.FILLED, p.volume, p.price_open, p.ticket, None
                try:
                    since_deals = [d for d in await gw.deals_since(since)
                                   if d.entry == "in" and d.magic == self.magic
                                   and (symbol is None or d.symbol == symbol)]
                    if expected_volume is not None:
                        since_deals = [d for d in since_deals if d.volume == expected_volume]
                    if len(since_deals) == 1:
                        d = since_deals[0]
                        return FillStatus.FILLED, d.volume, d.price, d.position, d.ticket
                except Exception:  # noqa: BLE001 — optional gateway method / transport quirks
                    pass
                reachable_empty += 1
            except GatewayError:
                pass
            if attempt < s.reconcile_attempts - 1:
                await asyncio.sleep(s.reconcile_delay_seconds)
        if reachable_empty == s.reconcile_attempts:
            return FillStatus.REJECTED, D(0), None, None, None  # broker confirms nothing executed
        return FillStatus.UNKNOWN, D(0), None, None, None

    async def _resolve(self, o: LegOutcome, since: datetime) -> None:
        if o.status in (FillStatus.FILLED, FillStatus.REJECTED):
            return
        await exec_log("reconcile_leg", f"{o.request.tag}: status {o.status.value} — reconciling with broker",
                       account_id=o.leg.account.id, level="warning")
        status, filled, price, pos, deal = await self.reconcile_leg(
            o.leg.account.id, o.request.tag, since, o.request.symbol, expected_volume=o.leg.volume)
        if status == FillStatus.FILLED:
            status = FillStatus.FILLED if filled >= o.leg.volume else FillStatus.PARTIAL
        if status == FillStatus.UNKNOWN and o.status == FillStatus.PARTIAL:
            status = FillStatus.PARTIAL  # keep what the broker already reported
        else:
            o.filled, o.price, o.position, o.deal = filled, price, pos, deal or o.deal
        o.status = status

    async def _persist_outcomes(self, group_id: int, outcomes: list[LegOutcome]) -> None:
        async with session_factory()() as s:
            for o in outcomes:
                row = await s.get(TradeOrder, o.order_id)
                row.status = o.status.value
                row.filled_volume = o.filled
                row.executed_price = o.price
                row.position_ticket = o.position
                row.deal_ticket = o.deal
                row.order_ticket = o.result.order if o.result else None
                row.retcode = o.result.retcode if o.result else None
                row.broker_comment = (o.result.comment if o.result else None)
                row.request_ts, row.response_ts = o.req_wall, o.resp_wall
                row.latency_ms = round((o.t_end - o.t_start) * 1000, 3)
                if o.leg.spec:
                    row.slippage_points = slippage_points(o.leg.side, o.request.price, o.price, o.leg.spec.point)
                if o.filled > 0 and o.position:
                    s.add(TradePosition(account_id=o.leg.account.id, trade_group_id=group_id, leg_label=o.leg.label,
                                        position_ticket=o.position, symbol=o.request.symbol, side=o.leg.side.value,
                                        volume=o.filled, open_price=o.price or D(0), sl=o.request.sl,
                                        tp=o.request.tp, managed=True, status="open", opened_at=o.resp_wall))
            await s.commit()
        rs = await risk_mod.load_risk_settings()
        for o in outcomes:
            if o.leg.spec and o.price is not None:
                slip = slippage_points(o.leg.side, o.request.price, o.price, o.leg.spec.point)
                if slip is not None and slip > rs.max_slippage_points:
                    await risk_event("slippage", f"{o.request.tag}: adverse slippage {slip} pts", "warning",
                                     account_id=o.leg.account.id, trade_group_id=group_id)

    async def _verify_protection(self, group_id: int, outcomes: list[LegOutcome], recalc: bool) -> None:
        for o in outcomes:
            leg, gw = o.leg, self.accounts.gateway(o.leg.account.id)
            want_sl, want_tp = o.request.sl, o.request.tp
            if recalc and o.price is not None and leg.spec and (leg.tp_in or leg.sl_in):
                adjustable = {"money", "points", "balance_pct", "rr"}
                if any(p and p.mode.value in adjustable for p in (leg.tp_in, leg.sl_in)):
                    try:
                        prot = await compute_protection(
                            gw, leg.spec, leg.side, o.price, o.filled, leg.balance or D(0),
                            ProtectionInput(leg.tp_in.mode, leg.tp_in.value) if leg.tp_in else None,
                            ProtectionInput(leg.sl_in.mode, leg.sl_in.value) if leg.sl_in else None,
                            money_to_account_rate=leg.usd_rate)
                        want_sl = prot.sl if leg.sl_in else None
                        want_tp = prot.tp if leg.tp_in else None
                    except CalcError as exc:
                        await exec_log("protection_recalc_failed", f"{o.request.tag}: {exc}", group_id, level="warning")
            verified = await self._ensure_protection(o, want_sl, want_tp)
            async with session_factory()() as s:
                row = await s.get(TradeOrder, o.order_id)
                row.protection_verified = verified
                if verified:
                    row.sl, row.tp = want_sl, want_tp
                pos = (await s.execute(select(TradePosition).where(
                    TradePosition.account_id == leg.account.id,
                    TradePosition.position_ticket == o.position))).scalar_one_or_none()
                if pos and verified:
                    pos.sl, pos.tp = want_sl, want_tp
                await s.commit()
            if not verified and (want_sl or want_tp):
                await risk_event("protection_unverified", f"{o.request.tag}: broker-side SL/TP could not be verified",
                                 "critical", account_id=leg.account.id, trade_group_id=group_id)
                await notify("protection_unverified", f"{o.request.tag}: SL/TP not confirmed at broker",
                             "Group-level monitoring remains active. Check the position.", severity="critical")

    async def _ensure_protection(self, o: LegOutcome, sl: Decimal | None, tp: Decimal | None) -> bool:
        gw = self.accounts.gateway(o.leg.account.id)
        tol = o.leg.spec.tick_size if o.leg.spec else D(0)

        def matches(p) -> bool:
            ok_sl = (sl is None) or (p.sl is not None and abs(p.sl - sl) <= tol)
            ok_tp = (tp is None) or (p.tp is not None and abs(p.tp - tp) <= tol)
            return ok_sl and ok_tp

        for attempt in range(3):
            try:
                pos = next((p for p in await gw.positions(o.request.symbol) if p.ticket == o.position), None)
                if pos is None:
                    return True  # already closed (e.g. TP/SL hit instantly); nothing left to protect
                if matches(pos):
                    return True
                if sl is not None and o.leg.spec:
                    sl = round_to_tick(sl, o.leg.spec)
                res = await gw.modify_position(pos.ticket, sl, tp)
                if res.retcode == Retcode.DONE:
                    continue
            except GatewayError:
                pass
            await asyncio.sleep(0.2 * (attempt + 1))
        return False

    # ================================================================== failure handling
    async def _handle_unmatched(self, group_id: int, code: str, outcomes: list[LegOutcome], policy: str) -> TradeGroup:
        summary = ", ".join(f"{o.leg.label}={o.status.value}({o.filled}/{o.leg.volume})" for o in outcomes)
        unknown = [o for o in outcomes if o.status == FillStatus.UNKNOWN]
        await risk_event("unmatched_exposure", f"{code}: unmatched execution {summary}", "critical",
                         trade_group_id=group_id, data={"policy": policy})
        await notify("partial_execution", f"{code}: UNMATCHED EXPOSURE", f"{summary}. Policy: {policy}", severity="critical")
        await self.state.block(f"group:{code}", f"Unmatched exposure in {code}")
        await self._set_group(group_id, status="Partially Executed", status_reason=summary)

        if unknown:
            await self._set_group(group_id, status="Reconciliation Required",
                                  status_reason=f"Execution status unknown for {', '.join(o.leg.label for o in unknown)}; "
                                                f"broker unreachable. Manual reconciliation required. {summary}")
            return await self._get_group(group_id)

        if policy == "retry_failed":
            ok = await self._retry_failed_legs(group_id, code, outcomes)
            if ok:
                await self.state.unblock(f"group:{code}")
                await self._verify_protection(group_id, outcomes, True)
                return await self._set_group(group_id, status="Active", opened_at=utcnow(),
                                             status_reason="Recovered by retrying failed leg(s)")
            policy = "close_unmatched"
        if policy == "close_unmatched":
            closed_all = await self.close_group(group_id, "Unmatched exposure — flattening group", final_status="Failed")
            g = await self._get_group(group_id)
            if closed_all:
                await self.state.unblock(f"group:{code}")
                await notify("unmatched_resolved", f"{code}: unmatched exposure closed",
                             "All executed legs were closed and confirmed by the broker.", severity="warning")
            return g
        # block_only: leave positions, require manual intervention
        return await self._set_group(group_id, status="Reconciliation Required",
                                     status_reason=f"Manual intervention required (policy block_only). {summary}")

    async def _retry_failed_legs(self, group_id: int, code: str, outcomes: list[LegOutcome]) -> bool:
        since = min(o.req_wall for o in outcomes) - timedelta(seconds=5)
        for o in outcomes:
            if o.status != FillStatus.REJECTED:
                continue
            # Confirm again that no position exists for this leg (original or previous retry)
            for tag in (o.request.tag, o.request.tag + "R"):
                st, *_ = await self.reconcile_leg(o.leg.account.id, tag, since, o.request.symbol)
                if st != FillStatus.REJECTED:
                    await exec_log("retry_aborted", f"{tag}: broker shows existing/unknown position, not retrying",
                                   group_id, level="warning")
                    return False
            retry_req = OrderRequest(**{**o.request.__dict__, "tag": o.request.tag + "R"})
            async with session_factory()() as s:
                row = TradeOrder(trade_group_id=group_id, account_id=o.leg.account.id, leg_label=o.leg.label,
                                 purpose="retry", tag=retry_req.tag, broker_symbol=retry_req.symbol,
                                 side=o.leg.side.value, requested_volume=o.leg.volume, sl=retry_req.sl,
                                 tp=retry_req.tp, status="pending", requested_price=retry_req.price)
                s.add(row)
                await s.commit()
                rid = row.id
            [r] = await self._dispatch([(o.leg, retry_req, rid)])
            await self._resolve(r, since)
            await self._persist_outcomes(group_id, [r])
            if r.status != FillStatus.FILLED:
                return False
            o.status, o.filled, o.price, o.position, o.order_id, o.request = (
                r.status, r.filled, r.price, r.position, r.order_id, r.request)
        return True

    async def _get_group(self, group_id: int) -> TradeGroup:
        async with session_factory()() as s:
            return await s.get(TradeGroup, group_id)

    # ================================================================== closing
    async def close_position_confirmed(self, account_id: int, ticket: int, volume: Decimal | None, tag: str,
                                       group_id: int | None = None) -> tuple[bool, str]:
        """Close and confirm with the broker. Returns (confirmed_closed, message)."""
        gw = self.accounts.gateway(account_id)
        try:
            before = next((p for p in await gw.positions() if p.ticket == ticket), None)
        except GatewayError as exc:
            return False, f"broker unreachable: {exc}"
        if before is None:
            return True, "already closed at broker"
        req_wall, t0 = utcnow(), time.perf_counter()
        try:
            res = await asyncio.wait_for(gw.close_position(ticket, volume, tag[:31], self.magic,
                                                           get_settings().default_deviation_points),
                                         get_settings().order_timeout_seconds)
        except (asyncio.TimeoutError, GatewayError) as exc:
            res = OrderResult(Retcode.LOCAL_TIMEOUT, f"close status unknown ({type(exc).__name__})")
        latency = round((time.perf_counter() - t0) * 1000, 3)
        # Confirm against broker state regardless of the response
        confirmed = False
        for _ in range(get_settings().reconcile_attempts):
            try:
                after = next((p for p in await gw.positions() if p.ticket == ticket), None)
                target_left = (before.volume - volume) if volume else D(0)
                confirmed = after is None if not volume or target_left <= 0 else (after is not None and after.volume <= target_left)
                if confirmed or res.retcode in Retcode.DEFINITIVE_REJECT:
                    break
            except GatewayError:
                pass
            await asyncio.sleep(get_settings().reconcile_delay_seconds)
        if group_id:
            async with session_factory()() as s:
                s.add(TradeOrder(trade_group_id=group_id, account_id=account_id, leg_label="X", purpose="close",
                                 tag=tag[:31], broker_symbol=before.symbol, side=before.side.opposite.value,
                                 requested_volume=volume or before.volume,
                                 filled_volume=(volume or before.volume) if confirmed else D(0),
                                 executed_price=res.price, position_ticket=ticket, deal_ticket=res.deal,
                                 request_ts=req_wall, response_ts=utcnow(), latency_ms=latency, retcode=res.retcode,
                                 broker_comment=res.comment, status="filled" if confirmed else "unknown"))
                await s.commit()
        msg = "closed (broker confirmed)" if confirmed else f"NOT confirmed: {res.comment}"
        await exec_log("close_position", f"account {account_id} ticket {ticket}: {msg}", group_id, account_id,
                       level="info" if confirmed else "critical", data={"latency_ms": latency, "retcode": res.retcode})
        return confirmed, msg

    async def close_group(self, group_id: int, reason: str, final_status: str = "Closed") -> bool:
        async with self.group_lock(group_id):
            g = await self._get_group(group_id)
            if g.status in TERMINAL:
                return True
            await self._set_group(group_id, status="Closing", status_reason=reason)
            await exec_log("group_closing", f"{g.group_code}: {reason}", group_id)
            async with session_factory()() as s:
                legs = (await s.execute(select(TradeOrder).where(
                    TradeOrder.trade_group_id == group_id, TradeOrder.purpose.in_(["open", "retry"]),
                    TradeOrder.position_ticket.is_not(None)))).scalars().all()
            results = await asyncio.gather(*(self.close_position_confirmed(
                o.account_id, o.position_ticket, None, f"{o.tag}X", group_id) for o in legs))
            all_ok = all(ok for ok, _ in results)
            if all_ok:
                await self.finalize_group(group_id, final_status, reason)
            else:
                failed = [f"{o.leg_label}: {msg}" for o, (ok, msg) in zip(legs, results) if not ok]
                await self._set_group(group_id, status="Reconciliation Required",
                                      status_reason=f"{reason}. Close not confirmed: {'; '.join(failed)}")
                await risk_event("close_unconfirmed", f"{g.group_code}: close not confirmed — {'; '.join(failed)}",
                                 "critical", trade_group_id=group_id)
                await notify("close_failed", f"{g.group_code}: close NOT confirmed", "; ".join(failed), severity="critical")
                await self.state.block(f"group:{g.group_code}", f"Remaining exposure in {g.group_code}")
            return all_ok

    async def finalize_group(self, group_id: int, status: str, reason: str) -> None:
        """Compute realized P&L from broker deals and mark the group terminal."""
        realized = D(0)
        async with session_factory()() as s:
            legs = (await s.execute(select(TradeOrder).where(
                TradeOrder.trade_group_id == group_id, TradeOrder.purpose.in_(["open", "retry"]),
                TradeOrder.position_ticket.is_not(None)))).scalars().all()
            for o in legs:
                try:
                    deals = await self.accounts.gateway(o.account_id).deals_by_position(o.position_ticket)
                except (GatewayError, KeyError):
                    continue
                for d in deals:
                    realized += d.profit + d.commission + d.swap + d.fee
                    exists = (await s.execute(select(TradeDeal.id).where(
                        TradeDeal.account_id == o.account_id, TradeDeal.deal_ticket == d.ticket))).first()
                    if not exists:
                        s.add(TradeDeal(account_id=o.account_id, trade_group_id=group_id, deal_ticket=d.ticket,
                                        order_ticket=d.order, position_ticket=d.position, symbol=d.symbol,
                                        side=d.side.value, entry=d.entry, volume=d.volume, price=d.price,
                                        profit=d.profit, commission=d.commission, swap=d.swap, fee=d.fee,
                                        comment=d.comment[:64], time=d.time))
                pos = (await s.execute(select(TradePosition).where(
                    TradePosition.account_id == o.account_id,
                    TradePosition.position_ticket == o.position_ticket))).scalar_one_or_none()
                if pos:
                    pos.status, pos.closed_at = "closed", utcnow()
                    pos.realized_pnl = sum((d.profit + d.commission + d.swap + d.fee for d in deals), D(0))
            await s.commit()
        g = await self._set_group(group_id, status=status, status_reason=reason, closed_at=utcnow(), realized_pnl=realized)
        await self.state.unblock(f"group:{g.group_code}")
        await notify("trade_group_closed", f"{g.group_code} {status.lower()}",
                     f"{reason}. Realized net P&L: {realized:.2f} (after commission/swap; may differ from threshold).")

    # ================================================================== position actions
    async def modify(self, account_id: int, ticket: int, sl: Decimal | None, tp: Decimal | None) -> OrderResult:
        gw = self.accounts.gateway(account_id)
        pos = next((p for p in await gw.positions() if p.ticket == ticket), None)
        if pos is None:
            raise ExecutionRejected("Position not found at broker")
        spec = await self.accounts.symbol_spec(account_id, pos.symbol)
        sl = round_to_tick(sl, spec) if sl is not None else None
        tp = round_to_tick(tp, spec) if tp is not None else None
        res = await gw.modify_position(ticket, sl, tp)
        if res.retcode == Retcode.DONE:
            async with session_factory()() as s:
                tp_row = (await s.execute(select(TradePosition).where(
                    TradePosition.account_id == account_id, TradePosition.position_ticket == ticket))).scalar_one_or_none()
                if tp_row:
                    tp_row.sl, tp_row.tp = sl, tp
                    await s.commit()
        return res

    async def is_managed(self, account_id: int, ticket: int) -> bool:
        gw = self.accounts.gateway(account_id)
        pos = next((p for p in await gw.positions() if p.ticket == ticket), None)
        return bool(pos and pos.magic == self.magic)

    async def group_for_position(self, account_id: int, ticket: int) -> int | None:
        async with session_factory()() as s:
            return (await s.execute(select(TradePosition.trade_group_id).where(
                TradePosition.account_id == account_id, TradePosition.position_ticket == ticket))).scalar_one_or_none()

    # ================================================================== emergency
    async def close_all_managed(self, reason: str) -> list[dict]:
        results: list[dict] = []
        async with session_factory()() as s:
            open_groups = (await s.execute(select(TradeGroup.id).where(TradeGroup.status.in_(OPEN_STATUSES)))).scalars().all()
        group_ok = await asyncio.gather(*(self.close_group(gid, reason) for gid in open_groups))
        for gid, ok in zip(open_groups, group_ok):
            g = await self._get_group(gid)
            results.append({"trade_group": g.group_code, "confirmed_closed": ok, "status": g.status})
        # Managed positions not linked to a group (e.g. orphans found during recovery)
        for acct_id, rt in list(self.accounts.runtimes.items()):
            try:
                positions = await rt.gateway.positions()
            except GatewayError as exc:
                results.append({"account_id": acct_id, "confirmed_closed": False, "error": str(exc)})
                continue
            for p in positions:
                if p.magic == self.magic:  # second attempt for group legs that failed, plus orphans
                    gid = await self.group_for_position(acct_id, p.ticket)
                    ok, msg = await self.close_position_confirmed(acct_id, p.ticket, None, "DT-EMERGENCY", gid)
                    results.append({"account_id": acct_id, "ticket": p.ticket, "confirmed_closed": ok, "message": msg})
        # Groups whose legs were closed on the retry pass: reconcile to finalize them from broker state.
        for r in results:
            if r.get("trade_group") and not r["confirmed_closed"]:
                async with session_factory()() as s:
                    g = (await s.execute(select(TradeGroup).where(TradeGroup.group_code == r["trade_group"]))).scalar_one()
                if await self._recover_group(g) == "closed":
                    r["confirmed_closed"], r["status"] = True, "Closed (confirmed on retry)"
        return results

    async def kill_switch(self, user_id: int | None) -> dict:
        st = self.state.state
        st.kill_switch, st.paused = True, True
        await self.state.save(user_id)
        await notify("emergency_stop", "EMERGENCY KILL SWITCH ACTIVATED",
                     "New orders blocked; closing all application-managed positions.", severity="critical")
        await risk_event("kill_switch", "Emergency kill switch activated", "critical")
        results = await self.close_all_managed("Emergency kill switch")
        unconfirmed = [r for r in results if not r.get("confirmed_closed")]
        return {"pending_orders_cancelled": 0,
                "note": "DualTrade only places market orders; no managed pending orders exist to cancel.",
                "results": results, "all_confirmed": not unconfirmed}

    # ================================================================== recovery
    async def recover(self) -> dict:
        """Startup reconciliation. New trades stay blocked until this finishes cleanly."""
        st = self.state.state
        st.recovering = True
        report: dict = {"groups": [], "orphans": [], "unreachable": []}
        async with session_factory()() as s:
            accts = (await s.execute(select(MT5Account).where(MT5Account.removed_at.is_(None)))).scalars().all()
        await asyncio.gather(*(self.accounts.connect(a) for a in accts))
        unreachable_ids = [a.id for a in accts if self.accounts.runtimes.get(a.id) and
                           self.accounts.runtimes[a.id].status != "connected"]
        report["unreachable"] = unreachable_ids
        # Recompute these every start. A worker that is simply offline must not keep
        # freezing the whole platform after the open trades are gone.
        st.blocks.pop("recovery", None)
        for key in [k for k in st.blocks if k.startswith("group:")]:
            st.blocks.pop(key, None)
        async with session_factory()() as s:
            groups = (await s.execute(select(TradeGroup).where(TradeGroup.status.notin_(TERMINAL)))).scalars().all()
        known: set[tuple[int, int]] = set()
        for g in groups:
            res = await self._recover_group(g)
            report["groups"].append({"group": g.group_code, "result": res})
        async with session_factory()() as s:
            for o in (await s.execute(select(TradeOrder).where(TradeOrder.position_ticket.is_not(None)))).scalars():
                known.add((o.account_id, o.position_ticket))
        for acct_id, rt in self.accounts.runtimes.items():
            if rt.status != "connected":
                continue
            for p in await rt.gateway.positions():
                if p.magic == self.magic and (acct_id, p.ticket) not in known:
                    report["orphans"].append({"account_id": acct_id, "ticket": p.ticket, "comment": p.comment})
        if report["orphans"]:
            await self.state.block("orphans", f"{len(report['orphans'])} managed position(s) not linked to a trade group")
            await risk_event("orphan_positions", "Managed positions found without a trade group", "critical",
                             data={"orphans": report["orphans"]})
        else:
            await self.state.unblock("orphans")
        risky: list[str] = []
        if unreachable_ids:
            async with session_factory()() as s:
                risky = list((await s.execute(
                    select(TradeGroup.group_code)
                    .join(TradeOrder, TradeOrder.trade_group_id == TradeGroup.id)
                    .where(TradeOrder.account_id.in_(unreachable_ids),
                           TradeGroup.status.notin_(TERMINAL))
                    .distinct()
                )).scalars().all())
        if risky:
            await self.state.block(
                "recovery",
                "Open trades on accounts this server cannot reach: " + ", ".join(risky)
                + ". Reconnect those workers before new orders.")
        else:
            await self.state.unblock("recovery")
        st.recovering = False
        await self.state.save()
        await exec_log("recovery_complete", json.dumps(report, default=str)[:4000])
        return report

    async def _recover_group(self, g: TradeGroup) -> str:
        async with session_factory()() as s:
            orders = (await s.execute(select(TradeOrder).where(TradeOrder.trade_group_id == g.id,
                                                               TradeOrder.purpose.in_(["open", "retry"])))).scalars().all()
        since = g.created_at - timedelta(minutes=1)
        if since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)
        exposures: list[tuple[TradeOrder, bool]] = []
        for o in orders:
            if o.account_id not in self.accounts.runtimes or self.accounts.runtimes[o.account_id].status != "connected":
                await self._set_group(g.id, status="Reconciliation Required",
                                      status_reason="Account unreachable during recovery")
                await self.state.block(f"group:{g.group_code}", f"{g.group_code} could not be reconciled")
                return "account unreachable"
            if o.status in ("pending", "unknown"):
                st, filled, price, pos, deal = await self.reconcile_leg(o.account_id, o.tag, since, o.broker_symbol)
                async with session_factory()() as s:
                    row = await s.get(TradeOrder, o.id)
                    row.status = ("filled" if filled >= row.requested_volume else "partial") if st == FillStatus.FILLED else st.value
                    row.filled_volume, row.executed_price, row.position_ticket, row.deal_ticket = filled, price, pos, deal
                    await s.commit()
                    o = row
            if o.position_ticket:
                open_now = any(p.ticket == o.position_ticket for p in await self.accounts.gateway(o.account_id).positions())
                exposures.append((o, open_now))
        open_legs = [o for o, is_open in exposures if is_open]
        if not open_legs:
            if exposures:
                await self.finalize_group(g.id, "Closed", "Positions closed at broker (found during recovery)")
                return "closed"
            await self._set_group(g.id, status="Failed", status_reason="Interrupted before execution (recovery)")
            return "failed"
        all_filled = len(orders) > 0 and all(o.status == "filled" for o in orders) and len(open_legs) == len(orders)
        if all_filled:
            await self._set_group(g.id, status="Active", status_reason="Recovered after restart")
            return "active"
        await self._set_group(g.id, status="Reconciliation Required",
                              status_reason="Unbalanced exposure found during recovery")
        await self.state.block(f"group:{g.group_code}", f"Unbalanced exposure in {g.group_code}")
        await risk_event("recovery_unmatched", f"{g.group_code}: unbalanced exposure after restart", "critical",
                         trade_group_id=g.id)
        return "reconciliation required"


state_store = StateStore()
engine = ExecutionEngine(manager, state_store)
