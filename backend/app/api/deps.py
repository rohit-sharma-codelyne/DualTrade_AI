from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.models import User, UserPermission, UserSession
from app.security.auth import decode_token
from app.security.rbac import effective_permissions

bearer = HTTPBearer(auto_error=False)


class CurrentUser:
    def __init__(self, user: User, session_id: str, perms: set[str]):
        self.user = user
        self.id = user.id
        self.session_id = session_id
        self.perms = perms

    def can(self, perm: str) -> bool:
        return perm in self.perms


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")


async def resolve_token(token: str, db: AsyncSession, touch: bool = True) -> CurrentUser:
    try:
        payload = decode_token(token)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from None
    if payload.get("typ") != "access":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token type")
    sess = await db.get(UserSession, payload["sid"])
    now = datetime.now(timezone.utc)
    if not sess or sess.revoked_at or not sess.mfa_passed:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session revoked")
    last = sess.last_seen_at if sess.last_seen_at.tzinfo else sess.last_seen_at.replace(tzinfo=timezone.utc)
    if now - last > timedelta(minutes=get_settings().session_idle_timeout_minutes):
        sess.revoked_at = now
        await db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session timed out")
    user = await db.get(User, int(payload["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User inactive")
    if touch:
        sess.last_seen_at = now
        await db.commit()
    overrides = [(p.permission, p.granted) for p in
                 (await db.execute(select(UserPermission).where(UserPermission.user_id == user.id))).scalars()]
    return CurrentUser(user, sess.id, effective_permissions(user.role.name, overrides))


async def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                       db: AsyncSession = Depends(get_session)) -> CurrentUser:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return await resolve_token(creds.credentials, db)


def require(perm: str):
    async def dep(u: CurrentUser = Depends(current_user)) -> CurrentUser:
        if not u.can(perm):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {perm}")
        return u
    return dep


class RateLimiter:
    """Sliding-window limiter (per IP + bucket). Use Redis-backed limiting with multiple replicas."""

    def __init__(self) -> None:
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window: float) -> bool:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


limiter = RateLimiter()


def rate_limit(bucket: str, limit: int, window: float = 60):
    async def dep(request: Request) -> None:
        if not limiter.check(f"{bucket}:{client_ip(request)}", limit, window):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests")
    return dep
