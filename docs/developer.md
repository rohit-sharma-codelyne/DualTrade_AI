# Developer documentation

## Layout

```
backend/app/
  config.py            settings (DT_* env vars)
  db.py, models.py     SQLAlchemy 2 async; 26 tables; ExactDecimal = NUMERIC (PG) / text (SQLite tests)
  schemas.py           request/response models
  security/            AES-256-GCM credential cipher, bcrypt + JWT + TOTP, RBAC
  gateway/             BrokerGateway contract, SimulatedGateway (demo), RemoteWorkerGateway, signed protocol
  engine/              calc (TP/SL, lots), manager (accounts), execution, risk, monitor, trailing, state
  services/            WebSocket event hub, notifications/audit/execution logs
  api/                 auth, accounts (+symbol mappings, account groups), trading (+positions/groups/pnl/risk),
                       system (emergency, mode, health, logs, notifications, settings), admin (users, templates,
                       reports, demo tooling)
backend/alembic/       migrations (0001 initial schema)
worker/dualtrade_worker/ bridge.py (MetaTrader5 wrapper, single thread), server.py (signed /rpc), protocol.py
frontend/app/          Next.js App Router pages; (app)/ group is authenticated
frontend/components/   ui primitives (shadcn-style), shell (nav, mode banner), trading (quick trade, preview, charts, emergency)
frontend/lib/          api client, WebSocket live provider, formatting
```

## API

- OpenAPI/Swagger: `GET /docs` on the backend. A static copy is in `docs/openapi.json` (68 paths).
- Auth: `Authorization: Bearer <jwt>`. Every token is bound to a server-side session that can be revoked and that has an idle timeout.
- Trading writes need an `Idempotency-Key` header.
- Errors: `{"detail": "..."}` or `{"detail": {"errors": [..]}}`. Validation errors never echo the submitted values.
- Financial numbers are serialized as **decimal strings**.
- Rate limits: login 10/min, trade 30/min per IP. The limiter is in-process; use Redis if you add replicas.

| Spec API | Endpoint |
|---|---|
| Authentication | `POST /api/auth/login`, `/2fa/verify`, `/logout`, `/forgot`, `/reset`, `GET /me` |
| Add / test / connect / disconnect account | `POST /api/accounts`, `/{id}/test`, `/{id}/connect`, `/{id}/disconnect`, `/{id}/reconnect` |
| Account info | `GET /api/accounts`, `/api/accounts/{id}` |
| Market prices | `GET /api/market/quote?account_id=&instrument=` |
| Validate / preview | `POST /api/trade/preview`, `/api/trade/quick/preview` |
| Execute reverse / multi | `POST /api/trade/quick`, `/api/trade/execute` |
| Modify / close position | `POST /api/positions/modify`, `/close`, `/close-selected`, `/breakeven`, `/trailing` |
| Close group / all managed | `POST /api/groups/{code}/close`, `/api/emergency/close-all` |
| Live positions / history / P&L | `GET /api/positions`, `/api/groups`, `/api/reports/summary`, `/api/pnl/combined` |
| Risk settings | `GET/PUT /api/risk/settings` |
| Emergency stop | `POST /api/emergency/kill`, `/pause`, `/resume` |
| System health | `GET /api/system/health` |

## WebSocket

`wss://host/ws?token=<jwt>`. Messages are `{"topic", "ts", "data"}`.

| Topic | Content |
|---|---|
| `snapshot` | Sent every second: accounts, totals, trading state |
| `account` | Account updates |
| `trade_group` | Status changes |
| `group_pnl` | Monitor ticks |
| `notification` | New notifications |
| `risk_event` | Risk events |
| `trading_state` | Pause, kill switch and mode changes |

Send `ping` to receive `pong`.

## Tests

```bash
cd backend && python -m pytest -q                              # 54 tests: execution, security, calc
cd .. && python -m pytest worker/tests -q -o asyncio_mode=auto # 3 tests: worker contract via fake MT5
```

Faults can be injected in Demo Mode through `POST /api/demo/fault?account_id=&fault=`. The available faults are:

- `reject:<retcode>`
- `timeout_filled`, `timeout_rejected`, `unknown_filled`
- `partial:<fraction>`
- `disconnect`
- `close_reject`, `close_timeout`
- `market_closed`, `market_open`

## Adding a gateway (for example an MQL5 EA bridge)

1. Implement `BrokerGateway` (`gateway/base.py`). Every order must carry `tag` as the comment and the magic number.
2. Return `OrderResult` with MT5 retcodes. Raise `GatewayError` whenever the outcome is unknown. The engine will reconcile.
3. Add a connector value and a factory branch in `AccountManager._default_factory`.
