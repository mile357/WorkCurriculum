# WorkCurriculum Builder Kit (`WorkCurriculumBuilder`)

A **zero-dependency, standalone curriculum authoring workspace** for designing, linting, validating, and exporting workplace skill packs for **WorkCurriculum**.

> **100% Python 3 Standard Library**: Copy this folder directly into a standalone repository (such as `mile357/WorkCurriculumBuilder`) — zero `pip install` steps, zero Node/npm toolchain, and zero imports from the WorkCurriculum server.

---

## Folder Layout

```text
builder/
├── README.md                          # This guide
├── AGENT_PROMPT.md                    # Copy-paste LLM authoring prompt (Marzano + EPA + Method I + Fogg)
├── validate.py                        # Standalone CLI validator & Workplace Method I linter
├── export_bundle.py                   # Exports a pack folder into a single JSON import bundle
├── schemas/                           # JSON Schema (Draft 2020-12) definitions
│   ├── pack.schema.json
│   ├── domain.schema.json
│   ├── skill.schema.json
│   └── quiz.schema.json
├── templates/                         # Copy-and-edit JSON starters
│   ├── pack.json
│   ├── domain.json
│   ├── skill-work-activity.json       # EPA-aligned applied work (with work_context[])
│   ├── skill-capability.json          # Single-session capability demonstration
│   ├── skill-habit.json               # Bounded cadence/habit experiment (never a Day-1 root)
│   └── quiz-v2-partial.json           # Level 2.0-capped Knowledge Check (with partial_coverage: true)
├── examples/
│   └── incident-response-starter/     # Complete working workplace mini-pack (1 domain, 3 skills, quiz v2, SVG)
└── tests/
    └── test_builder_standalone.py     # Standalone unittest suite
```

---

## Quick Start (5 Minutes)

### 1. Create Your Pack Folder

Start from the starter example or `templates/`:

```bash
cp -r examples/incident-response-starter my-pack
```

A pack folder follows this structure:

```text
my-pack/
├── pack.json
├── icons/                             # Optional: safe 24×24 monochrome *.svg emblems
│   └── <icon-name>.svg
└── domains/
    └── <domain-id>/
        ├── domain.json
        ├── quiz.json                  # Optional: Level 2.0-capped Knowledge Check (v2)
        └── skills/
            └── <skill-slug>.json      # One JSON file per skill (id: "<domain-id>.<skill-slug>")
```

### 2. Author With an LLM (Optional)

Open [`AGENT_PROMPT.md`](AGENT_PROMPT.md), paste it into your coding assistant or local LLM along with your team's real runbooks/capabilities, and have it generate JSON files under `my-pack/`. Never paste confidential production secrets into external LLM tools; keep sensitive internal packs local or use an approved enterprise model.

### 3. Validate & Lint Locally

Run `validate.py` before exporting. Always pass `--strict` for production workplace packs:

```bash
python3 validate.py examples/incident-response-starter --strict
```

Useful flags:
- `--strict`: Enforces whole-number unlock gates (`2.0` / `3.0`), voluntary `4.0` labels, workplace resource fields, quiz option-length fairness, and full Workplace Method I linting.
- `--json`: Emits machine-readable JSON output for CI pipelines.
- `--internal-hosts wiki.corp.local,runbooks.corp.local`: Optional allowlist for `type: "internal"` `https://` URLs (also reads `WC_INTERNAL_RESOURCE_HOSTS`).

### 4. Export a Bundle for WorkCurriculum

Package your validated pack into the exact JSON payload expected by WorkCurriculum's `POST /api/curricula/import` endpoint and UI Import modal:

```bash
# Shared org/team track (stored in WorkCurriculum's encrypted DB)
python3 export_bundle.py examples/incident-response-starter \
  --scope shared_db \
  --strict \
  -o incident-response-bundle.json

# Individual tailored track for a specific team member (ind-* skills must have peer_mentorable: false)
python3 export_bundle.py my-individual-pack \
  --scope individual \
  --owner-user-id 42 \
  --strict \
  -o individual-bundle.json
```

