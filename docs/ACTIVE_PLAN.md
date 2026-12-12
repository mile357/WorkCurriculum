# Active Plan — WorkCurriculum Workplace Transformation (M1–M4)

> **Ephemeral Working File (`docs/ACTIVE_PLAN.md`)**: Tracks the multi-milestone transformation of `WorkCurriculum` (forked from `LifeCurriculum`) into a rock-solid on-prem workplace professional development engine.
>
> **Closeout Rule (Distill & Delete)**: When M4 ships, promote lasting invariants into `docs/CONTRACTS.md`, record non-obvious gotchas in `docs/solutions/`, and **delete this file**.

---

## 1. Goal & Scope
- **Outcome**: Transform the LifeCurriculum baseline into an on-prem workplace skill-development platform with Entra ID OIDC + local password/TOTP auth, SQLCipher encryption at rest + separate-key backups, arbitrary-depth downward reporting visibility + `visibility_grants`, soft-archive + post-archival purge, EPA-aligned `work_activity` proficiency scales (Option 0 + Option 2 synthesis), encrypted DB-stored individual tracks, de-gamified adult workplace UX, and a standalone `builder/` kit (published to `WorkCurriculumBuilder` at M4).
- **Out of Scope**: Cloud SaaS hosting, HR performance-review / PIP scoring, free-text notes or attachments on endorsements, due dates / ticket tracking inside WorkCurriculum, SAML/`xmlsec`, full web frameworks (Django/FastAPI/React), or outbound LLM calls from the server.

---

## 2. Key Decisions (Mini-ADRs)

