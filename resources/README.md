# WorkCurriculum — Living Curriculum Design & Review Guide (`resources/`)

This folder is the **living editorial, pedagogical, and technical standard** for designing, auditing, and evolving workplace skill trees in **WorkCurriculum** — a self-hosted, on-prem **developmental capability engine** for engineering, cybersecurity, operations, and cross-functional teams.

> **Developmental Firewall**: WorkCurriculum is explicitly **not** a Jira task tracker, HR performance-review/PIP dossier, compliance scoreboard, or scalar XP/gamification app. Managers, Org Admins, Peer Mentors (`4.0`), and Team Members all sit on the same skill tree as full participants.

Every domain, proficiency scale, Knowledge Check, and learning resource in WorkCurriculum is authored and reviewed through **four complementary expert lenses** synthesized into one cohesive standard:

| Lens | Core Focus | Primary Guardrail |
|---|---|---|
| **Marzano Proficiency Scales** (Dr. Robert Marzano) | Unidimensional constructs, crisp `2.0 / 3.0 / 4.0` cognitive separation, observable/bounded `3.0` mastery, true transfer at `4.0`, and criterion-referenced `2.0`-capped Knowledge Checks. | Every score (`0.0`–`4.0`) measures *one* coherent skill cleanly with zero ambiguity across half-steps. |
| **Adult Autonomy & Psychological Safety** (Dr. Thomas Gordon — L.E.T.) | Intrinsic capability ownership, Method III (No-Lose) agreements, Active Listening, I-Messages, horizontal `4.0` Peer Mentoring, and non-coercive sign-off rituals. | WorkCurriculum is a **capability & autonomy engine**, never a Method I compliance tracker or HR/PIP weapon. |
| **Adult Learning & Entrustable Professional Activities (EPAs)** (ten Cate 2013/2015 · Neurodiversity Science) | Real workplace `work_activity` entrustment, swappable `work_context[]` surfaced from `2.0` onward (*Cleared for supervised work*), `2.5` (*With review*), bounded ≤ 1–2 week `3.0` (*Entrusted*) vehicles, and neurodiversity-affirming scaffolds. | Teams develop real operational judgment on real work—while tickets, sprints, and due dates live 100% in external tools. |
| **Behavior Design & Low-Friction Momentum** (Dr. BJ Fogg — *Tiny Habits*, `B = MAP`) | Low-friction Day-1 roots (Simplicity Chain), genuine capability pride (**Shine**), non-fungible Skill & Domain Badges (zero XP/levels), and clear runbook/sandbox resources. | **Ring 1 is the launchpad**: new teammates earn real, visible momentum in their first week without bureaucratic drag. |

---

## Documents in This Guide

1. **[`01-domain-design-guide.md`](01-domain-design-guide.md)** — Workplace domain boundaries, arbitrary N-ring architecture (`ring: 1..20`), `2.0` default unlock gates, `shared_db` vs. `individual` (`ind-*`) track scoping, and zero Jira/ticket-tracker anti-patterns.
2. **[`02-proficiency-scale-guide.md`](02-proficiency-scale-guide.md)** — Skill scoping and the **EPA Synthesis** (`capability` vs. `work_activity` vs. `habit`), `work_context[]`, the **≤ 1–2 week Bounded-Vehicle Rule** for `3.0` (*Entrusted*), strictly voluntary `4.0` (*Advanced*), Method I adult workplace language, and concrete before/after rewrites.
3. **[`03-quiz-and-resources-guide.md`](03-quiz-and-resources-guide.md)** — Objective **Level-2.0-capped Knowledge Checks (`quiz.json` v2)** with optional `"partial_coverage": true` and `critical_safety` (`1.0` cap), plus the workplace **`resources`** schema (`experience_level`, `runbook`/`sandbox`/`internal` types, optional internal URLs, and `WC_INTERNAL_RESOURCE_HOSTS`).
4. **[`04-review-rubric.md`](04-review-rubric.md)** — Actionable 4-lens Workplace Scorecard and pass/fail checklist paired with automated Method I linting.
5. **Standalone Authoring Kit — [`../builder/README.md`](../builder/README.md)** *(exportable to `mile357/WorkCurriculumBuilder`)* — Zero-dependency JSON schemas, starter templates, `AGENT_PROMPT.md` for LLM-assisted pack authoring, standalone `validate.py --strict`, `export_bundle.py` (for `POST /api/curricula/import` or UI Import), and a complete `incident-response-starter` reference pack.

