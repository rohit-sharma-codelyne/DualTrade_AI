from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, client_ip, current_user, rate_limit
from app.config import get_settings
from app.db import get_session
from app.models import LoginHistory, PasswordResetToken, User, UserSession
from app.schemas import ChangePasswordIn, ForgotIn, LoginIn, ResetIn, TotpIn
from app.security.auth import (
    create_token,
    decode_token,
    hash_password,
    hash_reset_token,
    new_reset_token,
    new_session_id,
    new_totp_secret,
    totp_uri,
    validate_password_strength,
    verify_password,
    verify_totp,
)
from app.security.crypto import get_cipher
from app.services.notify import audit, send_email

router = APIRouter(prefix="/api/auth", tags=["auth"])
MAX_FAILED, LOCK_MINUTES = 5, 15


def _user_out(u: User, perms: set[str] | None = None) -> dict:
    return {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role.name, "timezone": u.timezone,
            "totp_enabled": u.totp_enabled, "permissions": sorted(perms) if perms is not None else None}


@router.post("/login", dependencies=[Depends(rate_limit("login", 10))])
async def login(body: LoginIn, request: Request, db: AsyncSession = Depends(get_session)):
    ip, ua = client_ip(request), request.headers.get("user-agent", "")[:500]
    user = (await db.execute(select(User).where(User.email == body.email.lower()))).scalar_one_or_none()
    now = datetime.now(timezone.utc)

    async def fail(reason: str, code: int = 401):
        db.add(LoginHistory(user_id=user.id if user else None, email=body.email.lower(), ip=ip, user_agent=ua,
                            success=False, reason=reason))
        await db.commit()
        raise HTTPException(code, "Invalid email or password" if code == 401 else reason)

    if user is None:
        verify_password(body.password, "$2b$12$" + "x" * 53)  # constant-ish timing
        await fail("unknown_user")
    locked = user.locked_until and (user.locked_until if user.locked_until.tzinfo else
                                    user.locked_until.replace(tzinfo=timezone.utc)) > now
    if locked:
        await fail("Account temporarily locked after repeated failures", 423)
    if not user.is_active:
        await fail("inactive")
    if not verify_password(body.password, user.password_hash):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED:
            user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
            user.failed_logins = 0
        await fail("bad_password")
    user.failed_logins = 0
    sid = new_session_id()
    db.add(UserSession(id=sid, user_id=user.id, ip=ip, user_agent=ua, mfa_passed=not user.totp_enabled))
    if user.totp_enabled:
        await db.commit()
        return {"mfa_required": True, "mfa_token": create_token(user.id, sid, kind="mfa", minutes=5)}
    user.last_login_at = now
    db.add(LoginHistory(user_id=user.id, email=user.email, ip=ip, user_agent=ua, success=True))
    await db.commit()
    return {"mfa_required": False, "access_token": create_token(user.id, sid), "token_type": "bearer",
            "user": _user_out(user)}


@router.post("/2fa/verify", dependencies=[Depends(rate_limit("mfa", 10))])
async def verify_mfa(body: TotpIn, request: Request, mfa_token: str, db: AsyncSession = Depends(get_session)):
    try:
        payload = decode_token(mfa_token)
    except jwt.PyJWTError:
        raise HTTPException(401, "MFA token expired") from None
    if payload.get("typ") != "mfa":
        raise HTTPException(401, "Invalid token")
    user = await db.get(User, int(payload["sub"]))
    sess = await db.get(UserSession, payload["sid"])
    if not user or not sess or sess.revoked_at:
        raise HTTPException(401, "Invalid session")
    secret = get_cipher().decrypt(user.totp_secret_enc, f"totp:{user.id}")
    ok = verify_totp(secret, body.code)
    db.add(LoginHistory(user_id=user.id, email=user.email, ip=client_ip(request),
                        user_agent=request.headers.get("user-agent", "")[:500], success=ok,
                        reason=None if ok else "bad_totp"))
    if not ok:
        await db.commit()
        raise HTTPException(401, "Invalid authentication code")
    sess.mfa_passed = True
    sess.last_seen_at = datetime.now(timezone.utc)
    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    return {"access_token": create_token(user.id, sess.id), "token_type": "bearer", "user": _user_out(user)}


@router.get("/me")
async def me(u: CurrentUser = Depends(current_user)):
    return {**_user_out(u.user, u.perms), "session_idle_timeout_minutes": get_settings().session_idle_timeout_minutes}


@router.post("/logout")
async def logout(u: CurrentUser = Depends(current_user), db: AsyncSession = Depends(get_session)):
    sess = await db.get(UserSession, u.session_id)
    sess.revoked_at = datetime.now(timezone.utc)
    await db.commit()
    return {"ok": True}


