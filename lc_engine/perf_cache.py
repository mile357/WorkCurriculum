"""Thread-safe, invalidation-safe bounded LRU caches for catalogs and graph evaluations.

Security & correctness invariants:
1. All DB-scoped caches are keyed by a collision-free `db_identity` (resolved DB file
   path or per-connection unique ID for `:memory:` DBs) plus explicit generation counters.
   Different DB files or connections NEVER share cached DB state.
2. Per-subject catalogs (`catalog_for`) are always keyed by `subject_id` and a live DB
   pack header signature (`(pack_id, revision, disabled, updated_at)`), so User A's
   `individual` pack can never leak into User B's catalog.
3. Graph evaluation caching is a pure function of `(eval_sig, achieved_levels_tuple)`.
   Any endorsement grant, rollback, undo, or catalog change changes the key immediately.
4. Public catalog & evaluation return values are fresh isolated copies so a caller
   mutating a returned dict can never poison cached state. Internal read-only callers
   may explicitly pass `read_only=True` for graph evaluations.
5. Every cache is strictly size-bounded (LRU eviction) so container memory stays flat.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import threading
import types
from collections import OrderedDict
from typing import Any, Dict, FrozenSet, Generic, Mapping, Optional, Tuple, TypeVar

from lc_engine.db import DB_ERRORS

_K = TypeVar("_K")
_V = TypeVar("_V")

MAX_BASE_CATALOG_ENTRIES = 64
MAX_SUBJECT_CATALOG_ENTRIES = 512
MAX_GRAPH_EVAL_ENTRIES = 1024

_LOCK = threading.RLock()
_CONN_UID_SEQ = itertools.count(1)
_GLOBAL_EPOCH = 0

# Per-db_key generation counters: (catalog_gen, org_gen, endorsements_gen)
_CATALOG_GEN: Dict[str, int] = {}
_ORG_GEN: Dict[str, int] = {}
_ENDORSEMENTS_GEN: Dict[str, int] = {}


class _BoundedLRU(Generic[_K, _V]):
    """Minimal thread-safe bounded LRU cache backed by OrderedDict."""

    def __init__(self, max_entries: int) -> None:
        self._max_entries = max(1, int(max_entries))
        self._data: "OrderedDict[_K, _V]" = OrderedDict()
        self._lock = threading.RLock()
        self.hits = 0
        self.misses = 0

    def get(self, key: _K) -> Optional[_V]:
        with self._lock:
            val = self._data.get(key)
            if val is None:
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return val

    def put(self, key: _K, value: _V) -> None:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
            self._data[key] = value
            while len(self._data) > self._max_entries:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def evict_matching(self, predicate: Any) -> int:
        removed = 0
        with self._lock:
            to_remove = [k for k in self._data.keys() if predicate(k)]
            for k in to_remove:
                self._data.pop(k, None)
                removed += 1
        return removed

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {
                "size": len(self._data),
                "max": self._max_entries,
                "hits": self.hits,
                "misses": self.misses,
            }


_BASE_CATALOG_LRU: _BoundedLRU[Tuple[Any, ...], Dict[str, Any]] = _BoundedLRU(
    MAX_BASE_CATALOG_ENTRIES
)
_SUBJECT_CATALOG_LRU: _BoundedLRU[Tuple[Any, ...], Dict[str, Any]] = _BoundedLRU(
    MAX_SUBJECT_CATALOG_ENTRIES
)
_GRAPH_EVAL_LRU: _BoundedLRU[Tuple[str, Tuple[Tuple[str, float], ...]], Dict[str, Any]] = (
    _BoundedLRU(MAX_GRAPH_EVAL_ENTRIES)
)


class TrackedCatalogDict(dict):
    """Standard `dict` subclass carrying non-enumerable precomputed cache metadata.

    Behaves identically to a plain `dict` for JSON serialization, iteration, keys, and
    equality. Any top-level mutation clears cached metadata so callers that mutate a
    returned catalog in place never hit a stale evaluation signature.
    """

    __slots__ = (
        "_eval_sig",
        "_skill_hashes",
        "_quiz_covered",
        "_peer_eval_sig",
        "_peer_eval_catalog",
    )

    def __init__(
        self,
        data: Mapping[str, Any],
        *,
        eval_sig: Optional[str] = None,
        skill_hashes: Optional[Mapping[str, str]] = None,
        quiz_covered: Optional[Mapping[str, FrozenSet[str]]] = None,
        peer_eval_sig: Optional[str] = None,
        peer_eval_catalog: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(data)
        self._eval_sig: Optional[str] = eval_sig
        self._skill_hashes: Optional[Mapping[str, str]] = skill_hashes
        self._quiz_covered: Optional[Mapping[str, FrozenSet[str]]] = quiz_covered
        self._peer_eval_sig: Optional[str] = peer_eval_sig
        self._peer_eval_catalog: Optional[Dict[str, Any]] = peer_eval_catalog

    def _invalidate_meta(self) -> None:
        self._eval_sig = None
        self._skill_hashes = None
        self._quiz_covered = None
        self._peer_eval_sig = None
        self._peer_eval_catalog = None

    def __setitem__(self, key: Any, value: Any) -> None:
        self._invalidate_meta()
        super().__setitem__(key, value)

    def __delitem__(self, key: Any) -> None:
        self._invalidate_meta()
        super().__delitem__(key)

    def clear(self) -> None:
        self._invalidate_meta()
        super().clear()

    def pop(self, *args: Any) -> Any:
        self._invalidate_meta()
        return super().pop(*args)

    def popitem(self) -> Tuple[Any, Any]:
        self._invalidate_meta()
        return super().popitem()

    def setdefault(self, key: Any, default: Any = None) -> Any:
        if key not in self:
            self._invalidate_meta()
        return super().setdefault(key, default)

    def update(self, *args: Any, **kwargs: Any) -> None:
        self._invalidate_meta()
        super().update(*args, **kwargs)

    def __copy__(self) -> Dict[str, Any]:
        return dict(self)

    def __deepcopy__(self, memo: Dict[int, Any]) -> Dict[str, Any]:
        import copy

        out: Dict[str, Any] = {}
        memo[id(self)] = out
        for k, v in self.items():
            out[copy.deepcopy(k, memo)] = copy.deepcopy(v, memo)
        return out


def next_conn_uid() -> int:
    """Return a globally unique monotonic connection ID."""
    return next(_CONN_UID_SEQ)


def compute_db_key(path_str: Optional[str], conn_uid: Optional[int] = None) -> str:
    """Compute a collision-free DB identity string from path or connection UID."""
    if path_str and path_str != ":memory:" and not str(path_str).startswith("file::memory:"):
        try:
            resolved = os.path.realpath(str(path_str))
        except OSError:
            resolved = str(path_str)
        return f"file:{resolved}"
    uid = conn_uid if conn_uid is not None else next_conn_uid()
    return f"mem:{uid}"


def get_db_identity(conn: Any) -> str:
    """Return a collision-free cache namespace key for `conn`."""
    if conn is None:
        return "none"
    cached = getattr(conn, "_wc_db_key", None)
    if isinstance(cached, str) and cached:
        return cached
    try:
        rows = conn.execute("PRAGMA database_list").fetchall()
        for row in rows:
            if row[1] == "main":
                fpath = row[2] or ""
                if fpath:
                    return compute_db_key(fpath)
                break
    except DB_ERRORS:
        pass
    return f"mem_raw:{id(conn)}"


def get_catalog_gen(conn: Any) -> Tuple[int, int]:
    """Return `(global_epoch, db_catalog_gen)` for `conn`."""
    db_key = get_db_identity(conn)
    with _LOCK:
        return (_GLOBAL_EPOCH, _CATALOG_GEN.get(db_key, 0))


def get_org_gen(conn: Any) -> Tuple[int, int]:
    """Return `(global_epoch, db_org_gen)` for `conn`."""
    db_key = get_db_identity(conn)
    with _LOCK:
        return (_GLOBAL_EPOCH, _ORG_GEN.get(db_key, 0))


def get_endorsements_gen(conn: Any) -> Tuple[int, int]:
    """Return `(global_epoch, db_endorsements_gen)` for `conn`."""
    db_key = get_db_identity(conn)
    with _LOCK:
        return (_GLOBAL_EPOCH, _ENDORSEMENTS_GEN.get(db_key, 0))


def bump_catalog(conn: Any = None) -> None:
    """Invalidate cached filesystem & DB catalogs for `conn` (or globally if None)."""
    global _GLOBAL_EPOCH
    with _LOCK:
        if conn is None:
            _GLOBAL_EPOCH += 1
            return
        db_key = get_db_identity(conn)
        _CATALOG_GEN[db_key] = _CATALOG_GEN.get(db_key, 0) + 1


def bump_org(conn: Any = None) -> None:
    """Invalidate org-dependent and catalog-assignment caches for `conn`."""
    global _GLOBAL_EPOCH
    with _LOCK:
        if conn is None:
            _GLOBAL_EPOCH += 1
            return
        db_key = get_db_identity(conn)
        _ORG_GEN[db_key] = _ORG_GEN.get(db_key, 0) + 1
        _CATALOG_GEN[db_key] = _CATALOG_GEN.get(db_key, 0) + 1


def bump_endorsements(conn: Any = None) -> None:
    """Bump endorsement generation counter for `conn`."""
    global _GLOBAL_EPOCH
    with _LOCK:
        if conn is None:
            _GLOBAL_EPOCH += 1
            return
        db_key = get_db_identity(conn)
        _ENDORSEMENTS_GEN[db_key] = _ENDORSEMENTS_GEN.get(db_key, 0) + 1


def evict_connection(conn: Any) -> None:
    """Evict cached entries for a closing `:memory:` connection to keep memory bounded."""
    db_key = getattr(conn, "_wc_db_key", None)
    if not isinstance(db_key, str) or not db_key.startswith("mem:"):
        return
    with _LOCK:
        _CATALOG_GEN.pop(db_key, None)
        _ORG_GEN.pop(db_key, None)
        _ENDORSEMENTS_GEN.pop(db_key, None)
    _BASE_CATALOG_LRU.evict_matching(lambda k: len(k) > 0 and k[0] == db_key)
    _SUBJECT_CATALOG_LRU.evict_matching(lambda k: len(k) > 0 and k[0] == db_key)


def clear_caches() -> None:
    """Clear all in-memory performance caches and advance the global invalidation epoch."""
    global _GLOBAL_EPOCH
    with _LOCK:
        _GLOBAL_EPOCH += 1
        _CATALOG_GEN.clear()
        _ORG_GEN.clear()
        _ENDORSEMENTS_GEN.clear()
    _BASE_CATALOG_LRU.clear()
    _SUBJECT_CATALOG_LRU.clear()
    _GRAPH_EVAL_LRU.clear()


def compute_catalog_eval_sig(catalog: Mapping[str, Any]) -> str:
    """Compute a deterministic SHA-256 signature over all graph-evaluation-relevant fields."""
    domains_in = catalog.get("domains") or {}
    skills_in = catalog.get("skills") or {}
    trees_in = catalog.get("trees") or []

    canonical = {
        "domains": [
            (
                did,
                dom.get("name"),
                dom.get("ring"),
                dom.get("order"),
                dom.get("pack_id"),
                bool(dom.get("disabled", False)),
                dom.get("unlock_rules"),
            )
            for did, dom in sorted(domains_in.items())
        ],
        "skills": [
            (
                sid,
                sk.get("name"),
                sk.get("domain_id"),
                bool(sk.get("disabled", False)),
                sk.get("unlock_rules"),
            )
            for sid, sk in sorted(skills_in.items())
        ],
        "trees": [
            (str(t.get("id") or ""), list(t.get("domain_ids") or ()))
            for t in trees_in
            if isinstance(t, Mapping)
        ],
        "disabled_domain_ids": sorted(catalog.get("disabled_domain_ids") or ()),
        "disabled_skill_ids": sorted(catalog.get("disabled_skill_ids") or ()),
    }
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _rule_has_unscoped_ring_breadth(
    rule: Any, depth: int = 0, *, has_core_pack: bool = True
) -> bool:
    """Return True if rule contains a ring_breadth that could diverge when stripping individual packs."""
    if depth > 32 or not isinstance(rule, Mapping):
        return False
    if "all_of" in rule and isinstance(rule["all_of"], list):
        return any(
            _rule_has_unscoped_ring_breadth(c, depth + 1, has_core_pack=has_core_pack)
            for c in rule["all_of"]
        )
    if "any_of" in rule and isinstance(rule["any_of"], list):
        return any(
            _rule_has_unscoped_ring_breadth(c, depth + 1, has_core_pack=has_core_pack)
            for c in rule["any_of"]
        )
    if rule.get("type") == "ring_breadth":
        core_only = rule.get("core_only", True)
        if core_only is None:
            core_only = True
        pack_id = rule.get("pack_id")
        has_pack = isinstance(pack_id, str) and bool(pack_id.strip())
        if has_pack and str(pack_id).strip().startswith("ind-"):
            return True
        if not has_pack and (not bool(core_only) or not has_core_pack):
            return True
    return False


def _build_peer_eval_projection(
    catalog: Mapping[str, Any],
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Return `(peer_eval_sig, peer_eval_catalog)` stripping individual packs when provably equivalent.

    Peer mentors (`cid != subject_id`) never own `subject_id`'s `individual` packs and
    individual skills are never `peer_mentorable`. As long as no non-individual rule uses
    an unscoped `ring_breadth` without `pack_id` (or referencing `ind-*`), stripping individual
    domains/skills yields 100% identical peer L4 unlock results while letting all users
    with bespoke `ind-*` tracks share the exact same peer-mentor evaluation cache!
    """
    domains_in = catalog.get("domains") or {}
    skills_in = catalog.get("skills") or {}
    has_individual = any(bool(d.get("is_individual")) for d in domains_in.values()) or any(
        bool(s.get("is_individual")) or str(sid).startswith("ind-")
        for sid, s in skills_in.items()
    )
    if not has_individual:
        return None, None

    has_core_pack = any(
        isinstance(d, Mapping) and d.get("pack_id") == "core" for d in domains_in.values()
    )
    for d in domains_in.values():
        if not d.get("is_individual") and _rule_has_unscoped_ring_breadth(
            d.get("unlock_rules"), has_core_pack=has_core_pack
        ):
            return None, None
    for sid, s in skills_in.items():
        if not s.get("is_individual") and not str(sid).startswith("ind-"):
            if _rule_has_unscoped_ring_breadth(
                s.get("unlock_rules"), has_core_pack=has_core_pack
            ):
                return None, None

    shared_domains = {did: d for did, d in domains_in.items() if not d.get("is_individual")}
    shared_skills = {
        sid: s
        for sid, s in skills_in.items()
        if not s.get("is_individual")
        and not str(sid).startswith("ind-")
        and s.get("domain_id") in shared_domains
    }
    shared_trees = [
        t
        for t in (catalog.get("trees") or ())
        if isinstance(t, Mapping) and not t.get("has_individual_packs")
    ]
    peer_cat: Dict[str, Any] = {
        "domains": shared_domains,
        "skills": shared_skills,
        "trees": shared_trees,
        "disabled_domain_ids": list(catalog.get("disabled_domain_ids") or ()),
        "disabled_skill_ids": list(catalog.get("disabled_skill_ids") or ()),
    }
    return compute_catalog_eval_sig(peer_cat), peer_cat


