from __future__ import annotations

import re
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, client_ip, require
from app.config import get_settings
from app.db import get_session
from app.engine.execution import engine
from app.engine.manager import manager
from app.gateway.base import GatewayError
from app.gateway.remote import RemoteWorkerGateway
from app.models import AccountGroup, AccountGroupMember, MT5Account, SymbolMapping
from app.schemas import AccountIn, AccountOut, AccountUpdate, CheckWorkerIn, SymbolMappingIn
from app.security.crypto import get_cipher
from app.security.rbac import Perm
from app.services.notify import audit

router = APIRouter(prefix="/api/accounts", tags=["accounts"])

_PORT_RE = re.compile(r":(\d+)(?:/|$)")
_SCHEME_RE = re.compile(r"^[a-zA-Z][\w+.-]*://")


def _parse_worker_public_host(raw: str) -> str:
    """Hostname only from DT_WORKER_PUBLIC_HOST (IP/hostname, host:port, or URL)."""
    stripped = (raw or "").strip()
    if not stripped:
        return "127.0.0.1"
    if _SCHEME_RE.match(stripped):
        parsed = urlparse(stripped)
        if parsed.hostname:
            return parsed.hostname
        return "127.0.0.1"
    # Without a scheme, urlparse treats "host:port" as a path, not netloc.
    token = stripped.split("/")[0].split("?")[0]
    parsed = urlparse(f"http://{token}")
    if parsed.hostname:
        return parsed.hostname
    # Unusual bare values (no scheme and no parseable netloc)
    if ":" in token and not token.startswith("["):
        host, _, port = token.rpartition(":")
        if port.isdigit():
            return host or "127.0.0.1"
    return token or "127.0.0.1"


def _worker_base_host() -> str:
    s = get_settings()
    if s.workers_on_app_host:
        return "127.0.0.1"
    return _parse_worker_public_host(s.worker_public_host)


def _default_worker_url(port: int) -> str:
    return f"http://{_worker_base_host()}:{port}"


def _suggest_worker_port(urls: list[str | None]) -> int:
    used = set()
    for u in urls:
        if not u:
            continue
        m = _PORT_RE.search(u)
        if m:
            used.add(int(m.group(1)))
    port = 9101
    while port in used and port < 9199:
        port += 1
    return port


def _worker_setup_payload(worker_url: str, worker_secret: str, generated: bool) -> dict:
    parsed = urlparse(worker_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 9101
    remote = not get_settings().workers_on_app_host
    bind = "0.0.0.0" if remote else host
    ps = (
        f'cd "$env:USERPROFILE\\Desktop\\dualtrade-ai\\worker"\n'
        f'.\\start_local_worker.ps1 -Port {port} -Secret "{worker_secret}" -HostAddress {bind}'
    )
    bash = (
        f'cd ~/Desktop/dualtrade-ai/worker\n'
        f'export DT_WORKER_SECRET=\'{worker_secret}\'\n'
        f'python -m dualtrade_worker.server --host {bind} --port {port}'
    )
    if remote:
        wh = _worker_base_host()
        if wh != "127.0.0.1":
            note = (
                f"Workers run on the Windows MT5 server ({wh}), not on this web server. "
                f"On that Windows machine: install MT5, run the PowerShell command below (one worker per account/port). "
                f"Worker URL for this account: {_default_worker_url(port)}. "
                f"For shared demo without MT5, use Demo Account A/B (simulator) and click Connect."
            )
        else:
            note = (
                f"Set DT_WORKER_PUBLIC_HOST to your Windows MT5 server IP on this deployment. "
                f"Until then, do not use 127.0.0.1 — it points at this Linux server, not MT5. "
                f"Use Demo Account A/B for buy/sell tests, or add live accounts after the Windows host is configured."
            )
    else:
        note = "Run this command on this PC, wait until it says the worker is listening, then click Connect."
    return {
        "worker_url": worker_url,
        "worker_secret": worker_secret,
        "generated": generated,
        "host": host,
        "port": port,
        "workers_on_app_host": not remote,
        "worker_public_host": (get_settings().worker_public_host or None),
        "start_command_powershell": ps,
        "start_command_bash": bash,
        "health_url": f"{worker_url.rstrip('/')}/healthz",
        "note": note,
    }


def _pw_aad(a: MT5Account) -> str:
    return f"mt5:{a.login}:{a.server}"


def _out(a: MT5Account) -> dict:
    data = AccountOut.model_validate(a).model_dump()
    rt = manager.runtimes.get(a.id)
    data["live"] = manager.public(rt) if rt else {"status": "disconnected", "healthy": False}
    return data


async def _get(db: AsyncSession, account_id: int) -> MT5Account:
    a = await db.get(MT5Account, account_id)
    if not a or a.removed_at:
        raise HTTPException(404, "Account not found")
    return a


@router.get("")
async def list_accounts(u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(MT5Account).where(MT5Account.removed_at.is_(None)).order_by(MT5Account.id))).scalars()
    return [_out(a) for a in rows]


