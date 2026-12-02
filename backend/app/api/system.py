from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, client_ip, require
from app.config import get_settings
from app.db import get_session
from app.engine.execution import engine
from app.engine.manager import manager
from app.models import (
    ApplicationSetting,
    AuditLog,
    ExecutionLog,
    MT5Account,
    Notification,
    TradeGroup,
    User,
    WorkerHealthStatus,
)
from app.schemas import LiveModeIn
from app.security.auth import verify_password, verify_totp
from app.security.crypto import get_cipher
from app.security.rbac import Perm
from app.services.events import hub
from app.services.notify import audit, notify

router = APIRouter(prefix="/api", tags=["system"])
LIVE_PHRASE = "ENABLE LIVE TRADING"


# ---------------------------------------------------------------- emergency controls
@router.get("/emergency/state")
async def trading_state(u: CurrentUser = Depends(require(Perm.VIEW))):
    return engine.state.state.public()


@router.post("/emergency/pause")
async def pause(request: Request, u: CurrentUser = Depends(require(Perm.EMERGENCY))):
    engine.state.state.paused = True
    await engine.state.save(u.id)
    await audit("trading_paused", u.id, ip=client_ip(request))
    await notify("emergency_stop", "Trading paused", f"by {u.user.email}; existing positions remain monitored",
                 severity="warning")
    hub.publish("trading_state", engine.state.state.public())
    return engine.state.state.public()


@router.post("/emergency/resume")
async def resume(request: Request, u: CurrentUser = Depends(require(Perm.EMERGENCY)),
                 db: AsyncSession = Depends(get_session)):
    problems = []
    for aid, rt in manager.runtimes.items():
        if rt.want_connected and not rt.healthy():
            problems.append(f"account {aid} not healthy ({rt.status})")
    pending = (await db.execute(select(TradeGroup.group_code).where(
        TradeGroup.status == "Reconciliation Required"))).scalars().all()
    if pending:
        problems.append(f"groups require reconciliation: {', '.join(pending)}")
    if engine.state.state.kill_switch and not u.can(Perm.RISK_MANAGE):
        problems.append("kill switch can only be reset by a risk manager/admin")
    if problems:
        raise HTTPException(409, {"errors": problems})
    st = engine.state.state
    st.paused = False
    st.kill_switch = False
    st.blocks.pop("daily_loss", None)
    await engine.state.save(u.id)
    await audit("trading_resumed", u.id, ip=client_ip(request))
    hub.publish("trading_state", st.public())
    return st.public()


@router.post("/emergency/close-all")
async def close_all(request: Request, u: CurrentUser = Depends(require(Perm.EMERGENCY))):
    await audit("close_all_managed", u.id, ip=client_ip(request))
    results = await engine.close_all_managed(f"Close all managed positions by {u.user.email}")
    return {"results": results, "all_confirmed": all(r.get("confirmed_closed") for r in results)}


@router.post("/emergency/kill")
async def kill(request: Request, u: CurrentUser = Depends(require(Perm.EMERGENCY))):
    await audit("kill_switch", u.id, ip=client_ip(request))
    res = await engine.kill_switch(u.id)
    hub.publish("trading_state", engine.state.state.public())
    return res


@router.post("/emergency/unblock/{key}")
async def unblock(key: str, request: Request, u: CurrentUser = Depends(require(Perm.RISK_MANAGE))):
    await engine.state.unblock(key)
    await audit("trading_unblocked", u.id, data={"key": key}, ip=client_ip(request))
    return engine.state.state.public()


# ---------------------------------------------------------------- operating mode
@router.post("/system/mode")
async def set_mode(body: LiveModeIn, request: Request, u: CurrentUser = Depends(require(Perm.LIVE_MODE_ACTIVATE)),
                   db: AsyncSession = Depends(get_session)):
    user = await db.get(User, u.id)
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(403, "Password confirmation failed")
    if body.enable:
        if body.confirmation_phrase != LIVE_PHRASE:
            raise HTTPException(400, f'Type "{LIVE_PHRASE}" to confirm')
        if not user.totp_enabled:
            raise HTTPException(403, "Two-factor authentication must be enabled to activate Live Mode")
        if not verify_totp(get_cipher().decrypt(user.totp_secret_enc, f"totp:{user.id}"), body.totp_code or ""):
            raise HTTPException(403, "Invalid authentication code")
        open_groups = (await db.execute(select(TradeGroup.id).where(TradeGroup.status.in_(
            ["Active", "Executing", "Closing", "Partially Executed", "Reconciliation Required"])))).first()
        if open_groups:
            raise HTTPException(409, "Close all demo trade groups before switching mode")
    st = engine.state.state
    st.mode = "live" if body.enable else "demo"
    st.paused = True  # require an explicit resume after any mode change
    await engine.state.save(u.id)
    await audit("mode_changed", u.id, data={"mode": st.mode}, ip=client_ip(request))
    await notify("mode_changed", f"Operating mode set to {st.mode.upper()}", f"by {user.email}. Trading paused; "
                 "resume explicitly after verification.", severity="critical" if body.enable else "warning")
    hub.publish("trading_state", st.public())
    return st.public()


