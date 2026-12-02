# Production readiness checklist

**Status: NOT production-ready for live trading.** Phases 1–6 are implemented and pass automated tests against the simulator and a fake MT5 module. Live use requires the real-broker drills below.

## Done and verified in this build

| Area | Evidence |
|---|---|
| Two-account reverse execution, concurrent dispatch, latency and exec Δ measurement | `tests/test_execution.py` plus a headless-Chrome end-to-end run (`docs/screenshots`) |
| Idempotency and duplicate-click protection | `test_duplicate_clicks_*` |
| Reconciliation: timeouts, unknown responses, rejects, partials | `test_timeout_*`, `test_unknown_*`, `test_one_order_rejected_*`, `test_partial_*`, `test_retry_*` |
| TP/SL by money, points, price, % balance and RR; non-USD accounts; JPY pairs | `test_calc.py`, `test_dollar_*`, `test_points_*`, `test_non_usd_*` |
| Combined target, max loss, remaining-leg close | `test_combined_*`, `test_close_remaining_leg_*` |
| Restart recovery and orphan detection | `test_vps_restart_*`, `test_restart_*` |
| Emergency controls, including honest unconfirmed reporting | `test_emergency_*`, `test_kill_switch_*`, `test_pause_*` |
| Security: authn, authz, credentials, 2FA, sessions, live gating | `tests/test_security.py` |
| Worker protocol and MT5 bridge field mapping | `worker/tests/test_worker.py` with a fake MT5 module |
| Frontend type-check and production build | `npx tsc --noEmit`, `next build` |
| PostgreSQL migration | `alembic upgrade head` (SQLite run, PG SQL rendered to `docs/schema.sql`) |

## Safeguards added for Exness/Orbit readiness

| Gap | Status |
|---|---|
| MT5 demo/live + login/server re-check before orders | Done (worker + engine) |
| Gold/price distance ($) vs MT5 points clarity | Done (`price_distance` mode + UI labels + warnings) |
| Reconciliation when comments stripped/altered | Done (magic/symbol/volume/time fallback) |
| Bound preview token before Confirm | Done (120s TTL) |
| Concurrent new-group risk reservation | Done (`_reserved_open_legs`) |
| Partial-close group P&L in monitor | Done (realized of closed legs included) |
| Net-exposure UX for unequal lots | Done (Risk copy + preview residual warning) |
| Local worker quickstart (this PC) | Done — see `docs/local-mt5-worker-quickstart.md` |

## Must be completed before Live Mode

- [ ] Run the worker against **real MT5 demo accounts** (local PC or Windows VPS). Follow `docs/local-mt5-worker-quickstart.md`, then do all 12 drills below on every broker/symbol you will trade.
- [ ] Confirm each broker preserves (or truncates) order comments; fallback matching is in place — still verify on both brokers.
- [ ] Confirm filling modes (FOK/IOC/RETURN) and stops levels per broker symbol. Confirm `order_calc_profit` values against the terminal.
- [ ] Run against PostgreSQL in staging with `alembic upgrade head`. Run the backend test suite against PG as well (`DT_DATABASE_URL=postgresql+asyncpg://…`).
- [ ] Benchmark: record backend→worker RTT and order latency per broker. Set `max_execution_delay_ms` and `max_slippage_points` from the measured p95.
- [ ] Do a restore drill from backup, and a VPS reboot drill during market hours on demo.
- [ ] Load secrets from a secrets manager and complete `security-checklist.md`.
- [ ] Get written confirmation of every broker's terms on cross-account opposite positions and on credit/bonus usage.
- [ ] Get legal/compliance review for your jurisdiction if the platform manages funds for others. (Not legal advice.)

## Demo drill log (record Pass/Fail + date)

| # | Drill | Exness demo | Orbit demo | Notes |
|---|---|---|---|---|
| 1 | Reverse 0.01 / 0.10 / 1.00 lot | | | |
| 2 | Dollar TP/SL $250 at 0.50 lot | | | |
| 3 | Symbol mapping across brokers | | | |
| 4 | Worker stopped before trade → validation fails | | | |
| 5 | Worker stopped during active trade | | | |
| 6 | Port blocked mid-execute → Reconciliation Required | | | |
| 7 | VPS/PC reboot with active group | | | |
| 8 | Backend restart with active group | | | |
| 9 | Combined target / max loss | | | |
| 10 | Kill switch | | | |
| 11 | Market closed weekend | | | |
| 12 | Duplicate clicks / two tabs | | | |

## Known limitations of v1

- One backend replica. Redis fan-out is reserved but not implemented.
- Market orders only. There are no pending orders, so the kill switch has no managed pending orders to cancel.
- Trailing stops are server-side. They pause if the backend is down; the broker-side SL stays in place.
- The P&L summary cards add values across accounts as they are. With mixed account currencies the UI flags the totals instead of converting them.
- An MQL5 EA bridge is not included. The gateway interface is ready for it.
- AI modules (spec §27) are not implemented. The architecture keeps them outside the execution and risk path.
