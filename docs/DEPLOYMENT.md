# WorkCurriculum — On-Prem Deployment & Operations Guide

WorkCurriculum is designed to run **self-hosted on-prem** behind an internal TLS reverse proxy with whole-database **SQLCipher AES-256 encryption at rest**, **separate-key encrypted backups**, a **read-only container root filesystem**, and **outbound GitHub pack sync disabled by default**.

---

## 1. Security Architecture Summary

- **Encryption at Rest**: SQLCipher AES-256 (`sqlcipher3==0.6.5`, sole third-party runtime dependency) with `WC_REQUIRE_ENCRYPTION=1`, `PRAGMA cipher_memory_security = ON`, and `PRAGMA temp_store = MEMORY`.
- **Key Hygiene**: Raw 256-bit keys are **only** read from `0600` secret files (`WC_DB_KEY_FILE`, `WC_BACKUP_KEY_FILE`, mounted via `/run/secrets/*`). Passing keys via environment variables (`WC_DB_KEY` / `WC_BACKUP_KEY`) or storing key files inside the database data directory is actively refused.
- **Separate Backup Key**: Daily scheduled backups and `GET /api/admin/backup` archives re-encrypt snapshots via `sqlcipher_export` under a **distinct** backup key (`wc_backup_key`) with zero plaintext staging on disk.
- **Container Hardening**: Pinned Debian Bookworm slim Python 3.12 image, non-root `appuser` (pinned UID/GID `10001:10001`), `read_only: true`, `/tmp` mounted `noexec,nosuid`, `cap_drop: [ALL]`, `no-new-privileges:true`, loopback-only port `127.0.0.1:8080:8080`, and `WC_ALLOW_PACK_SYNC=0`.
- **HTTP Security Headers**: `Content-Security-Policy` (`frame-ancestors 'none'`, `form-action 'self'`, `script-src 'self'`, `object-src 'none'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, `Cross-Origin-Opener-Policy: same-origin`, `Permissions-Policy`, and conditional `Strict-Transport-Security: max-age=31536000; includeSubDomains` (emitted **only** on verified HTTPS traffic).

---

## 2. Generate Distinct 256-Bit Keys

Create a host-side `secrets/` directory **outside** the database data volume and generate two independent 256-bit raw hex keys:

```bash
mkdir -p secrets && chmod 700 secrets

# Primary SQLCipher database key
python3 scripts/rekey.py --generate-key --out secrets/wc_db_key

# Distinct backup archive encryption key (store an offline escrow copy!)
python3 scripts/rekey.py --generate-key --out secrets/wc_backup_key

# Assign ownership to the container's pinned UID/GID (10001:10001) for Linux Docker Compose
sudo chown 10001:10001 secrets/wc_db_key secrets/wc_backup_key
chmod 400 secrets/wc_db_key secrets/wc_backup_key
```

> **Escrow Warning**: Keep an encrypted offline copy of both `wc_db_key` and `wc_backup_key` in your organization's password manager or hardware vault. Losing the key renders the corresponding SQLCipher database permanently unrecoverable.

---

## 3. Start Hardened Docker Compose

Set `WC_PUBLIC_ORIGIN` to the exact HTTPS origin exposed by your internal reverse proxy (no trailing slash or path), then build and start the service:

```bash
export WC_PUBLIC_ORIGIN="https://workcurriculum.internal"
docker compose up -d --build
```

Verify container health:

```bash
docker compose ps
curl -fsS http://127.0.0.1:8080/api/health
# {"ok": true}
```

### First-Run Super Admin Bootstrap

Option A — **CLI (recommended for automated/headless deploys)**:

```bash
docker compose exec workcurriculum \
  python3 scripts/create_admin.py \
    --username orgadmin \
    --display-name "Org Admin" \
    --email "orgadmin@company.internal"
```

Option B — **One-time setup token in the browser**:
Check container logs for the one-time setup token (`docker compose logs workcurriculum`), open `https://workcurriculum.internal`, and complete initial Super Admin setup (then enroll TOTP MFA in Account Security).

---

## 4. TLS Reverse Proxy Configuration

`docker-compose.yml` binds WorkCurriculum strictly to `127.0.0.1:8080` with `TRUST_PROXY=1` and `WC_PUBLIC_ORIGIN=https://workcurriculum.internal`. Terminate TLS at an internal reverse proxy and forward `Host`, `X-Forwarded-Proto`, and `X-Forwarded-For`.

> **Important**: Never enable `TRUST_PROXY=1` if WorkCurriculum is reachable directly without a trusted reverse proxy stripping/overwriting `X-Forwarded-*` headers.

### Caddy (`Caddyfile`)

```caddyfile
workcurriculum.internal {
    # Use your internal enterprise CA / ACME server or static cert/key:
    # tls /etc/caddy/certs/workcurriculum.crt /etc/caddy/certs/workcurriculum.key
    tls internal

    reverse_proxy 127.0.0.1:8080 {
        header_up Host {host}
        header_up X-Forwarded-Proto {scheme}
        header_up X-Forwarded-For {remote_host}
    }
}
```

### Nginx (`/etc/nginx/conf.d/workcurriculum.conf`)

```nginx
server {
    listen 80;
    server_name workcurriculum.internal;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    server_name workcurriculum.internal;

    ssl_certificate     /etc/nginx/certs/workcurriculum.crt;
    ssl_certificate_key /etc/nginx/certs/workcurriculum.key;
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers on;

    client_max_body_size 4m;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host              $host;
        proxy_set_header X-Forwarded-Host  $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For   $remote_addr;
        proxy_read_timeout 60s;
    }
}
```

### Verifying HTTPS Headers & Cookies

Once your proxy is up, confirm security headers and `__Host-wc_session` enforcement:

```bash
curl -fsSI https://workcurriculum.internal/ | grep -iE \
  "content-security-policy|strict-transport-security|x-frame-options|cross-origin-opener-policy|permissions-policy"
```

---

## 5. Backup, Restore & Key Rotation Runbooks

### 5.1 Scheduled & On-Demand Encrypted Backups

With `WC_BACKUP_DIR=/app/backups` and `WC_BACKUP_INTERVAL_HOURS=24` (default in `docker-compose.yml`), WorkCurriculum writes daily encrypted `.zip` backups (`workcurriculum-backup-YYYYMMDD-HHMMSS.zip`) re-encrypted under `wc_backup_key` and prunes archives older than `WC_BACKUP_RETENTION_DAYS` (default `30`).

To trigger an on-demand CLI backup:

```bash
docker compose exec workcurriculum \
  python3 scripts/backup_db.py \
    --db /app/data/workcurriculum.db \
    --db-key-file /run/secrets/wc_db_key \
    --backup-key-file /run/secrets/wc_backup_key \
    --backup-dir /app/backups
```

Copy `/app/backups/*.zip` to off-host storage (NFS, object storage, or enterprise backup agent). Never store `secrets/wc_backup_key` in the same storage bucket as the backups.

> **Backup Scope**: Each `.zip` archive contains the encrypted SQLCipher database (`workcurriculum.db`), `backup-manifest.json`, and any custom skills authored under `/app/packs-local/local-custom/`. If you also drop whole third-party packs into `/app/packs-local/<pack-id>/`, back up the `workcurriculum_packs_local` volume (or keep those packs in Git) separately.

### 5.2 Restoring a Backup (Disaster Recovery & Periodic Drill)

1. Stop the running server before replacing the live database:
   ```bash
   docker compose stop workcurriculum
   ```
2. Restore the encrypted archive into a fresh database encrypted under your target DB key (you can restore onto a newly generated DB key!) and restore `packs/local-custom/` into your local packs directory:
   ```bash
   python3 scripts/restore_backup.py \
     --backup /path/to/workcurriculum-backup-YYYYMMDD-HHMMSS.zip \
     --backup-key-file /path/to/secrets/wc_backup_key \
     --dest-db /path/to/restored/workcurriculum.db \
     --db-key-file /path/to/secrets/wc_db_key_new \
     --packs-local-dir /path/to/packs-local
   ```
   `scripts/restore_backup.py` verifies the ciphertext header, `PRAGMA integrity_check`, and `PRAGMA user_version` before finalizing the restored DB.
3. Place the restored database into the data volume (and update `secrets/wc_db_key` if you restored under a new DB key), then start the stack:
   ```bash
   docker compose up -d workcurriculum
   ```

### 5.3 Rotating the Live Database Key (`scripts/rekey.py`)

1. Generate a new 256-bit key:
   ```bash
   python3 scripts/rekey.py --generate-key --out secrets/wc_db_key.next
   chmod 600 secrets/wc_db_key.next
   ```
2. Stop the container so no writes occur during rekeying:
   ```bash
   docker compose stop workcurriculum
   ```
3. Take a pre-rotation encrypted backup (`scripts/backup_db.py`), then rotate the DB key:
   ```bash
   python3 scripts/rekey.py \
     --db /path/to/workcurriculum.db \
     --old-key-file secrets/wc_db_key \
     --new-key-file secrets/wc_db_key.next
   ```
4. Atomically swap the secret file and restart:
   ```bash
   mv secrets/wc_db_key.next secrets/wc_db_key
   sudo chown 10001:10001 secrets/wc_db_key
   chmod 400 secrets/wc_db_key
   docker compose up -d workcurriculum
   ```

### 5.4 Migrating an Existing Plaintext SQLite Database

To upgrade a legacy unencrypted SQLite database to SQLCipher AES-256 encryption:

```bash
python3 scripts/rekey.py --generate-key --out secrets/wc_db_key
chmod 600 secrets/wc_db_key

python3 scripts/rekey.py \
  --encrypt-plaintext \
  --db /path/to/workcurriculum.db \
  --new-key-file secrets/wc_db_key
```

Verify the resulting file is encrypted (not plaintext `SQLite format 3`), remove any leftover plaintext backups securely, and start with `WC_REQUIRE_ENCRYPTION=1`.

---

## 6. Environment Variable Reference

| Variable | Default | Purpose |
|---|---|---|
| `HOST` | `0.0.0.0` | Bind address inside the container (`docker-compose.yml` publishes `127.0.0.1:8080` only). |
| `PORT` | `8080` | Listening HTTP port. |
| `WC_DB_PATH` | `data/workcurriculum.db` | Path to the SQLite/SQLCipher database (`LC_DB_PATH` legacy fallback). |
| `WC_PACKS_CORE_DIR` | *(unset)* | Read-only image-bundled core packs directory (`/app/packs-core` in Docker). |
| `WC_PACKS_LOCAL_DIR` | `packs/` | Writable local custom packs directory (`/app/packs-local` in Docker). |
| `WC_REQUIRE_ENCRYPTION` | `0` (`1` in Docker) | Fail closed if `sqlcipher3` or a valid `WC_DB_KEY_FILE` is unavailable, or if an existing DB is plaintext. |
| `WC_DB_KEY_FILE` | `/run/secrets/wc_db_key` *(when encryption required)* | Path to the 256-bit DB key file (`0600`, outside the DB data dir). |
| `WC_BACKUP_KEY_FILE` | `/run/secrets/wc_backup_key` *(if present)* | Path to the distinct 256-bit backup key file (`0600`, outside the DB data dir). |
| `WC_BACKUP_DIR` | *(unset; `/app/backups` in Docker)* | Directory for scheduled encrypted `.zip` backups (unset disables the background scheduler). |
| `WC_BACKUP_INTERVAL_HOURS` | `24` | Hours between scheduled encrypted backups (minimum `0.01`). |
| `WC_BACKUP_RETENTION_DAYS` | `30` | Days to retain scheduled backup archives before pruning. |
| `WC_BACKUP_MIN_KEEP` | `7` | Minimum number of most recent backup archives always retained during pruning. |
| `WC_BACKUP_ON_START` | `0` | Set `1` to force an immediate backup on startup even when a recent archive exists. |
| `WC_ALLOW_PACK_SYNC` | `1` (`0` in Docker) | Set `0`/`false`/`no`/`off` to block all outbound GitHub pack sync APIs (`403`) while keeping local curriculum editing enabled. |
| `WC_PUBLIC_ORIGIN` | *(unset)* | Exact external origin (`https://workcurriculum.internal`, no path/query/fragment). Drives CSRF `Origin` checks, OIDC `redirect_uri`, Secure cookies, and HSTS. |
| `TRUST_PROXY` | `0` (`1` in Docker Compose) | Trust `X-Forwarded-Proto`, `X-Forwarded-Host`, and `X-Forwarded-For` from the reverse proxy. Keep `0` when exposed directly. |
| `WC_SECURE_COOKIES` | `0` | Force `__Host-wc_session` `Secure` cookies and HSTS regardless of proxy headers. |
| `WC_OIDC_TENANT_ID` | *(unset)* | Microsoft Entra ID single-tenant UUID for OIDC SSO (callback: `/api/auth/oidc/entra/callback` or legacy `/api/auth/oidc/callback`). |
| `WC_OIDC_CLIENT_ID` | *(unset)* | Microsoft Entra ID application client ID. |
| `WC_OIDC_CLIENT_SECRET_FILE` | *(unset)* | Secret file containing the Entra OIDC client secret (preferred over `WC_OIDC_CLIENT_SECRET`). |
| `WC_OIDC_LABEL` | `Microsoft` | Optional button label override for Entra SSO. |
| `WC_GOOGLE_CLIENT_ID` | *(unset)* | Google OAuth/OIDC client ID (callback: `/api/auth/oidc/google/callback`). Can be enabled alongside Entra ID. |
| `WC_GOOGLE_CLIENT_SECRET_FILE` | *(unset)* | Secret file containing the Google OIDC client secret (preferred over `WC_GOOGLE_CLIENT_SECRET`). |
| `WC_GOOGLE_HOSTED_DOMAIN` | *(unset)* | Comma-separated Google Workspace domain(s) enforced via the `hd` ID-token claim (e.g. `corp.example.com`) to reject personal `@gmail.com` accounts. |
| `WC_GOOGLE_LABEL` | `Google` | Optional button label override for Google SSO. |
| `WC_GENERIC_OIDC_ISSUER` | *(unset)* | Generic OIDC issuer `https://` URL (Okta, Keycloak, Authentik, Auth0, etc.; callback: `/api/auth/oidc/oidc/callback`). |
| `WC_GENERIC_OIDC_AUTHORIZE_URL` | *(unset)* | Generic OIDC authorization endpoint (`https://`). |
| `WC_GENERIC_OIDC_TOKEN_URL` | *(unset)* | Generic OIDC token endpoint (`https://`). |
| `WC_GENERIC_OIDC_CLIENT_ID` | *(unset)* | Generic OIDC client ID. |
| `WC_GENERIC_OIDC_CLIENT_SECRET_FILE` | *(unset)* | Secret file containing the generic OIDC client secret (preferred over `WC_GENERIC_OIDC_CLIENT_SECRET`). |
| `WC_GENERIC_OIDC_LABEL` | `SSO` | Button label for the generic OIDC provider (e.g. `Okta`, `Keycloak`). |
| `WC_LOCAL_AUTH` | `enabled` | Local password login mode: `enabled`, `admins-only`, or `disabled` (break-glass Super Admin always allowed). |
| `WC_ADMIN_MFA_REQUIRED` | `1` | Require TOTP MFA for local-only Super Admins (prevents disabling TOTP). |
| `WC_SESSION_IDLE_MINUTES` | `60` | Sliding session idle timeout in minutes. |
| `WC_SESSION_ABSOLUTE_HOURS` | `12` | Maximum absolute session lifetime in hours. |
| `WC_SETUP_TOKEN` | *(auto-generated once)* | Optional pre-shared one-time bootstrap token when `users` is empty. |
| `WC_MAX_CONCURRENT_REQUESTS` | `64` | Bounded concurrent request thread limit (`503` + `Retry-After` on saturation). |
| `WC_ACCESS_LOG` | `1` | Emit PII-free JSON-line access logs to stdout (`0` disables). |
