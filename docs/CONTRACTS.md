# WorkCurriculum — Architecture & Schema Contracts

> **Single Source of Truth** for all platform modules, UI modules, tests, and curriculum packs.
> Every module communicates strictly across these contracts. Do not invent ad-hoc field names or reach across module internals.

---

## 1. Tech Stack & Runtime Invariants

- **Backend**: Python 3.9+ standard library (`http.server.ThreadingHTTPServer` with bounded worker concurrency, `sqlite3`, `hashlib`, `hmac`, `secrets`, `urllib.request`, `zipfile`, `json`, `pathlib`, `threading`), plus `sqlcipher3==0.6.5` as the sole required third-party runtime dependency (M3). Zero web frameworks or ORMs.
- **Database & Encryption at Rest**: SQLite / SQLCipher AES-256 in WAL mode (`data/workcurriculum.db`, configurable via `WC_DB_PATH` or legacy `LC_DB_PATH` env var), with `PRAGMA temp_store = MEMORY`, ordered `PRAGMA user_version` migrations (`lc_engine/migrations.py`), and automatic pre-migration snapshots (encrypted via `sqlcipher_export` whenever encryption is active). Guard writes with `DB_LOCK = threading.RLock()`, catch `DB_ERRORS`/`DB_INTEGRITY_ERRORS`/`DB_OPERATIONAL_ERRORS` (covering both `sqlite3` and `sqlcipher3`), and keep PBKDF2 hashing and standalone backup verification **outside** `DB_LOCK`.
  - When `WC_REQUIRE_ENCRYPTION=1` (default in Docker): requires `sqlcipher3` and a regular secret file (`WC_DB_KEY_FILE`, default `/run/secrets/wc_db_key`, strictly outside the DB data directory; raw 256-bit key in 32 raw bytes or 64 hex chars; env var keys `WC_DB_KEY` / `WC_BACKUP_KEY` are actively refused). Plaintext SQLite files are rejected at boot (migrate via `scripts/rekey.py --encrypt-plaintext`).
  - **Separate-Key Backups & CLI** (`lc_engine/backups.py`, `scripts/backup_db.py`, `scripts/restore_backup.py`, `scripts/rekey.py`): When encryption is active, both interactive `GET /api/admin/backup` and scheduled daily backups (`WC_BACKUP_DIR`, `WC_BACKUP_INTERVAL_HOURS`, `WC_BACKUP_RETENTION_DAYS`, `WC_BACKUP_MIN_KEEP`) require a **distinct** `WC_BACKUP_KEY_FILE` (HTTP `503` if missing or identical to the primary key), re-encrypt via `sqlcipher_export` (explicitly preserving `PRAGMA user_version`), stage inside the target directory (never small `/tmp` tmpfs), and ship `backup-manifest.json` (SHA-256) + symlink-safe `packs/local-custom/`.
- **Logging**: Structured JSON-line access logs (`lc_engine/logging_setup.py`) recording timestamp, method, route template, HTTP status, duration ms, actor user ID, and request ID — **never** raw query strings, display names, or mastery levels.
- **Pack Storage Split & Outbound Sync Gate**: Supports `WC_PACKS_CORE_DIR` (read-only core packs in image) + `WC_PACKS_LOCAL_DIR` (mutable local packs volume), falling back seamlessly to `packs/` for direct-run dev setups. Setting `WC_ALLOW_PACK_SYNC=0` (default in Docker) returns `403` on all outbound GitHub pack-sync routes while keeping local curriculum editing active.
- **Frontend**: Vanilla ES modules (`type="module"`), vanilla CSS & SVG, zero bundler.
- **Security & Caching**:
  - Strict CSP header on HTML and SVG responses: `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'` (no inline `<script>` tags or `onclick=` handlers anywhere!).
  - Baseline security headers on all responses (including JSON error pages via overridden `send_error()`): `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, `Cross-Origin-Opener-Policy: same-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()`, and conditional `Strict-Transport-Security: max-age=31536000; includeSubDomains` emitted **only** on verified HTTPS (`WC_PUBLIC_ORIGIN=https://...`, `WC_SECURE_COOKIES=1`, or `TRUST_PROXY=1` + `X-Forwarded-Proto: https`).
  - Mutating API requests (`POST`, `PUT`, `DELETE`) enforce strict same-origin `Origin` checks (against normalized `WC_PUBLIC_ORIGIN` or scheme+`Host`, failing closed on missing `Host`) and `Content-Type: application/json` for non-empty bodies (`415 Unsupported Media Type` otherwise).
  - Auth verification (`/api/auth/login`, `/api/auth/mfa/verify`) enforces atomic pre-verify throttling persisted in SQLite (`auth_throttle`, surviving restarts, keyed by both `acct:<username>` and `ip:<client_ip>` using the rightmost `X-Forwarded-For` entry only when `TRUST_PROXY=1`), with escalating cooldown (`429 Too Many Requests` + `Retry-After`) and generic `401 Invalid credentials.` responses (zero account-existence oracle).
  - All `/api/*` responses MUST include `Cache-Control: no-store`.
  - Container hardening (`Dockerfile`, `docker-compose.yml`, `docs/DEPLOYMENT.md`): pinned `python:3.12.8-slim-bookworm`, deterministic non-root UID/GID `10001:10001`, `read_only: true`, `tmpfs: /tmp:rw,noexec,nosuid,size=64m`, `cap_drop: [ALL]`, `no-new-privileges:true`, loopback-only `127.0.0.1:8080:8080`, Docker `secrets` for `/run/secrets/wc_db_key` & `/run/secrets/wc_backup_key`.
  - All static asset references (`styles.css`, `tree.css`, `app.js`, `js/*.js`, `js/guide/*.js`, `tree.js`, `print.js`, `badges.js`, `theme-boot.js`, `theme-engine.js`, `manifest.webmanifest`) use `?v=47` matching `ASSET_VERSION = "47"` in `public/theme-engine.js`.
- **Bounded Invalidation-Safe Performance Cache (`lc_engine/perf_cache.py`)**: Per-DB-identity bounded LRU caches for base filesystem catalogs (`64`), subject-scoped catalogs (`512`), and pure graph evaluations (`1024`), with fresh copy materialization (`TrackedCatalogDict` + `MappingProxyType` metadata), batched endorsement/active-skill lookups, and explicit generation-counter invalidation across every catalog/org/endorsement mutation. Verified at **300 users × 150-skill `CyberCurriculum` under SQLCipher AES-256** (`GET /api/state` p95 ≈ 25 ms, `GET /api/team` p95 ≈ 86 ms, mentor search p95 ≈ 8 ms — all well under the 250 ms target).
- **Target Form Factors**: Personal desktop/laptop browsers (employees picking their next skill, or a manager sitting alongside a report) and printed offline 1-on-1 / desk-side skill sheets (`public/print.js`).

---

## 2. Marzano 0.0–4.0 Half-Point Scale & Non-Fungible Recognition

