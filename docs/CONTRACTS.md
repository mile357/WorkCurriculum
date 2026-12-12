# WorkCurriculum — Architecture & Schema Contracts

> **Single Source of Truth** for all platform modules, UI modules, tests, and curriculum packs.
> Every module communicates strictly across these contracts. Do not invent ad-hoc field names or reach across module internals.
> *(During the M1–M4 workplace transition, see [`docs/ACTIVE_PLAN.md`](ACTIVE_PLAN.md) for upcoming M2–M4 contracts; this file tracks the **live implemented contracts** at each milestone.)*

---

## 1. Tech Stack & Runtime Invariants

- **Backend**: Python 3.9+ standard library (`http.server.ThreadingHTTPServer` with bounded worker concurrency, `sqlite3`, `hashlib`, `hmac`, `secrets`, `urllib.request`, `zipfile`, `json`, `pathlib`, `threading`), plus `sqlcipher3` as the sole planned third-party runtime dependency (M3). Zero web frameworks or ORMs.
- **Database**: SQLite in WAL mode (`data/workcurriculum.db`, configurable via `WC_DB_PATH` or legacy `LC_DB_PATH` env var for tests/Docker), with ordered `PRAGMA user_version` migrations (`lc_engine/migrations.py`) and automatic pre-migration snapshots. Guard writes with a module-level `DB_LOCK = threading.RLock()`. Keep PBKDF2 hashing **outside** `DB_LOCK`.
- **Logging**: Structured JSON-line access logs (`lc_engine/logging_setup.py`) recording timestamp, method, route template, HTTP status, duration ms, actor user ID, and request ID — **never** raw query strings, display names, or mastery levels.
- **Pack Storage Split**: Supports `WC_PACKS_CORE_DIR` (read-only core packs in image) + `WC_PACKS_LOCAL_DIR` (mutable local packs volume), falling back seamlessly to `packs/` for direct-run dev setups.
- **Frontend**: Vanilla ES modules (`type="module"`), vanilla CSS & SVG, zero bundler.
- **Security & Caching**:
  - Strict CSP header on HTML responses: `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'` (no inline `<script>` tags or `onclick=` handlers anywhere!).
  - Mutating API requests (`POST`, `PUT`, `DELETE`) enforce same-origin `Origin` checks (when `Origin` header is present) and `Content-Type: application/json` for non-empty bodies (`415 Unsupported Media Type` otherwise).
  - PIN verification (`/api/auth/login`, inline sign-off, inline confirm — replaced by Entra OIDC + local password/TOTP in M2) enforces an escalating per-user cooldown persisted in SQLite (`pin_rate_limits`, surviving restarts): 5 consecutive wrong PINs trigger a 1-minute cooldown (`429 Too Many Requests` + `Retry-After`), adding +1 minute for each additional 5-error streak up to a 10-minute cap, resetting immediately on a valid PIN, Admin PIN reset, CLI PIN reset, or user archive.
  - All `/api/*` responses MUST include `Cache-Control: no-store`.
  - All static asset references (`styles.css`, `tree.css`, `app.js`, `js/*.js`, `js/guide/*.js`, `tree.js`, `print.js`, `badges.js`, `theme-boot.js`, `theme-engine.js`) use `?v=42` matching `ASSET_VERSION = "42"` in `public/theme-engine.js`.
- **Target Form Factors**: Personal desktop/laptop browsers (employees picking their next skill, or a manager sitting alongside a report) and printed offline 1-on-1 / desk-side skill sheets (`public/print.js`).

---

## 2. Marzano 0.0–4.0 Half-Point Scale & Non-Fungible Recognition

### 2.1 Scale Representation
- Valid mastery scores are `0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0`.
- In SQLite, store integer `level_x2` in `0..8` (`level = level_x2 / 2.0`) to avoid floating-point drift.
- In JSON APIs, accept and return float `level` (`0.0` .. `4.0`), strictly validated as a multiple of `0.5` in `[0.5, 4.0]` for endorsements.
- **Authoring rule**: Every skill file authors ONLY explicit criteria for **`2.0`** (Foundations), **`3.0`** (Proficient / Entrusted Target), and **`4.0`** (Advanced / Transfer & Mentoring). All other scores are derived uniformly by the engine:
  - `0.0`: Not started yet, or observing only.
  - `0.5`: With coaching, recognizes core vocabulary, concepts, or risk boundaries (`2.0` basics).
  - `1.0`: With direct pairing or step-by-step coaching, applies `2.0` foundations and/or executes parts of `3.0`.
  - `1.5`: Independently meets some (not all) `2.0` foundational criteria.
  - `2.0`: Independently meets all `2.0` foundational criteria (**Foundations** — cleared for supervised execution).
  - `2.5`: Independently meets all `2.0` criteria + partial execution of `3.0` with review/prompting, or a reversible error requiring another pass before solo sign-off.
  - `3.0`: Independently meets all `3.0` target criteria with no major errors or omissions (**Proficient** — self-chosen checklists, runbooks, and tools count as full independence unless unassisted recall is critical).
  - `3.5`: Independently meets all `3.0` criteria + partial progress on `4.0` transfer, system improvement, or coaching.
  - `4.0`: Independently meets `4.0` advanced transfer, system improvement, or mentoring criteria (**Advanced** — unlocks Peer Mentor authority up to `3.0`).

