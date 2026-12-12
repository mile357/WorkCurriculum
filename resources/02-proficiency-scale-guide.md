# 02 — Skill Scoping, EPA `work_activity` & Marzano Proficiency-Scale Guide

This guide defines how to scope atomic workplace skills and write **`2.0 / 3.0 / 4.0`** proficiency scales that synthesize **Marzano measurement rigor**, **Entrustable Professional Activities (EPAs — ten Cate 2013/2015)**, **Gordon L.E.T. adult autonomy**, **neurodiversity-affirming access**, and **BJ Fogg behavior design**.

---

## 1. Scoping a Skill Before Writing a Single Criterion

### Rule 1: Unidimensionality (The Single-Score Coherence Test)
Every skill file (`<skill-slug>.json`) measures **one coherent construct**.
- **The Test**: Ask *"Could a teammate genuinely be `3.0` on Part A and `0.0` on Part B?"*
  - If **yes**, the skill is multidimensional and breaks the `0.0–4.0` ruler — **split it**.
- **No "X & Y" Kitchen-Sink Bundles**: Never fuse unrelated workflows with separate learning curves (e.g., *Terraform State Management + Customer Escalation Calls* or *SQL Indexing + Incident Postmortems*).
- **Vertical Alignment**: Every `2.0` bullet must directly scaffold `3.0` (zero orphaned trivia), and `4.0` must deepen cognitive complexity or systemic ownership on that *same* construct.

### Rule 2: Choose the Right `skill_type` (Option 0 + Option 2 EPA Synthesis)
Every skill declares `"skill_type"` in `{"capability", "work_activity", "habit"}` (default `"capability"`):

| `skill_type` | Definition | Verification Vehicle | `work_context[]` | Where It Belongs |
|---|---|---|---|---|
| **`"capability"`** | A concrete technical, analytical, or interpersonal capability demonstrable in **one focused session or artifact** (e.g., severity classification, reading service telemetry, writing a clear RFC, threat modeling a component). | Single live session, walkthrough, or concrete work artifact. | Optional | **Primary Day-1 Ring 1 roots** and conceptual/craft skills across all rings. |
| **`"work_activity"`** *(EPA-Aligned)* | A real-world operational unit of work that a team **entrusts** to a member (e.g., running initial alert triage, executing a production rollout, facilitating a blameless postmortem, triaging a security alert). | **Bounded ≤ 1–2 week real-work vehicle** (1 sprint, 1-week rotation, 1 release, 1 review cycle) using any swappable context from `work_context[]`. | **Required** (non-empty list of 2–4 swappable contexts, surfaced from `2.0` onward) | Ring 1–3 applied operational work (typically unlocked via a `2.0` foundation gate). |
| **`"habit"`** | A recurring cadence or operational rhythm that unfolds over multiple days (e.g., structured shift handoffs, weekly architecture-decision logging, sustainable on-call recovery). | **Bounded 1–2 week experiment** (e.g., 8 of 10 business days or 2 consecutive rotations) anchored to self-chosen cues, with graceful recovery after a miss. | Optional | Deeper branches or Ring 2–3 — **FORBIDDEN on Ring 1 Day-1 roots**. |

**Hard Cross-Contamination Ban**: Never smuggle a multi-month streak or ongoing compliance habit into a `"capability"` or `"work_activity"` skill's `3.0` criteria.

### Rule 3: `work_context[]` & The Developmental Firewall
For every `"work_activity"` skill, author **`"work_context"`** as an array of **2–4 swappable, real-world contexts** where the team member can practice and demonstrate the activity:
```json
"work_context": [
  "Primary or shadow triage responder during a scheduled 1-week daytime alert shift",
  "Staged game-day alert drill in the team chaos/incident sandbox",
  "Active SEV-2 or SEV-3 customer-facing degradation with an existing service runbook"
]
```
- **Surfaced from `2.0` onward**: Once a teammate reaches **`2.0`** (*Cleared for supervised work*), WorkCurriculum surfaces `work_context[]` so they and their Manager can pick whichever live work or sandbox context naturally fits their current sprint.
- **Swappable, Never Hardcoded**: Never embed specific Jira/Linear ticket IDs (`JIRA-123`, `INC-456`), calendar deadlines (`due 2026-05-01`), or overdue rules in `work_context[]` or criteria. Tickets and due dates live 100% in external work trackers!