### 2.1 Scale Representation
- Valid mastery scores are `0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0`.
- In SQLite, store integer `level_x2` in `0..8` (`level = level_x2 / 2.0`) to avoid floating-point drift.
- In JSON APIs, accept and return float `level` (`0.0` .. `4.0`), strictly validated as a multiple of `0.5` in `[0.5, 4.0]` for endorsements.
- **Authoring rule**: Every skill file authors ONLY explicit criteria for **`2.0`** (Foundations), **`3.0`** (Proficient / Entrusted Target), and **`4.0`** (Advanced / Transfer & Mentoring). All other scores are derived uniformly by the engine:
  - `0.0`: Not started yet, or observing only.
  - `0.5`: With coaching, recognizes core vocabulary, concepts, or risk boundaries (`2.0` basics).
  - `1.0`: With direct pairing or step-by-step coaching, applies `2.0` foundations and/or executes parts of `3.0`.
  - `1.5`: Independently meets some (not all) `2.0` foundational criteria.
  - `2.0`: Independently meets all `2.0` foundational criteria (**Foundations** — cleared for supervised execution).
  - `2.5`: Independently meets all `2.0` criteria + partial execution of `3.0` with review/prompting, or a reversible error requiring another pass before solo sign-off.
  - `3.0`: Independently meets all `3.0` target criteria with no major errors or omissions (**Proficient** — self-chosen checklists, runbooks, and tools count as full independence unless unassisted recall is critical).
  - `3.5`: Independently meets all `3.0` criteria + partial progress on `4.0` transfer, system improvement, or coaching.
  - `4.0`: Independently meets `4.0` advanced transfer, system improvement, or mentoring criteria (**Advanced** — unlocks Peer Mentor authority up to `3.0`).

