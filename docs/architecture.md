# Architecture

```
Browser (Next.js) ──HTTPS/WSS──► Caddy ──► FastAPI backend (single coordinator process)
                                              │  ├─ Auth / RBAC / 2FA / sessions
                                              │  ├─ Execution engine  (deterministic)
                                              │  ├─ Risk engine + Group monitor + Trailing manager
                                              │  ├─ Account manager (1 persistent gateway per account)
                                              │  └─ PostgreSQL (state, audit, history)
                                              │
                         HMAC-signed RPC over TLS / private tunnel, keep-alive connections
                                              ▼
                         Windows VPS ─ Worker A (process) ─ MT5 terminal A ─► Broker A
                                     ─ Worker B (process) ─ MT5 terminal B ─► Broker B
                                     ─ …one worker + terminal per account
```

## Why one backend process

The execution coordinator holds the idempotency locks, the per-group close locks and the monitor loops. Run exactly **one** backend replica. The MT5 workers are the parallel, independent units: each one is its own OS process with its own terminal and its own persistent broker connection. Accounts are never switched inside a terminal. Scaling to 4, 10, 20 or more accounts means adding worker processes and terminals, not backend replicas. The backend's load per account is a few small RPCs per second.

## Order path (spec §9)

1. The request arrives with an `Idempotency-Key` header. A unique constraint plus an in-process lock means repeated clicks return the same trade group. An identical payload sent within the duplicate window with a new key is rejected with HTTP 409.
2. A trade group `DT-YYYYMMDD-NNNNNN` is created.
3. Every leg is validated **in parallel**:
   - worker heartbeat freshness
   - symbol mapping (it must be validated)
   - contract specification and trade mode
   - volume against min/max/step
   - tick freshness and spread
   - TP/SL prices, computed from the broker's own tick value and then refined with `order_calc_profit`
   - USD→account-currency conversion
   - `order_check` for margin and stops
4. The risk engine runs its pre-trade checks:
   - Demo/Live separation
   - lot limits and net exposure (in contract units, so different contract sizes are caught)
   - spread, free margin, margin level and equity
   - session window, daily/hourly/floating loss, and trade and position counts
   - broker-terms acknowledgement for hedged groups
5. **Dispatch.** One asyncio task per leg waits on a shared barrier and is released in the same event-loop tick. Each leg goes to its own worker over its own connection. Request and response wall-clock times (UTC) and monotonic timers are recorded.
6. **Classification.** `DONE` means filled, `DONE_PARTIAL` means partial, and definitive broker rejections mean rejected. Anything else, including a timeout, an unreachable worker or `ERROR`, is **UNKNOWN**.
7. **Reconciliation.** UNKNOWN legs are resolved by querying the broker for deals and positions that carry the leg's unique tag (the MT5 comment) and the application's magic number. If the broker is reachable and shows nothing after N attempts, the leg is confirmed *not executed*. If the broker stays unreachable, the leg stays UNKNOWN and the group goes to `Reconciliation Required`.
8. **Protection.** Broker-side SL/TP are recalculated from the actual fill price when the mode is relative, then modified and verified. If they cannot be verified, a critical alert is raised.
9. Results are persisted, events are pushed over WebSocket, and notifications are sent.

## Unmatched exposure (spec §10)

| Situation | Behaviour |
|---|---|
| All legs rejected | Group `Failed`. There is no exposure and trading is not blocked. |
| Some legs filled and others rejected or partial (default `close_unmatched`) | Trading is blocked and a critical alert is sent. The broker is reconciled, then every filled leg is closed, and each close is confirmed against broker positions. Trading is unblocked only when the flatten is confirmed. |
| `retry_failed` | The engine re-confirms with the broker that no position exists for the leg's tag (original or retry), then retries once with tag `…R`. If that fails, it falls back to closing. |
| `block_only` | Trading is blocked and a critical alert is sent. The group is marked `Reconciliation Required` for manual handling. |
| Any leg still UNKNOWN | Nothing is retried or replaced. The group is `Reconciliation Required`, trading is blocked, and a critical alert is sent. |

A close is reported as successful only after the position is gone from the broker's position list. An unconfirmed close leaves the group in `Reconciliation Required` with a critical alert.

## Restart recovery

On start-up `recovering=true` blocks new orders. The engine then:

1. Reconnects all accounts.
2. Reconciles every non-terminal group: pending or unknown legs are resolved by tag, and the open/closed state is checked.
3. Finalizes groups that closed while the server was down, using broker deals for realized P&L.
4. Flags unbalanced groups.
5. Detects *orphan* managed positions (the app's magic number but no linked group) and blocks trading until someone reviews them.

New trades are enabled only after all of this.

## Group monitor

The monitor polls positions per account every 500 ms by default, and never acts when any leg's account is unreachable. It estimates net P&L as profit + swap + entry commission + estimated exit commission. It:

- closes the group at the combined target or combined max loss
- closes the remaining legs when the broker closed one leg (TP, SL, stop-out or manual) and the group has that option enabled
- finalizes the group when every leg is gone
- enforces daily, floating and margin-level limits by pausing trading and alerting

## Broker comment caveat

Some brokers overwrite or truncate MT5 comments. Leg tags are at most 20 characters, within the 31-character limit. Verify on your brokers' demo servers that comments survive. If a broker strips them, reconciliation must fall back to matching on magic number, symbol, volume and time window, which is a documented extension point in `ExecutionEngine.reconcile_leg`.

## Scaling and the optional EA bridge

The `BrokerGateway` interface (`backend/app/gateway/base.py`) is the only contract the engine depends on. An MQL5 Expert Advisor bridge, for example over ZeroMQ, can be added as a third gateway implementation without touching the engine. It is **not** included in v1.
