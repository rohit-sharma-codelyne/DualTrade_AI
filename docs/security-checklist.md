# Security checklist

## Implemented in code

- [x] **MT5 passwords and worker secrets** are encrypted with AES-256-GCM, with the account login and server bound as associated data. Ciphertext is key-versioned (`k1:`). They are never returned by any API, and validation errors never echo submitted values (tested).
- [x] **Credential handling:**
  - passwords are absent from audit, execution and worker logs (tested)
  - unexpected errors return a generic message
  - the frontend stores only the JWT in `sessionStorage` and clears the password from memory after submit
- [x] **User passwords** use bcrypt (cost 12) and a strength policy. Accounts lock for 15 minutes after 5 failures.
- [x] **TOTP 2FA.** The TOTP secret is encrypted at rest.
- [x] **Sessions** are server-side, with idle and absolute timeouts, logout and remote revocation. Password reset revokes every session.
- [x] **Login history** records IP and user agent. The audit log covers account, risk, trade, mode and user changes.
- [x] **RBAC** for every endpoint (tested for viewer and trader). External positions need a separate permission.
- [x] **Live Mode** requires an admin with 2FA, password re-entry and a typed confirmation phrase. It never switches silently, and trading is paused after a switch.
- [x] **Worker RPC:**
  - HMAC-SHA256 over timestamp, nonce and body
  - 30-second freshness window and single-use nonces (tested for tamper, replay, stale time and wrong secret)
  - minimum secret length enforced, and the worker's docs/openapi endpoints are disabled
- [x] **Rate limiting** on login, 2FA, forgot/reset and trading. Request validation on every input.
- [x] **Security headers:** HSTS in production, nosniff, frame deny and no-referrer, from the API, Next.js and Caddy.
- [x] **Containers** run as non-root users.
- [x] **Notifications** never include credentials.

## Required at deployment

- [ ] Generate `DT_JWT_SECRET` (48+ random bytes) and `DT_CREDENTIAL_ENCRYPTION_KEY` (32 bytes, base64). Load them from a secrets manager such as Azure Key Vault, AWS Secrets Manager or Vault. Do not commit `.env`.
- [ ] In production, startup refuses to run without an encryption key. Back up the key separately from the database, because losing it means re-entering every broker password.
- [ ] Remove `DT_BOOTSTRAP_ADMIN_*` after first start, then enable 2FA for every admin and trader.
- [ ] Restrict `DT_CORS_ORIGINS` to your domain.
- [ ] Use a private network or VPN between the app server and the Windows VPS. Firewall worker ports to the backend IP (the installer does this) and use TLS on worker endpoints.
- [ ] Windows VPS: RDP only over VPN or with an IP allow-list, Network Level Authentication on, strong unique passwords, Defender on, and automatic reboots off.
- [ ] PostgreSQL is not exposed publicly. Use encrypted backups stored off-site (`deploy/backup.sh`).
- [ ] Enable `DT_ENVIRONMENT=production`, which turns on HSTS and refuses ephemeral keys.
- [ ] Review the audit log weekly, and rotate worker secrets and JWT secret on staff changes.
- [ ] Commission an independent penetration test before managing third-party funds.

## Key rotation

To rotate the credential key, add the new key as `k2`, re-encrypt every `mt5_accounts.password_enc`, `worker_secret_enc` and `users.totp_secret_enc`, then retire `k1`. The cipher supports several keys; you need a small admin script to do the re-encryption.
