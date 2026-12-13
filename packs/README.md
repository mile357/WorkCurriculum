# WorkCurriculum Pack Authoring Guide

Curriculum packs are self-contained, drop-in JSON folders discovered automatically by `lc_engine/packs.py` — or packaged into single-file JSON bundles via [`builder/`](../builder/README.md) (`WorkCurriculumBuilder`) and stored encrypted inside SQLCipher (`db_packs`). Adding or updating a pack requires **zero edits** to core server or UI code.

> **Authoring a new workplace or individual team track?** Use [`builder/README.md`](../builder/README.md) (`WorkCurriculumBuilder`) for the AI-agent-first authoring flow, JSON Schemas, workplace Method I linter (`validate.py --strict`), and encrypted DB bundle exporter (`export_bundle.py`). This guide documents the underlying on-disk pack format used in `packs/` (and `WC_PACKS_CORE_DIR` / `WC_PACKS_LOCAL_DIR`).

---

## 1. Folder Structure

```text
packs/
└── <pack-id>/
    ├── pack.json
    ├── icons/                         # Optional: custom SVG badge emblems (*.svg)
    │   ├── <icon-name>.svg
    │   └── <domain-id>.svg
    └── domains/
        └── <domain-id>/
            ├── domain.json
            ├── quiz.json              # Optional (recommended): placement check
            └── skills/
                └── <skill-slug>.json  # One JSON file per skill
```

- Every `<skill-slug>.json` file uses `id: "<domain-id>.<skill-slug>"` (e.g., `cooking-nutrition.knife-skills` in `skills/knife-skills.json`).
- **Custom team skills** created via the Admin UI are written automatically to `packs/local-custom/domains/<domain-id>/skills/<slug>.json`. That folder can add skills to an existing domain without duplicating `domain.json`.

---

## 2. File Schemas

### `pack.json`
```json
{
  "id": "my-community-pack",
  "name": "Backcountry & Homesteading",
  "version": "1.0.0",
  "description": "Extension pack adding water safety and homesteading skills.",
  "tree_id": "life-curriculum",
  "tree_name": "Life Curriculum",
  "tree_description": "Optional summary displayed in the Learner '+ Tree' / 'Manage Trees' picker (falls back to 'description').",
  "author": "Community Name",
  "source_repo": "https://github.com/org/my-community-pack",
  "source_branch": "main",
  "source_path": ""
}
```
- Packs sharing a `tree_id` (or hard `requires` link) belong to the same skill tree; soft `recommends` links never fuse distinct trees together. Learners control which installed independent trees appear on their workspace via `+ Tree` / `Manage Trees`.

### `domain.json`
```json
{
  "id": "backcountry-aquatics",
  "name": "Backcountry Aquatics",
  "short_name": "Aquatics",
  "ring": 2,
  "order": 15,
  "icon": "compass",
  "accent_hint": "#00ABA9",
  "description": "Cold-water safety, paddling, and river crossings.",
  "unlock_rules": {
    "all_of": [
      { "type": "skill_min", "skill_id": "outdoors-wilderness.leave-no-trace", "min_level": 2.0 },
      { "type": "skill_min", "skill_id": "movement-body-health.water-pool-safety", "min_level": 2.0 }
    ]
  }
}
```
- `ring`: Positive integer (`1`–`20`; e.g., `1` for Foundations, `2` for Applied/Craft, `3` for Independence, `4+` for additional custom tiers). Custom ring titles can be defined via `ring_titles` in `pack.json`.

### `skills/<skill-slug>.json`
Author **only** levels `"2.0"`, `"3.0"`, and `"4.0"`. The engine derives all half-step levels (`0.0`–`4.0`) uniformly. See [`resources/02-proficiency-scale-guide.md`](../resources/02-proficiency-scale-guide.md) and [`resources/03-quiz-and-resources-guide.md`](../resources/03-quiz-and-resources-guide.md) for full editorial and source-vetting rules.

