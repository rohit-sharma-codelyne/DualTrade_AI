from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, client_ip, rate_limit, require
from app.db import get_session, session_factory
from app.engine import risk as risk_mod
from app.engine.execution import DuplicateRequest, ExecutionRejected, engine
from app.engine.manager import manager
from app.gateway.base import GatewayError, Retcode
from app.models import MT5Account, RiskEvent, RiskSettings, TradeGroup, TradeOrder, TradePosition
from app.schemas import (
    ClosePositionIn,
    CloseSelectedIn,
    ExecuteTradeIn,
    ModifyPositionIn,
    QuickTradeIn,
    RiskSettingsIn,
    TrailingIn,
)
from app.security.rbac import Perm
from app.services.notify import audit

router = APIRouter(prefix="/api", tags=["trading"])


def group_out(g: TradeGroup, legs: list[TradeOrder] | None = None) -> dict:
    legs = legs if legs is not None else list(g.orders)
    opens = [o for o in legs if o.purpose in ("open", "retry") and o.filled_volume > 0]
    buy = sum((o.filled_volume for o in opens if o.side == "BUY"), Decimal(0))
    sell = sum((o.filled_volume for o in opens if o.side == "SELL"), Decimal(0))
    return {
        "id": g.id, "group_code": g.group_code, "mode": g.mode, "instrument": g.instrument, "status": g.status,
        "status_reason": g.status_reason, "is_live": g.is_live, "accounts": len({o.account_id for o in legs}),
        "total_buy": buy, "total_sell": sell, "net_exposure": buy - sell, "floating_pnl": g.floating_pnl,
        "realized_pnl": g.realized_pnl, "exec_time_diff_ms": g.exec_time_diff_ms,
        "combined_target": g.combined_target, "combined_max_loss": g.combined_max_loss,
        "close_remaining_leg": g.close_remaining_leg, "unmatched_policy": g.unmatched_policy,
        "max_floating_profit": g.max_floating_profit, "max_floating_loss": g.max_floating_loss,
        "created_at": g.created_at, "opened_at": g.opened_at, "closed_at": g.closed_at,
        "orders": [{
            "id": o.id, "leg": o.leg_label, "purpose": o.purpose, "account_id": o.account_id, "tag": o.tag,
            "symbol": o.broker_symbol, "side": o.side, "requested_volume": o.requested_volume,
            "filled_volume": o.filled_volume, "requested_price": o.requested_price, "executed_price": o.executed_price,
            "sl": o.sl, "tp": o.tp, "order_ticket": o.order_ticket, "deal_ticket": o.deal_ticket,
            "position_ticket": o.position_ticket, "request_ts": o.request_ts, "response_ts": o.response_ts,
            "latency_ms": o.latency_ms, "slippage_points": o.slippage_points, "retcode": o.retcode,
            "retcode_text": Retcode.TEXT.get(o.retcode or 0, o.broker_comment), "status": o.status,
            "protection_verified": o.protection_verified} for o in legs],
    }


async def _load_group(db: AsyncSession, code: str) -> TradeGroup:
    g = (await db.execute(select(TradeGroup).where(TradeGroup.group_code == code))).scalar_one_or_none()
    if not g:
        raise HTTPException(404, "Trade group not found")
    return g


# ---------------------------------------------------------------- market data
@router.get("/market/quote")
async def quote(account_id: int, instrument: str = "XAUUSD", u: CurrentUser = Depends(require(Perm.VIEW))):
    try:
        sym = await manager.broker_symbol(account_id, instrument)
        t = await manager.gateway(account_id).tick(sym)
        spec = await manager.symbol_spec(account_id, sym)
    except (KeyError, GatewayError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"account_id": account_id, "symbol": sym, "bid": t.bid, "ask": t.ask, "time": t.time,
            "spread_points": int((t.ask - t.bid) / spec.point), "digits": spec.digits,
            "volume_min": spec.volume_min, "volume_max": spec.volume_max, "volume_step": spec.volume_step}


# ---------------------------------------------------------------- trade execution
@router.post("/trade/preview")
async def preview(body: ExecuteTradeIn, u: CurrentUser = Depends(require(Perm.TRADE_EXECUTE))):
    try:
        return await engine.preview(body)
    except ExecutionRejected as exc:
        raise HTTPException(400, {"errors": exc.errors}) from None