def build_cached_catalog_entry(
    catalog: Dict[str, Any],
    *,
    base_skill_hashes: Optional[Mapping[str, str]] = None,
    base_quiz_covered: Optional[Mapping[str, FrozenSet[str]]] = None,
) -> Dict[str, Any]:
    """Serialize a catalog once into an immutable cache entry with precomputed hashes."""
    from lc_engine.graph import get_quiz_covered_skill_ids
    from lc_engine.packs import compute_skill_hash

    json_blob = json.dumps(catalog, separators=(",", ":"), ensure_ascii=False)
    eval_sig = compute_catalog_eval_sig(catalog)
    peer_eval_sig, peer_eval_catalog = _build_peer_eval_projection(catalog)

    if base_skill_hashes is not None:
        skill_hashes = {
            sid: (
                base_skill_hashes[sid]
                if sid in base_skill_hashes and s_def.get("pack_scope", "filesystem") == "filesystem"
                else compute_skill_hash(s_def)
            )
            for sid, s_def in (catalog.get("skills") or {}).items()
        }
    else:
        skill_hashes = {
            sid: compute_skill_hash(s_def)
            for sid, s_def in (catalog.get("skills") or {}).items()
        }

    if base_quiz_covered is not None:
        quiz_covered = {
            did: (
                base_quiz_covered[did]
                if did in base_quiz_covered and q.get("pack_id") in (catalog.get("packs") or {})
                and (catalog["packs"][q["pack_id"]].get("pack_scope", "filesystem") == "filesystem")
                else frozenset(get_quiz_covered_skill_ids(q))
            )
            for did, q in (catalog.get("quizzes") or {}).items()
        }
    else:
        quiz_covered = {
            did: frozenset(get_quiz_covered_skill_ids(q))
            for did, q in (catalog.get("quizzes") or {}).items()
        }

    return {
        "template": catalog,
        "json_blob": json_blob,
        "eval_sig": eval_sig,
        "peer_eval_sig": peer_eval_sig,
        "peer_eval_catalog": peer_eval_catalog,
        "skill_hashes": types.MappingProxyType(skill_hashes),
        "quiz_covered": types.MappingProxyType(quiz_covered),
    }


