# Windows VPS installation and deployment guide (MT5 workers)

## 1. Provision

- Windows Server 2019 or 2022, at least 4 vCPU and 8 GB RAM for up to about 10 terminals. Choose a datacenter close to your brokers' trade servers (London LD4 or NY4 for most FX/CFD brokers). Lower round-trip time also makes the gap between legs smaller.
- Static private IP. Put the VPS and the application server on the same private network, or connect them with WireGuard or an IPsec tunnel. **Never expose worker ports to the internet.**
- Set the time zone to UTC and enable NTP (`w32tm /config /syncfromflags:manual /manualpeerlist:"time.windows.com" /update`). The Linux server must sync time too, because latency numbers depend on synchronized clocks.
- Turn off automatic reboots for Windows Update. Schedule patching for when markets are closed.

## 2. Install MT5 terminals (one per account)

1. Download the broker's MT5 installer. Install it into a separate folder per account, for example `C:\MT5\AccountA` and `C:\MT5\AccountB`.
2. Start each terminal once in portable mode (`terminal64.exe /portable`) and log in manually to confirm the server name.
3. In each terminal, open **Tools → Options → Expert Advisors** and tick **Allow algorithmic trading**.
4. Turn on **AutoTrading** in the toolbar.
5. Close the terminal. The worker starts it through `MetaTrader5.initialize(path=…, portable=True)`.

## 3. Install the worker

```powershell
# as Administrator
winget install Python.Python.3.12
# copy the repo's worker\ folder to C:\dualtrade\worker
cd C:\dualtrade\worker
# NSSM: https://nssm.cc/download, put nssm.exe on PATH
.\install_worker.ps1 -Name AccountA -Port 9101 -BindIp 10.0.0.5 -BackendIp 10.0.0.2 `
   -CertFile C:\dualtrade\certs\worker.pem -KeyFile C:\dualtrade\certs\worker.key
.\install_worker.ps1 -Name AccountB -Port 9102 -BindIp 10.0.0.5 -BackendIp 10.0.0.2 `
   -CertFile C:\dualtrade\certs\worker.pem -KeyFile C:\dualtrade\certs\worker.key
```

Each run installs an auto-start service with restart-on-failure and log rotation. It also adds a firewall rule that allows only the backend IP, and prints a **worker secret**. Store the secret in your password manager.

**TLS certificate.** Use your internal CA, or create a self-signed certificate and pin it on the backend. The default is to verify certificates. For a private CA, set the CA bundle through `SSL_CERT_FILE` in the backend container. If the link already runs inside WireGuard, plain HTTP on the tunnel interface is acceptable. Requests are signed with HMAC-SHA256 and protected against replay in either case.

## 4. Register the accounts in the web app

On the **MT5 Accounts** screen, click **Add New Account** and fill in:

- **Connector:** MT5 terminal worker
- **Login, password and server:** exactly as used in the terminal
- **Terminal path:** for example `C:\MT5\AccountA\terminal64.exe`
- **Worker URL:** for example `https://10.0.0.5:9101`
- **Worker secret:** from step 3

Then:

1. Click **Connect**, then **Test**. Check the round-trip time, server and leverage.
2. If brokers name symbols differently (`GOLD`, `XAUUSDm`, and so on), add **symbol mappings** and click **Validate** against a reference account. Contract size, base asset and profit currency must match.
3. Open the account details. Tick the broker-terms acknowledgement **only** after you have confirmed the broker allows opposite positions across separate accounts, including under any credit or bonus terms.

## 5. Mandatory demo-account test plan (before Live Mode)

Run every drill on **real broker demo accounts**:

| # | Drill | Expected |
|---|---|---|
| 1 | Reverse trade at 0.01, 0.10 and 1.00 lot on each symbol you intend to trade | `Active`. Ticket, fill price and latency recorded. Exec Δ shown. |
| 2 | Dollar TP/SL of $250 at 0.50 lot | Broker-side SL/TP present. Values match the preview within one tick. |
| 3 | Different brokers or symbol names (mapping) | Correct broker symbol on each leg |
| 4 | Stop the worker service for Account B, then trade | Validation fails and no orders are sent |
| 5 | Stop Account B's worker *during* an active trade | Monitor takes no action. Alert on disconnect. Auto-reconnect when the service is back. |
| 6 | Block the worker port with the firewall right after clicking execute | Group `Reconciliation Required` with no duplicate order. Unblock the port, then click **Re-check broker state**. |
| 7 | Reboot the VPS with an active group | On backend restart, recovery shows the group `Active`. Trading is blocked until recovery completes. |
| 8 | Restart the backend container with an active group | Same as 7 |
| 9 | Combined target / max loss | Both legs closed and confirmed. Realized P&L recorded. |
| 10 | Kill switch | Every managed position closed and confirmed. External positions untouched. |
| 11 | Market closed (weekend) | Validation fails cleanly |
| 12 | Duplicate clicks or two browser tabs | One trade group only |

Record the results in `docs/production-readiness.md`.

## 6. Operations

- **Logs:** `C:\dualtrade\worker\logs\DualTradeWorker-*.log`, and the **Execution Logs** screen in the web app.
- **Services:** `nssm restart DualTradeWorker-AccountA`.
- **Upgrade a worker:** do it when no groups are open. Pause trading, stop the service, replace the files, start the service, then resume.
- **Terminal crash:** NSSM restarts the worker, the backend reconnects automatically, and the monitor never acts on incomplete data.