### 5. Import into WorkCurriculum

1. **Via the UI**: Sign in as an **Org Admin** or a user with **`can_author_curricula`**, open **Curriculum & Packs → Import Bundle**, upload `incident-response-bundle.json`, review the validation preview, and confirm.
2. **Via API**: `POST /api/curricula/import` with `Content-Type: application/json` and the exported bundle body.
3. **Or Drop-In on Disk**: Copy the raw `my-pack/` folder into WorkCurriculum's `packs/` (or `WC_PACKS_LOCAL_DIR`) directory for filesystem-backed shared packs.

---

## Core Workplace Curriculum Guardrails

`validate.py --strict` automatically enforces these WorkCurriculum invariants:

1. **Marzano `2.0 / 3.0 / 4.0` Only**: Authors write only `2.0` (Foundations), `3.0` (Proficient / Entrusted Target), and `4.0` (Advanced — strictly voluntary, `"Complete at least one"`). The engine derives `0.0–4.0` half-steps uniformly.
2. **EPA `work_activity` Synthesis**:
   - `skill_type` is one of `"capability"`, `"work_activity"`, or `"habit"` (zero `"habit"` skills on Ring 1 Day-1 roots).
   - Every `"work_activity"` skill defines a non-empty `work_context` list of **swappable** real-world contexts surfaced from `2.0` onward (*"Cleared for supervised work"*), uses `2.5` (*With review*) for in-flight calibration, and obeys the **≤ 1–2 week Bounded-Vehicle Rule** for `3.0` (*Entrusted*).
   - Default unlock gates use **`min_level: 2.0`** (whole numbers only).
   - Individual-track skills (`ind-*`) MUST set `"peer_mentorable": false`.
3. **Developmental Firewall & Zero Gamification**:
   - Zero XP, Character Levels, RPG ranks, leaderboards, HR/PIP ratings, quotas, story points, hardcoded Jira/ticket IDs (`JIRA-123`), due dates, or overdue flags anywhere in pack text.
4. **Gordon L.E.T. Method I Linter**:
   - Flags compliance/nagging/affect-policing phrases (`without prompting`, `without reminders`, `without pushback`, `cheerfully accepts`, `never questions`) and neurotypical conformity traps (`eye contact`, `sits still`). Self-chosen checklists and runbooks count as full `3.0` independence.
5. **Safe Resources & Level-2.0-Capped Knowledge Checks**:
   - Resource types: `"book"`, `"video"`, `"guide"`, `"interactive"`, `"runbook"`, `"sandbox"`, `"internal"`, tagged with `experience_level` (`"foundational"`, `"practitioner"`, `"senior"`, `"all-levels"`).
   - `url` is optional on `book`, `runbook`, `sandbox`, and `internal`; required `https://` on `video`, `guide`, and `interactive`. Any non-empty URL must be `https://`.
   - `quiz.json` v2 is hard-capped at `max_level <= 2.0`, supports optional `"partial_coverage": true`, and requires 3–4 items per covered skill with 100% `2.0` criterion coverage, 1 `"is_unsure": true` option, and 1-sentence explanations.

---

## Running the Builder Test Suite

From inside `builder/`:

```bash
python3 -m unittest discover -s tests -v
```

Or from the parent `WorkCurriculum` repo root:

```bash
python3 -m unittest discover -s builder/tests -v
```

---

## Publishing / Syncing as `mile357/WorkCurriculumBuilder`

Because `builder/` has zero external imports or parent-directory references, you can publish or sync it directly as a standalone GitHub Template Repository (`mile357/WorkCurriculumBuilder`) using `git subtree` or a clean copy:

```bash
# Example: preview a clean subtree split from the WorkCurriculum repo root
git subtree split --prefix=builder -b workcurriculum-builder-export
```

Enable **Template repository** in GitHub repository settings so teams can click **Use this template**, author internal packs in their own private repo, run `python3 validate.py <pack_dir> --strict` in CI, and export JSON bundles directly into their on-prem WorkCurriculum instance.
