"""Role-based access control. Per-user grants/denials in user_permissions override role defaults."""
from __future__ import annotations

from enum import StrEnum


class RoleName(StrEnum):
    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    TRADER = "trader"
    VIEWER = "viewer"


class Perm(StrEnum):
    VIEW = "view"
    TRADE_EXECUTE = "trade.execute"
    TRADE_CLOSE = "trade.close"
    TRADE_MODIFY = "trade.modify"
    EXTERNAL_POSITIONS_MANAGE = "positions.external.manage"
    ACCOUNTS_MANAGE = "accounts.manage"
    RISK_MANAGE = "risk.manage"
    EMERGENCY = "emergency"
    TEMPLATES_MANAGE = "templates.manage"
    USERS_MANAGE = "users.manage"
    SETTINGS_MANAGE = "settings.manage"
    LIVE_MODE_ACTIVATE = "mode.live.activate"
    LOGS_VIEW = "logs.view"


ROLE_PERMISSIONS: dict[RoleName, set[Perm]] = {
    RoleName.SUPER_ADMIN: set(Perm),
    RoleName.ADMIN: set(Perm) - {Perm.EXTERNAL_POSITIONS_MANAGE},
    RoleName.TRADER: {Perm.VIEW, Perm.TRADE_EXECUTE, Perm.TRADE_CLOSE, Perm.TRADE_MODIFY,
                      Perm.EMERGENCY, Perm.TEMPLATES_MANAGE, Perm.LOGS_VIEW},
    RoleName.VIEWER: {Perm.VIEW},
}


def effective_permissions(role: str, overrides: list[tuple[str, bool]] | None = None) -> set[str]:
    perms = {p.value for p in ROLE_PERMISSIONS.get(RoleName(role), set())}
    for perm, granted in overrides or []:
        if granted:
            perms.add(perm)
        else:
            perms.discard(perm)
    return perms
