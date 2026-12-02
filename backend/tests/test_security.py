"""Authentication, authorization, credential security, live-mode gating."""
import uuid
from datetime import datetime, timedelta, timezone

import pyotp
from sqlalchemy import select

from app.config import get_settings
from app.db import session_factory
from app.gateway.protocol import NonceCache, make_headers, verify
from app.models import AuditLog, ExecutionLog, MT5Account, UserSession
from app.security.crypto import CredentialCipher, CredentialCipherError


async def make_user(client, role, email=None, password="Str0ng!Passw0rd"):
    email = email or f"{role}{uuid.uuid4().hex[:6]}@dualtrade-demo.com"
    r = await client.post("/api/users", {"email": email, "password": password, "role": role})
    assert r.status_code == 201, r.text
    return email, password


async def test_unauthenticated_access_denied(client):
    for url in ("/api/positions", "/api/accounts", "/api/groups", "/api/system/health"):
        r = await client.http.get(url)
        assert r.status_code == 401
    r = await client.http.post("/api/trade/quick", json={})
    assert r.status_code == 401
    r = await client.http.get("/api/positions", headers={"Authorization": "Bearer forged.token.value"})
    assert r.status_code == 401


async def test_viewer_cannot_trade_or_manage(client):
    email, pw = await make_user(client, "viewer")
    from tests.conftest import Client
    v = Client(client.http)
    await v.login(email, pw)
    assert (await v.get("/api/positions")).status_code == 200
    v.a, v.b = client.a, client.b
    assert (await v.quick(lot="0.10")).status_code == 403
    assert (await v.post("/api/emergency/kill")).status_code == 403
    assert (await v.post(f"/api/accounts/{client.a}/disconnect")).status_code == 403
    assert (await v.get("/api/users")).status_code == 403


async def test_trader_can_trade_but_not_manage_accounts_or_risk(client):
    email, pw = await make_user(client, "trader")
    from tests.conftest import Client
    t = Client(client.http)
    await t.login(email, pw)
    t.a, t.b = client.a, client.b
    assert (await t.quick(lot="0.10")).status_code == 200
    assert (await t.put("/api/risk/settings", {"max_daily_trades": 1})).status_code == 403
    assert (await t.post("/api/accounts", {})).status_code in (403, 422)


async def test_credentials_never_exposed(client):
    secret = "Sup3r$ecretBrokerPw!"
    r = await client.post("/api/accounts", {"display_name": "Sec", "login": 9999001, "password": secret,
                                            "broker_name": "SimBroker", "server": "Sim-Sec", "connector": "simulator"})
    assert r.status_code == 201, r.text
    assert secret not in r.text and "password" not in r.json()
    aid = r.json()["id"]
    assert secret not in (await client.get(f"/api/accounts/{aid}")).text
    assert secret not in (await client.get("/api/accounts")).text
    async with session_factory()() as s:
        a = await s.get(MT5Account, aid)
        assert secret not in a.password_enc and a.password_enc.startswith("k1:")
        logs = " ".join(str(x.data) for x in (await s.execute(select(AuditLog))).scalars())
        logs += " ".join(x.message for x in (await s.execute(select(ExecutionLog))).scalars())
        assert secret not in logs
    # validation errors never echo submitted values
    r = await client.post("/api/accounts", {"display_name": "x", "login": "notanumber", "password": secret,
                                            "broker_name": "b", "server": "s"})
    assert r.status_code == 422 and secret not in r.text


def test_cipher_authenticated_encryption():
    import os
    c = CredentialCipher({"k1": os.urandom(32)}, "k1")
    tok = c.encrypt("pw", "mt5:1:srv")
    assert c.decrypt(tok, "mt5:1:srv") == "pw"
    for bad_aad in ("mt5:2:srv", ""):
        try:
            c.decrypt(tok, bad_aad)
            raise AssertionError("AAD mismatch must fail")
        except CredentialCipherError as exc:
            assert "pw" not in str(exc)
    tampered = tok[:-4] + ("AAAA" if not tok.endswith("AAAA") else "BBBB")
    try:
        c.decrypt(tampered, "mt5:1:srv")
        raise AssertionError("tampering must fail")
    except CredentialCipherError:
        pass


async def test_two_factor_login_flow(client):
    r = await client.post("/api/auth/2fa/setup")
    secret = r.json()["secret"]
    assert (await client.post("/api/auth/2fa/enable", {"code": "000000"})).status_code == 400
    assert (await client.post("/api/auth/2fa/enable", {"code": pyotp.TOTP(secret).now()})).status_code == 200
    r = await client.http.post("/api/auth/login", json={"email": "admin@dualtrade-demo.com", "password": "Admin#Pass12345"})
    body = r.json()
    assert body["mfa_required"] is True and "access_token" not in body
    r = await client.http.post(f"/api/auth/2fa/verify?mfa_token={body['mfa_token']}", json={"code": "123456"})
    assert r.status_code == 401
    r = await client.http.post(f"/api/auth/2fa/verify?mfa_token={body['mfa_token']}",
                               json={"code": pyotp.TOTP(secret).now()})
    assert r.status_code == 200 and r.json()["access_token"]