### Rule 4: The ≤ 1–2 Week Bounded-Vehicle Rule for `3.0` (*Entrusted*)
- **Why**: If `3.0` requires *"runs on-call cleanly for 6 months"* or *"zero errors over a full year"*, a teammate stays stuck at `2.5` for months, feedback loops break, and `3.0` silently mutates into an HR tenure gate.
- **The Rule**: Every `work_activity` skill's `3.0` criteria MUST be cleanly observable within a **≤ 1–2 week bounded work vehicle** — e.g.:
  - One scheduled 1-week alert shift or shadow rotation
  - One production release / migration within a single sprint
  - One post-incident review completed within a 1–2 week cycle
  - One realistic game-day simulation or sandbox fault-injection drill
- **Banned Unbounded Phrases at `3.0`**: Never write *"for 6 months"*, *"over a full year"*, *"for 12 months"*, *"every quarter for a year"*, *"at all times"*, or *"100% of the time"*. (Automatically enforced by `lint_workplace_catalog` and `builder/validate.py --strict`!)

### Rule 5: Atomic Bullet Budget
- Author **2–4 atomic, single-concept bullets** for `2.0` and `3.0`, and **1–3 independent pathways** for `4.0`.
- **No Compound Mega-Bullets**: Keep each bullet focused on one observable dimension so half-step ratings (`1.5`, `2.5`, `3.5`) are transparent during 1-on-1s and Peer Mentor reviews.

---

## 2. Exact Tier Standards (`2.0`, `3.0`, `4.0` + Derived Half-Steps)

Authors write **ONLY** `"2.0"`, `"3.0"`, and `"4.0"`. The engine derives `0.0, 0.5, 1.0, 1.5, 2.5, 3.5` uniformly.

### Level `2.0` — Foundations (*"Cleared for Supervised Work"* on `work_activity`)
- **Cognitive Level (Marzano)**: Retrieval & comprehension — vocabulary, system mental models, operational rules, risk/safety boundaries, and decision recognition in realistic scenarios.
- **Strictly Declarative & Check-Assessable**: Keep `2.0` purely conceptual/declarative/recognition-based so Level-2.0-capped Knowledge Checks (`03-quiz-and-resources-guide.md`) measure the real `2.0` standard cleanly.
- **EPA Role**: Reaching `2.0` unlocks downstream `2.0`-gated skills and signals *"Cleared for supervised work"* — ready to pair on real `work_context[]` scenarios with a Manager or Peer Mentor.
- **Recommended `label`**: `"Foundational Knowledge"` (for `capability`/`habit`) or `"Foundational Knowledge (Cleared for supervised work)"` (for `work_activity`).

### Level `3.0` — Proficient / Entrusted Target (*Universal Target*)
- **Cognitive Level (Marzano + EPA)**: Independent execution in a realistic context with **no major errors or omissions** (self-caught minor slips still earn `3.0`).
- **Universal Target**: `3.0` is the complete, respected bar for full professional entrustment on the team — **never** treat `3.0` as "merely average" or pressure everyone to chase `4.0`.
- **Observable & Bounded**: Verifiable via a single session, concrete artifact, or bounded ≤ 1–2 week vehicle (`work_activity` / `habit`).
- **Risk/Safety Floor**: For high-blast-radius skills (production data changes, security incident containment, IAM privilege changes, physical/electrical safety), state an explicit **zero-safety-violation floor** (any safety violation pauses at `2.5` for safe re-practice).
- **External Scaffolds & Multimodal Expression = Full `3.0` Independence (Neurodiversity & Senior Craft Rule)**:
  - Using self-chosen checklists, team runbooks, saved log queries, templates, timers, or assistive/typed tools at `3.0` is **authentic senior engineering independence**, NOT `0.5–1.0` "with coaching" — *unless* unassisted recall is itself safety-critical.
  - Whenever prose writing is not the target construct, allow structured walkthroughs, diagrams, live screen-shares, or concise notes rather than forcing essay formats.
- **Recommended `label`**: `"Entrusted (Target)"` for `work_activity`, or `"Proficient (Target)"` for `capability`/`habit`.

### Level `4.0` — Advanced (*Strictly Voluntary — Complex Transfer, System Hardening & Peer Mentoring*)
- **Strictly Voluntary**: `4.0` is an opt-in craft/leadership stretch that unlocks **Peer Mentor authority (`0.5–3.0`, 2-peer quorum)** on shared packs. Nobody is ever penalized for staying at `3.0`!
- **Cognitive Level (Marzano)**: Deeper complexity on the **same construct** — at least one of:
  1. **Novel / High-Complexity Transfer**: Executing cleanly under ambiguous, undocumented, or multi-system conditions.
  2. **Systemic Hardening / Optimization**: Eliminating a recurring failure mode, hardening a runbook/tooling guardrail, or improving team observability/workflow reliability.
  3. **Non-Coercive Diagnostic Mentoring (Gordon L.E.T.)**: Coaching a teammate through `2.0 → 3.0` using Active Listening, safe struggle, and criterion-based feedback without taking over the keyboard.
