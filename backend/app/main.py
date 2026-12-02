from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import ENCODERS_BY_TYPE
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from app.api import accounts, admin, auth, system, trading
from app.api.deps import resolve_token
from app.config import get_settings
from app.db import create_all, init_engine, session_factory
from app.engine.execution import engine
from app.engine.manager import manager
from app.engine.monitor import GroupMonitor
from app.engine.trailing import trailing_manager
from app.models import Role, User
from app.security.auth import hash_password
from app.security.crypto import get_cipher
from app.security.rbac import RoleName
from app.services.events import dumps, hub

# Financial values are serialized as exact decimal strings, never binary floats.
ENCODERS_BY_TYPE[Decimal] = str
# Timestamps are UTC; always emit an explicit offset so clients never treat them as local time.
ENCODERS_BY_TYPE[datetime] = lambda d: (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("dualtrade")
monitor = GroupMonitor(engine)


async def bootstrap() -> None:
    s = get_settings()
    async with session_factory()() as db:
        for r in RoleName:
            if not (await db.execute(select(Role).where(Role.name == r.value))).scalar_one_or_none():
                db.add(Role(name=r.value, description=r.value.replace("_", " ").title()))
        await db.commit()
        n = (await db.execute(select(func.count(User.id)))).scalar_one()
        if n == 0 and s.bootstrap_admin_email and s.bootstrap_admin_password:
            role = (await db.execute(select(Role).where(Role.name == RoleName.SUPER_ADMIN.value))).scalar_one()
            db.add(User(email=s.bootstrap_admin_email.lower(), full_name="Super Admin",
                        password_hash=hash_password(s.bootstrap_admin_password), role_id=role.id))
            await db.commit()
            log.info("bootstrap super admin created")


async def startup(start_background: bool = True) -> None:
    s = get_settings()
    if s.is_production and ("CHANGE" in s.jwt_secret.upper() or len(s.jwt_secret) < 48):
        raise RuntimeError("Refusing to start: set a strong DT_JWT_SECRET (48+ chars) in production")
    get_cipher()  # fail fast: production refuses to run without DT_CREDENTIAL_ENCRYPTION_KEY
    init_engine()
    if os.getenv("DT_AUTO_CREATE_TABLES", "false").lower() == "true":
        await create_all()
    await bootstrap()
    await engine.state.load()
    if s.auto_seed_demo and engine.state.state.mode == "demo":
        from app.api.admin import ensure_demo_accounts
        async with session_factory()() as db:
            await ensure_demo_accounts(db)
    await engine.recover()  # reconcile broker positions BEFORE enabling new trades
    if s.auto_connect_simulator and engine.state.state.mode == "demo":
        from app.api.admin import auto_connect_simulator_accounts
        async with session_factory()() as db:
            await auto_connect_simulator_accounts(db)
    if start_background:
        manager.start()
        monitor.start()
        trailing_manager.start()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await startup(start_background=os.getenv("DT_DISABLE_BACKGROUND", "false").lower() != "true")
    yield
    await monitor.stop()
    await manager.stop()


app = FastAPI(title="DualTrade AI API", version="1.0.0", lifespan=lifespan,
              description="Multi-account MT5 reverse execution platform. Execution is deterministic; "
                          "simultaneous fills are not guaranteed.")
_settings = get_settings()
_cors = list(_settings.cors_origins)
if _settings.public_origin and _settings.public_origin not in _cors:
    _cors.append(_settings.public_origin)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors,
    allow_origin_regex=r"https://.*\.(ngrok-free\.dev|ngrok-free\.app|ngrok\.io)$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    if get_settings().is_production and get_settings().https_enabled:
        resp.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return resp


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(x) for x in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
    # never echo submitted values (could contain passwords)
    return JSONResponse(status_code=422, content={"detail": {"errors": [f"{e['field']}: {e['message']}" for e in errors]}})


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.error("unhandled error on %s: %s", request.url.path, type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


for r in (auth.router, accounts.router, accounts.mapping_router, accounts.group_router, trading.router,
          system.router, admin.router, admin.demo):
    app.include_router(r)


@app.get("/api/health", tags=["system"])
async def liveness():
    s = get_settings()
    can, reason = engine.state.state.can_open_new_trades()
    return {"ok": True, "recovering": engine.state.state.recovering, "can_trade": can,
            "block_reason": reason, "workers_on_app_host": s.workers_on_app_host,
            "worker_public_host": s.worker_public_host or None,
            "https": s.https_enabled, "public_origin": s.public_origin or None}


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4401)
        return
    try:
        async with session_factory()() as db:
            await resolve_token(token, db, touch=False)
    except Exception:  # noqa: BLE001
        await websocket.close(code=4401)
        return
    await websocket.accept()
    q = hub.subscribe()

    async def snapshots():
        while True:
            await websocket.send_text(dumps({
                "topic": "snapshot", "data": {
                    "accounts": [manager.public(rt) for rt in manager.runtimes.values()],
                    "totals": manager.totals(), "state": engine.state.state.public()}}))
            await asyncio.sleep(1)

    async def events():
        while True:
            await websocket.send_text(await q.get())

    async def receiver():
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text('{"topic":"pong"}')

    tasks = [asyncio.create_task(c()) for c in (snapshots, events, receiver)]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for t in done:
            exc = t.exception()
            if exc and not isinstance(exc, WebSocketDisconnect):
                log.debug("ws closed: %s", type(exc).__name__)
    finally:
        for t in tasks:
            t.cancel()
        hub.unsubscribe(q)