```json
{
  "id": "backcountry-aquatics.cold-water-safety",
  "domain_id": "backcountry-aquatics",
  "name": "Cold-Water Survival & Rescue",
  "summary": "Recognize cold-shock hazards and execute safe shore-based water rescues.",
  "order": 1,
  "skill_type": "capability",
  "unlock_rules": null,
  "scale": {
    "2.0": {
      "label": "Foundational Knowledge",
      "criteria": [
        "Explains cold-shock response, hypothermia stages, and why swimming to shore can be fatal.",
        "Describes the Reach-Throw-Row-Go rescue sequence."
      ]
    },
    "3.0": {
      "label": "Independent Mastery (Target)",
      "criteria": [
        "Demonstrates accurate throw-bag tosses to a moving target from shore with zero safety violations.",
        "Selects and properly fits PFDs and cold-water layers before launch."
      ]
    },
    "4.0": {
      "label": "Above & Beyond (Complete at least one)",
      "criteria": [
        "Adapts a shore-based rescue plan for moving current or limited visibility while maintaining team safety.",
        "Coaches a beginner through safe throw-bag technique using Active Listening and constructive feedback."
      ]
    }
  },
  "resources": [
    {
      "title": "Cold Water Safety",
      "type": "guide",
      "author_or_source": "National Center for Cold Water Safety",
      "url": "https://www.coldwatersafety.org/",
      "age_band": "12-18",
      "covers_levels": ["2.0", "3.0"],
      "duration_or_scope": "10 min read",
      "co_review_recommended": false,
      "notes": "Clear, science-backed breakdown of cold-shock stages and survival priorities."
    }
  ]
}
```
- **`skill_type`** (optional, default `"capability"`): `"capability"` (Type A single-session demonstration), `"work_activity"` (EPA-aligned applied work with non-empty swappable `work_context[]` surfaced from `2.0` onward and bounded ≤ 1–2 week `3.0` criteria), or `"habit"` (Type B bounded cadence/habit experiment). Ring 1 Day-1 root skills (`unlock_rules` empty) MUST NOT be `"habit"`.
- **`work_context`** (optional, default `[]`; required non-empty on workplace `work_activity` skills): Up to 20 swappable applied-work context strings (max 240 chars each; zero hardcoded ticket IDs or due dates).
- **`peer_mentorable`** (optional boolean, default `true` on shared packs): Forced to `false` on private `individual` (`ind-*`) tracks.
- **`experience_level`** (optional): `"foundational" | "practitioner" | "senior" | "all-levels"`.
- **`resources`** (optional, default `[]`): Verified learning resources (`type`: `"book" | "video" | "guide" | "interactive" | "runbook" | "sandbox" | "internal"`, `experience_level`: `"foundational" | "practitioner" | "senior" | "all-levels"` or legacy `age_band`: `"8-12" | "12-18" | "all-ages"`, `covers_levels`: non-empty subset of `["2.0", "3.0", "4.0"]`, required strings `title`, `author_or_source`, `duration_or_scope`, `notes`; `url` optional on `book`/`runbook`/`sandbox`/`internal`, required `https://` on `video`/`guide`/`interactive`, and any non-empty `url` MUST start with `https://` — internal/runbook/sandbox URLs are checked against `WC_INTERNAL_RESOURCE_HOSTS` when configured; optional `isbn` and `co_review_recommended`). **Zero hallucinated titles or unverified URLs.**

### `quiz.json` (Optional Fast-Forward Knowledge Check — Schema v2, Strictly Capped at `2.0`)
- Knowledge Checks are **objective, criterion-referenced checks of Level `2.0` ONLY** (`0.0`–`2.0`; NEVER `3.0` or `4.0`, since `3.0` requires real-world demonstration or applied work entrustment).
- Schema v2 (`schema_version: 2`, `max_level: 2.0`) organizes items by `skill_checks` (100% enabled domain skills by default, or an enabled subset when `"partial_coverage": true` is set; 3–4 items/skill with 4 required when `scale["2.0"].criteria` has 4 bullets, every `criterion_index` covered, 3–4 non-unsure options + 1 `"is_unsure": true` option, exactly 1 `"correct": true` option, 1-sentence `explanation`, optional `"critical_safety": true` capping missed safety/risk-critical skills at `1.0`).
- Legacy v1 (`questions` array) remains readable during migration (hard-clamped to `<= 2.0`), and `scripts/validate_packs.py --strict-v2` enforces v2 across all packs.

```json
{
  "schema_version": 2,
  "domain_id": "backcountry-aquatics",
  "title": "Backcountry Aquatics — Fast-Forward Check",
  "description": "See which Level 2.0 foundations you already know so you can jump straight to hands-on 3.0 practice!",
  "max_level": 2.0,
  "skill_checks": [
    {
      "skill_id": "backcountry-aquatics.cold-water-safety",
      "questions": [
        {
          "id": "cold-water-q1",
          "criterion_index": 0,
          "critical_safety": true,
          "prompt": "Someone falls unexpectedly into icy lake water. What is the immediate first danger in the first 60 seconds?",
          "options": [
            { "id": "a", "label": "Immediate deep hypothermia", "correct": false },
            { "id": "b", "label": "Cold-shock gasp reflex and rapid breathing", "correct": true },
            { "id": "c", "label": "Leg cramps from swimming too slowly", "correct": false },
            { "id": "u", "label": "I'm not sure yet", "correct": false, "is_unsure": true }
          ],
          "explanation": "Cold-shock gasp happens in seconds—keeping your airway above water and controlling breathing comes before anything else."
        }
      ]
    }
  ]
}
```

---

## 3. Custom Pack Badges (`icons/*.svg`)