@router.post("/trade/quick/preview")
async def quick_preview(body: QuickTradeIn, u: CurrentUser = Depends(require(Perm.TRADE_EXECUTE))):
    try:
        return await engine.preview(await engine.quick_to_execute(body))
    except ExecutionRejected as exc:
        raise HTTPException(400, {"errors": exc.errors}) from None


async def _run(req: ExecuteTradeIn, u: CurrentUser, key: str | None, request: Request):
    if not key or len(key) < 8:
        raise HTTPException(400, "Idempotency-Key header (min 8 chars) is required")
    try:
        g = await engine.execute(req, u.id, key)
    except DuplicateRequest as exc:
        raise HTTPException(409, str(exc)) from None
    except ExecutionRejected as exc:
        raise HTTPException(422, {"errors": exc.errors, "group_code": exc.group_code}) from None
    await audit("trade_executed", u.id, "trade_group", g.group_code, client_ip(request),
                {"status": g.status, "mode": engine.state.state.mode})
    async with session_factory()() as s:
        g = await s.get(TradeGroup, g.id)
        return group_out(g)


@router.post("/trade/execute", dependencies=[Depends(rate_limit("trade", 30))])
async def execute(body: ExecuteTradeIn, request: Request, idempotency_key: str | None = Header(default=None),
                  u: CurrentUser = Depends(require(Perm.TRADE_EXECUTE))):
    return await _run(body, u, idempotency_key, request)


@router.post("/trade/quick", dependencies=[Depends(rate_limit("trade", 30))])
async def quick(body: QuickTradeIn, request: Request, idempotency_key: str | None = Header(default=None),
                u: CurrentUser = Depends(require(Perm.TRADE_EXECUTE))):
    try:
        req = await engine.quick_to_execute(body)
    except ExecutionRejected as exc:
        raise HTTPException(400, {"errors": exc.errors}) from None
    return await _run(req, u, idempotency_key, request)


