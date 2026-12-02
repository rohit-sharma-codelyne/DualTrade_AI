"""Execution engine scenarios (spec §24)."""
import asyncio
import uuid
from decimal import Decimal as D

from app.engine.execution import engine
from app.engine.manager import manager
from app.main import monitor
from tests.conftest import sim_state


async def positions(account_id):
    return await manager.gateway(account_id).positions()


async def test_successful_two_account_reverse_execution(client):
    r = await client.quick(lot="0.50")
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["status"] == "Active"
    opens = [o for o in g["orders"] if o["purpose"] == "open"]
    assert {o["side"] for o in opens} == {"BUY", "SELL"}
    assert all(o["status"] == "filled" and D(o["filled_volume"]) == D("0.50") for o in opens)
    assert all(o["latency_ms"] is not None and o["position_ticket"] for o in opens)
    assert g["exec_time_diff_ms"] is not None
    assert D(g["net_exposure"]) == 0
    assert g["group_code"].startswith("DT-")
    pa, pb = await positions(client.a), await positions(client.b)
    assert len(pa) == 1 and len(pb) == 1
    assert pa[0].side.value == "BUY" and pb[0].side.value == "SELL"
    assert pa[0].comment == f"{g['group_code']}-A"


async def test_reverse_direction_button(client):
    r = await client.quick(direction="A_SELL_B_BUY", lot="0.10")
    assert r.status_code == 200
    assert (await positions(client.a))[0].side.value == "SELL"
    assert (await positions(client.b))[0].side.value == "BUY"


async def test_different_lot_sizes_blocked_by_net_exposure_then_allowed(client):
    body = {"account_a": client.a, "account_b": client.b, "direction": "A_BUY_B_SELL", "lot_a": "0.50", "lot_b": "0.30"}
    r = await client.post("/api/trade/quick", body, key=uuid.uuid4().hex)
    assert r.status_code == 422
    assert any("Net exposure" in e for e in r.json()["detail"]["errors"])
    assert await positions(client.a) == []
    await client.put("/api/risk/settings", {"max_net_exposure_lots": "1"})
    r = await client.post("/api/trade/quick", body, key=uuid.uuid4().hex)
    assert r.status_code == 200, r.text
    vols = sorted(D(o["filled_volume"]) for o in r.json()["orders"])
    assert vols == [D("0.30"), D("0.50")]


async def test_invalid_lot_step_rejected(client):
    r = await client.quick(lot="0.005")
    assert r.status_code == 422
    assert any("volume step" in e or "minimum" in e for e in r.json()["detail"]["errors"])


async def test_broker_symbol_mapping(client):
    r = await client.post("/api/symbol-mappings", {"account_id": client.b, "instrument": "XAUUSD", "broker_symbol": "GOLD"})
    mid = r.json()["id"]
    r = await client.quick(lot="0.10")  # unvalidated mapping must block
    assert r.status_code == 422 and any("not been validated" in e for e in r.json()["detail"]["errors"])
    r = await client.post(f"/api/symbol-mappings/{mid}/validate?reference_account_id={client.a}")
    assert r.json()["validated"] is True
    r = await client.quick(lot="0.10")
    assert r.status_code == 200, r.text
    b_order = next(o for o in r.json()["orders"] if o["leg"] == "B")
    assert b_order["symbol"] == "GOLD"


async def test_dollar_based_tp_sl(client):
    r = await client.quick(lot="0.50", tp={"mode": "money", "value": "250"}, sl={"mode": "money", "value": "250"})
    assert r.status_code == 200, r.text
    for o in r.json()["orders"]:
        entry, tp, sl = D(o["executed_price"]), D(o["tp"]), D(o["sl"])
        # XAUUSD contract 100 oz: 0.5 lot → $50 per $1 move → $250 = 5.00 price distance
        assert abs(abs(tp - entry) - D("5.00")) <= D("0.01")
        assert abs(abs(entry - sl) - D("5.00")) <= D("0.01")
        if o["side"] == "BUY":
            assert tp > entry > sl
        else:
            assert sl > entry > tp
        assert o["protection_verified"] is True


async def test_points_based_tp_sl(client):
    r = await client.quick(lot="0.10", tp={"mode": "points", "value": "300"}, sl={"mode": "points", "value": "200"})
    assert r.status_code == 200
    for o in r.json()["orders"]:
        e = D(o["executed_price"])
        assert abs(D(o["tp"]) - e) == D("3.00") and abs(D(o["sl"]) - e) == D("2.00")


