# LifeCurriculum — Approved Core Curriculum Architecture & Redesign Blueprint

> [!NOTE]
> **Historical Archive**: This blueprint documents the design of the optional bundled starter packs (`packs/life-ring-1..3`, originally authored for LifeCurriculum). For authoring **workplace** curricula in WorkCurriculum (including EPA `work_activity` skills, non-fungible badges without XP/levels, and `WorkCurriculumBuilder`), follow [`README.md`](README.md) and [`01`](01-domain-design-guide.md)–[`04`](04-review-rubric.md) instead.

> **Status**: **APPROVED & IMPLEMENTED** (All 6 architectural decisions confirmed by Josh; Phase 3 platform/contracts updates and Phase 4 `5 · 7 · 5` core domain splits, re-ringings, whole-number unlock gates, cross-domain deduplication, and v2 quizzes completed).
> **Authoring Standards**: Synthesized across all four lenses documented in [`README.md`](README.md) and [`01`](01-domain-design-guide.md)–[`04`](04-review-rubric.md) (Marzano Proficiency Scales, Gordon Autonomy, Child & Adolescent Developmental Psychology ~8–18, and BJ Fogg Behavior Design `B = MAP`).

---

## 1. Executive Summary of Audit Findings & Locked Target Architecture

Auditing all **14 existing core domains (148 skills)** plus `packs/example-extension` (`backcountry-aquatics`, 3 skills) surfaced **six systemic issues** that limited Day-1 joy, measurement clarity, and developmental accessibility:

1. **Ring 1 Felt Like "School + Chore Charts"**: Of the 11 original Day-1 roots, 8 read like parental nagging or schoolwork (`daily-routines`, `personal-hygiene`, `emotional-regulation`, `cleaning-laundry`, 1,000-word `active-reading`, `clear-writing`, `active-listening`, `mental-math`), while **zero** hands-on knots/tools/first-response Shine skills were open on Day 1.
2. **Multi-Hop Funnels & Chicken-and-Egg Gates into Ring 2**: `cooking-nutrition` had a chicken-and-egg `kitchen-safety >= 3.0` gate + triple-gated `breakfast-eggs-grains`; `outdoors-wilderness` and `home-maintenance-trades` sat behind 2–3 hops; `first-aid-health` locked even basic bandaging and fitness behind shutting off the house main gas/water valve.
3. **Critical Age-8 Protective & Agency Skills Trapped in Ring 3**: `healthy-boundaries`, `cybersecurity-privacy`, and beginner money sense were inaccessible to 8–12-year-olds who need them today.
4. **Hidden Chore-Compliance Taxes & Fractional `2.5` Hoops**: Three Ring 3 domains gated on `domain_count(self-management, ...)`, and dozens of skills used confusing fractional `2.5` unlock thresholds.
5. **Multidimensional "Boulder" Skills & 6 Duplicate Measurement Topics**: Mega-bundles (`basic-knots-tools`, `cleaning-laundry`, `plumbing-electrical-safety`, `cpr-choking`, `driving-travel-logistics`, `emergency-response`) broke Marzano's single-score ruler, and 6 constructs were duplicated across domains.
6. **Legacy Placement Quizzes & Full-Map Day-1 Overwhelm**: Legacy quizzes used single self-report Likert items up to `3.0` without demonstration, while the Day-1 skill tree dumped ~170 nodes and locked domain pills into view at once.