@router.get("/worker-bootstrap")
async def worker_bootstrap(u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)),
                           db: AsyncSession = Depends(get_session)):
    """Suggest next worker port + a fresh secret for in-app account creation."""
    urls = (await db.execute(select(MT5Account.worker_url).where(MT5Account.removed_at.is_(None)))).scalars().all()
    port = _suggest_worker_port(list(urls))
    secret = secrets.token_urlsafe(32)
    return _worker_setup_payload(_default_worker_url(port), secret, generated=True)


@router.post("/check-worker")
async def check_worker(body: CheckWorkerIn, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE))):
    """Probe worker /healthz and optionally signed /rpc health with the account secret."""
    base = body.worker_url.rstrip("/")
    out: dict = {"worker_url": base, "reachable": False, "healthz": None, "rpc_ok": None, "error": None}
    host = (urlparse(base).hostname or "").lower()
    if not get_settings().workers_on_app_host and host in {"127.0.0.1", "localhost", "::1"}:
        wh = _worker_base_host()
        hint = f" Set WORKER_PUBLIC_HOST / use http://{wh}:PORT" if wh != "127.0.0.1" else (
            " Configure DT_WORKER_PUBLIC_HOST on the server to your Windows MT5 host IP.")
        out["error"] = ("127.0.0.1 is the Linux app server, not the Windows MT5 worker." + hint
                        + " Or use Demo Account A/B (simulator).")
        return out
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{base}/healthz")
            out["reachable"] = resp.status_code == 200
            out["healthz"] = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"status": resp.status_code}
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"healthz failed: {type(exc).__name__}"
        return out
    if body.worker_secret:
        gw = RemoteWorkerGateway(0, base, body.worker_secret, timeout=3.0, verify_tls=False)
        try:
            h = await gw.health()
            out["rpc_ok"] = True
            out["rpc_health"] = h.to_dict()
        except GatewayError as exc:
            out["rpc_ok"] = False
            out["error"] = f"RPC auth/health failed: {exc}"
        finally:
            await gw.client.aclose()
    return out


@router.post("", status_code=201)
async def add_account(body: AccountIn, request: Request, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)),
                      db: AsyncSession = Depends(get_session)):
    if body.connector == "simulator" and body.is_live:
        raise HTTPException(422, "Simulator accounts cannot be marked as live")

    generated_secret = False
    plain_secret = body.worker_secret
    worker_url = body.worker_url
    if body.connector == "mt5_worker":
        if not worker_url:
            urls = (await db.execute(select(MT5Account.worker_url).where(MT5Account.removed_at.is_(None)))).scalars().all()
            worker_url = _default_worker_url(_suggest_worker_port(list(urls)))
        if not plain_secret:
            plain_secret = secrets.token_urlsafe(32)
            generated_secret = True
        if len(plain_secret) < 24:
            raise HTTPException(422, "Worker secret must be at least 24 characters")

    cipher = get_cipher()
    payload = body.model_dump(exclude={"password", "worker_secret", "group_id", "auto_connect", "acknowledge_hedging"})
    payload["worker_url"] = worker_url
    a = MT5Account(**payload)
    if body.acknowledge_hedging:
        a.hedging_terms_acknowledged = True
    a.password_enc = cipher.encrypt(body.password, f"mt5:{body.login}:{body.server}")
    db.add(a)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, "This login/server combination already exists") from None
    if plain_secret:
        a.worker_secret_enc = cipher.encrypt(plain_secret, f"worker:{a.id}")
    if body.group_id:
        db.add(AccountGroupMember(group_id=body.group_id, account_id=a.id))
    await db.commit()
    await audit("account_added", u.id, "mt5_account", a.id, client_ip(request),
                {"login": a.login, "server": a.server, "is_live": a.is_live,
                 "connector": a.connector, "auto_connect": body.auto_connect})

    result = _out(a)
    if body.connector == "mt5_worker" and plain_secret and worker_url:
        result["worker_setup"] = _worker_setup_payload(worker_url, plain_secret, generated_secret)

    if body.auto_connect:
        rt = await manager.connect(a)
        result["live"] = manager.public(rt)
        result["connect_ok"] = rt.status == "connected"
        result["connect_error"] = rt.error
    return result


