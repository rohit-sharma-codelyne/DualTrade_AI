# DualTrade AI

DualTrade AI is a multi-account MetaTrader 5 trading console. It sends opposite-direction orders to two or more accounts at the same time, links them as one **trade group**, checks the result against each broker, and manages the group's risk from the server.

> Execution is deterministic. No AI makes trading decisions. Broker latency, liquidity and slippage mean fills can never be guaranteed to happen at the same moment. The system measures the actual time difference and shows it instead.

## What is in this repository

| Path | Component | Status |
|---|---|---|
| `backend/` | FastAPI backend: auth/2FA/RBAC, execution engine, reconciliation, risk engine, group monitor, REST + WebSocket, demo simulator | Working; 54 backend tests + 3 worker contract tests passing |
| `worker/` | Windows MT5 worker (one process per terminal/account), signed RPC, NSSM service installer | Protocol tested against a fake MT5 module. **Needs a real MT5 demo-account test on Windows** |
| `frontend/` | Next.js 14 + TypeScript + Tailwind dashboard (19 screens) with live WebSocket updates | Type-checks and builds; tested end to end in headless Chrome |
| `deploy/` | docker-compose (Postgres, backend, frontend, Caddy auto-HTTPS), backup and test scripts | Ready to configure |
| `docs/` | Architecture, Windows VPS guide, user manual, developer guide, security and production checklists, `schema.sql`, `openapi.json`, screenshots | |

## Quick start (demo mode, no broker needed)

```bash
# backend
cd backend
pip install -r requirements-dev.txt
export DT_CREDENTIAL_ENCRYPTION_KEY=$(python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())")
DT_DATABASE_URL="sqlite+aiosqlite:///./demo.db" DT_AUTO_CREATE_TABLES=true \
DT_BOOTSTRAP_ADMIN_EMAIL=admin@example.com DT_BOOTSTRAP_ADMIN_PASSWORD='Admin#Pass12345' \
uvicorn app.main:app --port 8000

# frontend (second terminal)
cd frontend && npm install && npm run dev
```

1. Open http://localhost:3000 and sign in as the bootstrap admin.
2. Go to **MT5 Accounts** and click **Create 2 simulated demo accounts**.
3. Go to **Dashboard**, click **ACCOUNT A BUY + ACCOUNT B SELL**, review the preview, then click **Confirm & Execute**.

The app always starts in **Demo Mode**. Live Mode can only be turned on by an admin who has 2FA enabled, re-enters their password and types an exact confirmation phrase. Trading is paused after any mode change.

Keep the same `DT_CREDENTIAL_ENCRYPTION_KEY` across restarts. Without it, a dev key is generated on every start, stored account passwords can no longer be decrypted, and start-up recovery will correctly block trading. The simulated broker's positions live in memory, so they also reset when the backend process restarts.

SQLite is for local demo and tests only. Production uses PostgreSQL through Alembic migrations (`alembic upgrade head`).

To connect **real MT5 broker accounts** on this Windows PC (Exness, Orbit, or any MT5 broker), see [`docs/local-mt5-worker-quickstart.md`](docs/local-mt5-worker-quickstart.md).

## Tests

```bash
deploy/run_tests.sh      # backend + worker suites, frontend type-check and build
```

The tests cover every scenario in spec §24:

- opposite execution with the same and with different lot sizes
- broker symbol mapping
- TP/SL by dollars, points, risk:reward and % of balance
- insufficient margin, a disconnected account, a rejected leg, a partial fill
- duplicate clicks
- an unknown broker response, and a timeout where the order actually filled (no duplicate is sent)
- combined target and combined max loss
- closing the remaining leg after a broker-side stop loss
- disconnection during an active trade, VPS restart with recovery, orphan detection
- the kill switch, including honest reporting when a close is not confirmed
- unauthorized access, credential secrecy, and protection of external positions

## What needs your environment

These items cannot be done from a cloud sandbox. See `docs/production-readiness.md`.

- A Windows VPS with one MT5 terminal per account, plus the worker service (`docs/windows-vps-setup.md`).
- Broker credentials, entered through the UI. They are encrypted with AES-256-GCM.
- A production secrets manager for `DT_CREDENTIAL_ENCRYPTION_KEY` and `DT_JWT_SECRET`.
- A domain name for HTTPS. Caddy issues the certificate automatically.
- SMTP, Telegram or WhatsApp Business credentials, if you want those alerts.
- **A real MT5 demo-account test run and the failure-recovery drills** before Live Mode is used. Live trading is **not** production-ready until those pass.