### Locked Target Architecture (At a Glance)
- **17 Pure-Utility Core Domains** in balanced **`5 · 7 · 5`** radial symmetry + **`packs/example-extension`** (`backcountry-aquatics`, Ring 2) + planned **`packs/creative-arts/`** (*Creative Arts & Design* drop-in extension pack).
- **13 Day-1 Ring 1 Root Skills — 100% Type-A Capabilities (`"skill_type": "capability"`)** with **4 "15-Minute First Wins"** spotlights so a motivated learner hits **Character Level 2 (100 XP)** and blooms a Ring 2 portal on their **very first weekend**.
- **Frontier Horizon Progressive Map Disclosure (`public/tree.js`)**: Default `"frontier"` view renders unlocked roots + 1-hop silhouettes + collapsed Ring 2 Domain Portals + unlocked-only HUD pills, with a voluntary `Frontier ↔ Full Map` toggle and identical stable coordinates.
- **T-Shaped Progression (`ring_breadth`, Locked Option 2A)**: Every Ring 2 practical domain unlocks in **1 hop at `2.0`** (zero braking!), while cumulative Ring 1 breadth (`core_only: true`) anchors integration milestones cleanly:
  - **Checkpoint A (`ring_breadth`: Ring 1, `2+` skills at `2.0` per domain)** → gates **Ring 2 Master Capstones**, the **4 adulthood Ring 3 domains**, and **`science-world`'s deeper analytical tier** (`science-world` starters remain open in 1 hop at `2.0`!).
  - **Checkpoint B (`ring_breadth`: Ring 1, `1+` skill at `3.0` per domain)** → gates **deep Ring 3 Capstones**.

---

## 2. Ring 1 Deep Dive — The Locked Launchpad (5 Domains · 13 Type-A Day-1 Roots)

Ring 1 is rebuilt so an 8-year-old and a 16-year-old both open LifeCurriculum on Day 1 and immediately see **authentic, adult-real, hands-on, protective, and empowering pure-utility skills** across five balanced domains.