- **Mandatory Clarity & Solo Fairness**:
  - Set `"label": "Advanced (Complete at least one)"` (or explicitly mark as voluntary / complete at least one).
  - **Always include at least one non-mentoring mastery pathway** so individual contributors who prefer deep technical transfer over coaching can earn `4.0` on equal footing.
- **Banned `4.0` Anti-Patterns**:
  - ❌ *"More of `3.0`"* (doing the same routine activity for 6 months or faster ticket throughput).
  - ❌ Unrelated craft bolted on.
  - ❌ Paid external certification as the *only* pathway (may be an optional equivalent, never the sole gate).
  - ❌ Subjective praise/HR ratings (*"earns exceeds expectations rating"*).

### Derived Half-Step Descriptors (Engine & Printable Alignment)

| Score | Operational Meaning (General / EPA `work_activity`) |
|---|---|
| `0.0` | Not started yet, or observing only. |
| `0.5` | **With coaching**, recognizes core vocabulary, concepts, or risk boundaries (`2.0` basics). |
| `1.0` | **With direct pairing or step-by-step coaching**, applies `2.0` foundations and/or executes parts of `3.0`. |
| `1.5` | **Independently** meets *some* (not all) `2.0` foundational criteria. |
| `2.0` | **Independently** meets all `2.0` foundational criteria (**Foundations** — *Cleared for supervised work*). |
| `2.5` | **Independently** meets all `2.0` criteria + partial `3.0` execution **with review/prompting**, or a reversible error requiring another pass before solo entrustment. |
| `3.0` | **Independently** meets all `3.0` target criteria with no major errors or omissions (**Proficient / Entrusted** — self-chosen checklists and runbooks count as full independence). |
| `3.5` | **Independently** meets all `3.0` criteria + partial progress on `4.0` transfer, systemic hardening, or mentoring. |
| `4.0` | **Independently** meets `4.0` advanced criteria (**Advanced** — unlocks Peer Mentor authority up to `3.0` on shared packs where `peer_mentorable: true`). |

---

## 3. Workplace Method I, Developmental Firewall & Neurodiversity Guardrails

All patterns below are mechanically checked by `lint_workplace_catalog()` in `tests/test_curriculum_quality.py` and `builder/validate.py --strict`.

| Anti-Pattern Category | Banned Phrases (Auto-Flagged) | What to Write Instead |
|---|---|---|
| **Method I Compliance & Invisible Nagging (Gordon L.E.T.)** | *"without prompting"*, *"without reminders"*, *"without being told"*, *"without pushback"*, *"without arguing"*, *"without complaining"*, *"without sulking"*, *"cheerfully accepts"*, *"never questions"*, *"always obeys"* | *"uses a self-chosen checklist, calendar trigger, or runbook to..."*, *"surfaces trade-offs and clarifying questions constructively"*, *"renegotiates scope proactively when risks shift"* |
| **Neurotypical Conformity Traps** | *"eye contact"* (unless *"no forced eye contact"*), *"sits still"* | Measure comprehension and outcomes: *"paraphrases decisions and open risks accurately"*, *"documents clear handoff notes"* |
| **HR / PIP / Developmental Firewall Violations** | *"performance review"*, *"PIP"*, *"performance improvement plan"*, *"disciplinary"*, *"written warning"*, *"exceeds expectations rating"*, *"quota"*, *"ticket velocity"*, *"story points"*, *"due date"*, *"overdue"*, *"SLA breach penalty"* | Keep every criterion strictly developmental and craft-focused. Track tickets, SLAs, and deadlines exclusively in external trackers. |
| **Hardcoded Tickets / Deadlines** | `JIRA-123`, `INC-4567`, `due 2026-05-01`, `due by Friday` | Use swappable context descriptions in `work_context[]` (*"Active SEV-2 degradation with an existing runbook"*). |
| **Unbounded `3.0` Vehicles (`work_activity`)** | *"for 6 months"*, *"over a full year"*, *"for 12 months"*, *"every quarter for a year"*, *"at all times"*, *"100% of the time"* | Bound `3.0` to a **≤ 1–2 week vehicle**: *"across one 1-week alert shift"*, *"during one sprint release"*, *"within one 1–2 week review cycle"*. |
| **Scalar Gamification Leakage** | *"XP"*, *"experience points"*, *"character level"*, *"leaderboard"*, *"rank points"* | Refer to real capability tiers (`Foundations`, `Proficient`/`Entrusted`, `Advanced`) and non-fungible badges. |

