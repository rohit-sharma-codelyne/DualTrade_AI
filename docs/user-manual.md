# User manual

## Roles

| Role | Can do |
|---|---|
| Super Admin | Everything, including managing external positions and other super admins |
| Admin | Accounts, risk settings, users, settings, Live Mode activation, trading |
| Trader | Execute, close and modify trades; use emergency controls; manage templates; view logs |
| Viewer | Read-only |

Per-user permission overrides can be set through the Users API.

## Signing in

Sign in with email and password. If two-factor authentication is on, you then enter a 6-digit code. Sessions expire after the idle timeout (30 minutes by default). Five failed passwords lock the account for 15 minutes. You can turn on 2FA and revoke other sessions under **Settings**.

## Demo Mode and Live Mode

The coloured banner at the top of every screen shows the current mode.

- **Demo Mode** allows simulated accounts and real broker *demo* accounts.
- **Live Mode** allows only accounts marked Live. It requires 2FA, your password and the phrase `ENABLE LIVE TRADING`, and every execution asks for an extra confirmation.
- Trading is paused after any mode switch. Resume it from **Emergency Control**.

## Placing a reverse trade (Quick Trade)

1. Choose Account A, Account B and the instrument (XAUUSD by default).
2. Set the lot size. Use one lot for both accounts or a lot per account, and optionally apply each account's multiplier. Lots are checked against the broker's min/max/step. They are never rounded silently.
3. Set the target and stop loss. Each can be a dollar amount, points, an exact price, a percentage of balance, or a risk:reward ratio. Use the override option to set them per account.
4. Optionally set a group profit target or group maximum loss, choose what happens if a leg fails, and choose whether to auto-close the remaining leg.
5. Click **ACCOUNT A BUY + ACCOUNT B SELL** or **ACCOUNT A SELL + ACCOUNT B BUY**.
6. Review the preview: symbols, bid/ask, estimated entries, TP/SL prices and dollar estimates, margin, spread and spread cost. Click **Confirm & Execute**.
7. The result shows each leg's fill price, slippage, latency and ticket, and the **execution time difference** between accounts.

Clicking twice cannot create two trades. Each preview carries a single idempotency key, and the server also blocks identical requests sent within a few seconds.

Dollar targets and stops are **estimates**. Slippage, gaps, spreads, commission and swap mean the realized result can differ. Net P&L is shown separately from gross P&L.

## Multi-account trading

On **Multi-Account** you can choose four-account (B/S/S/B), master and followers (same or reverse direction, with lot multipliers), or a custom setup. You set direction, lot, target and stop for each account. Any configuration can be saved as a template.

## Live Positions

Filter by account, symbol, side, trade group, profit/loss or source.

- **DualTrade** positions can be closed, closed as a pair, modified, moved to break-even, or given a server-side trailing stop.
- **External** positions are read-only unless a super admin explicitly authorizes changes.

## Trade Groups

Statuses run Created → Validating → Executing → Active → Closing → Closed. Other statuses are **Failed**, **Partially Executed** and **Reconciliation Required**.

When a group needs reconciliation, the broker state is uncertain or a close was not confirmed. Check the positions in the terminal, then click **Re-check broker state**.

## Emergency Control

| Control | What it does |
|---|---|
| Pause | Blocks new orders. Existing positions stay monitored. |
| Resume | Allowed only when every account is healthy and no group needs reconciliation |
| Close all managed | Attempts to close every application-managed position |
| Kill switch | Pause plus close all managed plus critical alerts |

A close counts as successful only when the broker confirms it. Anything unconfirmed is listed in red.

**Active trading blocks** come from unmatched executions, orphan positions found at restart, or unreachable accounts. Acknowledge them only after you have checked the broker.

## Reports

**Trade History** supports daily, weekly, monthly or custom ranges by account and symbol, with export to CSV, Excel or PDF. **Analytics** shows daily P&L, equity curves, drawdown, account comparison and execution-time-difference trends.

## Notifications

The in-app notification center is always on. You can also allow browser notifications. Telegram, email and WhatsApp Business are sent when the server is configured for them. Messages never contain credentials.
