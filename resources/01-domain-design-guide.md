# 01 — Workplace Domain Design, N-Ring Architecture & Track Scoping Guide

This guide governs how workplace domains are scoped, arranged across **arbitrary concentric rings (`1..20`)**, partitioned between **shared packs** and **individual tracks (`ind-*`)**, and wired together via composable `unlock_rules` (`docs/CONTRACTS.md §4`).

---

## 1. What Makes a Great WorkCurriculum Domain?

A domain is a **recognizable, coherent area of professional capability** — something an engineer, analyst, operator, or manager looks at on the skill tree and thinks, *"Building this will make me noticeably stronger and more autonomous in my craft."*

### Domain Boundary Rules
1. **Coherent Capability Family (Not a Junk Drawer)**:
   - Every skill inside a domain must share a clear craft identity and natural progression (e.g., *Incident Triage & Learning*, *Cloud IAM & Least Privilege*, *Technical Writing & RFCs*).
   - Avoid grab-bag domains that smash unrelated functions together (e.g., mixing onboarding IT setup, SQL tuning, and HR policy acknowledgment under one roof).
2. **Intrinsic, Capability-Expanding Framing (Gordon L.E.T. Standard)**:
   - Frame `name` and `description` around **capability, operational confidence, and autonomy** — never around compliance, oversight, or management convenience.
   - *Good*: *"Classify operational impact accurately, stabilize live alerts using team runbooks, and run blameless post-incident reviews."*
   - *Avoid*: *"Respond to alerts promptly without pushback and complete assigned tickets on time."*
3. **Right-Sized Scope (3–12 Atomic Skills)**:
   - Production domains typically work best with **6–12 unidimensional skills** (or **3–6 skills** for focused starter/team-specific packs and bespoke individual tracks).
   - If a domain balloons past ~12 skills or splits cleanly into two distinct practices (e.g., *Incident Triage* vs. *Resilience Architecture*), split it into two domains rather than cramming skills into multidimensional boulders.
4. **One Canonical Home (Zero Duplicate Constructs)**:
   - Every measurement topic gets **one canonical domain home** (or an explicit progressive handoff with zero overlapping `2.0`/`3.0` criteria — e.g., Ring 1 *Alert Triage* vs. Ring 2 *Multi-Team Incident Command*).
5. **Zero Jira / Ticket-Tracker Leakage (Developmental Firewall)**:
   - Domains organize **durable professional capabilities and entrustable work activities**, never sprint boards, quarterly OKR lists, project backlogs, or compliance checklists.
   - Never name domains after a specific Q3 project, ticket queue, or deadline (`"Q4 Migration Deliverables"` ❌ → `"Zero-Downtime Service Migrations"` ✅).

---

## 2. Arbitrary N-Ring Architecture (`ring: 1..20`)

`lc_engine/graph.py` and `public/tree.js` support **arbitrary N-ring skill trees** (`ring` integer `1..20`), with custom per-tree ring banners configured via `ring_titles` and `ring_horizon_label` in `pack.json`.

A typical 3-ring or 4-ring workplace tree follows this progression — **not as HR job-band walls**, since any team member can fast-track foundations via `2.0` Knowledge Checks and live demonstrations:

| Ring | Typical Workplace Role | Core Design Standard |
|---|---|---|
| **Ring 1 — Foundations & Launchpad** (`unlock_rules: null`) | Open from **Day 1**. Onboarding, core vocabulary, safe operational baselines, and first wins. | High-clarity `capability` Day-1 roots (zero `habit` roots) plus early `work_activity` skills unlocked at `2.0`. |
| **Ring 2 — Entrusted Operations / Core Craft** | Unlocked via crisp `2.0` safety or conceptual prerequisites. | Core day-to-day EPA `work_activity` skills, applied workflows, troubleshooting, and cross-functional delivery. |
| **Ring 3 — Systems, Architecture & Mentoring** | Unlocked via Ring 1/2 anchors. | Multi-system synthesis, operational hardening, cross-team technical leadership, and complex edge-case ownership. |
| **Ring 4+ — Deep Specialization (Optional)** | Custom rings for large technical tracks (e.g., Security Red/Blue, Principal Architecture, Domain Regulation). | Use only when a curriculum genuinely has 4+ concentric progression tiers; name clearly via `pack.json` `ring_titles`. |

### Ring 1 Launchpad Standards (BJ Fogg Simplicity Chain)
Every Ring 1 domain and every **Day-1 Root Skill** (Ring 1 skills with empty `unlock_rules`) should satisfy:
1. **100% Non-Habit Day-1 Roots**: Day-1 roots MUST be `"capability"` (or a tightly scoped, zero-gate `"work_activity"` when safe). `"skill_type": "habit"` is **mechanically rejected** on Ring 1 Day-1 roots.
2. **Fast First-Week Momentum**: A new team member should be able to pick an unlocked Ring 1 root, learn or check `2.0` foundations in **15–30 minutes**, and demonstrate `3.0` in a **single working session or sprint** — unlocking downstream `work_activity` nodes immediately.
3. **Zero Special Access Deadlocks**: Don't lock Day-1 Ring 1 roots behind privileged production write access that a new hire won't hold yet; pair `2.0` conceptual clarity with staging/sandbox resources (`type: "sandbox"`, `type: "runbook"`).
4. **Concrete, Adult-Respectful Tone**: Experienced hires should immediately respect the rigor of Ring 1 while being able to fast-forward `2.0` via a 90-second Knowledge Check and jump straight to live `3.0` demonstration.

