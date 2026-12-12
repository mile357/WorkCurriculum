# WorkCurriculum

**A self-hosted, encrypted skill-development engine for real teams — built on Marzano mastery scales, applied work entrustment, and peer mentoring.**

`Self-Hosted & On-Prem` · `SQLCipher AES-256` · `OIDC SSO + TOTP` · `Python 3 + Vanilla JS` · `Public Beta`

---

## Why WorkCurriculum Exists

Most workplace learning tools fail for one of two reasons: **LMS platforms track clicks** instead of real capability, and **HR tools turn growth into surveillance** (rankings, quotas, due dates, and performance-review ammunition).

**WorkCurriculum** is a **developmental capability engine** built on a simple premise: when people can see *exactly* what proficiency looks like, build mastery on real work, and get honest coaching without fear of a scorecard, teams level up dramatically faster.

It maps your team's real capabilities onto an interactive radial skill tree — with clear `2.0 / 3.0 / 4.0` criteria, Level-2.0-capped Knowledge Checks, applied work entrustment (`work_activity`), and horizontal `4.0` Peer Mentoring — all running on your own infrastructure with **SQLCipher AES-256 encryption at rest** and **zero cloud lock-in, zero outbound telemetry, and zero outbound LLM calls**.

> **Public Beta:** Core platform security, multi-provider OIDC SSO, encrypted DB packs, the standalone AI-ready curriculum builder, and team workflows are ready for real-world team testing. Expect polish and bug fixes as teams put it through its paces — issues, feedback, and field reports are very welcome.

---

## What Makes It Different

- **Real Capability Over Click-Through Compliance (Marzano `0.0–4.0`)**: Every skill defines clear, observable criteria at `2.0` (*Foundations* — cleared for supervised work), `3.0` (*Proficient / Entrusted* — the universal target), and `4.0` (*Advanced* — strictly voluntary transfer, system hardening, or coaching). Objective Knowledge Checks fast-forward foundational `2.0` knowledge (`1.0` cap on safety misses), while `3.0` and `4.0` *always* require real-world demonstration or applied work.
- **The Developmental Firewall (Zero XP, Zero Surveillance, Zero Jira Creep)**: WorkCurriculum intentionally has **no XP points, no character levels, no leaderboards, no comparative Team-card counters, no free-text HR notes, and no due dates or overdue flags**. Work tickets and deadlines stay in Jira/Linear; WorkCurriculum stays a psychologically safe map of growing capability.
- **Built Around Real Work (EPA `work_activity` Synthesis)**: Beyond single-session skills (`capability`) and bounded cadence experiments (`habit`), WorkCurriculum models **Entrustable Professional Activities (`work_activity`)** with swappable real-world `work_context[]` examples surfaced as soon as a teammate reaches `2.0` — so growth happens on real sprints, incidents, and releases rather than artificial homework.
- **Peer Mentoring Built Into the Rules**: Line managers can endorse skills up their reporting chain (`0.5–4.0`), and **any two opted-in `4.0` peers** can jointly endorse a teammate up to `3.0` on member-initiated, text-free sign-off requests — backed by an append-only ledger and reversible audit rollbacks.
- **Everyone Sits on the Same Tree**: Managers, Org Admins, Peer Mentors, and Team Members all appear on the same skill tree with uniform Team cards. There is no segregated "boss portal" — leaders model continuous learning right alongside their teams.
- **Scoped Org Tracks + Private Individual Growth Tracks**: Import org-wide or team-scoped curricula (`shared_db`) alongside confidential, manager-authored 1-on-1 growth tracks (`individual`, `ind-u<id>-*`) stored directly inside your encrypted SQLCipher database — or drop plain JSON packs onto disk.
- **Modern Field Atlas UI & Printable 1-on-1 Sheets**: Pan, zoom, search, and filter across arbitrary N-ring skill trees in Light (*Field Atlas*) or Dark (*Star Chart*) mode, with 7 personal accent hues, non-fungible Skill & Domain Badges, and clean offline print layouts for desk-side 1-on-1s.
- **Radically Minimal, Auditable Stack**: Python 3 stdlib backend + vanilla ES modules/CSS/SVG frontend (zero web frameworks, zero ORMs, zero npm build step), with **`sqlcipher3`** as the sole required third-party runtime dependency. Benchmarked at **300 users × 150 skills under AES-256** with p95 state loads under 30 ms.

> New to the underlying model? Read the **[Philosophy & Team Adoption Playbook](docs/PHILOSOPHY.md)** for a plain-English walkthrough of the `0.0–4.0` scale, the Developmental Firewall, and a 30-day team rollout plan.

---

## How WorkCurriculum + WorkCurriculumBuilder Fit Together

