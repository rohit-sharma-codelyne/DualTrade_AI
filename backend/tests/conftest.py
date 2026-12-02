import os
import uuid

os.environ.update({
    "DT_DATABASE_URL": "sqlite+aiosqlite:///./test.db",
    "DT_AUTO_CREATE_TABLES": "true",
    "DT_DISABLE_BACKGROUND": "true",
    "DT_BOOTSTRAP_ADMIN_EMAIL": "admin@dualtrade-demo.com",
    "DT_BOOTSTRAP_ADMIN_PASSWORD": "Admin#Pass12345",
    "DT_SIM_LATENCY_MS_MIN": "0",
    "DT_SIM_LATENCY_MS_MAX": "2",
    "DT_RECONCILE_DELAY_SECONDS": "0.01",
    "DT_RECONCILE_ATTEMPTS": "3",
    "DT_ORDER_TIMEOUT_SECONDS": "2",
    "DT_DUPLICATE_WINDOW_SECONDS": "1",
    "DT_JWT_SECRET": "test-secret-test-secret-test-secret-123",
})

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402

from app.api.deps import limiter  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.engine.execution import engine  # noqa: E402
from app.engine.manager import manager  # noqa: E402
from app.engine.state import TradingState  # noqa: E402
from app.gateway.simulator import REGISTRY  # noqa: E402
from app.main import app, startup  # noqa: E402


class Client:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.token = None

    @property
    def h(self):
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    async def get(self, url, **kw):
        return await self.http.get(url, headers={**self.h, **kw.pop("headers", {})}, **kw)

    async def post(self, url, json=None, key=None, **kw):
        headers = {**self.h, **kw.pop("headers", {})}
        if key:
            headers["Idempotency-Key"] = key
        return await self.http.post(url, json=json, headers=headers, **kw)

    async def put(self, url, json=None):
        return await self.http.put(url, json=json, headers=self.h)

    async def patch(self, url, json=None):
        return await self.http.patch(url, json=json, headers=self.h)

    async def login(self, email="admin@dualtrade-demo.com", password="Admin#Pass12345"):
        r = await self.http.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        self.token = r.json()["access_token"]
        return r.json()

    async def quick(self, direction="A_BUY_B_SELL", lot="0.50", key=None, **extra):
        body = {"account_a": self.a, "account_b": self.b, "instrument": "XAUUSD", "direction": direction, "lot": lot, **extra}
        return await self.post("/api/trade/quick", body, key=key or uuid.uuid4().hex)


@pytest_asyncio.fixture
async def client(tmp_path):
    get_settings().database_url = f"sqlite+aiosqlite:///{tmp_path}/t.db"
    REGISTRY.reset(seed=42)
    REGISTRY.market.frozen = True
    manager.runtimes.clear()
    engine.state.state = TradingState()
    limiter.hits.clear()
    await startup(start_background=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        c = Client(http)
        await c.login()
        r = await c.post("/api/demo/seed")
        assert r.status_code == 200, r.text
        c.a, c.b = r.json()[0]["id"], r.json()[1]["id"]
        await manager.sync_all()
        yield c


@pytest.fixture
def sim():
    return REGISTRY


def sim_state(account_id):
    return manager.gateway(account_id).state