### 2.2 Non-Fungible Recognition & Per-Tree Progress Summary (No XP / Character Levels / Ranks)
- **Zero Scalar Points Economy**: WorkCurriculum intentionally omits Skill XP, global Character Levels, RPG Rank Titles, and XP velocity sparklines from both API responses and UI views to prevent Goodhart's Law quota-gaming and comparative ranking.
- **Derived Badges & Progress Summary** (computed live from `evaluate_learner_graph()`'s `effective_level`, never stored as mutable counters, and paused cleanly while `locked_suspended`):
  - **Skill Badges**: `2.0` outline (Foundations), `3.0–3.5` solid (Proficient), `4.0` gold (Advanced / Peer Mentor).
  - **Domain Completion Badges**: `3.0+` solid only (all enabled skills in the domain at `>= 3.0`; no Gold domain badge grind).
  - **Per-Tree Progress Summary (`progress_summary.by_tree` in `GET /api/state`, rendered on self-Home only — never on Manager Team roster cards)**:
    ```json
    "progress_summary": {
      "by_tree": {
        "<tree_id>": {
          "foundations_count": 4,
          "proficient_count": 3,
          "advanced_count": 1,
          "domains_complete_count": 1,
          "domains_total": 5,
          "skills_total": 45
        }
      }
    }
    ```
  - **Celebrations Watermark (`celebrations_json` / `POST /api/me/celebrations/ack`)**: Tracks only real capability events (new `3.0` Proficient / `4.0` Advanced badges, Domain Completion badges, Peer Mentor unlocks, and newly unlocked map nodes/domains). Legacy `home_seen_level` / `home_seen_rank_title` keys are tolerated on read and stripped by Migration v2.

---

## 3. Users, Auth (Name + 4-Digit PIN), Authority & Ledger

### 3.1 Users & Auth
- Roles: `"admin"` or `"learner"`.
- Auth uses **Name + 4-digit PIN** (`^\d{4}$`), hashed with `hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 120_000)`.
- First-run bootstrap: When `users` table has 0 rows, `GET /api/auth/bootstrap-status` returns `{"needs_setup": true}` and `POST /api/auth/bootstrap` creates the first Admin (`name`, `pin`) and logs them in.
- Session stored in `sessions(token_hash, user_id, created_at, expires_at)` via `HttpOnly; SameSite=Lax; Path=/` cookie `lc_session`.
- **Landing Rule**:
  - `admin` login → UI opens **Admin Screen**.
  - `learner` login → UI checks `active_skills` count: if `> 0` opens **Learner Home** (highlighting active skills); if `== 0` opens **RPG Skill Tree**.

### 3.2 Authority & Two-Peer Quorum
- **Admin (`role == "admin"`)**: May approve any learner (or self) for any level `0.5..4.0` unilaterally (`1` active Admin endorsement suffices).
- **Level 4 Peer (`role == "learner"`)**: May endorse another learner (`approver_id != learner_id`) on `skill_id` for levels **`0.5..3.0` ONLY** (`level_x2 <= 6`) if and only if the approver currently holds **active, unlocked Level `4.0`** on `skill_id`.
- **Above 3.0 (`3.5` and `4.0`)**: Strictly **Admin-only**.
- **No notes or photos** on endorsements: store only `learner_id`, `skill_id`, `level_x2`, `approver_id`, `approver_was_admin`, `created_at` (ISO-8601 UTC), `revoked_by_batch_id`.
- **Duplicate/Upgrade Rule**: A peer (or admin) can endorse the same `(learner_id, skill_id)` at a higher level later; each endorsement is a new immutable event in `endorsements`.
- **Computed Achieved Level** (before prerequisite lockout check):
  - For a given `(learner_id, skill_id)`, consider all active endorsements (`revoked_by_batch_id IS NULL`):
  - For each candidate `lvl` in `8, 7, 6, 5, 4, 3, 2, 1` (descending):
    - `has_admin = any(e.approver_was_admin == 1 and e.level_x2 >= lvl)`
    - `peer_approvers = {e.approver_id for e in active if e.approver_was_admin == 0 and e.level_x2 >= lvl}`
    - Achieved at `lvl` if `has_admin` OR (`lvl <= 6` and `len(peer_approvers) >= 2`).
    - Return highest achieved `lvl / 2.0` (or `0.0`).
  - Also compute `pending_peer_endorsement`: if a single active L4 peer endorsed higher than `achieved_level` (e.g. `1/2` endorsements toward `3.0`), return `{"target_level": 3.0, "count": 1, "required": 2, "approvers": [{"id": ..., "name": ..., "created_at": ...}]}` so the UI clearly shows *"1 of 2 Level 4 peer sign-offs"*.

### 3.3 Audit Trail & Rollbacks
- Table `revocation_batches(id, mode, target_approver_a, target_approver_b, skill_id, since_ts, until_ts, reason, created_by_admin_id, created_at, undone_at, undone_by_admin_id)`.
- Two rollback modes:
  - `mode = "single"`: Revokes all active non-admin (or admin) endorsements by `target_approver_a` (optionally filtered by `skill_id`, `since_ts`, `until_ts`).
  - `mode = "pair"`: Finds all `(learner_id, skill_id)` pairs where **both** `target_approver_a` and `target_approver_b` have active endorsements (optionally filtered by `skill_id`, `since_ts`, `until_ts`), and revokes ONLY endorsements by `target_approver_a` and `target_approver_b` on those shared `(learner_id, skill_id)` pairs.
- **Undo Rollback**: `POST /api/admin/rollbacks/<batch_id>/undo` clears `revoked_by_batch_id` on all endorsements pointing to `batch_id` and sets `undone_at` + `undone_by_admin_id`.
- **Preview Rollback**: `POST /api/admin/rollbacks/preview` simulates the batch in memory without mutating SQLite and returns exact affected counts + per-learner skill drops + newly suspended downstream skills.

---

## 4. Composable Unlock Rules & Conditional Lockout (`lc_engine/graph.py`)

### 4.1 `unlock_rules` Schema (Used on both `domain.json` and `<skill-id>.json`)
`unlock_rules` is an optional object (omitted or `null` or `{"all_of": []}` means **unlocked from Day 1**):

```json
{
  "all_of": [
    { "type": "skill_min", "skill_id": "safety-home-basics.kitchen-safety", "min_level": 3.0 },
    { "type": "domain_count", "domain_id": "numeracy-reasoning", "min_level": 2.0, "count": 2 }
  ]
}
```

Supported rule nodes (recursively composable):
- `{"all_of": [ ...rules ]}` — true iff every child rule is true (empty list = true).
- `{"any_of": [ ...rules ]}` — true iff at least one child rule is true (empty list = true).
- `{"type": "skill_min", "skill_id": "<id>", "min_level": 3.0}` — true iff `effective_level[skill_id] >= min_level`.
- `{"type": "domain_count", "domain_id": "<id>", "min_level": 3.0, "count": 3}` — true iff at least `count` enabled skills in `domain_id` have `effective_level >= min_level`.
- `{"type": "domain_unlocked", "domain_id": "<id>"}` — true iff `domain_id` is currently unlocked.
- `{"type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 2, "core_only": true}` — true iff every enabled domain in `ring` (restricted to `pack_id == "core"` when `core_only` is `true`, the default — falling back to all enabled domains in `ring` if `core_only` is `false` or no `"core"` pack exists) has at least `count_per_domain` enabled skills with `effective_level >= min_level`. When unmet, emits a single positive milestone line in `unmet_requirements` (e.g., `"Ring 1 Foundations (2+ skills at 2.0 in each domain): 3/5 ready — pick any 2 in Everyday Math & Money, Self-Leadership & Habits"`).

*(Note: Disabled/hidden skills and domains are ignored when evaluating `domain_count` and `ring_breadth`, and if a referenced prerequisite skill is explicitly disabled by an Admin, that specific `skill_min` clause evaluates as satisfied so disabling one item never permanently bricks downstream branches! Because `core_only` defaults to `true`, installing optional drop-in packs never silently breaks a learner's Ring 3 breadth progress.)*

### 4.2 Fixed-Point Evaluation & Conditional Lockout
Given a learner's raw `achieved_level` map from the endorsement ledger:
1. Initialize `unlocked_domains = set()`, `unlocked_skills = set()`, `effective_level = {}` (all `0.0`).
2. Iterate until fixed point (max `len(domains) + len(skills) + 2` passes):
   - A domain `d` (if enabled) becomes unlocked when its `unlock_rules` evaluate true under current `(unlocked_domains, effective_level)`.
   - A skill `s` (if enabled) becomes unlocked when `s.domain_id in unlocked_domains` AND `s.unlock_rules` evaluate true under current `(unlocked_domains, effective_level)`.
   - For every unlocked skill `s`, set `effective_level[s.id] = achieved_level[s.id]`.
3. Final per-skill status for UI:
   - `"unlocked"` (or `"mastered"` if `effective_level >= 3.0`): `s.id in unlocked_skills`.
   - `"locked_suspended"`: `s.id not in unlocked_skills` AND `achieved_level[s.id] > 0.0` (earned work preserved in ledger, paused in UI until missing prerequisites are re-earned!).
   - `"locked"`: `s.id not in unlocked_skills` AND `achieved_level[s.id] == 0.0`.
4. Also compute `unmet_requirements` (human-readable list of unmet prerequisite labels) for `"locked"` and `"locked_suspended"` skills/domains so first-time users immediately see *why* something is locked and *how* to unlock it!

---

## 5. Pack, Domain, Skill & Quiz File Contracts (`packs/`)

### 5.1 Folder Structure
```text
packs/
└── <pack-id>/
    ├── pack.json
    └── domains/
        └── <domain-id>/
            ├── domain.json
            ├── quiz.json
            └── skills/
                └── <skill-id>.json
```
*(Filename for `<skill-id>.json` uses the skill slug, e.g., `kitchen-safety.json`, while the `id` inside is `<domain-id>.<slug>`, e.g., `safety-home-basics.kitchen-safety`.)*

### 5.2 `pack.json`
```json
{
  "id": "life-ring-1",
  "name": "Life Foundations (Ring 1)",
  "version": "1.0.0",
  "description": "Foundational everyday life skills.",
  "author": "LifeCurriculum",
  "tree_id": "life-curriculum",
  "tree_name": "Life Curriculum",
  "tree_description": "Core real-world life skills — from everyday foundations and outdoor craft to personal finance, civics, and adulthood mastery.",
  "ring_titles": {
    "1": "RING 1 · ROOTS",
    "2": "RING 2 · PRACTICAL INDEPENDENCE",
    "3": "RING 3 · ADULTHOOD & MASTERY"
  },
  "ring_horizon_label": "Adulthood Domains Ahead",
  "source_repo": "",
  "source_branch": "main",
  "source_path": "packs/life-ring-1"
}
```
- Optional **`tree_description`** (string, falling back to the first member pack's `description`), **`ring_titles`** (`{"1": "...", "2": "...", "3": "..."}`), and **`ring_horizon_label`** (string) customize the `+ Tree` / `Manage Trees` summary card, ring banners, and Day-1 Frontier outer horizon label per skill tree. When multiple enabled packs share a `tree_id` (or hard `requires` link; soft `recommends` never fuses distinct trees), `compute_trees()` merges `ring_titles` across member packs (first non-empty value per ring key in sorted `pack_id` order wins) and takes the first non-empty `tree_description` and `ring_horizon_label` (default `""`).

### 5.3 `domain.json`
```json
{
  "id": "cooking-nutrition",
  "name": "Cooking & Nutrition",
  "short_name": "Cooking",
  "ring": 2,
  "order": 5,
  "icon": "flame",
  "accent_hint": "#FA6800",
  "description": "Knife skills, food safety, everyday cooking, nutrition, and feeding a group.",
  "unlock_rules": {
    "all_of": [
      { "type": "skill_min", "skill_id": "safety-home-basics.kitchen-safety", "min_level": 3.0 }
    ]
  }
}
```
- `ring`: `1` (Roots, unlocked Day 1), `2` (Practical Independence), `3` (Adulthood & Mastery).

### 5.4 `<skill-slug>.json` (One File Per Skill!)
```json
{
  "id": "cooking-nutrition.knife-skills",
  "domain_id": "cooking-nutrition",
  "name": "Knife Skills & Prep",
  "summary": "Safely grip, hone, and use a chef's knife for uniform everyday meal prep.",
  "order": 2,
  "skill_type": "capability",
  "unlock_rules": null,
  "scale": {
    "2.0": {
      "label": "Foundational Knowledge",
      "criteria": [
        "Names essential knife types (chef's, paring, serrated) and their proper uses.",
        "Explains pinch grip, claw hand positioning, and cutting-board stabilization mechanics.",
        "Explains why sharp knives are safer than dull ones, plus safe washing, drying, honing, and storage rules."
      ]
    },
    "3.0": {
      "label": "Independent Mastery (Target)",
      "criteria": [
        "Maintains consistent pinch grip, claw hand, and a stabilized board across a full prep session with zero safety violations.",
        "Produces uniform slices, dices, and fine minces on contrasting vegetables cleanly.",
        "Hones a chef's knife safely and hand-washes, dries, and stores knives immediately after use."
      ]
    },
    "4.0": {
      "label": "Above & Beyond (Complete at least one)",
      "criteria": [
        "Safely breaks down an awkward or high-resistance unfamiliar ingredient by adapting grip, surface stabilization, and blade choice.",
        "Coaches a beginner through their first knife-prep session using Active Listening and constructive grip/claw feedback without taking over."
      ]
    }
  },
  "resources": [
    {
      "title": "The Complete Cookbook for Young Chefs",
      "type": "book",
      "author_or_source": "America's Test Kitchen",
      "isbn": "978-1492670025",
      "url": "https://www.americastestkitchen.com/",
      "age_band": "8-12",
      "covers_levels": ["2.0", "3.0"],
      "duration_or_scope": "Kitchen Basics: Knife Skills section (~10 pages)",
      "co_review_recommended": false,
      "notes": "Illustrated, youth-facing step-by-step photos of safe grips and basic vegetable cuts."
    }
  ]
}
```
- **`skill_type`** (optional, default `"capability"`): `"capability"` (Type A single-session/afternoon demonstration) or `"habit"` (Type B bounded habit experiment). Validator enforces that **zero Ring 1 Day-1 roots** (`unlock_rules` empty) may have `"skill_type": "habit"`.
- **`resources`** (optional, default `[]`): List of verified learning resources. Each item requires non-empty strings `title`, `author_or_source`, `duration_or_scope`, `notes`; `type` in `{"book", "video", "guide", "interactive"}`; `age_band` in `{"8-12", "12-18", "all-ages"}`; `covers_levels` non-empty subset of `{"2.0", "3.0", "4.0"}`; `url` required when `type != "book"` and any non-empty `url` MUST start with `"https://"` (never `http://` or `javascript:`); optional `isbn` (string) and `co_review_recommended` (bool, default `false`). **Zero hallucinated titles or unverified URLs.**

### 5.5 `quiz.json` (Domain & Single-Skill Fast-Forward Check — Schema v2, Strictly Capped at `2.0`)
Placement quizzes are **objective, criterion-referenced checks of Level `2.0` ONLY** (`0.0`–`2.0`; NEVER `3.0` or `4.0`, because `3.0` requires live real-world demonstration).

```json
{
  "schema_version": 2,
  "domain_id": "safety-readiness",
  "title": "Safety & Readiness — Fast-Forward Check",
  "description": "See which Level 2.0 foundations you already know so you can jump straight to hands-on 3.0 practice!",
  "max_level": 2.0,
  "skill_checks": [
    {
      "skill_id": "safety-readiness.kitchen-safety",
      "questions": [
        {
          "id": "kitchen-safety-q1",
          "criterion_index": 0,
          "critical_safety": true,
          "prompt": "Oil in a frying pan suddenly catches fire on the stove. What should you do first?",
          "options": [
            { "id": "a", "label": "Pour a glass of cold water onto the pan", "correct": false },
            { "id": "b", "label": "Turn off the burner and slide a metal lid over the pan", "correct": true },
            { "id": "c", "label": "Carry the burning pan quickly to the sink", "correct": false },
            { "id": "u", "label": "I'm not sure yet", "correct": false, "is_unsure": true }
          ],
          "explanation": "Water makes burning oil explode outward. Turning off the heat and smothering the pan with a metal lid cuts off oxygen safely."
        }
      ]
    }
  ]
}
```
- **Schema v2 Rules** (enforced by `lc_engine/graph.py` when `schema_version == 2` or `skill_checks` is present; legacy v1 `questions` files remain backward-compatible during migration and can be rejected via `python3 scripts/validate_packs.py --strict-v2`):
  - `max_level` MUST be `<= 2.0`. Hard-clamped to `<= 2.0` (`{0.0, 0.5, 1.0, 1.5, 2.0}`) across validator, API, ledger, and UI.
  - **100% enabled skill coverage** in `skill_checks`; **3–4 questions per skill** (4 required whenever `scale["2.0"].criteria` has 4 bullets); every `criterion_index` (`0..k-1`) covered by at least one question.
  - Each question has **3–4 non-unsure options** (with exactly 1 `"correct": true`) plus **exactly 1 `"is_unsure": true`** option (`"I'm not sure yet"`, pinned last while non-unsure options shuffle on render) and a non-empty 1-sentence `explanation`.
  - **Deterministic Scoring**: 3-item (`0→0.0, 1→0.5, 2→1.5, 3→2.0`); 4-item (`0→0.0, 1→0.5, 2→1.0, 3→1.5, 4→2.0`). Any missed/unsure `"critical_safety": true` item caps that skill at **`min(computed, 1.0)`** and sets `safety_review_required: true`.
  - Submitting a placement check either queues a `"pending"` row in `placement_submissions` for Guide/Admin review (with per-proposal `score` & `safety_review_required` metadata) OR confirms immediately inline via Guide PIN (`approver_id` + `approver_pin`, or Admin `confirm_immediately: true`), writing Admin endorsement events directly into `endorsements`.

---

## 6. Production Curriculum Registry (`packs/life-ring-1..3` — 15 Domains · 151 Skills + Optional Extension Pack)

> **Live Production Catalog** (`python3 scripts/validate_packs.py --strict-v2` & `python3 -m unittest tests/test_curriculum_quality.py`):
> - **3 Modular Ring Packs** (`life-ring-1`: 5 Ring 1 domains, `life-ring-2`: 4 Ring 2 domains, `life-ring-3`: 6 Ring 3 domains; `15` domains / `151` skills enabled by default) + **1 Optional First-Party Extension** (`packs/example-extension/`, `id: "backcountry-aquatics"`, Ring 2, `3` skills, `default_disabled: true`) = **16 domains, 154 skills** total on disk.
> - **100% Phase 4 Compliant**: All 16 domains ship with Schema v2 `quiz.json` (`max_level: 2.0`, 100% skill coverage), explicit `skill_type`, 4-lens rubrics (`2.0` declarative / `3.0` observable target / `4.0` `"Above & Beyond (Complete at least one)"`), and verified real-world `resources`.
> - **Root Frontier Rule**: Exactly **13 Day-1 unlocked Type-A (`"skill_type": "capability"`) root skills** across the 5 Ring 1 domains (zero Type-B habits on Day 1), with 4 *"15-Minute First Wins"* spotlights (`essential-knots`, `kitchen-safety`, `basic-hand-tools`, `measurement-estimation`).
> - **T-Shaped Breadth Progression (`ring_breadth`, `core_only: true`)**: Ring 2 entry stays open via direct 1-hop `2.0` prerequisites, while Ring 1 breadth checkpoints (`2+` skills at `2.0` per Ring 1 core domain for Checkpoint A; `1+` skill at `3.0` per Ring 1 core domain for Checkpoint B) gate capstones and adulthood Ring 3 domains.
> - *(Note: See [`resources/domain-audit-proposal.md`](../resources/domain-audit-proposal.md) for the optional future 17-domain `5 · 7 · 5` split proposal.)*

### Ring 1 — Roots & Launchpad (`domain.unlock_rules: null` · 5 Domains · 45 Skills · 13 Day-1 Roots)
1. **`safety-readiness`** (9 skills) — Day-1 Roots: `kitchen-safety`, `emergency-call-readiness`, `situational-awareness`
2. **`everyday-craft-home`** (8 skills) — Day-1 Roots: `essential-knots`, `basic-hand-tools`, `hand-sewing-mending`
3. **`communication-agency`** (11 skills) — Day-1 Roots: `active-listening`, `personal-boundaries`, `clear-explaining`
4. **`everyday-math-money`** (8 skills) — Day-1 Roots: `measurement-estimation`, `everyday-money-smart`
5. **`self-leadership-habits`** (9 skills) — Day-1 Roots: `stress-reset-tools`, `mini-mission-planning`

### Ring 2 — Practical Independence (4 Core Domains + 1 Extension · 45 Skills)
6. **`cooking-nutrition`** (11 skills) — Unlocks via `safety-readiness.kitchen-safety >= 2.0`
7. **`outdoors-wilderness`** (11 skills) — Unlocks via `everyday-craft-home.essential-knots >= 2.0` AND `safety-readiness.emergency-call-readiness >= 2.0`
8. **`first-aid-health`** (10 skills) — Unlocks via `safety-readiness.emergency-call-readiness >= 2.0`
9. **`home-maintenance-trades`** (10 skills) — Unlocks via `everyday-craft-home.basic-hand-tools >= 2.0` AND `everyday-math-money.measurement-estimation >= 2.0`
- **Drop-In Extension**: **`packs/example-extension/`** (`id: "backcountry-aquatics"`, Ring 2, 3 skills) — Demonstrates zero-core-edit third-party pack extensibility.

### Ring 3 — Adulthood, Citizenship & Mastery (6 Core Domains · 64 Skills)
10. **`personal-finance`** (11 skills)
11. **`rhetoric-philosophy`** (10 skills)
12. **`science-world`** (11 skills)
13. **`civics-law-community`** (11 skills)
14. **`relationships-social`** (11 skills)
15. **`career-tech-logistics`** (10 skills)

---

## 7. SQLite Schema (`lc_engine/db.py`)

```sql
users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  role TEXT NOT NULL CHECK(role IN ('admin', 'learner')),
  pin_hash TEXT NOT NULL,
  pin_salt TEXT NOT NULL,
  theme_id TEXT DEFAULT 'atlas',
  theme_mode TEXT DEFAULT 'dark',
  accent_color TEXT DEFAULT '#1F8A88',
  celebrations_json TEXT DEFAULT NULL,
  archived_at TEXT DEFAULT NULL,
  created_at TEXT NOT NULL
)

sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
)

pin_rate_limits (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  failures INTEGER NOT NULL DEFAULT 0,
  locked_until REAL NOT NULL DEFAULT 0
)

revocation_batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mode TEXT NOT NULL CHECK(mode IN ('single', 'pair')),
  target_approver_a INTEGER NOT NULL REFERENCES users(id),
  target_approver_b INTEGER REFERENCES users(id),
  skill_id TEXT,
  since_ts TEXT,
  until_ts TEXT,
  reason TEXT NOT NULL DEFAULT '',
  created_by_admin_id INTEGER NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL,
  undone_at TEXT,
  undone_by_admin_id INTEGER REFERENCES users(id)
)

endorsements (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  skill_id TEXT NOT NULL,
  level_x2 INTEGER NOT NULL CHECK(level_x2 BETWEEN 1 AND 8),
  approver_id INTEGER NOT NULL REFERENCES users(id),
  approver_was_admin INTEGER NOT NULL CHECK(approver_was_admin IN (0, 1)),
  created_at TEXT NOT NULL,
  revoked_by_batch_id INTEGER REFERENCES revocation_batches(id)
)

active_skills (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  skill_id TEXT NOT NULL,
  pinned_at TEXT NOT NULL,
  PRIMARY KEY (user_id, skill_id)
)

placement_submissions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  domain_id TEXT NOT NULL,
  proposals_json TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('pending', 'reviewed')),
  created_at TEXT NOT NULL,
  reviewed_by_admin_id INTEGER REFERENCES users(id),
  reviewed_at TEXT
)

curriculum_overrides (
  entity_type TEXT NOT NULL CHECK(entity_type IN ('domain', 'skill')),
  entity_id TEXT NOT NULL,
  pack_id TEXT NOT NULL,
  disabled INTEGER NOT NULL DEFAULT 0,
  override_json TEXT,
  base_hash TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (entity_type, entity_id)
)

pack_sources (
  pack_id TEXT PRIMARY KEY,
  repo_url TEXT NOT NULL,
  branch TEXT NOT NULL DEFAULT 'main',
  subpath TEXT NOT NULL DEFAULT '',
  last_synced_at TEXT,
  last_commit_sha TEXT,
  file_hashes_json TEXT NOT NULL DEFAULT '{}'
)

pack_settings (
  pack_id TEXT PRIMARY KEY,
  disabled INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
)

user_tree_preferences (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  tree_id TEXT NOT NULL,
  visible INTEGER NOT NULL CHECK(visible IN (0, 1)),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_id, tree_id)
)
```

---

## 8. REST API Contract (`server.py`)

All endpoints return JSON with `Cache-Control: no-store`. Errors return `{"error": "<message>"}` with appropriate HTTP status (`400`, `401`, `403`, `404`, `409`).

### Health, Auth & Profiles
- `GET /api/health` → lightweight liveness/DB check (`{"ok": true}`, no catalog scan)
- `GET /api/auth/bootstrap-status` → `{"needs_setup": bool, "profiles": [{"id", "name", "role", "recent_badges", "total_badge_count"}]}`
- `POST /api/auth/bootstrap` `{name, pin}` → creates first Admin & sets session cookie → `{"user": {...}}`
- `POST /api/auth/login` `{user_id, pin}` (or `{name, pin}`) → sets session cookie → `{"user": {...}, "active_skill_count": int, "default_view": "admin"|"home"|"tree"}`
- `POST /api/auth/logout` → clears session cookie
- `GET /api/auth/me` → current user + theme prefs + `active_skill_count` + `default_view`
- `PUT /api/me/preferences` `{themeId, theme, accentColor}` → saves current user's theme settings
- `GET /api/themes` → auto-discovers `public/themes/*/theme.json` → `{"themes": [...]}`

### Learner Curriculum, Active Skills & Endorsements
- `GET /api/state?learner_id=<optional_for_admin>` → returns full evaluated state for learner:
  ```json
  {
    "learner": {"id": 2, "name": "Sam", "role": "learner"},
    "progress_summary": {
      "by_tree": {
        "life-curriculum": {
          "foundations_count": 4,
          "proficient_count": 3,
          "advanced_count": 1,
          "domains_complete_count": 1,
          "domains_total": 5,
          "skills_total": 45
        }
      }
    },
    "ring_breadth": {
      "1": {
        "core_domains_total": 5,
        "domains_at_2": 3,
        "domains_at_3": 1,
        "roots_ready_2": false,
        "proven_roots_3": false,
        "per_domain": { "safety-readiness": { "count_at_2": 2, "count_at_3": 1 } }
      }
    },
    "ring_breadth_by_tree": {
      "life-curriculum": { "1": { "core_domains_total": 5, ... } }
    },
    "active_skill_ids": ["safety-readiness.kitchen-safety"],
    "visible_tree_ids": ["life-curriculum"],
    "trees": [ { "id": "life-curriculum", "name": "Life Curriculum", "description": "...", "pack_ids": ["life-ring-1", "life-ring-2", "life-ring-3"], "domain_ids": [...], "domain_count": 15, "skill_count": 151, "visible": true, "earned_skill_count": 0, "earned_badge_count": 0, "ring_titles": {"1": "...", "2": "...", "3": "..."}, "ring_horizon_label": "Adulthood Domains Ahead" } ],
    "domains": [ { "id", "name", "short_name", "ring", "order", "icon", "accent_hint", "description", "pack_id", "unlocked", "unmet_requirements", "stats": {"total", "unlocked", "proficient", "mastered"}, "has_quiz", "quiz_schema_version", "pending_quiz_submission_id" } ],
    "skills": [ { "id", "domain_id", "pack_id", "name", "summary", "order", "skill_type", "scale", "resources", "has_quiz_check", "unlock_rules", "status": "unlocked"|"locked"|"locked_suspended", "achieved_level", "effective_level", "unmet_requirements", "pending_peer_endorsement", "endorsements": [{"id","level","approver_id","approver_name","approver_was_admin","created_at"}], "is_active": bool, "is_overridden": bool } ],
    "eligible_approvers_by_skill": { "<skill_id>": [{"id", "name", "role"}] }
  }
  ```
- `POST /api/active-skills/toggle` `{skill_id}` → toggles pinned/working-on status for current user (auto-restoring owner tree visibility if pinned from an earned badge on a hidden tree) → `{"active_skill_ids": [...], "is_active": bool}`
- `PUT /api/me/trees` `{tree_id, visible, learner_id?}` → non-destructively adds (`visible: true`) or removes (`visible: false`) an installed skill tree from the user's workspace (`learner_id` Admin-only when inspecting another user). Refuses hiding the final visible tree (`400`), unpins `active_skills` in a hidden tree so focus slots stay clean, and preserves 100% of endorsements, badges, and Level-4 mentoring authority → `{"tree_id", "visible", "visible_tree_ids": [...], "active_skill_ids": [...], "unpinned_count": int}`
- `POST /api/me/celebrations/ack` `{scope: "home"|"map"|"both", source_skill_ids?}` → advances celebration watermark for the current user → `{"celebrations": {...}}`
- `POST /api/endorsements` `{learner_id, skill_id, level, approver_id, approver_pin}`:
  - Supports **both** inline PIN sign-off (replaced by `signoff_requests` in M2) **and** logged-in Admin sign-off (if current session is Admin and `approver_id` omitted).
  - Enforces: `level > 3.0` strictly Admin-only; peer must hold active unlocked `4.0` on `skill_id` and `approver_id != learner_id`.
  - Returns updated `skill` state + updated `progress_summary` (no `rpg` / XP payload).

### Placement Quizzes (Strict Level `2.0` Cap)
- `GET /api/domains/<domain_id>/quiz` → returns `quiz.json` payload for that domain including `schema_version` (`1` or `2`), `max_level: 2.0`, and `latest_submission`.
- `POST /api/domains/<domain_id>/quiz/submit` `{proposals: [{"skill_id", "proposed_level", "score"?, "safety_review_required"?}], approver_id?, approver_pin?, confirm_immediately?}`:
  - Hard-clamps every `proposed_level <= 2.0` (`{0.0, 0.5, 1.0, 1.5, 2.0}`) and preserves optional per-proposal `score` (e.g. `"3/3"`) and `safety_review_required` (`bool`) in `proposals_json`.
  - **Standard (Pending) Flow**: When `approver_id`/`approver_pin` and `confirm_immediately` are omitted, queues `"pending"` submission for review and returns `{"submission": ..., "confirmed": false}`.
  - **Inline Confirmation**: When `approver_id` + `approver_pin` are supplied (or `confirm_immediately: true` from an active Admin session), verifies PBKDF2 PIN **outside `DB_LOCK`** and confirms approver is an active Admin, then atomically records the submission as `status='reviewed'` AND inserts Admin endorsements for every proposal with `proposed_level > 0`, returning `{"submission": ..., "confirmed": true, "endorsed_count": N, "progress_summary": ...}`.
- `GET /api/admin/placements` → lists pending placement submissions with user name, domain name, and proposals (including `score` and `safety_review_required` when present).
- `POST /api/admin/placements/<id>/review` `{decisions: [{"skill_id", "approved_level"}]}` (`approved_level: 0` skips/rejects) → writes Admin endorsement events for approved items and marks submission `"reviewed"`. Learner-submitted proposals remain strictly hard-clamped to `<= 2.0`, while Managers/Admins may intentionally select a **Direct Override (`2.5–4.0`)** during review when they have already observed live mastery.

### Admin: Users, Backup, Audit & Rollbacks
- `GET /api/admin/backup` → Admin-only one-click backup download: takes a consistent live SQLite snapshot via `sqlite3.Connection.backup()` under `DB_LOCK`, bundles the DB plus local custom packs (if present) into a `.zip`, and returns `200 application/zip` with `Content-Disposition: attachment; filename="workcurriculum-backup-YYYYMMDD-HHMMSS.zip"` and `Cache-Control: no-store`
- `GET /api/admin/users` → all users (active + archived) + operational stats (`active_skill_count`, `endorsements_granted`, `pending_placements_count` — zero XP/level/rank or comparative mastery counts)
- `POST /api/admin/users` `{name, role, pin}` → creates user
- `PUT /api/admin/users/<id>` `{name?, role?, pin?}` → updates user (prevents demoting the last active Admin; invalidates sessions on PIN change or Admin demotion)
- `DELETE /api/admin/users/<id>` → soft-archives user (`archived_at`, preserving historical ledger; prevents archiving last active Admin or self)
- `POST /api/admin/users/<id>/restore` → restores an archived user back to active status
- `GET /api/admin/audit` `?approver_id=&learner_id=&skill_id=&include_revoked=1` → full endorsement ledger log + `revocation_batches`
- `POST /api/admin/rollbacks/preview` `{mode, target_approver_a, target_approver_b?, skill_id?, since_ts?, until_ts?}` → dry-run impact summary
- `POST /api/admin/rollbacks` `{mode?, target_approver_a?, target_approver_b?, skill_id?, since_ts?, until_ts?, reason, endorsement_ids?}` → commits rollback batch (by criteria or explicit `endorsement_ids`)
- `POST /api/admin/rollbacks/<batch_id>/undo` → reverses rollback batch

### Admin: Curriculum Customization & 3-Way GitHub Sync
- `GET /api/admin/curriculum` → all packs, domains, and skills including disabled & local overrides
- `PUT /api/admin/curriculum/override` `{entity_type, entity_id, pack_id, disabled?, override_data?}` → saves/clears local override or hide toggle
- `POST /api/admin/curriculum/custom-skill` `{domain_id, name, summary, skill_type?, unlock_rules, scale, resources?}` → creates a local team skill inside `packs/local-custom/`
- `POST /api/admin/packs/toggle` `{pack_id, disabled, cascade?}` → enables/disables an installed pack (honoring hard `requires`/`required_by` dependencies)
- `POST /api/admin/packs/remove` `{pack_id, cascade?}` → removes an installed pack from disk without touching learner endorsement history
- `GET /api/admin/sync/sources` → configured GitHub pack sources
- `POST /api/admin/sync/sources` `{pack_id, repo_url, branch, subpath}` → saves/updates GitHub repo source
- `POST /api/admin/sync/inspect-repo` `{repo_url, branch?, subpath?}` → inspects a public GitHub repo for installable packs and stages an install session
- `POST /api/admin/sync/install-packs` `{session_token, pack_ids}` → validates and installs selected packs (plus same-repo hard dependencies) from a staged inspect session
- `POST /api/admin/sync/check` `{pack_id}` (or `{repo_url, branch, subpath}`) → fetches GitHub zipball/files into temp staging, runs 3-way hash diff against `pack_sources.file_hashes_json` + `curriculum_overrides`, returns structured conflict report:
  ```json
  {
    "sync_token": "<id>",
    "pack_id": "core",
    "clean_updates": [...],
    "modified_conflicts": [{"entity_type","entity_id","name","local_data","upstream_data"}],
    "disabled_updates": [{"entity_type","entity_id","name","upstream_data"}],
    "new_items": [{"entity_type","entity_id","name","upstream_data"}],
    "removed_upstream": [...]
  }
  ```
- `POST /api/admin/sync/apply` `{sync_token, resolutions: {"<entity_type>:<entity_id>": "keep_mine"|"take_upstream"|"keep_disabled"|"enable_update"|"add"|"skip"}}` → applies clean updates + resolutions atomically and updates stored upstream hashes!

---

## 9. Frontend Module Contracts (`public/tree.js` & `public/print.js`)

### `public/tree.js` (Owned by `frontend-tree`)
Exported API imported by `public/app.js`:
```js
export function createSkillTree(containerEl, callbacks)
// callbacks: { onSelectSkill(skillId), onSelectDomain(domainId), onTakeQuiz(domainId), onToggleActive(skillId) }
// returns controller: { update(state, opts), focusDomain(domainId), resetView(), destroy() }
```
- Renders an interactive, responsive **RPG Skill Tree SVG** (pan/drag, wheel/pinch + `+/-` buttons, Fit-to-View button, Ring filter / Domain focus pills) using strictly CSS theme tokens (`var(--bg-canvas)`, `var(--bg-tile)`, `var(--accent)`, `var(--accent-fg)`, `var(--accent-text)`, `var(--text-primary)`, `var(--text-muted)`, `var(--border-color)`, `var(--success-color)`, `var(--warning-color)`, `var(--danger-color)`).
- **Frontier Horizon Progressive Map Disclosure (Default Mode)**:
  - Supports `"frontier"` (default for new users) and `"full"` view modes persisted in `localStorage` (`lc_tree_view_mode`) via an accessible `Frontier` / `Full Map` toggle pill (`>= 44px` height).
  - **Stable World Coordinates**: `computeConstellationLayout()` computes identical world positions in both modes so blooming a newly unlocked portal or toggling `Frontier ↔ Full Map` never jumps existing nodes.
  - **`"frontier"` Mode Visibility**: Renders unlocked skills (including `mastered` and `locked_suspended`) + 1-hop next skills inside unlocked domains (muted dashed silhouettes), hiding locked nodes `2+` hops deep. Locked Ring 2 domains (and locked Ring 3 domains once at least one Ring 2 domain unlocks) render as **collapsed single-emblem Domain Portals** (icon + short name + 1-line unlock teaser from `unmet_requirements[0]`) without internal locked skill nodes; on Day 1 (0 Ring 2 domains unlocked), Ring 3 renders as a soft outer horizon ring (*"Adulthood Domains Ahead"*).
  - **HUD & Roots Progress Crest**: In `"frontier"` mode, the domain quick-jump bar displays unlocked domains only (no padlock wall); when `state.ring_breadth["1"]` is present, renders a compact **Roots Progress Crest** pill (`Roots X/5` → accent-glowing `Roots Ready 5/5` when `roots_ready_2` is true).
- Distinct, immediately readable visual states:
  - **Locked**: subtle muted node + dashed prereq edges.
  - **Available / Unlocked (`0.0`)**: crisp outlined node with glow on hover (welcoming Day-1 starter highlight when `total_xp === 0`).
  - **In Progress (`0.5–2.5`)**: partial radial progress ring around node + numeric badge (`1.5`, `2.0`, etc.) + subtle indicator if marked **Working On**.
  - **Proficient (`3.0–3.5`)**: solid accent fill + crisp ring.
  - **Mastered (`4.0`)**: ornate double-ring / star halo (indicates peer-mentor status!).
  - **Suspended (`locked_suspended`)**: warning amber dashed ring + pause/lock emblem + preserved level badge (hover/click clearly explains *"Paused at Level X.X — re-verify prerequisite"*).
  - **Pending Peer (`1/2`)**: subtle half-filled endorsement pip so learners see they're one peer away!
- Hovering/selecting any node highlights its upstream prerequisites and downstream unlocks so the "web of life" feels alive and discoverable!

### `public/print.js` (Owned by `frontend-app`)
Exported API:
```js
export function printProficiencyScale(skill, domain, learnerName)
```
- Opens a CSP-safe `blob:` HTML printable Marzano 0.0–4.0 proficiency scale worksheet with `2.0`, `3.0`, `4.0` checklists, tightened derived half-step guide (`0.5`–`3.5`), compact **"Recommended Study Resources"** footer box when `skill.resources` is non-empty, learner name/date header, and physical **Peer 1 / Peer 2 / Guide / Mentor (Admin)** sign-off lines so teams can print and take it camping/hiking!
