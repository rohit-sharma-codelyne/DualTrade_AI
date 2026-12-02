# Live MT5 on a shared Linux server (Windows worker host)

DualTrade’s web app runs on **Linux** (`deploy/docker-compose.public.yml`). **MT5 terminals and workers cannot run inside that stack.** For real broker accounts (demo or live), run workers on a **Windows** machine that the Linux server can reach on TCP (ports `9101`, `9102`, …).

Testers in the browser **do not** run PowerShell. Only the **admin** sets up the Windows host once.

## 1. Update the Linux app server

```bash
cd /opt/dualtrade-ai
git pull
sh deploy/up-public.sh
```

Open: `http://187.77.184.102:8080` (or your `PUBLIC_ORIGIN` in `deploy/public.env`).

## 2. Tell the app where workers live

On the Linux server, edit `deploy/public.env`:

```env
WORKER_PUBLIC_HOST=203.0.113.50
```

Use the **public or VPN IP** of your Windows MT5 server (not the Linux app IP unless workers really run on the same box). Re-deploy:

```bash
cd /opt/dualtrade-ai/deploy
docker compose --env-file public.env -f docker-compose.public.yml up -d --build
```

New MT5 accounts will default to `http://<WORKER_PUBLIC_HOST>:9101`.

## 3. One-time Windows MT5 server setup (admin)

1. **Windows Server or PC** with MetaTrader 5 installed (one portable folder per account).
2. Clone or copy the `worker/` folder from this repo to e.g. `C:\dualtrade\worker`.
3. **Firewall**: allow inbound TCP on worker ports **only from** the Linux app IP (`187.77.184.102`).

   Example (PowerShell as Administrator):

   ```powershell
   New-NetFirewallRule -DisplayName "DualTrade workers from VPS" -Direction Inbound -Protocol TCP `
     -LocalPort 9101-9110 -RemoteAddress 187.77.184.102 -Action Allow
   ```

4. For each account, start a worker (foreground test):

   ```powershell
   cd C:\dualtrade\worker
   python -m pip install -r requirements.txt
   .\start_local_worker.ps1 -Port 9101 -HostAddress 0.0.0.0 -Secret "paste-same-secret-as-in-the-app"
   ```

   Production: use `worker/install_worker.ps1` with `-BindIp` (Windows LAN IP) and `-BackendIp 187.77.184.102`.

5. From the **Linux server**, verify reachability:

   ```bash
   curl -s http://203.0.113.50:9101/healthz
   ```

## 4. Users add live accounts (browser only)

1. **MT5 Accounts → + Add New Account** — login, password, broker server, **Live** if needed.
2. Worker URL should match `http://<WORKER_PUBLIC_HOST>:9101` (admin may run the worker first).
3. **Check worker** → **Save** → **Connect**.

For **shared testing without MT5**, use **Demo Account A / B** (simulator). They auto-connect on server startup when `DT_AUTO_CONNECT_SIMULATOR=true`.

## 5. Enable live trading (admin)

1. **Settings** → switch platform to **Live Mode** (2FA + confirmation phrase).
2. Mark accounts as **Live** only when using real funds; live accounts stay blocked while the platform is in Demo Mode.

## Quick reference

| Who        | What |
|-----------|------|
| Testers   | Browser only; simulator A/B for buy/sell |
| Admin     | `git pull` + `deploy/up-public.sh`; `WORKER_PUBLIC_HOST`; Windows workers |
| Linux VPS | App on `:8080`; workers **not** on `127.0.0.1` |