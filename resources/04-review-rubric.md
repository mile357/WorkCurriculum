# 04 — Multi-Expert Workplace Curriculum Review Rubric (4-Lens Scorecard)

Use this rubric to review every workplace domain, skill, Knowledge Check, and learning resource before merging into `packs/` or importing via `POST /api/curricula/import` / `WorkCurriculumBuilder`.

**Pass Rule**: Every item must clear **all Must-Pass Gates** across all four expert lenses **plus** automated validation:
- For `packs/`: `python3 scripts/validate_packs.py --strict-v2` and `python3 -m unittest tests/test_curriculum_quality.py -v`
- For `builder/` packs: `python3 builder/validate.py <pack-dir> --strict` (which runs schema, DAG, quiz v2, SVG safety, and the **Workplace Method I Linter** automatically).

---

## 1. Domain & Pack-Level Review Checklist

- [ ] **Coherent Craft Identity & Zero Duplicates (Architect + Marzano)**: Domain represents one cohesive professional capability family with zero duplicate measurement topics across domains and zero project/quarter backlog naming.
- [ ] **Developmental Firewall & Adult Framing (Gordon L.E.T.)**: Domain `name` and `description` highlight capability, autonomy, and craft confidence — zero HR/PIP, compliance, quota, deadline, or scalar XP/gamification phrasing.
- [ ] **Ring Placement & Day-1 Launchpad (BJ Fogg)**:
  - [ ] Ring index (`1..20`) matches progression, with clear `ring_titles` in `pack.json` when using custom rings.
  - [ ] Ring 1 Day-1 roots contain **zero `"habit"` skills** and can be practiced to `2.0` in 15–30 minutes and `3.0` within a single working session or sprint without privileged production access deadlocks.
- [ ] **Clean Scope & `peer_mentorable` Invariant**:
  - [ ] Shared packs (`packs/` or `shared_db`) default to `peer_mentorable: true`.
  - [ ] Individual tracks (`scope: "individual"`, `ind-*` skill IDs) explicitly set **`"peer_mentorable": false`** on every `ind-*` skill.
- [ ] **Clean Unlock Graph (`2.0` Default Gates & Acyclic DAG)**:
  - [ ] `unlock_rules` use whole numbers only (default **`min_level: 2.0`**, selective `3.0` only for genuine operational/safety risk; zero fractional gates like `2.5`).
  - [ ] Zero chicken-and-egg loops; domain unlock opens starter skills immediately (`unlock_rules: null`); strictly acyclic DAG.

---

## 2. Skill & Proficiency-Scale Review Checklist (Per Skill)

### Lens A — Marzano Rigor & Measurement Validity
- [ ] **M1. Unidimensional Construct**: Passes the Single-Score Coherence Test (no "X & Y" bundles where a teammate could be `3.0` on Part A and `0.0` on Part B).
- [ ] **M2. Purely Declarative `2.0` Foundations**: Strictly conceptual/declarative/recognition-based (vocabulary, mental models, risk boundaries, scenario decisions); zero live execution smuggled into `2.0`.
- [ ] **M3. Vertical Alignment (`2.0 → 3.0 → 4.0`)**: Every `2.0` bullet directly scaffolds `3.0` (no orphaned trivia), and `4.0` deepens complexity on the *same* construct.
- [ ] **M4. Observable, Bounded `3.0` Target**: Verifiable via live session, concrete work artifact, or bounded window with "no major errors or omissions"; safety/risk-critical skills explicitly state a zero-safety-violation floor.
- [ ] **M5. True Transfer / Hardening / Mentoring at `4.0` (Strictly Voluntary)**: Novel/ambiguous transfer, systemic/runbook hardening, or non-coercive diagnostic mentoring — NEVER "more of `3.0`", raw throughput/velocity, or paid-cert-only gates.
- [ ] **M6. `4.0` Voluntary Clarity & Solo Fairness**: `scale["4.0"].label` explicitly clarifies voluntary / `"Complete at least one"` AND provides at least one non-mentoring mastery pathway for individual contributors.
- [ ] **M7. Atomic Bullets for Half-Steps**: 2–4 crisp single-concept bullets per tier so `1.5`, `2.5` (*With review*), and `3.5` are unmistakable.

### Lens B — Gordon L.E.T. Autonomy & Developmental Firewall
- [ ] **G1. Capability Payoff**: `name` and `summary` state what the team member gains in autonomy and craft — never management surveillance or obedience.
- [ ] **G2. Zero Method I Compliance / Invisible-Nagging Copy**: Zero `without prompting`, `without reminders`, `without being told`, `without pushback`, `without arguing`, `without complaining`, `without sulking`, `cheerfully accepts`, `never questions`, or `always obeys` (verified automatically by `lint_workplace_catalog`).
- [ ] **G3. Strict Developmental Firewall**: Zero `performance review`, `PIP`, `performance improvement plan`, `disciplinary`, `written warning`, `exceeds expectations rating`, `quota`, `ticket velocity`, `story points`, `due date`, `overdue`, `SLA breach penalty`, or hardcoded ticket IDs (`JIRA-123`).
- [ ] **G4. Zero Scalar Gamification**: Zero `XP`, `experience points`, `character level`, `leaderboard`, or `rank points`.
- [ ] **G5. Non-Coercive `4.0` Peer Mentoring**: Any coaching bullet models Active Listening, safe struggle, and descriptive criterion-based feedback — never taking over the keyboard or lecturing.

