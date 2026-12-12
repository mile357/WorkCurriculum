# DB-Stored Packs, Owner-Namespaced `ind-u{uid}-*` Oracles & Bounded Eval Cache

- **Area**: Authorization / Scoped Curricula / Caching / Validation
- **Key Files**: `lc_engine/db_packs.py`, `lc_engine/authz.py`, `lc_engine/ledger/endorsements.py`, `lc_engine/packs.py`, `lc_engine/graph.py`, `lc_engine/icons.py`, `lc_engine/perf_cache.py`, `builder/validate.py`

## Symptom / Problem
Subtle security and correctness hazards uncovered during Milestone 4 adversarial verification and 300-user scale benchmarking:
1. **Existence & Revision Oracles on `ind-*` Packs**: Querying `db_packs` or `catalog["skills"]` before verifying scope prefix ownership or caller relationship leaks whether another user's private individual track exists (`404` vs `403`, or returning foreign `current_revision`), and allowing arbitrary `ind-*` pack IDs without an owner namespace lets another team squat `ind-u<victim>-track` (DoSing `"Tailor for {Name}"`).
2. **Unfiltered `curriculum_assignments` & Filesystem Override Sabotage**: Returning raw `curriculum_assignments` rows in `get_db_pack()` leaks other teams' assignments to pure `can_author_curricula` users; allowing `save_override()` to write `disabled=1` rows for `ind-*` or DB-pack IDs lets a curriculum author silently hide any employee's private track.
3. **Peer Graph Evaluation Divergence (`has_core_pack=False`)**: When no filesystem pack has `pack_id == "core"`, `ring_breadth` with `core_only=True` fell back to selecting all Ring-N domains — including the subject's `individual` pack domains — causing `eval_peer_graph_cached()` (which strips individual domains) to diverge from `evaluate_learner_graph()`.
4. **SVG `<g>` Nesting DoS & URL/Validator Drift**: Deeply nested `<g>` elements (`~2,000` levels in `<14 KB`) triggered `RecursionError` (HTTP `500`), and `builder/validate.py` drifted from `lc_engine/graph.py` on `WC_INTERNAL_RESOURCE_HOSTS` resource types (`runbook`/`sandbox`/`internal`), URL userinfo/control characters, and `work_context` length caps.

## Root Cause / Invariant
- **Owner-Namespaced Individual Pack Prefix**: Every `scope == 'individual'` DB pack ID MUST start with `f"ind-u{owner_user_id}-"` (checked *before* any `db_packs` lookup in both `create_db_pack()` and `validate_and_import_bundle()`). Non-Super-Admin callers probing unauthorized or missing `ind-*` packs or assignments always receive a uniform `403 ForbiddenError`.
- **Pre-Catalog Endorsement Authz**: `POST /api/endorsements` / `grant_endorsement()` must verify caller relationship (`line`, `guide`, or active pending `signoff_request`, rejecting `ind-*` for non-line/non-admin) *before* looking up `skill_id` in the target's `catalog_for()` so unauthorized callers never get a `404` vs `403` skill existence oracle.
- **Strict Separation Between Filesystem Overrides and DB Packs**: `packs.save_override()` rejects `ind-*` and DB-pack entity/pack IDs and validates the entity's owning filesystem pack; `db_packs.catalog_for()` never applies filesystem `curriculum_overrides` disabled sets to DB-pack entities.
- **Individual Domains Excluded from Unscoped `ring_breadth`**: `graph._select_ring_domains()` excludes `is_individual` / `ind-*` domains whenever `target_pack is None`, and `perf_cache._rule_has_unscoped_ring_breadth()` checks `has_core_pack` so `eval_peer_graph_cached()` is provably identical to `evaluate_learner_graph()`.
- **Bounded, Isolated Caches**: `lc_engine/perf_cache.py` keys caches by DB file identity (or monotonic `:memory:` connection ID, evicted on `close()`), returns fresh `json.loads` copies (`TrackedCatalogDict` with `MappingProxyType` metadata), and bumps explicit generation counters on every mutation.
- **SVG Depth & URL Hygiene**: Both `lc_engine/icons.py` and `builder/validate.py` cap `<g>` nesting at `MAX_SVG_GROUP_DEPTH = 32`, reject URL userinfo (`username`/`password`) and ASCII control chars (`[\x00-\x1f\x7f]`), and enforce `WC_INTERNAL_RESOURCE_HOSTS` uniformly across `{"internal", "runbook", "sandbox"}`.

## Fix / Pattern to Follow
- Always run scope/owner prefix validation and central `authz` checks *before* reading subject-scoped DB rows or loading `catalog_for(conn, subject_id)`.
- Route all `curriculum_assignments` reads through `_filter_visible_assignments(conn, viewer, rows)`.
- Keep `builder/validate.py` and `lc_engine/graph.py` schema rules locked together and covered by regression tests in `tests/test_m4_db_packs_and_epa.py`, `tests/test_authz_matrix.py`, `tests/test_scale_benchmark.py`, and `builder/tests/test_builder_standalone.py`.
