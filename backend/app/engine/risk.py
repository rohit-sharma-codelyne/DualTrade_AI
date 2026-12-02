"""Risk management engine. Runs server-side, independent of the frontend."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from app.db import session_factory
from app.models import RiskSettings, TradeGroup

if TYPE_CHECKING:
    from app.engine.execution import PreparedLeg
    from app.engine.state import TradingState
    from app.schemas import ExecuteTradeIn

D = Decimal
HEDGED_MODES = {"reverse_2", "multi"}


async def load_risk_settings() -> RiskSettings:
    async with session_factory()() as s:
        rs = await s.get(RiskSettings, 1)
        if rs is None:
            rs = RiskSettings(id=1)
            s.add(rs)
            await s.commit()
            await s.refresh(rs)
        return rs


def _day_start_utc() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


async def realized_since(since: datetime) -> Decimal:
    async with session_factory()() as s:
        v = (await s.execute(select(func.coalesce(func.sum(TradeGroup.realized_pnl), 0))
                             .where(TradeGroup.closed_at >= since))).scalar_one()
    return D(str(v))


async def trades_since(since: datetime) -> int:
    async with session_factory()() as s:
        return int((await s.execute(select(func.count(TradeGroup.id)).where(
            TradeGroup.created_at >= since, TradeGroup.status.notin_(["Failed"])))).scalar_one())


def _in_session(rs: RiskSettings, now: datetime) -> bool:
    if not (rs.trading_session_start and rs.trading_session_end):
        return True
    start = time.fromisoformat(rs.trading_session_start)
    end = time.fromisoformat(rs.trading_session_end)
    t = now.time()
    return start <= t <= end if start <= end else (t >= start or t <= end)


async def pre_trade_checks(req: ExecuteTradeIn, legs: list[PreparedLeg], rs: RiskSettings,
                           state: TradingState, total_open_positions: int, total_floating: Decimal) -> list[str]:
    errors: list[str] = []
    now = datetime.now(timezone.utc)

    # Operating mode separation
    for leg in legs:
        if state.mode == "demo" and leg.account.is_live:
            errors.append(f"{leg.label}: live account cannot be used in Demo Mode")
        if state.mode == "live" and not leg.account.is_live:
            errors.append(f"{leg.label}: demo account cannot be used in Live Mode")
    if state.mode == "live" and not req.confirm_live:
        errors.append("Live Mode execution requires explicit confirmation")

    if not _in_session(rs, now):
        errors.append("Outside configured trading session")

    combined = D(0)
    net_units = D(0)
    ref_contract: Decimal | None = None
    sides = set()
    for leg in legs:
        acct = leg.account
        sides.add(leg.side)
        if not acct.trading_enabled:
            errors.append(f"{leg.label}: trading is disabled for account {acct.display_name}")
        max_lot = min(rs.max_lot_per_account, acct.max_lot) if acct.max_lot else rs.max_lot_per_account
        if leg.volume > max_lot:
            errors.append(f"{leg.label}: lot {leg.volume} exceeds maximum {max_lot}")
        combined += leg.volume
        if leg.spec:
            ref_contract = ref_contract or leg.spec.contract_size
            units = leg.volume * leg.spec.contract_size
            net_units += units if leg.side.value == "BUY" else -units
        max_spread = req.max_spread_points or rs.max_spread_points
        if leg.spread_points is not None and leg.spread_points > max_spread:
            errors.append(f"{leg.label}: spread {leg.spread_points} pts exceeds maximum {max_spread}")
        if leg.free_margin_after is not None and leg.free_margin_after < rs.min_free_margin:
            errors.append(f"{leg.label}: free margin after trade {leg.free_margin_after:.2f} below minimum {rs.min_free_margin}")
        if leg.margin_level_after is not None and leg.margin_level_after < rs.min_margin_level_pct:
            errors.append(f"{leg.label}: margin level after trade {leg.margin_level_after:.0f}% below minimum {rs.min_margin_level_pct}%")
        if leg.equity is not None and leg.equity < rs.min_equity:
            errors.append(f"{leg.label}: equity below protection level {rs.min_equity}")
    if combined > rs.max_combined_lot:
        errors.append(f"Combined lot {combined} exceeds maximum {rs.max_combined_lot}")
    if req.mode in HEDGED_MODES and ref_contract:
        limit = rs.max_net_exposure_lots * ref_contract
        if abs(net_units) > limit:
            errors.append(f"Net exposure {net_units / ref_contract:.4f} lots exceeds maximum "
                          f"{rs.max_net_exposure_lots} (check lot sizes and contract sizes)")

    # Cross-account opposite positions: broker terms must be acknowledged, credit accounts especially.
    if len(sides) > 1:
        for leg in legs:
            if not leg.account.hedging_terms_acknowledged:
                errors.append(f"{leg.label}: confirm that {leg.account.broker_name}'s terms permit cross-account "
                              f"opposite positions (account settings) before using this account in hedged groups")
            elif leg.account.category == "credit":
                leg.warnings.append("Account holds broker credit: credit may be withdrawn under broker terms")

    if total_open_positions + len(legs) > rs.max_open_positions:
        errors.append(f"Maximum open positions ({rs.max_open_positions}) would be exceeded")
    if await trades_since(_day_start_utc()) + 1 > rs.max_daily_trades:
        errors.append(f"Maximum daily trades ({rs.max_daily_trades}) reached")
    daily = await realized_since(_day_start_utc()) + total_floating
    if daily <= -rs.max_daily_loss:
        errors.append(f"Daily loss limit reached ({daily:.2f})")
    if total_floating <= -rs.max_floating_loss:
        errors.append(f"Maximum floating loss reached ({total_floating:.2f})")
    if rs.hourly_max_loss is not None:
        hourly = await realized_since(now - timedelta(hours=1))
        if hourly <= -rs.hourly_max_loss:
            errors.append(f"Hourly loss limit reached ({hourly:.2f})")
    return errors
