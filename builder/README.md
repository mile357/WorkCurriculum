# WorkCurriculum Builder Kit (`WorkCurriculumBuilder`)

**Turn messy job descriptions, on-call runbooks, and team skill matrices into validated, ready-to-import [WorkCurriculum](https://github.com/mile357/WorkCurriculum) skill trees — in minutes, with your AI coding agent doing the heavy lifting.**

`Zero Dependencies (Python 3 Stdlib)` · `AI-Agent-First` · `Strict Pedagogical & Method I Linter` · `Single-File JSON Bundle Export`

---

## Why This Repo Exists (How Builder & WorkCurriculum Fit Together)

**[WorkCurriculum](https://github.com/mile357/WorkCurriculum)** is a self-hosted, encrypted skill-development engine for real teams. It deliberately keeps **zero outbound LLM calls, zero AI API keys, and zero authoring bloat** on the production server.

**`WorkCurriculumBuilder`** is its companion **authoring, linting, and packaging studio**. Instead of forcing managers and subject-matter experts to hand-author dozens of JSON files — or wiring an LLM directly into a private HR/capability database — the two tools divide the job cleanly:

```text
  1. AUTHOR & ITERATE (Here, in WorkCurriculumBuilder)               2. RUN & GROW (In WorkCurriculum, On-Prem)
  ────────────────────────────────────────────────────               ──────────────────────────────────────────
  • Keep internal curricula in a private Git repo                    • Upload the single *-bundle.json in the UI
  • Feed rough JDs, runbooks, or 1-on-1 goals to an AI agent         • Preview domains, skills & quizzes safely
  • Validate against Marzano, EPA, & Gordon L.E.T. guardrails        • Store encrypted inside SQLCipher AES-256
  • Export one clean, immutable *-bundle.json                        • Assign to Org, Team Subtree, or 1 User
```

### What You Can Build With It

- **Org & Team Capability Trees (`shared_db`)**: Convert engineering ladders, SOC/incident-response runbooks, SRE on-call checklists, or cross-functional onboarding guides into multi-ring skill trees complete with `work_activity` entrustment contexts, curated learning links, and Level-2.0-capped Knowledge Checks.
- **Private 1-on-1 Individual Growth Tracks (`individual`)**: Collaborate with a teammate to turn their next-quarter goals into a tailored `ind-u<id>-*` track visible only to them and their reporting chain — encrypted in your WorkCurriculum database with peer-mentoring disabled by default.
- **Shareable Open-Source Community Packs**: Publish reusable industry packs (for example, Kubernetes operations, cloud security, or customer engineering) as clean, schema-validated Git repositories that any WorkCurriculum instance can import.

> **100% Python 3 Standard Library**: Zero `pip install` steps, zero Node/npm toolchain, and zero runtime imports from the WorkCurriculum server. Clone it (or click **Use this template** on GitHub) and everything an AI coding agent — **Antigravity**, Claude Code, Cursor, or a local model — needs to design, validate, lint, and package a curriculum lives right here.

---

## Quick Start (AI-Agent-First Workflow)

You don't need to hand-craft pack folders or memorize JSON schemas — your coding agent creates the full hierarchy, lints every skill against WorkCurriculum's pedagogical & workplace guardrails, and exports a single ready-to-import JSON bundle.

### 1. Create Your Authoring Workspace From This Template

1. Click **Use this template → Create a new repository** on GitHub (or work inside `builder/` in your `WorkCurriculum` checkout).
   - Choose **Private** for confidential internal company curricula or individual employee growth tracks (or **Public** for shareable community packs).
2. Clone your repository and open it in **Antigravity** (or your preferred AI coding agent).

### 2. Gather Your Source Materials

Collect whatever rough inputs you already have and either attach them in chat or drop them into a local folder (for example `inputs/`):

- Job descriptions or role ladders
- Team task lists, on-call responsibilities, or project checklists
- Existing competency matrices or onboarding plans
- Internal runbook titles, sandbox labs, or learning links

> **Confidentiality reminder**: Never paste production secrets or credentials into prompts. For sensitive internal curricula or individual tracks, use an approved local/enterprise model.

### 3. Prompt the Agent to Build, Validate & Export the Pack

Paste a short kickoff prompt pointing the agent at [`AGENT_PROMPT.md`](AGENT_PROMPT.md) and your materials:

> **Shared Team / Org Track (`shared_db`):**
>
> *"Read `AGENT_PROMPT.md` and inspect `schemas/`, `templates/`, and `examples/incident-response-starter/`. Using the attached job description, task list, and skill list, design and generate a complete WorkCurriculum pack under `<pack-id>/` — creating all domains, `capability` / `work_activity` (with swappable `work_context[]`) / `habit` skills, prerequisites, resources, and Level 2.0 Knowledge Checks. Run `python3 validate.py <pack-id> --strict` until it passes with 0 errors, then run `python3 export_bundle.py <pack-id> --scope shared_db --strict -o <pack-id>-bundle.json`."*

> **Individual Tailored Track (`individual` for one team member, e.g. user ID `42`):**
>
> *"Read `AGENT_PROMPT.md` and inspect `schemas/`, `templates/`, and `examples/incident-response-starter/`. Using the attached growth goals and task list, build an individual WorkCurriculum pack for user ID `42` under `ind-u42-<slug>/` (all pack, domain, and skill IDs prefixed with `ind-u42-`, with `"peer_mentorable": false` on every skill). Run `python3 validate.py ind-u42-<slug> --strict` until it passes with 0 errors, then run `python3 export_bundle.py ind-u42-<slug> --scope individual --owner-user-id 42 --strict -o ind-u42-<slug>-bundle.json`."*

### 4. Run the 4-Lens Review Panel & 5-Persona Fresh Eyes Simulation

After `validate.py --strict` passes with **0 errors**, generate a secret-free review dossier and stress-test the curriculum before importing it:

```bash
python3 persona_sim_brief.py --pack <pack-id>
```

- Score the pack against the **4-Lens Curriculum Design Review Panel** ([`review/04-review-rubric.md`](review/04-review-rubric.md)) across Marzano Rigor, Gordon L.E.T., Adult Learning / EPAs, and BJ Fogg Behavior Design.
- Run the **5-Persona Fresh Eyes Simulation** ([`review/persona-simulation.md`](review/persona-simulation.md)) to catch multidimensional skills, unlock bottlenecks, weak quiz distractors, or Day-1 onboarding friction.

Refine in plain English until every P1 finding is resolved, then re-run `validate.py --strict` and regenerate `<pack-id>-bundle.json`.

*(Run the commands below from inside `builder/` in a `WorkCurriculum` checkout, or from the root of your standalone `WorkCurriculumBuilder` repository.)*

### 5. Import & Assign Inside WorkCurriculum

1. **Upload the bundle**:
   - **Reusable DB packs (recommended)**: Sign in as an **Org Admin** or **`can_author_curricula`** author, open **Team → Curriculum & Sync → Encrypted DB Packs & Bundle Import**, and upload `<pack-id>-bundle.json`.
   - **Private individual tracks (`individual`)**: Any **Line Manager** (even without `can_author_curricula`) can click **Import private track** directly on a direct report's card in **Team → My team** — the owner is bound automatically without looking up a numeric user ID.
2. Click **Validate & Preview** to inspect the domains, skills, quizzes, and revision number with zero database writes.
3. Click **Import Pack** — reusable packs are saved **unassigned by default (`0` active assignments)** so nothing is accidentally exposed org-wide.
4. Click **Manage assignments →** right on the confirmation banner (or **Assignments** on the pack card anytime later) to assign the pack to **specific person(s)**, **manager subtree(s)**, or the **entire organization** using the searchable multi-select picker.

*(Updating an existing pack later? Edit your pack in Git, bump `"version"` in `pack.json`, re-export `<pack-id>-bundle.json`, and re-upload — WorkCurriculum increments the pack revision cleanly while preserving all assignments and endorsement history.)*

*(Advanced alternatives: automate imports via `POST /api/curricula/import` over HTTP, or copy the raw `<pack-id>/` folder into WorkCurriculum's `packs/` / `WC_PACKS_LOCAL_DIR` directory for filesystem-backed shared packs.)*

---

## Try the Built-In Reference Pack First

Before authoring your own tree, inspect and export the included **`examples/incident-response-starter/`** mini-pack (1 domain, 4 skills covering `capability` + `work_activity` + `habit`, a Level-2.0-capped v2 Knowledge Check, and a custom monochrome SVG badge):

```bash
python3 validate.py examples/incident-response-starter --strict
python3 export_bundle.py examples/incident-response-starter \
  --scope shared_db \
  --strict \
  -o incident-response-bundle.json
```

Upload `incident-response-bundle.json` into your WorkCurriculum instance to see the full Builder → WorkCurriculum loop end-to-end in 60 seconds.

---

## What's Inside This Kit

```text
WorkCurriculumBuilder/
├── README.md                          # This guide
├── AGENT_PROMPT.md                    # Complete 4-lens authoring instructions for your AI agent
├── validate.py                        # Standalone CLI validator, DAG checker & Method I linter
├── export_bundle.py                   # Packages a pack folder into a single JSON import bundle
├── persona_sim_brief.py               # Generates a secret-free Markdown dossier for 5-persona review
├── review/                            # Human-centered curriculum quality gates
│   ├── 04-review-rubric.md            # 4-lens Curriculum Design Review Panel scorecard
│   └── persona-simulation.md          # 5-persona Fresh Eyes simulation playbook
├── schemas/                           # JSON Schema (Draft 2020-12) definitions
│   ├── pack.schema.json
│   ├── domain.schema.json
│   ├── skill.schema.json
│   └── quiz.schema.json
├── templates/                         # Reference JSON starters used by the agent
│   ├── pack.json
│   ├── domain.json
│   ├── skill-work-activity.json       # EPA-aligned applied work (with work_context[])
│   ├── skill-capability.json          # Single-session capability demonstration
│   ├── skill-habit.json               # Bounded cadence/habit experiment (never a Day-1 root)
│   └── quiz-v2-partial.json           # Level 2.0-capped Knowledge Check (partial_coverage: true)
├── examples/
│   └── incident-response-starter/     # Complete working workplace mini-pack (1 domain, 4 skills, quiz v2, SVG)
└── tests/
    └── test_builder_standalone.py     # Standalone unittest suite
```

---

## Core Workplace Curriculum Guardrails

`validate.py --strict` automatically enforces WorkCurriculum's philosophy and structural invariants *before* a pack ever reaches your team:

1. **Marzano `2.0 / 3.0 / 4.0` Only**: Author only `2.0` (Foundations), `3.0` (Proficient / Entrusted Target), and `4.0` (Advanced — strictly voluntary, `"Complete at least one"`). The engine derives `0.0–4.0` half-steps uniformly.
2. **EPA `work_activity` Synthesis**:
   - `skill_type` is `"capability"`, `"work_activity"`, or `"habit"` (zero `"habit"` skills on Ring 1 Day-1 roots).
   - Every `"work_activity"` skill defines a non-empty `work_context` list of **swappable** real-world contexts surfaced from `2.0` onward (*"Cleared for supervised work"*), uses `2.5` (*With review*) for in-flight calibration, and obeys the **≤ 1–2 week Bounded-Vehicle Rule** for `3.0` (*Entrusted*).
   - Default unlock gates use **`min_level: 2.0`** (whole numbers only).
   - Individual-track packs use owner-namespaced **`ind-u<owner_user_id>-*`** pack IDs, `ind-*` domain/skill IDs, and `"peer_mentorable": false`.
3. **Developmental Firewall & Zero Gamification**:
   - Zero XP, Character Levels, RPG ranks, leaderboards, HR/PIP ratings, quotas, story points, hardcoded Jira/ticket IDs (`JIRA-123`), due dates, or overdue flags anywhere in pack text.
4. **Gordon L.E.T. Method I Linter**:
   - Flags compliance/nagging/affect-policing phrases (`without prompting`, `without reminders`, `without pushback`, `cheerfully accepts`, `never questions`) and neurotypical conformity traps (`eye contact`, `sits still`). Self-chosen checklists and runbooks count as full `3.0` independence.
5. **Safe Resources & Level-2.0-Capped Knowledge Checks**:
   - Resource types: `"book"`, `"video"`, `"guide"`, `"interactive"`, `"runbook"`, `"sandbox"`, `"internal"`, tagged with `experience_level` (`"foundational"`, `"practitioner"`, `"senior"`, `"all-levels"`).
   - `url` is optional on `book`, `runbook`, `sandbox`, and `internal`; required `https://` on `video`, `guide`, and `interactive`. Any non-empty URL must be `https://` without embedded credentials or control characters.
   - `quiz.json` v2 is hard-capped at `max_level <= 2.0`, supports optional `"partial_coverage": true`, and requires 3–4 items per covered skill with 100% `2.0` criterion coverage, 1 `"is_unsure": true` option, and 1-sentence explanations.
   - Custom SVGs under `icons/*.svg` are checked against WorkCurriculum's safe vector subset (no `<script>`, `<style>`, `<use>`, `on*`, or external `href`).

---

## CLI Reference (Validation, Export & Tests)

Your agent runs these automatically, or you can wire them into CI / GitHub Actions to gate pull requests on your internal curriculum repository:

```bash
# Validate and lint a pack (add --json for CI, or --internal-hosts wiki.corp.local,*.internal.corp)
python3 validate.py examples/incident-response-starter --strict

# Generate the secret-free review dossier for the 4-lens review panel & 5-persona simulation
python3 persona_sim_brief.py --pack examples/incident-response-starter

# Export a shared org/team bundle
python3 export_bundle.py examples/incident-response-starter \
  --scope shared_db \
  --strict \
  -o incident-response-bundle.json

# Export a private individual track bundle for user ID 42
python3 export_bundle.py ind-u42-growth-plan \
  --scope individual \
  --owner-user-id 42 \
  --strict \
  -o ind-u42-growth-plan-bundle.json

# Run the standalone builder unit tests
python3 -m unittest discover -s tests -v
```

---

## Want to Learn More About the Philosophy?

If you're designing curricula for a team for the first time, the main **[WorkCurriculum](https://github.com/mile357/WorkCurriculum)** repository includes:
- **`docs/PHILOSOPHY.md`** — Plain-English guide to the Marzano `0.0–4.0` scale, the Developmental Firewall, Peer Mentoring, and a 30-day team rollout playbook.
- **`resources/01`–`04`** — In-depth domain design, proficiency-scale authoring, quiz/resource vetting, and the 4-lens review rubric.
- **`docs/DEPLOYMENT.md`** — Production deployment guide for running WorkCurriculum with SQLCipher encryption, encrypted backups, and OIDC SSO.