@router.get("/{account_id}")
async def get_account(account_id: int, u: CurrentUser = Depends(require(Perm.VIEW)),
                      db: AsyncSession = Depends(get_session)):
    return _out(await _get(db, account_id))


@router.patch("/{account_id}")
async def update_account(account_id: int, body: AccountUpdate, request: Request,
                         u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)), db: AsyncSession = Depends(get_session)):
    a = await _get(db, account_id)
    data = body.model_dump(exclude_unset=True)
    cipher = get_cipher()
    password = data.pop("password", None)
    secret = data.pop("worker_secret", None)
    old_pw = cipher.decrypt(a.password_enc, _pw_aad(a)) if password is None and ("server" in data) else None
    for k, v in data.items():
        setattr(a, k, v)
    if password is not None or old_pw is not None:
        a.password_enc = cipher.encrypt(password or old_pw, _pw_aad(a))
    if secret:
        a.worker_secret_enc = cipher.encrypt(secret, f"worker:{a.id}")
    await db.commit()
    changed = sorted(set(data) | ({"password"} if password else set()) | ({"worker_secret"} if secret else set()))
    await audit("account_updated", u.id, "mt5_account", a.id, client_ip(request), {"fields": changed})
    if {"password", "server", "worker_url", "worker_secret"} & set(changed):
        await manager.unload(a.id)
    return _out(a)


@router.delete("/{account_id}")
async def remove_account(account_id: int, request: Request, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)),
                         db: AsyncSession = Depends(get_session)):
    a = await _get(db, account_id)
    rt = manager.runtimes.get(a.id)
    if rt and any(p.magic == engine.magic for p in rt.positions):
        raise HTTPException(409, "Account has open application-managed positions; close them first")
    await manager.unload(a.id)
    a.removed_at = datetime.now(timezone.utc)
    a.trading_enabled = False
    await db.commit()
    await audit("account_removed", u.id, "mt5_account", a.id, client_ip(request))
    return {"ok": True}


@router.post("/{account_id}/connect")
async def connect(account_id: int, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)),
                  db: AsyncSession = Depends(get_session)):
    a = await _get(db, account_id)
    rt = await manager.connect(a)
    if rt.status != "connected":
        raise HTTPException(502, f"Connection failed: {rt.error}")
    return manager.public(rt)


@router.post("/{account_id}/reconnect")
async def reconnect(account_id: int, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)),
                    db: AsyncSession = Depends(get_session)):
    a = await _get(db, account_id)
    await manager.disconnect(a.id)
    await manager.unload(a.id)
    rt = await manager.connect(a)
    return manager.public(rt)


@router.post("/{account_id}/disconnect")
async def disconnect(account_id: int, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)),
                     db: AsyncSession = Depends(get_session)):
    a = await _get(db, account_id)
    await manager.disconnect(a.id)
    return {"ok": True}


@router.post("/{account_id}/test")
async def test_connection(account_id: int, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)),
                          db: AsyncSession = Depends(get_session)):
    a = await _get(db, account_id)
    rt = manager.runtimes.get(a.id) or await manager.load(a)
    t0 = time.perf_counter()
    try:
        if rt.status != "connected":
            rt = await manager.connect(a)
        h = await rt.gateway.health()
        info = await rt.gateway.account_info()
    except (GatewayError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": h.connected, "trade_allowed": h.trade_allowed and info.trade_allowed,
            "round_trip_ms": round((time.perf_counter() - t0) * 1000, 2), "currency": info.currency,
            "leverage": info.leverage, "server": info.server}


