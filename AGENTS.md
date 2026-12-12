# AGENTS.md — WorkCurriculum

> **Global Operating System**: This project follows **[SoftwarePrinter](https://github.com/mile357/SoftwarePrinter)** (read `PRINTER.md` first, then load `core/collaboration.md`, `core/blind-spots.md`, and task-relevant playbooks/skills on demand).
>
> This file contains **only WorkCurriculum-specific rules, paths, and verification gates** that extend or specialize SoftwarePrinter.

---

## 1. Project Overview & Target Hardware

- **Purpose**: A self-hosted, on-prem workplace skill-development engine built on Marzano `0.0–4.0` proficiency scales, EPA-aligned applied work (`work_activity`), peer mentoring, and drop-in/DB-stored curriculum packs. It is a **developmental capability engine** — explicitly **not** a Jira task tracker, HR performance-review/PIP dossier, compliance scoreboard, or cloud SaaS.
- **Target Form Factor(s)**: Personal desktop/laptop browsers (employees picking their next skill, or a manager sitting beside a report reviewing progress together) and printed offline 1-on-1 / desk-side skill sheets.
- **Primary Audience**: Engineering, cybersecurity, operations, and cross-functional workplace teams — Team Members, Managers, Peer Mentors (`4.0`), and Org Admins — all sitting on the same skill tree as full participants.

---

## 2. Project-Specific Sources of Truth

- **Architecture, DB & API Contracts**: [`docs/CONTRACTS.md`](docs/CONTRACTS.md)
- **Institutional Memory**: [`docs/solutions/README.md`](docs/solutions/README.md) *(scan before non-trivial changes; add a note after non-obvious fixes)*
- **Curriculum Design & Review Guide**: [`resources/README.md`](resources/README.md) *(Marzano, Gordon L.E.T., Adult Learning / EPAs, and BJ Fogg authoring guides + review rubric in [`resources/04-review-rubric.md`](resources/04-review-rubric.md))*
- **Drop-In Pack Schema**: [`packs/README.md`](packs/README.md) *(pack manifests, `unlock_rules`, `quiz.json` v2, and custom SVG badges)*
- **Visual System Contract**: [`public/themes/README.md`](public/themes/README.md)
- **Key Entry Points**:
  - Backend: `server.py`, `lc_engine/` (`db.py`, `migrations.py`, `logging_setup.py`, `auth.py`, `packs.py`, `graph.py`, `ledger/` package, `sync.py`)
  - Frontend: `public/index.html`, `public/app.js`, `public/tree.js`, `public/print.js`, `public/js/` (including modular Team/Admin views under `public/js/guide/`)
  - Drop-In Packs: `packs/` (or `packs-core/` + `packs-local/` in containerized deployments)

---

## 3. Project-Specific Verification Gate

Before finishing any change, run the relevant checks:

```bash
# Full automated test suite (includes UI Day-1 journey & companion parity suite)
python3 -m unittest discover -s tests -v
```

- **On-Demand Persona Simulation Gate (Milestone / New Curriculum Packs)**: Run `python3 scripts/persona_sim_brief.py --pack <pack-dir>` and follow [`docs/playbooks/persona-simulation.md`](docs/playbooks/persona-simulation.md) with 5 fresh parallel personas before rolling out major UX changes or new curricula.

**Whenever files under `packs/` are created or edited**, run the full curriculum test gate:

```bash
# 1. Schema v2, DAG acyclicity, Day-1 root & resource contract validation
python3 scripts/validate_packs.py --strict-v2

# 2. Automated editorial & quality gates
python3 -m unittest tests/test_curriculum_quality.py -v

# 3. Live external https:// resource link health check (whenever external resources change)
python3 scripts/check_resource_links.py --domain <domain-id> --fail-on-broken
```

- **Asset Cache-Busting Files** *(keep `?v=N` / `ASSET_VERSION` in sync across all of these on every CSS/JS edit)*:
  - `public/index.html`, `public/theme-boot.js`, `public/theme-engine.js`, `public/app.js`, `public/tree.js`, `public/print.js`, and all relative ES module imports under `public/js/` (including `public/js/guide/`).

---

## 4. Project-Specific Overrides & Domain Invariants

- **Visual System Strategy**: **One Cohesive Visual System** (*Field Atlas* Light + *Star Chart* Dark + 7 contrast-checked personal accent hues that never collide with invariant semantic state colors).
- **Minimal-Dependency Boundary**: Python 3 stdlib + vanilla ES modules/CSS/SVG everywhere, with **`sqlcipher3` as the sole required third-party runtime dependency** (introduced in M3 for whole-DB AES-256 encryption at rest). No web frameworks, no ORMs, no SAML/`xmlsec`, no outbound LLM calls from the server.
- **Primary Review Panels**: **Architecture Panel**, **Content & Curriculum Review Panel** *(Marzano · Gordon L.E.T. · Adult Learning/EPAs · Fogg)*, and **Design Review Panel**.
- **WorkCurriculum Domain Invariants**:
  - **Append-Only Ledger & No Scalar XP/Levels**: `endorsements` is append-only (soft-revoked via `revoked_by_batch_id`). **No XP, Character Levels, RPG Ranks, or comparative aggregate counts on Team cards** — non-fungible Skill Badges (`3.0` solid / `4.0` gold), Domain Completion Badges (`3.0+` solid only), and `4.0` Peer Mentor eligibility are always computed live from `evaluate_learner_graph()`'s `effective_level`.
  - **Developmental Firewall**: Zero free-text notes, attachments, due dates, overdue flags, or HR/PIP fields on endorsements, sign-off requests, or skills. Work tickets/deadlines live 100% outside WorkCurriculum.
  - **Objective Checks Capped at `2.0`**: Knowledge Checks (`quiz.json` v2) fast-forward foundational knowledge up to `2.0` (`1.0` cap on `critical_safety` misses); `3.0` and `4.0` always require real-world demonstration or applied work entrustment.
  - **Managers Are Full Participants**: Everyone (Managers, Org Admins, Team Members) sits on the same skill tree with uniform Team cards (no segregated "admin portal").
  - **Arbitrary N-Ring Support**: `lc_engine/graph.py` and `public/tree.js` support arbitrary N-ring shared and bespoke packs.