def materialize_catalog(entry: Mapping[str, Any]) -> TrackedCatalogDict:
    """Return a 100% isolated mutable catalog dict cloned quickly from `json_blob`."""
    data = json.loads(entry["json_blob"])
    return TrackedCatalogDict(
        data,
        eval_sig=entry["eval_sig"],
        skill_hashes=entry["skill_hashes"],
        quiz_covered=entry["quiz_covered"],
        peer_eval_sig=entry.get("peer_eval_sig"),
        peer_eval_catalog=entry.get("peer_eval_catalog"),
    )


def get_base_catalog_entry(key: Tuple[Any, ...]) -> Optional[Dict[str, Any]]:
    return _BASE_CATALOG_LRU.get(key)


def put_base_catalog_entry(key: Tuple[Any, ...], entry: Dict[str, Any]) -> None:
    _BASE_CATALOG_LRU.put(key, entry)


def get_subject_catalog_entry(key: Tuple[Any, ...]) -> Optional[Dict[str, Any]]:
    return _SUBJECT_CATALOG_LRU.get(key)


def put_subject_catalog_entry(key: Tuple[Any, ...], entry: Dict[str, Any]) -> None:
    _SUBJECT_CATALOG_LRU.put(key, entry)


def _clone_ring_breadth(rb: Mapping[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for rk, rv in rb.items():
        if isinstance(rv, Mapping):
            rv_copy = dict(rv)
            per_dom = rv.get("per_domain")
            if isinstance(per_dom, Mapping):
                rv_copy["per_domain"] = {d: dict(st) for d, st in per_dom.items()}
            out[rk] = rv_copy
        else:
            out[rk] = rv
    return out


def _clone_eval_result(res: Mapping[str, Any]) -> Dict[str, Any]:
    """Fast deep copy of an `evaluate_learner_graph` result so callers cannot mutate cache."""
    domains_copy = {
        did: {
            "id": d["id"],
            "unlocked": d["unlocked"],
            "unmet_requirements": list(d["unmet_requirements"]),
            "stats": dict(d["stats"]),
        }
        for did, d in (res.get("domains") or {}).items()
    }
    skills_copy = {
        sid: {
            "id": s["id"],
            "domain_id": s["domain_id"],
            "status": s["status"],
            "achieved_level": s["achieved_level"],
            "effective_level": s["effective_level"],
            "unmet_requirements": list(s["unmet_requirements"]),
        }
        for sid, s in (res.get("skills") or {}).items()
    }
    rb_by_tree = {
        tid: _clone_ring_breadth(rb)
        for tid, rb in (res.get("ring_breadth_by_tree") or {}).items()
    }
    return {
        "domains": domains_copy,
        "skills": skills_copy,
        "unlocked_domains": list(res.get("unlocked_domains") or ()),
        "unlocked_skills": list(res.get("unlocked_skills") or ()),
        "ring_breadth": _clone_ring_breadth(res.get("ring_breadth") or {}),
        "ring_breadth_by_tree": rb_by_tree,
    }


def eval_graph_cached(
    catalog: Dict[str, Any],
    achieved_levels: Optional[Mapping[str, float]],
    *,
    read_only: bool = False,
) -> Dict[str, Any]:
    """Evaluate learner graph with pure-function LRU caching when catalog has a valid `_eval_sig`."""
    from lc_engine.graph import evaluate_learner_graph

    eval_sig = getattr(catalog, "_eval_sig", None)
    if not isinstance(eval_sig, str) or not eval_sig:
        return evaluate_learner_graph(catalog, dict(achieved_levels) if achieved_levels else {})

    achieved_dict = (
        {str(k): float(v) for k, v in achieved_levels.items() if float(v or 0.0) > 0.0}
        if achieved_levels
        else {}
    )
    achieved_key = tuple(sorted(achieved_dict.items()))
    cache_key = (eval_sig, achieved_key)

    cached = _GRAPH_EVAL_LRU.get(cache_key)
    if cached is not None:
        return cached if read_only else _clone_eval_result(cached)

    fresh = evaluate_learner_graph(catalog, achieved_dict)
    _GRAPH_EVAL_LRU.put(cache_key, fresh)
    return fresh if read_only else _clone_eval_result(fresh)


def eval_peer_graph_cached(
    catalog: Dict[str, Any],
    achieved_levels: Optional[Mapping[str, float]],
) -> Dict[str, Any]:
    """Read-only cached graph evaluation for peer-mentor L4 checks.

    Uses the catalog's provably-equivalent non-individual projection (`_peer_eval_sig`)
    when available so subjects with bespoke `ind-*` tracks share cached peer evaluations.
    """
    from lc_engine.graph import evaluate_learner_graph

    peer_sig = getattr(catalog, "_peer_eval_sig", None)
    peer_cat = getattr(catalog, "_peer_eval_catalog", None)
    if isinstance(peer_sig, str) and peer_sig and isinstance(peer_cat, dict):
        achieved_dict = (
            {str(k): float(v) for k, v in achieved_levels.items() if float(v or 0.0) > 0.0}
            if achieved_levels
            else {}
        )
        achieved_key = tuple(sorted(achieved_dict.items()))
        cache_key = (peer_sig, achieved_key)
        cached = _GRAPH_EVAL_LRU.get(cache_key)
        if cached is not None:
            return cached
        fresh = evaluate_learner_graph(peer_cat, achieved_dict)
        _GRAPH_EVAL_LRU.put(cache_key, fresh)
        return fresh

    return eval_graph_cached(catalog, achieved_levels, read_only=True)


def cache_stats() -> Dict[str, Dict[str, int]]:
    """Return bounded LRU cache sizes, hits, and misses for diagnostics and tests."""
    return {
        "base_catalog": _BASE_CATALOG_LRU.stats(),
        "subject_catalog": _SUBJECT_CATALOG_LRU.stats(),
        "graph_eval": _GRAPH_EVAL_LRU.stats(),
    }
