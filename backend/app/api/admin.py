"""Users, templates, reports and demo-mode tooling."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, client_ip, require
from app.db import get_session
from app.engine.execution import engine
from app.engine.manager import manager
from app.gateway.simulator import REGISTRY, SimulatedGateway
from app.models import (
    EquitySnapshot,
    MT5Account,
    Role,
    TradeDeal,
    TradeGroup,
    TradeOrder,
    TradingTemplate,
    TradingTemplateAccount,
    User,
    UserPermission,
)
from app.schemas import TemplateIn, UserIn, UserUpdate
from app.security.auth import hash_password, validate_password_strength
from app.security.crypto import get_cipher
from app.security.rbac import Perm
from app.services.notify import audit

router = APIRouter(prefix="/api", tags=["admin"])
D = Decimal


# ---------------------------------------------------------------- users
def _uout(u: User) -> dict:
    return {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role.name, "is_active": u.is_active,
            "totp_enabled": u.totp_enabled, "timezone": u.timezone, "last_login_at": u.last_login_at,
            "created_at": u.created_at}


@router.get("/users")
async def list_users(u: CurrentUser = Depends(require(Perm.USERS_MANAGE)), db: AsyncSession = Depends(get_session)):
    return [_uout(x) for x in (await db.execute(select(User).order_by(User.id))).scalars()]


@router.post("/users", status_code=201)
async def create_user(body: UserIn, request: Request, u: CurrentUser = Depends(require(Perm.USERS_MANAGE)),
                      db: AsyncSession = Depends(get_session)):
    if body.role == "super_admin" and u.user.role.name != "super_admin":
        raise HTTPException(403, "Only a super admin can create super admins")
    try:
        validate_password_strength(body.password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    role = (await db.execute(select(Role).where(Role.name == body.role))).scalar_one()
    user = User(email=body.email.lower(), full_name=body.full_name, password_hash=hash_password(body.password),
                role_id=role.id)
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        raise HTTPException(409, "Email already exists") from None
    await db.refresh(user)
    await audit("user_created", u.id, "user", user.id, client_ip(request), {"role": body.role})
    return _uout(user)


@router.patch("/users/{user_id}")
async def update_user(user_id: int, body: UserUpdate, request: Request,
                      u: CurrentUser = Depends(require(Perm.USERS_MANAGE)), db: AsyncSession = Depends(get_session)):
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if (user.role.name == "super_admin" or body.role == "super_admin") and u.user.role.name != "super_admin":
        raise HTTPException(403, "Only a super admin can modify super admins")
    data = body.model_dump(exclude_unset=True)
    if "role" in data:
        user.role_id = (await db.execute(select(Role).where(Role.name == data.pop("role")))).scalar_one().id
    perms = data.pop("permissions", None)
    for k, v in data.items():
        setattr(user, k, v)
    if perms is not None:
        await db.execute(delete(UserPermission).where(UserPermission.user_id == user.id))
        for p, granted in perms.items():
            db.add(UserPermission(user_id=user.id, permission=p, granted=granted))
    await db.commit()
    await audit("user_updated", u.id, "user", user.id, client_ip(request), body.model_dump(exclude_unset=True))
    await db.refresh(user)
    return _uout(user)


# ---------------------------------------------------------------- templates
def _tout(t: TradingTemplate) -> dict:
    def prot(mode, value):
        return {"mode": mode, "value": value} if mode else None
    return {"id": t.id, "name": t.name, "symbol": t.symbol, "mode": t.mode, "tp": prot(t.tp_mode, t.tp_value),
            "sl": prot(t.sl_mode, t.sl_value), "combined_target": t.combined_target,
            "combined_max_loss": t.combined_max_loss, "max_spread_points": t.max_spread_points,
            "max_exec_delay_ms": t.max_exec_delay_ms, "close_remaining_leg": t.close_remaining_leg,
            "legs": [{"account_id": leg.account_id, "leg_label": leg.leg_label, "side": leg.side, "lot": leg.lot,
                      "tp": prot(leg.tp_mode, leg.tp_value), "sl": prot(leg.sl_mode, leg.sl_value),
                      "priority": leg.priority} for leg in t.legs]}


def _apply_template(t: TradingTemplate, body: TemplateIn) -> None:
    t.name, t.symbol, t.mode = body.name, body.symbol, body.mode
    t.tp_mode, t.tp_value = (body.tp.mode.value, body.tp.value) if body.tp else (None, None)
    t.sl_mode, t.sl_value = (body.sl.mode.value, body.sl.value) if body.sl else (None, None)
    t.combined_target, t.combined_max_loss = body.combined_target, body.combined_max_loss
    t.max_spread_points, t.max_exec_delay_ms = body.max_spread_points, body.max_exec_delay_ms
    t.close_remaining_leg = body.close_remaining_leg
    t.legs = [TradingTemplateAccount(
        account_id=leg.account_id, leg_label=leg.leg_label, side=leg.side.value, lot=leg.lot,
        tp_mode=leg.tp.mode.value if leg.tp else None, tp_value=leg.tp.value if leg.tp else None,
        sl_mode=leg.sl.mode.value if leg.sl else None, sl_value=leg.sl.value if leg.sl else None,
        priority=leg.priority) for leg in body.legs]


@router.get("/templates")
async def list_templates(u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    return [_tout(t) for t in (await db.execute(select(TradingTemplate).order_by(TradingTemplate.name))).scalars()]


@router.post("/templates", status_code=201)
async def create_template(body: TemplateIn, u: CurrentUser = Depends(require(Perm.TEMPLATES_MANAGE)),
                          db: AsyncSession = Depends(get_session)):
    t = TradingTemplate(created_by=u.id)
    _apply_template(t, body)
    db.add(t)
    try:
        await db.commit()
    except IntegrityError:
        raise HTTPException(409, "Template name already exists") from None
    await db.refresh(t)
    return _tout(t)


@router.put("/templates/{tid}")
async def update_template(tid: int, body: TemplateIn, u: CurrentUser = Depends(require(Perm.TEMPLATES_MANAGE)),
                          db: AsyncSession = Depends(get_session)):
    t = await db.get(TradingTemplate, tid)
    if not t:
        raise HTTPException(404, "Template not found")
    _apply_template(t, body)
    await db.commit()
    await db.refresh(t)
    return _tout(t)


@router.post("/templates/{tid}/duplicate", status_code=201)
async def duplicate_template(tid: int, u: CurrentUser = Depends(require(Perm.TEMPLATES_MANAGE)),
                             db: AsyncSession = Depends(get_session)):
    t = await db.get(TradingTemplate, tid)
    if not t:
        raise HTTPException(404, "Template not found")
    body = TemplateIn.model_validate({**_tout(t), "name": f"{t.name} (copy {datetime.now():%H%M%S})"})
    nt = TradingTemplate(created_by=u.id)
    _apply_template(nt, body)
    db.add(nt)
    await db.commit()
    await db.refresh(nt)
    return _tout(nt)


@router.delete("/templates/{tid}")
async def delete_template(tid: int, u: CurrentUser = Depends(require(Perm.TEMPLATES_MANAGE)),
                          db: AsyncSession = Depends(get_session)):
    t = await db.get(TradingTemplate, tid)
    if t:
        await db.delete(t)
        await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- reports
async def _report_rows(db: AsyncSession, start: datetime, end: datetime, account_id: int | None, symbol: str | None):
    q = select(TradeGroup).where(TradeGroup.created_at >= start, TradeGroup.created_at < end)
    if symbol:
        q = q.where(TradeGroup.instrument == symbol)
    groups = (await db.execute(q.order_by(TradeGroup.id))).scalars().all()
    if account_id:
        groups = [g for g in groups if any(o.account_id == account_id for o in g.orders)]
    return groups


def _parse_range(period: str, start: str | None, end: str | None) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    if start and end:
        return datetime.fromisoformat(start).replace(tzinfo=timezone.utc), datetime.fromisoformat(end).replace(tzinfo=timezone.utc)
    days = {"daily": 1, "weekly": 7, "monthly": 30, "yearly": 365}.get(period, 1)
    return now - timedelta(days=days), now + timedelta(seconds=1)


@router.get("/reports/summary")
async def report_summary(period: str = "daily", start: str | None = None, end: str | None = None,
                         account_id: int | None = None, symbol: str | None = None,
                         u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    s, e = _parse_range(period, start, end)
    groups = await _report_rows(db, s, e, account_id, symbol)
    closed = [g for g in groups if g.status == "Closed" and g.realized_pnl is not None]
    pnl = [g.realized_pnl for g in closed]
    wins = [p for p in pnl if p > 0]
    losses = [p for p in pnl if p <= 0]
    deals = (await db.execute(select(TradeDeal).where(TradeDeal.time >= s, TradeDeal.time < e))).scalars().all()
    if account_id:
        deals = [d for d in deals if d.account_id == account_id]
    orders = [o for g in groups for o in g.orders if o.purpose == "open" and o.latency_ms is not None]
    slips = [o.slippage_points for o in orders if o.slippage_points is not None]
    equity, peak, max_dd = D(0), D(0), D(0)
    for p in pnl:
        equity += p
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    by_day: dict[str, Decimal] = {}
    for g in closed:
        k = g.closed_at.date().isoformat()
        by_day[k] = by_day.get(k, D(0)) + g.realized_pnl
    by_account: dict[int, Decimal] = {}
    for d in deals:
        by_account[d.account_id] = by_account.get(d.account_id, D(0)) + d.profit + d.commission + d.swap + d.fee
    return {
        "range": {"start": s, "end": e}, "total_trades": len(groups), "closed_trades": len(closed),
        "winning_trades": len(wins), "losing_trades": len(losses),
        "win_rate": round(len(wins) / len(closed) * 100, 2) if closed else None,
        "gross_profit": sum(wins, D(0)), "gross_loss": sum(losses, D(0)), "net_profit": sum(pnl, D(0)),
        "commission": sum((d.commission for d in deals), D(0)), "swap": sum((d.swap for d in deals), D(0)),
        "avg_execution_latency_ms": round(sum(float(o.latency_ms) for o in orders) / len(orders), 2) if orders else None,
        "avg_exec_time_diff_ms": round(sum(float(g.exec_time_diff_ms) for g in groups if g.exec_time_diff_ms is not None)
                                       / max(1, sum(1 for g in groups if g.exec_time_diff_ms is not None)), 2),
        "avg_slippage_points": round(sum(float(x) for x in slips) / len(slips), 2) if slips else None,
        "max_drawdown": max_dd,
        "max_floating_loss": min((g.max_floating_loss for g in groups if g.max_floating_loss is not None), default=None),
        "failed_trades": sum(1 for g in groups if g.status == "Failed"),
        "unmatched_executions": sum(1 for g in groups if g.status in ("Reconciliation Required", "Partially Executed")
                                    or (g.status == "Failed" and g.status_reason and "Unmatched" in g.status_reason)),
        "daily_pnl": [{"date": k, "pnl": v} for k, v in sorted(by_day.items())],
        "account_pnl": [{"account_id": k, "pnl": v} for k, v in by_account.items()],
        "latency_series": [{"group": g.group_code, "diff_ms": g.exec_time_diff_ms} for g in groups if g.exec_time_diff_ms],
    }


@router.get("/reports/equity")
async def equity_curve(account_id: int | None = None, hours: int = 24, u: CurrentUser = Depends(require(Perm.VIEW)),
                       db: AsyncSession = Depends(get_session)):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    q = select(EquitySnapshot).where(EquitySnapshot.ts >= since).order_by(EquitySnapshot.ts)
    if account_id:
        q = q.where(EquitySnapshot.account_id == account_id)
    return [{"account_id": r.account_id, "equity": r.equity, "floating": r.floating, "ts": r.ts}
            for r in (await db.execute(q)).scalars()]


@router.get("/reports/export")
async def export(format: str = "csv", period: str = "monthly", start: str | None = None, end: str | None = None,
                 account_id: int | None = None, symbol: str | None = None,
                 u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    s, e = _parse_range(period, start, end)
    groups = await _report_rows(db, s, e, account_id, symbol)
    header = ["trade_group", "status", "instrument", "leg", "account_id", "side", "requested", "filled",
              "exec_price", "latency_ms", "slippage_pts", "group_realized_pnl", "exec_diff_ms", "created_utc"]
    rows = [[g.group_code, g.status, g.instrument, o.leg_label, o.account_id, o.side, o.requested_volume,
             o.filled_volume, o.executed_price, o.latency_ms, o.slippage_points, g.realized_pnl, g.exec_time_diff_ms,
             g.created_at.isoformat()] for g in groups for o in g.orders if o.purpose in ("open", "retry")]
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        w.writerows(rows)
        return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": f"attachment; filename=dualtrade_{stamp}.csv"})
    if format == "xlsx":
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Executions"
        ws.append(header)
        for r in rows:
            ws.append([float(x) if isinstance(x, Decimal) else x for x in r])
        out = io.BytesIO()
        wb.save(out)
        return StreamingResponse(iter([out.getvalue()]),
                                 media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 headers={"Content-Disposition": f"attachment; filename=dualtrade_{stamp}.xlsx"})
    if format == "pdf":
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
        from reportlab.lib.styles import getSampleStyleSheet
        out = io.BytesIO()
        doc = SimpleDocTemplate(out, pagesize=landscape(A4))
        short = [header[:12]] + [[str(x if x is not None else "") for x in r[:12]] for r in rows]
        t = Table(short, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b1220")),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 7),
                               ("GRID", (0, 0), (-1, -1), 0.25, colors.grey)]))
        doc.build([Paragraph(f"DualTrade AI — Execution Report ({s:%Y-%m-%d} to {e:%Y-%m-%d})",
                             getSampleStyleSheet()["Title"]), t])
        return StreamingResponse(iter([out.getvalue()]), media_type="application/pdf",
                                 headers={"Content-Disposition": f"attachment; filename=dualtrade_{stamp}.pdf"})
    raise HTTPException(400, "format must be csv, xlsx or pdf")


# ---------------------------------------------------------------- demo mode tooling
demo = APIRouter(prefix="/api/demo", tags=["demo"])


def _require_demo() -> None:
    if engine.state.state.mode != "demo":
        raise HTTPException(403, "Demo tooling is only available in Demo Mode")


async def ensure_demo_accounts(db: AsyncSession) -> list[MT5Account]:
    """Insert or restore the two built-in simulator accounts. Does not connect them."""
    cipher = get_cipher()
    created: list[MT5Account] = []
    for name, login, broker, server in (("Demo Account A", 5001001, "SimBroker Alpha", "SimAlpha-Demo"),
                                        ("Demo Account B", 7002002, "SimBroker Beta", "SimBeta-DemoB")):
        exists = (await db.execute(select(MT5Account).where(MT5Account.login == login,
                                                            MT5Account.server == server))).scalar_one_or_none()
        if exists:
            exists.removed_at = None
            exists.trading_enabled = True
            exists.hedging_terms_acknowledged = True
            created.append(exists)
            continue
        a = MT5Account(display_name=name, login=login, broker_name=broker, server=server, currency="USD",
                       is_live=False, connector="simulator", default_lot=D("0.10"),
                       hedging_terms_acknowledged=True, notes="Simulated demo account (no real funds)",
                       password_enc=cipher.encrypt("demo-password", f"mt5:{login}:{server}"))
        db.add(a)
        created.append(a)
    await db.commit()
    return created


async def auto_connect_simulator_accounts(db: AsyncSession) -> None:
    """Connect built-in simulator accounts after startup so testers need not click Connect."""
    rows = (await db.execute(select(MT5Account).where(
        MT5Account.removed_at.is_(None), MT5Account.connector == "simulator"))).scalars().all()
    for a in rows:
        rt = manager.runtimes.get(a.id)
        if not rt or rt.status != "connected":
            await manager.connect(a)


@demo.post("/seed")
async def seed_demo(u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)), db: AsyncSession = Depends(get_session)):
    _require_demo()
    created = await ensure_demo_accounts(db)
    for a in created:
        await manager.connect(a)
    return [{"id": a.id, "display_name": a.display_name} for a in created]


@demo.post("/fault")
async def inject_fault(account_id: int, fault: str, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE))):
    """Faults: reject:<retcode> | timeout_filled | timeout_rejected | unknown_filled | partial:<fraction> |
    disconnect | close_reject | close_timeout | market_closed | market_open"""
    _require_demo()
    gw = manager.gateway(account_id)
    if not isinstance(gw, SimulatedGateway):
        raise HTTPException(400, "Fault injection is only available for simulated accounts")
    if fault == "market_closed":
        gw.state.market_closed = True
    elif fault == "market_open":
        gw.state.market_closed = False
    else:
        gw.state.faults.append(fault)
    return {"ok": True, "queued_faults": list(gw.state.faults)}


@demo.post("/price")
async def set_price(instrument: str, price: str, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE))):
    _require_demo()
    REGISTRY.market.set_mid(instrument, price)
    return {"ok": True}


@demo.post("/freeze")
async def freeze(frozen: bool, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE))):
    _require_demo()
    REGISTRY.market.frozen = frozen
    return {"ok": True}


@demo.get("/orders/{group_code}")
async def demo_orders(group_code: str, u: CurrentUser = Depends(require(Perm.VIEW)),
                      db: AsyncSession = Depends(get_session)):
    g = (await db.execute(select(TradeGroup).where(TradeGroup.group_code == group_code))).scalar_one_or_none()
    if not g:
        raise HTTPException(404)
    return [{"tag": o.tag, "status": o.status} for o in (await db.execute(
        select(TradeOrder).where(TradeOrder.trade_group_id == g.id))).scalars()]
