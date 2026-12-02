"""Server-side trailing stop: moves the broker-side SL as price advances (never backwards)."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from decimal import Decimal

from app.engine.manager import manager
from app.gateway.base import GatewayError, Side

log = logging.getLogger("dualtrade.trailing")


@dataclass
class TrailConfig:
    distance_points: int
    step_points: int


class TrailingManager:
    def __init__(self) -> None:
        self.configs: dict[tuple[int, int], TrailConfig] = {}
        self._task: asyncio.Task | None = None

    def enable(self, account_id: int, ticket: int, distance: int, step: int) -> None:
        self.configs[(account_id, ticket)] = TrailConfig(distance, step)

    def disable(self, account_id: int, ticket: int) -> None:
        self.configs.pop((account_id, ticket), None)

    async def tick(self) -> None:
        for (aid, ticket), cfg in list(self.configs.items()):
            rt = manager.runtimes.get(aid)
            if not rt:
                continue
            pos = next((p for p in rt.positions if p.ticket == ticket), None)
            if pos is None:
                self.disable(aid, ticket)
                continue
            try:
                spec = await manager.symbol_spec(aid, pos.symbol)
                dist = Decimal(cfg.distance_points) * spec.point
                step = Decimal(cfg.step_points) * spec.point
                if pos.side == Side.BUY:
                    new_sl = pos.price_current - dist
                    better = pos.sl is None or new_sl >= pos.sl + step
                else:
                    new_sl = pos.price_current + dist
                    better = pos.sl is None or new_sl <= pos.sl - step
                if better:
                    from app.engine.execution import engine
                    await engine.modify(aid, ticket, new_sl, pos.tp)
            except (GatewayError, Exception) as exc:  # noqa: BLE001
                log.warning("trailing %s/%s failed: %s", aid, ticket, exc)

    async def run(self) -> None:
        while True:
            await self.tick()
            await asyncio.sleep(1)

    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self.run())


trailing_manager = TrailingManager()
