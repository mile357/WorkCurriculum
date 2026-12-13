# Ledger Conditional Lockout, Override Clearing, and CSP/Locking Invariants

> **Historical terminology note**: The append-only lockout, `override_data: null` clearing, CSP, cache-busting, and PBKDF2-outside-`DB_LOCK` invariants below remain active in WorkCurriculum; legacy mentions of XP, Character Levels, and Guide PINs have since been superseded by non-fungible Skill/Domain Badges (`lc_engine/ledger/`) and NIST SP 800-63B-4 passwords + OIDC (`lc_engine/identity/`).

- **Area**: Data Model / Ledger / Persistence / Security & Caching
- **Key Files**: `lc_engine/graph.py`, `lc_engine/ledger.py`, `lc_engine/packs.py`, `lc_engine/auth.py`, `server.py`, `public/print.js`, `public/theme-boot.js`, `public/theme-engine.js`, `public/index.html`

---

## 1. Fixed-Point Conditional Lockout & Uniform Derived XP

### Symptom / Problem
When an Admin rolls back or revokes an upstream prerequisite endorsement, two failure modes arise if state is stored as mutable counters or flat booleans:
1. Destructively deleting downstream endorsements erases legitimate learner work if the rollback is later undone or the prerequisite is re-verified.
2. Storing mutable XP totals causes drift, double-counting across endorsement upgrades/rollbacks, or continued peer-mentor authority (`4.0`) on skills whose prerequisites are no longer met.

### Root Cause / Invariant
- `endorsements` is strictly append-only (soft-revoked via `revoked_by_batch_id`).
- `evaluate_learner_graph()` (`lc_engine/graph.py`) runs a monotonic fixed-point pass over domains and skills using `unlock_rules` (`all_of`, `any_of`, `skill_min`, `domain_count`, `domain_unlocked`). When a skill's prerequisites fail while `achieved_level > 0.0`, its status becomes `"locked_suspended"` and `effective_level` drops to `0.0` while `achieved_level` remains preserved in the ledger.
- Note: Disabled prerequisite skills (`curriculum_overrides.disabled = 1`) satisfy `skill_min` automatically so hiding one skill never bricks downstream branches.
- `lc_engine/ledger.py` computes RPG XP (`XP_BY_LEVEL_X2`), character level, and peer-mentor eligibility (`_skill_is_unlocked_l4`) strictly from live `effective_level` — never from stored XP counters.

### Fix / Pattern to Follow
- Never mutate or delete historical endorsement rows on prerequisite rollback; always pass `achieved_levels` through `evaluate_learner_graph()` and read `effective_level` for XP, domain stats, and Level-4 peer authorization.

---

## 2. Explicit `override_data: null` vs Omitted Key Clearing Semantics

### Symptom / Problem
`save_override()` (`lc_engine/packs.py`) intentionally interprets `override_data=None` as *"preserve existing `override_json`"* so toggling `disabled=True`/`False` does not accidentally erase custom title/criteria edits. However, when a client calls `PUT /api/admin/curriculum/override` with explicit JSON `{"override_data": null, "disabled": false}` to reset a local override back to pack defaults, `body.get("override_data")` evaluates to Python `None` and silently preserves the old override.

### Root Cause / Invariant
- `server.py` must distinguish between an **omitted** `"override_data"` key (partial update, e.g., hide/unhide toggle) and an **explicitly `null` or `{}`** `"override_data"` key (clear custom edits).
- In `save_override()`, passing `override_data={}` clears `override_json` to `NULL` and deletes the `curriculum_overrides` row when `disabled == 0`.

### Fix / Pattern to Follow
In `server.py` (`PUT /api/admin/curriculum/override`):
```python
override_data = (
    {}
    if ("override_data" in body and body["override_data"] is None)
    else body.get("override_data")
)
```
Frontend reset actions may send either `override_data: {}` or `override_data: null`, while hide/unhide toggles omit `override_data` entirely.

---

## 3. Strict CSP (`script-src 'self'`), `?v=1` Cache-Busting Parity, and PBKDF2 Outside `DB_LOCK`

### Symptom / Problem
- Inline `<script>` tags, `onclick=` handlers, or inline print scripts inside `blob:` tabs are blocked under `Content-Security-Policy: default-src 'self'; script-src 'self'`.
- Mismatched `?v=N` cache-busting suffixes between `public/index.html`, `public/theme-boot.js`, and `public/theme-engine.js` cause stale cached CSS/JS across updates.
- Running `120,000`-iteration PBKDF2 PIN hashing while holding `DB_LOCK` blocks concurrent SQLite readers/writers on multi-device family kiosks.

### Root Cause / Invariant
- All HTML/JS files keep zero inline `<script>` or `on*=` attributes. `public/print.js` (`printProficiencyScale`) generates a script-free `blob:` HTML worksheet and triggers `opened.print()` from the opener's `load` event listener (falling back to `#printFallbackRoot` + `window.print()` if popups are blocked).
- Static asset URLs in `public/index.html`, `public/theme-boot.js`, and `public/theme-engine.js` (`ASSET_VERSION = "1"`) share `?v=1`, and all `/api/*` responses include `Cache-Control: no-store`.
- `hash_pin()` and `verify_pin()` in `lc_engine/auth.py` execute CPU-intensive PBKDF2 work outside `DB_LOCK`, acquiring `DB_LOCK` only for fast SQLite reads/writes.

### Fix / Pattern to Follow
- Bump `?v=N` consistently across `public/index.html`, `public/theme-boot.js`, and `ASSET_VERSION` in `public/theme-engine.js` whenever static assets change.
- Keep all cryptographic hashing outside `DB_LOCK`, and attach event handlers exclusively via `addEventListener` in ES modules.