async def test_preview_contains_required_fields(client):
    r = await client.post("/api/trade/quick/preview", {"account_a": client.a, "account_b": client.b,
                                                       "direction": "A_BUY_B_SELL", "lot": "0.50",
                                                       "tp": {"mode": "money", "value": "250"},
                                                       "sl": {"mode": "rr", "value": "1"}})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["executable"] is True, p["errors"]
    leg = p["legs"][0]
    assert abs(D(leg["tp_money_est"]) - 250) < 1 and abs(D(leg["sl_money_est"]) - 250) < 1
    for k in ("bid", "ask", "entry_est", "tp", "margin_required", "spread_points", "spread_cost_est"):
        assert k in leg


async def test_insufficient_margin(client):
    await client.put("/api/risk/settings", {"max_lot_per_account": "100", "max_combined_lot": "200"})
    r = await client.quick(lot="50")
    assert r.status_code == 422
    assert any("margin" in e.lower() for e in r.json()["detail"]["errors"])
    assert await positions(client.a) == [] and await positions(client.b) == []


async def test_one_account_disconnected(client):
    await manager.gateway(client.b).disconnect()
    await manager.sync_all()
    r = await client.quick(lot="0.10")
    assert r.status_code == 422
    assert any("B:" in e for e in r.json()["detail"]["errors"])
    assert await positions(client.a) == []


async def test_one_order_rejected_flattens_other_leg(client):
    sim_state(client.b).faults.append("reject:10019")
    r = await client.quick(lot="0.20")
    assert r.status_code == 200
    g = r.json()
    assert g["status"] == "Failed"
    assert await positions(client.a) == [] and await positions(client.b) == []
    assert engine.state.state.can_open_new_trades()[0] is True  # unblocked after confirmed flatten
    assert any(o["purpose"] == "close" and o["status"] == "filled" for o in g["orders"])


async def test_partial_fill_flattens_group(client):
    sim_state(client.b).faults.append("partial:0.5")
    r = await client.quick(lot="0.40")
    assert r.json()["status"] == "Failed"
    assert await positions(client.a) == [] and await positions(client.b) == []


async def test_retry_policy_recovers_rejected_leg(client):
    sim_state(client.b).faults.append("reject:10004")  # requote
    r = await client.quick(lot="0.10", unmatched_policy="retry_failed")
    g = r.json()
    assert g["status"] == "Active", g
    assert len(await positions(client.b)) == 1
    assert any(o["purpose"] == "retry" for o in g["orders"])


async def test_duplicate_clicks_same_key(client):
    key = uuid.uuid4().hex
    r1, r2 = await asyncio.gather(client.quick(lot="0.10", key=key), client.quick(lot="0.10", key=key))
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["group_code"] == r2.json()["group_code"]
    assert len(await positions(client.a)) == 1


async def test_duplicate_clicks_new_key_within_window(client):
    r1 = await client.quick(lot="0.10")
    r2 = await client.quick(lot="0.10")
    assert r1.status_code == 200 and r2.status_code == 409
    assert len(await positions(client.a)) == 1


async def test_missing_idempotency_key(client):
    r = await client.http.post("/api/trade/quick", json={"account_a": client.a, "account_b": client.b,
                                                         "direction": "A_BUY_B_SELL", "lot": "0.1"}, headers=client.h)
    assert r.status_code == 400


async def test_unknown_broker_response_reconciled(client):
    sim_state(client.b).faults.append("unknown_filled")
    r = await client.quick(lot="0.10")
    g = r.json()
    assert g["status"] == "Active", g
    assert len(await positions(client.b)) == 1


async def test_timeout_followed_by_successful_execution_no_duplicate(client):
    sim_state(client.a).faults.append("timeout_filled")
    r = await client.quick(lot="0.10")
    g = r.json()
    assert g["status"] == "Active", g
    a = next(o for o in g["orders"] if o["leg"] == "A")
    assert a["retcode"] == -2 and a["status"] == "filled" and a["position_ticket"]
    assert len(await positions(client.a)) == 1  # never re-sent


async def test_timeout_without_execution_is_confirmed_then_flattened(client):
    sim_state(client.a).faults.append("timeout_rejected")
    r = await client.quick(lot="0.10")
    assert r.json()["status"] == "Failed"
    assert await positions(client.a) == [] and await positions(client.b) == []