Packs can ship their own custom badge emblems by placing `.svg` files inside `packs/<pack-id>/icons/`. WorkCurriculum automatically parses and sanitizes each SVG into safe vector geometry and renders it inside the standard Field Atlas / Star Chart circular medal—so custom badges automatically inherit Light/Dark themes, `preview` (2.0) / `solid` (3.0) / `gold` (4.0) styling, and Domain compass rings.

### Naming & Auto-Matching
Filenames must use lowercase letters, digits, `.`, `_`, or `-` (e.g., `kayak.svg`, `cold-water-safety.svg`, `backcountry-aquatics.svg`).

Icons are resolved in this order:
- **For a skill**:
  1. Explicit `"badge_icon": "kayak"` in `<skill-slug>.json` → matches `icons/kayak.svg`
  2. Auto-match `icons/<domain-id>.<skill-slug>.svg` or `icons/<skill-slug>.svg`
  3. Built-in emblem or domain icon fallback
- **For a domain**:
  1. Explicit `"badge_icon": "kayak"` or `"icon": "kayak"` in `domain.json` → matches `icons/kayak.svg`
  2. Auto-match `icons/<domain-id>.svg`
  3. Built-in domain emblem or icon-name fallback

### Authoring Guidelines & Security Limits
- **Design**: Standard `24×24` single-color line-art SVGs (such as Lucide, Tabler, Heroicons, Figma, or Inkscape exports) look sharpest. Any positive `viewBox` is scaled and centered automatically, and filled monochrome icons (`stroke="none"` with a non-none `fill`) are also supported.
- **Allowed vector elements**: `<path>`, `<circle>`, `<ellipse>`, `<rect>`, `<line>`, `<polyline>`, `<polygon>`, and `<g>` containers (up to `64` shapes and `64 KB` per file).
- **Disallowed**: `<script>`, `<foreignObject>`, `<style>`, `<image>`, `<use>`, `<a>`, `on*` event attributes, `href`/`xlink:href`, and `<!DOCTYPE>`/`<!ENTITY>` declarations. Invalid or unsafe SVGs are flagged by `scripts/validate_packs.py`.
- **GitHub Sync**: When outbound pack sync is enabled (`WC_ALLOW_PACK_SYNC=1`) and a pack is installed or synced from GitHub (**Team → Curriculum & Sync**), `icons/*.svg` files are automatically downloaded, validated, and kept in sync alongside your JSON files. See [`packs/example-extension/icons/kayak.svg`](example-extension/icons/kayak.svg) for a minimal working example.

---

## 4. Composable `unlock_rules`

`unlock_rules` may be `null` (unlocked immediately when parent domain is unlocked) or any recursive combination of:
- `{"all_of": [ ...rules ]}` — every child rule must pass
- `{"any_of": [ ...rules ]}` — at least one child rule must pass
- `{"type": "skill_min", "skill_id": "<domain>.<slug>", "min_level": 3.0}`
- `{"type": "domain_count", "domain_id": "<domain>", "min_level": 2.0, "count": 3}`
- `{"type": "domain_unlocked", "domain_id": "<domain>"}`
- `{"type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 2, "pack_id": "life-ring-1", "soft": true}` — passes iff every enabled domain in `ring` matching `pack_id` (or `pack_id == "core"` when legacy `core_only: true` is used with a `core` pack) has at least `count_per_domain` enabled skills at `>= min_level`.
- Optional `"soft": true` on any leaf rule (`skill_min`, `domain_count`, `domain_unlocked`, `ring_breadth`) allows cross-pack references to degrade gracefully if the referenced pack is not installed (so standalone ring packs never fail validation or stay permanently locked).

> Note: If an Admin disables a prerequisite skill or domain in SQLite overrides, `skill_min` automatically treats that prerequisite as satisfied and `domain_count`/`ring_breadth` ignore disabled items so hiding one item never bricks downstream branches. Targeting an explicit `pack_id` (such as `"life-ring-1"`) or `core_only: true` ensures adding optional extension packs never unexpectedly re-locks Ring 3 breadth checkpoints.

---

## 5. Local Validation & GitHub Sync

Validate all packs before sharing or opening a PR:

```bash
python3 scripts/validate_packs.py
# Enforce Schema v2 quizzes across all packs (Phase 4+ standard):
python3 scripts/validate_packs.py --strict-v2
```

When outbound pack sync is enabled (`WC_ALLOW_PACK_SYNC=1`; disabled by default in hardened Docker deployments), syncing upstream packs from GitHub (**Team → Curriculum & Sync**) performs a 3-way hash merge against `curriculum_overrides` and `pack_sources.file_hashes_json`:
- Unmodified upstream updates apply cleanly.
- Locally edited or disabled items never get silently overwritten — conflicts surface side-by-side (`keep_mine` / `take_upstream` / `keep_disabled` / `enable_update`).