### Lens C — Adult Learning, EPA `work_activity` & Neurodiversity Science
- [ ] **E1. Accurate `skill_type` (`"capability"` | `"work_activity"` | `"habit"`)**: Clean separation with zero ongoing habit streaks smuggled into `capability` or `work_activity` skills.
- [ ] **E2. Swappable `work_context[]` on Every `work_activity`**: Non-empty array of 2–4 real, swappable workplace contexts surfaced from `2.0` onward (*Cleared for supervised work*), with zero hardcoded ticket IDs or calendar due dates.
- [ ] **E3. ≤ 1–2 Week Bounded-Vehicle Rule (`work_activity` `3.0`)**: `3.0` (*Entrusted*) is verifiable within a bounded ≤ 1–2 week vehicle (1 sprint, 1-week rotation, 1 release, 1 review cycle) — zero multi-month or unbounded phrases (`for 6 months`, `over a full year`, `for 12 months`, `every quarter for a year`, `at all times`, `100% of the time`).
- [ ] **E4. Neurodiversity-Affirming Access & External Scaffolds**: Self-chosen checklists, team runbooks, saved queries, templates, and assistive tools count as full `3.0` independence unless unassisted recall is safety-critical; zero neurotypical conformity traps (`eye contact`, `sits still`).

### Lens D — BJ Fogg Behavior Design (`B = MAP` & Momentum)
- [ ] **F1. Professional Identity & Shine**: Mastering `3.0` completes *"I am entrusted to ___"* with a concrete, pride-worthy real-world output.
- [ ] **F2. Bounded `habit` Cadence (When `skill_type == "habit"`)**: Lives off the Day-1 root frontier, uses concrete calendar/workflow cues, runs over a bounded 1–2 week experiment, and includes graceful recovery after a miss.
- [ ] **F3. Simplicity Chain**: Scoped cleanly without artificial access hurdles, giant multi-month scope, or unnecessary tooling friction.

---

## 3. Knowledge Check Review Checklist (`quiz.json` v2 — Optional Per Domain)

- [ ] **Q1. Strict `2.0` Hard Cap**: `schema_version: 2`, `max_level <= 2.0`, zero paths above `2.0`, zero self-report confidence ratings.
- [ ] **Q2. Explicit Coverage & Full `2.0` Criterion Coverage**: Covers 100% of enabled domain skills OR explicitly sets `"partial_coverage": true` (`>= 1` skill); every covered skill has **3–4 objective items** (4 required when `scale["2.0"].criteria` has 4 bullets) covering every `criterion_index` (`0..k-1`).
- [ ] **Q3. Direct `2.0` Alignment, Fair Distractors & Explanations**: Zero severe option-length bias, zero leaked answers, and a concise 1-sentence `explanation` per question.
- [ ] **Q4. Zero-Shame Neutrality**: Exactly 1 `"is_unsure": true` option (`"I'm not sure yet"`) per question, adult respectful tone, unlimited retries.
- [ ] **Q5. Critical-Risk Flags**: High-consequence safety/security/data-loss rules are tagged `"critical_safety": true` (capping missed skill at `1.0` + Risk/Safety Review).

---

## 4. Workplace Resources Review Checklist (Per Skill)

- [ ] **R1. Zero-Hallucination Verification**: Every external `https://` URL and book ISBN-13 is verified live (zero invented links). Internal docs without public URLs use `type: "runbook"`, `"sandbox"`, or `"internal"` with `url` omitted (or matched against `WC_INTERNAL_RESOURCE_HOSTS`).
- [ ] **R2. Valid Workplace Metadata**: Uses valid `type` (`book`, `video`, `guide`, `interactive`, `runbook`, `sandbox`, `internal`), `experience_level` (`foundational`, `practitioner`, `senior`, `all-levels`; or legacy `age_band` on legacy packs), `covers_levels`, concrete `duration_or_scope`, and crisp 1-sentence `notes`.
- [ ] **R3. Operational Relevance**: Directly teaches `2.0` concepts and/or provides a safe `runbook`/`sandbox` path to rehearse `3.0`.

---

## 5. Compact Review Scorecard Template (For PRs & Bundle Imports)

```markdown
### Workplace Domain Review: `<domain-id>` (Ring X · Scope: `shared_db` / `packs/` / `individual`)
- **Automated Validator (`builder/validate.py --strict` / `validate_packs.py --strict-v2`)**: PASS / FAIL
- **Workplace Method I Linter (`lint_workplace_catalog`)**: PASS (0 issues) / FAIL
- **Domain, Scope & Unlock Graph (`2.0` gates, acyclic DAG)**: PASS / NEEDS REVISION
- **Skills Reviewed**: X / X passed all 4 lenses (Marzano / Gordon L.E.T. / EPA & Neurodiversity / Fogg)
- **Knowledge Check v2 (Cap `2.0`, `partial_coverage`: true/false)**: PASS (X skills × 3–4 items = Y questions) / N/A
- **Verified Resources (`runbook`/`sandbox`/`internal`/`guide`)**: PASS (X/X skills verified) / NEEDS REVISION
- **Key Revisions / Notes**:
  - ...
```