# ---------------------------------------------------------------- positions
@router.get("/positions")
async def live_positions(u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    accts = {a.id: a for a in (await db.execute(select(MT5Account))).scalars()}
    links = {(p.account_id, p.position_ticket): p for p in
             (await db.execute(select(TradePosition).where(TradePosition.status == "open"))).scalars()}
    codes = {g.id: g.group_code for g in (await db.execute(select(TradeGroup))).scalars()}
    now = datetime.now(timezone.utc)
    out = []
    for aid, rt in manager.runtimes.items():
        a = accts.get(aid)
        for p in rt.positions:
            link = links.get((aid, p.ticket))
            managed = p.magic == engine.magic
            est_net = p.profit + p.swap + p.commission * 2
            out.append({
                "trade_group": codes.get(link.trade_group_id) if link and link.trade_group_id else None,
                "leg": link.leg_label if link else None, "account_id": aid,
                "account_name": a.display_name if a else str(aid), "broker": a.broker_name if a else None,
                "ticket": p.ticket, "symbol": p.symbol, "side": p.side.value, "volume": p.volume,
                "entry_price": p.price_open, "current_price": p.price_current, "tp": p.tp, "sl": p.sl,
                "floating_pnl": p.profit, "commission": p.commission, "swap": p.swap, "est_net_pnl": est_net,
                "open_time": p.time, "duration_seconds": int((now - p.time).total_seconds()),
                "managed": managed, "status": "open", "comment": p.comment})
    return out


async def _guard_external(account_id: int, ticket: int, allow_external: bool, u: CurrentUser) -> None:
    if account_id not in manager.runtimes:
        raise HTTPException(400, "Account not connected")
    if not await engine.is_managed(account_id, ticket):
        if not (allow_external and u.can(Perm.EXTERNAL_POSITIONS_MANAGE)):
            raise HTTPException(403, "External position: explicit authorization (positions.external.manage) required")


@router.post("/positions/close")
async def close_position(body: ClosePositionIn, request: Request, u: CurrentUser = Depends(require(Perm.TRADE_CLOSE))):
    await _guard_external(body.account_id, body.ticket, body.allow_external, u)
    gid = await engine.group_for_position(body.account_id, body.ticket)
    ok, msg = await engine.close_position_confirmed(body.account_id, body.ticket, body.volume, "DT-MANUAL", gid)
    await audit("position_close", u.id, "position", body.ticket, client_ip(request), {"confirmed": ok})
    return {"confirmed_closed": ok, "message": msg}


@router.post("/positions/close-selected")
async def close_selected(body: CloseSelectedIn, request: Request, u: CurrentUser = Depends(require(Perm.TRADE_CLOSE))):
    results = []
    for p in body.positions:
        try:
            await _guard_external(p.account_id, p.ticket, p.allow_external, u)
        except HTTPException as exc:
            results.append({"ticket": p.ticket, "confirmed_closed": False, "message": exc.detail})
            continue
        gid = await engine.group_for_position(p.account_id, p.ticket)
        ok, msg = await engine.close_position_confirmed(p.account_id, p.ticket, p.volume, "DT-MANUAL", gid)
        results.append({"ticket": p.ticket, "confirmed_closed": ok, "message": msg})
    await audit("positions_close_selected", u.id, data={"count": len(results)}, ip=client_ip(request))
    return results


@router.post("/positions/modify")
async def modify_position(body: ModifyPositionIn, request: Request, u: CurrentUser = Depends(require(Perm.TRADE_MODIFY))):
    await _guard_external(body.account_id, body.ticket, body.allow_external, u)
    try:
        res = await engine.modify(body.account_id, body.ticket, body.sl, body.tp)
    except ExecutionRejected as exc:
        raise HTTPException(400, str(exc)) from None
    await audit("position_modify", u.id, "position", body.ticket, client_ip(request),
                {"sl": str(body.sl), "tp": str(body.tp), "retcode": res.retcode})
    if res.retcode != Retcode.DONE:
        raise HTTPException(400, f"Broker rejected modification: {Retcode.TEXT.get(res.retcode, res.comment)}")
    return {"ok": True}


@router.post("/positions/breakeven")
async def breakeven(body: ClosePositionIn, request: Request, u: CurrentUser = Depends(require(Perm.TRADE_MODIFY))):
    await _guard_external(body.account_id, body.ticket, body.allow_external, u)
    pos = next((p for p in manager.runtime(body.account_id).positions if p.ticket == body.ticket), None)
    if not pos:
        raise HTTPException(404, "Position not found")
    res = await engine.modify(body.account_id, body.ticket, pos.price_open, pos.tp)
    if res.retcode != Retcode.DONE:
        raise HTTPException(400, f"Broker rejected break-even: {Retcode.TEXT.get(res.retcode, res.comment)} "
                                 "(price may be too close to entry)")
    return {"ok": True, "sl": pos.price_open}


@router.post("/positions/trailing")
async def trailing(body: TrailingIn, u: CurrentUser = Depends(require(Perm.TRADE_MODIFY))):
    await _guard_external(body.account_id, body.ticket, False, u)
    from app.engine.trailing import trailing_manager
    trailing_manager.enable(body.account_id, body.ticket, body.distance_points, body.step_points)
    return {"ok": True, "note": "Trailing stop is maintained server-side by modifying the broker SL."}


@router.delete("/positions/trailing/{account_id}/{ticket}")
async def trailing_off(account_id: int, ticket: int, u: CurrentUser = Depends(require(Perm.TRADE_MODIFY))):
    from app.engine.trailing import trailing_manager
    trailing_manager.disable(account_id, ticket)
    return {"ok": True}


# ---------------------------------------------------------------- trade groups
@router.get("/groups")
async def list_groups(status: str | None = None, limit: int = 100, u: CurrentUser = Depends(require(Perm.VIEW)),
                      db: AsyncSession = Depends(get_session)):
    q = select(TradeGroup).order_by(TradeGroup.id.desc()).limit(min(limit, 500))
    if status:
        q = q.where(TradeGroup.status == status)
    return [group_out(g) for g in (await db.execute(q)).scalars()]


@router.get("/groups/{code}")
async def get_group(code: str, u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    return group_out(await _load_group(db, code))


@router.post("/groups/{code}/close")
async def close_group(code: str, request: Request, u: CurrentUser = Depends(require(Perm.TRADE_CLOSE)),
                      db: AsyncSession = Depends(get_session)):
    g = await _load_group(db, code)
    ok = await engine.close_group(g.id, f"Closed manually by {u.user.email}")
    await audit("group_close", u.id, "trade_group", code, client_ip(request), {"confirmed": ok})
    async with session_factory()() as s:
        return {"confirmed_closed": ok, "group": group_out(await s.get(TradeGroup, g.id))}


@router.post("/groups/{code}/reconcile")
async def reconcile_group(code: str, request: Request, u: CurrentUser = Depends(require(Perm.TRADE_CLOSE)),
                          db: AsyncSession = Depends(get_session)):
    g = await _load_group(db, code)
    result = await engine._recover_group(g)
    await audit("group_reconcile", u.id, "trade_group", code, client_ip(request), {"result": result})
    if result in ("active", "closed", "failed"):
        await engine.state.unblock(f"group:{code}")
    return {"result": result}


@router.patch("/groups/{code}")
async def update_group_targets(code: str, body: dict, u: CurrentUser = Depends(require(Perm.TRADE_MODIFY)),
                               db: AsyncSession = Depends(get_session)):
    g = await _load_group(db, code)
    for k in ("combined_target", "combined_max_loss"):
        if k in body:
            setattr(g, k, Decimal(str(body[k])) if body[k] is not None else None)
    if "close_remaining_leg" in body:
        g.close_remaining_leg = bool(body["close_remaining_leg"])
    await db.commit()
    return group_out(g)


# ---------------------------------------------------------------- P&L
@router.get("/pnl/combined")
async def combined_pnl(u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    per_account = []
    commission = swap = Decimal(0)
    for aid, rt in manager.runtimes.items():
        fl = sum((p.profit for p in rt.positions), Decimal(0))
        c = sum((p.commission for p in rt.positions), Decimal(0))
        sw = sum((p.swap for p in rt.positions), Decimal(0))
        commission += c
        swap += sw
        per_account.append({"account_id": aid, "floating": fl, "commission": c, "swap": sw,
                            "currency": rt.snapshot.currency if rt.snapshot else None})
    day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    realized_today = await risk_mod.realized_since(day_start)
    realized_all = await risk_mod.realized_since(datetime(1970, 1, 1, tzinfo=timezone.utc))
    floating = sum((a["floating"] for a in per_account), Decimal(0))
    groups = (await db.execute(select(TradeGroup))).scalars().all()
    mfp = max((g.max_floating_profit for g in groups if g.max_floating_profit is not None), default=None)
    mfl = min((g.max_floating_loss for g in groups if g.max_floating_loss is not None), default=None)
    return {"per_account": per_account, "combined_floating": floating, "combined_realized_today": realized_today,
            "combined_realized_total": realized_all, "combined_net": floating + swap + commission + realized_today,
            "total_commission_open": commission, "total_swap_open": swap, "total_costs_open": commission + swap,
            "max_floating_profit": mfp, "max_floating_loss": mfl,
            "note": "Realized P&L may differ from configured thresholds due to slippage, spreads and broker charges."}


# ---------------------------------------------------------------- risk
@router.get("/risk/settings")
async def get_risk(u: CurrentUser = Depends(require(Perm.VIEW))):
    rs = await risk_mod.load_risk_settings()
    return {c.name: getattr(rs, c.name) for c in RiskSettings.__table__.columns}


@router.put("/risk/settings")
async def put_risk(body: RiskSettingsIn, request: Request, u: CurrentUser = Depends(require(Perm.RISK_MANAGE)),
                   db: AsyncSession = Depends(get_session)):
    rs = await db.get(RiskSettings, 1) or RiskSettings(id=1)
    db.add(rs)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(rs, k, v)
    rs.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await audit("risk_settings_updated", u.id, "risk_settings", 1, client_ip(request),
                {k: str(v) for k, v in changes.items()})
    return {c.name: getattr(rs, c.name) for c in RiskSettings.__table__.columns}


@router.get("/risk/events")
async def risk_events(limit: int = 200, u: CurrentUser = Depends(require(Perm.VIEW)),
                      db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(RiskEvent).order_by(RiskEvent.id.desc()).limit(min(limit, 1000)))).scalars()
    return [{"id": r.id, "type": r.type, "severity": r.severity, "message": r.message, "account_id": r.account_id,
             "trade_group_id": r.trade_group_id, "created_at": r.created_at, "resolved_at": r.resolved_at} for r in rows]


@router.post("/risk/events/{event_id}/resolve")
async def resolve_event(event_id: int, u: CurrentUser = Depends(require(Perm.RISK_MANAGE)),
                        db: AsyncSession = Depends(get_session)):
    r = await db.get(RiskEvent, event_id)
    if not r:
        raise HTTPException(404, "Not found")
    r.resolved_at, r.resolved_by = datetime.now(timezone.utc), u.id
    await db.commit()
    return {"ok": True}
