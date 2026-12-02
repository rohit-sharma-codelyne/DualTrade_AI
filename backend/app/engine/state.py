"""Global trading state: operating mode, pause / kill switch, trading blocks.

Persisted in application_settings so a restart never silently re-enables trading or
switches mode. On startup the state is 'recovering' until reconciliation completes.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select

from app.db import session_factory
from app.models import ApplicationSetting

KEY = "trading_state"


@dataclass
class TradingState:
    mode: str = "demo"  # demo | live — app always starts in demo on first install
    paused: bool = False
    kill_switch: bool = False
    blocks: dict[str, str] = field(default_factory=dict)  # reason_key -> human message
    recovering: bool = True
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def can_open_new_trades(self) -> tuple[bool, str | None]:
        if self.recovering:
            return False, "System is reconciling broker positions after start-up"
        if self.kill_switch:
            return False, "Emergency kill switch is active"
        if self.paused:
            return False, "Trading is paused"
        if self.blocks:
            return False, "Trading blocked: " + "; ".join(self.blocks.values())
        return True, None

    def public(self) -> dict:
        ok, reason = self.can_open_new_trades()
        return {**asdict(self), "can_trade": ok, "block_reason": reason}


class StateStore:
    def __init__(self) -> None:
        self.state = TradingState()

    async def load(self) -> TradingState:
        async with session_factory()() as s:
            row = await s.get(ApplicationSetting, KEY)
            if row and isinstance(row.value, dict):
                v = dict(row.value)
                v.pop("recovering", None)
                self.state = TradingState(**{k: v[k] for k in v if k in TradingState.__dataclass_fields__})
            self.state.recovering = True
        return self.state

    async def save(self, user_id: int | None = None) -> None:
        self.state.updated_at = datetime.now(timezone.utc).isoformat()
        async with session_factory()() as s:
            row = await s.get(ApplicationSetting, KEY)
            data = asdict(self.state)
            if row:
                row.value = data
                row.updated_by = user_id
                row.updated_at = datetime.now(timezone.utc)
            else:
                s.add(ApplicationSetting(key=KEY, value=data, updated_by=user_id))
            await s.commit()

    async def block(self, key: str, message: str) -> None:
        self.state.blocks[key] = message
        await self.save()

    async def unblock(self, key: str) -> None:
        self.state.blocks.pop(key, None)
        await self.save()


async def get_setting(key: str, default=None):
    async with session_factory()() as s:
        row = (await s.execute(select(ApplicationSetting).where(ApplicationSetting.key == key))).scalar_one_or_none()
        return row.value if row else default