WorkCurriculum separates **authoring curricula** from **running them in production** so your production server stays air-gapped, auditable, and free of AI API keys:

```text
  Your existing team artifacts                 WorkCurriculumBuilder                        WorkCurriculum (On-Prem)
  ────────────────────────────                 ─────────────────────                        ────────────────────────
  • Job descriptions & role ladders     ──►    AI coding agent + AGENT_PROMPT.md     ──►    Upload single JSON bundle
  • On-call runbooks & checklists              • Designs domains, 2.0/3.0/4.0 scales        • Preview domains/skills safely
  • Onboarding docs & skill matrices           • Lints against Method I & EPA rules         • Store encrypted in SQLCipher
  • 1-on-1 growth goals                        • Exports validated *-bundle.json            • Assign to Org, Subtree, or 1 User
```

1. **[`builder/`](builder/README.md) (`WorkCurriculumBuilder`)** is a standalone, zero-dependency, AI-agent-ready authoring kit (also usable as a standalone GitHub template repo). Hand your existing JDs, task lists, or runbooks to an AI coding agent (Antigravity, Claude Code, Cursor, or a local LLM), iterate in plain English, validate with `validate.py --strict`, and export a single `*-bundle.json`.
2. **WorkCurriculum** imports that bundle straight through the UI (**Team → Curriculum & Packs → Encrypted DB Packs & Bundle Import**) or API (`POST /api/curricula/import`) — assigning it to the whole org, a manager's subtree, or a single teammate as a private individual track.

*Want to explore immediately before building a workplace pack?* WorkCurriculum ships with 3 optional starter packs (`life-ring-1` through `life-ring-3`, 17 domains · 158 skills) plus a working workplace mini-pack in [`builder/examples/incident-response-starter/`](builder/examples/incident-response-starter/) so you can click around a full multi-ring tree on Day 1 and toggle off the starter packs whenever your own team tracks are ready.

---

## Ways Teams Use & Deploy It

| Use Case | How It Works |
| :--- | :--- |
| **Engineering, Security & Ops Skill Trees** | Turn role ladders, incident response runbooks, and domain competencies into shared N-ring trees with `work_activity` entrustment and `4.0` Peer Mentors. |
| **Structured 1-on-1 Growth Plans** | Line managers build private `individual` (`ind-u<id>-*`) tracks tailored to a single teammate's next-quarter goals, review progress side-by-side, or print clean desk-side skill sheets. |
| **Faster, Clearer Onboarding** | New hires take Level-2.0-capped Knowledge Checks to skip redundant basics, immediately see *"Cleared for supervised work"* contexts, and earn early wins in Ring 1. |
| **Cross-Team Mentoring & Guilds** | Opt-in `4.0` specialists appear in peer mentor discovery chips across the org, allowing horizontal two-peer `3.0` sign-offs without bottlenecking line managers. |

**Supported Deployment Modes:**
- **Hardened Docker Compose / Container** *(recommended for production)* — Non-root `appuser` (`10001:10001`), read-only rootfs, SQLCipher AES-256, separate-key daily encrypted backups, loopback binding behind Caddy/Nginx TLS, and `WC_ALLOW_PACK_SYNC=0`.
- **Bare-Metal Linux VM (`systemd`)** — Dedicated Python virtual environment + `sqlcipher3`, `0600` key files outside the data directory, hardened `systemd` unit, and internal TLS reverse proxy.
- **Enterprise Multi-Provider SSO** — Native Authorization Code + PKCE (`S256`) for **Microsoft Entra ID**, **Google Workspace** (with strict hosted-domain `hd` lock), and **Generic OIDC** (Okta, Keycloak, Authentik, Auth0) — run one or multiple providers simultaneously, alongside NIST SP 800-63B-4 local passwords + offline RFC 6238 TOTP MFA.
- **Air-Gapped / High-Security Environments** — Zero external CDN/font requests, offline QR generation for TOTP, read-only bundled packs, outbound sync disabled by default, and allowlisted internal resource hosts (`WC_INTERNAL_RESOURCE_HOSTS`).
- **Local Evaluation (5-Minute Tryout)** — Clone and run directly on your laptop with Python 3 to explore the UI and test packs before setting up encryption and SSO.

---

## Quick Start

### Option A: 2-Minute Local Evaluation (Laptop / Dev)

Requires **Python 3.9+** (standard library is enough for unencrypted local evaluation; add `pip install -r requirements.txt` for SQLCipher encryption):

```bash
git clone https://github.com/mile357/WorkCurriculum.git
cd WorkCurriculum
python3 server.py
```