async def _wait_group_status(client, code: str, want: str, timeout: float = 3.0):
    deadline = asyncio.get_event_loop().time() + timeout
    g = None
    while asyncio.get_event_loop().time() < deadline:
        g = (await client.get(f"/api/groups/{code}")).json()
        if g["status"] == want:
            return g
        await asyncio.sleep(0.05)
    return g


async def test_combined_profit_target(client):
    r = await client.quick(lot="0.50", combined_target="5")
    code = r.json()["group_code"]
    await monitor.tick()
    assert (await client.get(f"/api/groups/{code}")).json()["status"] == "Active"  # spread+commission: net < 0
    for p in sim_state(client.a).positions.values():
        p.price_open -= D("1.00")  # favourable drift on A: +$50
    await monitor.tick()
    g = await _wait_group_status(client, code, "Closed")
    assert g["status"] == "Closed", g
    assert await positions(client.a) == [] and await positions(client.b) == []
    assert g["realized_pnl"] is not None


async def test_combined_max_loss(client):
    r = await client.quick(lot="0.50", combined_max_loss="10")
    code = r.json()["group_code"]
    for p in sim_state(client.a).positions.values():
        p.price_open += D("1.00")  # adverse: -$50 on A
    await monitor.tick()
    g = await _wait_group_status(client, code, "Closed")
    assert g["status"] == "Closed", g
    assert "maximum loss" in g["status_reason"]


async def test_close_remaining_leg_when_broker_sl_hits(client, sim):
    r = await client.quick(lot="0.10", sl={"mode": "points", "value": "100"})
    code = r.json()["group_code"]
    price = sim.market.instruments["XAUUSD"].price
    sim.market.set_mid("XAUUSD", price - D("3.00"))  # A (BUY) SL hit at broker
    await manager.sync_all()
    await monitor.tick()
    g = await _wait_group_status(client, code, "Closed")
    assert g["status"] == "Closed", g
    assert await positions(client.b) == []


async def test_account_disconnection_during_active_trade(client):
    r = await client.quick(lot="0.10", combined_max_loss="0.01")
    code = r.json()["group_code"]
    await manager.gateway(client.b).disconnect()
    await monitor.tick()  # must NOT act on incomplete data
    assert (await client.get(f"/api/groups/{code}")).json()["status"] == "Active"
    sim_state(client.b).connected = True
    await monitor.tick()
    g = await _wait_group_status(client, code, "Closed")
    assert g["status"] == "Closed", g


async def test_vps_restart_reconciles_before_trading(client):
    r = await client.quick(lot="0.10")
    code = r.json()["group_code"]
    # Simulate restart: drop runtimes and state, keep broker (simulator registry) and DB
    manager.runtimes.clear()
    engine.state.state.recovering = True
    assert engine.state.state.can_open_new_trades()[0] is False
    report = await engine.recover()
    assert any(x["group"] == code and x["result"] == "active" for x in report["groups"])
    assert engine.state.state.can_open_new_trades()[0] is True
    assert (await client.get(f"/api/groups/{code}")).json()["status"] == "Active"


async def test_restart_with_pending_order_found_filled_at_broker(client):
    sim_state(client.a).faults.append("timeout_filled")
    sim_state(client.b).faults.append("timeout_filled")
    # Interrupt: emulate crash after dispatch by reconciling as recovery would
    r = await client.quick(lot="0.10")
    assert r.json()["status"] == "Active"
    manager.runtimes.clear()
    report = await engine.recover()
    assert report["orphans"] == []


async def test_restart_detects_orphan_managed_position(client):
    from app.gateway.base import OrderRequest, Side
    gw = manager.gateway(client.a)
    await gw.order_send(OrderRequest(symbol="XAUUSD", side=Side.BUY, volume=D("0.01"), tag="DT-UNKNOWN", magic=engine.magic))
    manager.runtimes.clear()
    report = await engine.recover()
    assert len(report["orphans"]) == 1
    assert engine.state.state.can_open_new_trades()[0] is False


async def test_emergency_kill_switch(client):
    await client.quick(lot="0.10")
    await asyncio.sleep(1.1)
    await client.quick(direction="A_SELL_B_BUY", lot="0.20")
    r = await client.post("/api/emergency/kill")
    assert r.status_code == 200
    res = r.json()
    assert res["all_confirmed"] is True
    assert await positions(client.a) == [] and await positions(client.b) == []
    r = await client.quick(lot="0.30")
    assert r.status_code == 422 and any("kill switch" in e for e in r.json()["detail"]["errors"])