@router.get("/sessions")
async def sessions(u: CurrentUser = Depends(current_user), db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None))
                             .order_by(UserSession.created_at.desc()))).scalars().all()
    return [{"id": r.id[:8] + "…", "full_id": r.id, "ip": r.ip, "user_agent": r.user_agent,
             "created_at": r.created_at, "last_seen_at": r.last_seen_at, "current": r.id == u.session_id} for r in rows]


@router.delete("/sessions/{sid}")
async def revoke_session(sid: str, u: CurrentUser = Depends(current_user), db: AsyncSession = Depends(get_session)):
    sess = await db.get(UserSession, sid)
    if not sess or sess.user_id != u.id:
        raise HTTPException(404, "Session not found")
    sess.revoked_at = datetime.now(timezone.utc)
    await db.commit()
    return {"ok": True}


@router.get("/login-history")
async def login_history(u: CurrentUser = Depends(current_user), db: AsyncSession = Depends(get_session)):
    q = select(LoginHistory).order_by(LoginHistory.created_at.desc()).limit(200)
    if not u.can("users.manage"):
        q = q.where(LoginHistory.user_id == u.id)
    return [{"email": r.email, "ip": r.ip, "user_agent": r.user_agent, "success": r.success, "reason": r.reason,
             "created_at": r.created_at} for r in (await db.execute(q)).scalars()]


@router.post("/2fa/setup")
async def setup_2fa(u: CurrentUser = Depends(current_user), db: AsyncSession = Depends(get_session)):
    secret = new_totp_secret()
    user = await db.get(User, u.id)
    user.totp_secret_enc = get_cipher().encrypt(secret, f"totp:{user.id}")
    user.totp_enabled = False
    await db.commit()
    return {"secret": secret, "otpauth_uri": totp_uri(secret, user.email)}


@router.post("/2fa/enable")
async def enable_2fa(body: TotpIn, request: Request, u: CurrentUser = Depends(current_user),
                     db: AsyncSession = Depends(get_session)):
    user = await db.get(User, u.id)
    if not user.totp_secret_enc:
        raise HTTPException(400, "Run 2FA setup first")
    if not verify_totp(get_cipher().decrypt(user.totp_secret_enc, f"totp:{user.id}"), body.code):
        raise HTTPException(400, "Invalid code")
    user.totp_enabled = True
    await db.commit()
    await audit("2fa_enabled", u.id, "user", u.id, client_ip(request))
    return {"ok": True}


@router.post("/forgot", dependencies=[Depends(rate_limit("forgot", 5))])
async def forgot(body: ForgotIn, request: Request, db: AsyncSession = Depends(get_session)):
    user = (await db.execute(select(User).where(User.email == body.email.lower()))).scalar_one_or_none()
    resp: dict = {"ok": True, "message": "If the email exists, a reset link has been sent."}
    if user and user.is_active:
        token, token_hash = new_reset_token()
        db.add(PasswordResetToken(user_id=user.id, token_hash=token_hash, expires_at=datetime.now(timezone.utc)
                                  + timedelta(minutes=get_settings().password_reset_ttl_minutes)))
        await db.commit()
        base = request.headers.get("origin", "http://localhost:3000")
        await send_email("DualTrade AI password reset", f"Reset your password: {base}/reset-password?token={token}\n"
                         f"This link expires in {get_settings().password_reset_ttl_minutes} minutes.", user.email)
        if get_settings().debug and not get_settings().is_production:
            resp["debug_token"] = token  # development convenience only
    return resp


@router.post("/reset", dependencies=[Depends(rate_limit("reset", 10))])
async def reset(body: ResetIn, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(PasswordResetToken).where(
        PasswordResetToken.token_hash == hash_reset_token(body.token)))).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if not row or row.used_at or (row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=timezone.utc)) < now:
        raise HTTPException(400, "Invalid or expired reset token")
    try:
        validate_password_strength(body.new_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    user = await db.get(User, row.user_id)
    user.password_hash = hash_password(body.new_password)
    row.used_at = now
    for sess in (await db.execute(select(UserSession).where(UserSession.user_id == user.id))).scalars():
        sess.revoked_at = sess.revoked_at or now
    await db.commit()
    await audit("password_reset", user.id, "user", user.id)
    return {"ok": True}


@router.post("/change-password")
async def change_password(body: ChangePasswordIn, u: CurrentUser = Depends(current_user),
                          db: AsyncSession = Depends(get_session)):
    user = await db.get(User, u.id)
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    try:
        validate_password_strength(body.new_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    user.password_hash = hash_password(body.new_password)
    await db.commit()
    await audit("password_changed", u.id, "user", u.id)
    return {"ok": True}