---

## Automated Curriculum Test Gate (Required After Any Pack Edit)

Curriculum changes are tested with the same rigor as code changes.

### For Shared Packs in `packs/`
```bash
# 1. Schema v2, DAG acyclicity, Day-1 root & resource contract validation
python3 scripts/validate_packs.py --strict-v2

# 2. Automated editorial, Workplace Method I linter & quality gates
python3 -m unittest tests/test_curriculum_quality.py -v

# 3. Live external https:// resource link health check (whenever external URLs change)
python3 scripts/check_resource_links.py --domain <domain-id> --fail-on-broken
```

### For Workplace Packs Authored in `builder/` (or `WorkCurriculumBuilder`)
```bash
# 1. Standalone strict schema, DAG, quiz v2, SVG safety & Method I lint check
python3 builder/validate.py <pack-dir> --strict

# 2. Export validated JSON bundle for POST /api/curricula/import or UI Import
python3 builder/export_bundle.py <pack-dir> --scope shared_db --strict -o bundle.json
```

Finally, run a quick 4-lens human spot-check against [`04-review-rubric.md`](04-review-rubric.md) before merging or importing.

---

## Key Architectural Resolutions (Harmonizing All Four Lenses)

1. **Three-Way `skill_type` & EPA Synthesis (`"capability"` · `"work_activity"` · `"habit"`)**:
   - **`"capability"`**: Single-session observable demonstration (ideal for Ring 1 Day-1 roots).
   - **`"work_activity"`**: EPA-aligned real workplace work with a non-empty `work_context[]` list of **swappable** operational contexts surfaced from `2.0` onward (*Cleared for supervised work*), `2.5` (*With review*) for mid-flight feedback, and a **≤ 1–2 week Bounded-Vehicle Rule** for `3.0` (*Entrusted*, universal target).
   - **`"habit"`**: Bounded cadence experiment (e.g., 1–2 week handoff or review rhythm with graceful recovery). Mechanically forbidden on Ring 1 Day-1 roots.
2. **Non-Fungible Recognition Only (Zero Scalar XP / Character Levels)**:
   - WorkCurriculum has **zero XP, Character Levels, RPG Rank Titles, or comparative Team-card counters**. Mastery is recognized solely through non-fungible Skill Badges (`2.0` outline / `3.0` solid / `4.0` gold), Domain Completion Badges (`3.0+` solid only), and earned `4.0` Peer Mentor authority (`0.5–3.0`, 2-peer quorum, strictly member-initiated).
3. **External Scaffolds & Runbooks = Full `3.0` Independence**:
   - Using self-chosen checklists, team runbooks, saved log queries, templates, or assistive tools at `3.0` is **authentic senior-grade engineering independence**, not `0.5–1.0` "with coaching" (unless unassisted recall is itself safety-critical).
4. **Objective `2.0`-Capped Knowledge Checks (With Optional Partial Coverage)**:
   - Knowledge Checks (`quiz.json` v2) fast-forward foundational `2.0` knowledge via 3–4 scenario items per covered skill, hard-capped at `2.0` (`1.0` cap + Risk/Safety Review on missed `critical_safety` items), with `"I'm not sure yet"` neutrality and optional `"partial_coverage": true` for workplace domains where only selected skills benefit from objective checks. `3.0` and `4.0` always require real-world demonstration or applied work entrustment.
