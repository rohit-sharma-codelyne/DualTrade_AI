"""DualTrade MT5 worker service: one process per MT5 terminal/account.

Run (Windows VPS):
    set DT_WORKER_SECRET=<random 32+ chars, same value entered in the web app>
    python -m dualtrade_worker.server --port 9101 --host 10.0.0.5 --certfile cert.pem --keyfile key.pem

Security: HMAC-SHA256 signed requests with timestamp + single-use nonce, TLS transport,
bind to a private interface and firewall the port to the backend's IP only.
Passwords received in `connect` are passed straight to MetaTrader5.initialize and never logged.
"""
from __future__ import annotations

import argparse
import json
import logging
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from dualtrade_worker.bridge import BridgeError, MT5Bridge
from dualtrade_worker.protocol import NonceCache, verify

log = logging.getLogger("dualtrade.worker")

METHODS = {"connect", "disconnect", "health", "account_info", "symbol_spec", "tick", "calc_profit", "calc_margin",
           "order_check", "order_send", "positions", "deals_by_tag", "deals_since", "deals_by_position",
           "modify_position", "close_position"}


def create_app(secret: str, bridge: MT5Bridge | None = None, tolerance: int = 30) -> FastAPI:
    if not secret or len(secret) < 24:
        raise SystemExit("DT_WORKER_SECRET must be set (min 24 chars)")
    app = FastAPI(title="DualTrade MT5 Worker", docs_url=None, redoc_url=None, openapi_url=None)
    nonces = NonceCache()
    state = {"bridge": bridge}

    def get_bridge() -> MT5Bridge:
        if state["bridge"] is None:
            state["bridge"] = MT5Bridge()
        return state["bridge"]

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.post("/rpc")
    async def rpc(request: Request):
        body = await request.body()
        if not verify(secret, {k.lower(): v for k, v in request.headers.items()}, body, nonces, tolerance):
            return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
        try:
            msg = json.loads(body)
            method, params = msg["method"], msg.get("params") or {}
        except (ValueError, KeyError):
            return JSONResponse({"ok": False, "error": "bad request"}, status_code=400)
        if method not in METHODS:
            return JSONResponse({"ok": False, "error": "unknown method"}, status_code=400)
        b = get_bridge()
        try:
            if method in ("order_check", "order_send"):
                result = await getattr(b, method)(params["request"])
            else:
                result = await getattr(b, method)(**params)
            return {"ok": True, "result": result}
        except ValueError as exc:
            return {"ok": False, "kind": "value", "error": str(exc)}
        except BridgeError as exc:
            log.warning("%s failed: %s", method, exc)
            return {"ok": False, "kind": "bridge", "error": str(exc)}
        except Exception as exc:  # noqa: BLE001  never include params (may contain password)
            log.error("%s crashed: %s", method, type(exc).__name__)
            return {"ok": False, "kind": "bridge", "error": f"worker error ({type(exc).__name__})"}

    return app


def main() -> None:
    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9101)
    ap.add_argument("--certfile")
    ap.add_argument("--keyfile")
    ap.add_argument("--dev-fake", action="store_true",
                    help="Use in-process fake MT5 (no terminal). Local protocol testing only.")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    bridge = None
    if args.dev_fake:
        import importlib.util
        from pathlib import Path
        fake_path = Path(__file__).resolve().parents[1] / "tests" / "fake_mt5.py"
        spec = importlib.util.spec_from_file_location("dualtrade_fake_mt5", fake_path)
        fake_mt5 = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(fake_mt5)
        bridge = MT5Bridge(fake_mt5)
        log.warning("DEV FAKE MT5 enabled on port %s — not for real trading", args.port)
    app = create_app(os.environ.get("DT_WORKER_SECRET", ""), bridge=bridge)
    uvicorn.run(app, host=args.host, port=args.port, ssl_certfile=args.certfile, ssl_keyfile=args.keyfile,
                log_level="info", access_log=False)


if __name__ == "__main__":
    main()