Open **[http://localhost:8080](http://localhost:8080)**. Check your terminal output for the one-time setup token (or create your first Org Admin via `python3 scripts/create_admin.py --username admin --display-name "Org Admin"`).

> **Note:** Plaintext mode is strictly for local evaluation. Always enable `WC_REQUIRE_ENCRYPTION=1` with SQLCipher AES-256 and TLS for real team data.

### Option B: Hardened Production Container (Docker Compose)

Generate two distinct 256-bit keys **outside** the database volume, set your internal HTTPS origin, and launch:

```bash
git clone https://github.com/mile357/WorkCurriculum.git
cd WorkCurriculum

mkdir -p secrets && chmod 700 secrets
python3 scripts/rekey.py --generate-key --out secrets/wc_db_key
python3 scripts/rekey.py --generate-key --out secrets/wc_backup_key

# On Linux hosts, assign ownership to the container's pinned non-root UID/GID (10001:10001):
sudo chown 10001:10001 secrets/wc_db_key secrets/wc_backup_key
chmod 400 secrets/wc_db_key secrets/wc_backup_key

export WC_PUBLIC_ORIGIN="https://workcurriculum.internal"
docker compose up -d --build

# Create the initial Org Admin (break-glass local Super Admin)
docker compose exec -it workcurriculum \
  python3 scripts/create_admin.py --username orgadmin --display-name "Org Admin" --email "orgadmin@company.internal"
```

Place Caddy or Nginx in front of `127.0.0.1:8080` to terminate TLS, then wire up Entra ID, Google Workspace, or Generic OIDC SSO.

👉 **See [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)** for the complete step-by-step build & operations manual covering **Docker & Bare-Metal (`systemd`)**, **SQLCipher encryption & key rotation**, **separate-key encrypted backups & DR restores**, **Caddy/Nginx TLS**, and **Entra ID / Google Workspace / Generic OIDC SSO**.

---

## How It Was Created

WorkCurriculum grew out of **[LifeCurriculum](https://github.com/mile357/lifeCurriculum)** (an open-source life-skills tree for families and youth groups) and was re-engineered from the ground up for real workplaces — stripping out scalar RPG XP and household PINs, and adding org-hierarchy authorization, multi-provider OIDC SSO, whole-database SQLCipher encryption, Entrustable Professional Activities (`work_activity`), and encrypted DB-stored curriculum packs.

The project was co-architected with AI coding agents using **[SoftwarePrinter](https://github.com/mile357/SoftwarePrinter)** and held to two strict disciplines:
1. **Evidence-Based Learning & Management Science**: Every rubric, interaction, and workflow was stress-tested across four structured review lenses — **Dr. Robert Marzano** (`0.0–4.0` unidimensional proficiency scales), **Dr. Thomas Gordon** (*Leader Effectiveness Training* — mutual respect, Method III problem-solving, zero Method I coercion), **Olle ten Cate & Adult Learning** (Entrustable Professional Activities & neurodiversity-affirming scaffolds), and **Dr. BJ Fogg** (*Tiny Habits* low-friction momentum & honest capability celebration).
2. **Boring, Auditable Software Craft**: Zero web frameworks, zero JS build pipelines, strict CSP (`script-src 'self'`), deny-by-default authorization (`lc_engine/authz.py`), append-only ledgers, and comprehensive automated test gates.

---

## Documentation Map

| Guide | Who It's For |
| :--- | :--- |
| **[`docs/PHILOSOPHY.md`](docs/PHILOSOPHY.md)** | Team leads, managers, and newcomers — the philosophy, scale mechanics, and a 30-day team rollout playbook. |
| **[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)** | Sysadmins & platform engineers — container & bare-metal (`systemd`) builds, SQLCipher encryption, backups/DR, TLS proxies, and OIDC SSO. |
| **[`builder/README.md`](builder/README.md)** | Curriculum authors & managers — AI-agent-first guide to generating, linting, and exporting custom team or individual packs. |
| **[`resources/README.md`](resources/README.md)** | Deep-dive curriculum designers — the 4-lens editorial guides (`01`–`04`) and review rubric. |
| **[`packs/README.md`](packs/README.md)** | Pack maintainers — JSON schemas, `unlock_rules`, custom SVG badges, and filesystem pack layout. |
| **[`docs/CONTRACTS.md`](docs/CONTRACTS.md)** | Contributors & integrators — full database schema, REST API, and architectural invariants. |

---

## Contributing & Verification

Pull requests, bug reports, security reviews, and community workplace curriculum packs are welcome. Before opening a PR, run the test suite (and pack validators if modifying files under `packs/`):

```bash
# Full automated test suite (use your venv Python if sqlcipher3 is installed there)
python3 -m unittest discover -s tests -v

# Standalone builder kit tests
python3 -m unittest discover -s builder/tests -v

# If editing curriculum packs under packs/:
python3 scripts/validate_packs.py --strict-v2
python3 -m unittest tests/test_curriculum_quality.py -v
```