### 2.2 Non-Fungible Recognition & Per-Tree Progress Summary (No XP / Character Levels / Ranks)
- **Zero Scalar Points Economy**: WorkCurriculum intentionally omits Skill XP, global Character Levels, RPG Rank Titles, and XP velocity sparklines from both API responses and UI views to prevent Goodhart's Law quota-gaming and comparative ranking.
- **Derived Badges & Progress Summary** (computed live from `evaluate_learner_graph()`'s `effective_level`, never stored as mutable counters, and paused cleanly while `locked_suspended`):
  - **Skill Badges**: `2.0` outline (Foundations), `3.0–3.5` solid (Proficient), `4.0` gold (Advanced / Peer Mentor).
  - **Domain Completion Badges**: `3.0+` solid only (all enabled skills in the domain at `>= 3.0`; no Gold domain badge grind).
  - **Per-Tree Progress Summary (`progress_summary.by_tree` in `GET /api/state`, rendered on self-Home only — never on Manager Team roster cards)**:
    ```json
    "progress_summary": {
      "by_tree": {
        "<tree_id>": {
          "foundations_count": 4,
          "proficient_count": 3,
          "advanced_count": 1,
          "domains_complete_count": 1,
          "domains_total": 5,
          "skills_total": 45
        }
      }
    }
    ```
  - **Celebrations Watermark (`celebrations_json` / `POST /api/me/celebrations/ack`)**: Tracks only real capability events (new `3.0` Proficient / `4.0` Advanced badges, Domain Completion badges, Peer Mentor unlocks, and newly unlocked map nodes/domains). Legacy `home_seen_level` / `home_seen_rank_title` keys are tolerated on read and stripped by Migration v2.

---

## 3. Users, Workplace Identity, Org Hierarchy, Authority & Ledger

### 3.1 Users, Capability Flags & Org Hierarchy (`lc_engine/org.py`, `lc_engine/authz.py`)
- **Identity fields**: `display_name` (non-unique), `email` (optional, `COLLATE NOCASE`), `job_title`, `manager_id` (single direct manager adjacency list, cycle-checked on write), `is_super_admin` (`0|1`), `can_author_curricula` (`0|1` — grants curriculum catalog/pack editing with **zero** people progress visibility), `mentor_listing_opt_in` (`0|1`).
- **Downward Subtree Visibility**: Resolved via recursive CTE (`WITH RECURSIVE ... UNION`) over active users + active, non-revoked, unexpired `visibility_grants(viewer_id, subject_root_id, include_subtree, granted_by, expires_at, revoked_at)`. Super Admins see all users. Every subject-bearing route passes through central deny-by-default `lc_engine/authz.py`.
- **Primary Auth — Multi-Provider OpenID Connect SSO (Microsoft Entra ID, Google Workspace, Generic OIDC)**: One or more OIDC providers may be active simultaneously (`lc_engine/identity/oidc.py`). All use Authorization Code + PKCE (`S256`), bind `oidc_auth_states.provider` and an `HttpOnly; SameSite=Lax` browser-binding cookie (`__Host-wc_oidc_state` / `wc_oidc_state` hashed in `oidc_auth_states.browser_binding_hash`) to block cross-provider mix-up and Login CSRF attacks, validate ID tokens over the direct TLS token endpoint (OIDC Core §3.1.3.7, including `azp` and finite `exp`/`nbf` checks with redirects disabled), and pin immutable `(provider, subject)` identities (`entra` → `tid:oid`; `google` → `sub` with strict `email_verified: true` and optional `WC_GOOGLE_HOSTED_DOMAIN` `hd` enforcement; `oidc` → `issuer:sub` with strict `https://` endpoints and `email_verified: true`). First SSO login per provider links a pre-created active user by email once; the same user account may link multiple providers simultaneously.
- **Backup Auth — Local Username + Password + Optional TOTP**: Controlled by `WC_LOCAL_AUTH` (`enabled` [default] | `admins-only` | `disabled`; break-glass local Super Admin always permitted). Passwords enforce NIST SP 800-63B-4 (`>= 12` chars min; `>= 15` chars when single-factor without MFA; common-password blocklist; zero arbitrary composition rules) hashed with PBKDF2-HMAC-SHA256 (`600,000` iterations, versioned `pbkdf2_sha256$600000$<salt>$<hash>`, run outside `DB_LOCK`). When `local_credentials.must_change = 1`, authenticated API access is restricted to `GET /api/auth/me`, `PUT /api/me/password`, `POST /api/auth/logout`, and `POST /api/auth/logout-all` until the password is rotated. RFC 6238 TOTP (30s step, ±1 window, replay-protected via `totp_last_step`, server-bound `totp_pending_secret`, 10 hashed single-use recovery codes) is optional for members and mandatory (`mfa_setup_required` prompt, disable blocked) for local Super Admins.
- **First-Run Bootstrap**: Protected by a one-time setup token (`WC_SETUP_TOKEN` or auto-generated token logged once on boot when `users` is empty, verified via `hmac.compare_digest`) or CLI `scripts/create_admin.py`. `GET /api/auth/bootstrap-status` returns **only** `{"needs_setup", "oidc_enabled", "local_auth_mode"}` — zero user names or badges.
- **Sessions**: Rotated on login; `HttpOnly; SameSite=Lax; Path=/` cookie (`__Host-wc_session` with `Secure` over HTTPS, `wc_session` on local HTTP dev). Idle timeout (`WC_SESSION_IDLE_MINUTES`, default `60`) + absolute timeout (`WC_SESSION_ABSOLUTE_HOURS`, default `12`).
- **Departed Employees (Soft-Archive + Explicit Post-Archival Purge)**: `DELETE /api/admin/users/<id>` soft-archives (`archived_at`, revokes sessions). Super Admins may subsequently invoke `POST /api/admin/users/<id>/purge` (only when `archived_at IS NOT NULL`) to permanently delete the user's own progress, credentials, sessions, requests, and user row while **anonymizing `endorsements.approver_id = NULL` (displayed as `"Former member"`) on coworkers' endorsements** so nobody loses earned mastery or breaks 2-peer quorum.

### 3.2 Authority, Sign-Off Requests & Two-Peer Quorum
- **No Self-Sign-Off for Anyone**: `approver_id == learner_id` is unconditionally rejected for all users, including Super Admins.
- **Line Manager (`approver_authority = 'line'`)**: Any active ancestor in the learner's reporting chain may approve `0.5..4.0` unilaterally without needing to hold `>= 3.0` on the skill themselves. Authority is snapshotted on the endorsement so future re-orgs never retroactively invalidate earned mastery.
- **Super Admin (`approver_authority = 'guide'`)**: May approve any non-self learner `0.5..4.0` unilaterally (escalation / break-glass for org roots).
- **Peer Mentor (`approver_authority = 'peer'`)**: Any active member holding active, unlocked `4.0` on `skill_id` may endorse another member (`approver_id != learner_id`) for **`0.5..3.0` ONLY** (`level_x2 <= 6`) via a **member-initiated, text-free `signoff_request`** (2 distinct peers required for quorum). Peers are discoverable in chips ONLY when `mentor_listing_opt_in == 1`, and an open request grants read scope to *that single skill only while pending*.
- **Zero Free-Text Invariant**: Neither `endorsements` nor `signoff_requests` carry notes, comments, or attachments. Every endorsement logs a text-free `security_events` row (`event="endorsement_recorded"`).
- **Computed Achieved Level** (before prerequisite lockout check):
  - For a given `(learner_id, skill_id)`, consider all active endorsements (`revoked_by_batch_id IS NULL`):
  - For each candidate `lvl` in `8, 7, 6, 5, 4, 3, 2, 1` (descending):
    - `has_single = any(e.approver_authority in ('guide', 'line') and e.level_x2 >= lvl)`
    - `peer_approvers = {e.approver_id if e.approver_id is not None else -e.id for e in active if e.approver_authority == 'peer' and e.level_x2 >= lvl}`
    - Achieved at `lvl` if `has_single` OR (`lvl <= 6` and `len(peer_approvers) >= 2`).
    - Return highest achieved `lvl / 2.0` (or `0.0`).
  - Also compute `pending_peer_endorsement`: if a single active L4 peer endorsed higher than `achieved_level`, return `{"target_level": 3.0, "count": 1, "required": 2, "approvers": [{"id": ..., "name": ..., "created_at": ...}]}`.

### 3.3 Audit Trail & Rollbacks
- Table `revocation_batches(id, mode, target_approver_a, target_approver_b, skill_id, since_ts, until_ts, reason, created_by_admin_id, created_at, undone_at, undone_by_admin_id)`.
- Two rollback modes:
  - `mode = "single"`: Revokes all active non-admin (or admin) endorsements by `target_approver_a` (optionally filtered by `skill_id`, `since_ts`, `until_ts`).
  - `mode = "pair"`: Finds all `(learner_id, skill_id)` pairs where **both** `target_approver_a` and `target_approver_b` have active endorsements (optionally filtered by `skill_id`, `since_ts`, `until_ts`), and revokes ONLY endorsements by `target_approver_a` and `target_approver_b` on those shared `(learner_id, skill_id)` pairs.
- **Undo Rollback**: `POST /api/admin/rollbacks/<batch_id>/undo` clears `revoked_by_batch_id` on all endorsements pointing to `batch_id` and sets `undone_at` + `undone_by_admin_id`.
- **Preview Rollback**: `POST /api/admin/rollbacks/preview` simulates the batch in memory without mutating SQLite and returns exact affected counts + per-learner skill drops + newly suspended downstream skills.

---

## 4. Composable Unlock Rules & Conditional Lockout (`lc_engine/graph.py`)

### 4.1 `unlock_rules` Schema (Used on both `domain.json` and `<skill-id>.json`)
`unlock_rules` is an optional object (omitted or `null` or `{"all_of": []}` means **unlocked from Day 1**):

```json
{
  "all_of": [
    { "type": "skill_min", "skill_id": "safety-home-basics.kitchen-safety", "min_level": 3.0 },
    { "type": "domain_count", "domain_id": "numeracy-reasoning", "min_level": 2.0, "count": 2 }
  ]
}
```

Supported rule nodes (recursively composable):
- `{"all_of": [ ...rules ]}` — true iff every child rule is true (empty list = true).
- `{"any_of": [ ...rules ]}` — true iff at least one child rule is true (empty list = true).
- `{"type": "skill_min", "skill_id": "<id>", "min_level": 3.0}` — true iff `effective_level[skill_id] >= min_level`.
- `{"type": "domain_count", "domain_id": "<id>", "min_level": 3.0, "count": 3}` — true iff at least `count` enabled skills in `domain_id` have `effective_level >= min_level`.
- `{"type": "domain_unlocked", "domain_id": "<id>"}` — true iff `domain_id` is currently unlocked.
- `{"type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 2, "core_only": true}` — true iff every enabled domain in `ring` (restricted to `pack_id == "core"` when `core_only` is `true`, the default — falling back to all enabled domains in `ring` if `core_only` is `false` or no `"core"` pack exists) has at least `count_per_domain` enabled skills with `effective_level >= min_level`. When unmet, emits a single positive milestone line in `unmet_requirements` (e.g., `"Ring 1 Foundations (2+ skills at 2.0 in each domain): 3/5 ready — pick any 2 in Everyday Math & Money, Self-Leadership & Habits"`).

*(Note: Disabled/hidden skills and domains are ignored when evaluating `domain_count` and `ring_breadth`, and if a referenced prerequisite skill is explicitly disabled by an Admin, that specific `skill_min` clause evaluates as satisfied so disabling one item never permanently bricks downstream branches! Because `core_only` defaults to `true`, installing optional drop-in packs never silently breaks a learner's Ring 3 breadth progress.)*

### 4.2 Fixed-Point Evaluation & Conditional Lockout
Given a learner's raw `achieved_level` map from the endorsement ledger:
1. Initialize `unlocked_domains = set()`, `unlocked_skills = set()`, `effective_level = {}` (all `0.0`).
2. Iterate until fixed point (max `len(domains) + len(skills) + 2` passes):
   - A domain `d` (if enabled) becomes unlocked when its `unlock_rules` evaluate true under current `(unlocked_domains, effective_level)`.
   - A skill `s` (if enabled) becomes unlocked when `s.domain_id in unlocked_domains` AND `s.unlock_rules` evaluate true under current `(unlocked_domains, effective_level)`.
   - For every unlocked skill `s`, set `effective_level[s.id] = achieved_level[s.id]`.
3. Final per-skill status for UI:
   - `"unlocked"` (or `"mastered"` if `effective_level >= 3.0`): `s.id in unlocked_skills`.
   - `"locked_suspended"`: `s.id not in unlocked_skills` AND `achieved_level[s.id] > 0.0` (earned work preserved in ledger, paused in UI until missing prerequisites are re-earned!).
   - `"locked"`: `s.id not in unlocked_skills` AND `achieved_level[s.id] == 0.0`.
4. Also compute `unmet_requirements` (human-readable list of unmet prerequisite labels) for `"locked"` and `"locked_suspended"` skills/domains so first-time users immediately see *why* something is locked and *how* to unlock it!

---

## 5. Pack, Domain, Skill & Quiz File Contracts (`packs/`)

### 5.1 Folder Structure
```text
packs/
└── <pack-id>/
    ├── pack.json
    └── domains/
        └── <domain-id>/
            ├── domain.json
            ├── quiz.json
            └── skills/
                └── <skill-id>.json
```
*(Filename for `<skill-id>.json` uses the skill slug, e.g., `kitchen-safety.json`, while the `id` inside is `<domain-id>.<slug>`, e.g., `safety-home-basics.kitchen-safety`.)*

### 5.2 `pack.json` *(illustrated with the optional bundled starter pack)*
```json
{
  "id": "life-ring-1",
  "name": "Life Foundations (Ring 1)",
  "version": "1.0.0",
  "description": "Foundational everyday life skills.",
  "author": "LifeCurriculum",
  "tree_id": "life-curriculum",
  "tree_name": "Life Curriculum",
  "tree_description": "Core real-world life skills — from everyday foundations and outdoor craft to personal finance, civics, and adulthood mastery.",
  "ring_titles": {
    "1": "RING 1 · ROOTS",
    "2": "RING 2 · PRACTICAL INDEPENDENCE",
    "3": "RING 3 · ADULTHOOD & MASTERY"
  },
  "ring_horizon_label": "Adulthood Domains Ahead",
  "source_repo": "",
  "source_branch": "main",
  "source_path": "packs/life-ring-1"
}
```
- Optional **`tree_description`** (string, falling back to the first member pack's `description`), **`ring_titles`** (`{"1": "...", "2": "...", "3": "..."}`), and **`ring_horizon_label`** (string) customize the `+ Tree` / `Manage Trees` summary card, ring banners, and Day-1 Frontier outer horizon label per skill tree. When multiple enabled packs share a `tree_id` (or hard `requires` link; soft `recommends` never fuses distinct trees), `compute_trees()` merges `ring_titles` across member packs (first non-empty value per ring key in sorted `pack_id` order wins) and takes the first non-empty `tree_description` and `ring_horizon_label` (default `""`).

### 5.3 `domain.json`
```json
{
  "id": "cooking-nutrition",
  "name": "Cooking & Nutrition",
  "short_name": "Cooking",
  "ring": 2,
  "order": 5,
  "icon": "flame",
  "accent_hint": "#FA6800",
  "description": "Knife skills, food safety, everyday cooking, nutrition, and feeding a group.",
  "unlock_rules": {
    "all_of": [
      { "type": "skill_min", "skill_id": "safety-home-basics.kitchen-safety", "min_level": 3.0 }
    ]
  }
}
```
- `ring`: Positive integer `1..20` (e.g., `1` for Roots / Foundations unlocked Day 1, `2` for Applied / Practical Craft, `3` for Independence / Mastery, `4+` for deeper custom tiers). Custom ring titles can be configured in `pack.json`'s `ring_titles`.

### 5.4 `<skill-slug>.json` (One File Per Skill!)
```json
{
  "id": "cooking-nutrition.knife-skills",
  "domain_id": "cooking-nutrition",
  "name": "Knife Skills & Prep",
  "summary": "Safely grip, hone, and use a chef's knife for uniform everyday meal prep.",
  "order": 2,
  "skill_type": "capability",
  "unlock_rules": null,
  "scale": {
    "2.0": {
      "label": "Foundational Knowledge",
      "criteria": [
        "Names essential knife types (chef's, paring, serrated) and their proper uses.",
        "Explains pinch grip, claw hand positioning, and cutting-board stabilization mechanics.",
        "Explains why sharp knives are safer than dull ones, plus safe washing, drying, honing, and storage rules."
      ]
    },
    "3.0": {
      "label": "Independent Mastery (Target)",
      "criteria": [
        "Maintains consistent pinch grip, claw hand, and a stabilized board across a full prep session with zero safety violations.",
        "Produces uniform slices, dices, and fine minces on contrasting vegetables cleanly.",
        "Hones a chef's knife safely and hand-washes, dries, and stores knives immediately after use."
      ]
    },
    "4.0": {
      "label": "Above & Beyond (Complete at least one)",
      "criteria": [
        "Safely breaks down an awkward or high-resistance unfamiliar ingredient by adapting grip, surface stabilization, and blade choice.",
        "Coaches a beginner through their first knife-prep session using Active Listening and constructive grip/claw feedback without taking over."
      ]
    }
  },
  "resources": [
    {
      "title": "The Complete Cookbook for Young Chefs",
      "type": "book",
      "author_or_source": "America's Test Kitchen",
      "isbn": "978-1492670025",
      "url": "https://www.americastestkitchen.com/",
      "age_band": "8-12",
      "covers_levels": ["2.0", "3.0"],
      "duration_or_scope": "Kitchen Basics: Knife Skills section (~10 pages)",
      "co_review_recommended": false,
      "notes": "Illustrated, youth-facing step-by-step photos of safe grips and basic vegetable cuts."
    }
  ]
}
```
- **`skill_type`** (optional, default `"capability"`): `"capability"` (Type A single-session demonstration), `"work_activity"` (EPA-aligned applied work with `3.0` *Entrusted* bounded ≤ 1–2 week vehicle and `work_context[]` surfaced from `2.0` onward as *"Cleared for supervised work"*), or `"habit"` (Type B bounded habit experiment). Validator enforces that **zero Ring 1 Day-1 roots** (`unlock_rules` empty) may have `"skill_type": "habit"`.
- **`work_context`** (optional, default `[]`, required non-empty on workplace `work_activity` skills by the Method I linter): List of up to `20` swappable applied-work context strings (max `240` chars each; zero hardcoded Jira/ticket IDs or due dates). Surfaced from `2.0` onward (`work_context_active: true` when `effective_level >= 2.0`).
- **`peer_mentorable`** (optional boolean, default `true` on shared packs): Forced to `false` on all `individual` (`ind-*`) tracks and enforced across `authz.can_endorse`, `build_skill_approval_context`, and `GET /api/people/search?scope=mentors`.
- **`experience_level`** (optional on skills & workplace resources): One of `{"foundational", "practitioner", "senior", "all-levels"}`.
- **`resources`** (optional, default `[]`): List of verified learning resources. Each item requires non-empty strings `title`, `author_or_source`, `duration_or_scope`, `notes`; `type` in `{"book", "video", "guide", "interactive", "runbook", "sandbox", "internal"}`; valid `experience_level` (`{"foundational", "practitioner", "senior", "all-levels"}`) OR legacy `age_band` (`{"8-12", "12-18", "all-ages"}`); `covers_levels` non-empty subset of `{"2.0", "3.0", "4.0"}`; `url` optional for `{"book", "runbook", "sandbox", "internal"}` and required for `{"video", "guide", "interactive"}`; any non-empty `url` MUST start with `"https://"` with valid host, zero whitespace, zero userinfo (`user:pass@`), and zero ASCII control chars (when `WC_INTERNAL_RESOURCE_HOSTS` is set, `internal`/`runbook`/`sandbox` URLs must match the allowlisted host/wildcard suffix); optional `isbn` (string) and `co_review_recommended` (bool, default `false`). **Zero hallucinated titles or unverified URLs.**

### 5.5 `quiz.json` (Domain & Single-Skill Fast-Forward Check — Schema v2, Strictly Capped at `2.0`)
Placement quizzes are **objective, criterion-referenced checks of Level `2.0` ONLY** (`0.0`–`2.0`; NEVER `3.0` or `4.0`, because `3.0` requires live real-world demonstration).

```json
{
  "schema_version": 2,
  "domain_id": "safety-readiness",
  "title": "Safety & Readiness — Fast-Forward Check",
  "description": "See which Level 2.0 foundations you already know so you can jump straight to hands-on 3.0 practice!",
  "max_level": 2.0,
  "skill_checks": [
    {
      "skill_id": "safety-readiness.kitchen-safety",
      "questions": [
        {
          "id": "kitchen-safety-q1",
          "criterion_index": 0,
          "critical_safety": true,
          "prompt": "Oil in a frying pan suddenly catches fire on the stove. What should you do first?",
          "options": [
            { "id": "a", "label": "Pour a glass of cold water onto the pan", "correct": false },
            { "id": "b", "label": "Turn off the burner and slide a metal lid over the pan", "correct": true },
            { "id": "c", "label": "Carry the burning pan quickly to the sink", "correct": false },
            { "id": "u", "label": "I'm not sure yet", "correct": false, "is_unsure": true }
          ],
          "explanation": "Water makes burning oil explode outward. Turning off the heat and smothering the pan with a metal lid cuts off oxygen safely."
        }
      ]
    }
  ]
}
```
- **Schema v2 Rules** (enforced by `lc_engine/graph.py` when `schema_version == 2` or `skill_checks` is present; legacy v1 `questions` files remain backward-compatible during migration and can be rejected via `python3 scripts/validate_packs.py --strict-v2`):
  - `max_level` MUST be `<= 2.0`. Hard-clamped to `<= 2.0` (`{0.0, 0.5, 1.0, 1.5, 2.0}`) across validator, API, ledger, and UI.
  - **100% enabled skill coverage** in `skill_checks` by default, OR optional **`"partial_coverage": true`** on workplace packs to cover a non-empty subset of enabled skills (every covered skill still requires **3–4 questions**, 4 when `scale["2.0"].criteria` has 4 bullets, and every `criterion_index` `0..k-1` covered); **3–4 non-unsure options** + **1 `"is_unsure": true`** option + 1-sentence `explanation`.
  - **Deterministic Scoring**: 3-item (`0→0.0, 1→0.5, 2→1.5, 3→2.0`); 4-item (`0→0.0, 1→0.5, 2→1.0, 3→1.5, 4→2.0`). Any missed/unsure `"critical_safety": true` item caps that skill at **`min(computed, 1.0)`** and sets `safety_review_required: true`.
  - Submitting a Knowledge Check queues a `"pending"` row in `placement_submissions` for Manager/Admin review (with per-proposal `score` & `safety_review_required` metadata; review decisions are strictly capped at `<= 2.0`), OR when an authorized reviewer submits for a learner with `confirm_immediately: true`, confirms the `<= 2.0` endorsements directly into `endorsements`.

---

## 6. Bundled Starter Pack Registry (`packs/life-ring-1..3` — 17 Domains · 158 Skills + Optional Extension Pack)

> **Bundled Starter Catalog on Disk** (`python3 scripts/validate_packs.py --strict-v2` & `python3 -m unittest tests/test_curriculum_quality.py`):
> - **3 Modular Ring Packs** (`life-ring-1`: 5 Ring 1 domains / 45 skills; `life-ring-2`: 7 Ring 2 domains / 64 skills; `life-ring-3`: 5 Ring 3 domains / 49 skills; `17` domains / `158` skills enabled by default) + **1 Optional Extension Pack** (`packs/example-extension/`, `id: "backcountry-aquatics"`, Ring 2, `3` skills, `default_disabled: true`) = **18 domains, 161 skills** total on disk.
> - **100% Schema v2 Compliant**: All 18 domains ship with Schema v2 `quiz.json` (`max_level: 2.0`, 100% skill coverage), explicit `skill_type`, 4-lens rubrics (`2.0` declarative / `3.0` observable target / `4.0` `"Above & Beyond (Complete at least one)"`), and verified real-world `resources`.
> - **Workplace Packs**: Teams typically import bespoke workplace tracks (`shared_db` or `individual` `ind-u<id>-*`) via [`builder/`](../builder/README.md) (`WorkCurriculumBuilder`) into encrypted `db_packs`, and can toggle off the bundled starter packs in `pack_settings` at any time.
> - **Root Frontier Rule**: Ring 1 Day-1 unlocked root skills are 100% Type-A (`"skill_type": "capability"`; zero `"habit"` skills on Day 1).
> - **T-Shaped Breadth Progression (`ring_breadth`, `core_only: true`)**: Ring 2 entry stays open via direct 1-hop `2.0` prerequisites, while Ring 1 breadth checkpoints gate capstones and Ring 3 domains without interfering with optional extension packs or individual DB tracks.

### Ring 1 — Life Foundations (`life-ring-1` · 5 Domains · 45 Skills)
1. **`communication-agency`** (11 skills)
2. **`everyday-craft-home`** (8 skills)
3. **`everyday-math-money`** (8 skills)
4. **`safety-readiness`** (9 skills)
5. **`self-leadership-habits`** (9 skills)

### Ring 2 — Life Craft & Outdoors (`life-ring-2` · 7 Domains · 64 Skills + 1 Extension)
6. **`cooking-nutrition`** (11 skills)
7. **`digital-life-tech`** (6 skills)
8. **`first-aid-response`** (8 skills)
9. **`home-maintenance-trades`** (10 skills)
10. **`movement-body-health`** (6 skills)
11. **`outdoors-wilderness`** (11 skills)
12. **`relationships-social`** (12 skills)
- **Drop-In Extension**: **`packs/example-extension/`** (`id: "backcountry-aquatics"`, Ring 2, 3 skills, `default_disabled: true`) — Demonstrates zero-core-edit third-party pack extensibility.

### Ring 3 — Life Independence (`life-ring-3` · 5 Domains · 49 Skills)
13. **`career-adult-logistics`** (7 skills)
14. **`civics-law-community`** (10 skills)
15. **`personal-finance`** (11 skills)
16. **`rhetoric-philosophy`** (10 skills)
17. **`science-world`** (11 skills)

---

## 7. SQLite Schema (`lc_engine/db.py`, `lc_engine/migrations.py` — `user_version = 6`)

```sql
users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  display_name TEXT NOT NULL,
  email TEXT COLLATE NOCASE,
  job_title TEXT NOT NULL DEFAULT '',
  manager_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  is_super_admin INTEGER NOT NULL DEFAULT 0 CHECK(is_super_admin IN (0, 1)),
  can_author_curricula INTEGER NOT NULL DEFAULT 0 CHECK(can_author_curricula IN (0, 1)),
  mentor_listing_opt_in INTEGER NOT NULL DEFAULT 0 CHECK(mentor_listing_opt_in IN (0, 1)),
  theme_id TEXT DEFAULT 'atlas',
  theme_mode TEXT DEFAULT 'dark',
  accent_color TEXT DEFAULT '#1F8A88',
  celebrations_json TEXT DEFAULT NULL,
  archived_at TEXT DEFAULT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
)

user_identities (
  provider TEXT NOT NULL CHECK(provider IN ('entra', 'google', 'oidc', 'local')),
  subject TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  last_login_at TEXT,
  PRIMARY KEY (provider, subject)
)

local_credentials (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL,
  totp_secret TEXT,
  totp_pending_secret TEXT,
  totp_enabled_at TEXT,
  totp_last_step INTEGER,
  recovery_codes_json TEXT,
  must_change INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
)

sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  auth_method TEXT NOT NULL DEFAULT 'local',
  created_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  idle_expires_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
)

auth_throttle (
  key TEXT PRIMARY KEY,
  failures INTEGER NOT NULL DEFAULT 0,
  locked_until REAL NOT NULL DEFAULT 0
)

oidc_auth_states (
  state TEXT PRIMARY KEY,
  provider TEXT NOT NULL DEFAULT 'entra',
  nonce TEXT NOT NULL,
  code_verifier TEXT NOT NULL,
  browser_binding_hash TEXT,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL
)

mfa_challenges (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL
)

visibility_grants (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  viewer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  subject_root_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  include_subtree INTEGER NOT NULL DEFAULT 1 CHECK(include_subtree IN (0, 1)),
  granted_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  revoked_at TEXT DEFAULT NULL
)

revocation_batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mode TEXT NOT NULL CHECK(mode IN ('single', 'pair')),
  target_approver_a INTEGER REFERENCES users(id) ON DELETE SET NULL,
  target_approver_b INTEGER REFERENCES users(id) ON DELETE SET NULL,
  skill_id TEXT,
  since_ts TEXT,
  until_ts TEXT,
  reason TEXT NOT NULL DEFAULT '',
  created_by_admin_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  undone_at TEXT,
  undone_by_admin_id INTEGER REFERENCES users(id) ON DELETE SET NULL
)

endorsements (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  skill_id TEXT NOT NULL,
  level_x2 INTEGER NOT NULL CHECK(level_x2 BETWEEN 1 AND 8),
  approver_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  approver_authority TEXT NOT NULL CHECK(approver_authority IN ('guide', 'line', 'peer')),
  created_at TEXT NOT NULL,
  revoked_by_batch_id INTEGER REFERENCES revocation_batches(id),
  skill_hash TEXT DEFAULT NULL,
  purged_approver_token TEXT DEFAULT NULL
)

-- Partial unique index enforcing case-insensitive uniqueness on non-empty user emails:
-- CREATE UNIQUE INDEX idx_users_email_unique ON users(LOWER(TRIM(email))) WHERE email IS NOT NULL AND TRIM(email) != '';

signoff_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  skill_id TEXT NOT NULL,
  target_level_x2 INTEGER NOT NULL CHECK(target_level_x2 BETWEEN 1 AND 8),
  approver_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK(status IN ('pending', 'approved', 'declined', 'cancelled', 'expired')),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  resolved_at TEXT DEFAULT NULL,
  endorsement_id INTEGER REFERENCES endorsements(id)
)

security_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  actor_id INTEGER,
  event TEXT NOT NULL,
  subject_id INTEGER,
  meta_json TEXT NOT NULL DEFAULT '{}'
)

app_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
)

active_skills (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  skill_id TEXT NOT NULL,
  pinned_at TEXT NOT NULL,
  PRIMARY KEY (user_id, skill_id)
)

placement_submissions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  domain_id TEXT NOT NULL,
  proposals_json TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('pending', 'reviewed')),
  created_at TEXT NOT NULL,
  reviewed_by_admin_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  reviewed_at TEXT
)

curriculum_overrides (
  entity_type TEXT NOT NULL CHECK(entity_type IN ('domain', 'skill')),
  entity_id TEXT NOT NULL,
  pack_id TEXT NOT NULL,
  disabled INTEGER NOT NULL DEFAULT 0,
  override_json TEXT,
  base_hash TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (entity_type, entity_id)
)

pack_sources (
  pack_id TEXT PRIMARY KEY,
  repo_url TEXT NOT NULL,
  branch TEXT NOT NULL DEFAULT 'main',
  subpath TEXT NOT NULL DEFAULT '',
  last_synced_at TEXT,
  last_commit_sha TEXT,
  file_hashes_json TEXT NOT NULL DEFAULT '{}'
)

pack_settings (
  pack_id TEXT PRIMARY KEY,
  disabled INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
)

user_tree_preferences (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  tree_id TEXT NOT NULL,
  visible INTEGER NOT NULL CHECK(visible IN (0, 1)),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_id, tree_id)
)

db_packs (
  pack_id TEXT PRIMARY KEY,
  scope TEXT NOT NULL CHECK(scope IN ('shared_db', 'individual')),
  owner_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  version TEXT NOT NULL DEFAULT '1.0.0',
  description TEXT NOT NULL DEFAULT '',
  tree_id TEXT NOT NULL,
  tree_name TEXT NOT NULL,
  tree_description TEXT NOT NULL DEFAULT '',
  ring_titles_json TEXT NOT NULL DEFAULT '{}',
  ring_horizon_label TEXT NOT NULL DEFAULT '',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  revision INTEGER NOT NULL DEFAULT 1,
  disabled INTEGER NOT NULL DEFAULT 0 CHECK(disabled IN (0, 1)),
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
)

db_pack_entities (
  pack_id TEXT NOT NULL REFERENCES db_packs(pack_id) ON DELETE CASCADE,
  entity_type TEXT NOT NULL CHECK(entity_type IN ('domain', 'skill', 'quiz', 'icon')),
  entity_id TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  disabled INTEGER NOT NULL DEFAULT 0 CHECK(disabled IN (0, 1)),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (pack_id, entity_type, entity_id)
)

curriculum_assignments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pack_id TEXT NOT NULL REFERENCES db_packs(pack_id) ON DELETE CASCADE,
  target_type TEXT NOT NULL CHECK(target_type IN ('org', 'user', 'subtree')),
  target_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  assigned_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  revoked_at TEXT DEFAULT NULL
)
```

---

## 8. REST API Contract (`server.py` — Milestones 2–4)

All endpoints return JSON with `Cache-Control: no-store` and use **`snake_case`** as the canonical HTTP JSON & query-parameter wire contract (matching SQLite columns, Python domain models, and pack JSON schemas 1:1; frontend helpers in `public/js/api.js` normalize JS `camelCase` option objects at the client boundary). Errors return `{"error": "<message>"}` with appropriate HTTP status (`400`, `401`, `403`, `404`, `409`, `429`).

### Health, Auth & Account Security
- `GET /api/health` → lightweight liveness/DB check (`{"ok": true}`)
- `GET /api/auth/bootstrap-status` → `{"needs_setup": bool, "oidc_enabled": bool, "oidc_providers": [{"id", "label", "login_url"}], "local_auth_mode": "enabled"|"admins-only"|"disabled"}` *(zero user names, profiles, or badges)*
- `POST /api/auth/bootstrap` `{setup_token, display_name, username, password, email?}` → verifies one-time setup token (`WC_SETUP_TOKEN` or boot-generated token), creates first local Super Admin, sets session cookie → `{"user": {...}, "mfa_setup_recommended": true}`
- `POST /api/auth/login` `{username, password}` → enforces `WC_LOCAL_AUTH` and atomic pre-verify throttle; returns either `{"user": {...}, "active_skill_count": int, "default_view": "team"|"home"|"tree", "mfa_setup_recommended": bool}` (with session cookie) OR `{"mfa_required": true, "mfa_token": "<short-lived token>"}` (no session cookie yet)
- `POST /api/auth/mfa/verify` `{mfa_token, code}` → verifies 6-digit TOTP (with replay check) or single-use recovery code, rotates session cookie → `{"user": {...}, "active_skill_count": int, "default_view": ...}`
- `GET /api/auth/oidc/<provider>/login` (plus legacy `/api/auth/oidc/login` alias for `entra`) → redirects (`302`) to the configured provider (`entra`, `google`, or `oidc`) authorize endpoint with PKCE (`S256`), `state` (bound to `provider`), and `nonce`
- `GET /api/auth/oidc/<provider>/callback` (plus legacy `/api/auth/oidc/callback` alias for `entra`) → validates `state` + provider binding + exchanges code over TLS + verifies claims + links/looks up `(provider, subject)`, sets session cookie, redirects to `/`
- `POST /api/auth/logout` → revokes current session and clears cookie
- `POST /api/auth/logout-all` → revokes all sessions for current user and clears cookie
- `GET /api/auth/me` → current user + capabilities (`is_super_admin`, `can_author_curricula`, `has_reports`, `incoming_request_count`, `has_local_credentials`, `totp_enabled`, `mentor_listing_opt_in`, `auth_method`) + theme prefs + `active_skill_count` + `default_view`
- `PUT /api/me/preferences` `{themeId, theme, accentColor}` → saves current user's theme settings
- `PUT /api/me/mentor-opt-in` `{opt_in: bool}` → opts in/out of Peer Mentor discovery chips
- `PUT /api/me/password` `{current_password, new_password}` → updates local password (revokes other sessions)
- `GET /api/me/mfa/totp` → returns `{totp_enabled: bool}` (or generates pending `secret`, `otpauth_uri`, and offline ISO/IEC 18004 QR matrix `qr_rows` / `qr_size` when `?setup=1`)
- `POST /api/me/mfa/totp` `{secret, code}` → verifies TOTP code, enables TOTP, returns one-time `recovery_codes: [...]`
- `DELETE /api/me/mfa/totp` `{password, code}` → disables TOTP (blocked for local-only Super Admins if policy requires MFA)
- `GET /api/themes` → auto-discovers `public/themes/*/theme.json` → `{"themes": [...]}`

### Member Curriculum, State, Team & Sign-Off Requests
- `GET /api/state?learner_id=<optional>` → enforces `authz.can_view_progress(viewer, subject_id)`; returns:
  - `viewer`: `{"id", "is_self", "can_view", "can_request_signoff", "can_author_curricula", "is_super_admin", "has_reports"}`
  - `learner`: `{"id", "name", "display_name", "email", "job_title", "manager_id", "is_super_admin", "can_author_curricula", "mentor_listing_opt_in"}`
  - `progress_summary`: `{"by_tree": {...}}` *(included when `is_self` is true; omitted on manager views of others)*
  - `ring_breadth`, `ring_breadth_by_tree`, `active_skill_ids`, `visible_tree_ids`, `trees`, `domains` (incl. `unlock_rules`), `celebrations`
  - `skills`: each skill includes `approval: {"viewer_can_approve": bool, "viewer_max_level": 4.0|3.0|null, "chips": [{"id", "name", "relation": "line"|"mentor"}], "pending_request": {"id", "target_level", "approver_id", "approver_name", "created_at"} | null}` and `endorsements: [{"id","level","approver_id","approver_name","approver_authority","created_at"}]` (`approver_name = "Former member"` when `approver_id IS NULL`). *(No org-wide `eligible_approvers_by_skill`.)*
- `GET /api/team?root=<user_id>` → lightweight one-level subtree view (`authz` checks `root in visible_subject_ids(viewer)`): returns `{root, breadcrumbs, members: [{id, display_name, job_title, is_super_admin, can_author_curricula, has_reports, report_count, focus: [{skill_id, name, effective_level}], pending_requests_for_viewer: [...], pending_placements_count}], incoming_peer_requests: [...]}`. *(Zero mastery counts, zero `last_activity`.)*
- `GET /api/people/search?q=<query>&scope=<subtree|mentors>&skill_id=<optional>&limit=<optional>&managers_only=<0|1>&assignable_only=<0|1>` → `scope=subtree` searches within `visible_subject_ids(viewer)` (or strictly assignable targets when `assignable_only=1`, capped at `limit <= 200`, returning `display_name`, `email`, `job_title`, `manager_id`, `manager_name`, `has_reports`, `report_count`, `subtree_count`; `managers_only=1` filters to managers with direct reports); `scope=mentors&skill_id=<id>` returns names/IDs of opted-in `4.0` peers on `skill_id` (never self).
- `POST /api/active-skills/toggle` `{skill_id}` → toggles pinned focus for current user.
- `PUT /api/me/trees` `{tree_id, visible, learner_id?}` → non-destructively toggles visible tree (`learner_id` requires `is_self` or `can_endorse`/Super Admin).
- `POST /api/me/celebrations/ack` `{scope: "home"|"map"|"both", source_skill_ids?}` → advances celebration watermark for current user.
- `POST /api/endorsements` `{learner_id, skill_id, level}` → logged-in viewer endorses `learner_id` (enforces `authz.can_endorse`; NEVER self; writes `security_events` row) → returns updated `skill` + `progress_summary` (if self).
- `POST /api/signoff-requests` `{skill_id, target_level, approver_id}` → creates text-free pending request (14-day expiry) from current user to eligible `approver_id`.
- `GET /api/signoff-requests` → returns `{incoming: [...], outgoing: [...]}` (incoming includes single-skill scale + requester's current level so Peer Mentors can review without tree access).
- `POST /api/signoff-requests/<id>/resolve` `{action: "approve"|"adjust"|"decline", level?}` → approver resolves from their own session (`approve`/`adjust` re-checks `authz.can_endorse` and records endorsement; `decline` marks declined with zero reason text).
- `DELETE /api/signoff-requests/<id>` → requester cancels their own pending request.

### Knowledge Checks (Strict Level `2.0` Cap)
- `GET /api/domains/<domain_id>/quiz` → returns `quiz.json` payload (`max_level: 2.0`, `latest_submission`).
- `POST /api/domains/<domain_id>/quiz/submit` `{proposals: [...], learner_id?, confirm_immediately?}`:
  - Hard-clamps every `proposed_level <= 2.0`.
  - `confirm_immediately: true` is allowed **only** when the logged-in viewer is a line manager or Super Admin for `learner_id` AND `viewer.id != learner_id` (never self-approval!). Otherwise queues `"pending"` submission routed to the user's upward reporting chain.
- `GET /api/admin/placements` → lists pending submissions scoped strictly to `visible_subject_ids(viewer)` (excluding viewer's own submissions!).
- `POST /api/admin/placements/<id>/review` `{decisions: [{"skill_id", "approved_level"}]}` → enforces `authz.can_endorse` for `learner_id` (never self!).

### Super Admin & Curriculum Author Endpoints
- `GET /api/admin/users` *(Super Admin only)* → directory of active + archived users (with `manager_id`, `email`, `job_title`, capability flags, `has_local_credentials`, `totp_enabled`, `entra_linked`, operational counts — zero mastery counts).
- `POST /api/admin/users` *(Super Admin only)* `{display_name, email?, job_title?, manager_id?, is_super_admin?, can_author_curricula?, username?, password?}` → creates user (cycle-checks `manager_id`).
- `PUT /api/admin/users/<id>` *(Super Admin only)* → updates profile, `manager_id` (cycle-checked), capability flags, or resets local password (prevents demoting last active Super Admin; invalidates sessions on privilege drop/password reset).
- `DELETE /api/admin/users/<id>` *(Super Admin only)* → soft-archives user (`archived_at`, revokes sessions; prevents archiving last active Super Admin or self).
- `POST /api/admin/users/<id>/restore` *(Super Admin only)* → restores archived user.
- `POST /api/admin/users/<id>/purge` *(Super Admin only)* → **permanently deletes an already-archived user's records** (`archived_at IS NOT NULL`) while anonymizing `endorsements.approver_id = NULL` on coworkers' endorsements and recording a PII-free `security_events` row.
- `POST /api/admin/users/import-csv` *(Super Admin only)* `{csv_text}` → bulk imports/updates users & `manager_email` links cleanly.
- `GET/POST/DELETE /api/admin/visibility-grants` *(Super Admin only)* → manage expiring dotted-line visibility grants.
- `GET /api/admin/security-events` *(Super Admin only)* → recent PII-free security audit events.
- `GET /api/admin/backup` *(Super Admin only)* → consistent live DB + local custom packs `.zip` download (`workcurriculum-backup-YYYYMMDD-HHMMSS.zip`).
- `GET /api/admin/audit`, `POST /api/admin/rollbacks/preview`, `POST /api/admin/rollbacks`, `POST /api/admin/rollbacks/<batch_id>/undo` *(Super Admin only)*.
- `GET /api/admin/curriculum`, `PUT /api/admin/curriculum/override`, `POST /api/admin/curriculum/custom-skill`, `POST /api/admin/packs/toggle`, `POST /api/admin/packs/remove`, `/api/admin/sync/*` *(Super Admin OR `can_author_curricula`; `save_override` strictly rejects `ind-*` and DB-pack entities)*.

### Scoped Encrypted DB Packs, Individual Clones & Bundle Import (`lc_engine/db_packs.py`)
- **Per-Subject Resolution (`catalog_for(conn, subject_id)`)**: Merges filesystem packs + applicable enabled `shared_db` packs (`org`, `user`, or `subtree` assignments) + the subject's own enabled `individual` packs (`scope='individual', owner_user_id=subject_id`). User A's `individual` packs never appear in User B's catalog or `can_author_curricula` views. All `individual` packs use owner-namespaced `ind-u<owner_id>-*` pack IDs, `ind-*` entity IDs, and forced `peer_mentorable: false`.
- **Optimistic Concurrency (`409 Conflict`)**: All DB-pack mutations (`PUT`/`DELETE` pack, `PUT` entity, explicit-pack clone, update import) require integer `expected_revision` (or `If-Match` header) and return `409` with `{"error": "...", "current_revision": N}` on mismatch.
- **Authorization Matrix**:
  - `shared_db` authoring/import/org-assignment: Super Admin OR `can_author_curricula` (zero people visibility; pure curriculum authors see only `org` assignments).
  - `individual` authoring/import/cloning & `user`/`subtree` assignments: Super Admin OR ancestor Line Manager of the target user (never self-for-self for non-admins, never `can_author_curricula` alone). Unauthorized or missing `ind-*` probes return uniform `403` (zero existence/revision oracle).
- Endpoints:
  - `GET /api/curricula/db-packs?scope=<shared_db|individual>&owner_user_id=<optional>` → authz-filtered list of DB packs.
  - `POST /api/curricula/db-packs` `{scope, owner_user_id?, pack_id?, name, version?, description?, tree_id?, tree_name?, ring_titles?, ring_horizon_label?}` → creates DB pack (`201`, `revision: 1`, rejects filesystem pack collisions).
  - `GET /api/curricula/db-packs/<pack_id>` → pack metadata, entities, and authz-filtered `assignments`.
  - `PUT /api/curricula/db-packs/<pack_id>` `{expected_revision, ...}` → updates metadata/disabled (`409` on mismatch).
  - `DELETE /api/curricula/db-packs/<pack_id>` `{expected_revision}` (or `?expected_revision=` / `If-Match`) → deletes pack (`409` on mismatch).
  - `PUT /api/curricula/db-packs/<pack_id>/entities` `{expected_revision, entity_type, entity_id, payload, disabled?}` → validates entity schema/DAG/cycles/SVG depth/collisions, upserts, bumps `revision`.
  - `POST /api/curricula/db-packs/clone-skill` `{owner_user_id, source_skill_id, pack_id?, expected_revision?, overrides?}` → clones a shared skill into an immutable `ind-u<owner_id>-*` skill (`peer_mentorable: false`) without mutating the source skill.
  - `GET /api/curricula/assignments?pack_id=<optional>&include_revoked=<0|1>` → authz-filtered list of active assignments (excludes revoked rows by default; includes `target_user_name`).
  - `POST /api/curricula/assignments` `{pack_id, target_type, target_user_id? | target_user_ids?}` → creates single or atomic idempotent batch `org`/`user`/`subtree` assignments (`201`, returns `{"assignments": [...]}` plus `"assignment"` for single-target requests).
  - `DELETE /api/curricula/assignments/<id>` → revokes an assignment.
  - `POST /api/curricula/import` `{bundle: {pack, domains, skills, quizzes?, icons?}, scope?, owner_user_id?, commit?, expected_revision?, assign_to?}` → full schema/DAG/SVG/collision validate+preview (`commit: false` makes zero DB writes; `commit: true` commits atomically with `assign_to` defaulting to `"none"` for reusable `shared_db` packs or fails `400`/`409` and logs `curriculum_pack_imported`).
- **Standalone Authoring Kit (`builder/`)**: Zero-dependency Python 3 stdlib kit (`builder/validate.py`, `builder/export_bundle.py`, `builder/persona_sim_brief.py`, `builder/review/04-review-rubric.md`, `builder/review/persona-simulation.md`, Draft 2020-12 JSON schemas, templates, `AGENT_PROMPT.md`, and `builder/examples/incident-response-starter/`) exportable directly to `mile357/WorkCurriculumBuilder`.

---

## 9. Frontend Module Contracts (`public/tree.js` & `public/print.js`)

### `public/tree.js` (Owned by `frontend-tree`)
Exported API imported by `public/app.js`:
```js
export function createSkillTree(containerEl, callbacks)
// callbacks: { onSelectSkill(skillId), onSelectDomain(domainId), onTakeQuiz(domainId), onToggleActive(skillId) }
// returns controller: { update(state, opts), focusDomain(domainId), resetView(), destroy() }
```
- Renders an interactive, responsive **Radial Skill Tree SVG** (pan/drag, wheel/pinch + `+/-` buttons, Fit-to-View button, Ring filter / Domain focus pills) using strictly CSS theme tokens (`var(--bg-canvas)`, `var(--bg-tile)`, `var(--accent)`, `var(--accent-fg)`, `var(--accent-text)`, `var(--text-primary)`, `var(--text-muted)`, `var(--border-color)`, `var(--success-color)`, `var(--warning-color)`, `var(--danger-color)`).
- **Frontier Horizon Progressive Map Disclosure (Default Mode)**:
  - Supports `"frontier"` (default for new users) and `"full"` view modes persisted in `localStorage` (`lc_tree_view_mode`) via an accessible `Frontier` / `Full Map` toggle pill (`>= 44px` height).
  - **Stable World Coordinates**: `computeConstellationLayout()` computes identical world positions in both modes so blooming a newly unlocked portal or toggling `Frontier ↔ Full Map` never jumps existing nodes.
  - **`"frontier"` Mode Visibility**: Renders unlocked skills (including `mastered` and `locked_suspended`) + 1-hop next skills inside unlocked domains (muted dashed silhouettes), hiding locked nodes `2+` hops deep. Locked Ring 2 domains (and locked Ring 3 domains once at least one Ring 2 domain unlocks) render as **collapsed single-emblem Domain Portals** (icon + short name + 1-line unlock teaser from `unmet_requirements[0]`) without internal locked skill nodes; on Day 1 (0 Ring 2 domains unlocked), Ring 3 renders as a soft outer horizon ring using the tree's configured `ring_horizon_label` (e.g., *"Outer Ring Domains Ahead"*).
  - **HUD & Roots Progress Crest**: In `"frontier"` mode, the domain quick-jump bar displays unlocked domains only (no padlock wall); when `state.ring_breadth["1"]` is present, renders a compact **Roots Progress Crest** pill (`Roots X/5` → accent-glowing `Roots Ready 5/5` when `roots_ready_2` is true).
- Distinct, immediately readable visual states:
  - **Locked**: subtle muted node + dashed prereq edges.
  - **Available / Unlocked (`0.0`)**: crisp outlined node with glow on hover (welcoming Day-1 starter highlight when the learner has no mastered skills yet).
  - **In Progress (`0.5–2.5`)**: partial radial progress ring around node + numeric badge (`1.5`, `2.0`, etc.) + subtle indicator if marked **Working On**.
  - **Proficient / Entrusted (`3.0–3.5`)**: solid accent fill + crisp ring (labeled **`Entrusted`** for `work_activity` skills, **`Proficient`** for `capability`/`habit`; **`With review`** at `2.5` on `work_activity`).
  - **Mastered (`4.0`)**: ornate double-ring / star halo (indicates peer-mentor status on shared skills!).
  - **Bespoke Individual Track (`is_individual`)**: miniature non-colliding SVG lock glyph (`.node-individual-glyph`) on skill nodes, domain medallions, and portals plus `"Private track"` chip in detail/home/print views (clearly distinct from prerequisite-locked padlocks).
  - **Suspended (`locked_suspended`)**: warning amber dashed ring + pause/lock emblem + preserved level badge (hover/click clearly explains *"Paused at Level X.X — re-verify prerequisite"*).
  - **Pending Peer (`1/2`)**: subtle half-filled endorsement pip so learners see they're one peer away!
- Hovering/selecting any node highlights its upstream prerequisites and downstream unlocks so the skill tree stays scannable and discoverable!

### `public/print.js` (Owned by `frontend-app`)
Exported API:
```js
export function printProficiencyScale(skill, domain, learnerName)
```
- Opens a CSP-safe `blob:` HTML printable Marzano 0.0–4.0 proficiency scale worksheet with `2.0`, `3.0` (*Proficient* / *Entrusted*), and `4.0` checklists, tightened derived half-step guide (`0.5`–`3.5`), **"Applied Work Contexts (2.0+)"** panel when `skill.work_context` is non-empty, `"Private individual track"` header badge when `skill.is_individual`, compact **"Recommended Study Resources"** footer box (supporting `runbook`/`sandbox`/`internal` modalities, `experience_level`, and URL-less internal resources), learner name/date header, and physical **Manager / Peer Mentor** sign-off lines (Manager-only when `peer_mentorable === false`).