### Sign-Off & Peer Mentoring Culture (Gordon L.E.T. in Practice)
1. **Member-Initiated Sign-Off (Zero PINs, Zero Free-Text Notes)**:
   - Side-by-side with a Manager: the Manager signs in on their own session and records `Approve 3.0` in 1 click after reviewing the transparent bullets together.
   - Asynchronous / Peer Mentor: the team member initiates a text-free **`signoff_request`** (*"Ask Alex to review 3.0"*). Peer Mentors (`4.0` on shared packs where `peer_mentorable: true`, opted into `mentor_listing_opt_in`) endorse `0.5–3.0` (2 distinct peers for quorum).
   - **No self-sign-off for anyone** (including Org Admins).
2. **Warm, Transparent `2.5` Calibration**:
   - A *"not quite `3.0` yet"* is a constructive **`2.5` (*With review*)** paired with verbal coaching on which specific `3.0` bullet needs another pass — never a punitive judgment or permanent written mark (WorkCurriculum stores zero free-text notes!).
3. **Zero Punitive Rollbacks**:
   - Rollbacks exist strictly for audit integrity (misclicks or collusive peer sign-offs), never as disciplinary demotion.

---

## 4. Concrete Workplace Before / After Rewrites

### Example 1 — Converting a Vague, Unbounded HR Competency into an EPA `work_activity`
- **Before (Multidimensional + Unbounded + Method I + HR Leak)**:
  - *Skill*: `oncall-excellence` (*"Handles on-call duties reliably without reminders or pushback."*).
  - `3.0`: *"Maintains 100% SLA compliance for 6 months at all times, closes JIRA-4012 on time before due date, and earns an exceeds expectations rating in performance review."*
- **After (Clean EPA `work_activity` with `work_context[]` and ≤ 1–2 Week Bounded Vehicle)**:
  - *Skill*: `incident-triage.initial-alert-triage` (`skill_type: "work_activity"`, `unlock_rules`: `severity-classification >= 2.0`).
  - `work_context`: `["Primary or shadow triage responder during a scheduled 1-week daytime alert shift", "Staged game-day alert drill in the team chaos/incident sandbox", "Active SEV-2 or SEV-3 customer-facing degradation with an existing service runbook"]`.
  - `2.0` *(Foundational Knowledge — Cleared for supervised work)*: Explains triage priority order (acknowledge → assess impact → stabilize → preserve evidence); locates service runbooks and dependency dashboards; recognizes stop-conditions requiring a specialist.
  - `3.0` *(Entrusted — Target)*: Leads initial triage across one bounded 1-week alert rotation or game-day simulation using team runbooks and checklists; executes a safe stabilization action with zero unverified destructive commands; posts factual status updates and a clean handoff summary.
  - `4.0` *(Advanced — Complete at least one)*: Stabilizes an undocumented multi-symptom incident and authors a reusable runbook update closing the gap; OR pairs with a shadow responder during a live shift or game-day drill using Active Listening without taking over.

### Example 2 — Replacing Invisible-Nagging Handoffs with a Bounded `habit` Skill
- **Before (Method I Nagging + Unbounded)**:
  - `3.0`: *"Always writes complete shift handoffs without being told and without complaining."*
- **After (Bounded 2-Week Fogg Experiment, Off Day-1 Root Frontier)**:
  - `skill_type: "habit"`, unlocked via `initial-alert-triage >= 2.0`.
  - `2.0`: Identifies essential handoff elements (active alerts, muted monitors, open risks); explains how calendar triggers and templates prevent reliance on memory; describes clean recovery after a rushed transition.
  - `3.0`: Sets up a personal handoff checklist anchored to a recurring calendar/chat trigger; completes structured handoffs across a bounded 2-week experiment (e.g., 8 of 10 business-day transitions or 2 consecutive weekly rotations), adjusting one friction point if a transition runs late.
  - `4.0` *(Complete at least one)*: Improves the team handoff template or reminder automation after gathering teammate feedback; OR pairs with a teammate entering their first rotation to set up their own sustainable handoff cue.
