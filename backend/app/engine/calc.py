"""Deterministic financial calculations: lot validation, price normalization, TP/SL levels.

All arithmetic uses Decimal. Money-based targets are first estimated from tick value, then
verified against the broker's own profit calculation (MT5 order_calc_profit) and refined,
so conversion effects (e.g. JPY-quoted pairs, non-USD accounts) are handled by the broker.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from enum import StrEnum

from app.gateway.base import BrokerGateway, Side, SymbolSpec

D = Decimal


class ProtectionMode(StrEnum):
    MONEY = "money"  # dollar amount (converted to account currency)
    POINTS = "points"  # MT5 points: distance = value × broker point size (e.g. 16 pts × 0.01 = 0.16 price)
    PRICE_DISTANCE = "price_distance"  # absolute price units / gold $ move (e.g. 16.00 = $16.00 on XAUUSD)
    PRICE = "price"
    BALANCE_PCT = "balance_pct"
    RR = "rr"  # risk:reward ratio relative to the other protection level


class CalcError(ValueError):
    pass


def normalize_volume(volume: Decimal, spec: SymbolSpec) -> Decimal:
    """Validate against min/max/step. Never silently rounds UP; returns the exact valid volume."""
    if volume <= 0:
        raise CalcError("Volume must be positive")
    steps = (volume / spec.volume_step).to_integral_value(ROUND_DOWN)
    normalized = (steps * spec.volume_step).quantize(spec.volume_step)
    if normalized != volume:
        raise CalcError(f"Volume {volume} does not match volume step {spec.volume_step}")
    if volume < spec.volume_min:
        raise CalcError(f"Volume {volume} below broker minimum {spec.volume_min}")
    if volume > spec.volume_max:
        raise CalcError(f"Volume {volume} above broker maximum {spec.volume_max}")
    return normalized


def round_to_tick(price: Decimal, spec: SymbolSpec, rounding=ROUND_HALF_UP) -> Decimal:
    ticks = (price / spec.tick_size).to_integral_value(rounding)
    return (ticks * spec.tick_size).quantize(D(1).scaleb(-spec.digits))


@dataclass
class ProtectionInput:
    mode: ProtectionMode
    value: Decimal


@dataclass
class ProtectionResult:
    sl: Decimal | None
    tp: Decimal | None
    sl_money: Decimal | None  # estimated loss at SL (account currency, gross of costs)
    tp_money: Decimal | None  # estimated profit at TP (account currency, gross of costs)


async def _distance_for_money(gw: BrokerGateway, spec: SymbolSpec, side: Side, entry: Decimal,
                              volume: Decimal, amount: Decimal, favourable: bool) -> Decimal:
    if amount <= 0:
        raise CalcError("Money amount must be positive")
    per_price_unit = spec.tick_value / spec.tick_size * volume  # account ccy per 1.0 price move
    if per_price_unit <= 0:
        raise CalcError("Invalid tick value from broker")
    dist = amount / per_price_unit
    # Refine with the broker's own profit calculation (handles currency conversion non-linearity).
    for _ in range(3):
        exit_price = _apply(side, entry, dist, favourable)
        if exit_price <= 0:
            raise CalcError("Requested amount implies a non-positive price")
        actual = abs(await gw.calc_profit(side, spec.name, volume, entry, exit_price))
        if actual == 0:
            break
        ratio = amount / actual
        if abs(ratio - 1) < D("0.0005"):
            break
        dist = dist * ratio
    return dist


def _apply(side: Side, entry: Decimal, dist: Decimal, favourable: bool) -> Decimal:
    up = (side == Side.BUY) == favourable
    return entry + dist if up else entry - dist


async def compute_protection(gw: BrokerGateway, spec: SymbolSpec, side: Side, entry: Decimal,
                             volume: Decimal, balance: Decimal, tp: ProtectionInput | None,
                             sl: ProtectionInput | None, money_to_account_rate: Decimal = D(1)) -> ProtectionResult:
    """money_to_account_rate converts the user's money unit (USD) into account currency."""
    sl_dist: Decimal | None = None
    tp_dist: Decimal | None = None

    async def dist_for(p: ProtectionInput, favourable: bool) -> Decimal | None:
        if p.mode == ProtectionMode.POINTS:
            if p.value <= 0:
                raise CalcError("Points must be positive")
            return p.value * spec.point
        if p.mode == ProtectionMode.PRICE_DISTANCE:
            if p.value <= 0:
                raise CalcError("Price distance must be positive")
            return p.value
        if p.mode == ProtectionMode.PRICE:
            d = (p.value - entry) if (side == Side.BUY) == favourable else (entry - p.value)
            if d <= 0:
                raise CalcError(f"{'Target' if favourable else 'Stop loss'} price is on the wrong side of entry")
            return d
        if p.mode == ProtectionMode.MONEY:
            return await _distance_for_money(gw, spec, side, entry, volume, p.value * money_to_account_rate, favourable)
        if p.mode == ProtectionMode.BALANCE_PCT:
            if not (D(0) < p.value <= D(100)):
                raise CalcError("Percentage must be between 0 and 100")
            return await _distance_for_money(gw, spec, side, entry, volume, balance * p.value / 100, favourable)
        return None  # RR resolved below

    if sl:
        sl_dist = await dist_for(sl, favourable=False)
    if tp:
        tp_dist = await dist_for(tp, favourable=True)
    if tp and tp.mode == ProtectionMode.RR:
        if sl_dist is None:
            raise CalcError("Risk:reward target requires a stop loss")
        tp_dist = sl_dist * tp.value
    if sl and sl.mode == ProtectionMode.RR:
        if tp_dist is None:
            raise CalcError("Risk:reward stop requires a target")
        sl_dist = tp_dist / sl.value

    sl_price = tp_price = None
    if sl_dist is not None:
        raw = _apply(side, entry, sl_dist, favourable=False)
        # Round the stop toward the entry so the estimated loss does not exceed the request.
        sl_price = round_to_tick(raw, spec, ROUND_CEILING if side == Side.BUY else ROUND_FLOOR)
    if tp_dist is not None:
        tp_price = round_to_tick(_apply(side, entry, tp_dist, favourable=True), spec)
    min_dist = D(spec.stops_level) * spec.point
    for name, price in (("Stop loss", sl_price), ("Target", tp_price)):
        if price is not None:
            if price <= 0:
                raise CalcError(f"{name} price is not positive")
            if abs(price - entry) < max(min_dist, spec.tick_size):
                raise CalcError(f"{name} is closer than the broker minimum stop distance ({spec.stops_level} points)")
    sl_money = abs(await gw.calc_profit(side, spec.name, volume, entry, sl_price)) if sl_price else None
    tp_money = abs(await gw.calc_profit(side, spec.name, volume, entry, tp_price)) if tp_price else None
    return ProtectionResult(sl_price, tp_price, sl_money, tp_money)


def spread_points(bid: Decimal, ask: Decimal, spec: SymbolSpec) -> int:
    return int(((ask - bid) / spec.point).to_integral_value(ROUND_HALF_UP))


def slippage_points(side: Side, requested: Decimal | None, executed: Decimal | None, spec_point: Decimal) -> Decimal | None:
    """Positive = adverse slippage."""
    if requested is None or executed is None:
        return None
    diff = (executed - requested) if side == Side.BUY else (requested - executed)
    return (diff / spec_point).quantize(D("0.1"))