async def test_session_idle_timeout(client):
    async with session_factory()() as s:
        for sess in (await s.execute(select(UserSession))).scalars():
            sess.last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=get_settings().session_idle_timeout_minutes + 1)
        await s.commit()
    r = await client.get("/api/positions")
    assert r.status_code == 401 and "timed out" in r.text


async def test_logout_revokes_session(client):
    assert (await client.post("/api/auth/logout")).status_code == 200
    assert (await client.get("/api/positions")).status_code == 401


async def test_lockout_after_failed_logins(client):
    email, pw = await make_user(client, "trader")
    for _ in range(5):
        r = await client.http.post("/api/auth/login", json={"email": email, "password": "wrong"})
        assert r.status_code == 401
    r = await client.http.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 423
    hist = (await client.get("/api/auth/login-history")).json()
    assert any(h["reason"] == "bad_password" and h["ip"] for h in hist)


async def test_password_reset_flow(client):
    get_settings().debug = True
    try:
        email, _ = await make_user(client, "trader")
        r = await client.http.post("/api/auth/forgot", json={"email": email})
        token = r.json()["debug_token"]
        assert (await client.http.post("/api/auth/reset", json={"token": token, "new_password": "weak"})).status_code == 400
        assert (await client.http.post("/api/auth/reset", json={"token": token, "new_password": "N3w!Password99"})).status_code == 200
        assert (await client.http.post("/api/auth/reset", json={"token": token, "new_password": "N3w!Password99"})).status_code == 400
        r = await client.http.post("/api/auth/login", json={"email": email, "password": "N3w!Password99"})
        assert r.status_code == 200
    finally:
        get_settings().debug = False


async def test_live_mode_requires_2fa_and_phrase_and_blocks_demo_accounts(client):
    body = {"enable": True, "password": "Admin#Pass12345", "confirmation_phrase": "ENABLE LIVE TRADING"}
    r = await client.post("/api/system/mode", body)
    assert r.status_code == 403 and "Two-factor" in r.text
    secret = (await client.post("/api/auth/2fa/setup")).json()["secret"]
    await client.post("/api/auth/2fa/enable", {"code": pyotp.TOTP(secret).now()})
    r = await client.post("/api/system/mode", {**body, "confirmation_phrase": "yes"})
    assert r.status_code == 400
    r = await client.post("/api/system/mode", {**body, "totp_code": pyotp.TOTP(secret).now()})
    assert r.status_code == 200
    st = r.json()
    assert st["mode"] == "live" and st["paused"] is True  # never silently live-and-trading
    await client.post("/api/emergency/resume")
    r = await client.quick(lot="0.10", confirm_live=True)
    assert r.status_code == 422
    assert any("demo account cannot be used in Live Mode" in e for e in r.json()["detail"]["errors"])
    assert (await client.post("/api/demo/fault?account_id=1&fault=disconnect")).status_code == 403


async def test_external_hedging_terms_required(client):
    await client.patch(f"/api/accounts/{client.b}", {"hedging_terms_acknowledged": False})
    r = await client.quick(lot="0.10")
    assert r.status_code == 422 and any("terms" in e for e in r.json()["detail"]["errors"])


def test_worker_hmac_signature_and_replay():
    body = b'{"method":"health","params":{}}'
    h = {k.lower(): v for k, v in make_headers("s3cret", body).items()}
    cache = NonceCache()
    assert verify("s3cret", h, body, cache) is True
    assert verify("s3cret", h, body, cache) is False  # replay
    h2 = {k.lower(): v for k, v in make_headers("s3cret", body).items()}
    assert verify("s3cret", h2, body + b" ", NonceCache()) is False  # tampered
    assert verify("other", h2, body, NonceCache()) is False
    h3 = dict(h2, **{"x-dt-timestamp": "1000"})
    assert verify("s3cret", h3, body, NonceCache()) is False  # stale


async def test_production_refuses_weak_secrets():
    import pytest
    from app.main import startup
    from app.security import crypto
    s = get_settings()
    old = (s.environment, s.jwt_secret, s.credential_encryption_key, crypto._cipher)
    try:
        s.environment = "production"
        with pytest.raises(RuntimeError):
            await startup(start_background=False)  # default/short JWT secret
        s.jwt_secret = "x" * 64
        s.credential_encryption_key = ""
        crypto._cipher = None
        with pytest.raises(CredentialCipherError):
            await startup(start_background=False)
    finally:
        s.environment, s.jwt_secret, s.credential_encryption_key, crypto._cipher = old