# ------------------------------------------------------------------ symbol mappings
mapping_router = APIRouter(prefix="/api/symbol-mappings", tags=["accounts"])


@mapping_router.get("")
async def list_mappings(u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(SymbolMapping).order_by(SymbolMapping.instrument))).scalars()
    return [{"id": m.id, "instrument": m.instrument, "account_id": m.account_id, "broker_symbol": m.broker_symbol,
             "validated": m.validated, "validated_at": m.validated_at, "spec": m.spec_snapshot} for m in rows]


@mapping_router.post("", status_code=201)
async def upsert_mapping(body: SymbolMappingIn, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)),
                         db: AsyncSession = Depends(get_session)):
    m = (await db.execute(select(SymbolMapping).where(SymbolMapping.account_id == body.account_id,
                                                      SymbolMapping.instrument == body.instrument))).scalar_one_or_none()
    if m is None:
        m = SymbolMapping(account_id=body.account_id, instrument=body.instrument.upper())
        db.add(m)
    m.broker_symbol, m.validated, m.validated_at = body.broker_symbol, False, None
    await db.commit()
    return {"id": m.id, "validated": False, "message": "Mapping saved. Validate contract specifications before trading."}


@mapping_router.post("/{mapping_id}/validate")
async def validate_mapping(mapping_id: int, reference_account_id: int | None = None,
                           u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)), db: AsyncSession = Depends(get_session)):
    """Validate a broker symbol's contract spec, optionally against a reference account's symbol."""
    m = await db.get(SymbolMapping, mapping_id)
    if not m:
        raise HTTPException(404, "Mapping not found")
    try:
        spec = await manager.symbol_spec(m.account_id, m.broker_symbol, max_age=0)
    except (KeyError, GatewayError, ValueError) as exc:
        raise HTTPException(400, f"Cannot read symbol from broker: {exc}") from None
    issues = []
    if reference_account_id:
        ref_symbol = await manager.broker_symbol(reference_account_id, m.instrument) if reference_account_id != m.account_id else m.broker_symbol
        ref = await manager.symbol_spec(reference_account_id, ref_symbol, max_age=0)
        if ref.contract_size != spec.contract_size:
            issues.append(f"contract size differs ({spec.contract_size} vs {ref.contract_size})")
        if ref.currency_profit != spec.currency_profit:
            issues.append(f"profit currency differs ({spec.currency_profit} vs {ref.currency_profit})")
        if ref.currency_base != spec.currency_base:
            issues.append(f"base asset differs ({spec.currency_base} vs {ref.currency_base})")
    if issues:
        return {"validated": False, "issues": issues, "spec": spec.to_dict()}
    m.validated, m.validated_at = True, datetime.now(timezone.utc)
    m.contract_size, m.spec_snapshot = spec.contract_size, spec.to_dict()
    await db.commit()
    return {"validated": True, "spec": spec.to_dict()}


# ------------------------------------------------------------------ account groups
group_router = APIRouter(prefix="/api/account-groups", tags=["accounts"])


@group_router.get("")
async def list_groups(u: CurrentUser = Depends(require(Perm.VIEW)), db: AsyncSession = Depends(get_session)):
    groups = (await db.execute(select(AccountGroup))).scalars().all()
    members = (await db.execute(select(AccountGroupMember))).scalars().all()
    return [{"id": g.id, "name": g.name, "description": g.description,
             "members": [{"account_id": m.account_id, "leg_label": m.leg_label} for m in members if m.group_id == g.id]}
            for g in groups]


@group_router.post("", status_code=201)
async def create_group(body: dict, u: CurrentUser = Depends(require(Perm.ACCOUNTS_MANAGE)),
                       db: AsyncSession = Depends(get_session)):
    g = AccountGroup(name=str(body["name"])[:128], description=body.get("description"))
    db.add(g)
    await db.flush()
    for i, m in enumerate(body.get("members", [])):
        db.add(AccountGroupMember(group_id=g.id, account_id=int(m["account_id"]),
                                  leg_label=str(m.get("leg_label") or chr(65 + i))[:3]))
    await db.commit()
    return {"id": g.id}