# ---------------------------------------------------------------- health & logs
@router.get("/system/health")
async def health(u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(WorkerHealthStatus))).scalars().all()
    accts = {a.id: a.display_name for a in (await db.execute(select(MT5Account))).scalars()}
    return {
        "server_time_utc": datetime.now(timezone.utc), "environment": get_settings().environment,
        "workers_on_app_host": get_settings().workers_on_app_host,
        "worker_public_host": get_settings().worker_public_host or None,
        "public_origin": get_settings().public_origin or None,
        "trading_state": engine.state.state.public(), "websocket_clients": hub.subscriber_count,
        "workers": [{**manager.public(rt), "account_name": accts.get(aid)} for aid, rt in manager.runtimes.items()],
        "persisted": [{"account_id": r.account_id, "status": r.status, "last_heartbeat_at": r.last_heartbeat_at,
                       "latency_ms": r.latency_ms} for r in rows],
    }


@router.get("/logs/execution")
async def execution_logs(group_id: int | None = None, limit: int = 300, u: CurrentUser = Depends(require(Perm.LOGS_VIEW)),
                         db: AsyncSession = Depends(get_session)):
    q = select(ExecutionLog).order_by(ExecutionLog.id.desc()).limit(min(limit, 2000))
    if group_id:
        q = q.where(ExecutionLog.trade_group_id == group_id)
    return [{"id": r.id, "trade_group_id": r.trade_group_id, "account_id": r.account_id, "level": r.level,
             "event": r.event, "message": r.message, "data": r.data, "created_at": r.created_at}
            for r in (await db.execute(q)).scalars()]


@router.get("/logs/audit")
async def audit_logs(limit: int = 300, u: CurrentUser = Depends(require(Perm.USERS_MANAGE)),
                     db: AsyncSession = Depends(get_session)):
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 2000))
    return [{"id": r.id, "user_id": r.user_id, "action": r.action, "entity": r.entity, "entity_id": r.entity_id,
             "ip": r.ip, "data": r.data, "created_at": r.created_at} for r in (await db.execute(q)).scalars()]


# ---------------------------------------------------------------- notifications
@router.get("/notifications")
async def notifications(limit: int = 100, u: CurrentUser = Depends(require(Perm.VIEW)),
                        db: AsyncSession = Depends(get_session)):
    q = select(Notification).where((Notification.user_id.is_(None)) | (Notification.user_id == u.id)) \
        .order_by(Notification.id.desc()).limit(min(limit, 500))
    return [{"id": n.id, "type": n.type, "severity": n.severity, "title": n.title, "body": n.body,
             "read": n.read_at is not None, "delivery": n.delivery, "created_at": n.created_at}
            for n in (await db.execute(q)).scalars()]


@router.post("/notifications/read-all")
async def read_all(u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    now = datetime.now(timezone.utc)
    for n in (await db.execute(select(Notification).where(Notification.read_at.is_(None)))).scalars():
        n.read_at = now
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- application settings
EDITABLE_SETTINGS = {"display_timezone", "notification_channels", "monitor_interval_ms", "company_name"}


@router.get("/settings")
async def get_app_settings(u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(ApplicationSetting))).scalars().all()
    data = {r.key: r.value for r in rows if r.key in EDITABLE_SETTINGS}
    data.setdefault("display_timezone", get_settings().display_timezone)
    return data


@router.put("/settings")
async def put_app_settings(body: dict, request: Request, u: CurrentUser = Depends(require(Perm.SETTINGS_MANAGE)),
                           db: AsyncSession = Depends(get_session)):
    for k, v in body.items():
        if k not in EDITABLE_SETTINGS:
            raise HTTPException(400, f"Setting {k} is not editable")
        row = await db.get(ApplicationSetting, k)
        if row:
            row.value, row.updated_by, row.updated_at = v, u.id, datetime.now(timezone.utc)
        else:
            db.add(ApplicationSetting(key=k, value=v, updated_by=u.id))
    await db.commit()
    await audit("settings_updated", u.id, data=body, ip=client_ip(request))
    return {"ok": True}
