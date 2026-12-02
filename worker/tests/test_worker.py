"""Worker ↔ backend gateway contract test using a fake MetaTrader5 module.

Run from repo root:  python -m pytest worker/tests -q
"""
import sys
from decimal import Decimal as D
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "backend")]

from app.gateway.base import GatewayError, OrderRequest, Side  # noqa: E402
from app.gateway.remote import RemoteWorkerGateway  # noqa: E402
from dualtrade_worker.bridge import MT5Bridge  # noqa: E402
from dualtrade_worker.server import create_app  # noqa: E402
from worker.tests import fake_mt5  # noqa: E402

SECRET = "x" * 32


@pytest.fixture
def gw():
    app = create_app(SECRET, MT5Bridge(fake_mt5))
    return RemoteWorkerGateway(1, "http://worker", SECRET, transport=httpx.ASGITransport(app=app))


async def test_full_cycle_through_worker(gw):
    with pytest.raises(GatewayError):
        await gw.connect(123, "bad-pass", "Fake-Server", None)
    h = await gw.connect(123, "good-pass", "Fake-Server", None)
    assert h.connected and h.trade_allowed
    acct = await gw.account_info()
    assert acct.login == 123 and acct.balance == D("10000.0")
    spec = await gw.symbol_spec("GOLD")
    assert spec.contract_size == D("100.0") and spec.digits == 2
    with pytest.raises(ValueError):
        await gw.symbol_spec("NOPE")
    t = await gw.tick("GOLD")
    assert t.ask > t.bid
    assert await gw.calc_profit(Side.BUY, "GOLD", D("0.5"), D("2650"), D("2655")) == D("250.0")
    req = OrderRequest(symbol="GOLD", side=Side.SELL, volume=D("0.50"), tag="DT-20261201-000001-B", magic=770077,
                       sl=D("2660.00"), tp=D("2640.00"))
    chk = await gw.order_check(req)
    assert chk.ok
    res = await gw.order_send(req)
    assert res.retcode == 10009 and res.position and res.volume_filled == D("0.5")
    pos = await gw.positions()
    assert len(pos) == 1 and pos[0].side == Side.SELL and pos[0].comment == req.tag
    assert pos[0].commission == D("-1.75")
    from datetime import datetime, timedelta, timezone
    deals = await gw.deals_by_tag(req.tag, datetime.now(timezone.utc) - timedelta(minutes=5))
    assert len(deals) == 1 and deals[0].entry == "in"
    m = await gw.modify_position(res.position, D("2659.00"), None)
    assert m.retcode == 10009
    c = await gw.close_position(res.position, None, "DT-X", 770077, 20)
    assert c.retcode == 10009
    assert await gw.positions() == []
    assert len(await gw.deals_by_position(res.position)) == 2


async def test_rejects_bad_signature():
    app = create_app(SECRET, MT5Bridge(fake_mt5))
    bad = RemoteWorkerGateway(1, "http://worker", "y" * 32, transport=httpx.ASGITransport(app=app))
    with pytest.raises(GatewayError, match="signature"):
        await bad.health()


def test_secret_required():
    with pytest.raises(SystemExit):
        create_app("short")