| # | Locked Domain ID & Name | Origin | Day-1 Root Skills (100% Type-A Capability) | Deeper Ring 1 Branch (Depth 1, Whole-Number `2.0` Gates) |
|---|---|---|---|---|
| 1 | **`safety-readiness`**<br>*Safety & Readiness* | Refocused `safety-home-basics` *(preventing harm & emergencies — 9 skills)* | • **`kitchen-safety`** ⭐ *(Pre-Flight stove/grease-fire/cross-contamination; **`2.0` unlocks Cooking!**)*<br>• **`emergency-call-readiness`** *(911 script, address, 2 exits, smoke/CO alarms, PASS — age-8 safe; **`2.0` unlocks First Aid!**)*<br>• **`situational-awareness`** *(concrete hazard & exit walkthrough)* | `online-safety-basics` *(age-8 protective!)*, `fire-electrical-hazards`, `bike-street-safety`, `home-security-basics`, `storm-outage-readiness`, `safe-lifting-ladders-ppe` |
| 2 | **`everyday-craft-home`**<br>*Everyday Craft, Tools & Home* | **NEW** *(split cleanly from `safety-home-basics` — pure utility craft, 8 skills)* | • **`essential-knots`** ⭐ *(4 core utility knots with shoelace/cord; **`2.0` unlocks Outdoors!**)*<br>• **`basic-hand-tools`** ⭐ *(screwdriver, hammer, pliers, level; **`2.0` + Measurement unlocks Home Trades!**)*<br>• **`hand-sewing-mending`** *(sew a button or mend a seam in 20 min — canonical home!)* | `laundry-care` *(split from mega-bundle; off Day 1)*, `surface-cleaning-sanitation` *(split from mega-bundle; off Day 1)*, `stain-garment-care`, `packing-gear-care`, `simple-household-fixes` *(bulbs, batteries, loose hinges, plunger)* |
| 3 | **`communication-agency`**<br>*Communication & Boundaries* | Reframed `literacy-communication` + Ring 3 boundaries | • **`active-listening`** *(Gordon-authentic: reflect content & feelings, avoid Roadblocks — zero eye-contact trap!)*<br>• **`personal-boundaries`** *(**Promoted from Ring 3!** Saying a clear/kind "no", respecting others' "no", consent basics)*<br>• **`clear-explaining`** *(teach a 3–5 step how-to via speech, visual sketch, or short text — zero Day-1 dysgraphia wall!)* | `reading-guides-meaning` *(age-8+ concrete nonfiction/stories; audio allowed)*, `i-messages-win-win` *(**NEW!** Gordon I-Messages & Method III basics)*, `clear-writing`, `everyday-correspondence`, `note-taking-summary`, `fact-checking-basics`, `forms-manuals`, `storytelling-presentations` |
| 4 | **`everyday-math-money`**<br>*Everyday Math & Money* | Reframed `numeracy-reasoning` | • **`measurement-estimation`** ⭐ *(tape measure, kitchen scales, body benchmarks; **`2.0` unlocks Home Trades & Science!**)*<br>• **`everyday-money-smart`** *(**NEW!** Counting change, unit prices, saving vs. spending, spotting ad/game traps — bridges to Ring 3 Finance!)* | `mental-math-shortcuts` *(practical estimation, no timed-drill panic)*, `fractions-ratios`, `unit-rates-comparison`, `reading-charts-data`, `geometry-spatial`, `logical-problem-solving` *(abstract compounding/expected-value moved to Ring 3)* |
| 5 | **`self-leadership-habits`**<br>*Self-Leadership & Habits* | Reframed `self-management` *(kept in Ring 1; zero Type-B Day-1 roots!)* | • **`stress-reset-tools`** *(Type-A single-session demo: spot body stress cues + practice 3 chosen down-regulation tools)*<br>• **`mini-mission-planning`** *(Type-A: pick ONE self-chosen task/outing, break into 3–5 steps, run one age-scaled 10–15 min focus sprint with a timer)* | **Type-B Bounded 7-Day Experiments (NEVER gate other domains!):** `personal-routines` *(deduped from sleep)*, `time-calendars`, `focus-single-tasking`, `space-gear-setup`, `goal-milestone-planning`, `owning-commitments-repair`, `weekly-reflection` *(hygiene → Movement/Health; screen habits → Digital Life)* |

> ⭐ **"15-Minute First Wins" Onboarding Spotlights** (prevents Day-1 choice overload for 8–10yos): `essential-knots`, `kitchen-safety`, `basic-hand-tools`, `measurement-estimation`.
> **First-Weekend Level-2 Path**: Learner passes `kitchen-safety` 90-second Fast-Forward Check (`2.0` = `75 XP`, confirmed inline with Guide PIN) → *Cooking & Nutrition* portal **blooms open** → makes scrambled eggs (`3.0` = `150 XP`) that same Saturday morning → **225 XP = Character Level 2 in one morning!**

---

## 3. Domain-by-Domain Verdict (All 14 Original Core Domains + Extension)

| # | Original Domain | Original Ring | Locked Verdict | Locked ID & Ring | Key Splits, Deduplications & `unlock_rules` Fixes |
|---|---|---|---|---|---|
| 1 | `self-management` | Ring 1 | **Keep Ring 1 — Rename, Reframe & Re-Root** | **`self-leadership-habits`** *(Ring 1)* | Purge all 3 Type-B/chore Day-1 roots → replace with 2 Type-A roots (`stress-reset-tools`, `mini-mission-planning`). Convert routines/focus/time into learner-owned **7-day bounded experiments**. Move `personal-hygiene` → `movement-body-health` and `impulse-screen-habits` → `digital-life-tech`. **Remove ALL `domain_count(self-management)` chore taxes from Ring 3!** |
| 2 | `literacy-communication` | Ring 1 | **Keep Ring 1 — Rename, De-Schoolify & Elevate** | **`communication-agency`** *(Ring 1)* | Swap 1,000-word `active-reading` & formal `clear-writing` off Day 1 → Day-1 roots are `active-listening`, `personal-boundaries` (promoted from Ring 3), and `clear-explaining`. Add `i-messages-win-win` (Method III). Clean R1→R2→R3 source-literacy progression. |
| 3 | `numeracy-reasoning` | Ring 1 | **Keep Ring 1 — Rename & Ground** | **`everyday-math-money`** *(Ring 1)* | Keep tactile `measurement-estimation` Day-1 root; add `everyday-money-smart` Day-1 root. Reframe `mental-math` away from timed school drills. Move exponential compounding → `personal-finance` and expected-value/base-rates → `rhetoric-philosophy.decision-uncertainty`. |
| 4 | `safety-home-basics` | Ring 1 | **Split into 2 Pure-Utility Ring 1 Domains** | **`safety-readiness`** *(Ring 1)* + **`everyday-craft-home`** *(NEW Ring 1)* | Eliminates 4 mega-boulders: split `basic-knots-tools` → `essential-knots` + `basic-hand-tools` (both Day-1 roots in `everyday-craft-home`); split `cleaning-laundry` → `laundry-care` + `surface-cleaning-sanitation` (off Day 1); split `emergency-response` → `emergency-call-readiness` (Day-1 root in `safety-readiness`) + move utility shutoffs to Ring 2 Home Trades. Fix `kitchen-safety` `3.0` chicken-and-egg. Add `online-safety-basics`. |
| 5 | `cooking-nutrition` | Ring 2 | **Keep Ring 2 & Slash Friction** | **`cooking-nutrition`** *(Ring 2)* | **Fix chicken-and-egg gate**: unlock via **`safety-readiness.kitchen-safety >= 2.0`** (1 hop!). Open **`breakfast-eggs-grains`** immediately alongside `food-safety` & `knife-skills`. Add **Checkpoint A (`ring_breadth` R1 `2.0 × 2`)** on Ring 2 capstone `camp-group-cooking`. Fix `knife-skills` L2/L4; weight-neutral nutrition; whole-number gates only. |
| 6 | `outdoors-wilderness` | Ring 2 | **Keep Ring 2 & Cut 4-Hop Funnel** | **`outdoors-wilderness`** *(Ring 2)* | Unlock via **`everyday-craft-home.essential-knots >= 2.0` AND `safety-readiness.emergency-call-readiness >= 2.0`** (both Day-1 roots = **1 hop**!). Open `map-compass` alongside `leave-no-trace` & `outdoor-clothing-gear`. Rescope `camp-hitches-lashings` strictly above Ring 1 knots; split `fire-craft` (campfires vs. stoves/woods tools). Add **Checkpoint A** on capstone `backpacking-expedition`. |
| 7 | `first-aid-health` | Ring 2 | **Split into 2 Ring 2 Domains** | **`first-aid-response`** *(Ring 2)* + **`movement-body-health`** *(NEW Ring 2)* | (a) **`first-aid-response`** unlocks at **`safety-readiness.emergency-call-readiness >= 2.0`** (1 hop, no gas-valve wall!); splits `cpr-choking` into `choking-airway-response` + `cpr-aed-basics` (youth/manikin-accessible); adds **Checkpoint A** on capstone `wilderness-first-aid`. (b) **`movement-body-health`** unlocks at **`any_of(stress-reset-tools >= 2.0, emergency-call-readiness >= 2.0)`** — canonical home for joyful movement/physical literacy, `water-pool-safety` *(moved into Core!)*, `personal-hygiene-self-care`, `sleep-recovery` *(single canonical home!)*, `personal-training-plan` (weight-neutral), and **NEW `medical-navigation-otc`**. |
| 8 | `home-maintenance-trades` | Ring 2 | **Keep Ring 2, Smooth & Unbundle** | **`home-maintenance-trades`** *(Ring 2)* | Unlock via **`everyday-craft-home.basic-hand-tools >= 2.0` AND `everyday-math-money.measurement-estimation >= 2.0`** (**1 hop**!; reserve `basic-hand-tools >= 3.0` internally for `hand-power-tools`). Split `plumbing-electrical-safety` → `plumbing-basics` (accessible utility shutoff walkthrough) + `electrical-breaker-safety`. Deduplicate sewing (`hand-sewing-mending` lives in Ring 1). Ungate `vehicle-basics` from plumbing. Add **Checkpoint A** on capstone `troubleshooting-diagnostics`. |
| 9 | `relationships-social` | **Ring 3 → Ring 2** | **Re-Ring UP to Ring 2** | **`relationships-social`** *(Ring 2)* | Remove `emotional-regulation >= 3.0` gate; unlock in **1 hop** via **`any_of(active-listening >= 2.0, personal-boundaries >= 2.0)`**. Move **`mentoring-youth`** here from Ring 3 Civics so newly minted L4 peers learn non-coercive coaching right away! Keep crisis support (`empathy-crisis-support` with *"bridge, not therapist"* 988/911 bounds) and caregiving deeper (with **Checkpoint A** on capstone `caregiving-intergenerational` / `negotiation-compromise`). |
| 10 | `career-tech-logistics` | Ring 3 | **Split Junk Drawer → Ring 2 + Ring 3** | **`digital-life-tech`** *(NEW Ring 2)* + **`career-adult-logistics`** *(Ring 3)* | (a) **`digital-life-tech` (Ring 2)** unlocks in **1 hop** via **`any_of(personal-boundaries >= 2.0, emergency-call-readiness >= 2.0)`** — hosts `online-scam-privacy-defense`, `digital-balance` (moved from `self-management`), `digital-file-hygiene`, `tech-troubleshooting`, `spreadsheets-productivity`, `digital-citizenship-ai-literacy`. (b) **`career-adult-logistics` (Ring 3)** unlocks via **`everyday-correspondence >= 2.0` AND `domain_count(digital-life-tech, >= 2.0, 2)` AND Checkpoint A (`ring_breadth` R1 `2.0 × 2`)** — workplace comms, resumes/interviews, project planning, split `driving-dmv-readiness` & `trip-travel-planning`, adult paperwork/moving, and capstone `lifelong-learning` (**Checkpoint B**). |
| 11 | `personal-finance` | Ring 3 | **Keep Ring 3 & Clean Gate** | **`personal-finance`** *(Ring 3)* | Unlock via **`everyday-money-smart >= 3.0` AND `fractions-ratios >= 2.0` AND Checkpoint A (`ring_breadth` R1 `2.0 × 2`)** (replaces unrelated `self-management` chore gate!). Require youth-accessible budget equivalents (allowance/stipend/simulated paystub). Scope `consumer-contract-defense` to financial/contract traps. Capstone `retirement-planning` / `values-aligned-giving` uses **Checkpoint B**. |
| 12 | `rhetoric-philosophy` | Ring 3 | **Keep Ring 3 & Lower Dyslexia Gate** | **`rhetoric-philosophy`** *(Ring 3)* | Unlock via **`any_of(reading-guides-meaning >= 2.0, clear-explaining >= 3.0)` AND `active-listening >= 2.0` AND Checkpoint A (`ring_breadth` R1 `2.0 × 2`)** (dyslexia-inclusive!). Scope `media-evaluation` to rhetorical/incentive critique. Canonical home for `decision-uncertainty` (**Checkpoint B** capstone). |
| 13 | `science-world` | Ring 3 | **Keep Ring 3 & Open 1-Hop Starter Door** | **`science-world`** *(Ring 3)* | **Per Locked Decision #3**: domain unlocks in **1 hop** via **`any_of(measurement-estimation >= 2.0, reading-charts-data >= 2.0)`** (NO Checkpoint A at domain entry!) so curious 9–13yos run `scientific-method`, `everyday-physics`, `everyday-chemistry`, and `ecology-systems` immediately! Gate deeper analytical tier (`interpreting-studies`) on `reading-charts-data >= 3.0` + **Checkpoint A**, and capstone `evaluating-claims` on **Checkpoint B**. |
| 14 | `civics-law-community` | Ring 3 | **Keep Ring 3 & Drop Chore Gate** | **`civics-law-community`** *(Ring 3)* | Remove `domain_count(self-management, >= 3.0, 2)` chore tax → unlock via **`reading-guides-meaning >= 2.0` AND `active-listening >= 2.0` AND Checkpoint A (`ring_breadth` R1 `2.0 × 2`)**. Move `mentoring-youth` → Ring 2 `relationships-social`. Scope `media-policy-analysis` strictly to public-policy/budget trade-offs. Capstone `public-advocacy` uses **Checkpoint B**. |
| Ext | `backcountry-aquatics` (`packs/example-extension`) | Ring 3 (Ext) | **Keep as Drop-In Extension (Re-Ring → 2)** | **`backcountry-aquatics`** *(Ring 2 Extension)* | Keep as zero-edit drop-in proof! Change `ring` from `3` → **`2`**. Move general `water-pool-safety` into Core (`movement-body-health`). Unlock extension on **`outdoors-wilderness.leave-no-trace >= 2.0` AND `movement-body-health.water-pool-safety >= 2.0`** (keeping `first-aid-response.cpr-aed >= 2.0` on `river-cold-water-rescue`). Upgrade to Quiz v2 + `resources` in Phase 4. |

---

## 4. Locked Core Lineup & Unlock DAG (`5 · 7 · 5` Core + Extensions)

### Radial Distribution (`5 · 7 · 5` Pure-Utility Core Symmetry)
- **Ring 1 — Roots & Launchpad (5)**: `safety-readiness`, `everyday-craft-home`, `communication-agency`, `everyday-math-money`, `self-leadership-habits`
- **Ring 2 — Practical Independence (7)**: `cooking-nutrition`, `outdoors-wilderness`, `first-aid-response`, `movement-body-health`, `home-maintenance-trades`, `relationships-social`, `digital-life-tech`
- **Ring 3 — Adulthood, Citizenship & Mastery (5)**: `personal-finance`, `rhetoric-philosophy`, `science-world`, `civics-law-community`, `career-adult-logistics`
- **Drop-In Extension Packs (Out of Core)**:
  - **`packs/example-extension/`** (`backcountry-aquatics`, Ring 2 — existing drop-in proof)
  - **`packs/creative-arts/`** (*Creative Arts & Design* — locked Decision #4 drop-in extension pack: observable sketching, prototyping, visual design, photography, music/rhythm, and critique craft!)
  - Future optional packs: *Gardening & Homesteading*, *Coding & Robotics*, *Competitive Sports & Martial Arts*, *Animal & Pet Care*, *Entrepreneurship & Micro-Business*, *Woodshop / Metalwork / Auto Specialties*, *World Languages*.

### Domain-Level Unlock DAG (Acyclic, Whole-Number Thresholds + T-Shaped `ring_breadth` Option 2A)

```mermaid
flowchart LR
  subgraph R1["Ring 1 — Roots & Launchpad (Unlocked Day 1 · 13 Type-A Roots)"]
    SR["1. safety-readiness"]
    EC["2. everyday-craft-home"]
    CA["3. communication-agency"]
    MM["4. everyday-math-money"]
    SL["5. self-leadership-habits"]
  end

  R1B["Checkpoint A · ring_breadth\n(Ring 1: 2+ skills at 2.0 in all 5 core domains)"]

  subgraph R2["Ring 2 — Practical Independence (1-Hop 2.0 Entry · Checkpoint A on Capstones)"]
    CN["6. cooking-nutrition"]
    OW["7. outdoors-wilderness"]
    FA["8. first-aid-response"]
    MH["9. movement-body-health"]
    HM["10. home-maintenance-trades"]
    RS["11. relationships-social"]
    DL["12. digital-life-tech"]
  end

  subgraph R3["Ring 3 — Adulthood, Citizenship & Mastery (Checkpoint B on Deep Capstones)"]
    SW["15. science-world\n(1-hop starter; Ckpt A on deeper tier)"]
    PF["13. personal-finance"]
    RP["14. rhetoric-philosophy"]
    CL["16. civics-law-community"]
    AL["17. career-adult-logistics"]
  end

  subgraph EXT["Drop-In Extension (Ring 2)"]
    BA["backcountry-aquatics"]
  end

  SR -- "kitchen-safety 2.0" --> CN
  EC -- "essential-knots 2.0" --> OW
  SR -- "emergency-call 2.0" --> OW
  SR -- "emergency-call 2.0" --> FA
  SR -- "emergency-call 2.0 (OR)" --> MH
  SL -- "stress-reset 2.0 (OR)" --> MH
  EC -- "basic-hand-tools 2.0" --> HM
  MM -- "measurement 2.0" --> HM
  CA -- "active-listening 2.0 OR boundaries 2.0" --> RS
  CA -- "boundaries 2.0 (OR)" --> DL
  SR -- "emergency-call 2.0 (OR)" --> DL

  MM -- "measurement 2.0 OR charts 2.0" --> SW

  R1 -. "all 5 core domains" .-> R1B
  R1B -- "+ everyday-money 3.0 + fractions 2.0" --> PF
  R1B -- "+ reading 2.0 OR explaining 3.0, + listening 2.0" --> RP
  R1B -- "+ reading 2.0 + listening 2.0" --> CL
  R1B -- "+ correspondence 2.0 + 2 Digital Life 2.0+" --> AL

  OW -- "leave-no-trace 2.0" --> BA
  MH -- "water-pool-safety 2.0" --> BA
```

### Canonical Deduplication Map (6 Overlapping Constructs Resolved)

| Construct | Old Duplicate Locations | Locked Single Canonical Home | Progressive Handoff (Zero Overlap) |
|---|---|---|---|
| **Sleep & Recovery** | `self-management.daily-routines` vs. `first-aid-health.sleep-recovery-hygiene` | `movement-body-health.sleep-recovery` | `self-leadership-habits.personal-routines` covers morning/evening cue-anchored checklists only. |
| **Sewing & Mending** | `safety-home-basics.clothing-care-mending` vs. `home-maintenance-trades.sewing-gear-repair` | `everyday-craft-home.hand-sewing-mending` (Ring 1 root!) | Optional Ring 2 `home-maintenance-trades` covers heavy canvas/pack/gear repair only (no button/hem repeat). |
| **Knots** | `safety-home-basics.basic-knots-tools` vs. `outdoors-wilderness.scout-knots-lashings` | Ring 1 `everyday-craft-home.essential-knots` (4 core knots) | Ring 2 `outdoors-wilderness.camp-hitches-lashings` covers specialized hitches, taut-line tarps, and pioneer lashings. |
| **Source & Media Evaluation** | `literacy-communication.research-basics` vs. `rhetoric-philosophy.media-evaluation` vs. `civics-law-community.media-policy-analysis` | Tiered 3-ring progression: R1 lookup → R2 online/AI → R3 rhetoric/policy | R1 `fact-checking-basics` (basic source checks); R2 `digital-citizenship-ai-literacy` (algorithms, deepfakes, feeds); R3 `rhetoric-philosophy` (argument/incentive bias) & `civics` (public-policy trade-offs). |
| **Probability & Risk** | `numeracy-reasoning.probability-risk` vs. `rhetoric-philosophy.decision-uncertainty` | `rhetoric-philosophy.decision-uncertainty` (expected value & base rates) | Ring 1 `everyday-math-money` focuses on everyday odds/unit-rates/charts; no duplicate formal decision-theory skill. |
| **Scams & Fraud** | `career-tech-logistics.cybersecurity-privacy` vs. `personal-finance.fraud-consumer-defense` | R2 `digital-life-tech.online-scam-privacy-defense` (online/phishing/MFA) | R3 `personal-finance.consumer-contract-defense` focuses on warranties, credit disputes, predatory loans, and lease/contract traps. |

---

## 5. Phase 3 Platform & Contract Upgrades (Implemented Before Phase 4)

Full technical specs live in [`docs/CONTRACTS.md`](../docs/CONTRACTS.md), [`packs/README.md`](../packs/README.md), and [`03-quiz-and-resources-guide.md`](03-quiz-and-resources-guide.md):

1. **Composable `ring_breadth` Rule (`lc_engine/graph.py` & `lc_engine/ledger.py`)**:
   - `{ "type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 2, "core_only": true }` (recursively composable; ignores disabled domains; excludes optional extension packs when `core_only: true`; emits one clean positive milestone progress string in `unmet_requirements`).
   - Top-level `ring_breadth` summary exposed in `GET /api/state` (`"1": { core_domains_total, domains_at_2, domains_at_3, roots_ready_2, proven_roots_3, per_domain }`).
2. **Frontier Horizon Progressive Map Disclosure (`public/tree.js`, `public/tree.css`)**:
   - Default `"frontier"` mode (`localStorage` key `lc_tree_view_mode`) with `Frontier ↔ Full Map` toggle and identical world coordinates (zero node jumping!).
   - Renders unlocked skills + 1-hop next silhouettes + collapsed outer-ring Domain Portals + soft Ring 3 horizon on Day 1 + unlocked-only domain pills + **Roots Progress Crest** pill in HUD.
3. **Skill `skill_type` & `resources` Schema (`lc_engine/packs.py`, `lc_engine/graph.py`, `public/app.js`, `public/print.js`)**:
   - Optional `"skill_type": "capability" | "habit"` (validator blocks `"habit"` on Ring 1 Day-1 roots!).
   - Optional `"resources": [...]` array validated for `https://` URLs, exposed in `/api/state`, rendered as **"Learn & Practice"** in Skill Detail Drawer and **"Recommended Study Resources"** on printable worksheets.
4. **Placement Quiz v2 Refactor (`quiz.json`, `lc_engine/graph.py`, `lc_engine/ledger.py`, `server.py`, `public/app.js`, `scripts/validate_packs.py`)**:
   - Strict `<= 2.0` hard clamp everywhere, `skill_checks` per-skill blocks (3–4 objective items, full `criterion_index` coverage, `"is_unsure": true`, `critical_safety` caps at `1.0` + `safety_review_required`, `explanation`), single-skill 90-second Fast-Forward mode + domain Pre-Screen, shuffled options, instant Shine results + inline **Guide PIN Confirmation** (`approver_id` + `approver_pin` or Admin `confirm_immediately`), legacy v1 compatibility + `--strict-v2` validator flag.
5. **Respectful Language, Tightened Derived Half-Steps & Cache-Busting (`?v=5`)**:
   - Updated `0.5 / 1.0 / 2.5` derived descriptors + **"Guide / Mentor (Admin)"** learner-facing copy across `public/print.js`, `public/app.js`, and `docs/CONTRACTS.md`.
   - Monotonic static asset cache-busting bumped to **`ASSET_VERSION = "5"` (`?v=5`)**.

---

## 6. Summary of All 6 Locked Architectural Decisions (Approved by Josh)

| # | Decision Area | Locked Choice |
|---|---|---|
| **1** | `self-leadership-habits` Ring Placement | **Ring 1** (5 Ring 1 domains total; re-rooted with 2 fast Type-A roots, zero Type-B Day-1 roots). |
| **2** | `first-aid-health` Split | **Split into `first-aid-response` + `movement-body-health`** (17 core domains in `5 · 7 · 5` symmetry). |
| **3** | `science-world` Placement & Entry | **Keep in Ring 3** with an **easy 1-hop `2.0` unlock** (`measurement-estimation 2.0 OR reading-charts-data 2.0`); Checkpoint A applies to its deeper analytical tier. |
| **4** | Core Ring 1 Craft vs. Creative Arts | **Pure-utility Core (`everyday-craft-home`)** + **Creative Arts & Design** as a drop-in extension pack (`packs/creative-arts/`). |
| **5** | Progressive Map Disclosure | **Frontier Horizon** default (`Frontier ↔ Full Map` toggle, stable coordinates, collapsed Domain Portals, unlocked-only HUD pills, Roots Progress Crest). |
| **6** | Cumulative Breadth vs. Passion Depth | **T-Shaped Progression (`ring_breadth`) — Option 2A**: direct 1-hop `2.0` Ring 2 entry; **Checkpoint A** (`Ring 1: 2+ skills at 2.0 per core domain`) on Ring 2 capstones, the 4 adulthood Ring 3 domains, and `science-world`'s deeper tier; **Checkpoint B** (`Ring 1: 1+ skill at 3.0 per core domain`) on deep Ring 3 capstones. |