async def test_kill_switch_reports_unconfirmed_close(client):
    await client.quick(lot="0.10")
    sim_state(client.b).faults.extend(["close_reject", "close_reject"])
    res = (await client.post("/api/emergency/kill")).json()
    assert res["all_confirmed"] is False  # never falsely reports success
    assert len(await positions(client.b)) == 1


async def test_pause_blocks_new_orders_but_monitors(client):
    await client.post("/api/emergency/pause")
    r = await client.quick(lot="0.10")
    assert r.status_code == 422
    await client.post("/api/emergency/resume")
    r = await client.quick(lot="0.10")
    assert r.status_code == 200


async def test_external_position_protection(client):
    from app.gateway.base import OrderRequest, Side
    gw = manager.gateway(client.a)
    res = await gw.order_send(OrderRequest(symbol="EURUSD", side=Side.BUY, volume=D("0.10"), tag="manual", magic=0))
    await manager.sync_all()
    r = await client.post("/api/positions/close", {"account_id": client.a, "ticket": res.position})
    assert r.status_code == 403
    await client.quick(lot="0.10")
    await client.post("/api/emergency/close-all")
    remaining = await positions(client.a)
    assert len(remaining) == 1 and remaining[0].magic == 0
    rows = (await client.get("/api/positions")).json()
    assert any(p["managed"] is False for p in rows)


async def test_non_usd_account_money_conversion(client):
    from app.models import MT5Account
    from app.db import session_factory
    async with session_factory()() as s:
        a = await s.get(MT5Account, client.b)
        a.currency = "INR"
        await s.commit()
    manager.runtimes.pop(client.b)
    async with session_factory()() as s:
        await manager.connect(await s.get(MT5Account, client.b))
    sim_state(client.b).balance = D("1000000")
    r = await client.quick(lot="0.10", tp={"mode": "money", "value": "100"})
    assert r.status_code == 200, r.text
    b = next(o for o in r.json()["orders"] if o["leg"] == "B")
    # $100 at 0.10 lot gold = 10.00 price distance regardless of INR account currency
    assert abs(abs(D(b["tp"]) - D(b["executed_price"])) - D("10.00")) <= D("0.02")


async def _offline_worker(login: int = 424242):
    from app.db import session_factory
    from app.models import MT5Account
    from app.security.crypto import get_cipher
    cipher = get_cipher()
    async with session_factory()() as s:
        a = MT5Account(display_name="Offline worker", login=login, broker_name="Exness", server="Exness-Demo",
                       currency="USD", is_live=False, connector="mt5_worker",
                       worker_url="http://127.0.0.1:1", hedging_terms_acknowledged=True,
                       password_enc=cipher.encrypt("secret", f"mt5:{login}:Exness-Demo"))
        s.add(a)
        await s.flush()
        a.worker_secret_enc = cipher.encrypt("x" * 32, f"worker:{a.id}")
        await s.commit()
        await s.refresh(a)
        return a.id


async def test_offline_worker_does_not_freeze_buy_sell(client):
    await _offline_worker()
    manager.runtimes.clear()
    report = await engine.recover()
    assert report["unreachable"]
    assert engine.state.state.can_open_new_trades()[0] is True
    buy = await client.quick(lot="0.01")
    assert buy.status_code == 200, buy.text
    assert buy.json()["status"] == "Active"
    assert {o["side"] for o in buy.json()["orders"] if o["purpose"] == "open"} == {"BUY", "SELL"}
    sell = await client.quick(direction="A_SELL_B_BUY", lot="0.01")
    assert sell.status_code == 200, sell.text
    assert (await positions(client.a))[-1].side.value == "SELL"
    assert (await positions(client.b))[-1].side.value == "BUY"


async def test_open_group_on_unreachable_account_still_blocks(client):
    from app.db import session_factory
    from app.models import TradeGroup, TradeOrder
    wid = await _offline_worker(login=424243)
    async with session_factory()() as s:
        g = TradeGroup(group_code="DT-TEST-UNREACH", mode="reverse_2", instrument="XAUUSD", status="Active",
                       unmatched_policy="close_unmatched")
        s.add(g)
        await s.flush()
        s.add(TradeOrder(trade_group_id=g.id, account_id=wid, leg_label="A", purpose="open", tag="DT-TEST-UNREACH-A",
                         broker_symbol="XAUUSD", side="BUY", requested_volume=D("0.01"), status="filled"))
        await s.commit()
    manager.runtimes.clear()
    await engine.recover()
    ok, reason = engine.state.state.can_open_new_trades()
    assert ok is False
    assert reason and "DT-TEST-UNREACH" in reason
