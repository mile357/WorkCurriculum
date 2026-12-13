# WorkCurriculum — Build, Deployment & Operations Guide

WorkCurriculum is engineered to run **self-hosted on-prem** — on a single Linux VM, bare-metal host, or hardened container — with **SQLCipher AES-256 encryption at rest**, **separate-key encrypted backups**, **multi-provider OIDC SSO**, **zero outbound telemetry**, and **zero outbound LLM calls**.

This guide covers every step from first build through production hardening, encryption, backups, disaster recovery, TLS reverse proxies, and enterprise SSO.

---

## Table of Contents

1. [Architecture & Security Posture](#1-architecture--security-posture)
2. [Choosing a Deployment Topology](#2-choosing-a-deployment-topology)
3. [Encryption at Rest Setup (SQLCipher AES-256)](#3-encryption-at-rest-setup-sqlcipher-aes-256)
4. [Option A: Hardened Container Deployment (Docker Compose / Podman)](#4-option-a-hardened-container-deployment-docker-compose--podman)
5. [Option B: Bare-Metal / Linux VM Deployment (`systemd`)](#5-option-b-bare-metal--linux-vm-deployment-systemd)
6. [Option C: Local Evaluation / Development Setup](#6-option-c-local-evaluation--development-setup)
7. [TLS Reverse Proxy Configuration (Caddy & Nginx)](#7-tls-reverse-proxy-configuration-caddy--nginx)
8. [First-Run Admin Bootstrap, MFA & Team Provisioning](#8-first-run-admin-bootstrap-mfa--team-provisioning)
9. [Enterprise SSO Setup (Entra ID, Google Workspace & Generic OIDC)](#9-enterprise-sso-setup-entra-id-google-workspace--generic-oidc)
10. [Encrypted Backups, Disaster Recovery & Key Rotation](#10-encrypted-backups-disaster-recovery--key-rotation)
11. [Air-Gapped Deployments, Pack Storage & Upgrades](#11-air-gapped-deployments-pack-storage--upgrades)
12. [Logging, Monitoring, Scale & Troubleshooting](#12-logging-monitoring-scale--troubleshooting)
13. [Complete Environment Variable Reference](#13-complete-environment-variable-reference)

---

## 1. Architecture & Security Posture

```text
                       HTTPS (TLS 1.2/1.3)
  Team Browsers  ─────────────────────────────►  Internal Reverse Proxy (Caddy / Nginx)
                                                       │  HTTP on 127.0.0.1:8080
                                                       ▼
                                                 WorkCurriculum (Python 3 stdlib + sqlcipher3)
                                                  ├── /run/secrets/wc_db_key       (256-bit DB key, 0400)
                                                  ├── /run/secrets/wc_backup_key   (distinct 256-bit backup key)
                                                  ├── /app/data/workcurriculum.db  (SQLCipher AES-256, WAL mode)
                                                  ├── /app/packs-core/             (read-only bundled packs)
                                                  ├── /app/packs-local/            (writable custom packs)
                                                  └── /app/backups/                (daily re-encrypted .zip archives)
```

### Core Security Controls Built Into the Server
- **Minimal Dependency Surface**: Python 3.9+ standard library (`ThreadingHTTPServer` with bounded concurrency) + vanilla ES modules/CSS/SVG. The **sole required third-party runtime dependency** is `sqlcipher3==0.6.5`. Zero web frameworks, zero ORMs, zero external CDNs or fonts, and offline TOTP QR generation.
- **Whole-Database Encryption at Rest**: When `WC_REQUIRE_ENCRYPTION=1`, every connection enforces SQLCipher AES-256 (`PRAGMA key = "x'<64-hex>'"`, `PRAGMA cipher_memory_security = ON`, `PRAGMA temp_store = MEMORY`) and fails closed if `sqlcipher3` is missing, a key file is missing, or the DB file is plaintext SQLite.
- **Strict Key Hygiene**: Keys are **only** read from regular `0400`/`0600` files (`WC_DB_KEY_FILE`, `WC_BACKUP_KEY_FILE`) stored **strictly outside the database directory**. Setting `WC_DB_KEY` or `WC_BACKUP_KEY` environment variables is actively refused at startup so secrets never leak into `docker inspect`, `/proc/<pid>/environ`, or shell history.
- **Separate Backup Encryption Key**: Both scheduled backups and Admin UI downloads (`GET /api/admin/backup`) re-encrypt snapshots via `sqlcipher_export` under a **distinct** `wc_backup_key` with zero plaintext staging on disk.
- **Deny-by-Default Authorization & Strict HTTP Security**:
  - `Content-Security-Policy`: `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`
  - Baseline headers on every response (including error responses): `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, `Cross-Origin-Opener-Policy: same-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()`, and `Strict-Transport-Security: max-age=31536000; includeSubDomains` emitted **only** on verified HTTPS traffic.
  - Strict same-origin `Origin` validation and `Content-Type: application/json` enforcement on mutating API routes.
  - Persistent SQLite pre-verify login/MFA throttling (`auth_throttle`, keyed by both `acct:<username>` and `ip:<client_ip>`).
  - `__Host-wc_session` (`HttpOnly; Secure; SameSite=Lax; Path=/`) cookies over HTTPS with idle (`60 min`) and absolute (`12 hr`) expiration.

---

## 2. Choosing a Deployment Topology

| Deployment Mode | Best For | Encryption | Setup Time |
| :--- | :--- | :--- | :--- |
| **Hardened Docker Compose** *(Recommended)* | Most teams — repeatable builds, read-only rootfs, pinned `python:3.12.8-slim-bookworm`, pre-wired secrets & backups. | Required (`WC_REQUIRE_ENCRYPTION=1`) | ~10 min |
| **Bare-Metal / Linux VM (`systemd`)** | Environments without Docker/Podman, strict VM-only policies, or direct OS package management. | Required (`WC_REQUIRE_ENCRYPTION=1`) | ~15 min |
| **Local Evaluation (Dev)** | Trying WorkCurriculum on your laptop or testing packs before deploying for a team. | Optional (plaintext allowed for dev) | ~2 min |

**Hardware Sizing**: WorkCurriculum is extremely lightweight. A single **1–2 vCPU / 512 MB–1 GB RAM** VM or container comfortably serves **300+ active users** under full AES-256 encryption (see [Section 12](#12-logging-monitoring-scale--troubleshooting) for benchmark numbers).

---

## 3. Encryption at Rest Setup (SQLCipher AES-256)

Before starting a production deployment (container OR bare metal), generate **two distinct 256-bit keys** in a dedicated secrets directory **outside** the database directory.

### 3.1 Generate Both 256-Bit Keys

`scripts/rekey.py --generate-key` atomically creates a `0600` file containing 64 lowercase hexadecimal characters (256 bits of `secrets.token_hex(32)` entropy). Raw 32-byte binary key files are also supported by the engine.

```bash
# Example for Docker Compose (keep ./secrets/ outside ./data/ or the data volume)
mkdir -p secrets && chmod 700 secrets

# 1. Primary SQLCipher database key
python3 scripts/rekey.py --generate-key --out secrets/wc_db_key

# 2. Distinct backup archive encryption key
python3 scripts/rekey.py --generate-key --out secrets/wc_backup_key
```

> **Escrow Warning**: Immediately store an encrypted offline copy of **both** `wc_db_key` and `wc_backup_key` in your organization's password manager, HSM, or offline vault. WorkCurriculum does not have a "master recovery key" — losing `wc_db_key` without a backup (or losing `wc_backup_key` for backups) renders the corresponding database permanently unreadable.

### 3.2 Key Rules Enforced at Runtime
- **Distinct Keys**: `wc_db_key` and `wc_backup_key` must be different. If they are identical, encrypted backup exports refuse to run (`HTTP 503` on the UI endpoint and non-zero exit in CLI).
- **Outside the DB Directory**: Placing a key file inside the same directory (or subdirectory) as `workcurriculum.db` is rejected at startup so a stray directory tar/copy can never bundle ciphertext and key together.
- **No Environment-Variable Keys**: If `WC_DB_KEY` or `WC_BACKUP_KEY` is present in the environment, WorkCurriculum refuses to start.
- **No Silent Plaintext Fallback**: When `WC_REQUIRE_ENCRYPTION=1`, attempting to open an unencrypted SQLite file fails closed with instructions to migrate via `scripts/rekey.py --encrypt-plaintext`.

---

## 4. Option A: Hardened Container Deployment (Docker Compose / Podman)

The repository ships a hardened [`Dockerfile`](../Dockerfile) and [`docker-compose.yml`](../docker-compose.yml) configured out of the box with:
- Pinned `python:3.12.8-slim-bookworm` base image
- Deterministic non-root user `appuser` (**UID `10001`, GID `10001`**)
- `read_only: true` root filesystem with `/tmp:rw,noexec,nosuid,size=64m` tmpfs
- `cap_drop: [ALL]` and `security_opt: [no-new-privileges:true]`
- Loopback-only host binding (`127.0.0.1:8080:8080`)
- Read-only core packs at `/app/packs-core`, writable local packs at `/app/packs-local`, encrypted DB at `/app/data/workcurriculum.db`, and daily backups at `/app/backups`
- `WC_REQUIRE_ENCRYPTION=1`, `WC_ALLOW_PACK_SYNC=0`, and built-in Docker healthcheck on `GET /api/health`

### 4.1 Prepare Secrets & Ownership

```bash
git clone https://github.com/mile357/WorkCurriculum.git
cd WorkCurriculum

mkdir -p secrets && chmod 700 secrets
python3 scripts/rekey.py --generate-key --out secrets/wc_db_key
python3 scripts/rekey.py --generate-key --out secrets/wc_backup_key
```

Set file ownership so `appuser` (UID `10001`) can read the mounted Docker secrets:

- **Linux hosts (production):**
  ```bash
  sudo chown 10001:10001 secrets/wc_db_key secrets/wc_backup_key
  chmod 400 secrets/wc_db_key secrets/wc_backup_key
  ```
- **macOS (Docker Desktop / OrbStack local container testing):** Host `chown 10001` is not needed; use `chmod 600 secrets/wc_db_key secrets/wc_backup_key` (Docker Desktop maps file permissions inside its Linux VM).

### 4.2 Configure Origin & Optional SSO Secrets

Create a `.env` file next to `docker-compose.yml` (mode `0600`) or export variables before running Compose:

```bash
cat > .env <<'EOF'
WC_PUBLIC_ORIGIN=https://workcurriculum.internal
EOF
chmod 600 .env
```

*(To enable OIDC SSO in Docker Compose, add your provider's environment variables and mount its client secret file via the `secrets:` block in `docker-compose.yml` — see [Section 9](#9-enterprise-sso-setup-entra-id-google-workspace--generic-oidc).)*

### 4.3 Build, Start & Verify

```bash
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8080/api/health
# Expected: {"ok": true}
```

Inspect logs to confirm encrypted startup and zero errors:

```bash
docker compose logs -f workcurriculum
```

### 4.4 Named Volumes vs. Host Bind Mounts

By default `docker-compose.yml` uses three named Docker volumes:
- `workcurriculum_data` → `/app/data` (SQLCipher DB + WAL files)
- `workcurriculum_packs_local` → `/app/packs-local` (filesystem drop-in packs & `local-custom/`)
- `workcurriculum_backups` → `/app/backups` (daily encrypted `.zip` archives)

If your backup agent or ops workflow prefers host directories (e.g. `/var/lib/workcurriculum/{data,packs-local,backups}`), create them on the host owned by `10001:10001` (`chmod 700` on `data` and `backups`, `chmod 750` on `packs-local`) and replace the `volumes:` entries in `docker-compose.yml` with host bind mounts.

> **Podman note**: `podman compose up -d --build` works with the same `Dockerfile` and `docker-compose.yml`. On SELinux-enforcing hosts (RHEL/Fedora/Rocky), append `:Z` to any host bind mounts and verify secret file contexts.

---

## 5. Option B: Bare-Metal / Linux VM Deployment (`systemd`)

Use this guide when deploying directly onto Debian, Ubuntu, RHEL/Rocky, or an internal Linux VM without containers.

### 5.1 Prerequisites

- **Python 3.9–3.12** with `venv` and `pip`
- **C toolchain + SQLCipher/OpenSSL dev libs** *only if* a prebuilt wheel for `sqlcipher3==0.6.5` is unavailable for your CPU architecture/Python version (prebuilt manylinux wheels exist for common `x86_64`/`aarch64` Linux distributions):

```bash
# Debian / Ubuntu
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip

# Only needed if pip builds sqlcipher3 from source:
# sudo apt-get install -y build-essential python3-dev libsqlcipher-dev libssl-dev
```

### 5.2 Create a Dedicated Service Account & Directory Layout

Keep code, data, secrets, and backups strictly separated:

```bash
sudo useradd --system --home-dir /opt/workcurriculum --shell /usr/sbin/nologin workcurriculum

sudo mkdir -p /opt/workcurriculum \
              /etc/workcurriculum/secrets \
              /var/lib/workcurriculum/data \
              /var/lib/workcurriculum/packs-local \
              /var/backups/workcurriculum

sudo chown root:workcurriculum /etc/workcurriculum /etc/workcurriculum/secrets
sudo chmod 0750 /etc/workcurriculum
sudo chmod 0750 /etc/workcurriculum/secrets

sudo chown -R workcurriculum:workcurriculum \
  /var/lib/workcurriculum \
  /var/backups/workcurriculum
sudo chmod 0700 /var/lib/workcurriculum/data /var/backups/workcurriculum
sudo chmod 0750 /var/lib/workcurriculum/packs-local
```

### 5.3 Install Application & Virtual Environment

```bash
sudo git clone https://github.com/mile357/WorkCurriculum.git /opt/workcurriculum/app
cd /opt/workcurriculum/app

sudo python3 -m venv /opt/workcurriculum/venv
sudo /opt/workcurriculum/venv/bin/pip install --upgrade pip
sudo /opt/workcurriculum/venv/bin/pip install -r /opt/workcurriculum/app/requirements.txt

# Verify SQLCipher loads cleanly
/opt/workcurriculum/venv/bin/python3 -c "import sqlcipher3; print('sqlcipher3 OK')"

# Keep code and bundled core packs root-owned and read-only to the service user
sudo chown -R root:root /opt/workcurriculum/app /opt/workcurriculum/venv
sudo chmod -R a+rX,go-w /opt/workcurriculum/app /opt/workcurriculum/venv
```

### 5.4 Generate Production Keys

```bash
sudo /opt/workcurriculum/venv/bin/python3 /opt/workcurriculum/app/scripts/rekey.py \
  --generate-key --out /etc/workcurriculum/secrets/wc_db_key

sudo /opt/workcurriculum/venv/bin/python3 /opt/workcurriculum/app/scripts/rekey.py \
  --generate-key --out /etc/workcurriculum/secrets/wc_backup_key

sudo chown workcurriculum:workcurriculum \
  /etc/workcurriculum/secrets/wc_db_key \
  /etc/workcurriculum/secrets/wc_backup_key
sudo chmod 0400 \
  /etc/workcurriculum/secrets/wc_db_key \
  /etc/workcurriculum/secrets/wc_backup_key
```

Escrow offline copies of both key files before proceeding.

### 5.5 Create `/etc/workcurriculum/env`

```bash
sudo tee /etc/workcurriculum/env > /dev/null <<'EOF'
HOST=127.0.0.1
PORT=8080

WC_DB_PATH=/var/lib/workcurriculum/data/workcurriculum.db
WC_PACKS_CORE_DIR=/opt/workcurriculum/app/packs
WC_PACKS_LOCAL_DIR=/var/lib/workcurriculum/packs-local

WC_REQUIRE_ENCRYPTION=1
WC_DB_KEY_FILE=/etc/workcurriculum/secrets/wc_db_key
WC_BACKUP_KEY_FILE=/etc/workcurriculum/secrets/wc_backup_key

WC_BACKUP_DIR=/var/backups/workcurriculum
WC_BACKUP_INTERVAL_HOURS=24
WC_BACKUP_RETENTION_DAYS=30
WC_BACKUP_MIN_KEEP=7

WC_ALLOW_PACK_SYNC=0
TRUST_PROXY=1
WC_PUBLIC_ORIGIN=https://workcurriculum.internal

# Optional: add OIDC SSO variables here (see Section 9)
# WC_LOCAL_AUTH=admins-only
EOF

sudo chown root:workcurriculum /etc/workcurriculum/env
sudo chmod 0640 /etc/workcurriculum/env
```

### 5.6 Create the Hardened `systemd` Unit

```bash
sudo tee /etc/systemd/system/workcurriculum.service > /dev/null <<'EOF'
[Unit]
Description=WorkCurriculum Developmental Capability Engine
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=workcurriculum
Group=workcurriculum
WorkingDirectory=/opt/workcurriculum/app
EnvironmentFile=/etc/workcurriculum/env
ExecStart=/opt/workcurriculum/venv/bin/python3 /opt/workcurriculum/app/server.py

Restart=on-failure
RestartSec=5
TimeoutStopSec=15

# Systemd sandboxing (mirrors hardened container posture)
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictNamespaces=yes
RestrictRealtime=yes
LockPersonality=yes
ReadWritePaths=/var/lib/workcurriculum/data /var/lib/workcurriculum/packs-local /var/backups/workcurriculum
ReadOnlyPaths=/opt/workcurriculum/app /etc/workcurriculum/secrets

StandardOutput=journal
StandardError=journal
SyslogIdentifier=workcurriculum

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now workcurriculum
sudo systemctl status workcurriculum
curl -fsS http://127.0.0.1:8080/api/health
```

View structured JSON logs anytime with:

```bash
sudo journalctl -u workcurriculum -f
```

---

## 6. Option C: Local Evaluation / Development Setup

For quick local exploration on macOS, Linux, or WSL (unencrypted SQLite, localhost only):

```bash
git clone https://github.com/mile357/WorkCurriculum.git
cd WorkCurriculum
python3 server.py
```

Open `http://localhost:8080`. To test SQLCipher locally as well:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
mkdir -p /tmp/wc-dev-secrets && chmod 700 /tmp/wc-dev-secrets
.venv/bin/python3 scripts/rekey.py --generate-key --out /tmp/wc-dev-secrets/wc_db_key
.venv/bin/python3 scripts/rekey.py --generate-key --out /tmp/wc-dev-secrets/wc_backup_key

WC_REQUIRE_ENCRYPTION=1 \
WC_DB_KEY_FILE=/tmp/wc-dev-secrets/wc_db_key \
WC_BACKUP_KEY_FILE=/tmp/wc-dev-secrets/wc_backup_key \
.venv/bin/python3 server.py
```

---

## 7. TLS Reverse Proxy Configuration (Caddy & Nginx)

Always bind WorkCurriculum to loopback (`127.0.0.1:8080`) and terminate TLS 1.2/1.3 at an internal reverse proxy. Set both `TRUST_PROXY=1` and `WC_PUBLIC_ORIGIN=https://<exact-hostname>` (no trailing slash, no path).

> **Security Critical**: Never enable `TRUST_PROXY=1` if WorkCurriculum is directly reachable from client networks without a reverse proxy stripping/overwriting `X-Forwarded-Proto` and `X-Forwarded-For`. When `TRUST_PROXY=1` is enabled, WorkCurriculum uses the **rightmost** `X-Forwarded-For` entry (appended by your trusted edge proxy) for IP login throttling so clients cannot spoof earlier entries.

### 7.1 Caddy (`Caddyfile`)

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

### 7.2 Nginx (`/etc/nginx/conf.d/workcurriculum.conf`)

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

    # Allows large curriculum bundle imports & CSV uploads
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

### 7.3 Verify Headers, HTTPS Detection & Cookies

```bash
curl -fsSI https://workcurriculum.internal/ | grep -iE \
  "content-security-policy|strict-transport-security|x-frame-options|cross-origin-opener-policy|permissions-policy"
```

Confirm `Strict-Transport-Security` is present (confirming verified HTTPS detection) and that sign-in sets a `__Host-wc_session` cookie with `HttpOnly; Secure; SameSite=Lax; Path=/`.

---

## 8. First-Run Admin Bootstrap, MFA & Team Provisioning

### 8.1 Create the Initial Org Admin (Super Admin)

**Option A — CLI (recommended for headless/automated deploys):**

```bash
# Docker Compose
docker compose exec -it workcurriculum \
  python3 scripts/create_admin.py \
    --username orgadmin \
    --display-name "Org Admin" \
    --email "orgadmin@company.internal"

# Bare-Metal (systemd)
sudo -u workcurriculum env $(cat /etc/workcurriculum/env | grep -v '^#' | xargs) \
  /opt/workcurriculum/venv/bin/python3 /opt/workcurriculum/app/scripts/create_admin.py \
    --username orgadmin \
    --display-name "Org Admin" \
    --email "orgadmin@company.internal"
```

*(Omit `--password` so the CLI prompts interactively without echoing. Local passwords follow NIST SP 800-63B-4: minimum 12 characters, max 128, checked against a common-password blocklist, with zero arbitrary composition rules.)*

**Option B — One-time browser setup token:**
If you start WorkCurriculum with an empty `users` table and no `WC_SETUP_TOKEN`, it logs a single-use bootstrap token to stdout/stderr once on boot (`docker compose logs workcurriculum` or `journalctl -u workcurriculum`). Open `https://workcurriculum.internal`, paste the setup token, and create your first Super Admin.

### 8.2 Enroll TOTP MFA on Local Super Admin Accounts

When `WC_ADMIN_MFA_REQUIRED=1` (the default), local Super Admins are guided to enroll RFC 6238 TOTP MFA right away under **Settings → Account Security**. QR codes are rendered **100% locally offline** (zero external chart/QR API calls), and 10 single-use recovery codes are generated — store those recovery codes in your enterprise vault alongside your DB key escrow.

### 8.3 Bulk-Provision Your Organization (CSV Import)

WorkCurriculum is **zero self-signup** — every employee account is pre-provisioned by an Org Admin so reporting lines and emails are authoritative before SSO linking occurs.

Open **Team → Directory & Grants → Bulk Import CSV** (or `POST /api/admin/users/import-csv`) with a CSV using these headers:

```csv
display_name,email,job_title,manager_email,is_super_admin,can_author_curricula
Maya Lin,maya.lin@company.internal,VP Engineering,,1,1
Devon Brooks,devon.brooks@company.internal,Engineering Manager,maya.lin@company.internal,0,1
Priya Nair,priya.nair@company.internal,Senior Security Engineer,devon.brooks@company.internal,0,0
```

- Matching is by `email` (case-insensitive): re-uploading updates display names, job titles, roles, and reporting lines idempotently without losing endorsements.
- Changing a user's `manager_email` or dropping privileges automatically revokes their active sessions.

---

## 9. Enterprise SSO Setup (Entra ID, Google Workspace & Generic OIDC)

WorkCurriculum natively supports **three OIDC provider slots simultaneously** — you can enable Microsoft Entra ID, Google Workspace, and a Generic OIDC IdP (Okta, Keycloak, Authentik, Auth0, Ping, etc.) individually or side-by-side.

### How WorkCurriculum OIDC Security Works
- **Authorization Code + PKCE (`S256`)** with single-use `state` (bound to the initiating `provider` slug to block cross-provider mix-up attacks) and `nonce` validation.
- **Direct TLS Token Exchange**: ID tokens are received directly from the IdP token endpoint over HTTPS and validated per OIDC Core §3.1.3.7 (`iss`, `aud`, `exp`, `nbf`, `nonce`, plus tenant/hosted-domain claims).
- **Pre-Provisioned Account Linking (Zero Self-Signup)**: On a user's first SSO login for a given provider, WorkCurriculum matches their verified email to a single active pre-provisioned user and **pins their immutable IdP subject forever** in `user_identities`:
  - Entra ID → `<tid>:<oid>`
  - Google Workspace → `<sub>` (requires `email_verified: true` + optional `hd` domain match)
  - Generic OIDC → `<issuer>:<sub>` (requires `email_verified: true`)
  - Subsequent logins match strictly by `(provider, subject)` so email renames never orphan accounts or allow account takeover.
- **Keep Client Secrets in Files**: Prefer `*_CLIENT_SECRET_FILE` (e.g. `/run/secrets/wc_oidc_client_secret` or `/etc/workcurriculum/secrets/...`) over inline environment variables.

---

### 9.1 Microsoft Entra ID (Azure AD)

1. In the **Microsoft Entra admin center**, go to **Identity → Applications → App registrations → New registration**:
   - **Name**: `WorkCurriculum`
   - **Supported account types**: *Accounts in this organizational directory only (Single tenant)*
   - **Redirect URI** (Web): `https://workcurriculum.internal/api/auth/oidc/entra/callback`
     *(Legacy `/api/auth/oidc/callback` also remains supported as an alias for `entra`.)*
2. Under **Overview**, copy **Directory (tenant) ID** and **Application (client) ID**.
3. Under **Certificates & secrets → Client secrets → New client secret**, generate a secret and save its **Value** to a `0400` secret file (e.g. `secrets/wc_oidc_client_secret`, owned by `10001:10001` for Docker or `workcurriculum` for bare metal).
4. Under **Token configuration** (optional but recommended), ensure `email` is emitted in the ID token (WorkCurriculum falls back to `preferred_username` if `email` is omitted on Entra).
5. Configure WorkCurriculum:
   ```env
   WC_PUBLIC_ORIGIN=https://workcurriculum.internal
   WC_OIDC_TENANT_ID=<directory-tenant-uuid>
   WC_OIDC_CLIENT_ID=<application-client-uuid>
   WC_OIDC_CLIENT_SECRET_FILE=/run/secrets/wc_oidc_client_secret
   WC_OIDC_LABEL=Microsoft
   ```

---

### 9.2 Google Workspace

1. In **Google Cloud Console**, select your internal project and configure **OAuth consent screen** as **Internal** (restricts issuance to your Google Workspace org).
2. Go to **APIs & Services → Credentials → Create Credentials → OAuth client ID**:
   - **Application type**: *Web application*
   - **Authorized redirect URIs**: `https://workcurriculum.internal/api/auth/oidc/google/callback`
3. Save the **Client Secret** to a `0400` secret file (`secrets/wc_google_client_secret`).
4. **Always set `WC_GOOGLE_HOSTED_DOMAIN`** to your Workspace domain(s) (comma-separated) so WorkCurriculum enforces the `hd` claim in the ID token and rejects personal `@gmail.com` accounts:
   ```env
   WC_PUBLIC_ORIGIN=https://workcurriculum.internal
   WC_GOOGLE_CLIENT_ID=<google-client-id>.apps.googleusercontent.com
   WC_GOOGLE_CLIENT_SECRET_FILE=/run/secrets/wc_google_client_secret
   WC_GOOGLE_HOSTED_DOMAIN=company.internal
   WC_GOOGLE_LABEL=Google Workspace
   ```

---

### 9.3 Generic OIDC (Okta, Keycloak, Authentik, Auth0, Ping)

1. In your IdP, create a confidential Web OIDC application with:
   - **Grant type**: Authorization Code (PKCE `S256` enabled)
   - **Redirect URI**: `https://workcurriculum.internal/api/auth/oidc/oidc/callback`
   - **Scopes**: `openid profile email` (ensure the ID token includes `sub`, `email`, and boolean `email_verified: true`)
2. Look up your IdP's discovery document (`<issuer>/.well-known/openid-configuration`) to copy the exact `issuer`, `authorization_endpoint`, and `token_endpoint` (all three MUST be valid `https://` URLs).
3. Save the client secret to a `0400` file (`secrets/wc_generic_oidc_client_secret`) and configure:
   ```env
   WC_PUBLIC_ORIGIN=https://workcurriculum.internal
   WC_GENERIC_OIDC_ISSUER=https://idp.company.internal/realms/corp
   WC_GENERIC_OIDC_AUTHORIZE_URL=https://idp.company.internal/realms/corp/protocol/openid-connect/auth
   WC_GENERIC_OIDC_TOKEN_URL=https://idp.company.internal/realms/corp/protocol/openid-connect/token
   WC_GENERIC_OIDC_CLIENT_ID=workcurriculum
   WC_GENERIC_OIDC_CLIENT_SECRET_FILE=/run/secrets/wc_generic_oidc_client_secret
   WC_GENERIC_OIDC_LABEL=Okta
   # Optional custom scopes (defaults to "openid profile email"):
   # WC_GENERIC_OIDC_SCOPES=openid profile email
   ```

*(In Docker Compose, remember to declare any new secret files under top-level `secrets:` and attach them to the `workcurriculum` service's `secrets:` list.)*

---

### 9.4 Locking Down Local Password Auth & Break-Glass Recovery

Once you have verified SSO sign-in end-to-end with at least one Org Admin account, restrict local password login:

```env
# Recommended once SSO is verified:
WC_LOCAL_AUTH=admins-only
```

| `WC_LOCAL_AUTH` Value | Behavior |
| :--- | :--- |
| `enabled` *(default)* | All users with local credentials may sign in with username + password (+ TOTP if enrolled). |
| `admins-only` | Only active Super Admins may sign in with local credentials (ideal break-glass posture when SSO is primary). |
| `disabled` | Local password login is disabled for standard members; break-glass Super Admin access remains available when needed, and `scripts/create_admin.py` remains available on the host. |

**Break-Glass Admin Password or Lost-TOTP Reset (CLI):**

If a Super Admin loses their password or authenticator device, reset them directly from the host terminal (revokes active sessions and clears login throttling automatically):

```bash
# Docker Compose
docker compose exec -it workcurriculum \
  python3 scripts/create_admin.py --username orgadmin --reset-totp

# Bare-Metal (systemd)
sudo -u workcurriculum env $(cat /etc/workcurriculum/env | grep -v '^#' | xargs) \
  /opt/workcurriculum/venv/bin/python3 /opt/workcurriculum/app/scripts/create_admin.py \
    --username orgadmin --reset-totp
```

---

## 10. Encrypted Backups, Disaster Recovery & Key Rotation

### 10.1 What Each Backup Archive Contains

Every `.zip` backup archive (`workcurriculum-backup-YYYYMMDD-HHMMSS.zip`) contains:
1. **`workcurriculum.db`** — Full SQLCipher database snapshot **re-encrypted under `wc_backup_key`** (includes all users, org hierarchy, endorsements, audit trail, visibility grants, **and all encrypted `shared_db` / `individual` DB packs**), verified via `PRAGMA integrity_check` and exact `PRAGMA user_version` match.
2. **`backup-manifest.json`** — Timestamp, schema `user_version`, encryption flag, and SHA-256 checksum of `workcurriculum.db`.
3. **`packs/local-custom/`** *(if present)* — Custom skills authored inline on disk.

> **Note on filesystem drop-in packs**: Packs imported via the UI / `POST /api/curricula/import` live inside `db_packs` in SQLCipher and are **automatically included** in every backup `.zip`. If you also drop raw filesystem pack folders into `WC_PACKS_LOCAL_DIR/<pack-id>/`, back up that directory or keep those packs in Git separately.

### 10.2 Scheduled, UI & CLI Backups

- **Automatic Daily Backups**: Setting `WC_BACKUP_DIR` enables the built-in background backup scheduler (`WC_BACKUP_INTERVAL_HOURS=24`, `WC_BACKUP_RETENTION_DAYS=30`, `WC_BACKUP_MIN_KEEP=7`).
- **One-Click Admin UI Backup**: Org Admins can download an immediate, verified, separate-key encrypted `.zip` from the top toolbar's **Download backup (.zip)** button (`GET /api/admin/backup`).
- **On-Demand CLI Backup**:
  ```bash
  # Docker Compose
  docker compose exec workcurriculum \
    python3 scripts/backup_db.py \
      --db /app/data/workcurriculum.db \
      --db-key-file /run/secrets/wc_db_key \
      --backup-key-file /run/secrets/wc_backup_key \
      --output-dir /app/backups \
      --prune

  # Bare-Metal
  sudo -u workcurriculum \
    /opt/workcurriculum/venv/bin/python3 /opt/workcurriculum/app/scripts/backup_db.py \
      --db /var/lib/workcurriculum/data/workcurriculum.db \
      --db-key-file /etc/workcurriculum/secrets/wc_db_key \
      --backup-key-file /etc/workcurriculum/secrets/wc_backup_key \
      --output-dir /var/backups/workcurriculum \
      --prune
  ```

Copy `workcurriculum-backup-*.zip` archives to off-host storage (S3/object storage, NFS, or enterprise backup vault). **Never store `wc_backup_key` in the same storage bucket as the backup archives.**

### 10.3 Disaster Recovery & Periodic Restore Drill (`scripts/restore_backup.py`)

`scripts/restore_backup.py` verifies the zip members (path-traversal & symlink safe), checks the manifest SHA-256, opens the backup under `wc_backup_key`, exports directly via `sqlcipher_export` under your target DB key (**zero plaintext staging on disk** — you can even restore onto a brand-new DB key!), verifies `PRAGMA integrity_check` and migrations, and atomically swaps the DB into place.

**Run a quarterly restore drill** into a scratch directory, or perform production recovery:

1. Stop the server before overwriting the live database:
   ```bash
   docker compose stop workcurriculum
   # or bare metal: sudo systemctl stop workcurriculum
   ```
2. Restore the encrypted archive:
   ```bash
   python3 scripts/restore_backup.py \
     --backup /path/to/workcurriculum-backup-YYYYMMDD-HHMMSS.zip \
     --backup-key-file /path/to/secrets/wc_backup_key \
     --target-db /path/to/restored/workcurriculum.db \
     --target-key-file /path/to/secrets/wc_db_key \
     --packs-local-dir /path/to/packs-local \
     --force
   ```
   *(For Docker named volumes, you can run `restore_backup.py` inside a one-shot `docker compose run --rm --no-deps workcurriculum python3 scripts/restore_backup.py ...` container with the backup file mounted in.)*
3. Start the service and verify `/api/health`:
   ```bash
   docker compose up -d workcurriculum
   # or bare metal: sudo systemctl start workcurriculum
   ```

### 10.4 Rotating the Live Database Key (`scripts/rekey.py`)

1. Generate a new 256-bit key:
   ```bash
   python3 scripts/rekey.py --generate-key --out secrets/wc_db_key.next
   chmod 600 secrets/wc_db_key.next
   ```
2. Stop the server so zero WAL locks are held:
   ```bash
   docker compose stop workcurriculum
   ```
3. Take a pre-rotation encrypted backup (`scripts/backup_db.py`), then rotate the DB key (atomically re-exports, verifies integrity, and confirms the old key can no longer decrypt):
   ```bash
   python3 scripts/rekey.py \
     --db /path/to/workcurriculum.db \
     --old-key-file secrets/wc_db_key \
     --new-key-file secrets/wc_db_key.next
   ```
4. Atomically replace the key file, escrow the new key offline, set permissions (`chown 10001:10001` + `chmod 400`), and restart:
   ```bash
   mv secrets/wc_db_key.next secrets/wc_db_key
   sudo chown 10001:10001 secrets/wc_db_key
   chmod 400 secrets/wc_db_key
   docker compose up -d workcurriculum
   ```

### 10.5 Migrating an Existing Plaintext SQLite Database

To upgrade a local/dev plaintext SQLite database to SQLCipher AES-256 encryption:

```bash
python3 scripts/rekey.py --generate-key --out secrets/wc_db_key
chmod 600 secrets/wc_db_key

python3 scripts/rekey.py \
  --encrypt-plaintext \
  --db /path/to/workcurriculum.db \
  --new-key-file secrets/wc_db_key
```

Verify the file no longer starts with `SQLite format 3` (e.g. `head -c 16 /path/to/workcurriculum.db | strings` returns nothing recognizable), securely delete any old plaintext copies, and start with `WC_REQUIRE_ENCRYPTION=1`.

---

## 11. Air-Gapped Deployments, Pack Storage & Upgrades

### 11.1 Air-Gapped / Restricted Networks
WorkCurriculum requires **zero internet connectivity** at runtime:
- Set `WC_ALLOW_PACK_SYNC=0` (default in Docker) to disable all outbound GitHub pack-sync routes (`403`) while keeping local curriculum editing and DB bundle uploads 100% functional.
- Pin the base image by digest in `Dockerfile` against your internal container registry (`FROM registry.internal/python:3.12.8-slim-bookworm@sha256:<digest>`), or pre-download the `sqlcipher3==0.6.5` wheel into an internal PyPI mirror / wheelhouse for bare-metal installs.
- Configure `WC_INTERNAL_RESOURCE_HOSTS` (e.g., `wiki.company.internal,*.corp.internal`) to enforce that any `internal`, `runbook`, or `sandbox` study resource URLs in imported curriculum packs point only to approved internal hosts.

### 11.2 Managing Curriculum Packs in Production
WorkCurriculum supports three layered pack sources:
1. **Encrypted DB Packs (`db_packs`) — Recommended for workplace curricula**: Uploaded as single-file JSON bundles from [`WorkCurriculumBuilder`](../builder/README.md) via **Team → Curriculum & Sync → Encrypted DB Packs & Bundle Import** (or `POST /api/curricula/import`). Supports org-wide, subtree, or user-scoped `shared_db` packs and private `individual` (`ind-u<id>-*`) tracks — all encrypted inside SQLCipher and included in every backup.
2. **Bundled Core Packs (`WC_PACKS_CORE_DIR`)**: Read-only starter packs shipped with the image. Any Org Admin can disable starter packs cleanly in the UI (`pack_settings`) once your team tracks are live.
3. **Filesystem Local Packs (`WC_PACKS_LOCAL_DIR`)**: Optional writable folder for drop-in JSON packs mounted on disk.

### 11.3 Upgrading WorkCurriculum Safely
Schema upgrades run automatically on startup via ordered `PRAGMA user_version` migrations (`lc_engine/migrations.py`), taking an automatic **encrypted pre-migration snapshot** whenever encryption is active. Still, follow this standard upgrade checklist:
1. Trigger a verified backup (`scripts/backup_db.py`) before upgrading.
2. Pull the new release / rebuild the container image (`git pull && docker compose up -d --build`, or `git pull && sudo systemctl restart workcurriculum` on bare metal).
3. Check logs for migration completion and verify `GET /api/health` returns `{"ok": true}`.

---

## 12. Logging, Monitoring, Scale & Troubleshooting

### 12.1 PII-Free Structured Logging
When `WC_ACCESS_LOG=1` (default), WorkCurriculum writes compact JSON-line logs to `stderr`:
```json
{"ts":"2026-12-12T17:15:02.144Z","method":"GET","route":"/api/state","status":200,"ms":18.4,"user_id":14,"req_id":"a9f3c2d1e0b8"}
```
Logs contain **only** route templates (never raw query strings), HTTP status, latency, numeric actor ID, and request ID — **never** employee display names, emails, mastery levels, or exception locals. Ship `stderr` straight to Loki, Splunk, CloudWatch, or `journald`.

### 12.2 Healthcheck & Concurrency
- **Liveness / DB probe**: `GET /api/health` → `200 {"ok": true}` (unauthenticated, zero PII).
- **Concurrency cap**: `WC_MAX_CONCURRENT_REQUESTS` (default `64`) bounds active worker threads and sheds load cleanly with `503 Service Unavailable` + `Retry-After` if saturated.

### 12.3 Verified Scale Benchmarks
Measured via `scripts/benchmark_scale.py` on **300 active users × 150-skill `CyberCurriculum` under SQLCipher AES-256** (powered by `lc_engine/perf_cache.py`):
- `GET /api/state` p95 ≈ **25 ms**
- `GET /api/team` p95 ≈ **86 ms**
- `GET /api/people/search?scope=mentors` p95 ≈ **8 ms**

### 12.4 Common Troubleshooting

| Error / Symptom | Cause & Fix |
| :--- | :--- |
| `Refusing to read raw encryption key from environment variable WC_DB_KEY` | Remove `WC_DB_KEY` / `WC_BACKUP_KEY` from env; pass file paths via `WC_DB_KEY_FILE` and `WC_BACKUP_KEY_FILE`. |
| `DB key file must not be located inside the database data directory` | Move key files to `/etc/workcurriculum/secrets/` or `/run/secrets/` outside the DB folder. |
| `Database file ... is unencrypted plaintext SQLite while encryption is enabled` | Migrate the DB once with `python3 scripts/rekey.py --encrypt-plaintext --db <path> --new-key-file <key>`. |
| `Permission denied` reading `/run/secrets/wc_db_key` in Docker | On Linux, run `sudo chown 10001:10001 secrets/wc_db_key secrets/wc_backup_key && chmod 400 secrets/wc_*_key`. |
| `403` on mutating API calls behind Caddy/Nginx | Confirm `WC_PUBLIC_ORIGIN` exactly matches the browser's `https://host` (no trailing `/`) and the proxy forwards `Host` and `X-Forwarded-Proto: https`. |
| `503` when clicking **Download Backup (.zip)** | `WC_BACKUP_KEY_FILE` is missing, unreadable, or identical to `WC_DB_KEY_FILE`. Generate a distinct backup key file. |
| SSO returns `No matching active account is provisioned` | Pre-create the user (or bulk-import via CSV) with the exact email returned by the IdP. Remember WorkCurriculum is zero self-signup. |
| Google SSO rejects login with domain error | Check `WC_GOOGLE_HOSTED_DOMAIN` matches the user's Workspace domain (`hd` claim). Personal `@gmail.com` accounts are intentionally blocked when set. |

---

## 13. Complete Environment Variable Reference

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `HOST` | `0.0.0.0` | Listen address (`127.0.0.1` recommended on bare metal; `docker-compose.yml` publishes `127.0.0.1:8080` only). |
| `PORT` | `8080` | Listening HTTP port. |
| `WC_DB_PATH` | `data/workcurriculum.db` | SQLite/SQLCipher database path (`LC_DB_PATH` legacy fallback). |
| `WC_PACKS_CORE_DIR` | *(unset)* | Read-only bundled core packs directory (`/app/packs-core` in Docker). |
| `WC_PACKS_LOCAL_DIR` | `packs/` | Writable local custom packs directory (`LC_PACKS_DIR` legacy fallback; `/app/packs-local` in Docker). |
| `WC_REQUIRE_ENCRYPTION` | `0` (`1` in Docker) | Fail closed unless `sqlcipher3` and a valid `WC_DB_KEY_FILE` are active and the DB is encrypted. |
| `WC_DB_KEY_FILE` | `/run/secrets/wc_db_key` *(when encryption required)* | Path to 256-bit DB key file (`0400`/`0600`, strictly outside DB directory). |
| `WC_BACKUP_KEY_FILE` | `/run/secrets/wc_backup_key` *(if present)* | Path to distinct 256-bit backup key file (`0400`/`0600`, strictly outside DB directory). |
| `WC_BACKUP_DIR` | *(unset; `/app/backups` in Docker)* | Directory for scheduled encrypted `.zip` backups (unset disables the background scheduler). |
| `WC_BACKUP_INTERVAL_HOURS` | `24` | Hours between scheduled encrypted backups (minimum `0.01`). |
| `WC_BACKUP_RETENTION_DAYS` | `30` | Days to retain scheduled backup archives before pruning. |
| `WC_BACKUP_MIN_KEEP` | `7` | Minimum number of newest backup archives always retained during pruning. |
| `WC_BACKUP_ON_START` | `0` | Set `1` to force an immediate backup on startup even when a recent archive exists. |
| `WC_ALLOW_PACK_SYNC` | `1` (`0` in Docker) | Set `0`/`false`/`no`/`off` to block all outbound GitHub pack-sync APIs (`403`). |
| `WC_INTERNAL_RESOURCE_HOSTS` | *(unset)* | Comma-separated host / `*.domain` allowlist enforced on `internal`, `runbook`, and `sandbox` study resource URLs. |
| `WC_PUBLIC_ORIGIN` | *(unset)* | Exact external HTTPS origin (`https://workcurriculum.internal`, no path/trailing slash). Drives CSRF `Origin` checks, OIDC `redirect_uri`, Secure cookies, and HSTS. |
| `TRUST_PROXY` | `0` (`1` in Docker Compose) | Trust `X-Forwarded-Proto`, `X-Forwarded-Host`, and rightmost `X-Forwarded-For` from reverse proxy. Keep `0` if directly exposed. |
| `WC_SECURE_COOKIES` | `0` | Force `__Host-wc_session` `Secure` cookies and HSTS regardless of proxy headers (`LC_SECURE_COOKIES` legacy fallback). |
| `WC_OIDC_TENANT_ID` | *(unset)* | Microsoft Entra ID single-tenant UUID (callback: `/api/auth/oidc/entra/callback`). |
| `WC_OIDC_CLIENT_ID` | *(unset)* | Microsoft Entra ID application client ID. |
| `WC_OIDC_CLIENT_SECRET_FILE` | *(unset)* | Secret file containing Entra client secret (preferred over `WC_OIDC_CLIENT_SECRET`). |
| `WC_OIDC_LABEL` | `Microsoft` | Login button label override for Entra SSO. |
| `WC_GOOGLE_CLIENT_ID` | *(unset)* | Google OAuth/OIDC client ID (callback: `/api/auth/oidc/google/callback`). |
| `WC_GOOGLE_CLIENT_SECRET_FILE` | *(unset)* | Secret file containing Google client secret (preferred over `WC_GOOGLE_CLIENT_SECRET`). |
| `WC_GOOGLE_HOSTED_DOMAIN` | *(unset)* | Comma-separated Google Workspace domain(s) enforced via the `hd` ID-token claim to block personal `@gmail.com` accounts. |
| `WC_GOOGLE_LABEL` | `Google` | Login button label override for Google SSO. |
| `WC_GENERIC_OIDC_ISSUER` | *(unset)* | Generic OIDC issuer `https://` URL (Okta, Keycloak, Authentik, Auth0, etc.; callback: `/api/auth/oidc/oidc/callback`). |
| `WC_GENERIC_OIDC_AUTHORIZE_URL` | *(unset)* | Generic OIDC authorization endpoint (`https://`). |
| `WC_GENERIC_OIDC_TOKEN_URL` | *(unset)* | Generic OIDC token endpoint (`https://`). |
| `WC_GENERIC_OIDC_CLIENT_ID` | *(unset)* | Generic OIDC client ID. |
| `WC_GENERIC_OIDC_CLIENT_SECRET_FILE` | *(unset)* | Secret file containing generic OIDC client secret (preferred over `WC_GENERIC_OIDC_CLIENT_SECRET`). |
| `WC_GENERIC_OIDC_LABEL` | `SSO` | Login button label for generic OIDC provider (e.g., `Okta`, `Keycloak`). |
| `WC_GENERIC_OIDC_SCOPES` | `openid profile email` | OAuth scopes requested from generic OIDC provider. |
| `WC_LOCAL_AUTH` | `enabled` | Local password login mode: `enabled`, `admins-only`, or `disabled` (break-glass Super Admin always permitted). |
| `WC_ADMIN_MFA_REQUIRED` | `1` | Require TOTP MFA for local Super Admins (blocks disabling TOTP). |
| `WC_PBKDF2_ITERATIONS` | `600000` | PBKDF2-HMAC-SHA256 iterations for local password hashing (minimum `10000`). |
| `WC_SESSION_IDLE_MINUTES` | `60` | Sliding session idle timeout in minutes. |
| `WC_SESSION_ABSOLUTE_HOURS` | `12` | Maximum absolute session lifetime in hours. |
| `WC_SETUP_TOKEN` | *(auto-generated once)* | Optional pre-shared one-time bootstrap token used only while `users` is empty. |
| `WC_MAX_CONCURRENT_REQUESTS` | `64` | Bounded concurrent request thread limit (`503` + `Retry-After` on saturation). |
| `WC_ACCESS_LOG` | `1` | Emit PII-free JSON-line access logs to `stderr` (`0` disables). |