- **2026-12-11 — Task-Centric Proficiency Scales (Option 0 + Option 2 Synthesis)**: Extend `skill_type` to `{"capability", "work_activity", "habit"}` (EPA-aligned, ten Cate 2013/2015). Track tickets/deadlines 100% externally in normal work tools (Jira/Linear). Surface swappable `work_context[]` from `2.0` (Foundations Ready) onward as *"Cleared for supervised work"*; use `2.5` (*With review*) for mid-flight progress; enforce a **≤ 1–2 week Bounded-Vehicle Rule** for `3.0` (*Entrusted*, universal target) and **`2.0` default unlock gates**; keep `4.0` (*Advanced*) strictly voluntary. *(Rejected: raw Jira-ticket Tier 3, tasks-only-at-4.0, binary task gate nodes.)*
- **2026-12-11 — De-Gamification & Developmental Firewall**: Delete XP, Character Levels (`1..42+`), RPG Rank Titles (`Initiate..Polymath`), XP sparklines, login badge sash, and Settings *Celebrate* replay from **both API and UI**. Retain non-fungible `2.0` outlines, `3.0` solid & `4.0` gold Skill Badges, `3.0+` solid Domain Completion Badges, Peer Mentor responsibility unlocks, and calm ≤ 2 s map blooms. Show plain per-tree progress counts on **self-Home only** (never on Manager Team cards; omit `last_activity` from Team cards). Keep zero notes/attachments/due-dates everywhere.
- **2026-12-11 — Derived Workplace Terminology**: Retire `Guide / Learner`. Use **`Manager`** (org chart), **`Org Admin`** (system admin chip), **`Peer Mentor`** (earned at `4.0`), and **`Team Member`** (only where a noun is unavoidable; omit role labels on self-views). Compact tier state words: **`Foundations (2.0)` · `Proficient (3.0)` (`Entrusted` for `work_activity`) · `Advanced (4.0)`**, with pack-authored `scale[*].label` authoritative in long form. Nav: **`Home · Skill Tree · Team`**.
- **2026-12-11 — Dependencies (`sqlcipher3` Only)**: Adopt `sqlcipher3` as the sole required third-party runtime dependency. Keep Python 3 stdlib for Entra OIDC (Authorization Code + PKCE, OIDC Core §3.1.3.7 TLS validation on token endpoint), RFC 6238 TOTP, PBKDF2-SHA256 (600k), migrations, and routing. *(Rejected: `cryptography`, MSAL, Authlib, PyJWT, `pyotp`, SAML/`xmlsec`, SQLAlchemy, web frameworks.)*
- **2026-12-11 — Org Hierarchy & Endorsement Authority**: Single direct manager (`users.manager_id` adjacency list, cycle-checked, recursive-CTE `UNION` downward visibility) + expiring, audited `visibility_grants` for dotted lines/HRBPs. Two capability flags: `is_super_admin` and `can_author_curricula` (zero people visibility). **No self-sign-off for anyone (including Super Admins)**. Line managers (any ancestor) hold `0.5–4.0` unilaterally without needing `≥ 3.0` themselves; Peer Mentors (`4.0` on shared packs) endorse `0.5–3.0` (2-peer quorum) strictly via member-initiated, text-free `signoff_requests` + `mentor_listing_opt_in` (single-skill read scope while open).
- **2026-12-11 — Side-by-Side & Async Sign-Off**: Remove 4-digit PINs completely (M2). Single button adapts to who is at the keyboard: viewer = approver → 1-click `Approve 3.0`; viewer ≠ approver → `Ask {Name} to review 3.0` (text-free `signoff_request` approved in 1 click from approver's own session). Reuses existing dotted amber `"Proposed"` arc. No OIDC popup; no 6-digit approval code in v1.
- **2026-12-11 — Departed Employee Retention**: Default **soft-archiving** (`archived_at`, revoking sessions/credentials). Super Admin may **permanently purge** an already-archived user (`archived_at IS NOT NULL`) upon request: deletes all of that user's own records & owned `individual` packs while **anonymizing `approver_id` (`NULL` → `"Former member"`) on coworkers' endorsements** so nobody loses earned mastery or breaks 2-peer quorum.
- **2026-12-11 — Encryption at Rest & Per-Person Tracks**: SQLCipher AES-256 (`WC_REQUIRE_ENCRYPTION=1`, `temp_store=MEMORY`, raw 256-bit key via `/run/secrets/wc_db_key`, never in env vars or data volume). Scheduled daily backups re-encrypted under a **separate backup key** via `sqlcipher_export` (zero `/tmp` plaintext staging). Individual & confidential org packs live in encrypted DB tables (`db_packs`, `db_pack_entities`, `curriculum_assignments`), cloning tailored skills into immutable `ind-*` IDs (`peer_mentorable: false`) rather than per-user overrides.
- **2026-12-11 — `WorkCurriculumBuilder` Companion Repo (Option A)**: Build standalone zero-dependency authoring kit in `WorkCurriculum/builder/` during M4 (Phase 4) and publish/sync to a standalone `mile357/WorkCurriculumBuilder` GitHub Template Repo so managers/LLMs have a tiny authoring workspace with zero schema drift.

---

## 3. Execution Checklist (4 Runnable Milestones)

### Milestone 1 — Phase 0: Foundations, Docs & De-Gamification
- [x] Retire advisory review panels and verify 48/48 baseline tests pass
- [x] Update `AGENTS.md`, `docs/CONTRACTS.md`, and create `docs/ACTIVE_PLAN.md`
- [x] **Backend (`backend-builder`)**:
  - [x] `lc_engine/migrations.py` (`PRAGMA user_version` + automatic pre-migration snapshot; migrate boot-time `DELETE` into v1; clean dead XP celebration keys in v2; idempotent legacy DB migration test)
  - [x] Split `lc_engine/ledger.py` into `lc_engine/ledger/{__init__,standings,badges,celebrations,endorsements,placements,rollbacks,state}.py`
  - [x] Declarative route table in `server.py` + bounded request thread semaphore + `lc_engine/logging_setup.py` (structured JSON access logs, no query strings/PII)
  - [x] Remove XP, Character Levels, RPG Rank Titles, and XP sparklines from API; add per-tree `progress_summary` in `GET /api/state` and remove XP/level/rank from `GET /api/admin/users`
  - [x] Support `packs-core` / `packs-local` split (`WC_PACKS_CORE_DIR` / `WC_PACKS_LOCAL_DIR` with seamless fallback to `packs/`) and `WC_DB_PATH` (fallback `LC_DB_PATH`) + `workcurriculum-backup-` filename
  - [x] Update/expand unit & integration tests (all existing flows green without XP/levels)
- [x] **Frontend (`frontend-builder`)**:
  - [x] Delete RPG hero, XP bar, Character Levels, Rank Ladder, XP sparkline, XP chips, `"Lv. N · Rank"` on Team cards, and Settings *Celebrate* replay + dead CSS
  - [x] Add quiet per-tree Progress band on self-Home (`state.progress_summary.by_tree`) + calm ≤ 2 s node stamp/bloom + shine toast
  - [x] Workplace terminology & adult-voice copy sweep (`WorkCurriculum` brand, `Manager / Org Admin / Peer Mentor / Team`, `Foundations / Proficient / Advanced`, pack-authored `scale[*].label` authoritative, unified `Focus / Focused`, `Knowledge check`, `Critical risk`, hide `age_band`, Manager Pledge in tour, `Viewing {Name} · ← Team`, allow viewing a report's Home, hide Ring-1 breadth crest when no `ring_breadth` rules exist, clean primary+icon action rows)
  - [x] Bump `?v=41` → `?v=42` (`ASSET_VERSION = "42"`) across all cache-busted files
- [x] Integrate backend + frontend changes, run fresh `security-verifier` audit (resolved all 4 P2s), verify full 70/70 test suite + strict-v2 pack validation

### Milestone 2 — Phases 1 + 2: `authz.py`, Org Hierarchy, Identity & New Flows
- [x] `users` 12-step rebuild (`display_name`, `manager_id`, `is_super_admin`, `can_author_curricula`, `mentor_listing_opt_in`), `visibility_grants`, post-archival purge (with approver anonymization)
- [x] Central deny-by-default `lc_engine/authz.py` + TDD **Viewer × Subject × Endpoint matrix test** (`tests/test_authz_matrix.py`)
- [x] Close pre-auth roster leak, org-wide L4 leak, open bootstrap, and self-endorsement
- [x] Entra ID OIDC (Code + PKCE, `(tid, oid)`) + local password (PBKDF2 600k) + RFC 6238 TOTP + atomic throttle + one-time setup token; delete PIN auth (`scripts/create_admin.py`)
- [x] `signoff_requests` + `approver_authority` migration + `GET /api/team?root=` + `GET /api/people/search` + server-computed UI capabilities
- [x] New Login, Sign-Off, and subtree Team UI views + Account/Security Settings + `?v=43` bump + full adversarial security verification (0 P1, 0 P2)

### Milestone 3 — Phase 3: Encryption at Rest & Ops Hardening
- [x] `sqlcipher3` integration (`WC_REQUIRE_ENCRYPTION=1`, `temp_store=MEMORY`, raw 256-bit key via secret file)
- [x] Scheduled daily encrypted backups with separate backup key (`sqlcipher_export`), `scripts/restore_backup.py`, `scripts/rekey.py`, CI restore test
- [x] Hardened `Dockerfile` (pinned base) & `docker-compose.yml` (`read_only`, `tmpfs:/tmp`, `cap_drop:[ALL]`, `127.0.0.1:8080`, `WC_ALLOW_PACK_SYNC=0`) + `WC_PUBLIC_ORIGIN`, `TRUST_PROXY`, HSTS/COOP/`frame-ancestors 'none'`

### Milestone 4 — Phases 4 + 5: Scoped Curricula, `work_activity` EPAs, Builder Kit & Scale
- [ ] Per-subject `catalog_for(subject)`, encrypted DB-stored `individual` & `shared_db` packs (optimistic `409`), `POST /api/curricula/import` validate+preview
- [ ] `skill_type: "work_activity"`, `work_context[]` surfaced from `2.0` onward, `peer_mentorable`, `experience_level`, `runbook`/`sandbox`/`internal` allowlist, partial quiz coverage, `endorsements.skill_hash`
- [ ] Task-centric UI encodings + bespoke-track lock glyph + `?v=44` bump
- [ ] Workplace Method I linter (`tests/test_curriculum_quality.py`), updated `resources/` guides, and standalone `builder/` kit → export/publish to `mile357/WorkCurriculumBuilder`
- [ ] 300-user × `CyberCurriculum` latency benchmark (eval cache if p95 > 250 ms)

---

## 4. Open Questions / Blockers
- None. All architecture, curriculum, and design decisions are locked.

---

## 5. Execution Log (Append-Only)

### 2026-12-12 — Milestone 3 (Phase 3) Complete
- **Completed**: Shipped SQLCipher AES-256 encryption at rest (`lc_engine/crypto.py`, `lc_engine/db.py`, `lc_engine/migrations.py` encrypted snapshots, `DB_*_ERRORS` tuples across `lc_engine/`), separate-key encrypted backups + background daily scheduler + retention pruning (`lc_engine/backups.py`, `scripts/backup_db.py`, `scripts/restore_backup.py`, `scripts/rekey.py`, wired into `server.py` `GET /api/admin/backup` and `run_server()`), HTTP/reverse-proxy hardening (`frame-ancestors 'none'`, `form-action 'self'`, `X-Frame-Options: DENY`, COOP, `Permissions-Policy`, conditional HSTS, `TRUST_PROXY` rightmost `X-Forwarded-For`, normalized `WC_PUBLIC_ORIGIN`, `WC_ALLOW_PACK_SYNC=0` route gate, JSON `send_error()`), hardened `Dockerfile` (pinned `python:3.12.8-slim-bookworm`, UID/GID `10001`), `docker-compose.yml` (`read_only`, `tmpfs:/tmp`, `cap_drop:[ALL]`, `127.0.0.1:8080`, Docker `secrets`), `.github/workflows/ci.yml` end-to-end backup/restore/rekey workflow, `docs/DEPLOYMENT.md`, and resolved all 3 P1 + 6 P2 + 3 P3 + 1 follow-up regression findings from fresh `m3-security-verifier` audit.
- **Next Action**: User review/commit of Milestone 3, then begin Milestone 4 (Phases 4 + 5: scoped DB-stored curricula, EPA `work_activity`, `builder/` kit → `WorkCurriculumBuilder`, 300-user latency benchmark).
- **Blockers / Notes**: Working tree intentionally left uncommitted per SoftwarePrinter Git discipline.

### 2026-12-11 — Milestone 2 (Phases 1 + 2) Complete
- **Completed**: Shipped Migration v3 (12-step `users`/`endorsements`/`sessions` rebuild), central deny-by-default `lc_engine/authz.py`, `lc_engine/org.py` (cycle-safe `manager_id`, recursive-CTE subtree, expiring `visibility_grants`, CSV import, post-archival purge with `"Former member"` anonymization), `lc_engine/identity/*` (Entra OIDC Code+PKCE, NIST password + PBKDF2-600k + RFC 6238 TOTP + recovery codes, atomic throttle, idle/absolute sessions, setup token, `scripts/create_admin.py`), text-free `signoff_requests`, lightweight `GET /api/team?root=` & `GET /api/people/search`, PIN-free Login/Sign-Off/subtree Team/Directory/Account-Security UI (`?v=43`), and resolved all 2 P1 + 7 P2 + P3 findings from fresh `m2-security-verifier` pen-test (**PASS — 0 P1/P2**, **74/74 tests passing**).
- **Next Action**: Builder review/commit of Milestone 2, then begin Milestone 3 (Phase 3: `sqlcipher3` encryption at rest, separate-key scheduled daily encrypted backups, restore/rekey CLI, hardened Docker Compose & TLS proxy headers).
- **Blockers / Notes**: Working tree intentionally left uncommitted per SoftwarePrinter Git discipline.

---

## 6. Closeout Distillation Checklist *(Run Before Deleting)*
- [ ] Lasting schemas, APIs, and key "why" decisions promoted to `docs/CONTRACTS.md`.
- [ ] Non-obvious gotchas saved to `docs/solutions/` and `docs/solutions/README.md` updated.
- [ ] All automated tests, security matrix tests, and curriculum gates passing.
- [ ] Delete `docs/ACTIVE_PLAN.md` once M4 is verified and accepted.