---

## 3. Pack Scoping: Filesystem Packs vs. Encrypted DB Packs (`shared_db` & `individual`)

WorkCurriculum supports three clean curriculum scopes so organizations can separate open/core knowledge from confidential internal runbooks and per-person growth tracks:

| Scope | Storage | Who Sees It | `peer_mentorable` | Typical Use Case |
|---|---|---|---|---|
| **Filesystem Shared Pack** (`packs/` or `packs-core/` + `packs-local/`) | Plain JSON files on disk (Git-synced or mounted read-only in container) | All members with that tree enabled | `true` (default) | Open/reusable craft trees, core engineering/security curricula. |
| **`shared_db` Pack** (`POST /api/curricula/import`, `scope: "shared_db"`) | Encrypted inside SQLCipher (`db_packs`, `db_pack_entities`) | Assigned org/team members | `true` (default) | Confidential internal architectures, proprietary systems, internal runbooks. |
| **`individual` Track** (`scope: "individual"`, `owner_user_id`) | Encrypted inside SQLCipher, scoped strictly to one member (`catalog_for(subject)`) | Only the target member + authorized upward managers/Super Admins | **MUST be `false`** on all `ind-*` skills | Tailored onboarding plans, role-transition tracks, or specialized 1-on-1 growth goals. |

### Individual Track Invariants (`ind-*`)
- Tailored per-person skills are cloned/authored with **`ind-`** prefixed IDs (e.g., `ind-incident-triage.payments-failover`) rather than mutating shared skills via per-user overrides.
- Every `ind-*` skill **MUST set `"peer_mentorable": false`** because peer mentoring requires a shared, canonical construct across peers.
- Individual tracks follow the **exact same Developmental Firewall**: zero PIP framing, zero due dates, zero free-text notes, and zero punitive lockouts.

---

## 4. Composable `unlock_rules` & `2.0` Default Unlock Gates

Composable `unlock_rules` (`docs/CONTRACTS.md §4`) keep progression safe without turning the skill tree into a bureaucratic maze.

### Golden Rules for Workplace `unlock_rules`
1. **Default to `min_level: 2.0` Unlock Gates**:
   - **`min_level: 2.0`** means *"Understands the concepts, hazards, and runbook boundaries — cleared for supervised work!"*
   - Using `2.0` as the default gate lets a team member pass foundations on Prerequisite A and immediately start supervised execution (`2.0 → 2.5 → 3.0`) on Applied Activity B without artificial sequential stalls.
2. **Reserve `min_level: 3.0` for Genuine Risk / Operational Safety Only**:
   - Require `3.0` only when proven solo execution is genuinely necessary before touching higher-blast-radius systems (e.g., proving solo staging/low-risk rollouts before high-risk stateful production migrations, or proving initial alert triage before multi-team SEV-1 incident command).
3. **Whole Numbers Only (`2.0` or `3.0` — Zero Fractional Gates)**:
   - Never author `min_level: 2.5` or `1.5` in `unlock_rules`. Whole numbers keep map unlock teasers unmistakable.
4. **Zero Chicken-and-Egg Paradoxes**:
   - Verify that Prerequisite A's `3.0` criteria never require already executing downstream Skill B. (Defaulting to `2.0` gates eliminates most chicken-and-egg loops automatically!)
5. **Avoid Double-Gating & Keep 1–2 Hops into Ring 2**:
   - When a domain unlocks, leave its 1–3 starter skills with `"unlock_rules": null` so the newly opened branch is immediately actionable.
   - Use `"soft": true` on cross-pack `skill_min` / `domain_count` / `ring_breadth` references when an optional companion pack may not be installed.
6. **Optional T-Shaped Breadth (`ring_breadth`)**:
   - Large multi-ring org trees may use `{ "type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 2, "pack_id": "<ring1-pack>" }` to anchor senior synthesis domains without forcing 100% completion of every Ring 1 node.
   - Focused 1-pack or 2-domain team trees do **not** need `ring_breadth` rules at all; WorkCurriculum automatically hides Ring-1 breadth UI chrome when a tree defines no `ring_breadth` rules.
7. **Strict Acyclic DAG**:
   - Every pack must pass cycle detection (`builder/validate.py <pack-dir> --strict` or `scripts/validate_packs.py --strict-v2`).

---

## 5. Domain Pre-Flight Checklist

Before authoring or importing a new workplace domain, verify:
- [ ] Single cohesive craft/capability family (no junk drawer, no project/quarter backlog naming, zero duplicate constructs).
- [ ] Intrinsic capability description (zero compliance, HR/PIP, quota, or XP/gamification wording).
- [ ] Ring placement (`1..20`) matches cognitive/operational progression, with custom `ring_titles` set in `pack.json` if needed.
- [ ] Ring 1 exposes non-habit Day-1 root skill(s) reachable within a first working session.
- [ ] Scope chosen cleanly (`shared_db` vs. filesystem vs. `individual` with `ind-*` + `peer_mentorable: false`).
- [ ] `unlock_rules` use whole numbers (default `2.0`, selective `3.0` for high-risk safety), zero chicken-and-egg loops, and acyclic DAG.
