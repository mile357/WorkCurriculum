# The WorkCurriculum Philosophy & Team Adoption Playbook

If you've ever rolled your eyes at a corporate LMS, a vague career-ladder spreadsheet, or a gamified points dashboard, WorkCurriculum was built for you.

This guide explains **why** WorkCurriculum works the way it does — in plain English — and **how** to roll it out so it genuinely accelerates your teammates' growth instead of becoming another chore.

---

## 1. The Core Problem: Why Skill Tracking Usually Backfires

Most organizations already care about skill development, yet almost every tool they buy ends up ignored or resented. Usually for three predictable reasons:

1. **Vague criteria create anxiety, not growth.** A spreadsheet that says *"Senior: demonstrates strong incident leadership"* tells nobody what to practice on Tuesday morning.
2. **Gamification gets gamed (Goodhart's Law).** The moment you attach XP, points, streaks, or leaderboards to workplace learning, people optimize for the easiest points instead of the hardest capabilities — and quiet specialists resent the scoreboard.
3. **Mixing development with HR evaluation destroys psychological safety.** If an employee suspects their skill tracker is quietly feeding a PIP dossier or stack-ranking report, they stop admitting what they don't know. And when people hide gaps, coaching dies.

WorkCurriculum flips all three failure modes on their head through four evidence-based principles.

---

## 2. The Four Pillars (Without the Jargon)

### Pillar 1: Clear, Observable Criteria — The Marzano `0.0–4.0` Scale
Every skill in WorkCurriculum uses **Dr. Robert Marzano's proficiency scale** (`0.0` to `4.0` in half-step increments), where authors write concrete, observable criteria for only three anchors: **`2.0`**, **`3.0`**, and **`4.0`**. The engine derives every half-step uniformly.

| Score | Meaning | What It Looks Like at Work |
| :---: | :--- | :--- |
| **`0.0`** | **Not started / Observing** | Haven't practiced it yet, or shadowing a teammate. |
| **`0.5–1.5`** | **Learning with coaching** | Pairing through fundamentals (`0.5–1.0`) or independently meeting *some* `2.0` basics (`1.5`). |
| **`2.0`** | **Foundations** *(Cleared for supervised work)* | Understands vocabulary, mental models, and safety/risk boundaries. Can be fast-forwarded via an objective Knowledge Check (`quiz.json`), capped strictly at `2.0` (or `1.0` if a critical safety rule is missed). |
| **`2.5`** | **With review** | Solid `2.0` foundations plus partial `3.0` execution with a reviewer's eye — or a reversible mistake caught in review before solo sign-off. |
| **`3.0`** | **Proficient / Entrusted** *(The Target!)* | **Executes the real skill independently with no major errors or omissions.** Self-chosen checklists, runbooks, saved queries, and templates count as **full `3.0` independence** (just like senior engineers work in real life!). |
| **`3.5`** | **Proficient + emerging transfer** | Solid `3.0` plus partial progress on `4.0` system improvement or mentoring. |
| **`4.0`** | **Advanced** *(Strictly voluntary)* | Adapts to unfamiliar edge cases, hardens the team's runbooks/tooling, **or** coaches another teammate effectively. Unlocks **Peer Mentor** authority up to `3.0`. |

> **The most important cultural rule to teach your team:** **`3.0` is mastery — NOT `4.0`.** A team member who holds `3.0` across their core domains is fully entrusted, autonomous, and crushing it. `4.0` is strictly optional for people who want to deepen a specialty, improve team systems, or mentor peers.

---

### Pillar 2: Real Work, Not Artificial Homework — Entrustable Professional Activities (EPAs)
Adults learn best by doing meaningful work, not by watching 4-hour compliance videos. Drawing on **Olle ten Cate's Entrustable Professional Activities (EPAs)** from medical residency training, WorkCurriculum supports three skill types:

- **`capability`**: A discrete skill verifiable in a single focused session (ideal for Ring 1 Day-1 onboarding roots — e.g., configuring a local test harness or triaging an alert).
- **`work_activity`** *(EPA)*: Real operational work entrusted to a teammate (e.g., *Leading a Staging Release* or *Running an Incident Triage Shift*). Every `work_activity` lists **swappable `work_context[]` examples** that light up as soon as someone reaches `2.0` (*"Cleared for supervised work"*), letting them build toward `3.0` (*Entrusted*) on whatever real sprint/rotation work comes up naturally.
- **`habit`**: A short, bounded cadence experiment (e.g., a 1–2 week async handoff rhythm with graceful reset — never used as a Day-1 gate).

**The ≤ 1–2 Week Bounded-Vehicle Rule:** Every `3.0` criterion must be verifiable inside a bounded **1–2 week window** (a single sprint, on-call rotation, release, or code-review cycle) — never vague multi-month endurance traps like *"does X consistently for 6 months"* or *"100% of the time."*

---

### Pillar 3: Psychological Safety & Horizontal Ownership — The Developmental Firewall & Gordon L.E.T.
Inspired by **Dr. Thomas Gordon's *Leader Effectiveness Training* (L.E.T.)**, WorkCurriculum enforces hard technical boundaries — not just polite guidelines — to keep the workspace safe:

- **The Developmental Firewall**: There are **zero free-text notes, zero file attachments, zero due dates, zero overdue badges, zero XP points, zero character levels, and zero comparative counters** on Team cards. Tickets and deadlines stay in Jira/Linear; HR evaluations stay in HR systems. WorkCurriculum records only one thing: verified capability.
- **Zero Method I Compliance Language**: The Builder linter actively rejects nagging or affect-policing phrases (`without prompting`, `without pushback`, `cheerfully accepts`, `eye contact`). Skills measure real operational competence, not personality conformity.
- **Managers Sit on the Same Tree**: There is no segregated "management console" that puts leaders above the map. Managers, directors, and Org Admins appear on the exact same skill tree with uniform Team cards. When a manager pins a skill they're actively learning (`Active Focus`), it signals to the whole team that growth is normal at every level.
- **No Self-Sign-Off (For Anyone)**: Even Org Admins cannot endorse themselves — credibility stays honest across the entire org.

---

### Pillar 4: Low-Friction Momentum — BJ Fogg Behavior Design (`B = MAP`)
Inspired by **Dr. BJ Fogg's *Tiny Habits***:

- **Easy First Wins**: Ring 1 unlocks approachable `capability` skills on Day 1, and Level-2.0-capped Knowledge Checks let experienced teammates skip redundant basics in two minutes so they aren't bored.
- **Honest Recognition Without Points**: Instead of inflated XP numbers, WorkCurriculum celebrates genuine capability milestones: non-fungible **Skill Badges** (`2.0` outline, `3.0` solid, `4.0` gold), **Domain Completion Badges** (`3.0+` solid only — no grinding every skill to `4.0`), newly unlocked branches, and earning `4.0` Peer Mentor authority.
- **Conditional Lockouts Preserve History**: If an upstream prerequisite is ever rolled back, downstream earned history is *never* deleted — it is simply paused (`locked_suspended`) until the prerequisite is re-verified, then restores automatically.

---

## 3. How Sign-Offs, Peer Mentoring & Privacy Work Together

### Who Can Endorse What?
1. **Line Managers** (any active manager up a teammate's reporting chain): Can endorse `0.5–4.0` unilaterally on any skill — even if the manager doesn't personally hold `3.0` on that specialist skill (for example, an Engineering Manager endorsing a staff security engineer after reviewing real operational evidence). Authority is snapshotted on the endorsement so future re-orgs never invalidate earned mastery.
2. **Two Opted-In `4.0` Peer Mentors**: Any two distinct active teammates who hold active, unlocked `4.0` on a skill can jointly endorse a peer up to `3.0`.
   - **Strictly member-initiated**: A teammate chooses which `4.0` mentors to ask via a text-free Sign-Off Request.
   - **Strictly opt-in**: `4.0` holders appear in mentor discovery chips *only* if they toggle **List me as a Peer Mentor** on.
   - **Narrow visibility**: An open peer request lets the chosen mentor view *only that single skill* while the request is pending — never the requester's whole tree.
   - **Reversible audit trail**: Endorsements live in an append-only ledger. If collusion or an accidental endorsement ever occurs, an Org Admin can preview and roll back a single approver or an approver pair (and undo the rollback if needed).
3. **Org Admins (Super Admins)**: Hold escalation/break-glass authority for org roots (still cannot self-endorse).

### Who Can See Whose Tree?
- **Yourself**: Full access to your own trees, badges, and personal per-tree progress summary.
- **Your Reporting Chain**: Managers see only their downward reporting subtree (direct reports and below), plus any explicit **time-limited Visibility Grants** (for dotted-line tech leads or coaching rotations).
- **Curriculum Authors (`can_author_curricula`)**: Can author and import shared packs with **zero** access to people's skill progress.
- **Individual Tracks (`ind-u<id>-*`)**: Private 1-on-1 growth tracks created for a single teammate are scoped exclusively to that person and their reporting chain — and automatically disable peer mentoring (`peer_mentorable: false`) so personal coaching plans stay confidential.

---

## 4. Practical 30-Day Rollout Playbook for Your Team

Don't try to boil the ocean and map every skill in your company on Day 1. The best rollouts start small, concrete, and useful.

### Week 1: Build One Real Pilot Tree (Don't Over-Engineer)
1. **Pick one concrete domain** with a pilot group of 5–15 teammates (for example: *On-Call & Incident Response*, *Backend Service Ownership*, or *SOC Tier 1 Triage*).
2. **Gather existing messy docs** — your current JD, 3–5 runbooks, and your onboarding checklist.
3. **Run `WorkCurriculumBuilder` with an AI coding agent** (see [`builder/README.md`](../builder/README.md)) to draft 1–3 domains (10–25 skills total), iterate in plain English with 2 senior engineers from the team, run `validate.py --strict`, and export the JSON bundle.
4. **Upload the bundle** into WorkCurriculum, assign it to your pilot team's subtree, and disable any starter packs you don't want on the workspace yet.

### Week 2: Introduce the Philosophy & Take First 2.0 Checks
1. **Run a 20-minute team kickoff** — explicitly state the three ground rules out loud:
   - *"`3.0` is the target, not `4.0`."*
   - *"Checklists and runbooks count as full `3.0` independence."*
   - *"This is never used for stack-ranking or PIPs — there are no due dates, no XP, and no HR notes in this tool."*
2. **Model it first as a manager/lead**: Pin 1–2 skills you genuinely want to learn yourself, and have your own manager or a `4.0` specialist endorse a skill you've demonstrated.
3. **Let teammates take Level-2.0 Knowledge Checks** during the kickoff or asynchronously so experienced people immediately light up their `2.0` foundations and unlock Ring 2 domains.

### Week 3: Fold Into Existing 1-on-1s (Zero New Meetings)
1. **Ask each teammate to pin 1–3 `Active Focus` skills** they want to build over the next month.
2. **Use it for 5 minutes in existing 1-on-1s** — open the tree side-by-side (or print the clean offline skill sheet via the **Print** button) and look at the `work_context[]` examples for their `2.0` skills: *"Which upcoming ticket or rotation next sprint would give you a clean shot at `2.5` or `3.0` on this?"*
3. **Endorse real work as it happens** — when a teammate finishes a supervised deployment or solo on-call shift cleanly, record the `2.5` or `3.0` endorsement right away while the feedback is fresh.

### Week 4: Turn On Horizontal Peer Mentoring & Iterate
1. **Seed 2–3 initial `4.0` Peer Mentors** on your most active skills (via Line Manager endorsement of established specialists who *want* to coach) and invite them to opt into **Peer Mentor discovery**.
2. **Watch horizontal coaching take off**: Teammates start sending text-free sign-off requests to `4.0` peers after pairing sessions — taking the bottleneck off managers and spreading tacit knowledge across the team.
3. **Refine the tree together**: Ask the team what criteria felt blurry, too big, or missing. Edit the pack in Git, re-run `validate.py --strict`, bump the version, and re-import — everyone's existing endorsements stay intact.

---

## 5. Common Pitfalls (And How to Avoid Them)

| Pitfall | Why It Hurts | Better Approach |
| :--- | :--- | :--- |
| **Treating `4.0` as "meets expectations"** | Turns optional mastery & mentoring into burnout and credential inflation. | Keep `3.0` as the universal target; celebrate `3.0` Domain Completion badges proudly. |
| **Copying Jira tasks into skills** | Skills expire in a week and turn the tree into a second task tracker. | Model the *reusable capability* as a `work_activity` with swappable `work_context[]` examples; leave tickets in Jira. |
| **Making every unlock gate `3.0`** | Blocks new hires from touching Ring 2 work until they've mastered everything in Ring 1. | Default unlock gates to `min_level: 2.0` (*Cleared for supervised work*) and reserve `3.0` gates for genuine safety/outage hazards. |
| **Managers staying invisible off the tree** | Signals *"this tool is for judging ICs, not for us."* | Managers sit on the exact same tree, pin real skills, and ask specialists for coaching. |
| **Skipping the Developmental Firewall talk** | People assume any new workplace tracker is tied to compensation/PIPs until told and shown otherwise. | Explain the firewall explicitly on Day 1, and let teammates inspect the open-source codebase and text-free schema themselves. |

---

## Where to Go Next

- **Ready to build your first team pack?** Head to [`builder/README.md`](../builder/README.md).
- **Want to dive deep into rubric & domain design?** Read [`resources/README.md`](../resources/README.md) and guides `01`–`04`.
- **Ready to deploy for your org?** Follow [`docs/DEPLOYMENT.md`](DEPLOYMENT.md).
