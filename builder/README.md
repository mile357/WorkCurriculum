# WorkCurriculum Builder Kit (`WorkCurriculumBuilder`)

A **zero-dependency, AI-agent-ready curriculum authoring workspace** for turning job descriptions, task lists, skill matrices, and team runbooks into validated, importable **WorkCurriculum** skill packs.

> **100% Python 3 Standard Library**: Zero `pip install` steps, zero Node/npm toolchain, and zero imports from the WorkCurriculum server. Everything an AI coding agent (such as **Antigravity**, Claude Code, or Cursor) needs to design, validate, lint, and export a pack lives right here.

---

## Quick Start (AI-Agent-First Workflow)

You don't need to hand-craft pack folders or JSON files — your coding agent creates the full hierarchy, lints every skill against WorkCurriculum's pedagogical & workplace guardrails, and exports a single ready-to-import JSON bundle.

### 1. Create Your Authoring Workspace From This Template

1. Click **Use this template → Create a new repository** on GitHub.
   - Choose **Private** for confidential internal company curricula or individual employee growth tracks (or **Public** for shareable community packs).
2. Clone your new repository and open it in **Antigravity** (or your preferred AI coding agent).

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

### 4. Review & Iterate in Plain English

Ask your agent to refine the generated tree until it matches how your team actually works — for example:

- *"Split skill X into two smaller skills — someone could be 3.0 on the first half and 0.0 on the second."*
- *"Add two more swappable `work_context[]` examples to the deployment `work_activity` skill."*
- *"Lower the Ring 2 unlock prerequisites to `2.0` so new hires can start supervised work earlier."*

After each tweak, the agent re-runs `validate.py --strict` and regenerates `<pack-id>-bundle.json`.

### 5. Import Into WorkCurriculum

1. **Via the WorkCurriculum UI**: Sign in as an **Org Admin** or a **`can_author_curricula`** author (or a **Line Manager** for a report's `individual` track), open **Team → Curriculum & Packs → Encrypted DB Packs & Bundle Import**, and upload `<pack-id>-bundle.json`.
2. Click **Validate & Preview** to inspect the domains, skills, quizzes, and revision number with zero database writes.
3. For a `shared_db` pack, leave **Assign to entire organization on import** checked (or uncheck to assign later to specific teams/users).
4. Click **Import Pack** — your new encrypted track is live immediately.

*(Advanced alternatives: `POST /api/curricula/import` over HTTP, or copy the raw `<pack-id>/` folder into WorkCurriculum's `packs/` / `WC_PACKS_LOCAL_DIR` directory for filesystem-backed shared packs.)*

---

## What's Inside This Kit

```text
WorkCurriculumBuilder/
├── README.md                          # This guide
├── AGENT_PROMPT.md                    # Complete authoring instructions for your AI agent
├── validate.py                        # Standalone CLI validator & Workplace Method I linter
├── export_bundle.py                   # Packages a pack folder into a single JSON import bundle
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
│   └── incident-response-starter/     # Complete working workplace mini-pack (1 domain, 3 skills, quiz v2, SVG)
└── tests/
    └── test_builder_standalone.py     # Standalone unittest suite
```

---

## Core Workplace Curriculum Guardrails

`validate.py --strict` automatically enforces WorkCurriculum's invariants before anything reaches production:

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

---

## CLI Reference (Validation, Export & Tests)

Your agent runs these automatically, or you can invoke them directly in CI / terminal:

```bash
# Validate and lint a pack (add --json for CI, or --internal-hosts wiki.corp.local,*.internal.corp)
python3 validate.py examples/incident-response-starter --strict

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
