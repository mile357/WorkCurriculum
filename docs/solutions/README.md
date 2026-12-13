# Solutions & Institutional Memory (`docs/solutions/`)

Short, high-signal notes capturing solved gotchas, invariants, and architectural lessons in **WorkCurriculum**.
Consult relevant notes before making cross-cutting changes, and add a new note whenever a non-obvious bug or subtle contract is resolved.

## Index

- [`ledger-lockout-and-override-contracts.md`](ledger-lockout-and-override-contracts.md) — Fixed-point conditional lockout & live derived recognition (note: legacy XP/PIN terms superseded by badges & PBKDF2 passwords), `override_data: null` vs omitted key clearing semantics, and strict CSP / cache-busting / `DB_LOCK` invariants.
- [`svg-viewport-flex-collapse.md`](svg-viewport-flex-collapse.md) — Preventing Chrome's 150px intrinsic `<svg>` height collapse inside flex layouts and keeping radial skill-tree spacing compact and readable on initial load.
- [`sqlcipher-export-and-proxy-hardening.md`](sqlcipher-export-and-proxy-hardening.md) — Preserving `PRAGMA user_version` across `sqlcipher_export`, unified `DB_*_ERRORS` tuples for `sqlcipher3`, container UID/tmpfs staging invariants, rightmost `X-Forwarded-For`, and early `send_error()` header guards.
- [`db-packs-namespace-and-perf-cache.md`](db-packs-namespace-and-perf-cache.md) — Owner-namespaced `ind-u{uid}-*` prefix checks (closing cross-user existence/squatting oracles), pre-catalog endorsement authz, filesystem override isolation from DB packs, `ring_breadth` exclusion of individual domains for cache soundness, and SVG `<g>` depth / URL hardening.

---

## Template for New Notes

```markdown
# <Short Descriptive Title>

- **Area**: <e.g., Data Model / Auth / Persistence / UI / Layout / Caching>
- **Key Files**: `<relative/path>`

## Symptom / Problem
What broke or could silently regress.

## Root Cause / Invariant
Why it happens and the exact rule to respect.

## Fix / Pattern to Follow
Concrete steps or code pattern to use going forward.
```
