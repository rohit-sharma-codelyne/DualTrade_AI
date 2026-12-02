# Local MT5 worker quickstart (this Windows PC)

Use this to connect **any MT5 broker** (Exness, Orbit, etc.) to DualTrade without a separate VPS first. One worker process = one MT5 terminal = one account.

## Prerequisites

1. Two portable MT5 installs, e.g. `C:\MT5\Exness\terminal64.exe` and `C:\MT5\Orbit\terminal64.exe`.
2. Log in once manually in each terminal. Enable **Algo Trading** and toolbar **AutoTrading**.
3. Note exact **login**, **server**, and Gold symbol (`XAUUSD` / `GOLD` / `XAUUSDm`).
4. DualTrade backend running on `http://127.0.0.1:8000` (Demo Mode for first tests).

## Start workers (foreground)

Open **two** PowerShell windows from the repo `worker\` folder.

**Worker A (Exness) — port 9101**

```powershell
cd C:\Users\DELL\Desktop\dualtrade-ai\worker
python -m pip install -r requirements.txt
.\start_local_worker.ps1 -Port 9101 -Secret "LOCAL_DEV_SECRET_EXNESS_CHANGE_ME_32"
```

**Worker B (Orbit) — port 9102**

```powershell
cd C:\Users\DELL\Desktop\dualtrade-ai\worker
.\start_local_worker.ps1 -Port 9102 -Secret "LOCAL_DEV_SECRET_ORBIT_CHANGE_ME_32CH"
```

Health check: open `http://127.0.0.1:9101/healthz` and `http://127.0.0.1:9102/healthz` — both should return `{"ok":true}`.

### Protocol-only test (no MT5 terminal installed)

Add `-DevFake` to each `start_local_worker.ps1` command. Fake workers accept password `good-pass`, server `Fake-Server`, and symbols `XAUUSD` / `GOLD`. Use this only to verify DualTrade ↔ worker RPC; replace with real terminals before broker demos.

## Register accounts in DualTrade (in-app)

Preferred: **MT5 Accounts → + Add New Account**. The app now:

1. Generates a **worker secret** and next free port (`9101+`).
2. Shows a **Copy** PowerShell start command.
3. Lets you **Check worker** (healthz + signed RPC).
4. **Save & Connect** (optional) after the worker is running.

Fill login / password / server / terminal path, choose Demo or Live, tick hedging terms, then save.

Manual field mapping (if you prefer):

| Field | Exness (A) | Orbit (B) |
|---|---|---|
| Connector | MT5 terminal worker | MT5 terminal worker |
| Login / password / server | From terminal | From terminal |
| Terminal path | `C:\MT5\Exness\terminal64.exe` | `C:\MT5\Orbit\terminal64.exe` |
| Worker URL | From app bootstrap (e.g. `http://127.0.0.1:9101`) | Next port |
| Worker secret | Generated in the app (copy once) | Generated in the app |
| Demo / Live | Demo first | Demo first |

Then: **Test** → symbol mapping if needed → trade (Live Mode required for live accounts).

## First opposite trade

1. **Risk Management**: set `max_net_exposure_lots` ≥ residual you allow (e.g. `0.10` for 0.70/0.78).
2. **Quick Trade**: A BUY + B SELL at **0.01** lot → Preview → Confirm.
3. Confirm tickets, fill prices, exec Δ, and group status **Active**.

## Production later

Use `install_worker.ps1` (NSSM service + firewall) on a Windows VPS when moving off this PC. Keep worker ports off the public internet.
