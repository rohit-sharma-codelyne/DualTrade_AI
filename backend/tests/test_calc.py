"""Unit tests for deterministic financial calculations."""
from datetime import datetime, timezone
from decimal import Decimal as D

import pytest

from app.engine.calc import (
    CalcError,
    ProtectionInput,
    ProtectionMode,
    compute_protection,
    normalize_volume,
    round_to_tick,
    slippage_points,
    spread_points,
)
from app.gateway.base import Retcode, FillStatus, Side, SymbolSpec
from app.gateway.simulator import SimRegistry, SimulatedGateway

GOLD = SymbolSpec(name="XAUUSD", digits=2, point=D("0.01"), tick_size=D("0.01"), tick_value=D("1"),
                  contract_size=D("100"), volume_min=D("0.01"), volume_max=D("100"), volume_step=D("0.01"),
                  stops_level=10, freeze_level=0, currency_base="XAU", currency_profit="USD", currency_margin="USD")


def test_normalize_volume():
    assert normalize_volume(D("0.50"), GOLD) == D("0.50")
    for bad in (D("0"), D("0.005"), D("0.015"), D("101")):
        with pytest.raises(CalcError):
            normalize_volume(bad, GOLD)


def test_round_to_tick():
    spec = SymbolSpec(**{**GOLD.__dict__, "tick_size": D("0.05")})
    assert round_to_tick(D("2650.12"), spec) == D("2650.10")
    assert round_to_tick(D("2650.13"), spec) == D("2650.15")


def test_spread_and_slippage():
    assert spread_points(D("2650.00"), D("2650.20"), GOLD) == 20
    assert slippage_points(Side.BUY, D("2650.20"), D("2650.25"), D("0.01")) == D("5.0")
    assert slippage_points(Side.SELL, D("2650.00"), D("2650.05"), D("0.01")) == D("-5.0")  # favourable


def test_retcode_classification():
    assert Retcode.classify(10009, D("1"), D("1")) == FillStatus.FILLED
    assert Retcode.classify(10009, D("1"), D("0.5")) == FillStatus.PARTIAL
    assert Retcode.classify(10019, D("1"), D("0")) == FillStatus.REJECTED
    assert Retcode.classify(10011, D("1"), D("0")) == FillStatus.UNKNOWN  # never assume rejected
    assert Retcode.classify(10012, D("1"), D("0")) == FillStatus.UNKNOWN
    assert Retcode.classify(-1, D("1"), D("0")) == FillStatus.UNKNOWN


@pytest.fixture
async def gw():
    reg = SimRegistry(seed=1)
    reg.market.frozen = True
    g = SimulatedGateway(1, "Calc-Demo", 1, latency_ms=(0, 0), registry=reg)
    await g.connect(1, "x", "Calc-Demo", None)
    return g


async def test_money_protection_gold(gw):
    spec = await gw.symbol_spec("XAUUSD")
    r = await compute_protection(gw, spec, Side.SELL, D("2650.00"), D("0.50"), D("10000"),
                                 ProtectionInput(ProtectionMode.MONEY, D("250")),
                                 ProtectionInput(ProtectionMode.MONEY, D("250")))
    assert r.tp == D("2645.00") and r.sl == D("2655.00")
    assert r.tp_money == D("250.00") and r.sl_money == D("250.00")


async def test_money_protection_jpy_pair_uses_broker_profit(gw):
    spec = await gw.symbol_spec("USDJPY")
    r = await compute_protection(gw, spec, Side.BUY, D("150.000"), D("1.00"), D("10000"),
                                 ProtectionInput(ProtectionMode.MONEY, D("100")), None)
    assert abs(r.tp_money - D("100")) < D("1")


async def test_rr_and_balance_pct(gw):
    spec = await gw.symbol_spec("XAUUSD")
    r = await compute_protection(gw, spec, Side.BUY, D("2650.00"), D("0.10"), D("10000"),
                                 ProtectionInput(ProtectionMode.RR, D("2")),
                                 ProtectionInput(ProtectionMode.BALANCE_PCT, D("1")))
    assert r.sl == D("2640.00")  # 1% of 10k = $100 at $10/point-dollar → 10.00
    assert r.tp == D("2670.00")  # 2R


async def test_stop_level_and_wrong_side(gw):
    spec = await gw.symbol_spec("XAUUSD")
    with pytest.raises(CalcError):
        await compute_protection(gw, spec, Side.BUY, D("2650.00"), D("0.10"), D("1"), None,
                                 ProtectionInput(ProtectionMode.POINTS, D("5")))  # < 10 pt stops level
    with pytest.raises(CalcError):
        await compute_protection(gw, spec, Side.BUY, D("2650.00"), D("0.10"), D("1"),
                                 ProtectionInput(ProtectionMode.PRICE, D("2600")), None)


async def test_price_distance_vs_points(gw):
    """16 price_distance units = $16 move; 16 points with point=0.01 = only $0.16 move."""
    spec = await gw.symbol_spec("XAUUSD")
    entry = D("2650.00")
    pts = await compute_protection(gw, spec, Side.BUY, entry, D("0.10"), D("10000"),
                                   ProtectionInput(ProtectionMode.POINTS, D("16")), None)
    dist = await compute_protection(gw, spec, Side.BUY, entry, D("0.10"), D("10000"),
                                    ProtectionInput(ProtectionMode.PRICE_DISTANCE, D("16")), None)
    assert pts.tp is not None and dist.tp is not None
    assert abs(pts.tp - entry) == D("0.16")
    assert abs(dist.tp - entry) == D("16.00")


async def test_sim_tp_sl_triggers_at_broker(gw):
    from app.gateway.base import OrderRequest
    res = await gw.order_send(OrderRequest(symbol="XAUUSD", side=Side.BUY, volume=D("0.10"), tag="t", magic=1,
                                           sl=D("2640.00")))
    assert res.retcode == 10009
    gw.reg.market.set_mid("XAUUSD", "2639.00")
    assert await gw.positions() == []
    deals = await gw.deals_by_position(res.position)
    assert any(d.reason == "sl" for d in deals)
    assert datetime.now(timezone.utc) >= deals[-1].time
